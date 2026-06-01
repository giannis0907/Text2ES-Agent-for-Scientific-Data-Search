from __future__ import annotations

import random
from collections import Counter
from typing import Any

from repository.evaluation_repository import EvaluationRepository, new_id


FAILURE_TAG_HINTS = {
    "missing_template_field_constraint": "template_field",
    "attachment_filter_failure": "attachment_filter",
    "missing_file_extension_constraint": "attachment_filter",
    "wrong_aggregation": "aggregation",
    "missing_expected_records": "record_search",
    "empty_results": "record_search",
}


def plan_next_round(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    batch_size: int = 10,
    seed: int = 13,
    replay_ratio: float = 0.2,
    round_index: int | None = None,
) -> dict[str, Any]:
    runs = evaluation_repository.list_runs(experiment_id=experiment_id)
    failure_distribution = Counter(
        failure_type
        for run in runs
        for failure_type in (run.get("failure_types") or [])
    )
    all_tasks = evaluation_repository.list_tasks(experiment_id=experiment_id)
    completed_task_ids = {run["task_id"] for run in runs}
    pending = [task for task in all_tasks if task["task_id"] not in completed_task_ids]
    replay = [task for task in all_tasks if task["task_id"] in completed_task_ids]
    rng = random.Random(seed)
    replay_count = min(len(replay), int(max(0, batch_size) * replay_ratio))
    new_count = max(0, batch_size - replay_count)
    selected = [
        *_weighted_sample(pending, new_count, failure_distribution, rng),
        *_weighted_sample(replay, replay_count, failure_distribution, rng),
    ]
    task_ids = [task["task_id"] for task in selected]
    round_number = round_index or _next_round_index(evaluation_repository, experiment_id)
    strategy = {
        "type": "failure_driven_weighted_sampling",
        "seed": seed,
        "batch_size": batch_size,
        "replay_ratio": replay_ratio,
        "failure_distribution": dict(failure_distribution),
        "task_weights": {
            task["task_id"]: _task_weight(task, failure_distribution)
            for task in selected
        },
    }
    round_payload = evaluation_repository.create_round(
        {
            "round_id": new_id("round"),
            "experiment_id": experiment_id,
            "round_index": round_number,
            "strategy": strategy,
            "task_ids": task_ids,
            "metrics": {},
        }
    )
    evaluation_repository.add_trace_event(
        experiment_id=experiment_id,
        round_id=round_payload["round_id"],
        stage="curriculum_sampling",
        status="completed",
        input_payload={
            "batch_size": batch_size,
            "seed": seed,
            "replay_ratio": replay_ratio,
        },
        output_payload={"round_id": round_payload["round_id"], "task_ids": task_ids},
        reason_payload=strategy,
    )
    return round_payload


def export_metrics(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
) -> dict[str, Any]:
    rounds = evaluation_repository.list_rounds(experiment_id=experiment_id)
    runs = evaluation_repository.list_runs(experiment_id=experiment_id)
    runs_by_round: dict[str | None, list[dict[str, Any]]] = {}
    for run in runs:
        runs_by_round.setdefault(run.get("round_id"), []).append(run)
    round_metrics = []
    cumulative_success = 0.0
    for index, round_payload in enumerate(rounds, start=1):
        round_runs = runs_by_round.get(round_payload["round_id"], [])
        metrics = _metrics_for_runs(round_runs)
        cumulative_success += metrics["success_rate"]
        metrics["success_rate_auc_prefix"] = round(cumulative_success / index, 4)
        round_metrics.append({"round_id": round_payload["round_id"], **metrics})
    overall = _metrics_for_runs(runs)
    payload = {
        "experiment_id": experiment_id,
        "overall": overall,
        "rounds": round_metrics,
        "skills": len(evaluation_repository.list_skills(experiment_id=experiment_id)),
    }
    evaluation_repository.add_trace_event(
        experiment_id=experiment_id,
        stage="learning_curve_metrics",
        status="completed",
        output_payload=payload,
    )
    return payload


def _weighted_sample(
    tasks: list[dict[str, Any]],
    count: int,
    failure_distribution: Counter,
    rng: random.Random,
) -> list[dict[str, Any]]:
    remaining = list(tasks)
    selected: list[dict[str, Any]] = []
    for _ in range(min(count, len(remaining))):
        weights = [_task_weight(task, failure_distribution) for task in remaining]
        total = sum(weights)
        threshold = rng.uniform(0, total)
        cursor = 0.0
        chosen_index = 0
        for index, weight in enumerate(weights):
            cursor += weight
            if cursor >= threshold:
                chosen_index = index
                break
        selected.append(remaining.pop(chosen_index))
    return selected


def _task_weight(task: dict[str, Any], failure_distribution: Counter) -> float:
    tags = set(task.get("tags") or [])
    weight = 1.0
    for failure_type, count in failure_distribution.items():
        hinted_tag = FAILURE_TAG_HINTS.get(failure_type)
        if hinted_tag and hinted_tag in tags:
            weight += float(count)
    weight += max(0, int(task.get("difficulty") or 1) - 1) * 0.1
    return round(weight, 4)


def _next_round_index(evaluation_repository: EvaluationRepository, experiment_id: str) -> int:
    rounds = evaluation_repository.list_rounds(experiment_id=experiment_id)
    if not rounds:
        return 1
    return max(int(item.get("round_index") or 0) for item in rounds) + 1


def _metrics_for_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(runs)
    passed = sum(1 for run in runs if run.get("pass") is True)
    scored = [run for run in runs if run.get("score") is not None]
    failures = Counter(
        failure_type
        for run in runs
        for failure_type in (run.get("failure_types") or [])
    )
    return {
        "run_count": total,
        "scored_count": len(scored),
        "pass_count": passed,
        "success_rate": round(passed / total, 4) if total else 0.0,
        "average_score": round(sum(float(run.get("score") or 0) for run in scored) / len(scored), 4)
        if scored
        else 0.0,
        "failure_distribution": dict(failures),
    }
