from __future__ import annotations

from typing import Any


def result_hits(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    hits = raw_result.get("hits") if isinstance(raw_result, dict) else {}
    if isinstance(hits, dict):
        items = hits.get("hits") or []
    else:
        items = raw_result.get("hits") or []
    return [item for item in items if isinstance(item, dict)]


def hit_source(hit: dict[str, Any]) -> dict[str, Any]:
    source = hit.get("_source")
    if source is None:
        source = hit.get("source")
    return source if isinstance(source, dict) else {}


def result_total(raw_result: dict[str, Any]) -> int:
    hits = raw_result.get("hits") if isinstance(raw_result, dict) else {}
    if isinstance(hits, dict):
        total = hits.get("total")
        if isinstance(total, dict):
            return int(total.get("value") or 0)
        return int(total or 0)
    return int(raw_result.get("total") or 0)


def all_docs_from_index(index_repository: Any, *, index: str, size: int = 1000) -> list[dict[str, Any]]:
    result = index_repository.search_dsl(
        index=index,
        dsl={"query": {"match_all": {}}, "size": size},
    )
    return [hit_source(hit) for hit in result_hits(result)]


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def unique_strings(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def record_ids_from_debug(debug_response: dict[str, Any]) -> list[str]:
    record_ids: list[str] = []
    for result in (debug_response.get("raw_results") or {}).values():
        for hit in result_hits(result):
            source = hit_source(hit)
            record_id = source.get("record_id") or source.get("dataset_id") or hit.get("_id")
            if record_id:
                record_ids.append(str(record_id))
    for tool_result in (debug_response.get("tool_results") or {}).values():
        if not isinstance(tool_result, dict):
            continue
        record_ids.extend(_record_ids_from_payload(tool_result.get("result")))
    return unique_strings(record_ids)


def _record_ids_from_payload(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        values: list[str] = []
        record_id = payload.get("record_id") or payload.get("dataset_id")
        if record_id:
            values.append(str(record_id))
        for item in payload.values():
            values.extend(_record_ids_from_payload(item))
        return values
    if isinstance(payload, list):
        values: list[str] = []
        for item in payload:
            values.extend(_record_ids_from_payload(item))
        return values
    return []


def file_ids_from_debug(debug_response: dict[str, Any]) -> list[str]:
    file_ids: list[str] = []
    for result in (debug_response.get("raw_results") or {}).values():
        for hit in result_hits(result):
            source = hit_source(hit)
            file_ids.extend(as_list(source.get("attachment_ids")))
    for tool_result in (debug_response.get("tool_results") or {}).values():
        if not isinstance(tool_result, dict):
            continue
        payload = tool_result.get("result")
        if isinstance(payload, dict):
            file_ids.extend(_file_ids_from_payload(payload))
    return unique_strings(file_ids)


def _file_ids_from_payload(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        values: list[str] = []
        if payload.get("file_id"):
            values.append(str(payload["file_id"]))
        for item in payload.values():
            values.extend(_file_ids_from_payload(item))
        return values
    if isinstance(payload, list):
        values: list[str] = []
        for item in payload:
            values.extend(_file_ids_from_payload(item))
        return values
    return []
