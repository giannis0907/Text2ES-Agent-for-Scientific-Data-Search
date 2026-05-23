from __future__ import annotations

import json
from threading import Lock

from domain.models import ImportStats
from infrastructure.sqlite_db import SqliteDB


class ImportStatsRepository:
    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._last: ImportStats | None = None
        self._current: ImportStats | None = None
        self._lock = Lock()

    def set_last(self, stats: ImportStats) -> None:
        if self._db:
            payload = json.dumps(stats.to_dict(), ensure_ascii=False)
            self._db.execute(
                """
                INSERT INTO import_stats_state(id, last_payload_json, current_payload_json)
                VALUES(1, ?, NULL)
                ON CONFLICT(id) DO UPDATE SET
                    last_payload_json = excluded.last_payload_json,
                    current_payload_json = NULL
                """,
                (payload,),
            )
            return
        with self._lock:
            self._last = stats
            self._current = None

    def get_last(self) -> ImportStats | None:
        if self._db:
            row = self._db.fetchone(
                "SELECT last_payload_json FROM import_stats_state WHERE id = 1"
            )
            if not row or not row["last_payload_json"]:
                return None
            return ImportStats.from_dict(json.loads(row["last_payload_json"]))
        with self._lock:
            return self._last

    def set_current(self, stats: ImportStats) -> None:
        if self._db:
            payload = json.dumps(stats.to_dict(), ensure_ascii=False)
            self._db.execute(
                """
                INSERT INTO import_stats_state(id, last_payload_json, current_payload_json)
                VALUES(1, NULL, ?)
                ON CONFLICT(id) DO UPDATE SET
                    current_payload_json = excluded.current_payload_json
                """,
                (payload,),
            )
            return
        with self._lock:
            self._current = stats

    def get_current(self) -> ImportStats | None:
        if self._db:
            row = self._db.fetchone(
                "SELECT current_payload_json FROM import_stats_state WHERE id = 1"
            )
            if not row or not row["current_payload_json"]:
                return None
            return ImportStats.from_dict(json.loads(row["current_payload_json"]))
        with self._lock:
            return self._current

    def snapshot(self) -> dict:
        if self._db:
            current = self.get_current()
            last = self.get_last()
            return {
                "running": current is not None,
                "current": current.to_dict() if current else None,
                "last_import": last.to_dict() if last else None,
            }
        with self._lock:
            current = self._current.to_dict() if self._current else None
            last = self._last.to_dict() if self._last else None
        return {"running": current is not None, "current": current, "last_import": last}

    def clear(self) -> None:
        if self._db:
            self._db.execute(
                """
                INSERT INTO import_stats_state(id, last_payload_json, current_payload_json)
                VALUES(1, NULL, NULL)
                ON CONFLICT(id) DO UPDATE SET
                    last_payload_json = NULL,
                    current_payload_json = NULL
                """
            )
            return
        with self._lock:
            self._current = None
            self._last = None
