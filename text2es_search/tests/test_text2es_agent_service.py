from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from domain.errors import BadRequestError, ExternalServiceError
from domain.models import MetaObject, RecordKey, RecordObject, TemplateDefinition
from infrastructure.llm_client import OpenAICompatibleLLMClient
from repository.conversation_repository import ConversationRepository
from repository.index_repository import InMemoryIndexRepository
from repository.template_index_repository import TemplateIndexRepository
from service.text2es_agent.operation_context import retrieve_operation_context
from service.text2es_agent.prompts import _messages
from service.text2es_agent_service import Text2ESAgentService


def test_llm_plan_requires_api_key_and_model() -> None:
    service = Text2ESAgentService(
        llm_client=OpenAICompatibleLLMClient(
            api_key=None,
            base_url="https://api.openai.com/v1",
            model=None,
            response_format="auto",
            timeout_seconds=1,
            max_retries=0,
        ),
        index_repository=InMemoryIndexRepository(),
        allowed_indices=["multi_object_records"],
        dsl_max_size=10,
    )

    with pytest.raises(BadRequestError):
        service.plan(question="查找水稳定性数据")


def test_planning_prompt_treats_retrieved_skills_as_non_evidence_references() -> None:
    messages = _messages(
        question="查找带 docx 附件的数据",
        size=None,
        offset=0,
        context={
            "skill_memory": {
                "skills": [{"skill_id": "skill-attachment", "recommended_operation": "attachment_search"}]
            }
        },
        schema_context={},
        dsl_max_size=20,
    )

    payload = json.loads(messages[1]["content"])

    assert any("planning references" in instruction for instruction in payload["instructions"])
    assert any("Do not copy old record ids" in instruction for instruction in payload["instructions"])


def test_service_plan_injects_operation_context_retrieval_into_llm_prompt() -> None:
    service = _service(_plan())

    result = service.plan(question="查找带 cif 附件的数据")

    prompt = json.loads(service.llm_client.calls[0]["messages"][1]["content"])
    retrieval = prompt["context"]["operation_context_retrieval"]
    assert retrieval["strategy"] == "local_hash_embedding_cosine"
    assert retrieval["selected_context_ids"][0] == "operation:attachment_search"
    assert result["operation_context_retrieval"]["embedding_dimensions"] == 2048


def test_operation_context_embedding_includes_skill_experience() -> None:
    result = retrieve_operation_context(
        question="查找带 cif 附件的数据",
        context={
            "skill_memory": {
                "skills": [
                    {
                        "skill_id": "skill-attachment",
                        "question_pattern": "查找带 <value> 附件的数据",
                        "recommended_operation": "attachment_search",
                        "tool_sequence": ["record_search", "attachment_selection"],
                    }
                ]
            }
        },
        top_k=20,
    )

    assert "experience:skill-attachment" in result["selected_context_ids"]


def test_llm_plan_rejects_unsafe_dsl() -> None:
    service = _service(
        _plan(
            queries=[
                {
                    "alias": "bad",
                    "index": "unknown_index",
                    "dsl": {
                        "query": {"match_all": {}},
                        "size": 999,
                        "script_fields": {"x": {"script": "doc['x'].value"}},
                        "collapse": {"field": "record_id"},
                    },
                    "purpose": "unsafe",
                }
            ]
        ),
        allowed_indices=["multi_object_records"],
        dsl_max_size=10,
    )

    result = service.plan(question="unsafe")

    assert any("disallowed index" in error for error in result["validation_errors"])
    assert any("unsupported DSL top-level keys" in error for error in result["validation_errors"])
    assert any("forbidden DSL keys" in error for error in result["validation_errors"])
    assert any("size must be between" in error for error in result["validation_errors"])
    assert result["execution_trace"] == []


def test_llm_plan_rejects_unsupported_tool_call() -> None:
    service = _service(
        _plan(
            tool_calls=[
                {
                    "alias": "delete",
                    "name": "delete_attachment_content",
                    "args": {"file_id": "zif-1003-file"},
                    "purpose": "unsafe write",
                }
            ]
        )
    )

    result = service.plan(question="删除附件")

    assert any("unsupported name" in error for error in result["validation_errors"])


def test_llm_plan_schema_context_is_json_serializable() -> None:
    service = _service(_plan())

    result = service.plan(question="统计每种附件类型的数据量")

    assert "multi_object_records" in result["schema_context"]["mappings"]


def test_llm_plan_schema_context_includes_template_index_fields() -> None:
    template_index = TemplateIndexRepository()
    template_index.rebuild(
        [
            TemplateDefinition(
                template_id=4976,
                title="MOFs水稳定性数据",
                category_id=100,
                category_name="材料数据",
                fields={
                    "content": {
                        "_ord": ["样品名称", "结构表征数据"],
                        "样品名称": {"r": True, "t": 1},
                        "结构表征数据": {"t": 4, "misc": {"multi": True}},
                    }
                },
            )
        ]
    )
    service = _service(_plan(), template_index_repository=template_index)

    result = service.plan(question="查找样品名称为 ZIF 且带 cif 文件的数据")

    template_context = result["schema_context"]["template_index"]
    assert template_context["available"] is True
    assert template_context["stats"]["field_template_mappings"] == 2
    field_names = {item["field_name"] for item in template_context["field_mappings"]}
    assert {"样品名称", "结构表征数据"} <= field_names


def test_agent_query_executes_plan_and_summarizes() -> None:
    service = _service(
        _plan(),
        _summary("找到 2 条记录。"),
    )

    result = service.agent_query(
        question="查找水稳定性数据",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["answer"] == "找到 2 条记录。"
    assert result["raw_results"]["records"]["hits"]["total"]["value"] == 2
    assert any(item["stage"] == "execute_query" for item in result["execution_trace"])
    assert any(item["stage"] == "summarize" for item in result["execution_trace"])


def test_agent_query_uses_direct_get_record_tool_for_exact_record_id() -> None:
    service = _service(
        _plan(
            constraints=[
                {
                    "type": "record_id",
                    "field": "record_id",
                    "operator": "eq",
                    "value": "zif-1003",
                    "purpose": "Fetch one exact record.",
                }
            ]
        ),
        _summary("找到精确记录。"),
        record_service=_FakeRecordService(),
    )

    result = service.agent_query(
        question="查找 record_id 为 zif-1003 的数据",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["llm_plan"]["queries"] == []
    assert result["tool_results"]["direct_record_lookup"]["status"] == "ok"
    assert result["tool_results"]["direct_record_lookup"]["args"] == {"dataset_id": "zif-1003"}
    assert not any(item["stage"] == "execute_query" for item in result["execution_trace"])
    assert any(item["stage"] == "direct_record_lookup" for item in result["execution_trace"])
    planner_actions = result["plan_candidates"][0]["planner_output"]["actions"]
    assert {"type": "skip_elasticsearch_query", "reason": "exact_record_id"} in planner_actions
    assert result["llm_plan"]["operation_plan"]["tools"] == ["get_record"]
    assert result["llm_plan"]["operation_plan"]["workflow"] == [
        "INTENT_CLASSIFICATION",
        "DIRECT_RECORD_LOOKUP",
        "ANSWER_SUMMARY",
    ]


def test_agent_query_skips_es_when_llm_already_proposes_matching_direct_record_tool() -> None:
    service = _service(
        _plan(
            tool_calls=[
                {
                    "alias": "record",
                    "name": "get_record",
                    "args": {"dataset_id": "zif-1003"},
                    "purpose": "Fetch the exact record.",
                }
            ],
            constraints=[
                {
                    "type": "record_id",
                    "field": "record_id",
                    "operator": "eq",
                    "value": "zif-1003",
                    "purpose": "Fetch one exact record.",
                }
            ],
        ),
        _summary("找到精确记录。"),
        record_service=_FakeRecordService(),
    )

    result = service.agent_query(
        question="查找 record_id 为 zif-1003 的数据",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["llm_plan"]["queries"] == []
    assert not any(item["stage"] == "execute_query" for item in result["execution_trace"])
    assert result["tool_results"]["direct_record_lookup"]["status"] == "ok"


def test_agent_query_returns_compact_response_by_default() -> None:
    service = _service(
        _plan(),
        _summary("找到 2 条记录。"),
    )

    result = service.agent_query(question="查找水稳定性数据", max_reflection_rounds=0)

    assert result["status"] == "completed"
    assert result["answer"] == "找到 2 条记录。"
    assert result["trace_id"].startswith("text2es-")
    assert "raw_results" not in result
    assert "schema_context" not in result
    assert "execution_trace" not in result
    assert result["search_plan"]["queries"][0]["index"] == "multi_object_records"
    assert result["results"]["records"]["total"] == 2
    assert result["summary"]["confidence"] == "medium"


def test_agent_query_executes_read_only_tool_with_result_ref() -> None:
    service = _service(
        _plan(
            tool_calls=[
                {
                    "alias": "download",
                    "name": "build_attachment_download_url",
                    "args": {"file_id": "$results.records.hits[0].source.attachment_ids[0]"},
                    "purpose": "build download link",
                }
            ]
        ),
        _summary("返回第一个附件下载链接。"),
    )

    result = service.agent_query(
        question="给我第一个 cif 附件下载链接",
        max_reflection_rounds=0,
        confirm_download=True,
        response_mode="debug",
    )

    tool_result = result["tool_results"]["download"]
    assert tool_result["status"] == "ok"
    assert tool_result["args"]["file_id"] == "zif-1003-file"
    assert tool_result["result"]["download_url"] == "/api/v1/attachments/zif-1003-file/stream"


def test_agent_query_resolves_direct_alias_tool_ref() -> None:
    service = _service(
        _plan(
            tool_calls=[
                {
                    "alias": "download",
                    "name": "build_attachment_download_url",
                    "args": {"file_id": "$records.hits[0].source.attachment_ids[0]"},
                    "purpose": "build download link",
                }
            ]
        ),
        _summary("返回第一个附件下载链接。"),
    )

    result = service.agent_query(
        question="给我第一个 cif 附件下载链接",
        max_reflection_rounds=0,
        confirm_download=True,
        response_mode="debug",
    )

    assert result["tool_results"]["download"]["status"] == "ok"
    assert result["tool_results"]["download"]["args"]["file_id"] == "zif-1003-file"


def test_agent_query_returns_download_url_when_summary_llm_times_out() -> None:
    service = _service(
        _plan(
            tool_calls=[
                {
                    "alias": "download",
                    "name": "build_attachment_download_url",
                    "args": {"file_id": "$records.hits[0].source.attachment_ids[0]"},
                    "purpose": "build download link",
                }
            ]
        ),
        ExternalServiceError("Failed to call OpenAI-compatible LLM", details={"reason": "timed out"}),
    )

    result = service.agent_query(
        question="给我第一个附件下载链接",
        max_reflection_rounds=0,
        confirm_download=True,
    )

    assert result["status"] == "completed"
    assert "/api/v1/attachments/zif-1003-file/stream" in result["answer"]
    assert result["tool_results"]["download"]["status"] == "ok"
    assert result["summary"]["limitations"] == [
        "LLM summary unavailable: Failed to call OpenAI-compatible LLM"
    ]


def test_agent_query_reflects_once_on_empty_results() -> None:
    service = _service(
        _plan(
            queries=[
                {
                    "alias": "records",
                    "index": "multi_object_records",
                    "dsl": {"query": {"term": {"record_id": "missing"}}, "size": 2},
                    "purpose": "too strict",
                }
            ]
        ),
        _plan(),
        _summary("放宽条件后找到记录。"),
    )

    result = service.agent_query(
        question="查找水稳定性数据",
        max_reflection_rounds=1,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["answer"] == "放宽条件后找到记录。"
    assert result["raw_results"]["records"]["hits"]["total"]["value"] == 2
    assert any(
        item["stage"] == "reflect" and item["reason"] == "execution_observation"
        for item in result["execution_trace"]
    )


def test_agent_query_refines_unknown_dsl_field_to_text_search() -> None:
    service = _service(
        _plan(
            queries=[
                {
                    "alias": "records",
                    "index": "multi_object_records",
                    "dsl": {"query": {"term": {"样品名称": "1003"}}, "size": 2},
                    "purpose": "LLM accidentally used a business field as an ES field.",
                }
            ]
        ),
        _summary("已将未知字段改写为全文检索。"),
    )

    result = service.agent_query(
        question="查找样品名称为 1003 的数据",
        max_reflection_rounds=1,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["raw_results"]["records"]["hits"]["total"]["value"] == 1
    assert result["raw_results"]["records"]["hits"]["hits"][0]["_source"]["record_id"] == "zif-1003"
    assert result["execution_observation"]["unknown_fields"] == []
    assert any(
        item["stage"] == "refine"
        and item["actions"][0]["type"] == "replace_unknown_fields_with_text_search"
        for item in result["execution_trace"]
    )


def test_agent_query_selects_best_candidate_plan() -> None:
    unsafe_candidate = _plan(
        queries=[
            {
                "alias": "bad",
                "index": "unknown_index",
                "dsl": {"query": {"match_all": {}}, "size": 999},
                "purpose": "invalid candidate",
            }
        ]
    )
    safe_candidate = _plan(
        subtasks=[
            {
                "id": "search_records",
                "goal": "Search records with a safe broad query.",
                "depends_on": [],
                "expected_output": "Candidate records",
            }
        ]
    )
    service = _service(
        unsafe_candidate,
        safe_candidate,
        _summary("选择合法候选计划并完成查询。"),
        allowed_indices=["multi_object_records"],
        dsl_max_size=10,
    )

    result = service.agent_query(
        question="查找水稳定性数据",
        candidate_count=2,
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["plan_candidates"][1]["raw_llm_plan"] == safe_candidate
    assert result["llm_plan"]["operation_plan"]["operation"] == "record_search"
    assert len(result["plan_candidates"]) == 2
    assert result["plan_candidates"][0]["validation_errors"]
    assert result["plan_candidates"][1]["validation_errors"] == []
    assert any(
        item["stage"] == "select_plan" and item["selected_strategy"] == "recall_first"
        for item in result["execution_trace"]
    )


def test_agent_query_compiles_llm_constraints_after_planning() -> None:
    service = _service(
        _plan(
            constraints=[
                {
                    "type": "file_extension",
                    "field": "attachment_extensions",
                    "operator": "eq",
                    "value": "cif",
                    "purpose": "Only return cif attachments.",
                },
                {
                    "type": "need_download_url",
                    "field": None,
                    "operator": None,
                    "value": True,
                    "purpose": "Need a download URL for the first matching attachment.",
                },
            ]
        ),
        _summary("已筛选 cif 并返回下载链接。"),
    )

    result = service.agent_query(
        question="查找水稳定性数据，只要 cif 文件并返回下载链接",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "needs_confirmation"
    assert result["raw_results"]["records"]["hits"]["total"]["value"] == 1
    assert result["tool_results"]["download_confirmation"]["status"] == "needs_confirmation"
    confirmation = result["tool_results"]["download_confirmation"]["result"]
    assert confirmation["candidate_file_ids"] == ["zif-1003-file"]
    assert confirmation["need_confirmation"] is True
    assert result["plan_candidates"][0]["raw_llm_plan"]["tool_calls"] == []
    assert result["plan_candidates"][0]["planner_output"]["changed"] is True
    planner_actions = result["plan_candidates"][0]["planner_output"]["actions"]
    assert {"type": "add_filter", "field": "attachment_extensions", "value": ["cif"]} in planner_actions
    assert {"type": "add_tool_call", "name": "build_attachment_download_url"} in planner_actions


def test_agent_query_compiles_template_field_constraint_with_template_index() -> None:
    conversation_repository = ConversationRepository()
    template_index = TemplateIndexRepository()
    template_index.rebuild(
        [
            TemplateDefinition(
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
        ]
    )
    template_index.index_record(_record_with_content("zif-1003", {"样品名称": "ZIF-1003"}))
    template_index.index_record(_record_with_content("zif-1002", {"样品名称": "UiO-66"}))
    service = _service(
        _plan(
            constraints=[
                {
                    "type": "template_field",
                    "field": "样品名称",
                    "operator": "contains",
                    "value": "ZIF",
                    "purpose": "Use template field index instead of raw ES business field names.",
                }
            ]
        ),
        _summary("通过模板字段索引找到 ZIF 样品。"),
        template_index_repository=template_index,
        conversation_repository=conversation_repository,
    )

    result = service.agent_query(
        question="查找样品名称包含 ZIF 的水稳定性数据",
        max_reflection_rounds=0,
        session_id="template-field-session",
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["raw_results"]["records"]["hits"]["total"]["value"] == 1
    assert result["raw_results"]["records"]["hits"]["hits"][0]["_source"]["record_id"] == "zif-1003"
    planner_action = result["plan_candidates"][0]["planner_output"]["actions"][0]
    assert planner_action["type"] == "add_template_field_filter"
    assert planner_action["matched_record_ids"] == ["zif-1003"]
    memory = conversation_repository.get("template-field-session")
    assert memory["known_constraints"][0]["type"] == "template_field"
    assert memory["field_mappings"]["样品名称"]["last_matched_record_ids"] == ["zif-1003"]


def test_agent_query_persists_and_reuses_session_memory() -> None:
    conversation_repository = ConversationRepository()
    service = _service(
        _plan(),
        _summary("第一轮找到水稳定性数据。"),
        _plan(),
        _summary("第二轮继承上一轮条件并筛选 cif。"),
        conversation_repository=conversation_repository,
    )

    first = service.agent_query(
        question="查找水稳定性数据",
        session_id="session-1",
        max_reflection_rounds=0,
        response_mode="debug",
    )
    second = service.agent_query(
        question="只要 cif 文件",
        session_id="session-1",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    memory = conversation_repository.get("session-1")
    assert memory is not None
    assert [turn["question"] for turn in memory["turns"]] == ["查找水稳定性数据", "只要 cif 文件"]
    assert first["memory"]["last_answer"] == "第一轮找到水稳定性数据。"
    assert second["memory"]["last_answer"] == "第二轮继承上一轮条件并筛选 cif。"
    assert "precision_first" in second["memory"]["successful_strategies"]

    second_plan_user = json.loads(service.llm_client.calls[2]["messages"][1]["content"])
    recent_turns = second_plan_user["context"]["conversation_memory"]["recent_turns"]
    assert recent_turns[0]["question"] == "查找水稳定性数据"
    assert recent_turns[0]["answer"] == "第一轮找到水稳定性数据。"
    assert "successful_strategies" in second_plan_user["context"]["conversation_memory"]


def test_agent_query_compiles_operation_plan_attachment_filters() -> None:
    service = _service(
        _plan(
            operation_plan={
                "operation": "attachment_search",
                "target_level": "L5_file",
                "scope": {"template_ids": ["4976"], "confidence": 0.9, "need_clarification": False},
                "query": None,
                "filters": {"project_id": "2021YFB3500700"},
                "field_filters": [],
                "attachment_filters": {"extensions": ["cif"]},
                "download_selection": {},
                "tools": [],
                "need_confirmation": False,
                "risk": None,
                "workflow": [],
                "explain": "Find cif attachments through records.",
            }
        ),
        _summary("找到 cif 附件候选。"),
    )

    result = service.agent_query(
        question="找 cif 文件",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["llm_plan"]["operation_plan"]["operation"] == "attachment_search"
    filters = result["search_plan"]["queries"][0]["filters"]
    assert {"term": {"key_template_id": "4976"}} in filters
    assert {"term": {"key_project_id": "2021YFB3500700"}} in filters
    assert {"term": {"attachment_extensions": "cif"}} in filters
    assert {"term": {"has_attachments": True}} in filters
    assert "attachment_candidates" in result["tool_results"]


def test_plan_preserves_llm_route_and_retrieves_attachment_context() -> None:
    service = _service(
        _plan(
            operation_plan={
                "operation": "record_search",
                "target_level": "L4_record_meta",
                "attachment_filters": {"extensions": ["cif"]},
            }
        )
    )

    result = service.plan(question="查找带 cif 附件的数据")

    operation_plan = result["llm_plan"]["operation_plan"]
    assert operation_plan["operation"] == "record_search"
    assert operation_plan["target_level"] == "L4_record_meta"
    assert result["operation_context_retrieval"]["selected_context_ids"][0] == "operation:attachment_search"
    assert {
        "type": "accept_llm_operation_route",
        "source": "retrieval_grounded_llm",
        "operation": "record_search",
        "tools": [],
        "workflow": [],
    } in result["planner_output"]["actions"]


def test_plan_dedupes_scalar_and_single_item_attachment_filters() -> None:
    service = _service(
        _plan(
            constraints=[
                {
                    "type": "file_extension",
                    "field": None,
                    "operator": "eq",
                    "value": "asc",
                    "purpose": "LLM constraint.",
                }
            ],
            operation_plan={
                "operation": "record_search",
                "target_level": "L4_record_meta",
                "attachment_filters": {"extensions": ["asc"]},
            },
        )
    )

    result = service.plan(question="查找带 asc 附件的数据")

    extension_constraints = [
        item for item in result["llm_plan"]["constraints"] if item["type"] == "file_extension"
    ]
    extension_actions = [
        item
        for item in result["planner_output"]["actions"]
        if item.get("type") == "add_filter" and item.get("field") == "attachment_extensions"
    ]
    assert len(extension_constraints) == 1
    assert len(extension_actions) == 1


@pytest.mark.parametrize(
    ("question", "expected_context_id"),
    [
        ("统计每种附件类型的数据量", "operation:aggregation"),
        ("下载 cif 附件", "operation:download"),
        ("查询 record_id 为 zif-1003 的记录", "operation:record_search"),
        ("查找样品名称包含 ZIF 的数据", "operation:field_query"),
    ],
)
def test_operation_context_embedding_retrieves_relevant_operation(
    question: str,
    expected_context_id: str,
) -> None:
    result = retrieve_operation_context(question=question)

    operation_context_ids = [
        item["context_id"]
        for item in result["selected_contexts"]
        if item["context_type"] == "operation"
    ]
    assert operation_context_ids[0] == expected_context_id


def test_agent_query_compiles_operation_plan_aggregation() -> None:
    service = _service(
        _plan(
            intent="aggregate",
            queries=[
                {
                    "alias": "stats",
                    "index": "multi_object_records",
                    "dsl": {"query": {"match_all": {}}, "size": 2},
                    "purpose": "aggregate attachment extensions",
                }
            ],
            operation_plan={
                "operation": "aggregation",
                "target_level": "L0_corpus",
                "scope": {"confidence": 1.0, "need_clarification": False},
                "query": None,
                "filters": {},
                "field_filters": [],
                "attachment_filters": {},
                "download_selection": {},
                "group_by": "attachment_extensions",
                "tools": [],
                "need_confirmation": False,
                "risk": None,
                "workflow": [],
                "explain": "Count records by attachment type.",
            },
        ),
        _summary("已统计附件类型。"),
    )

    result = service.agent_query(
        question="统计每种附件类型的数据量",
        max_reflection_rounds=0,
        response_mode="debug",
    )

    assert result["status"] == "completed"
    assert result["raw_results"]["stats"]["aggregations"]["by_attachment_extensions"]["buckets"]
    assert result["llm_plan"]["queries"][0]["dsl"]["size"] == 0


class _FakeLLMClient:
    def __init__(self, *responses: dict[str, Any] | Exception) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate_json(
        self,
        *,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append({"messages": copy.deepcopy(messages), "response_schema": copy.deepcopy(response_schema)})
        if not self.responses:
            raise AssertionError("Unexpected LLM call")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


def _service(
    *responses: dict[str, Any],
    template_index_repository: TemplateIndexRepository | None = None,
    conversation_repository: ConversationRepository | None = None,
    record_service: Any | None = None,
    allowed_indices: list[str] | None = None,
    dsl_max_size: int = 20,
) -> Text2ESAgentService:
    index_repo = InMemoryIndexRepository()
    index_repo.bulk_index([_doc("zif-1003", "cif"), _doc("zif-1002", "txt")])
    llm_client = _FakeLLMClient(*(responses or (_plan(),)))
    return Text2ESAgentService(
        llm_client=llm_client,
        index_repository=index_repo,
        template_index_repository=template_index_repository,
        conversation_repository=conversation_repository,
        record_service=record_service,
        allowed_indices=allowed_indices or ["multi_object_records", "other_records"],
        dsl_max_size=dsl_max_size,
    )


class _FakeRecordService:
    def get_record(self, dataset_id: str) -> dict[str, Any]:
        return {
            "dataset_id": dataset_id,
            "record_id": dataset_id,
            "metas": [],
        }


def _plan(
    *,
    intent: str = "search",
    queries: list[dict[str, Any]] | None = None,
    join: dict[str, Any] | None = None,
    postprocess_python: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    subtasks: list[dict[str, Any]] | None = None,
    constraints: list[dict[str, Any]] | None = None,
    operation_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    plan = {
        "intent": intent,
        "queries": queries
        or [
            {
                "alias": "records",
                "index": "multi_object_records",
                "dsl": {"query": {"match_all": {}}, "size": 2},
                "purpose": "default search",
            }
        ],
        "join": join,
        "tool_calls": tool_calls or [],
        "subtasks": subtasks or [],
        "constraints": constraints or [],
        "postprocess_python": postprocess_python,
        "answer_format": "json",
        "assumptions": [],
        "warnings": [],
    }
    if operation_plan is not None:
        plan["operation_plan"] = operation_plan
    return plan


def _summary(answer: str) -> dict[str, Any]:
    return {
        "answer": answer,
        "evidence": [],
        "confidence": "medium",
        "limitations": [],
        "next_actions": [],
    }


def _doc(record_id: str, extension: str) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "record_object_key": f"records/{record_id}.json",
        "attachment_ids": [f"{record_id}-file"],
        "key_user_id": "lirsh13",
        "key_template_id": "4976",
        "key_project_id": "2021YFB3500700",
        "key_subject_id": "2021YFB3500702",
        "key_scope_flag": "subject",
        "template_title": "MOFs水稳定性数据",
        "meta_titles": ["MOFs水稳定性数据"],
        "meta_abstracts": ["stable"],
        "meta_keywords": ["水稳定性"],
        "meta_text": "水稳定性",
        "content_text": record_id,
        "attachment_extensions": [extension],
        "has_attachments": True,
        "attachment_summary": {"total_files": 1},
    }


def _record_with_content(record_id: str, content: dict[str, Any]) -> RecordObject:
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
