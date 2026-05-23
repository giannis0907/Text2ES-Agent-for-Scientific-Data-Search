from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    app_name: str
    app_env: str
    log_level: str
    app_host: str
    app_port: int
    app_db_path: Path
    object_storage_backend: str
    object_storage_root: Path
    export_root: Path
    media_root: Path
    es_url: str
    es_index_name: str
    es_username: str | None
    es_password: str | None
    use_in_memory_index: bool
    batch_size: int
    rustfs_endpoint_url: str
    rustfs_bucket: str
    rustfs_region: str
    rustfs_access_key: str | None
    rustfs_secret_key: str | None
    rustfs_session_token: str | None
    rustfs_verify_ssl: bool
    rustfs_addressing_style: str
    rustfs_auto_create_bucket: bool
    llm_api_key: str | None
    llm_base_url: str
    llm_model: str | None
    llm_response_format: str
    llm_timeout_seconds: float
    llm_max_retries: int
    text2es_allowed_es_indices: list[str]
    text2es_dsl_max_size: int
    text2es_postprocess_timeout_seconds: float


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    package_dir = Path(__file__).resolve().parents[1]
    project_dir = package_dir.parent
    runtime_dir_default = project_dir / "runtime"
    data_dir_default = project_dir / "data"
    object_root_default = runtime_dir_default / "object_store"
    export_root_default = data_dir_default / "export_18withFiles"
    media_root_default = data_dir_default / "media"

    es_index_name = os.getenv("ES_INDEX_NAME", "multi_object_records")
    allowed_indices = _split_csv(os.getenv("TEXT2ES_ALLOWED_ES_INDICES")) or [es_index_name]

    return Settings(
        app_name=os.getenv("APP_NAME", "text2es-search"),
        app_env=os.getenv("APP_ENV", "dev"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        app_host=os.getenv("APP_HOST", "0.0.0.0"),
        app_port=int(os.getenv("APP_PORT", "8001")),
        app_db_path=Path(os.getenv("APP_DB_PATH", str(runtime_dir_default / "state.sqlite3"))),
        object_storage_backend=os.getenv("OBJECT_STORAGE_BACKEND", "localfs"),
        object_storage_root=Path(os.getenv("OBJECT_STORAGE_ROOT", str(object_root_default))),
        export_root=Path(os.getenv("EXPORT_ROOT", str(export_root_default))),
        media_root=Path(os.getenv("MEDIA_ROOT", str(media_root_default))),
        es_url=os.getenv("ES_URL", "http://localhost:9200"),
        es_index_name=es_index_name,
        es_username=os.getenv("ES_USERNAME"),
        es_password=os.getenv("ES_PASSWORD"),
        use_in_memory_index=_to_bool(os.getenv("USE_IN_MEMORY_INDEX"), default=False),
        batch_size=int(os.getenv("IMPORT_BATCH_SIZE", "500")),
        rustfs_endpoint_url=os.getenv("RUSTFS_ENDPOINT_URL", "http://127.0.0.1:9000"),
        rustfs_bucket=os.getenv("RUSTFS_BUCKET", "multi-object-records"),
        rustfs_region=os.getenv("RUSTFS_REGION", "us-east-1"),
        rustfs_access_key=os.getenv("RUSTFS_ACCESS_KEY"),
        rustfs_secret_key=os.getenv("RUSTFS_SECRET_KEY"),
        rustfs_session_token=os.getenv("RUSTFS_SESSION_TOKEN"),
        rustfs_verify_ssl=_to_bool(os.getenv("RUSTFS_VERIFY_SSL"), default=True),
        rustfs_addressing_style=os.getenv("RUSTFS_ADDRESSING_STYLE", "path"),
        rustfs_auto_create_bucket=_to_bool(os.getenv("RUSTFS_AUTO_CREATE_BUCKET"), default=True),
        llm_api_key=os.getenv("LLM_API_KEY"),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.getenv("LLM_MODEL"),
        llm_response_format=os.getenv("LLM_RESPONSE_FORMAT", "auto"),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "30")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "1")),
        text2es_allowed_es_indices=allowed_indices,
        text2es_dsl_max_size=int(os.getenv("TEXT2ES_DSL_MAX_SIZE", "100")),
        text2es_postprocess_timeout_seconds=float(
            os.getenv("TEXT2ES_POSTPROCESS_TIMEOUT_SECONDS", "5")
        ),
    )


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]
