from __future__ import annotations

from typing import Any

from domain.models import MetaObject, RecordKey, RecordObject, TemplateDefinition
from evaluation.curriculum import plan_next_round
from evaluation.formatting import format_cli_result
from evaluation.generation import generate_tasks
from evaluation.inspection import experiment_status, explain_runs
from evaluation.reporting import write_markdown_report
from evaluation.oracle import check_candidate_feasibility
from evaluation.runner import run_tasks
from evaluation.scoring import score_runs
from evaluation.skill_memory import build_skills_from_passed_runs
from evaluation.skill_retrieval import retrieve_skills
from evaluation.task_discovery import discover_task_candidates
from evaluation.verifier import verify_run
from infrastructure.sqlite_db import SqliteDB
from repository.evaluation_repository import EvaluationRepository
from repository.index_repository import InMemoryIndexRepository
from repository.template_index_repository import TemplateIndexRepository


def test_oracle_rejects_no_answer_and_traces_rejection(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    index_repo, template_index = _evaluation_indexes()
    candidate = {
        "experiment_id": "exp1",
        "question": "查找带 xyz 附件的数据",
        "expected_operation": "attachment_search",
        "expected_constraints": [
            {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value": "xyz"}
        ],
        "tags": ["attachment_filter"],
        "difficulty": 2,
        "discovery": {"rule": "test_no_answer"},
    }

    result = check_candidate_feasibility(
        candidate=candidate,
        index_repository=index_repo,
        template_index_repository=template_index,
        index="multi_object_records",
    )
    repo.add_trace_event(
        experiment_id="exp1",
        stage="oracle_feasibility",
        status="rejected",
        input_payload={"candidate": candidate},
        reason_payload={"reject_reason": result["reject_reason"]},
    )

    assert result["feasible"] is False
    assert result["reject_reason"] == "empty_expected_records"
    events = repo.list_trace_events(experiment_id="exp1")
    assert events[0]["stage"] == "oracle_feasibility"
    assert events[0]["status"] == "rejected"


def test_generate_tasks_accepts_feasible_oracle_task(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    index_repo, template_index = _evaluation_indexes()

    tasks = generate_tasks(
        evaluation_repository=repo,
        index_repository=index_repo,
        template_index_repository=template_index,
        experiment_id="exp1",
        index="multi_object_records",
        limit=8,
    )

    assert tasks
    assert any(task["expected_result"]["record_ids"] for task in tasks)
    assert any(event["stage"] == "task_bank" for event in repo.list_trace_events(experiment_id="exp1"))


def test_task_discovery_round_robins_candidate_families() -> None:
    index_repo, template_index = _evaluation_indexes()

    candidates = discover_task_candidates(
        index_repository=index_repo,
        template_index_repository=template_index,
        experiment_id="exp1",
        index="multi_object_records",
        limit=4,
    )

    assert {candidate["expected_operation"] for candidate in candidates} == {
        "attachment_search",
        "aggregation",
        "field_query",
        "record_search",
    }


def test_oracle_accepts_large_aggregation_without_storing_record_ids() -> None:
    index_repo = InMemoryIndexRepository()
    index_repo.bulk_index([_doc(f"zif-{index}", "cif") for index in range(60)])
    candidate = {
        "experiment_id": "exp1",
        "question": "统计每种附件类型的数据量",
        "expected_operation": "aggregation",
        "expected_constraints": [
            {"type": "aggregation", "group_by": "attachment_extensions", "operator": "terms"}
        ],
        "tags": ["aggregation"],
        "difficulty": 2,
        "discovery": {"rule": "test_aggregation"},
    }

    result = check_candidate_feasibility(
        candidate=candidate,
        index_repository=index_repo,
        template_index_repository=None,
        index="multi_object_records",
    )

    assert result["feasible"] is True
    assert result["expected_result"]["record_ids"] == []
    assert result["expected_result"]["buckets"] == [{"key": "cif", "doc_count": 60}]


def test_verifier_produces_stable_failure_types() -> None:
    task = {
        "expected_operation": "attachment_search",
        "expected_constraints": [
            {"type": "template_field", "field": "样品名称", "operator": "exists"},
            {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value": "cif"},
        ],
        "expected_result": {
            "record_ids": ["zif-1003"],
            "file_ids": ["zif-1003-file"],
            "file_extensions": ["cif"],
        },
    }
    debug_response = _debug_response(
        operation="record_search",
        constraints=[],
        hits=[],
        answer="找到了 fake-999",
        observation={
            "empty_results": True,
            "unknown_fields": [{"alias": "records", "fields": ["样品名称"]}],
        },
    )

    result = verify_run(task, debug_response)

    assert result["pass"] is False
    assert {
        "wrong_operation",
        "missing_template_field_constraint",
        "missing_file_extension_constraint",
        "unknown_field_error",
        "empty_results",
        "attachment_filter_failure",
        "hallucinated_evidence",
        "missing_expected_records",
    } <= set(result["failure_types"])


def test_verifier_flags_wrong_aggregation() -> None:
    task = {
        "expected_operation": "aggregation",
        "expected_constraints": [
            {"type": "aggregation", "group_by": "attachment_extensions", "operator": "terms"}
        ],
        "expected_result": {
            "record_ids": ["zif-1003"],
            "buckets": [{"key": "cif", "doc_count": 1}],
            "group_by": "attachment_extensions",
        },
    }
    debug_response = _debug_response(
        operation="aggregation",
        constraints=[],
        hits=[_doc("zif-1003", "cif")],
        aggregations={"by_attachment_extensions": {"buckets": [{"key": "txt", "doc_count": 1}]}},
    )

    result = verify_run(task, debug_response)

    assert "wrong_aggregation" in result["failure_types"]


def test_verifier_treats_aggregation_buckets_as_non_empty_results() -> None:
    task = {
        "expected_operation": "aggregation",
        "expected_constraints": [
            {"type": "aggregation", "group_by": "attachment_extensions", "operator": "terms"}
        ],
        "expected_result": {
            "record_ids": [],
            "buckets": [{"key": "cif", "doc_count": 1}],
            "group_by": "attachment_extensions",
        },
    }
    debug_response = _debug_response(
        operation="aggregation",
        hits=[],
        aggregations={"by_attachment_extensions": {"buckets": [{"key": "cif", "doc_count": 1}]}},
        observation={"empty_results": True, "unknown_fields": []},
    )

    result = verify_run(task, debug_response)

    assert result["pass"] is True
    assert "empty_results" not in result["failure_types"]


def test_verifier_does_not_treat_material_names_as_hallucinated_ids() -> None:
    task = {
        "expected_operation": "record_search",
        "expected_constraints": [],
        "expected_result": {"record_ids": ["ec86e4db-3069-4e1c-98bd-006a396ac17d"]},
    }
    debug_response = _debug_response(
        operation="record_search",
        hits=[_doc("ec86e4db-3069-4e1c-98bd-006a396ac17d", "cif")],
        answer=(
            "找到记录 ec86e4db-3069-4e1c-98bd-006a396ac17d，"
            "内容文本包含 Cu-PCN，附件为 ec86e4db-3069-4e1c-98bd-006a396ac17d-file。"
        ),
    )

    result = verify_run(task, debug_response)

    assert "hallucinated_evidence" not in result["failure_types"]


def test_verifier_allows_material_names_and_attachment_names_from_execution_evidence() -> None:
    task = {
        "expected_operation": "record_search",
        "expected_constraints": [],
        "expected_result": {"record_ids": ["df5c26ec-10bb-481d-945e-215ce1a0fabf"]},
    }
    hit = _doc("df5c26ec-10bb-481d-945e-215ce1a0fabf", "cif")
    hit["content_text"] = "DUT-69(Zr)"
    hit["attachment_file_names"] = ["DUT-69Zr_no_solvent.20250427204644.cif"]
    debug_response = _debug_response(
        operation="record_search",
        hits=[hit],
        answer="找到 DUT-69(Zr)，附件为 DUT-69Zr_no_solvent.20250427204644.cif。",
    )

    result = verify_run(task, debug_response)

    assert "hallucinated_evidence" not in result["failure_types"]


def test_verifier_extracts_ids_adjacent_to_chinese_text() -> None:
    task = {
        "expected_operation": "record_search",
        "expected_constraints": [],
        "expected_result": {"record_ids": ["53a85221-9d78-4b62-8cc0-17bc28cee69d"]},
    }
    debug_response = _debug_response(
        operation="record_search",
        hits=[_doc("53a85221-9d78-4b62-8cc0-17bc28cee69d", "cif")],
        answer="成功找到record_id为53a85221-9d78-4b62-8cc0-17bc28cee69d的数据。",
    )

    result = verify_run(task, debug_response)

    assert result["pass"] is True


def test_verifier_allows_answer_to_restate_missing_expected_id() -> None:
    task = {
        "expected_operation": "record_search",
        "expected_constraints": [],
        "expected_result": {"record_ids": ["df5c26ec-10bb-481d-945e-215ce1a0fabf"]},
    }
    debug_response = _debug_response(
        operation="record_search",
        hits=[],
        answer="未找到 record_id 为 df5c26ec-10bb-481d-945e-215ce1a0fabf 的数据。",
    )

    result = verify_run(task, debug_response)

    assert "hallucinated_evidence" not in result["failure_types"]
    assert "missing_expected_records" in result["failure_types"]


def test_verifier_accepts_record_id_from_direct_get_record_tool() -> None:
    task = {
        "expected_operation": "record_search",
        "expected_constraints": [],
        "expected_result": {"record_ids": ["zif-1003"]},
    }
    debug_response = _debug_response(operation="record_search", hits=[], answer="找到 zif-1003")
    debug_response["raw_results"] = {}
    debug_response["tool_results"] = {
        "direct_record_lookup": {
            "status": "ok",
            "name": "get_record",
            "args": {"dataset_id": "zif-1003"},
            "result": {"dataset_id": "zif-1003", "record_id": "zif-1003"},
        }
    }
    debug_response["execution_observation"] = {"empty_results": False, "unknown_fields": []}

    result = verify_run(task, debug_response)

    assert result["pass"] is True


def test_skill_memory_only_uses_passed_runs(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    task = repo.create_task(_task("exp1", "task-pass"))
    failed_task = repo.create_task({**_task("exp1", "task-fail"), "question": "失败任务"})
    passed = repo.create_run(
        {
            "experiment_id": "exp1",
            "task_id": task["task_id"],
            "debug_response": _debug_response(
                operation="attachment_search",
                constraints=task["expected_constraints"],
                hits=[_doc("zif-1003", "cif")],
            ),
            "score": 1.0,
            "pass": True,
            "score_breakdown": {},
            "failure_types": [],
        }
    )
    repo.create_run(
        {
            "experiment_id": "exp1",
            "task_id": failed_task["task_id"],
            "debug_response": _debug_response(operation="record_search", hits=[]),
            "score": 0.0,
            "pass": False,
            "score_breakdown": {},
            "failure_types": ["wrong_operation"],
        }
    )

    skills = build_skills_from_passed_runs(evaluation_repository=repo, experiment_id="exp1")

    assert len(skills) == 1
    assert skills[0]["example_task_ids"] == [task["task_id"]]
    assert skills[0]["successful_trace"]["run_id"] == passed["run_id"]


def test_skill_memory_returns_unique_upserted_skills(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    task_a = repo.create_task(_task("exp1", "task-pass-a"))
    task_b = repo.create_task({**_task("exp1", "task-pass-b"), "question": "另一个成功任务"})
    for task in (task_a, task_b):
        repo.create_run(
            {
                "experiment_id": "exp1",
                "task_id": task["task_id"],
                "debug_response": _debug_response(
                    operation="attachment_search",
                    constraints=task["expected_constraints"],
                    hits=[_doc("zif-1003", "cif")],
                ),
                "score": 1.0,
                "pass": True,
                "score_breakdown": {},
                "failure_types": [],
            }
        )

    skills = build_skills_from_passed_runs(evaluation_repository=repo, experiment_id="exp1")

    assert len(skills) == 1
    assert set(skills[0]["example_task_ids"]) == {"task-pass-a", "task-pass-b"}


def test_skill_memory_is_isolated_between_experiments(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    for experiment_id in ("exp1", "exp2"):
        task = repo.create_task(_task(experiment_id, f"task-{experiment_id}"))
        repo.create_run(
            {
                "experiment_id": experiment_id,
                "task_id": task["task_id"],
                "debug_response": _debug_response(
                    operation="attachment_search",
                    constraints=task["expected_constraints"],
                    hits=[_doc("zif-1003", "cif")],
                ),
                "score": 1.0,
                "pass": True,
                "score_breakdown": {},
                "failure_types": [],
            }
        )

    exp1_skills = build_skills_from_passed_runs(evaluation_repository=repo, experiment_id="exp1")
    exp2_skills = build_skills_from_passed_runs(evaluation_repository=repo, experiment_id="exp2")

    assert exp1_skills[0]["skill_id"] != exp2_skills[0]["skill_id"]
    assert len(repo.list_skills(experiment_id="exp1")) == 1
    assert len(repo.list_skills(experiment_id="exp2")) == 1


def test_skill_retrieval_matches_question_pattern_and_redacts_old_values(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    repo.upsert_skill(
        {
            "skill_id": "skill-attachment",
            "experiment_id": "exp1",
            "skill_name": "attachment_search_attachment_filter",
            "question_pattern": "查找带 <value> 附件的数据",
            "operation": "attachment_search",
            "constraints_pattern": [
                {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value_slot": "<value>"}
            ],
            "successful_trace": {
                "operation_plan": {
                    "operation": "attachment_search",
                    "attachment_filters": {"extensions": ["cif"]},
                },
                "constraints": [{"type": "file_extension", "value": "cif"}],
                "queries": [{"alias": "records", "index": "multi_object_records", "purpose": "find cif"}],
                "tool_sequence": ["execute_query"],
            },
            "example_task_ids": ["task-cif"],
            "tags": ["attachment_filter"],
        }
    )

    result = retrieve_skills(
        evaluation_repository=repo,
        experiment_id="exp1",
        question="查找带 docx 附件的数据",
    )

    assert result["selected_skill_ids"] == ["skill-attachment"]
    example = result["selected_skills"][0]
    assert example["recommended_operation"] == "attachment_search"
    assert example["operation_plan_pattern"]["attachment_filters"]["extensions"] == ["<value>"]
    assert example["query_outline"][0]["purpose"] == "find <value>"


def test_runner_injects_retrieved_skills_and_traces_retrieval(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    task = repo.create_task(_task("exp1", "task-retrieve"))
    repo.upsert_skill(
        {
            "skill_id": "skill-attachment",
            "experiment_id": "exp1",
            "skill_name": "attachment_search_attachment_filter",
            "question_pattern": "查找样品名称包含 <value> 且带 <value> 附件的数据",
            "operation": "attachment_search",
            "constraints_pattern": [],
            "successful_trace": {"operation_plan": {"operation": "attachment_search"}},
            "example_task_ids": ["task-source"],
            "tags": ["attachment_filter"],
        }
    )
    round_payload = repo.create_round(
        {
            "experiment_id": "exp1",
            "round_index": 2,
            "strategy": {"type": "test_skill_retrieval"},
            "task_ids": [task["task_id"]],
            "metrics": {},
        }
    )
    debug_response = _debug_response(operation="attachment_search", hits=[_doc("zif-1003", "cif")])
    debug_response["plan_candidates"] = [
        {
            "selected": True,
            "operation_context_retrieval": {
                "strategy": "local_hash_embedding_cosine",
                "embedding_dimensions": 2048,
                "top_k": 8,
                "selected_context_ids": ["operation:attachment_search"],
            },
        }
    ]
    agent = _CapturingAgent(debug_response)

    runs = run_tasks(
        evaluation_repository=repo,
        text2es_agent_service=agent,
        experiment_id="exp1",
        round_id=round_payload["round_id"],
        use_skill_memory=True,
    )

    context = agent.calls[0]["context"]
    assert context["skill_memory"]["skills"][0]["skill_id"] == "skill-attachment"
    assert runs[0]["debug_response"]["skill_retrieval"]["selected_skill_ids"] == ["skill-attachment"]
    events = repo.list_trace_events(experiment_id="exp1", task_id=task["task_id"])
    retrieval_event = next(event for event in events if event["stage"] == "skill_retrieval")
    assert retrieval_event["status"] == "completed"
    assert retrieval_event["reason"]["oracle_metadata_used"] is False
    operation_event = next(event for event in events if event["stage"] == "operation_context_retrieval")
    assert operation_event["output"]["selected_context_ids"] == ["operation:attachment_search"]
    assert operation_event["reason"]["routing_decision_source"] == "retrieval_grounded_llm"


def test_skill_retrieval_does_not_match_record_skill_for_attachment_question(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    repo.upsert_skill(
        {
            "skill_id": "skill-record",
            "experiment_id": "exp1",
            "skill_name": "record_search_record_search",
            "question_pattern": "查找 <field> 为 <value> 的数据",
            "operation": "record_search",
            "constraints_pattern": [],
            "successful_trace": {"operation_plan": {"operation": "record_search"}},
            "example_task_ids": ["task-record"],
            "tags": ["record_search"],
        }
    )

    result = retrieve_skills(
        evaluation_repository=repo,
        experiment_id="exp1",
        question="查找带 asc 附件的数据",
    )

    assert result["selected_skill_ids"] == []


def test_explain_runs_shows_failed_checks(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    task = repo.create_task(_task("exp1", "task-fail"))
    run = repo.create_run(
        {
            "experiment_id": "exp1",
            "task_id": task["task_id"],
            "debug_response": _debug_response(operation="record_search", hits=[]),
            "score": 0.3,
            "pass": False,
            "score_breakdown": {
                "checks": [
                    {
                        "section": "execution",
                        "name": "expected_records_present",
                        "passed": False,
                        "failure_type": "missing_expected_records",
                        "expected": ["zif-1003"],
                        "actual": [],
                    }
                ]
            },
            "failure_types": ["missing_expected_records"],
        }
    )

    result = explain_runs(evaluation_repository=repo, experiment_id="exp1", failures_only=True)

    assert result["runs"][0]["run_id"] == run["run_id"]
    assert result["runs"][0]["question"] == task["question"]
    assert result["runs"][0]["failed_checks"][0]["failure_type"] == "missing_expected_records"
    assert result["runs"][0]["repair_hint"]


def test_status_and_text_formatter_summarize_next_actions(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    status = experiment_status(evaluation_repository=repo, experiment_id="exp1")

    text = format_cli_result("status", "exp1", status)

    assert status["next_actions"] == ["generate-tasks --limit 20"]
    assert "Experiment: exp1" in text
    assert "Suggested next commands" in text


def test_report_writes_markdown_file(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    task = repo.create_task(_task("exp1", "task-report"))
    repo.create_run(
        {
            "experiment_id": "exp1",
            "task_id": task["task_id"],
            "debug_response": _debug_response(operation="record_search", hits=[]),
            "score": 0.5,
            "pass": False,
            "score_breakdown": {
                "checks": [
                    {
                        "section": "execution",
                        "name": "expected_records_present",
                        "passed": False,
                        "failure_type": "missing_expected_records",
                        "expected": ["zif-1003"],
                        "actual": [],
                    }
                ]
            },
            "failure_types": ["missing_expected_records"],
        }
    )
    output_path = tmp_path / "report.md"

    result = write_markdown_report(
        evaluation_repository=repo,
        experiment_id="exp1",
        output_path=output_path,
    )

    text = output_path.read_text(encoding="utf-8")
    assert result["path"] == str(output_path)
    assert "# Text2ES Evaluation Report: exp1" in text
    assert "missing_expected_records" in text


def test_curriculum_weights_failures_and_keeps_replay(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    replay_task = repo.create_task(_task("exp1", "task-replay"))
    attachment_task = repo.create_task({**_task("exp1", "task-attachment"), "tags": ["attachment_filter"]})
    repo.create_task({**_task("exp1", "task-record"), "tags": ["record_search"]})
    repo.create_run(
        {
            "experiment_id": "exp1",
            "task_id": replay_task["task_id"],
            "debug_response": _debug_response(operation="attachment_search", hits=[]),
            "score": 0.2,
            "pass": False,
            "score_breakdown": {},
            "failure_types": ["attachment_filter_failure"],
        }
    )

    round_payload = plan_next_round(
        evaluation_repository=repo,
        experiment_id="exp1",
        batch_size=2,
        seed=1,
        replay_ratio=0.5,
    )

    assert replay_task["task_id"] in round_payload["task_ids"]
    assert attachment_task["task_id"] in round_payload["task_ids"]
    assert (
        round_payload["strategy"]["task_weights"][attachment_task["task_id"]]
        > round_payload["strategy"]["task_weights"][replay_task["task_id"]]
        or "attachment_filter_failure" in round_payload["strategy"]["failure_distribution"]
    )


def test_run_tasks_executes_selected_replay_task(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    replay_task = repo.create_task({**_task("exp1", "task-replay"), "status": "completed"})
    round_payload = repo.create_round(
        {
            "experiment_id": "exp1",
            "round_index": 2,
            "strategy": {"type": "test_replay"},
            "task_ids": [replay_task["task_id"]],
            "metrics": {},
        }
    )
    agent = _FakeAgent(_debug_response(operation="attachment_search", hits=[_doc("zif-1003", "cif")]))

    runs = run_tasks(
        evaluation_repository=repo,
        text2es_agent_service=agent,
        experiment_id="exp1",
        round_id=round_payload["round_id"],
    )

    assert len(runs) == 1
    assert runs[0]["task_id"] == replay_task["task_id"]


def test_end_to_end_traceable_evaluation_loop(tmp_path) -> None:
    repo = EvaluationRepository(SqliteDB(tmp_path / "state.sqlite3"))
    index_repo, template_index = _evaluation_indexes()
    tasks = generate_tasks(
        evaluation_repository=repo,
        index_repository=index_repo,
        template_index_repository=template_index,
        experiment_id="exp1",
        index="multi_object_records",
        limit=4,
    )
    assert tasks
    selected_task = tasks[0]
    round_payload = repo.create_round(
        {
            "experiment_id": "exp1",
            "round_index": 1,
            "strategy": {"type": "test"},
            "task_ids": [selected_task["task_id"]],
            "metrics": {},
        }
    )
    agent = _FakeAgent(
        _debug_response(
            operation=selected_task["expected_operation"],
            constraints=selected_task["expected_constraints"],
            hits=[_doc(selected_task["expected_result"]["record_ids"][0], "cif")],
            answer=selected_task["expected_result"]["record_ids"][0],
        )
    )

    runs = run_tasks(
        evaluation_repository=repo,
        text2es_agent_service=agent,
        experiment_id="exp1",
        round_id=round_payload["round_id"],
    )
    scored = score_runs(evaluation_repository=repo, experiment_id="exp1")
    skills = build_skills_from_passed_runs(evaluation_repository=repo, experiment_id="exp1")
    events = repo.list_trace_events(experiment_id="exp1", run_id=runs[0]["run_id"])

    assert len(runs) == 1
    assert scored[0]["score"] is not None
    assert skills
    assert {event["stage"] for event in events} >= {
        "agent_execution",
        "verification_scoring",
        "failure_analysis",
        "skill_memory",
    }


class _FakeAgent:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response

    def agent_query(self, **_: Any) -> dict[str, Any]:
        return self.response


class _CapturingAgent(_FakeAgent):
    def __init__(self, response: dict[str, Any]) -> None:
        super().__init__(response)
        self.calls: list[dict[str, Any]] = []

    def agent_query(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.response


def _evaluation_indexes() -> tuple[InMemoryIndexRepository, TemplateIndexRepository]:
    index_repo = InMemoryIndexRepository()
    index_repo.bulk_index([_doc("zif-1003", "cif"), _doc("zif-1002", "txt")])
    template_index = TemplateIndexRepository()
    template = TemplateDefinition(
        template_id=4976,
        title="MOFs水稳定性数据",
        category_id=100,
        category_name="材料数据",
        fields={
            "content": {
                "_ord": ["样品名称"],
                "样品名称": {"r": True, "t": 1},
            }
        },
    )
    template_index.rebuild([template])
    template_index.replace_record(_record("zif-1003", {"样品名称": "ZIF-8"}))
    return index_repo, template_index


def _task(experiment_id: str, task_id: str) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "experiment_id": experiment_id,
        "question": "查找样品名称包含 ZIF 且带 cif 附件的数据",
        "expected_operation": "attachment_search",
        "expected_constraints": [
            {"type": "template_field", "field": "样品名称", "operator": "exists"},
            {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value": "cif"},
        ],
        "expected_result": {
            "record_ids": ["zif-1003"],
            "file_ids": ["zif-1003-file"],
            "file_extensions": ["cif"],
        },
        "oracle": {},
        "tags": ["template_field", "attachment_filter"],
        "difficulty": 3,
        "status": "pending",
    }


def _debug_response(
    *,
    operation: str,
    constraints: list[dict[str, Any]] | None = None,
    hits: list[dict[str, Any]] | None = None,
    aggregations: dict[str, Any] | None = None,
    answer: str = "完成",
    observation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "trace_id": "text2es-test",
        "status": "completed",
        "llm_plan": {
            "operation_plan": {
                "operation": operation,
                "attachment_filters": {"extensions": ["cif"]} if operation == "attachment_search" else {},
                "group_by": "attachment_extensions" if operation == "aggregation" else None,
            },
            "constraints": constraints or [],
            "queries": [
                {
                    "alias": "records",
                    "index": "multi_object_records",
                    "dsl": {"query": {"match_all": {}}, "size": 10},
                }
            ],
        },
        "raw_results": {
            "records": {
                "hits": {
                    "total": {"value": len(hits or [])},
                    "hits": [{"_id": item["record_id"], "_source": item} for item in (hits or [])],
                },
                "aggregations": aggregations or {},
            }
        },
        "tool_results": {},
        "execution_observation": observation or {"empty_results": not bool(hits), "unknown_fields": []},
        "execution_trace": [{"stage": "execute_query"}, {"stage": "summarize"}],
        "answer": answer,
    }


def _doc(record_id: str, extension: str) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "record_object_key": f"records/{record_id}.json",
        "attachment_ids": [f"{record_id}-file"],
        "template_title": "MOFs水稳定性数据",
        "content_text": record_id,
        "attachment_extensions": [extension],
        "has_attachments": True,
        "attachment_summary": {"total_files": 1},
    }


def _record(record_id: str, content: dict[str, Any]) -> RecordObject:
    return RecordObject(
        key=RecordKey(
            user_id="lirsh13",
            template_id=4976,
            project_id="2021YFB3500700",
            subject_id="2021YFB3500702",
            scope_flag="subject",
            vis_flag=1,
        ),
        dataset_id=record_id,
        record_id=record_id,
        metas=[
            MetaObject(
                id="m1",
                title=record_id,
                doi=None,
                abstract="",
                keywords=[],
                purpose="",
                reference="",
                contributor="lirsh13",
                source="",
                method="",
                reviewer=None,
                institution="",
                review_time=None,
                public_date=None,
                content=content,
                files=[],
            )
        ],
    )
