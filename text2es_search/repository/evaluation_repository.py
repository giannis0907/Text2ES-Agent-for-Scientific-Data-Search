from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from infrastructure.sqlite_db import SqliteDB


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class EvaluationRepository:
    """Persistence for traceable curriculum-evaluation artifacts."""

    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._tasks: dict[str, dict[str, Any]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._skills: dict[str, dict[str, Any]] = {}
        self._rounds: dict[str, dict[str, Any]] = {}
        self._events: list[dict[str, Any]] = []

    def add_trace_event(
        self,
        *,
        experiment_id: str,
        stage: str,
        status: str,
        round_id: str | None = None,
        task_id: str | None = None,
        run_id: str | None = None,
        agent_trace_id: str | None = None,
        input_payload: dict[str, Any] | None = None,
        output_payload: dict[str, Any] | None = None,
        reason_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "event_id": new_id("event"),
            "experiment_id": experiment_id,
            "round_id": round_id,
            "task_id": task_id,
            "run_id": run_id,
            "agent_trace_id": agent_trace_id,
            "stage": stage,
            "status": status,
            "input": input_payload or {},
            "output": output_payload or {},
            "reason": reason_payload or {},
        }
        if self._db:
            self._db.execute(
                """
                INSERT INTO trace_events(
                    event_id, experiment_id, round_id, task_id, run_id, agent_trace_id,
                    stage, status, input_json, output_json, reason_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["event_id"],
                    experiment_id,
                    round_id,
                    task_id,
                    run_id,
                    agent_trace_id,
                    stage,
                    status,
                    _dumps(input_payload or {}),
                    _dumps(output_payload or {}),
                    _dumps(reason_payload or {}),
                ),
            )
            return event
        self._events.append(copy.deepcopy(event))
        return copy.deepcopy(event)

    def create_task(self, task: dict[str, Any]) -> dict[str, Any]:
        task_id = str(task.get("task_id") or new_id("task"))
        payload = {
            "task_id": task_id,
            "experiment_id": str(task["experiment_id"]),
            "question": str(task["question"]),
            "expected_operation": str(task["expected_operation"]),
            "expected_constraints": list(task.get("expected_constraints") or []),
            "expected_result": dict(task.get("expected_result") or {}),
            "oracle": dict(task.get("oracle") or {}),
            "tags": list(task.get("tags") or []),
            "difficulty": int(task.get("difficulty") or 1),
            "status": str(task.get("status") or "pending"),
        }
        if self._db:
            self._db.execute(
                """
                INSERT INTO task_bank(
                    task_id, experiment_id, question, expected_operation,
                    expected_constraints_json, expected_result_json, oracle_json,
                    tags_json, difficulty, status, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(task_id) DO UPDATE SET
                    question = excluded.question,
                    expected_operation = excluded.expected_operation,
                    expected_constraints_json = excluded.expected_constraints_json,
                    expected_result_json = excluded.expected_result_json,
                    oracle_json = excluded.oracle_json,
                    tags_json = excluded.tags_json,
                    difficulty = excluded.difficulty,
                    status = excluded.status,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    payload["task_id"],
                    payload["experiment_id"],
                    payload["question"],
                    payload["expected_operation"],
                    _dumps(payload["expected_constraints"]),
                    _dumps(payload["expected_result"]),
                    _dumps(payload["oracle"]),
                    _dumps(payload["tags"]),
                    payload["difficulty"],
                    payload["status"],
                ),
            )
            return payload
        self._tasks[task_id] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        if self._db:
            row = self._db.fetchone("SELECT * FROM task_bank WHERE task_id = ?", (task_id,))
            return _task_from_row(row) if row else None
        task = self._tasks.get(task_id)
        return copy.deepcopy(task) if task else None

    def list_tasks(
        self,
        *,
        experiment_id: str,
        status: str | None = None,
        task_ids: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if self._db:
            clauses = ["experiment_id = ?"]
            params: list[Any] = [experiment_id]
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            if task_ids:
                placeholders = ", ".join("?" for _ in task_ids)
                clauses.append(f"task_id IN ({placeholders})")
                params.extend(task_ids)
            sql = f"""
                SELECT *
                FROM task_bank
                WHERE {' AND '.join(clauses)}
                ORDER BY difficulty, created_at, task_id
            """
            if limit is not None:
                sql += " LIMIT ?"
                params.append(max(0, int(limit)))
            return [_task_from_row(row) for row in self._db.fetchall(sql, tuple(params))]
        tasks = [
            copy.deepcopy(task)
            for task in self._tasks.values()
            if task["experiment_id"] == experiment_id
            and (status is None or task["status"] == status)
            and (not task_ids or task["task_id"] in set(task_ids))
        ]
        tasks.sort(key=lambda item: (item.get("difficulty") or 0, item.get("task_id") or ""))
        return tasks[:limit] if limit is not None else tasks

    def update_task_status(self, task_id: str, status: str) -> None:
        if self._db:
            self._db.execute(
                "UPDATE task_bank SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?",
                (status, task_id),
            )
            return
        if task_id in self._tasks:
            self._tasks[task_id]["status"] = status

    def create_run(self, run: dict[str, Any]) -> dict[str, Any]:
        run_id = str(run.get("run_id") or new_id("run"))
        payload = {
            "run_id": run_id,
            "experiment_id": str(run["experiment_id"]),
            "round_id": run.get("round_id"),
            "task_id": str(run["task_id"]),
            "agent_version": run.get("agent_version") or "text2es-agent",
            "debug_response": dict(run.get("debug_response") or {}),
            "score": run.get("score"),
            "pass": run.get("pass"),
            "score_breakdown": run.get("score_breakdown"),
            "failure_types": list(run.get("failure_types") or []),
        }
        if self._db:
            self._db.execute(
                """
                INSERT INTO task_runs(
                    run_id, experiment_id, round_id, task_id, agent_version,
                    debug_response_json, score, pass, score_breakdown_json,
                    failure_types_json, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(run_id) DO UPDATE SET
                    debug_response_json = excluded.debug_response_json,
                    score = excluded.score,
                    pass = excluded.pass,
                    score_breakdown_json = excluded.score_breakdown_json,
                    failure_types_json = excluded.failure_types_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    run_id,
                    payload["experiment_id"],
                    payload["round_id"],
                    payload["task_id"],
                    payload["agent_version"],
                    _dumps(payload["debug_response"]),
                    payload["score"],
                    _nullable_bool_int(payload["pass"]),
                    _dumps(payload["score_breakdown"]) if payload["score_breakdown"] is not None else None,
                    _dumps(payload["failure_types"]),
                ),
            )
            return payload
        self._runs[run_id] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def update_run_score(
        self,
        *,
        run_id: str,
        score: float,
        passed: bool,
        score_breakdown: dict[str, Any],
        failure_types: list[str],
    ) -> None:
        if self._db:
            self._db.execute(
                """
                UPDATE task_runs
                SET score = ?, pass = ?, score_breakdown_json = ?,
                    failure_types_json = ?, updated_at = CURRENT_TIMESTAMP
                WHERE run_id = ?
                """,
                (score, _nullable_bool_int(passed), _dumps(score_breakdown), _dumps(failure_types), run_id),
            )
            return
        if run_id in self._runs:
            self._runs[run_id].update(
                {
                    "score": score,
                    "pass": passed,
                    "score_breakdown": copy.deepcopy(score_breakdown),
                    "failure_types": list(failure_types),
                }
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        if self._db:
            row = self._db.fetchone("SELECT * FROM task_runs WHERE run_id = ?", (run_id,))
            return _run_from_row(row) if row else None
        run = self._runs.get(run_id)
        return copy.deepcopy(run) if run else None

    def list_runs(
        self,
        *,
        experiment_id: str,
        round_id: str | None = None,
        task_id: str | None = None,
        unscored_only: bool = False,
        passed_only: bool = False,
    ) -> list[dict[str, Any]]:
        if self._db:
            clauses = ["experiment_id = ?"]
            params: list[Any] = [experiment_id]
            if round_id is not None:
                clauses.append("round_id = ?")
                params.append(round_id)
            if task_id is not None:
                clauses.append("task_id = ?")
                params.append(task_id)
            if unscored_only:
                clauses.append("score IS NULL")
            if passed_only:
                clauses.append("pass = 1")
            rows = self._db.fetchall(
                f"""
                SELECT *
                FROM task_runs
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at, run_id
                """,
                tuple(params),
            )
            return [_run_from_row(row) for row in rows]
        runs = [
            copy.deepcopy(run)
            for run in self._runs.values()
            if run["experiment_id"] == experiment_id
            and (round_id is None or run.get("round_id") == round_id)
            and (task_id is None or run.get("task_id") == task_id)
            and (not unscored_only or run.get("score") is None)
            and (not passed_only or run.get("pass") is True)
        ]
        runs.sort(key=lambda item: item["run_id"])
        return runs

    def upsert_skill(self, skill: dict[str, Any]) -> dict[str, Any]:
        skill_id = str(skill.get("skill_id") or new_id("skill"))
        existing = self.get_skill(skill_id)
        example_task_ids = list(skill.get("example_task_ids") or [])
        if existing:
            example_task_ids = _dedupe([*existing.get("example_task_ids", []), *example_task_ids])
        payload = {
            "skill_id": skill_id,
            "experiment_id": str(skill["experiment_id"]),
            "skill_name": str(skill["skill_name"]),
            "question_pattern": str(skill["question_pattern"]),
            "operation": str(skill["operation"]),
            "constraints_pattern": list(skill.get("constraints_pattern") or []),
            "successful_trace": dict(skill.get("successful_trace") or {}),
            "example_task_ids": example_task_ids,
            "tags": list(skill.get("tags") or []),
        }
        if self._db:
            self._db.execute(
                """
                INSERT INTO skill_library(
                    skill_id, experiment_id, skill_name, question_pattern, operation,
                    constraints_pattern_json, successful_trace_json,
                    example_task_ids_json, tags_json, updated_at
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(skill_id) DO UPDATE SET
                    question_pattern = excluded.question_pattern,
                    constraints_pattern_json = excluded.constraints_pattern_json,
                    successful_trace_json = excluded.successful_trace_json,
                    example_task_ids_json = excluded.example_task_ids_json,
                    tags_json = excluded.tags_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    payload["skill_id"],
                    payload["experiment_id"],
                    payload["skill_name"],
                    payload["question_pattern"],
                    payload["operation"],
                    _dumps(payload["constraints_pattern"]),
                    _dumps(payload["successful_trace"]),
                    _dumps(payload["example_task_ids"]),
                    _dumps(payload["tags"]),
                ),
            )
            return payload
        self._skills[skill_id] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def get_skill(self, skill_id: str) -> dict[str, Any] | None:
        if self._db:
            row = self._db.fetchone("SELECT * FROM skill_library WHERE skill_id = ?", (skill_id,))
            return _skill_from_row(row) if row else None
        skill = self._skills.get(skill_id)
        return copy.deepcopy(skill) if skill else None

    def list_skills(self, *, experiment_id: str) -> list[dict[str, Any]]:
        if self._db:
            rows = self._db.fetchall(
                "SELECT * FROM skill_library WHERE experiment_id = ? ORDER BY created_at, skill_id",
                (experiment_id,),
            )
            return [_skill_from_row(row) for row in rows]
        return [
            copy.deepcopy(skill)
            for skill in self._skills.values()
            if skill["experiment_id"] == experiment_id
        ]

    def create_round(self, round_payload: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "round_id": str(round_payload.get("round_id") or new_id("round")),
            "experiment_id": str(round_payload["experiment_id"]),
            "round_index": int(round_payload.get("round_index") or 1),
            "strategy": dict(round_payload.get("strategy") or {}),
            "task_ids": list(round_payload.get("task_ids") or []),
            "metrics": dict(round_payload.get("metrics") or {}),
        }
        if self._db:
            self._db.execute(
                """
                INSERT INTO curriculum_rounds(
                    round_id, experiment_id, round_index, strategy_json, task_ids_json, metrics_json
                )
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(round_id) DO UPDATE SET
                    strategy_json = excluded.strategy_json,
                    task_ids_json = excluded.task_ids_json,
                    metrics_json = excluded.metrics_json
                """,
                (
                    payload["round_id"],
                    payload["experiment_id"],
                    payload["round_index"],
                    _dumps(payload["strategy"]),
                    _dumps(payload["task_ids"]),
                    _dumps(payload["metrics"]),
                ),
            )
            return payload
        self._rounds[payload["round_id"]] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def list_rounds(self, *, experiment_id: str) -> list[dict[str, Any]]:
        if self._db:
            rows = self._db.fetchall(
                """
                SELECT *
                FROM curriculum_rounds
                WHERE experiment_id = ?
                ORDER BY round_index, created_at
                """,
                (experiment_id,),
            )
            return [_round_from_row(row) for row in rows]
        rounds = [
            copy.deepcopy(item)
            for item in self._rounds.values()
            if item["experiment_id"] == experiment_id
        ]
        rounds.sort(key=lambda item: (item["round_index"], item["round_id"]))
        return rounds

    def get_round(self, round_id: str) -> dict[str, Any] | None:
        if self._db:
            row = self._db.fetchone("SELECT * FROM curriculum_rounds WHERE round_id = ?", (round_id,))
            return _round_from_row(row) if row else None
        item = self._rounds.get(round_id)
        return copy.deepcopy(item) if item else None

    def latest_round(self, *, experiment_id: str) -> dict[str, Any] | None:
        rounds = self.list_rounds(experiment_id=experiment_id)
        return rounds[-1] if rounds else None

    def list_trace_events(
        self,
        *,
        experiment_id: str,
        run_id: str | None = None,
        task_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if self._db:
            clauses = ["experiment_id = ?"]
            params: list[Any] = [experiment_id]
            if run_id is not None:
                clauses.append("run_id = ?")
                params.append(run_id)
            if task_id is not None:
                clauses.append("task_id = ?")
                params.append(task_id)
            rows = self._db.fetchall(
                f"""
                SELECT *
                FROM trace_events
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at, event_id
                """,
                tuple(params),
            )
            return [_event_from_row(row) for row in rows]
        return [
            copy.deepcopy(event)
            for event in self._events
            if event["experiment_id"] == experiment_id
            and (run_id is None or event.get("run_id") == run_id)
            and (task_id is None or event.get("task_id") == task_id)
        ]


def _task_from_row(row: Any) -> dict[str, Any]:
    return {
        "task_id": row["task_id"],
        "experiment_id": row["experiment_id"],
        "question": row["question"],
        "expected_operation": row["expected_operation"],
        "expected_constraints": _loads(row["expected_constraints_json"], []),
        "expected_result": _loads(row["expected_result_json"], {}),
        "oracle": _loads(row["oracle_json"], {}),
        "tags": _loads(row["tags_json"], []),
        "difficulty": int(row["difficulty"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _run_from_row(row: Any) -> dict[str, Any]:
    return {
        "run_id": row["run_id"],
        "experiment_id": row["experiment_id"],
        "round_id": row["round_id"],
        "task_id": row["task_id"],
        "agent_version": row["agent_version"],
        "debug_response": _loads(row["debug_response_json"], {}),
        "score": row["score"],
        "pass": None if row["pass"] is None else bool(row["pass"]),
        "score_breakdown": _loads(row["score_breakdown_json"], None),
        "failure_types": _loads(row["failure_types_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _skill_from_row(row: Any) -> dict[str, Any]:
    return {
        "skill_id": row["skill_id"],
        "experiment_id": row["experiment_id"],
        "skill_name": row["skill_name"],
        "question_pattern": row["question_pattern"],
        "operation": row["operation"],
        "constraints_pattern": _loads(row["constraints_pattern_json"], []),
        "successful_trace": _loads(row["successful_trace_json"], {}),
        "example_task_ids": _loads(row["example_task_ids_json"], []),
        "tags": _loads(row["tags_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _round_from_row(row: Any) -> dict[str, Any]:
    return {
        "round_id": row["round_id"],
        "experiment_id": row["experiment_id"],
        "round_index": int(row["round_index"]),
        "strategy": _loads(row["strategy_json"], {}),
        "task_ids": _loads(row["task_ids_json"], []),
        "metrics": _loads(row["metrics_json"], {}),
        "created_at": row["created_at"],
    }


def _event_from_row(row: Any) -> dict[str, Any]:
    return {
        "event_id": row["event_id"],
        "experiment_id": row["experiment_id"],
        "round_id": row["round_id"],
        "task_id": row["task_id"],
        "run_id": row["run_id"],
        "agent_trace_id": row["agent_trace_id"],
        "stage": row["stage"],
        "status": row["status"],
        "input": _loads(row["input_json"], {}),
        "output": _loads(row["output_json"], {}),
        "reason": _loads(row["reason_json"], {}),
        "created_at": row["created_at"],
    }


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value: str | None, default: Any) -> Any:
    if value is None:
        return default
    return json.loads(value)


def _nullable_bool_int(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if bool(value) else 0


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value)
        if text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result
