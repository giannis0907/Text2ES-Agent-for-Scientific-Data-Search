from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from evaluation.curriculum import export_metrics, plan_next_round
from evaluation.formatting import format_cli_result
from evaluation.generation import generate_tasks
from evaluation.inspection import experiment_status, explain_runs
from evaluation.reporting import write_markdown_report
from evaluation.runner import run_tasks
from evaluation.scoring import score_runs
from evaluation.skill_memory import build_skills_from_passed_runs
from infrastructure.config import get_settings
from infrastructure.container import AppContainer
from domain.errors import AppError
from repository.evaluation_repository import new_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Traceable Text2ES curriculum evaluation CLI")
    parser.add_argument("--experiment-id", default=None)
    parser.add_argument("--output", choices=["text", "json"], default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)
    output_parent = argparse.ArgumentParser(add_help=False)
    output_parent.add_argument("--output", choices=["text", "json"], default=None)

    generate_parser = subparsers.add_parser("generate-tasks", parents=[output_parent])
    generate_parser.add_argument("--limit", type=int, default=50)
    generate_parser.add_argument("--index", default=None)

    run_parser = subparsers.add_parser("run-round", parents=[output_parent])
    run_parser.add_argument("--round-id", default=None)
    run_parser.add_argument("--limit", type=int, default=None)
    run_parser.add_argument("--max-reflection-rounds", type=int, default=1)
    run_parser.add_argument("--agent-version", default="text2es-agent")
    run_parser.add_argument("--skill-memory", choices=["off", "on"], default="off")
    run_parser.add_argument("--skill-top-k", type=int, default=3)

    score_parser = subparsers.add_parser("score-runs", parents=[output_parent])
    score_parser.add_argument("--round-id", default=None)
    score_parser.add_argument("--all", action="store_true")

    skills_parser = subparsers.add_parser("build-skills", parents=[output_parent])
    skills_parser.add_argument("--round-id", default=None)

    next_parser = subparsers.add_parser("plan-next-round", parents=[output_parent])
    next_parser.add_argument("--batch-size", type=int, default=10)
    next_parser.add_argument("--seed", type=int, default=13)
    next_parser.add_argument("--replay-ratio", type=float, default=0.2)
    next_parser.add_argument("--round-index", type=int, default=None)

    subparsers.add_parser("export-metrics", parents=[output_parent])

    explain_parser = subparsers.add_parser("explain-runs", parents=[output_parent])
    explain_parser.add_argument("--round-id", default=None)
    explain_parser.add_argument("--run-id", default=None)
    explain_parser.add_argument("--failures-only", action="store_true")

    subparsers.add_parser("status", parents=[output_parent])

    report_parser = subparsers.add_parser("report", parents=[output_parent])
    report_parser.add_argument("--round-id", default=None)
    report_parser.add_argument("--output-path", default=None)

    args = parser.parse_args()
    settings = get_settings()
    try:
        container = AppContainer(settings)
    except AppError as exc:
        raise SystemExit(_startup_error_message(exc)) from exc
    experiment_id = args.experiment_id or new_id("exp")
    repo = container.evaluation_repository
    repo.add_trace_event(
        experiment_id=experiment_id,
        stage=f"cli_{args.command}",
        status="started",
        input_payload=vars(args),
    )
    try:
        result = _run_command(args, container, experiment_id)
    except AppError as exc:
        repo.add_trace_event(
            experiment_id=experiment_id,
            stage=f"cli_{args.command}",
            status="failed",
            input_payload=vars(args),
            reason_payload=exc.to_dict(),
        )
        raise SystemExit(_runtime_error_message(exc, container)) from exc
    repo.add_trace_event(
        experiment_id=experiment_id,
        stage=f"cli_{args.command}",
        status="completed",
        output_payload=_compact_result(result),
    )
    output_mode = args.output or "text"
    if output_mode == "json":
        print(json.dumps({"experiment_id": experiment_id, "result": result}, ensure_ascii=False, indent=2))
    else:
        print(format_cli_result(args.command, experiment_id, result))


def _run_command(args: argparse.Namespace, container: AppContainer, experiment_id: str) -> Any:
    repo = container.evaluation_repository
    if args.command == "generate-tasks":
        index = args.index or container.settings.text2es_allowed_es_indices[0]
        tasks = generate_tasks(
            evaluation_repository=repo,
            index_repository=container.index_repository,
            template_index_repository=container.template_index_repository,
            experiment_id=experiment_id,
            index=index,
            limit=args.limit,
        )
        return {"created": len(tasks), "task_ids": [task["task_id"] for task in tasks]}
    if args.command == "run-round":
        runs = run_tasks(
            evaluation_repository=repo,
            text2es_agent_service=container.text2es_agent_service,
            experiment_id=experiment_id,
            round_id=args.round_id,
            limit=args.limit,
            agent_version=args.agent_version,
            max_reflection_rounds=args.max_reflection_rounds,
            use_skill_memory=args.skill_memory == "on",
            skill_top_k=args.skill_top_k,
        )
        return {
            "runs": len(runs),
            "run_ids": [run["run_id"] for run in runs],
            "skill_memory": args.skill_memory,
            "skill_top_k": args.skill_top_k,
        }
    if args.command == "score-runs":
        runs = score_runs(
            evaluation_repository=repo,
            experiment_id=experiment_id,
            round_id=args.round_id,
            unscored_only=not args.all,
        )
        return {"scored": len(runs), "run_ids": [run["run_id"] for run in runs]}
    if args.command == "build-skills":
        skills = build_skills_from_passed_runs(
            evaluation_repository=repo,
            experiment_id=experiment_id,
            round_id=args.round_id,
        )
        return {"skills": len(skills), "skill_ids": [skill["skill_id"] for skill in skills]}
    if args.command == "plan-next-round":
        round_payload = plan_next_round(
            evaluation_repository=repo,
            experiment_id=experiment_id,
            batch_size=args.batch_size,
            seed=args.seed,
            replay_ratio=args.replay_ratio,
            round_index=args.round_index,
        )
        return round_payload
    if args.command == "export-metrics":
        return export_metrics(evaluation_repository=repo, experiment_id=experiment_id)
    if args.command == "explain-runs":
        return explain_runs(
            evaluation_repository=repo,
            experiment_id=experiment_id,
            round_id=args.round_id,
            run_id=args.run_id,
            failures_only=args.failures_only,
        )
    if args.command == "status":
        return experiment_status(evaluation_repository=repo, experiment_id=experiment_id)
    if args.command == "report":
        output_path = Path(args.output_path) if args.output_path else _default_report_path(experiment_id)
        return write_markdown_report(
            evaluation_repository=repo,
            experiment_id=experiment_id,
            output_path=output_path,
            round_id=args.round_id,
        )
    raise SystemExit(f"Unsupported command: {args.command}")


def _compact_result(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        compact = dict(result)
        if "rounds" in compact:
            compact["round_count"] = len(compact.get("rounds") or [])
            compact.pop("rounds", None)
        return compact
    return {"value": result}


def _default_report_path(experiment_id: str) -> Path:
    return Path.cwd() / "runtime" / "evaluation_reports" / f"{experiment_id}_report.md"


def _startup_error_message(exc: AppError) -> str:
    message = exc.message
    if "elasticsearch package is not installed" in message:
        return (
            "Cannot start evaluation CLI because the current Python environment does not "
            "have the Elasticsearch client installed.\n\n"
            "Install project dependencies in this same environment:\n"
            "  cd /Users/giannis/Text2ES/text2es_search\n"
            "  python -m pip install -r requirements.txt\n\n"
            "Then rerun the command. For real task discovery, keep USE_IN_MEMORY_INDEX=false "
            "and point ES_URL/ES_INDEX_NAME at the imported Elasticsearch index."
        )
    return f"Cannot start evaluation CLI: {message}"


def _runtime_error_message(exc: AppError, container: AppContainer) -> str:
    if exc.message == "Failed to search Elasticsearch with DSL":
        reason = str(exc.details.get("reason") or "")
        index_name = exc.details.get("index_name") or container.settings.es_index_name
        if "Connection refused" in reason or "Failed to establish a new connection" in reason:
            return (
                "Cannot generate evaluation tasks because Elasticsearch is not reachable.\n\n"
                f"Configured ES_URL: {container.settings.es_url}\n"
                f"Configured index: {index_name}\n\n"
                "Start Elasticsearch, then import/index data before running task discovery:\n"
                "  cd /Users/giannis/Text2ES/text2es_search\n"
                "  docker compose up -d elasticsearch\n"
                "  curl -fsS http://127.0.0.1:9200\n\n"
                "If Elasticsearch is running elsewhere, set ES_URL and ES_INDEX_NAME for this CLI process."
            )
        return (
            "Cannot generate evaluation tasks because Elasticsearch search failed.\n\n"
            f"Configured ES_URL: {container.settings.es_url}\n"
            f"Configured index: {index_name}\n"
            f"Reason: {reason}"
        )
    return f"Evaluation CLI command failed: {exc.message}"


if __name__ == "__main__":
    main()
