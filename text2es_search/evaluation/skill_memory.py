from __future__ import annotations

import hashlib
from typing import Any

from repository.evaluation_repository import EvaluationRepository


def build_skills_from_passed_runs(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    round_id: str | None = None,
) -> list[dict[str, Any]]:
    runs = evaluation_repository.list_runs(
        experiment_id=experiment_id,
        round_id=round_id,
        passed_only=True,
    )
    skills: list[dict[str, Any]] = []
    skill_index_by_id: dict[str, int] = {}
    for run in runs:
        task = evaluation_repository.get_task(run["task_id"])
        if not task:
            continue
        skill = _skill_from_task_run(experiment_id, task, run)
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=run.get("round_id"),
            task_id=run["task_id"],
            run_id=run["run_id"],
            agent_trace_id=(run.get("debug_response") or {}).get("trace_id"),
            stage="skill_memory",
            status="started",
            input_payload={"task_id": task["task_id"], "run_id": run["run_id"]},
        )
        stored = evaluation_repository.upsert_skill(skill)
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=run.get("round_id"),
            task_id=run["task_id"],
            run_id=run["run_id"],
            agent_trace_id=(run.get("debug_response") or {}).get("trace_id"),
            stage="skill_memory",
            status="completed",
            output_payload={
                "skill_id": stored["skill_id"],
                "skill_name": stored["skill_name"],
                "example_task_ids": stored["example_task_ids"],
            },
        )
        if stored["skill_id"] in skill_index_by_id:
            skills[skill_index_by_id[stored["skill_id"]]] = stored
        else:
            skill_index_by_id[stored["skill_id"]] = len(skills)
            skills.append(stored)
    return skills


def _skill_from_task_run(
    experiment_id: str,
    task: dict[str, Any],
    run: dict[str, Any],
) -> dict[str, Any]:
    debug_response = run.get("debug_response") or {}
    llm_plan = debug_response.get("llm_plan") if isinstance(debug_response.get("llm_plan"), dict) else {}
    operation = str(task.get("expected_operation") or (llm_plan.get("operation_plan") or {}).get("operation") or "")
    tags = list(task.get("tags") or [])
    skill_name = "_".join([operation, *tags]) or operation or "text2es_skill"
    experiment_digest = hashlib.sha1(experiment_id.encode("utf-8")).hexdigest()[:8]
    skill_id = "skill_" + _slug(skill_name) + "_" + experiment_digest
    constraints_pattern = [
        {
            "type": item.get("type"),
            "field": item.get("field"),
            "operator": item.get("operator"),
            "value_slot": _value_slot(item),
        }
        for item in task.get("expected_constraints") or []
        if isinstance(item, dict)
    ]
    return {
        "skill_id": skill_id,
        "experiment_id": experiment_id,
        "skill_name": skill_name,
        "question_pattern": _question_pattern(task),
        "operation": operation,
        "constraints_pattern": constraints_pattern,
        "successful_trace": {
            "task_id": task["task_id"],
            "run_id": run["run_id"],
            "agent_trace_id": debug_response.get("trace_id"),
            "operation_plan": llm_plan.get("operation_plan"),
            "constraints": llm_plan.get("constraints") or [],
            "queries": [
                {
                    "alias": item.get("alias"),
                    "index": item.get("index"),
                    "purpose": item.get("purpose"),
                }
                for item in llm_plan.get("queries") or []
                if isinstance(item, dict)
            ],
            "tool_sequence": [
                item.get("stage")
                for item in debug_response.get("execution_trace") or []
                if isinstance(item, dict) and item.get("stage")
            ],
        },
        "example_task_ids": [task["task_id"]],
        "tags": tags,
    }


def _question_pattern(task: dict[str, Any]) -> str:
    question = str(task.get("question") or "")
    for constraint in task.get("expected_constraints") or []:
        if not isinstance(constraint, dict):
            continue
        field = constraint.get("field")
        value = constraint.get("value")
        if field:
            question = question.replace(str(field), "<field>")
        if value is not None:
            question = question.replace(str(value), "<value>")
    return question


def _value_slot(constraint: dict[str, Any]) -> str | None:
    if constraint.get("value") is None:
        return None
    return "<value>"


def _slug(value: str) -> str:
    safe = []
    for char in value.lower():
        safe.append(char if char.isalnum() else "_")
    return "_".join(part for part in "".join(safe).split("_") if part)
