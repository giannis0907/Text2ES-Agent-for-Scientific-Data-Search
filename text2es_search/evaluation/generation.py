from __future__ import annotations

from typing import Any

from evaluation.oracle import check_candidate_feasibility, materialize_task
from evaluation.task_discovery import discover_task_candidates
from repository.evaluation_repository import EvaluationRepository


def generate_tasks(
    *,
    evaluation_repository: EvaluationRepository,
    index_repository: Any,
    template_index_repository: Any | None,
    experiment_id: str,
    index: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    candidates = discover_task_candidates(
        index_repository=index_repository,
        template_index_repository=template_index_repository,
        experiment_id=experiment_id,
        index=index,
        limit=max(0, limit) * 4,
    )
    stored: list[dict[str, Any]] = []
    for candidate in candidates:
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            stage="task_discovery",
            status="candidate",
            input_payload={"index": index},
            output_payload={"candidate": candidate},
            reason_payload=candidate.get("discovery") or {},
        )
        feasibility = check_candidate_feasibility(
            candidate=candidate,
            index_repository=index_repository,
            template_index_repository=template_index_repository,
            index=index,
        )
        if not feasibility.get("feasible"):
            evaluation_repository.add_trace_event(
                experiment_id=experiment_id,
                stage="oracle_feasibility",
                status="rejected",
                input_payload={"candidate": candidate},
                output_payload=feasibility.get("oracle") or {},
                reason_payload={"reject_reason": feasibility.get("reject_reason")},
            )
            continue
        task = evaluation_repository.create_task(materialize_task(candidate, feasibility))
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            task_id=task["task_id"],
            stage="oracle_feasibility",
            status="accepted",
            input_payload={"candidate": candidate},
            output_payload={
                "task_id": task["task_id"],
                "expected_result": task["expected_result"],
                "oracle": task["oracle"],
            },
        )
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            task_id=task["task_id"],
            stage="task_bank",
            status="created",
            output_payload={"task_id": task["task_id"], "question": task["question"]},
        )
        stored.append(task)
        if len(stored) >= limit:
            break
    return stored
