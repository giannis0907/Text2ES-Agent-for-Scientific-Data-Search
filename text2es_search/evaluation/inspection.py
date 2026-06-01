from __future__ import annotations

from collections import Counter
from typing import Any

from evaluation.failure_analysis import repair_hint_for_failures
from repository.evaluation_repository import EvaluationRepository


def explain_runs(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    round_id: str | None = None,
    run_id: str | None = None,
    failures_only: bool = False,
) -> dict[str, Any]:
    """Return human-readable run explanations from stored score breakdowns."""
    runs = evaluation_repository.list_runs(experiment_id=experiment_id, round_id=round_id)
    if run_id is not None:
        runs = [run for run in runs if run["run_id"] == run_id]
    explanations: list[dict[str, Any]] = []
    for run in runs:
        if failures_only and run.get("pass") is True:
            continue
        task = evaluation_repository.get_task(run["task_id"]) or {}
        score_breakdown = run.get("score_breakdown") or {}
        skill_retrieval = (run.get("debug_response") or {}).get("skill_retrieval") or {}
        operation_context_retrieval = (
            (run.get("debug_response") or {}).get("operation_context_retrieval") or {}
        )
        checks = [check for check in score_breakdown.get("checks") or [] if isinstance(check, dict)]
        failed_checks = [check for check in checks if not check.get("passed")]
        passed_checks = [check for check in checks if check.get("passed")]
        failure_types = list(run.get("failure_types") or [])
        explanations.append(
            {
                "run_id": run["run_id"],
                "task_id": run["task_id"],
                "round_id": run.get("round_id"),
                "agent_trace_id": (run.get("debug_response") or {}).get("trace_id"),
                "question": task.get("question"),
                "expected_operation": task.get("expected_operation"),
                "score": run.get("score"),
                "pass": run.get("pass"),
                "failure_types": failure_types,
                "repair_hint": repair_hint_for_failures(failure_types),
                "skill_retrieval": {
                    "enabled": bool(skill_retrieval.get("enabled")),
                    "strategy": skill_retrieval.get("strategy"),
                    "selected_skill_ids": list(skill_retrieval.get("selected_skill_ids") or []),
                },
                "operation_context_retrieval": {
                    "strategy": operation_context_retrieval.get("strategy"),
                    "embedding_dimensions": operation_context_retrieval.get("embedding_dimensions"),
                    "selected_context_ids": list(
                        operation_context_retrieval.get("selected_context_ids") or []
                    ),
                },
                "passed_checks": _compact_checks(passed_checks),
                "failed_checks": _compact_checks(failed_checks),
                "answer": (run.get("debug_response") or {}).get("answer"),
            }
        )
    return {
        "experiment_id": experiment_id,
        "round_id": round_id,
        "run_id": run_id,
        "failures_only": failures_only,
        "runs": explanations,
    }


def experiment_status(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
) -> dict[str, Any]:
    tasks = evaluation_repository.list_tasks(experiment_id=experiment_id)
    runs = evaluation_repository.list_runs(experiment_id=experiment_id)
    rounds = evaluation_repository.list_rounds(experiment_id=experiment_id)
    skills = evaluation_repository.list_skills(experiment_id=experiment_id)
    events = evaluation_repository.list_trace_events(experiment_id=experiment_id)
    task_status = Counter(str(task.get("status") or "unknown") for task in tasks)
    task_operations = Counter(str(task.get("expected_operation") or "unknown") for task in tasks)
    failure_distribution = Counter(
        failure_type
        for run in runs
        for failure_type in (run.get("failure_types") or [])
    )
    scored = [run for run in runs if run.get("score") is not None]
    passed = [run for run in runs if run.get("pass") is True]
    latest_round = rounds[-1] if rounds else None
    return {
        "experiment_id": experiment_id,
        "tasks": {
            "total": len(tasks),
            "by_status": dict(task_status),
            "by_operation": dict(task_operations),
        },
        "runs": {
            "total": len(runs),
            "scored": len(scored),
            "passed": len(passed),
            "success_rate": round(len(passed) / len(runs), 4) if runs else 0.0,
            "average_score": round(sum(float(run.get("score") or 0) for run in scored) / len(scored), 4)
            if scored
            else 0.0,
            "failure_distribution": dict(failure_distribution),
        },
        "rounds": {
            "total": len(rounds),
            "latest_round_id": latest_round.get("round_id") if latest_round else None,
            "latest_task_ids": latest_round.get("task_ids") if latest_round else [],
        },
        "skills": {
            "total": len(skills),
            "skill_ids": [skill["skill_id"] for skill in skills],
        },
        "trace": {
            "total_events": len(events),
            "by_stage": dict(Counter(str(event.get("stage") or "unknown") for event in events)),
        },
        "next_actions": _next_actions(tasks=tasks, runs=runs, rounds=rounds, skills=skills),
    }


def _compact_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "section": check.get("section"),
            "name": check.get("name"),
            "failure_type": check.get("failure_type"),
            "expected": check.get("expected"),
            "actual": check.get("actual"),
        }
        for check in checks
    ]


def _next_actions(
    *,
    tasks: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    rounds: list[dict[str, Any]],
    skills: list[dict[str, Any]],
) -> list[str]:
    if not tasks:
        return ["generate-tasks --limit 20"]
    if not rounds:
        return ["plan-next-round --batch-size 5"]
    latest_round = rounds[-1]
    latest_task_ids = set(latest_round.get("task_ids") or [])
    latest_runs = [run for run in runs if run.get("round_id") == latest_round.get("round_id")]
    if latest_task_ids and not latest_runs:
        return [f"run-round --round-id {latest_round['round_id']}"]
    unscored = [run for run in runs if run.get("score") is None]
    if unscored:
        return ["score-runs"]
    passed_runs = [run for run in runs if run.get("pass") is True]
    if passed_runs and not skills:
        return ["build-skills"]
    return ["explain-runs --failures-only", "plan-next-round --batch-size 5"]
