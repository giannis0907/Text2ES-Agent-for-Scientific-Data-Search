from __future__ import annotations

from typing import Any

from evaluation.skill_retrieval import disabled_skill_retrieval, retrieve_skills, skill_memory_context
from repository.evaluation_repository import EvaluationRepository


def run_tasks(
    *,
    evaluation_repository: EvaluationRepository,
    text2es_agent_service: Any,
    experiment_id: str,
    round_id: str | None = None,
    task_ids: list[str] | None = None,
    limit: int | None = None,
    agent_version: str = "text2es-agent",
    max_reflection_rounds: int = 1,
    use_skill_memory: bool = False,
    skill_top_k: int = 3,
) -> list[dict[str, Any]]:
    """Run selected tasks through Text2ESAgentService with debug responses."""
    selected_task_ids = task_ids
    if selected_task_ids is None and round_id:
        round_payload = evaluation_repository.get_round(round_id)
        selected_task_ids = list((round_payload or {}).get("task_ids") or [])
    tasks = evaluation_repository.list_tasks(
        experiment_id=experiment_id,
        status=None if selected_task_ids is not None else "pending",
        task_ids=selected_task_ids,
        limit=limit,
    )
    runs: list[dict[str, Any]] = []
    for task in tasks:
        retrieval = (
            retrieve_skills(
                evaluation_repository=evaluation_repository,
                experiment_id=experiment_id,
                question=task["question"],
                top_k=skill_top_k,
            )
            if use_skill_memory
            else disabled_skill_retrieval(question=task["question"], top_k=skill_top_k)
        )
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=round_id,
            task_id=task["task_id"],
            stage="skill_retrieval",
            status="completed" if use_skill_memory else "skipped",
            input_payload={
                "question": task["question"],
                "enabled": use_skill_memory,
                "top_k": skill_top_k,
            },
            output_payload={
                "strategy": retrieval["strategy"],
                "available_skill_count": retrieval["available_skill_count"],
                "selected_skill_ids": retrieval["selected_skill_ids"],
                "selected_skills": retrieval["selected_skills"],
            },
            reason_payload={
                "ranking_inputs": ["question", "skill.question_pattern"],
                "oracle_metadata_used": False,
            },
        )
        agent_context = {"experiment_id": experiment_id, "round_id": round_id, "task_id": task["task_id"]}
        retrieved_memory = skill_memory_context(retrieval)
        if retrieved_memory is not None:
            agent_context["skill_memory"] = retrieved_memory
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=round_id,
            task_id=task["task_id"],
            stage="agent_execution",
            status="started",
            input_payload={
                "question": task["question"],
                "response_mode": "debug",
                "skill_memory_enabled": use_skill_memory,
                "selected_skill_ids": retrieval["selected_skill_ids"],
            },
        )
        debug_response = text2es_agent_service.agent_query(
            question=task["question"],
            max_reflection_rounds=max_reflection_rounds,
            response_mode="debug",
            context=agent_context,
        )
        selected_candidate = next(
            (
                item
                for item in debug_response.get("plan_candidates") or []
                if isinstance(item, dict) and item.get("selected")
            ),
            {},
        )
        operation_context_retrieval = selected_candidate.get("operation_context_retrieval") or {}
        debug_response = {
            **debug_response,
            "skill_retrieval": retrieval,
            "operation_context_retrieval": operation_context_retrieval,
        }
        run = evaluation_repository.create_run(
            {
                "experiment_id": experiment_id,
                "round_id": round_id,
                "task_id": task["task_id"],
                "agent_version": agent_version,
                "debug_response": debug_response,
            }
        )
        evaluation_repository.update_task_status(task["task_id"], "completed")
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=round_id,
            task_id=task["task_id"],
            run_id=run["run_id"],
            agent_trace_id=debug_response.get("trace_id"),
            stage="operation_context_retrieval",
            status="completed",
            input_payload={
                "question": task["question"],
                "top_k": operation_context_retrieval.get("top_k"),
            },
            output_payload={
                "strategy": operation_context_retrieval.get("strategy"),
                "embedding_dimensions": operation_context_retrieval.get("embedding_dimensions"),
                "selected_context_ids": operation_context_retrieval.get("selected_context_ids") or [],
                "final_operation": (debug_response.get("llm_plan") or {})
                .get("operation_plan", {})
                .get("operation"),
            },
            reason_payload={
                "routing_decision_source": "retrieval_grounded_llm",
                "oracle_metadata_used": False,
            },
        )
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=round_id,
            task_id=task["task_id"],
            run_id=run["run_id"],
            agent_trace_id=debug_response.get("trace_id"),
            stage="agent_execution",
            status="completed",
            output_payload={
                "run_id": run["run_id"],
                "agent_trace_id": debug_response.get("trace_id"),
                "status": debug_response.get("status"),
            },
        )
        runs.append(run)
    return runs
