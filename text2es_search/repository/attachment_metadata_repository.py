from __future__ import annotations

import json
from pathlib import Path
from typing import BinaryIO

from domain.errors import NotFoundError
from domain.models import AttachmentLocator, AttachmentMetadataObject
from infrastructure.object_storage.base import ObjectStorage
from repository.object_repository import delete_prefix_with_marker


class AttachmentMetadataRepository:
    def __init__(self, storage: ObjectStorage) -> None:
        self.storage = storage

    @staticmethod
    def object_key_for(file_id: str) -> str:
        return f"attachment_metadata/{file_id}.json"

    @staticmethod
    def legacy_locator_object_key_for(file_id: str) -> str:
        return f"attachment_locators/{file_id}.json"

    def save(self, metadata: AttachmentMetadataObject) -> str:
        key = self.object_key_for(metadata.file_id)
        payload = json.dumps(metadata.to_dict(), ensure_ascii=False).encode("utf-8")
        self.storage.put_bytes(key, payload)
        return key

    def get(self, file_id: str) -> AttachmentMetadataObject:
        key = self.object_key_for(file_id)
        if not self.storage.exists(key):
            raise NotFoundError(
                f"Attachment metadata not found for file_id={file_id}",
                details={"file_id": file_id, "object_key": key},
            )
        payload = json.loads(self.storage.get_bytes(key).decode("utf-8"))
        if not isinstance(payload, dict):
            raise NotFoundError(
                f"Attachment metadata invalid for file_id={file_id}",
                details={"file_id": file_id, "object_key": key},
            )
        return AttachmentMetadataObject.from_dict(payload)

    def exists(self, file_id: str) -> bool:
        return self.storage.exists(self.object_key_for(file_id))

    def clear_metadata(self) -> int:
        return delete_prefix_with_marker(self.storage, "attachment_metadata/")

    def save_legacy_locators(self, file_id: str, locators: list[AttachmentLocator]) -> str:
        key = self.legacy_locator_object_key_for(file_id)
        payload = json.dumps(
            [locator.to_dict() for locator in locators],
            ensure_ascii=False,
        ).encode("utf-8")
        self.storage.put_bytes(key, payload)
        return key

    def get_legacy_locators(self, file_id: str) -> list[AttachmentLocator]:
        key = self.legacy_locator_object_key_for(file_id)
        if not self.storage.exists(key):
            return []
        payload = json.loads(self.storage.get_bytes(key).decode("utf-8"))
        if not isinstance(payload, list):
            return []
        return [
            AttachmentLocator.from_dict(item)
            for item in payload
            if isinstance(item, dict) and item.get("file_id")
        ]

    def clear_legacy_locators(self) -> int:
        return delete_prefix_with_marker(self.storage, "attachment_locators/")


class AttachmentDataRepository:
    def __init__(self, storage: ObjectStorage) -> None:
        self.storage = storage

    @staticmethod
    def object_key_for(file_id: str) -> str:
        return f"attachments/{file_id}"

    def save_bytes(self, file_id: str, payload: bytes) -> str:
        key = self.object_key_for(file_id)
        self.storage.put_bytes(key, payload)
        return key

    def save_from_path(self, file_id: str, path: Path) -> str:
        return self.save_bytes(file_id, path.read_bytes())

    def exists_for_file_id(self, file_id: str) -> bool:
        return self.storage.exists(self.object_key_for(file_id))

    def exists_object_key(self, object_key: str) -> bool:
        return self.storage.exists(object_key)

    def open_stream_for_file_id(self, file_id: str) -> BinaryIO:
        return self.storage.open_stream(self.object_key_for(file_id))

    def open_stream_object_key(self, object_key: str) -> BinaryIO:
        return self.storage.open_stream(object_key)

    def delete_for_file_id(self, file_id: str) -> bool:
        return self.storage.delete_object(self.object_key_for(file_id))

    def delete_object_key(self, object_key: str) -> bool:
        return self.storage.delete_object(object_key)

    def clear_data(self) -> int:
        return delete_prefix_with_marker(self.storage, "attachments/")
