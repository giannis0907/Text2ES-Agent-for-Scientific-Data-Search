from __future__ import annotations

from repository.import_stats_repository import ImportStatsRepository
from repository.index_repository import IndexRepository


class HealthService:
    def __init__(
        self,
        *,
        index_repository: IndexRepository,
        stats_repository: ImportStatsRepository,
    ) -> None:
        self.index_repository = index_repository
        self.stats_repository = stats_repository

    def health(self) -> dict:
        stats = self.stats_repository.get_last()
        return {
            "status": "ok",
            "index": self.index_repository.health(),
            "last_import": stats.to_dict() if stats else None,
        }

