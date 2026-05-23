from __future__ import annotations

import ast
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from domain.models import (
    ALLOWED_SCOPE_FLAGS,
    ALLOWED_VIS_FLAGS,
    AttachmentLocator,
    AttachmentMetadataObject,
    FileAttachment,
    ImportStats,
    MetaObject,
    RecordKey,
    RecordObject,
    TemplateDefinition,
)
from domain.parsers import (
    extract_uuid_strings,
    flatten_text,
    guess_mime_type,
    infer_image_type_from_path,
    infer_is_image_from_path,
    load_json_file,
    load_json_with_encodings,
    normalize_keywords,
    safe_rel_media_path,
)
from repository.attachment_metadata_repository import (
    AttachmentDataRepository,
    AttachmentMetadataRepository,
)
from repository.attachment_repository import AttachmentRepository
from repository.import_stats_repository import ImportStatsRepository
from repository.index_repository import IndexRepository
from repository.object_repository import RecordObjectRepository
from repository.template_index_repository import TemplateIndexRepository
from repository.template_repository import ProjectSubjectContext, TemplateRepository


@dataclass
class ImportRequest:
    export_root: Path
    datasets_dir: Path | None = None
    recreate_index: bool = True


class ImportService:
    def __init__(
        self,
        *,
        template_repository: TemplateRepository,
        record_repository: RecordObjectRepository,
        attachment_repository: AttachmentRepository,
        attachment_metadata_repository: AttachmentMetadataRepository,
        attachment_data_repository: AttachmentDataRepository,
        index_repository: IndexRepository,
        stats_repository: ImportStatsRepository,
        media_root: Path,
        batch_size: int = 500,
        template_index_repository: TemplateIndexRepository | None = None,
    ) -> None:
        self.template_repository = template_repository
        self.template_index_repository = template_index_repository
        self.record_repository = record_repository
        self.attachment_repository = attachment_repository
        self.attachment_metadata_repository = attachment_metadata_repository
        self.attachment_data_repository = attachment_data_repository
        self.index_repository = index_repository
        self.stats_repository = stats_repository
        self.media_root = media_root.resolve()
        self.batch_size = batch_size
        self.logger = logging.getLogger(self.__class__.__name__)

    def run_import(self, request: ImportRequest) -> ImportStats:
        stats = ImportStats()
        self.stats_repository.set_current(stats)
        export_root = request.export_root.resolve()
        datasets_dir = (request.datasets_dir or (export_root / "datasets")).resolve()
        self.logger.info("Starting import from export_root=%s datasets_dir=%s", export_root, datasets_dir)

        self._load_reference_data(export_root, stats)
        self.attachment_repository.clear()
        if self.template_index_repository:
            self.template_index_repository.clear_record_index()
        self.index_repository.ensure_index(recreate=request.recreate_index)

        dataset_files = sorted(datasets_dir.glob("*.json"))
        stats.dataset_files_total = len(dataset_files)
        self.stats_repository.set_current(stats)

        indexed_batch: list[dict[str, Any]] = []
        seen_dataset_ids: set[str] = set()
        attachment_locator_index: dict[str, list[AttachmentLocator]] = {}
        project_ctx = self.template_repository.project_context()

        for file_index, dataset_file in enumerate(dataset_files, start=1):
            try:
                rows = load_json_file(dataset_file)
            except Exception as exc:  # noqa: BLE001
                stats.add_warning(f"{dataset_file.name}: JSON decode failed ({exc})")
                self.stats_repository.set_current(stats)
                continue

            if not isinstance(rows, list):
                stats.add_warning(f"{dataset_file.name}: root is not list")
                self.stats_repository.set_current(stats)
                continue

            stats.dataset_files_processed += 1
            for row_index, row in enumerate(rows):
                stats.rows_total += 1
                parsed = self._parse_wrapped_row(
                    row=row,
                    source_file=dataset_file.name,
                    row_index=row_index,
                    project_ctx=project_ctx,
                    stats=stats,
                )
                if not parsed:
                    continue

                record, attachment_locators, attachment_metadata_objects = parsed
                if record.dataset_id in seen_dataset_ids:
                    stats.add_warning(f"duplicate dataset_id overwritten: {record.dataset_id}")
                seen_dataset_ids.add(record.dataset_id)

                object_key = self.record_repository.save(record)
                stats.record_objects_written += 1
                stats.object_store_writes += 1
                if self.template_index_repository:
                    self.template_index_repository.replace_record(record)
                self.attachment_repository.upsert_metadata_many(attachment_metadata_objects)
                self.attachment_repository.upsert_many(attachment_locators)
                for locator in attachment_locators:
                    attachment_locator_index.setdefault(locator.file_id, []).append(locator)

                index_doc = self._build_index_doc(record=record, object_key=object_key)
                indexed_batch.append(index_doc)
                if len(indexed_batch) >= self.batch_size:
                    indexed_count = self.index_repository.bulk_index(indexed_batch)
                    stats.es_indexed_docs += indexed_count
                    stats.es_docs_written += indexed_count
                    indexed_batch.clear()
                    self.stats_repository.set_current(stats)

            if file_index == stats.dataset_files_processed or file_index % 10 == 0:
                self.stats_repository.set_current(stats)

        if indexed_batch:
            indexed_count = self.index_repository.bulk_index(indexed_batch)
            stats.es_indexed_docs += indexed_count
            stats.es_docs_written += indexed_count
            self.stats_repository.set_current(stats)

        if _skip_legacy_locator_index():
            stats.attachment_locator_writes = 0
            stats.add_warning("legacy attachment locator object index skipped")
        else:
            stats.attachment_locator_writes = self._persist_attachment_locator_index(attachment_locator_index)
            stats.object_store_writes += stats.attachment_locator_writes
        self.stats_repository.set_current(stats)

        stats.finalize()
        self.stats_repository.set_last(stats)
        self.logger.info(
            "Import complete records=%s metas=%s indexed=%s warnings=%s",
            stats.records_total,
            stats.metas_total,
            stats.es_indexed_docs,
            len(stats.warnings),
        )
        return stats

    def _persist_attachment_locator_index(
        self,
        locator_index: dict[str, list[AttachmentLocator]],
    ) -> int:
        writes = 0
        for file_id, locators in locator_index.items():
            self.attachment_metadata_repository.save_legacy_locators(file_id, locators)
            writes += 1
        return writes

    def _load_reference_data(self, export_root: Path, stats: ImportStats) -> None:
        templates_payload = load_json_file(export_root / "templates.json")
        users_payload = load_json_file(export_root / "users.json")
        project_subjects_payload = load_json_file(export_root / "projects_subjects.json")
        category_tree_payload, category_encoding = load_json_with_encodings(
            export_root / "category_tree.json",
            ["gb18030", "utf-8"],
        )
        stats.add_warning(f"category_tree decoded with {category_encoding}")

        category_name_map = {
            str(key): value
            for key, value in (category_tree_payload.get("id_name_map") or {}).items()
        }
        templates = self._parse_templates(templates_payload, category_name_map)
        users = self._parse_users(users_payload)
        project_ctx = self._parse_projects_subjects(project_subjects_payload)

        self.template_repository.set_templates(templates)
        self.template_repository.set_users(users)
        self.template_repository.set_project_context(project_ctx)
        self.template_repository.set_category_tree(category_tree_payload)
        if self.template_index_repository:
            self.template_index_repository.rebuild(templates)

        stats.templates_total = len(templates)
        stats.users_total = len(users)
        stats.projects_total = len(project_ctx.projects)
        stats.subjects_total = len(project_ctx.subject_to_project)

    def _parse_templates(
        self,
        payload: Any,
        category_name_map: dict[str, Any],
    ) -> list[TemplateDefinition]:
        templates: list[TemplateDefinition] = []
        if not isinstance(payload, list):
            return templates
        for item in payload:
            if not isinstance(item, dict):
                continue
            fields = item.get("fields") or {}
            template_id = item.get("pk")
            category_id = fields.get("category")
            templates.append(
                TemplateDefinition(
                    template_id=template_id,
                    title=str(fields.get("title", "")),
                    category_id=category_id,
                    category_name=category_name_map.get(str(category_id)),
                    fields=fields,
                )
            )
        return templates

    def _parse_users(self, payload: Any) -> dict[str, dict[str, Any]]:
        users: dict[str, dict[str, Any]] = {}
        if not isinstance(payload, list):
            return users
        for item in payload:
            if not isinstance(item, dict):
                continue
            pk = str(item.get("pk"))
            users[pk] = item.get("fields") or {}
        return users

    def _parse_projects_subjects(self, payload: Any) -> ProjectSubjectContext:
        projects: dict[str, dict[str, Any]] = {}
        subject_to_project: dict[str, str] = {}
        if not isinstance(payload, list):
            return ProjectSubjectContext(projects=projects, subject_to_project=subject_to_project)
        for project in payload:
            if not isinstance(project, dict):
                continue
            project_id = str(project.get("id"))
            projects[project_id] = project
            for subject in project.get("subjects") or []:
                if not isinstance(subject, dict):
                    continue
                subject_id = str(subject.get("id"))
                subject_to_project[subject_id] = project_id
        return ProjectSubjectContext(projects=projects, subject_to_project=subject_to_project)

    def _parse_wrapped_row(
        self,
        *,
        row: Any,
        source_file: str,
        row_index: int,
        project_ctx: ProjectSubjectContext,
        stats: ImportStats,
    ) -> tuple[RecordObject, list[AttachmentLocator], list[AttachmentMetadataObject]] | None:
        if row == []:
            stats.rows_empty_wrapper += 1
            return None
        if not isinstance(row, list) or len(row) != 1 or not isinstance(row[0], dict):
            stats.rows_invalid_wrapper += 1
            stats.add_warning(f"{source_file}:{row_index} invalid row wrapper")
            return None

        payload = row[0]
        dataset_id = str(payload.get("dataset_id") or "").strip()
        if not dataset_id:
            stats.rows_invalid_wrapper += 1
            stats.add_warning(f"{source_file}:{row_index} missing dataset_id")
            return None

        raw_key = payload.get("key")
        if not isinstance(raw_key, list):
            stats.rows_invalid_wrapper += 1
            stats.add_warning(f"{source_file}:{row_index} key is not list")
            return None
        if len(raw_key) < 6:
            raw_key = raw_key + [None] * (6 - len(raw_key))

        user_id = _opt_str(raw_key[0])
        template_id = raw_key[1]
        project_id = _opt_str(raw_key[2])
        subject_id = _opt_str(raw_key[3])
        scope_flag = _opt_str(raw_key[4]) or ""
        vis_flag = _to_int(raw_key[5], default=-1)

        if user_id is None:
            stats.null_user_count += 1
            stats.add_warning(f"{dataset_id}: key[0] user_id is null")

        if project_id and project_id not in project_ctx.projects:
            stats.missing_project_count += 1
            stats.add_warning(f"{dataset_id}: project_id missing mapping ({project_id})")
        if subject_id and subject_id not in project_ctx.subject_to_project:
            stats.missing_subject_count += 1
            stats.add_warning(f"{dataset_id}: subject_id missing mapping ({subject_id})")

        if scope_flag not in ALLOWED_SCOPE_FLAGS:
            stats.invalid_scope_count += 1
            stats.add_warning(f"{dataset_id}: invalid scope_flag={scope_flag}")
        if vis_flag not in ALLOWED_VIS_FLAGS:
            stats.invalid_vis_count += 1
            stats.add_warning(f"{dataset_id}: invalid vis_flag={vis_flag}")

        metas_payload = payload.get("metas")
        if not isinstance(metas_payload, list):
            metas_payload = []
            stats.add_warning(f"{dataset_id}: metas is not list")

        metas: list[MetaObject] = []
        attachment_locators: list[AttachmentLocator] = []
        attachment_metadata_objects: list[AttachmentMetadataObject] = []
        record_attachment_ids: list[str] = []

        for meta_item in metas_payload:
            if not isinstance(meta_item, dict):
                continue
            stats.metas_total += 1
            meta_id = str(meta_item.get("id") or "")
            files_payload = meta_item.get("files")
            if not isinstance(files_payload, list):
                files_payload = []
            attachments: list[FileAttachment] = []
            meta_attachment_ids: list[str] = []
            file_id_set: set[str] = set()

            for file_item in files_payload:
                if not isinstance(file_item, dict):
                    continue
                file_id = str(file_item.get("file_id") or "").strip()
                if not file_id:
                    continue
                rel_path = safe_rel_media_path(str(file_item.get("path") or ""))
                abs_path = self._resolve_media_abs_path(rel_path)
                is_image_flag = _to_bool(file_item.get("is_image"))
                inferred_is_image = infer_is_image_from_path(rel_path)
                inferred_image_type = infer_image_type_from_path(rel_path)
                mime_type = guess_mime_type(rel_path)
                dangling = not self._media_path_is_readable(abs_path)
                attachment_object_key = self.attachment_data_repository.object_key_for(file_id)
                if dangling:
                    stats.dangling_attachment_count += 1
                    attachment_object_key = None
                else:
                    self.attachment_data_repository.save_from_path(file_id, abs_path)
                    stats.attachment_object_writes += 1
                    stats.attachment_data_objects_written += 1
                    stats.object_store_writes += 1
                if is_image_flag != inferred_is_image:
                    stats.image_flag_mismatch_count += 1

                metadata = AttachmentMetadataObject(
                    file_id=file_id,
                    dataset_id=dataset_id,
                    meta_id=meta_id,
                    file_name=abs_path.name if abs_path.name else Path(rel_path).name,
                    original_relative_path=rel_path,
                    abs_path=str(abs_path),
                    object_key=attachment_object_key,
                    mime_type=mime_type,
                    is_image=is_image_flag,
                    inferred_image_type=inferred_image_type,
                    dangling=dangling,
                )
                self.attachment_metadata_repository.save(metadata)
                attachment_metadata_objects.append(metadata)
                stats.attachment_metadata_objects_written += 1
                stats.object_store_writes += 1

                attachment = FileAttachment(
                    file_id=file_id,
                    path=rel_path,
                    is_image_flag=is_image_flag,
                    inferred_is_image=inferred_is_image,
                    abs_path="",
                    dangling=dangling,
                    object_key=None,
                    file_name=metadata.file_name,
                )
                attachments.append(attachment)
                file_id_set.add(file_id)
                meta_attachment_ids.append(file_id)
                record_attachment_ids.append(file_id)
                attachment_locators.append(
                    AttachmentLocator(
                        file_id=file_id,
                        dataset_id=dataset_id,
                        meta_id=meta_id,
                        path=rel_path,
                        abs_path=str(abs_path),
                        dangling=dangling,
                        is_image_flag=is_image_flag,
                        inferred_is_image=inferred_is_image,
                        object_key=attachment_object_key,
                    )
                )

            content = meta_item.get("content")
            content_file_ids = sorted(extract_uuid_strings(content))
            stats.content_uuid_refs_total += len(content_file_ids)
            unresolved_content_file_ids = sorted(set(content_file_ids) - file_id_set)
            if unresolved_content_file_ids:
                stats.content_uuid_unresolved_count += len(unresolved_content_file_ids)
                stats.add_warning(
                    f"{dataset_id}:{meta_id} unresolved content file_ids="
                    f"{','.join(unresolved_content_file_ids[:5])}"
                )

            metas.append(
                MetaObject(
                    id=meta_id,
                    title=str(meta_item.get("title") or ""),
                    doi=_opt_str(meta_item.get("doi")),
                    abstract=str(meta_item.get("abstract") or ""),
                    keywords=normalize_keywords(meta_item.get("keywords")),
                    purpose=str(meta_item.get("purpose") or ""),
                    reference=str(meta_item.get("reference") or ""),
                    contributor=str(meta_item.get("contributor") or ""),
                    source=str(meta_item.get("source") or ""),
                    method=str(meta_item.get("method") or ""),
                    reviewer=_opt_str(meta_item.get("reviewer")),
                    institution=str(meta_item.get("institution") or ""),
                    review_time=_opt_str(meta_item.get("review_time")),
                    public_date=_opt_str(meta_item.get("public_date")),
                    content=content,
                    files=attachments,
                    content_file_ids=content_file_ids,
                    unresolved_content_file_ids=unresolved_content_file_ids,
                    attachment_ids=_unique_preserve_order(meta_attachment_ids),
                )
            )

        record_attachment_ids = _unique_preserve_order(record_attachment_ids)
        record = RecordObject(
            key=RecordKey(
                user_id=user_id,
                template_id=template_id,
                project_id=project_id,
                subject_id=subject_id,
                scope_flag=scope_flag,
                vis_flag=vis_flag,
            ),
            dataset_id=dataset_id,
            metas=metas,
            record_id=dataset_id,
            attachment_ids=record_attachment_ids,
        )
        stats.records_total += 1
        return record, attachment_locators, attachment_metadata_objects

    def _resolve_media_abs_path(self, rel_path: str) -> Path:
        candidate = (self.media_root / rel_path).resolve()
        return candidate

    def _media_path_is_readable(self, path: Path) -> bool:
        if self.media_root not in path.parents:
            return False
        return path.is_file()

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
            meta_methods.extend(_choice_values(meta.method))
            meta_sources.extend(_choice_values(meta.source))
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
            content_text_chunks.append(flatten_text(meta.content))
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
                extension = _file_extension(file_name or attachment.path)
                if extension:
                    attachment_extensions.append(extension)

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
            "meta_methods": _unique_preserve_order(meta_methods),
            "meta_sources": _unique_preserve_order(meta_sources),
            "meta_contributors": _unique_preserve_order(meta_contributors),
            "meta_reviewers": _unique_preserve_order(meta_reviewers),
            "meta_text": " ".join(meta_text_chunks),
            "content_text": " ".join(content_text_chunks),
            "attachment_file_names": _unique_preserve_order(attachment_file_names),
            "attachment_extensions": _unique_preserve_order(attachment_extensions),
            "has_attachments": attachment_total > 0,
            "attachment_summary": {
                "total_files": attachment_total,
                "dangling_files": dangling_total,
                "image_files": image_total,
                "non_image_files": max(0, attachment_total - image_total),
                "image_flag_mismatch": mismatched_total,
            },
        }


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _to_int(value: Any, *, default: int) -> int:
    try:
        return int(value)
    except Exception:  # noqa: BLE001
        return default


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def _skip_legacy_locator_index() -> bool:
    return os.getenv("SKIP_LEGACY_LOCATOR_INDEX", "").strip().lower() in {"1", "true", "yes", "on"}


def _choice_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = ast.literal_eval(text)
        except Exception:  # noqa: BLE001
            parsed = None
        if isinstance(parsed, (list, tuple, set)):
            return [str(item) for item in parsed if str(item).strip()]
    return [text]


def _file_extension(file_name: str) -> str | None:
    suffix = Path(file_name).suffix.lower().lstrip(".")
    return suffix or None


def _unique_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result
