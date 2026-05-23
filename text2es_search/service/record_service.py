from __future__ import annotations

from repository.object_repository import RecordObjectRepository


class RecordService:
    def __init__(self, record_repository: RecordObjectRepository) -> None:
        self.record_repository = record_repository

    def get_record(self, dataset_id: str) -> dict:
        return self.record_repository.get(dataset_id).to_dict()

