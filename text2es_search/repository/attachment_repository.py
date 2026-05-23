from __future__ import annotations

import json
from collections import defaultdict

from domain.errors import NotFoundError
from domain.models import AttachmentLocator, AttachmentMetadataObject
from infrastructure.sqlite_db import SqliteDB


class AttachmentRepository:
    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._by_file_id: dict[str, list[AttachmentLocator]] = defaultdict(list)
        self._metadata_by_file_id: dict[str, AttachmentMetadataObject] = {}

    def clear(self) -> None:
        if self._db:
            self._db.execute("DELETE FROM attachment_locators")
            self._db.execute("DELETE FROM attachment_metadata")
            return
        self._by_file_id.clear()
        self._metadata_by_file_id.clear()

    def upsert_metadata_many(self, metadata_objects: list[AttachmentMetadataObject]) -> None:
        if self._db:
            params = [
                (metadata.file_id, json.dumps(metadata.to_dict(), ensure_ascii=False))
                for metadata in metadata_objects
            ]
            self._db.executemany(
                """
                INSERT OR REPLACE INTO attachment_metadata(file_id, payload_json)
                VALUES (?, ?)
                """,
                params,
            )
            return
        for metadata in metadata_objects:
            self._metadata_by_file_id[metadata.file_id] = metadata

    def get_metadata(self, file_id: str) -> AttachmentMetadataObject:
        if self._db:
            row = self._db.fetchone(
                """
                SELECT payload_json
                FROM attachment_metadata
                WHERE file_id = ?
                """,
                (file_id,),
            )
            if row:
                return AttachmentMetadataObject.from_dict(json.loads(row["payload_json"]))
            raise NotFoundError(
                f"Attachment metadata file_id={file_id} not found",
                details={"file_id": file_id},
            )
        metadata = self._metadata_by_file_id.get(file_id)
        if metadata:
            return metadata
        raise NotFoundError(
            f"Attachment metadata file_id={file_id} not found",
            details={"file_id": file_id},
        )

    def upsert_many(self, locators: list[AttachmentLocator]) -> None:
        if self._db:
            params = [(locator.file_id, json.dumps(locator.to_dict(), ensure_ascii=False)) for locator in locators]
            self._db.executemany(
                "INSERT INTO attachment_locators(file_id, payload_json) VALUES (?, ?)",
                params,
            )
            return
        for locator in locators:
            self._by_file_id[locator.file_id].append(locator)

    def replace_for_file_id(
        self,
        file_id: str,
        locators: list[AttachmentLocator],
        metadata: AttachmentMetadataObject | None = None,
    ) -> None:
        if self._db:
            self._db.execute("DELETE FROM attachment_locators WHERE file_id = ?", (file_id,))
            self.upsert_many(locators)
            if metadata is not None:
                self.upsert_metadata_many([metadata])
            return
        self._by_file_id[file_id] = list(locators)
        if metadata is not None:
            self._metadata_by_file_id[file_id] = metadata

    def get_primary(self, file_id: str) -> AttachmentLocator:
        if self._db:
            row = self._db.fetchone(
                """
                SELECT payload_json
                FROM attachment_locators
                WHERE file_id = ?
                ORDER BY id ASC
                LIMIT 1
                """,
                (file_id,),
            )
            if row:
                return AttachmentLocator.from_dict(json.loads(row["payload_json"]))
            raise NotFoundError(
                f"Attachment file_id={file_id} not found",
                details={"file_id": file_id},
            )
        matches = self._by_file_id.get(file_id) or []
        if not matches:
            raise NotFoundError(
                f"Attachment file_id={file_id} not found",
                details={"file_id": file_id},
            )
        return matches[0]

    def get_all(self, file_id: str) -> list[AttachmentLocator]:
        if self._db:
            rows = self._db.fetchall(
                """
                SELECT payload_json
                FROM attachment_locators
                WHERE file_id = ?
                ORDER BY id ASC
                """,
                (file_id,),
            )
            return [AttachmentLocator.from_dict(json.loads(row["payload_json"])) for row in rows]
        return list(self._by_file_id.get(file_id) or [])
