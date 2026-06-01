from __future__ import annotations

from collections import Counter
from typing import Any

from evaluation.utils import all_docs_from_index, as_list, unique_strings


def discover_task_candidates(
    *,
    index_repository: Any,
    template_index_repository: Any | None,
    experiment_id: str,
    index: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Generate rule-based candidate tasks before oracle feasibility checks."""
    docs = all_docs_from_index(index_repository, index=index, size=max(100, limit * 10))
    families = [
        _attachment_candidates(experiment_id, docs),
        _aggregation_candidates(experiment_id, docs),
    ]
    if template_index_repository is not None:
        families.append(_template_field_candidates(experiment_id, template_index_repository, docs))
    families.append(_record_search_candidates(experiment_id, docs))
    return _round_robin_candidates(families, limit)


def _round_robin_candidates(
    families: list[list[dict[str, Any]]],
    limit: int,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    positions = [0] * len(families)
    while len(candidates) < max(0, limit):
        added = False
        for index, family in enumerate(families):
            position = positions[index]
            if position >= len(family):
                continue
            candidates.append(family[position])
            positions[index] += 1
            added = True
            if len(candidates) >= limit:
                break
        if not added:
            break
    return candidates


def _record_search_candidates(experiment_id: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for doc in docs:
        record_id = doc.get("record_id")
        if not record_id:
            continue
        candidates.append(
            {
                "experiment_id": experiment_id,
                "question": f"查找 record_id 为 {record_id} 的数据",
                "expected_operation": "record_search",
                "expected_constraints": [
                    {"type": "record_id", "field": "record_id", "operator": "eq", "value": str(record_id)}
                ],
                "tags": ["record_search"],
                "difficulty": 1,
                "discovery": {
                    "rule": "record_id_eq",
                    "source_record_id": str(record_id),
                },
            }
        )
    return candidates


def _attachment_candidates(experiment_id: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    extensions = sorted(
        {
            str(extension)
            for doc in docs
            for extension in as_list(doc.get("attachment_extensions"))
            if str(extension).strip()
        }
    )
    candidates: list[dict[str, Any]] = []
    for extension in extensions:
        candidates.append(
            {
                "experiment_id": experiment_id,
                "question": f"查找带 {extension} 附件的数据",
                "expected_operation": "attachment_search",
                "expected_constraints": [
                    {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value": extension},
                    {"type": "has_attachments", "field": "has_attachments", "operator": "eq", "value": True},
                ],
                "tags": ["attachment_filter"],
                "difficulty": 2,
                "discovery": {"rule": "attachment_extension", "extension": extension},
            }
        )
    return candidates


def _aggregation_candidates(experiment_id: str, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter(
        str(extension)
        for doc in docs
        for extension in as_list(doc.get("attachment_extensions"))
        if str(extension).strip()
    )
    if not counts:
        return []
    return [
        {
            "experiment_id": experiment_id,
            "question": "统计每种附件类型的数据量",
            "expected_operation": "aggregation",
            "expected_constraints": [
                {"type": "aggregation", "group_by": "attachment_extensions", "operator": "terms"}
            ],
            "tags": ["aggregation", "attachment_filter"],
            "difficulty": 2,
            "discovery": {
                "rule": "attachment_extension_terms_aggregation",
                "observed_buckets": dict(counts),
            },
        }
    ]


def _template_field_candidates(
    experiment_id: str,
    template_index_repository: Any,
    docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    mappings = template_index_repository.search_field_mappings()
    candidates: list[dict[str, Any]] = []
    seen_fields: set[str] = set()
    for mapping in mappings:
        field_name = str(mapping.get("field_name") or "")
        if not field_name or field_name in seen_fields:
            continue
        record_ids = template_index_repository.search_record_ids_for_mappings([mapping])
        if not record_ids:
            continue
        seen_fields.add(field_name)
        candidates.append(
            {
                "experiment_id": experiment_id,
                "question": f"查找包含模板字段 {field_name} 的数据",
                "expected_operation": "field_query",
                "expected_constraints": [
                    {"type": "template_field", "field": field_name, "operator": "exists"}
                ],
                "tags": ["template_field", "record_search"],
                "difficulty": 2,
                "discovery": {
                    "rule": "template_field_exists",
                    "field_name": field_name,
                    "template_id": mapping.get("template_id"),
                    "field_path": mapping.get("field_path"),
                    "record_ids": record_ids[:20],
                },
            }
        )
        combined = _template_field_attachment_candidate(
            experiment_id,
            field_name,
            record_ids,
            docs,
            mapping,
        )
        if combined:
            candidates.append(combined)
    return candidates


def _template_field_attachment_candidate(
    experiment_id: str,
    field_name: str,
    template_record_ids: list[str],
    docs: list[dict[str, Any]],
    mapping: dict[str, Any],
) -> dict[str, Any] | None:
    template_records = set(template_record_ids)
    extension_by_record: dict[str, list[str]] = {}
    for doc in docs:
        record_id = str(doc.get("record_id") or "")
        if record_id not in template_records:
            continue
        extensions = unique_strings(as_list(doc.get("attachment_extensions")))
        if extensions:
            extension_by_record[record_id] = extensions
    if not extension_by_record:
        return None
    extension = sorted({item for values in extension_by_record.values() for item in values})[0]
    return {
        "experiment_id": experiment_id,
        "question": f"查找包含模板字段 {field_name} 且带 {extension} 附件的数据",
        "expected_operation": "attachment_search",
        "expected_constraints": [
            {"type": "template_field", "field": field_name, "operator": "exists"},
            {"type": "file_extension", "field": "attachment_extensions", "operator": "eq", "value": extension},
            {"type": "has_attachments", "field": "has_attachments", "operator": "eq", "value": True},
        ],
        "tags": ["template_field", "attachment_filter"],
        "difficulty": 3,
        "discovery": {
            "rule": "template_field_plus_attachment_extension",
            "field_name": field_name,
            "extension": extension,
            "template_id": mapping.get("template_id"),
            "field_path": mapping.get("field_path"),
            "record_ids": sorted(extension_by_record)[:20],
        },
    }
