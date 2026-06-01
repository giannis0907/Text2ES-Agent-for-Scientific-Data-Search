from __future__ import annotations

import sqlite3
from pathlib import Path
from threading import Lock
from typing import Any


class SqliteDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS attachment_locators (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        file_id TEXT NOT NULL,
                        payload_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_attachment_locators_file_id
                        ON attachment_locators(file_id, id);

                    CREATE TABLE IF NOT EXISTS attachment_metadata (
                        file_id TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS import_stats_state (
                        id INTEGER PRIMARY KEY CHECK(id = 1),
                        last_payload_json TEXT,
                        current_payload_json TEXT
                    );

                    CREATE TABLE IF NOT EXISTS templates (
                        template_id TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS template_internal_index (
                        template_id TEXT NOT NULL,
                        field_path TEXT NOT NULL,
                        field_name TEXT NOT NULL,
                        normalized_field_name TEXT NOT NULL,
                        parent_path TEXT,
                        depth INTEGER NOT NULL,
                        field_order INTEGER NOT NULL,
                        sort_key TEXT NOT NULL,
                        field_type INTEGER,
                        required INTEGER,
                        multi INTEGER NOT NULL,
                        unit TEXT,
                        payload_json TEXT NOT NULL,
                        PRIMARY KEY(template_id, field_path)
                    );
                    CREATE INDEX IF NOT EXISTS idx_template_internal_template
                        ON template_internal_index(template_id, sort_key);
                    CREATE INDEX IF NOT EXISTS idx_template_internal_type
                        ON template_internal_index(field_type, template_id);

                    CREATE TABLE IF NOT EXISTS field_template_mapping_index (
                        normalized_field_name TEXT NOT NULL,
                        field_name TEXT NOT NULL,
                        template_id TEXT NOT NULL,
                        field_path TEXT NOT NULL,
                        field_type INTEGER,
                        required INTEGER,
                        multi INTEGER NOT NULL,
                        payload_json TEXT NOT NULL,
                        PRIMARY KEY(normalized_field_name, template_id, field_path)
                    );
                    CREATE INDEX IF NOT EXISTS idx_field_template_mapping_template
                        ON field_template_mapping_index(template_id);
                    CREATE INDEX IF NOT EXISTS idx_field_template_mapping_type
                        ON field_template_mapping_index(field_type, normalized_field_name);

                    CREATE TABLE IF NOT EXISTS template_field_record_index (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        template_id TEXT NOT NULL,
                        field_path TEXT NOT NULL,
                        field_name TEXT NOT NULL,
                        record_id TEXT NOT NULL,
                        meta_id TEXT NOT NULL,
                        value_text TEXT,
                        normalized_value_text TEXT,
                        numeric_value REAL,
                        payload_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_template_field_record_lookup
                        ON template_field_record_index(template_id, field_path, record_id);
                    CREATE INDEX IF NOT EXISTS idx_template_field_record_record
                        ON template_field_record_index(record_id);
                    CREATE INDEX IF NOT EXISTS idx_template_field_record_value
                        ON template_field_record_index(template_id, field_path, normalized_value_text);
                    CREATE INDEX IF NOT EXISTS idx_template_field_record_numeric
                        ON template_field_record_index(template_id, field_path, numeric_value);

                    CREATE TABLE IF NOT EXISTS app_state_kv (
                        key TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS text2es_conversation_sessions (
                        session_id TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_text2es_conversation_updated_at
                        ON text2es_conversation_sessions(updated_at);

                    CREATE TABLE IF NOT EXISTS task_bank (
                        task_id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        question TEXT NOT NULL,
                        expected_operation TEXT NOT NULL,
                        expected_constraints_json TEXT NOT NULL,
                        expected_result_json TEXT NOT NULL,
                        oracle_json TEXT NOT NULL,
                        tags_json TEXT NOT NULL,
                        difficulty INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_task_bank_experiment_status
                        ON task_bank(experiment_id, status, difficulty);

                    CREATE TABLE IF NOT EXISTS task_runs (
                        run_id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        round_id TEXT,
                        task_id TEXT NOT NULL,
                        agent_version TEXT,
                        debug_response_json TEXT NOT NULL,
                        score REAL,
                        pass INTEGER,
                        score_breakdown_json TEXT,
                        failure_types_json TEXT,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_task_runs_experiment_round
                        ON task_runs(experiment_id, round_id, created_at);
                    CREATE INDEX IF NOT EXISTS idx_task_runs_task
                        ON task_runs(task_id, created_at);

                    CREATE TABLE IF NOT EXISTS skill_library (
                        skill_id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        skill_name TEXT NOT NULL,
                        question_pattern TEXT NOT NULL,
                        operation TEXT NOT NULL,
                        constraints_pattern_json TEXT NOT NULL,
                        successful_trace_json TEXT NOT NULL,
                        example_task_ids_json TEXT NOT NULL,
                        tags_json TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_skill_library_experiment
                        ON skill_library(experiment_id, operation, skill_name);

                    CREATE TABLE IF NOT EXISTS curriculum_rounds (
                        round_id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        round_index INTEGER NOT NULL,
                        strategy_json TEXT NOT NULL,
                        task_ids_json TEXT NOT NULL,
                        metrics_json TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_curriculum_rounds_experiment
                        ON curriculum_rounds(experiment_id, round_index);

                    CREATE TABLE IF NOT EXISTS trace_events (
                        event_id TEXT PRIMARY KEY,
                        experiment_id TEXT NOT NULL,
                        round_id TEXT,
                        task_id TEXT,
                        run_id TEXT,
                        agent_trace_id TEXT,
                        stage TEXT NOT NULL,
                        status TEXT NOT NULL,
                        input_json TEXT NOT NULL,
                        output_json TEXT NOT NULL,
                        reason_json TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE INDEX IF NOT EXISTS idx_trace_events_experiment
                        ON trace_events(experiment_id, created_at);
                    CREATE INDEX IF NOT EXISTS idx_trace_events_run
                        ON trace_events(run_id, created_at);
                    """
                )
                conn.commit()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(sql, params)
                conn.commit()
                return cursor.rowcount

    def executemany(self, sql: str, seq_of_params: list[tuple[Any, ...]]) -> int:
        if not seq_of_params:
            return 0
        with self._lock:
            with self._connect() as conn:
                cursor = conn.executemany(sql, seq_of_params)
                conn.commit()
                return cursor.rowcount

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            with self._connect() as conn:
                return conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            with self._connect() as conn:
                return conn.execute(sql, params).fetchall()
