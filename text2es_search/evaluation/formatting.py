from __future__ import annotations

import json
from typing import Any


def format_cli_result(command: str, experiment_id: str, result: Any) -> str:
    if command == "status" and isinstance(result, dict):
        return _format_status(result)
    if command == "explain-runs" and isinstance(result, dict):
        return _format_explain_runs(result)
    if command == "export-metrics" and isinstance(result, dict):
        return _format_metrics(result)
    if command == "plan-next-round" and isinstance(result, dict):
        return _format_round(result)
    if command == "report" and isinstance(result, dict):
        return (
            f"Report written: {result.get('path')}\n"
            f"Experiment: {result.get('experiment_id')}\n"
            f"Runs included: {result.get('run_count', 0)}\n"
            f"Tasks included: {result.get('task_count', 0)}\n"
            f"Skills included: {result.get('skill_count', 0)}"
        )
    if command == "generate-tasks" and isinstance(result, dict):
        return _format_created("Generated tasks", result.get("created"), result.get("task_ids"))
    if command == "run-round" and isinstance(result, dict):
        return (
            _format_created("Created runs", result.get("runs"), result.get("run_ids"))
            + f"\nSkill memory: {result.get('skill_memory', 'off')} | top_k={result.get('skill_top_k', 3)}"
        )
    if command == "score-runs" and isinstance(result, dict):
        return _format_created("Scored runs", result.get("scored"), result.get("run_ids"))
    if command == "build-skills" and isinstance(result, dict):
        return _format_created("Built skills", result.get("skills"), result.get("skill_ids"))
    return json.dumps({"experiment_id": experiment_id, "result": result}, ensure_ascii=False, indent=2)


def _format_status(result: dict[str, Any]) -> str:
    lines = [f"Experiment: {result.get('experiment_id')}"]
    tasks = result.get("tasks") or {}
    runs = result.get("runs") or {}
    rounds = result.get("rounds") or {}
    skills = result.get("skills") or {}
    trace = result.get("trace") or {}
    lines.append("")
    lines.append(
        f"Tasks: {tasks.get('total', 0)} total | "
        f"status {_inline_counts(tasks.get('by_status') or {})} | "
        f"operations {_inline_counts(tasks.get('by_operation') or {})}"
    )
    lines.append(
        f"Runs: {runs.get('total', 0)} total | scored {runs.get('scored', 0)} | "
        f"passed {runs.get('passed', 0)} | success_rate {runs.get('success_rate', 0)} | "
        f"avg_score {runs.get('average_score', 0)}"
    )
    lines.append(f"Failures: {_inline_counts(runs.get('failure_distribution') or {}) or 'none'}")
    lines.append(
        f"Rounds: {rounds.get('total', 0)} total | latest {rounds.get('latest_round_id') or '-'}"
    )
    if rounds.get("latest_task_ids"):
        lines.append("Latest round tasks: " + ", ".join(rounds["latest_task_ids"]))
    lines.append(f"Skills: {skills.get('total', 0)} total")
    if skills.get("skill_ids"):
        lines.append("Skill IDs: " + ", ".join(skills["skill_ids"]))
    lines.append(f"Trace events: {trace.get('total_events', 0)}")
    lines.append("Trace stages: " + (_inline_counts(trace.get("by_stage") or {}) or "none"))
    next_actions = result.get("next_actions") or []
    if next_actions:
        lines.append("")
        lines.append("Suggested next commands:")
        lines.extend(f"  python -m evaluation.cli --experiment-id {result.get('experiment_id')} {item}" for item in next_actions)
    return "\n".join(lines)


def _format_explain_runs(result: dict[str, Any]) -> str:
    runs = result.get("runs") or []
    if not runs:
        return f"Experiment: {result.get('experiment_id')}\nNo runs matched."
    lines = [f"Experiment: {result.get('experiment_id')}", f"Runs: {len(runs)}"]
    for run in runs:
        status = "PASS" if run.get("pass") else "FAIL"
        lines.append("")
        lines.append(f"[{status}] {run.get('run_id')} | score={run.get('score')} | task={run.get('task_id')}")
        lines.append(f"Question: {run.get('question')}")
        lines.append(f"Expected operation: {run.get('expected_operation')}")
        if run.get("failure_types"):
            lines.append("Failure types: " + ", ".join(run["failure_types"]))
        if run.get("repair_hint"):
            lines.append("Repair hint: " + run["repair_hint"])
        retrieval = run.get("skill_retrieval") or {}
        if retrieval.get("enabled"):
            lines.append(
                "Skill retrieval: "
                + (", ".join(retrieval.get("selected_skill_ids") or []) or "enabled, no matching skills")
            )
        operation_retrieval = run.get("operation_context_retrieval") or {}
        if operation_retrieval.get("selected_context_ids"):
            lines.append(
                "Operation contexts: "
                + ", ".join(operation_retrieval["selected_context_ids"])
            )
        if run.get("failed_checks"):
            lines.append("Failed checks:")
            for check in run["failed_checks"]:
                lines.append(
                    f"  - {check.get('section')}.{check.get('name')} "
                    f"({check.get('failure_type')}): expected={_short_json(check.get('expected'))} "
                    f"actual={_short_json(check.get('actual'))}"
                )
        if run.get("passed_checks"):
            lines.append("Passed checks:")
            for check in run["passed_checks"]:
                lines.append(f"  - {check.get('section')}.{check.get('name')}")
        if run.get("answer"):
            lines.append("Answer: " + _truncate(str(run["answer"]), 300))
        if run.get("agent_trace_id"):
            lines.append("Agent trace: " + str(run["agent_trace_id"]))
    return "\n".join(lines)


def _format_metrics(result: dict[str, Any]) -> str:
    overall = result.get("overall") or {}
    lines = [f"Experiment: {result.get('experiment_id')}"]
    lines.append(
        f"Overall: runs={overall.get('run_count', 0)} scored={overall.get('scored_count', 0)} "
        f"passed={overall.get('pass_count', 0)} success_rate={overall.get('success_rate', 0)} "
        f"avg_score={overall.get('average_score', 0)}"
    )
    lines.append("Failures: " + (_inline_counts(overall.get("failure_distribution") or {}) or "none"))
    for item in result.get("rounds") or []:
        lines.append(
            f"Round {item.get('round_id')}: success_rate={item.get('success_rate', 0)} "
            f"avg_score={item.get('average_score', 0)} auc_prefix={item.get('success_rate_auc_prefix', 0)} "
            f"failures={_inline_counts(item.get('failure_distribution') or {}) or 'none'}"
        )
    lines.append(f"Skills: {result.get('skills', 0)}")
    return "\n".join(lines)


def _format_round(result: dict[str, Any]) -> str:
    strategy = result.get("strategy") or {}
    lines = [
        f"Created round: {result.get('round_id')}",
        f"Round index: {result.get('round_index')}",
        f"Task count: {len(result.get('task_ids') or [])}",
        "Failure distribution: " + (_inline_counts(strategy.get("failure_distribution") or {}) or "none"),
    ]
    if strategy.get("task_weights"):
        lines.append("Task weights:")
        for task_id, weight in strategy["task_weights"].items():
            lines.append(f"  - {task_id}: {weight}")
    return "\n".join(lines)


def _format_created(title: str, count: Any, ids: Any) -> str:
    lines = [f"{title}: {count or 0}"]
    for item in ids or []:
        lines.append(f"  - {item}")
    return "\n".join(lines)


def _inline_counts(counts: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def _short_json(value: Any) -> str:
    return _truncate(json.dumps(value, ensure_ascii=False, sort_keys=True), 180)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)] + "..."
