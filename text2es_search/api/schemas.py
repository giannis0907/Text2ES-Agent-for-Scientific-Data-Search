from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ImportRequestBody(BaseModel):
    export_root: Optional[str] = None
    datasets_dir: Optional[str] = None
    recreate_index: bool = True


class SearchRequestBody(BaseModel):
    query: Optional[str] = None
    filters: dict[str, Any] = Field(default_factory=dict)
    size: int = 20
    offset: int = 0


class Text2ESLLMRequestBody(BaseModel):
    question: str
    size: Optional[int] = None
    offset: int = 0
    context: dict[str, Any] = Field(default_factory=dict)
    indices: Optional[list[str]] = None


class Text2ESAgentRequestBody(Text2ESLLMRequestBody):
    max_reflection_rounds: int = 1
    session_id: Optional[str] = None
    reset: bool = False
    candidate_count: int = 1
    response_mode: Literal["compact", "debug"] = "compact"
    confirm_download: bool = False
    selected_file_ids: Optional[list[str]] = None


class ClearRequestBody(BaseModel):
    es_index: bool = True
    import_stats: bool = True
    attachments: bool = True
    object_store: bool = False


class AttachmentContentBody(BaseModel):
    content_base64: str
    filename: Optional[str] = None
    path: Optional[str] = None
    is_image: Optional[bool] = None


class CreateAttachmentBody(AttachmentContentBody):
    file_id: Optional[str] = None
