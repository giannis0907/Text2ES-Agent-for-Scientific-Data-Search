from __future__ import annotations

import json

from domain.errors import NotFoundError
from domain.models import RecordObject
from infrastructure.object_storage.base import ObjectStorage


class RecordObjectRepository:
    def __init__(self, storage: ObjectStorage) -> None:
        self.storage = storage

    @staticmethod
    def object_key_for(dataset_id: str) -> str:
        return f"records/{dataset_id}.json"

    def save(self, record: RecordObject) -> str:
        key = self.object_key_for(record.dataset_id)
        payload = json.dumps(record.to_dict(), ensure_ascii=False).encode("utf-8")
        self.storage.put_bytes(key, payload)
        return key

    def get(self, dataset_id: str) -> RecordObject:
        key = self.object_key_for(dataset_id)
        if not self.storage.exists(key):
            raise NotFoundError(
                f"Record not found for dataset_id={dataset_id}",
                details={"dataset_id": dataset_id, "object_key": key},
            )
        payload = self.storage.get_bytes(key)
        parsed = json.loads(payload.decode("utf-8"))
        return RecordObject.from_dict(parsed)

    def clear_records(self) -> int:
        return delete_prefix_with_marker(self.storage, "records/")


def delete_prefix_with_marker(storage: ObjectStorage, prefix: str) -> int:
    deleted = storage.delete_prefix(prefix)
    marker_key = prefix.rstrip("/")
    if marker_key and marker_key != prefix and storage.delete_object(marker_key):
        deleted += 1
    return deleted
