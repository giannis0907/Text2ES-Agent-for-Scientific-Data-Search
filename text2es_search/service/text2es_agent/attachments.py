"""Attachment candidate selection and controlled download planning helpers."""

from __future__ import annotations

import copy
from pathlib import PurePosixPath
from typing import Any

from service.text2es_agent.constants import _DOWNLOAD_CONFIRMATION_LIMIT, _IMAGE_EXTENSIONS
from service.text2es_agent.refs import _results_for_refs
from service.text2es_agent.utils import _as_list, _dedupe_strings, _normalize_extension


def _attachment_candidates_from_record(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand a record document into normalized attachment candidates."""
    candidates: list[dict[str, Any]] = []
    record_id = str(record.get("record_id") or record.get("dataset_id") or "")
    for meta in record.get("metas") or []:
        if not isinstance(meta, dict):
            continue
        meta_id = str(meta.get("id") or "")
        for attachment in meta.get("files") or []:
            if not isinstance(attachment, dict):
                continue
            file_name = str(
                attachment.get("file_name")
                or PurePosixPath(str(attachment.get("path") or "")).name
                or attachment.get("file_id")
                or ""
            )
            extension = PurePosixPath(file_name).suffix.lower().lstrip(".")
            candidates.append(
                {
                    "file_id": str(attachment.get("file_id") or ""),
                    "record_id": record_id,
                    "dataset_id": str(record.get("dataset_id") or record_id),
                    "meta_id": meta_id,
                    "meta_title": meta.get("title"),
                    "file_name": file_name,
                    "extension": extension,
                    "is_image": bool(attachment.get("inferred_is_image") or attachment.get("is_image_flag")),
                    "dangling": bool(attachment.get("dangling")),
                }
            )
    return [item for item in candidates if item.get("file_id")]


def _candidate_matches_attachment_plan(candidate: dict[str, Any], operation_plan: dict[str, Any]) -> bool:
    """Check whether an attachment candidate satisfies attachment filters."""
    filters = operation_plan.get("attachment_filters") if isinstance(operation_plan.get("attachment_filters"), dict) else {}
    extensions = (
        filters.get("extensions")
        or filters.get("attachment_extensions")
        or filters.get("extension")
        or filters.get("file_extension")
    )
    if extensions:
        expected = {_normalize_extension(item) for item in _as_list(extensions)}
        if str(candidate.get("extension") or "").lower() not in expected:
            return False
    if filters.get("is_image") is True and not candidate.get("is_image"):
        return False
    attachment_type = str(filters.get("attachment_type") or "").casefold()
    if attachment_type in {"image", "images", "sem"} and not candidate.get("is_image"):
        return False
    keywords = filters.get("file_name_keywords") or filters.get("filename_keywords") or filters.get("file_name")
    if keywords:
        file_name = str(candidate.get("file_name") or "").casefold()
        if not all(str(keyword).casefold() in file_name for keyword in _as_list(keywords)):
            return False
    if filters.get("downloadable") is True and not candidate.get("downloadable"):
        return False
    return True


def _operation_candidate_limit(operation_plan: dict[str, Any]) -> int:
    """Resolve the maximum attachment candidates allowed for an operation."""
    download_selection = (
        operation_plan.get("download_selection")
        if isinstance(operation_plan.get("download_selection"), dict)
        else {}
    )
    attachment_filters = (
        operation_plan.get("attachment_filters")
        if isinstance(operation_plan.get("attachment_filters"), dict)
        else {}
    )
    raw_limit = download_selection.get("limit") or attachment_filters.get("limit") or _DOWNLOAD_CONFIRMATION_LIMIT
    try:
        return max(1, min(int(raw_limit), 100))
    except Exception:  # noqa: BLE001
        return _DOWNLOAD_CONFIRMATION_LIMIT


def _download_candidate_file_ids(
    *,
    llm_plan: dict[str, Any],
    raw_results: dict[str, Any],
    operation_tool_results: dict[str, Any],
    selected_file_ids: list[str] | None,
) -> list[str]:
    """Select downloadable file IDs from candidates and explicit selection."""
    file_ids: list[str] = [str(item) for item in (selected_file_ids or []) if str(item).strip()]
    operation_plan = llm_plan.get("operation_plan") if isinstance(llm_plan.get("operation_plan"), dict) else {}
    download_selection = (
        operation_plan.get("download_selection")
        if isinstance(operation_plan.get("download_selection"), dict)
        else {}
    )
    file_ids.extend(str(item) for item in _as_list(download_selection.get("file_ids") or download_selection.get("file_id")) if str(item).strip())
    candidate_result = ((operation_tool_results.get("attachment_candidates") or {}).get("result") or {})
    for item in candidate_result.get("items") or []:
        if isinstance(item, dict) and item.get("file_id"):
            file_ids.append(str(item["file_id"]))
    if not file_ids:
        normalized_results = _results_for_refs(raw_results)
        for result in normalized_results.values():
            for hit in result.get("hits") or []:
                source = hit.get("source") if isinstance(hit, dict) else {}
                if isinstance(source, dict):
                    file_ids.extend(str(item) for item in source.get("attachment_ids") or [] if str(item).strip())
    return _dedupe_strings(file_ids)


def _download_confirmation_answer(tool_result: dict[str, Any]) -> str:
    """Render a user-facing confirmation message for download candidates."""
    result = tool_result.get("result") if isinstance(tool_result.get("result"), dict) else {}
    availability = result.get("availability") if isinstance(result.get("availability"), dict) else {}
    available_count = len(availability.get("available") or [])
    unavailable_count = len(availability.get("unavailable") or [])
    candidate_count = result.get("candidate_count") or 0
    if result.get("too_many"):
        return (
            f"找到 {candidate_count} 个候选附件，超过单次确认上限 "
            f"{result.get('limit')}。请缩小范围或选择具体 file_id。"
        )
    if candidate_count == 0:
        return "没有找到可用于下载的 file_id，因此不会生成下载链接。"
    return (
        f"找到 {candidate_count} 个候选附件，其中 {available_count} 个可下载、"
        f"{unavailable_count} 个不可下载。请确认后再生成下载链接。"
    )


def _apply_confirmed_download_selection(
    plan: dict[str, Any],
    *,
    selected_file_ids: list[str] | None,
    operation_tool_results: dict[str, Any],
) -> dict[str, Any]:
    """Add download URL tool calls for explicitly confirmed file IDs."""
    if not selected_file_ids:
        return plan
    updated = copy.deepcopy(plan)
    tool_calls = [
        item
        for item in updated.get("tool_calls", [])
        if not (isinstance(item, dict) and item.get("name") == "build_attachment_download_url")
    ]
    for index, file_id in enumerate(_dedupe_strings([str(item) for item in selected_file_ids if str(item).strip()])):
        tool_calls.append(
            {
                "alias": f"download_url_{index + 1}",
                "name": "build_attachment_download_url",
                "args": {"file_id": file_id},
                "purpose": "Build confirmed attachment download URL.",
            }
        )
    updated["tool_calls"] = tool_calls
    return updated



__all__ = ['_attachment_candidates_from_record', '_candidate_matches_attachment_plan', '_operation_candidate_limit', '_download_candidate_file_ids', '_download_confirmation_answer', '_apply_confirmed_download_selection']
