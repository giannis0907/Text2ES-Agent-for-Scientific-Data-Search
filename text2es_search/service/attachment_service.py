from __future__ import annotations

import uuid
from base64 import b64decode
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import quote

from domain.errors import BadRequestError, NotFoundError
from domain.models import AttachmentLocator, AttachmentMetadataObject, FileAttachment, RecordObject
from repository.attachment_metadata_repository import (
    AttachmentDataRepository,
    AttachmentMetadataRepository,
)
from repository.attachment_repository import AttachmentRepository
from repository.index_repository import IndexRepository
from repository.object_repository import RecordObjectRepository
from repository.template_repository import TemplateRepository


class AttachmentService:
    def __init__(
        self,
        *,
        attachment_repository: AttachmentRepository,
        attachment_metadata_repository: AttachmentMetadataRepository,
        attachment_data_repository: AttachmentDataRepository,
        record_repository: RecordObjectRepository,
        index_repository: IndexRepository,
        template_repository: TemplateRepository,
    ) -> None:
        self.attachment_repository = attachment_repository
        self.attachment_metadata_repository = attachment_metadata_repository
        self.attachment_data_repository = attachment_data_repository
        self.record_repository = record_repository
        self.index_repository = index_repository
        self.template_repository = template_repository

    def get_attachment_info(self, file_id: str) -> dict:
        primary = self._get_metadata(file_id)
        aliases = self._get_locators_if_available(file_id)
        payload = primary.to_dict()
        payload["reference_count"] = len(aliases) or 1
        payload["downloadable"] = self._download_availability(primary)["downloadable"]
        return payload

    def get_attachment_metadata(self, file_id: str) -> dict:
        return self._get_metadata(file_id).to_dict()

    def check_download_availability(self, file_ids: list[str]) -> dict:
        checked: list[dict[str, Any]] = []
        for file_id in self._unique([str(item) for item in file_ids if str(item).strip()]):
            try:
                checked.append(self._download_availability(self._get_metadata(file_id)))
            except Exception as exc:  # noqa: BLE001
                checked.append(
                    {
                        "file_id": file_id,
                        "downloadable": False,
                        "reason": str(exc),
                    }
                )
        return {
            "total": len(checked),
            "available": [item for item in checked if item.get("downloadable")],
            "unavailable": [item for item in checked if not item.get("downloadable")],
        }

    def build_attachment_download_url(self, file_id: str) -> dict:
        metadata = self._get_metadata(file_id)
        availability = self._download_availability(metadata)
        if not availability["downloadable"]:
            raise BadRequestError(
                f"Attachment file_id={file_id} is not downloadable",
                details=availability,
            )
        return {
            **availability,
            "download_url": f"/api/v1/attachments/{quote(file_id, safe='')}/stream",
        }

    def get_attachment_path(self, file_id: str) -> Path:
        primary = self._get_metadata(file_id)
        if primary.dangling or not Path(primary.abs_path).exists():
            raise NotFoundError(
                f"Attachment data missing for file_id={file_id}",
                details={
                    "file_id": file_id,
                    "path": primary.original_relative_path,
                    "abs_path": primary.abs_path,
                    "dangling": True,
                },
            )
        return Path(primary.abs_path)

    def get_attachment_stream(self, file_id: str) -> tuple[BinaryIO, str, AttachmentMetadataObject]:
        primary = self._get_metadata(file_id)
        if primary.dangling:
            raise NotFoundError(
                f"Attachment data missing for file_id={file_id}",
                details={
                    "file_id": file_id,
                    "path": primary.original_relative_path,
                    "abs_path": primary.abs_path,
                    "object_key": primary.object_key,
                    "dangling": True,
                },
            )

        filename = primary.file_name or Path(primary.original_relative_path).name or file_id
        if primary.object_key and self.attachment_data_repository.exists_object_key(primary.object_key):
            return self.attachment_data_repository.open_stream_object_key(primary.object_key), filename, primary

        local_path = Path(primary.abs_path)
        if local_path.exists():
            return local_path.open("rb"), local_path.name, primary

        raise NotFoundError(
            f"Attachment data missing for file_id={file_id}",
            details={
                "file_id": file_id,
                "path": primary.original_relative_path,
                "abs_path": primary.abs_path,
                "object_key": primary.object_key,
                "dangling": True,
            },
        )

    def create_attachment(
        self,
        *,
        dataset_id: str,
        meta_id: str,
        content_base64: str,
        file_id: str | None = None,
        filename: str | None = None,
        path: str | None = None,
        is_image: bool | None = None,
    ) -> dict:
        record = self.record_repository.get(dataset_id)
        meta = next((item for item in record.metas if item.id == meta_id), None)
        if meta is None:
            raise NotFoundError(
                f"Meta not found for dataset_id={dataset_id}, meta_id={meta_id}",
                details={"dataset_id": dataset_id, "meta_id": meta_id},
            )

        file_id = file_id or str(uuid.uuid4())
        if file_id in record.attachment_ids or any(item.file_id == file_id for item in meta.files):
            raise BadRequestError(
                f"Attachment file_id={file_id} already exists",
                details={"file_id": file_id, "dataset_id": dataset_id, "meta_id": meta_id},
            )

        payload = self._decode_content(content_base64)
        object_key = self.attachment_data_repository.save_bytes(file_id, payload)
        rel_path = self._attachment_path(file_id=file_id, filename=filename, path=path)
        inferred_is_image = self._infer_is_image(rel_path)
        image_flag = inferred_is_image if is_image is None else is_image
        metadata = AttachmentMetadataObject(
            file_id=file_id,
            dataset_id=dataset_id,
            meta_id=meta_id,
            file_name=Path(rel_path).name or file_id,
            original_relative_path=rel_path,
            abs_path="",
            object_key=object_key,
            mime_type=self._guess_mime_type(rel_path),
            is_image=image_flag,
            inferred_image_type="image" if inferred_is_image else None,
            dangling=False,
        )
        attachment = FileAttachment(
            file_id=file_id,
            path=rel_path,
            is_image_flag=image_flag,
            inferred_is_image=inferred_is_image,
            abs_path="",
            dangling=False,
            object_key=None,
            file_name=metadata.file_name,
        )
        meta.files.append(attachment)
        meta.attachment_ids = self._unique([*meta.attachment_ids, file_id])
        record.attachment_ids = self._unique([*record.attachment_ids, file_id])

        locators = self._save_record_metadata_and_index(record=record, metadata=metadata)
        return {
            "file_id": file_id,
            "dataset_id": dataset_id,
            "meta_id": meta_id,
            "operation": "created",
            "content_size": len(payload),
            "locators": [item.to_dict() for item in locators],
        }

    def replace_attachment_content(
        self,
        *,
        file_id: str,
        content_base64: str,
        filename: str | None = None,
        path: str | None = None,
        is_image: bool | None = None,
    ) -> dict:
        metadata = self._get_metadata(file_id)
        payload = self._decode_content(content_base64)
        old_object_key = metadata.object_key
        object_key = self.attachment_data_repository.save_bytes(file_id, payload)
        if old_object_key and old_object_key != object_key:
            self.attachment_data_repository.delete_object_key(old_object_key)

        record = self.record_repository.get(metadata.dataset_id)
        if path or filename:
            metadata.original_relative_path = self._attachment_path(
                file_id=file_id,
                filename=filename,
                path=path,
            )
            metadata.file_name = Path(metadata.original_relative_path).name or file_id
            metadata.mime_type = self._guess_mime_type(metadata.original_relative_path)
            metadata.inferred_image_type = (
                "image" if self._infer_is_image(metadata.original_relative_path) else None
            )
        if is_image is not None:
            metadata.is_image = is_image
        metadata.object_key = object_key
        metadata.dangling = False

        updated = self._apply_metadata_to_record(record, metadata)
        if updated == 0:
            raise NotFoundError(
                f"Attachment file_id={file_id} not found in record",
                details={"file_id": file_id, "dataset_id": metadata.dataset_id},
            )
        locators = self._save_record_metadata_and_index(record=record, metadata=metadata)
        return {
            "file_id": file_id,
            "operation": "replaced",
            "content_size": len(payload),
            "updated_references": updated,
            "locators": [item.to_dict() for item in locators],
        }

    def delete_attachment_content(self, file_id: str) -> dict:
        metadata = self._get_metadata(file_id)
        if metadata.object_key:
            self.attachment_data_repository.delete_object_key(metadata.object_key)
        metadata.object_key = None
        metadata.dangling = True

        record = self.record_repository.get(metadata.dataset_id)
        updated = self._apply_metadata_to_record(record, metadata)
        if updated == 0:
            raise NotFoundError(
                f"Attachment file_id={file_id} not found in record",
                details={"file_id": file_id, "dataset_id": metadata.dataset_id},
            )
        locators = self._save_record_metadata_and_index(record=record, metadata=metadata)
        return {
            "file_id": file_id,
            "operation": "deleted",
            "updated_references": updated,
            "locators": [item.to_dict() for item in locators],
        }

    def _get_metadata(self, file_id: str) -> AttachmentMetadataObject:
        try:
            return self.attachment_repository.get_metadata(file_id)
        except NotFoundError as cache_error:
            try:
                metadata = self.attachment_metadata_repository.get(file_id)
            except NotFoundError:
                aliases = self._get_locators(file_id)
                if aliases:
                    metadata = AttachmentMetadataObject.from_locator(aliases[0])
                else:
                    raise cache_error
            self.attachment_repository.upsert_metadata_many([metadata])
            return metadata

    def _get_locators(self, file_id: str) -> list[AttachmentLocator]:
        try:
            primary = self.attachment_repository.get_primary(file_id)
            aliases = self.attachment_repository.get_all(file_id)
            return aliases or [primary]
        except NotFoundError:
            aliases = self.attachment_metadata_repository.get_legacy_locators(file_id)
            if not aliases:
                raise
            self.attachment_repository.upsert_many(aliases)
            return aliases

    def _get_locators_if_available(self, file_id: str) -> list[AttachmentLocator]:
        try:
            return self._get_locators(file_id)
        except NotFoundError:
            return []

    def _download_availability(self, metadata: AttachmentMetadataObject) -> dict[str, Any]:
        payload = {
            "file_id": metadata.file_id,
            "dataset_id": metadata.dataset_id,
            "meta_id": metadata.meta_id,
            "file_name": metadata.file_name,
            "extension": Path(metadata.file_name or metadata.original_relative_path).suffix.lower().lstrip("."),
            "is_image": metadata.is_image,
            "dangling": metadata.dangling,
            "object_key": metadata.object_key,
            "downloadable": False,
            "reason": "",
        }
        if metadata.dangling:
            payload["reason"] = "dangling_attachment"
            return payload
        if metadata.object_key and self.attachment_data_repository.exists_object_key(metadata.object_key):
            payload["downloadable"] = True
            payload["reason"] = "object_store_available"
            return payload
        local_path = Path(metadata.abs_path) if metadata.abs_path else None
        if local_path and local_path.exists():
            payload["downloadable"] = True
            payload["reason"] = "local_file_available"
            return payload
        payload["reason"] = "attachment_data_missing"
        return payload

    def _save_record_metadata_and_index(
        self,
        *,
        record: RecordObject,
        metadata: AttachmentMetadataObject,
    ) -> list[AttachmentLocator]:
        object_key = self.record_repository.save(record)
        self.attachment_metadata_repository.save(metadata)
        locator = metadata.to_locator()
        self.attachment_metadata_repository.save_legacy_locators(metadata.file_id, [locator])
        self.attachment_repository.replace_for_file_id(metadata.file_id, [locator], metadata)
        self.index_repository.bulk_index([self._build_index_doc(record=record, object_key=object_key)])
        return [locator]

    def _apply_metadata_to_record(
        self,
        record: RecordObject,
        metadata: AttachmentMetadataObject,
    ) -> int:
        updated = 0
        for meta in record.metas:
            if meta.id != metadata.meta_id:
                continue
            for attachment in meta.files:
                if attachment.file_id != metadata.file_id:
                    continue
                attachment.path = metadata.original_relative_path
                attachment.file_name = metadata.file_name
                attachment.is_image_flag = metadata.is_image
                attachment.inferred_is_image = bool(metadata.inferred_image_type)
                attachment.dangling = metadata.dangling
                attachment.object_key = None
                updated += 1
            if metadata.file_id not in meta.attachment_ids:
                meta.attachment_ids = self._unique([*meta.attachment_ids, metadata.file_id])
        if metadata.file_id not in record.attachment_ids:
            record.attachment_ids = self._unique([*record.attachment_ids, metadata.file_id])
        return updated

    def _build_index_doc(self, *, record: RecordObject, object_key: str) -> dict[str, Any]:
        template = self.template_repository.get_template(record.key.template_id or "")
        meta_titles: list[str] = []
        meta_abstracts: list[str] = []
        meta_keywords: list[str] = []
        meta_methods: list[str] = []
        meta_sources: list[str] = []
        meta_contributors: list[str] = []
        meta_reviewers: list[str] = []
        meta_text_chunks: list[str] = []
        content_text_chunks: list[str] = []
        attachment_file_names: list[str] = []
        attachment_extensions: list[str] = []
        attachment_total = 0
        dangling_total = 0
        image_total = 0
        mismatched_total = 0

        for meta in record.metas:
            meta_titles.append(meta.title)
            meta_abstracts.append(meta.abstract)
            meta_keywords.extend(meta.keywords)
            meta_methods.extend(self._choice_values(meta.method))
            meta_sources.extend(self._choice_values(meta.source))
            if meta.contributor:
                meta_contributors.append(meta.contributor)
            if meta.reviewer:
                meta_reviewers.append(meta.reviewer)
            meta_text_chunks.append(
                " ".join(
                    [
                        meta.title,
                        meta.abstract,
                        meta.purpose,
                        meta.reference,
                        meta.contributor,
                        meta.source,
                        meta.method,
                    ]
                )
            )
            content_text_chunks.append(self._flatten_text(meta.content))
            attachment_total += len(meta.files)
            dangling_total += sum(1 for item in meta.files if item.dangling)
            image_total += sum(1 for item in meta.files if item.inferred_is_image)
            mismatched_total += sum(
                1 for item in meta.files if item.inferred_is_image != item.is_image_flag
            )
            for attachment in meta.files:
                file_name = attachment.file_name or Path(attachment.path).name
                if file_name:
                    attachment_file_names.append(file_name)
                suffix = Path(file_name or attachment.path).suffix.lower().lstrip(".")
                if suffix:
                    attachment_extensions.append(suffix)

        return {
            "record_id": record.record_id or record.dataset_id,
            "record_object_key": object_key,
            "attachment_ids": record.attachment_ids,
            "user_id": record.key.user_id,
            "template_id": str(record.key.template_id),
            "project_id": record.key.project_id,
            "subject_id": record.key.subject_id,
            "key_user_id": record.key.user_id,
            "key_template_id": str(record.key.template_id),
            "key_project_id": record.key.project_id,
            "key_subject_id": record.key.subject_id,
            "key_scope_flag": record.key.scope_flag,
            "key_vis_flag": record.key.vis_flag,
            "template_title": template.title if template else "",
            "meta_titles": meta_titles,
            "meta_abstracts": meta_abstracts,
            "meta_keywords": meta_keywords,
            "meta_methods": self._unique(meta_methods),
            "meta_sources": self._unique(meta_sources),
            "meta_contributors": self._unique(meta_contributors),
            "meta_reviewers": self._unique(meta_reviewers),
            "meta_text": " ".join(meta_text_chunks),
            "content_text": " ".join(content_text_chunks),
            "attachment_file_names": self._unique(attachment_file_names),
            "attachment_extensions": self._unique(attachment_extensions),
            "has_attachments": attachment_total > 0,
            "attachment_summary": {
                "total_files": attachment_total,
                "dangling_files": dangling_total,
                "image_files": image_total,
                "non_image_files": max(0, attachment_total - image_total),
                "image_flag_mismatch": mismatched_total,
            },
        }

    def _decode_content(self, content_base64: str) -> bytes:
        try:
            payload = b64decode(content_base64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise BadRequestError("content_base64 is not valid base64") from exc
        if not payload:
            raise BadRequestError("content_base64 decodes to empty payload")
        return payload

    @staticmethod
    def _attachment_path(*, file_id: str, filename: str | None, path: str | None) -> str:
        if path:
            return path.lstrip("/")
        safe_name = Path(filename or file_id).name or file_id
        return f"_multi_object_api/{safe_name}"

    @staticmethod
    def _infer_is_image(path: str) -> bool:
        return Path(path).suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}

    @staticmethod
    def _guess_mime_type(path: str) -> str | None:
        suffix = Path(path).suffix.lower()
        return {
            ".txt": "text/plain",
            ".json": "application/json",
            ".pdf": "application/pdf",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
            ".bmp": "image/bmp",
            ".webp": "image/webp",
        }.get(suffix)

    def _flatten_text(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (str, int, float, bool)):
            return str(value)
        if isinstance(value, list):
            return " ".join(self._flatten_text(item) for item in value)
        if isinstance(value, dict):
            return " ".join(self._flatten_text(item) for item in value.values())
        return str(value)

    def _choice_values(self, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value if str(item).strip()]
        text = str(value).strip()
        return [text] if text else []

    @staticmethod
    def _unique(values: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            if value and value not in seen:
                seen.add(value)
                result.append(value)
        return result
