from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any


ALLOWED_SCOPE_FLAGS = {"person", "project", "public", "subject"}
ALLOWED_VIS_FLAGS = {0, 1, 2}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RecordKey:
    user_id: str | None
    template_id: int | str | None
    project_id: str | None
    subject_id: str | None
    scope_flag: str
    vis_flag: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "template_id": self.template_id,
            "project_id": self.project_id,
            "subject_id": self.subject_id,
            "scope_flag": self.scope_flag,
            "vis_flag": self.vis_flag,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RecordKey":
        return cls(
            user_id=payload.get("user_id"),
            template_id=payload.get("template_id"),
            project_id=payload.get("project_id"),
            subject_id=payload.get("subject_id"),
            scope_flag=str(payload.get("scope_flag", "")),
            vis_flag=int(payload.get("vis_flag", 0)),
        )


@dataclass
class FileAttachment:
    file_id: str
    path: str
    is_image_flag: bool
    inferred_is_image: bool
    abs_path: str = ""
    dangling: bool = False
    object_key: str | None = None
    file_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "path": self.path,
            "file_name": self.file_name or PurePosixPath(self.path).name,
            "is_image_flag": self.is_image_flag,
            "inferred_is_image": self.inferred_is_image,
            "abs_path": self.abs_path,
            "dangling": self.dangling,
            "object_key": self.object_key,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "FileAttachment":
        return cls(
            file_id=str(payload.get("file_id", "")),
            path=str(payload.get("path", "")),
            is_image_flag=bool(payload.get("is_image_flag", False)),
            inferred_is_image=bool(payload.get("inferred_is_image", False)),
            abs_path=str(payload.get("abs_path", "")),
            dangling=bool(payload.get("dangling", False)),
            object_key=payload.get("object_key"),
            file_name=payload.get("file_name"),
        )


@dataclass
class MetaObject:
    id: str
    title: str
    doi: str | None
    abstract: str
    keywords: list[str]
    purpose: str
    reference: str
    contributor: str
    source: str
    method: str
    reviewer: str | None
    institution: str
    review_time: str | None
    public_date: str | None
    content: Any
    files: list[FileAttachment]
    content_file_ids: list[str] = field(default_factory=list)
    unresolved_content_file_ids: list[str] = field(default_factory=list)
    attachment_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        attachment_ids = self.attachment_ids or [item.file_id for item in self.files if item.file_id]
        return {
            "id": self.id,
            "title": self.title,
            "doi": self.doi,
            "abstract": self.abstract,
            "keywords": self.keywords,
            "purpose": self.purpose,
            "reference": self.reference,
            "contributor": self.contributor,
            "source": self.source,
            "method": self.method,
            "reviewer": self.reviewer,
            "institution": self.institution,
            "review_time": self.review_time,
            "public_date": self.public_date,
            "content": self.content,
            "files": [item.to_dict() for item in self.files],
            "content_file_ids": self.content_file_ids,
            "unresolved_content_file_ids": self.unresolved_content_file_ids,
            "attachment_ids": attachment_ids,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MetaObject":
        files_payload = payload.get("files") or []
        files = [FileAttachment.from_dict(item) for item in files_payload if isinstance(item, dict)]
        attachment_ids = [str(item) for item in (payload.get("attachment_ids") or [])]
        if not attachment_ids:
            attachment_ids = [item.file_id for item in files if item.file_id]
        return cls(
            id=str(payload.get("id", "")),
            title=str(payload.get("title", "")),
            doi=payload.get("doi"),
            abstract=str(payload.get("abstract", "")),
            keywords=[str(item) for item in (payload.get("keywords") or [])],
            purpose=str(payload.get("purpose", "")),
            reference=str(payload.get("reference", "")),
            contributor=str(payload.get("contributor", "")),
            source=str(payload.get("source", "")),
            method=str(payload.get("method", "")),
            reviewer=payload.get("reviewer"),
            institution=str(payload.get("institution", "")),
            review_time=payload.get("review_time"),
            public_date=payload.get("public_date"),
            content=payload.get("content"),
            files=files,
            content_file_ids=[str(item) for item in (payload.get("content_file_ids") or [])],
            unresolved_content_file_ids=[
                str(item) for item in (payload.get("unresolved_content_file_ids") or [])
            ],
            attachment_ids=attachment_ids,
        )


@dataclass
class RecordObject:
    key: RecordKey
    dataset_id: str
    metas: list[MetaObject]
    record_id: str | None = None
    attachment_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        attachment_ids = self.attachment_ids or _unique_preserve_order(
            file_id for meta in self.metas for file_id in meta.attachment_ids
        )
        return {
            "record_id": self.record_id or self.dataset_id,
            "key": self.key.to_dict(),
            "dataset_id": self.dataset_id,
            "metas": [item.to_dict() for item in self.metas],
            "attachment_ids": attachment_ids,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RecordObject":
        metas_payload = payload.get("metas") or []
        metas = [MetaObject.from_dict(item) for item in metas_payload if isinstance(item, dict)]
        dataset_id = str(payload.get("dataset_id") or payload.get("record_id") or "")
        attachment_ids = [str(item) for item in (payload.get("attachment_ids") or [])]
        if not attachment_ids:
            attachment_ids = _unique_preserve_order(
                file_id for meta in metas for file_id in meta.attachment_ids
            )
        return cls(
            key=RecordKey.from_dict(payload.get("key") or {}),
            dataset_id=dataset_id,
            metas=metas,
            record_id=str(payload.get("record_id") or dataset_id),
            attachment_ids=attachment_ids,
        )


@dataclass
class AttachmentMetadataObject:
    file_id: str
    dataset_id: str
    meta_id: str
    file_name: str
    original_relative_path: str
    abs_path: str
    object_key: str | None
    mime_type: str | None
    is_image: bool
    inferred_image_type: str | None
    dangling: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "dataset_id": self.dataset_id,
            "meta_id": self.meta_id,
            "file_name": self.file_name,
            "original_relative_path": self.original_relative_path,
            "abs_path": self.abs_path,
            "object_key": self.object_key,
            "mime_type": self.mime_type,
            "is_image": self.is_image,
            "inferred_image_type": self.inferred_image_type,
            "dangling": self.dangling,
            # Legacy aliases keep existing API callers and persisted locators usable.
            "path": self.original_relative_path,
            "is_image_flag": self.is_image,
            "inferred_is_image": bool(self.inferred_image_type),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AttachmentMetadataObject":
        original_relative_path = str(
            payload.get("original_relative_path") or payload.get("path") or ""
        )
        file_name = str(payload.get("file_name") or PurePosixPath(original_relative_path).name)
        inferred_image_type = payload.get("inferred_image_type")
        if inferred_image_type is None and payload.get("inferred_is_image"):
            inferred_image_type = "image"
        is_image = bool(payload.get("is_image", payload.get("is_image_flag", False)))
        return cls(
            file_id=str(payload.get("file_id", "")),
            dataset_id=str(payload.get("dataset_id", "")),
            meta_id=str(payload.get("meta_id", "")),
            file_name=file_name,
            original_relative_path=original_relative_path,
            abs_path=str(payload.get("abs_path", "")),
            object_key=payload.get("object_key"),
            mime_type=payload.get("mime_type"),
            is_image=is_image,
            inferred_image_type=str(inferred_image_type) if inferred_image_type else None,
            dangling=bool(payload.get("dangling", False)),
        )

    @classmethod
    def from_locator(cls, locator: "AttachmentLocator") -> "AttachmentMetadataObject":
        return cls(
            file_id=locator.file_id,
            dataset_id=locator.dataset_id,
            meta_id=locator.meta_id,
            file_name=PurePosixPath(locator.path).name,
            original_relative_path=locator.path,
            abs_path=locator.abs_path,
            object_key=locator.object_key,
            mime_type=None,
            is_image=locator.is_image_flag,
            inferred_image_type="image" if locator.inferred_is_image else None,
            dangling=locator.dangling,
        )

    def to_locator(self) -> "AttachmentLocator":
        return AttachmentLocator(
            file_id=self.file_id,
            dataset_id=self.dataset_id,
            meta_id=self.meta_id,
            path=self.original_relative_path,
            abs_path=self.abs_path,
            dangling=self.dangling,
            is_image_flag=self.is_image,
            inferred_is_image=bool(self.inferred_image_type),
            object_key=self.object_key,
        )


@dataclass
class TemplateDefinition:
    template_id: int | str
    title: str
    category_id: int | str | None
    category_name: str | None
    fields: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "title": self.title,
            "category_id": self.category_id,
            "category_name": self.category_name,
            "fields": self.fields,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TemplateDefinition":
        return cls(
            template_id=payload.get("template_id"),
            title=str(payload.get("title", "")),
            category_id=payload.get("category_id"),
            category_name=payload.get("category_name"),
            fields=payload.get("fields") or {},
        )


@dataclass
class AttachmentLocator:
    file_id: str
    dataset_id: str
    meta_id: str
    path: str
    abs_path: str
    dangling: bool
    is_image_flag: bool
    inferred_is_image: bool
    object_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "dataset_id": self.dataset_id,
            "meta_id": self.meta_id,
            "path": self.path,
            "abs_path": self.abs_path,
            "dangling": self.dangling,
            "is_image_flag": self.is_image_flag,
            "inferred_is_image": self.inferred_is_image,
            "object_key": self.object_key,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AttachmentLocator":
        return cls(
            file_id=str(payload.get("file_id", "")),
            dataset_id=str(payload.get("dataset_id", "")),
            meta_id=str(payload.get("meta_id", "")),
            path=str(payload.get("path", "")),
            abs_path=str(payload.get("abs_path", "")),
            dangling=bool(payload.get("dangling", False)),
            is_image_flag=bool(payload.get("is_image_flag", False)),
            inferred_is_image=bool(payload.get("inferred_is_image", False)),
            object_key=payload.get("object_key"),
        )


def _unique_preserve_order(values: Any) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


@dataclass
class ImportStats:
    started_at: str = field(default_factory=utc_now_iso)
    finished_at: str | None = None
    dataset_files_total: int = 0
    dataset_files_processed: int = 0
    rows_total: int = 0
    rows_empty_wrapper: int = 0
    rows_invalid_wrapper: int = 0
    records_total: int = 0
    metas_total: int = 0
    templates_total: int = 0
    users_total: int = 0
    projects_total: int = 0
    subjects_total: int = 0
    null_user_count: int = 0
    missing_project_count: int = 0
    missing_subject_count: int = 0
    dangling_attachment_count: int = 0
    content_uuid_refs_total: int = 0
    content_uuid_unresolved_count: int = 0
    image_flag_mismatch_count: int = 0
    invalid_scope_count: int = 0
    invalid_vis_count: int = 0
    object_store_writes: int = 0
    record_objects_written: int = 0
    attachment_object_writes: int = 0
    attachment_data_objects_written: int = 0
    attachment_metadata_objects_written: int = 0
    attachment_locator_writes: int = 0
    es_indexed_docs: int = 0
    es_docs_written: int = 0
    warnings: list[str] = field(default_factory=list)
    warning_limit: int = 500

    def add_warning(self, warning: str) -> None:
        if len(self.warnings) < self.warning_limit:
            self.warnings.append(warning)

    def finalize(self) -> None:
        self.finished_at = utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "dataset_files_total": self.dataset_files_total,
            "dataset_files_processed": self.dataset_files_processed,
            "rows_total": self.rows_total,
            "rows_empty_wrapper": self.rows_empty_wrapper,
            "rows_invalid_wrapper": self.rows_invalid_wrapper,
            "records_total": self.records_total,
            "metas_total": self.metas_total,
            "templates_total": self.templates_total,
            "users_total": self.users_total,
            "projects_total": self.projects_total,
            "subjects_total": self.subjects_total,
            "null_user_count": self.null_user_count,
            "missing_project_count": self.missing_project_count,
            "missing_subject_count": self.missing_subject_count,
            "dangling_attachment_count": self.dangling_attachment_count,
            "content_uuid_refs_total": self.content_uuid_refs_total,
            "content_uuid_unresolved_count": self.content_uuid_unresolved_count,
            "image_flag_mismatch_count": self.image_flag_mismatch_count,
            "invalid_scope_count": self.invalid_scope_count,
            "invalid_vis_count": self.invalid_vis_count,
            "object_store_writes": self.object_store_writes,
            "record_objects_written": self.record_objects_written,
            "attachment_object_writes": self.attachment_object_writes,
            "attachment_data_objects_written": self.attachment_data_objects_written,
            "attachment_metadata_objects_written": self.attachment_metadata_objects_written,
            "attachment_locator_writes": self.attachment_locator_writes,
            "es_indexed_docs": self.es_indexed_docs,
            "es_docs_written": self.es_docs_written,
            "dangling_attachments": self.dangling_attachment_count,
            "unresolved_content_file_ids": self.content_uuid_unresolved_count,
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ImportStats":
        stats = cls(
            started_at=str(payload.get("started_at", utc_now_iso())),
            finished_at=payload.get("finished_at"),
            dataset_files_total=int(payload.get("dataset_files_total", 0)),
            dataset_files_processed=int(payload.get("dataset_files_processed", 0)),
            rows_total=int(payload.get("rows_total", 0)),
            rows_empty_wrapper=int(payload.get("rows_empty_wrapper", 0)),
            rows_invalid_wrapper=int(payload.get("rows_invalid_wrapper", 0)),
            records_total=int(payload.get("records_total", 0)),
            metas_total=int(payload.get("metas_total", 0)),
            templates_total=int(payload.get("templates_total", 0)),
            users_total=int(payload.get("users_total", 0)),
            projects_total=int(payload.get("projects_total", 0)),
            subjects_total=int(payload.get("subjects_total", 0)),
            null_user_count=int(payload.get("null_user_count", 0)),
            missing_project_count=int(payload.get("missing_project_count", 0)),
            missing_subject_count=int(payload.get("missing_subject_count", 0)),
            dangling_attachment_count=int(
                payload.get("dangling_attachment_count", payload.get("dangling_attachments", 0))
            ),
            content_uuid_refs_total=int(payload.get("content_uuid_refs_total", 0)),
            content_uuid_unresolved_count=int(
                payload.get(
                    "content_uuid_unresolved_count",
                    payload.get("unresolved_content_file_ids", 0),
                )
            ),
            image_flag_mismatch_count=int(payload.get("image_flag_mismatch_count", 0)),
            invalid_scope_count=int(payload.get("invalid_scope_count", 0)),
            invalid_vis_count=int(payload.get("invalid_vis_count", 0)),
            object_store_writes=int(payload.get("object_store_writes", 0)),
            record_objects_written=int(payload.get("record_objects_written", 0)),
            attachment_object_writes=int(payload.get("attachment_object_writes", 0)),
            attachment_data_objects_written=int(
                payload.get(
                    "attachment_data_objects_written",
                    payload.get("attachment_object_writes", 0),
                )
            ),
            attachment_metadata_objects_written=int(
                payload.get("attachment_metadata_objects_written", 0)
            ),
            attachment_locator_writes=int(payload.get("attachment_locator_writes", 0)),
            es_indexed_docs=int(payload.get("es_indexed_docs", 0)),
            es_docs_written=int(payload.get("es_docs_written", payload.get("es_indexed_docs", 0))),
            warnings=[str(item) for item in (payload.get("warnings") or [])],
        )
        return stats
