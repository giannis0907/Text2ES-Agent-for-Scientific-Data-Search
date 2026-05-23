from __future__ import annotations

import copy
import json
from threading import Lock
from typing import Any

from infrastructure.sqlite_db import SqliteDB


class ConversationRepository:
    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._sessions: dict[str, dict[str, Any]] = {}
        self._lock = Lock()

    def get(self, session_id: str) -> dict[str, Any] | None:
        if self._db:
            row = self._db.fetchone(
                """
                SELECT payload_json
                FROM text2es_conversation_sessions
                WHERE session_id = ?
                """,
                (session_id,),
            )
            if not row:
                return None
            return json.loads(row["payload_json"])

        with self._lock:
            payload = self._sessions.get(session_id)
            return copy.deepcopy(payload) if payload is not None else None

    def save(self, session_id: str, payload: dict[str, Any]) -> None:
        if self._db:
            self._db.execute(
                """
                INSERT INTO text2es_conversation_sessions(session_id, payload_json, updated_at)
                VALUES(?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (session_id, json.dumps(payload, ensure_ascii=False)),
            )
            return

        with self._lock:
            self._sessions[session_id] = copy.deepcopy(payload)

    def clear(self, session_id: str | None = None) -> int:
        if self._db:
            if session_id is None:
                return self._db.execute("DELETE FROM text2es_conversation_sessions")
            return self._db.execute(
                "DELETE FROM text2es_conversation_sessions WHERE session_id = ?",
                (session_id,),
            )

        with self._lock:
            if session_id is None:
                deleted = len(self._sessions)
                self._sessions.clear()
                return deleted
            existed = session_id in self._sessions
            self._sessions.pop(session_id, None)
            return 1 if existed else 0
