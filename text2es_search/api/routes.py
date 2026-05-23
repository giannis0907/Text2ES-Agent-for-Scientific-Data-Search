from __future__ import annotations

from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from api.dependencies import get_container
from api.schemas import (
    AttachmentContentBody,
    ClearRequestBody,
    CreateAttachmentBody,
    ImportRequestBody,
    SearchRequestBody,
    Text2ESAgentRequestBody,
    Text2ESLLMRequestBody,
)
from infrastructure.container import AppContainer
from service.import_service import ImportRequest


router = APIRouter(prefix="/api/v1")


@router.get("/health")
def health(container: AppContainer = Depends(get_container)) -> dict:
    return container.health_service.health()


@router.get("/import/stats")
def last_import_stats(container: AppContainer = Depends(get_container)) -> dict:
    stats = container.stats_repository.get_last()
    return {"last_import": stats.to_dict() if stats else None}


@router.get("/import/progress")
def import_progress(container: AppContainer = Depends(get_container)) -> dict:
    return container.stats_repository.snapshot()


@router.post("/admin/clear")
def clear_cached_state(
    body: ClearRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    result: dict = {
        "cleared": {
            "es_index": None,
            "import_stats": False,
            "attachments": False,
            "object_store_records": None,
            "object_store_attachment_metadata": None,
            "object_store_attachments": None,
            "object_store_attachment_locators": None,
            "template_field_record_index": None,
        }
    }
    if body.es_index:
        result["cleared"]["es_index"] = container.index_repository.clear()
    if body.import_stats:
        container.stats_repository.clear()
        result["cleared"]["import_stats"] = True
    if body.attachments:
        container.attachment_repository.clear()
        result["cleared"]["attachments"] = True
    if body.object_store:
        deleted_records = container.record_repository.clear_records()
        deleted_attachment_metadata = container.attachment_metadata_repository.clear_metadata()
        deleted_attachments = container.attachment_data_repository.clear_data()
        deleted_attachment_locators = container.attachment_metadata_repository.clear_legacy_locators()
        deleted_field_records = container.template_index_repository.clear_record_index()
        result["cleared"]["object_store_records"] = {"deleted_objects": deleted_records}
        result["cleared"]["object_store_attachment_metadata"] = {
            "deleted_objects": deleted_attachment_metadata
        }
        result["cleared"]["object_store_attachments"] = {"deleted_objects": deleted_attachments}
        result["cleared"]["object_store_attachment_locators"] = {
            "deleted_objects": deleted_attachment_locators
        }
        result["cleared"]["template_field_record_index"] = {"deleted_rows": deleted_field_records}
    return result


@router.post("/import")
def import_data(
    body: ImportRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    settings = container.settings
    export_root = Path(body.export_root) if body.export_root else settings.export_root
    datasets_dir = Path(body.datasets_dir) if body.datasets_dir else None
    stats = container.import_service.run_import(
        ImportRequest(
            export_root=export_root,
            datasets_dir=datasets_dir,
            recreate_index=body.recreate_index,
        )
    )
    return {"stats": stats.to_dict()}


@router.get("/templates")
def list_templates(
    keyword: Optional[str] = None,
    container: AppContainer = Depends(get_container),
) -> dict:
    templates = container.template_service.list_templates(keyword=keyword)
    return {"total": len(templates), "items": templates}


@router.get("/templates/{template_id}")
def get_template(template_id: str, container: AppContainer = Depends(get_container)) -> dict:
    return container.template_service.get_template(template_id)


@router.get("/template-index/stats")
def template_index_stats(container: AppContainer = Depends(get_container)) -> dict:
    return container.template_service.template_index_stats()


@router.get("/template-index/internal/{template_id}")
def list_template_internal_index(
    template_id: str,
    container: AppContainer = Depends(get_container),
) -> dict:
    fields = container.template_service.list_template_fields(template_id)
    return {"total": len(fields), "items": fields}


@router.get("/template-index/field-mappings")
def search_field_template_mapping_index(
    field: Optional[str] = None,
    field_type: Optional[int] = None,
    template_id: Optional[str] = None,
    required: Optional[bool] = None,
    multi: Optional[bool] = None,
    contains: bool = False,
    container: AppContainer = Depends(get_container),
) -> dict:
    mappings = container.template_service.search_field_template_mappings(
        field=field,
        field_type=field_type,
        template_id=template_id,
        required=required,
        multi=multi,
        contains=contains,
    )
    return {"total": len(mappings), "items": mappings}


@router.get("/template-index/field-records")
def search_template_field_record_index(
    field: Optional[str] = None,
    field_path: Optional[str] = None,
    field_type: Optional[int] = None,
    template_id: Optional[str] = None,
    required: Optional[bool] = None,
    multi: Optional[bool] = None,
    contains: bool = False,
    value: Optional[str] = None,
    operator: str = "contains",
    container: AppContainer = Depends(get_container),
) -> dict:
    record_ids = container.template_service.search_field_record_ids(
        field=field,
        field_path=field_path,
        field_type=field_type,
        template_id=template_id,
        required=required,
        multi=multi,
        contains=contains,
        value=value,
        operator=operator,
    )
    return {"total": len(record_ids), "record_ids": record_ids}


@router.post("/records/search")
def search_records(
    body: SearchRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.search_service.search_records(
        query_text=body.query,
        filters=body.filters,
        size=body.size,
        offset=body.offset,
    )


@router.post("/text2es/llm-plan")
def text2es_llm_plan(
    body: Text2ESLLMRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.text2es_agent_service.plan(
        question=body.question,
        size=body.size,
        offset=body.offset,
        context=body.context,
        indices=body.indices,
    )


@router.post("/text2es/agent-query")
def text2es_agent_query(
    body: Text2ESAgentRequestBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.text2es_agent_service.agent_query(
        question=body.question,
        size=body.size,
        offset=body.offset,
        context=body.context,
        indices=body.indices,
        max_reflection_rounds=body.max_reflection_rounds,
        session_id=body.session_id,
        reset=body.reset,
        candidate_count=body.candidate_count,
        response_mode=body.response_mode,
        confirm_download=body.confirm_download,
        selected_file_ids=body.selected_file_ids,
    )


@router.get("/records/{dataset_id}")
def get_record(dataset_id: str, container: AppContainer = Depends(get_container)) -> dict:
    return container.record_service.get_record(dataset_id)


@router.get("/attachments/{file_id}")
def get_attachment_info(file_id: str, container: AppContainer = Depends(get_container)) -> dict:
    return container.attachment_service.get_attachment_info(file_id)


@router.get("/attachments/{file_id}/metadata")
def get_attachment_metadata(file_id: str, container: AppContainer = Depends(get_container)) -> dict:
    return container.attachment_service.get_attachment_metadata(file_id)


@router.get("/attachments/{file_id}/stream")
def stream_attachment(file_id: str, container: AppContainer = Depends(get_container)) -> StreamingResponse:
    stream, filename, _ = container.attachment_service.get_attachment_stream(file_id)
    return StreamingResponse(
        stream,
        media_type="application/octet-stream",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.post("/records/{dataset_id}/metas/{meta_id}/attachments")
def create_record_attachment(
    dataset_id: str,
    meta_id: str,
    body: CreateAttachmentBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.attachment_service.create_attachment(
        dataset_id=dataset_id,
        meta_id=meta_id,
        file_id=body.file_id,
        content_base64=body.content_base64,
        filename=body.filename,
        path=body.path,
        is_image=body.is_image,
    )


@router.put("/attachments/{file_id}/content")
def replace_attachment_content(
    file_id: str,
    body: AttachmentContentBody,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.attachment_service.replace_attachment_content(
        file_id=file_id,
        content_base64=body.content_base64,
        filename=body.filename,
        path=body.path,
        is_image=body.is_image,
    )


@router.delete("/attachments/{file_id}/content")
def delete_attachment_content(
    file_id: str,
    container: AppContainer = Depends(get_container),
) -> dict:
    return container.attachment_service.delete_attachment_content(file_id)


def _content_disposition(filename: str) -> str:
    safe_name = Path(filename).name or "attachment"
    suffix = Path(safe_name).suffix
    ascii_fallback = f"attachment{suffix}" if suffix else "attachment"
    return (
        f'attachment; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{quote(safe_name, safe='')}"
    )
