from __future__ import annotations

from typing import Any

from evaluation.verifier import verify_run
from repository.evaluation_repository import EvaluationRepository


def score_runs(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    round_id: str | None = None,
    unscored_only: bool = True,
) -> list[dict[str, Any]]:
    runs = evaluation_repository.list_runs(
        experiment_id=experiment_id,
        round_id=round_id,
        unscored_only=unscored_only,
    )
    scored: list[dict[str, Any]] = []
    for run in runs:
        task = evaluation_repository.get_task(run["task_id"])
        if not task:
            continue
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=run.get("round_id"),
            task_id=run["task_id"],
            run_id=run["run_id"],
            agent_trace_id=(run.get("debug_response") or {}).get("trace_id"),
            stage="verification_scoring",
            status="started",
            input_payload={"task_id": run["task_id"], "run_id": run["run_id"]},
        )
        result = verify_run(task, run.get("debug_response") or {})
        evaluation_repository.update_run_score(
            run_id=run["run_id"],
            score=result["score"],
            passed=result["pass"],
            score_breakdown=result["score_breakdown"],
            failure_types=result["failure_types"],
        )
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=run.get("round_id"),
            task_id=run["task_id"],
            run_id=run["run_id"],
            agent_trace_id=(run.get("debug_response") or {}).get("trace_id"),
            stage="verification_scoring",
            status="completed",
            output_payload={
                "score": result["score"],
                "pass": result["pass"],
                "failure_types": result["failure_types"],
                "repair_hint": result["repair_hint"],
            },
        )
        evaluation_repository.add_trace_event(
            experiment_id=experiment_id,
            round_id=run.get("round_id"),
            task_id=run["task_id"],
            run_id=run["run_id"],
            agent_trace_id=(run.get("debug_response") or {}).get("trace_id"),
            stage="failure_analysis",
            status="completed",
            output_payload={"failure_types": result["failure_types"], "repair_hint": result["repair_hint"]},
            reason_payload={"score_breakdown": result["score_breakdown"]},
        )
        scored_run = evaluation_repository.get_run(run["run_id"])
        if scored_run:
            scored.append(scored_run)
    return scored
