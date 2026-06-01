from __future__ import annotations

from pathlib import Path
from typing import Any

from evaluation.inspection import experiment_status, explain_runs
from repository.evaluation_repository import EvaluationRepository


def write_markdown_report(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    output_path: Path,
    round_id: str | None = None,
) -> dict[str, Any]:
    status = experiment_status(
        evaluation_repository=evaluation_repository,
        experiment_id=experiment_id,
    )
    explanations = explain_runs(
        evaluation_repository=evaluation_repository,
        experiment_id=experiment_id,
        round_id=round_id,
    )
    tasks = evaluation_repository.list_tasks(experiment_id=experiment_id)
    rounds = evaluation_repository.list_rounds(experiment_id=experiment_id)
    skills = evaluation_repository.list_skills(experiment_id=experiment_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        _render_report(
            status=status,
            explanations=explanations,
            tasks=tasks,
            rounds=rounds,
            skills=skills,
        ),
        encoding="utf-8",
    )
    evaluation_repository.add_trace_event(
        experiment_id=experiment_id,
        round_id=round_id,
        stage="local_report",
        status="completed",
        output_payload={"path": str(output_path)},
    )
    return {
        "path": str(output_path),
        "experiment_id": experiment_id,
        "round_id": round_id,
        "run_count": len(explanations.get("runs") or []),
        "task_count": len(tasks),
        "skill_count": len(skills),
    }


def _render_report(
    *,
    status: dict[str, Any],
    explanations: dict[str, Any],
    tasks: list[dict[str, Any]],
    rounds: list[dict[str, Any]],
    skills: list[dict[str, Any]],
) -> str:
    lines: list[str] = []
    experiment_id = status.get("experiment_id")
    lines.append(f"# Text2ES Evaluation Report: {experiment_id}")
    lines.append("")
    lines.append("## Summary")
    runs = status.get("runs") or {}
    task_status = status.get("tasks") or {}
    lines.append("")
    lines.append(f"- Tasks: {task_status.get('total', 0)}")
    lines.append(f"- Runs: {runs.get('total', 0)}")
    lines.append(f"- Scored runs: {runs.get('scored', 0)}")
    lines.append(f"- Passed runs: {runs.get('passed', 0)}")
    lines.append(f"- Success rate: {runs.get('success_rate', 0)}")
    lines.append(f"- Average score: {runs.get('average_score', 0)}")
    lines.append(f"- Failures: {_inline_counts(runs.get('failure_distribution') or {}) or 'none'}")
    lines.append("")
    lines.append("## Suggested Next Commands")
    lines.append("")
    for command in status.get("next_actions") or []:
        lines.append(f"```bash\npython -m evaluation.cli --experiment-id {experiment_id} {command}\n```")
    lines.append("")
    lines.append("## Rounds")
    lines.append("")
    if rounds:
        lines.append("| Round | Index | Task Count |")
        lines.append("|---|---:|---:|")
        for item in rounds:
            lines.append(
                f"| `{item.get('round_id')}` | {item.get('round_index')} | {len(item.get('task_ids') or [])} |"
            )
    else:
        lines.append("No rounds yet.")
    lines.append("")
    lines.append("## Run Explanations")
    lines.append("")
    for run in explanations.get("runs") or []:
        status_label = "PASS" if run.get("pass") else "FAIL"
        lines.append(f"### {status_label} `{run.get('run_id')}`")
        lines.append("")
        lines.append(f"- Task: `{run.get('task_id')}`")
        lines.append(f"- Score: {run.get('score')}")
        lines.append(f"- Question: {run.get('question')}")
        lines.append(f"- Expected operation: `{run.get('expected_operation')}`")
        lines.append(f"- Agent trace: `{run.get('agent_trace_id')}`")
        if run.get("failure_types"):
            lines.append(f"- Failure types: {_inline_counts({item: 1 for item in run['failure_types']})}")
        if run.get("repair_hint"):
            lines.append(f"- Repair hint: {run.get('repair_hint')}")
        retrieval = run.get("skill_retrieval") or {}
        if retrieval.get("enabled"):
            selected_skills = retrieval.get("selected_skill_ids") or []
            lines.append(
                "- Skill retrieval: "
                + (", ".join(f"`{item}`" for item in selected_skills) or "enabled, no matching skills")
            )
        operation_retrieval = run.get("operation_context_retrieval") or {}
        selected_contexts = operation_retrieval.get("selected_context_ids") or []
        if selected_contexts:
            lines.append(
                "- Operation contexts: "
                + ", ".join(f"`{item}`" for item in selected_contexts)
            )
        if run.get("failed_checks"):
            lines.append("")
            lines.append("Failed checks:")
            lines.append("")
            lines.append("| Check | Failure | Expected | Actual |")
            lines.append("|---|---|---|---|")
            for check in run["failed_checks"]:
                lines.append(
                    f"| `{check.get('section')}.{check.get('name')}` | "
                    f"`{check.get('failure_type')}` | "
                    f"{_cell(check.get('expected'))} | {_cell(check.get('actual'))} |"
                )
        if run.get("passed_checks"):
            lines.append("")
            lines.append("Passed checks:")
            lines.append("")
            for check in run["passed_checks"]:
                lines.append(f"- `{check.get('section')}.{check.get('name')}`")
        if run.get("answer"):
            lines.append("")
            lines.append("Answer:")
            lines.append("")
            lines.append(f"> {_escape_blockquote(str(run.get('answer')))}")
        lines.append("")
    lines.append("## Task Bank")
    lines.append("")
    if tasks:
        lines.append("| Task | Operation | Difficulty | Status | Question |")
        lines.append("|---|---|---:|---|---|")
        for task in tasks:
            lines.append(
                f"| `{task.get('task_id')}` | `{task.get('expected_operation')}` | "
                f"{task.get('difficulty')} | `{task.get('status')}` | {_escape_table(task.get('question'))} |"
            )
    else:
        lines.append("No tasks yet.")
    lines.append("")
    lines.append("## Skill Library")
    lines.append("")
    if skills:
        lines.append("| Skill | Operation | Examples |")
        lines.append("|---|---|---|")
        for skill in skills:
            lines.append(
                f"| `{skill.get('skill_id')}` | `{skill.get('operation')}` | "
                f"{', '.join(f'`{item}`' for item in skill.get('example_task_ids') or [])} |"
            )
    else:
        lines.append("No skills yet.")
    lines.append("")
    return "\n".join(lines)


def _inline_counts(counts: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def _cell(value: Any) -> str:
    return _escape_table(str(value))


def _escape_table(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _escape_blockquote(value: str) -> str:
    return value.replace("\n", "\n> ")
