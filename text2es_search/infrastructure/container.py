from __future__ import annotations

from pathlib import Path

from infrastructure.config import Settings
from infrastructure.llm_client import OpenAICompatibleLLMClient
from infrastructure.object_storage.local_fs import LocalFSAdapter
from infrastructure.object_storage.rustfs import RustFSAdapter
from infrastructure.sqlite_db import SqliteDB
from repository.attachment_repository import AttachmentRepository
from repository.attachment_metadata_repository import (
    AttachmentDataRepository,
    AttachmentMetadataRepository,
)
from repository.conversation_repository import ConversationRepository
from repository.evaluation_repository import EvaluationRepository
from repository.import_stats_repository import ImportStatsRepository
from repository.index_repository import (
    ElasticsearchIndexRepository,
    InMemoryIndexRepository,
    IndexRepository,
)
from repository.object_repository import RecordObjectRepository
from repository.template_index_repository import TemplateIndexRepository
from repository.template_repository import TemplateRepository
from service.attachment_service import AttachmentService
from service.health_service import HealthService
from service.import_service import ImportService
from service.record_service import RecordService
from service.search_service import SearchService
from service.text2es_agent_service import Text2ESAgentService
from service.template_service import TemplateService


class AppContainer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.sqlite_db = SqliteDB(settings.app_db_path)
        self.template_repository = TemplateRepository(db=self.sqlite_db)
        self.template_index_repository = TemplateIndexRepository(db=self.sqlite_db)
        self.attachment_repository = AttachmentRepository(db=self.sqlite_db)
        self.stats_repository = ImportStatsRepository(db=self.sqlite_db)
        self.conversation_repository = ConversationRepository(db=self.sqlite_db)
        self.evaluation_repository = EvaluationRepository(db=self.sqlite_db)

        if settings.object_storage_backend.lower() == "rustfs":
            self.object_storage = RustFSAdapter(
                endpoint_url=settings.rustfs_endpoint_url,
                bucket=settings.rustfs_bucket,
                region=settings.rustfs_region,
                access_key=settings.rustfs_access_key,
                secret_key=settings.rustfs_secret_key,
                session_token=settings.rustfs_session_token,
                verify_ssl=settings.rustfs_verify_ssl,
                addressing_style=settings.rustfs_addressing_style,
                auto_create_bucket=settings.rustfs_auto_create_bucket,
            )
        else:
            self.object_storage = LocalFSAdapter(Path(settings.object_storage_root))
        self.record_repository = RecordObjectRepository(self.object_storage)
        self.attachment_metadata_repository = AttachmentMetadataRepository(self.object_storage)
        self.attachment_data_repository = AttachmentDataRepository(self.object_storage)

        self.index_repository = self._build_index_repository()
        self.import_service = ImportService(
            template_repository=self.template_repository,
            record_repository=self.record_repository,
            attachment_repository=self.attachment_repository,
            attachment_metadata_repository=self.attachment_metadata_repository,
            attachment_data_repository=self.attachment_data_repository,
            index_repository=self.index_repository,
            stats_repository=self.stats_repository,
            media_root=settings.media_root,
            batch_size=settings.batch_size,
            template_index_repository=self.template_index_repository,
        )
        self.search_service = SearchService(
            self.index_repository,
            self.template_index_repository,
            self.record_repository,
        )
        self.llm_client = OpenAICompatibleLLMClient(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            response_format=settings.llm_response_format,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )
        self.template_service = TemplateService(
            self.template_repository,
            self.template_index_repository,
        )
        self.record_service = RecordService(self.record_repository)
        self.attachment_service = AttachmentService(
            attachment_repository=self.attachment_repository,
            attachment_metadata_repository=self.attachment_metadata_repository,
            attachment_data_repository=self.attachment_data_repository,
            record_repository=self.record_repository,
            index_repository=self.index_repository,
            template_repository=self.template_repository,
        )
        self.text2es_agent_service = Text2ESAgentService(
            llm_client=self.llm_client,
            index_repository=self.index_repository,
            template_index_repository=self.template_index_repository,
            template_repository=self.template_repository,
            conversation_repository=self.conversation_repository,
            record_service=self.record_service,
            attachment_service=self.attachment_service,
            allowed_indices=settings.text2es_allowed_es_indices,
            dsl_max_size=settings.text2es_dsl_max_size,
        )
        self.health_service = HealthService(
            index_repository=self.index_repository,
            stats_repository=self.stats_repository,
        )

    def _build_index_repository(self) -> IndexRepository:
        if self.settings.use_in_memory_index:
            return InMemoryIndexRepository()
        return ElasticsearchIndexRepository(
            es_url=self.settings.es_url,
            index_name=self.settings.es_index_name,
            username=self.settings.es_username,
            password=self.settings.es_password,
        )
