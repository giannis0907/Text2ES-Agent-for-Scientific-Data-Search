from __future__ import annotations

from typing import Any

from repository.index_repository import IndexRepository
from repository.object_repository import RecordObjectRepository
from repository.template_index_repository import TemplateIndexRepository


class SearchService:
    def __init__(
        self,
        index_repository: IndexRepository,
        template_index_repository: TemplateIndexRepository | None = None,
        record_repository: RecordObjectRepository | None = None,
    ) -> None:
        self.index_repository = index_repository
        self.template_index_repository = template_index_repository
        self.record_repository = record_repository

    def search_records(
        self,
        *,
        query_text: str | None,
        filters: dict[str, Any] | None,
        size: int,
        offset: int,
    ) -> dict[str, Any]:
        index_filters, field_filters = _split_field_filters(filters or {})
        field_plan = self._build_field_query_plan(field_filters)
        if field_plan["enabled"]:
            if field_plan["matched_template_ids"]:
                index_filters["key_template_id"] = _merge_template_filters(
                    index_filters.get("key_template_id"),
                    field_plan["matched_template_ids"],
                )
            if field_plan["matched_record_ids"]:
                index_filters["record_id"] = _merge_template_filters(
                    index_filters.get("record_id"),
                    field_plan["matched_record_ids"],
                )
            else:
                return {
                    "total": 0,
                    "items": [],
                    "query_plan": field_plan,
                }

        if index_filters.get("key_template_id") == []:
            return {
                "total": 0,
                "items": [],
                "query_plan": field_plan,
            }

        needs_backsource_filter = (
            field_plan["enabled"]
            and field_plan["value_filter_count"] > 0
            and not field_plan.get("field_record_index_applied", False)
            and self.record_repository is not None
        )
        search_size = max(size + offset, 200) if needs_backsource_filter else size
        search_offset = 0 if needs_backsource_filter else offset
        result = self.index_repository.search(
            query_text=query_text,
            filters=index_filters,
            size=search_size,
            offset=search_offset,
        )
        hits = result["hits"]
        if needs_backsource_filter:
            hits = [
                hit
                for hit in hits
                if self._hit_matches_field_value_filters(hit, field_plan["conditions"])
            ]
            total = len(hits)
            hits = hits[offset : offset + size]
        else:
            total = result["total"]

        items = [_item_from_hit(hit) for hit in hits]
        response = {"total": total, "items": items}
        if field_plan["enabled"]:
            response["query_plan"] = {
                **field_plan,
                "record_backsource_filter_applied": needs_backsource_filter,
                "candidate_total": result["total"],
            }
        return response

    def _build_field_query_plan(self, field_filters: list[dict[str, Any]]) -> dict[str, Any]:
        if not field_filters:
            return {
                "enabled": False,
                "conditions": [],
                "matched_template_ids": [],
                "matched_record_ids": [],
                "value_filter_count": 0,
            }
        if self.template_index_repository is None:
            return {
                "enabled": True,
                "conditions": [],
                "matched_template_ids": [],
                "matched_record_ids": [],
                "value_filter_count": 0,
                "reason": "template index repository is not configured",
            }

        condition_plans: list[dict[str, Any]] = []
        template_sets: list[set[str]] = []
        record_sets: list[set[str]] = []
        for field_filter in field_filters:
            mappings = self.template_index_repository.search_field_mappings(
                field=field_filter.get("field"),
                field_type=field_filter.get("field_type"),
                template_id=field_filter.get("template_id"),
                required=field_filter.get("required"),
                multi=field_filter.get("multi"),
                contains=bool(field_filter.get("contains", False)),
            )
            field_path = field_filter.get("field_path")
            if field_path:
                mappings = [
                    item
                    for item in mappings
                    if item.get("field_path") == field_path
                    or item.get("field_path", "").endswith(f" > {field_path}")
                ]
            mappings = self._confirm_internal_mappings(mappings)
            template_ids = {str(item["template_id"]) for item in mappings}
            if "value" in field_filter:
                record_ids = self.template_index_repository.search_record_ids_for_mappings(
                    mappings,
                    value=field_filter["value"],
                    operator=str(field_filter.get("operator") or "contains"),
                )
            else:
                record_ids = self.template_index_repository.search_record_ids_for_mappings(mappings)
            condition_plans.append(
                {
                    "filter": field_filter,
                    "template_ids": sorted(template_ids),
                    "record_ids": record_ids,
                    "mappings": mappings,
                }
            )
            template_sets.append(template_ids)
            record_sets.append(set(record_ids))

        matched_template_ids = sorted(set.intersection(*template_sets)) if template_sets else []
        matched_record_ids = sorted(set.intersection(*record_sets)) if record_sets else []
        return {
            "enabled": True,
            "conditions": condition_plans,
            "matched_template_ids": matched_template_ids,
            "matched_record_ids": matched_record_ids,
            "field_record_index_applied": True,
            "value_filter_count": sum(
                1 for item in field_filters if "value" in item
            ),
        }

    def _confirm_internal_mappings(self, mappings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.template_index_repository is None:
            return mappings
        fields_by_template: dict[str, dict[str, dict[str, Any]]] = {}
        confirmed: list[dict[str, Any]] = []
        for mapping in mappings:
            template_id = str(mapping.get("template_id"))
            if template_id not in fields_by_template:
                fields_by_template[template_id] = {
                    item["field_path"]: item
                    for item in self.template_index_repository.list_template_fields(template_id)
                }
            internal_field = fields_by_template[template_id].get(str(mapping.get("field_path")))
            if not internal_field:
                continue
            confirmed.append(
                {
                    **mapping,
                    "path_segments": internal_field.get("path_segments") or mapping.get("path_segments"),
                    "internal_field": internal_field,
                }
            )
        return confirmed

    def _hit_matches_field_value_filters(
        self,
        hit: dict[str, Any],
        condition_plans: list[dict[str, Any]],
    ) -> bool:
        if self.record_repository is None:
            return True
        source = hit.get("_source", {})
        record_id = source.get("record_id")
        if not record_id:
            return False
        try:
            record = self.record_repository.get(str(record_id))
        except Exception:  # noqa: BLE001
            return False

        template_id = str(record.key.template_id)
        for condition_plan in condition_plans:
            field_filter = condition_plan["filter"]
            if "value" not in field_filter:
                continue
            mappings = [
                item
                for item in condition_plan["mappings"]
                if str(item.get("template_id")) == template_id
            ]
            if not mappings:
                return False
            expected = field_filter["value"]
            operator = str(field_filter.get("operator") or "contains").lower()
            matched = False
            for meta in record.metas:
                for mapping in mappings:
                    for value in _values_at_path(meta.content, mapping.get("path_segments") or []):
                        if _value_matches(value, expected, operator):
                            matched = True
                            break
                    if matched:
                        break
                if matched:
                    break
            if not matched:
                return False
        return True


def _item_from_hit(hit: dict[str, Any]) -> dict[str, Any]:
    source = hit.get("_source", {})
    return {
        "record_id": source.get("record_id"),
        "record_object_key": source.get("record_object_key"),
        "score": hit.get("_score"),
        "key": {
            "user_id": source.get("key_user_id"),
            "template_id": source.get("key_template_id"),
            "project_id": source.get("key_project_id"),
            "subject_id": source.get("key_subject_id"),
            "scope_flag": source.get("key_scope_flag"),
            "vis_flag": source.get("key_vis_flag"),
        },
        "template_title": source.get("template_title"),
        "meta_titles": source.get("meta_titles", []),
        "attachment_ids": source.get("attachment_ids", []),
        "attachment_summary": source.get("attachment_summary", {}),
    }


def _split_field_filters(filters: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    index_filters = dict(filters)
    field_filters: list[dict[str, Any]] = []
    for key in ("field_filter", "field_filters", "template_field", "template_fields"):
        raw_value = index_filters.pop(key, None)
        if raw_value is None:
            continue
        raw_items = raw_value if isinstance(raw_value, list) else [raw_value]
        for raw_item in raw_items:
            parsed = _parse_field_filter(raw_item)
            if parsed:
                field_filters.append(parsed)

    if "template_id" in index_filters and "key_template_id" not in index_filters:
        index_filters["key_template_id"] = index_filters.pop("template_id")
    return index_filters, field_filters


def _parse_field_filter(raw_item: Any) -> dict[str, Any] | None:
    if isinstance(raw_item, str):
        return {"field": raw_item}
    if not isinstance(raw_item, dict):
        return None

    field = raw_item.get("field") or raw_item.get("field_name") or raw_item.get("name")
    field_path = raw_item.get("field_path") or raw_item.get("path")
    parsed: dict[str, Any] = {}
    if field:
        parsed["field"] = str(field)
    if field_path:
        parsed["field_path"] = str(field_path)
    if "field_type" in raw_item:
        field_type = _optional_int(raw_item.get("field_type"))
        if field_type is not None:
            parsed["field_type"] = field_type
    elif "type" in raw_item:
        field_type = _optional_int(raw_item.get("type"))
        if field_type is not None:
            parsed["field_type"] = field_type
    if "template_id" in raw_item:
        parsed["template_id"] = str(raw_item["template_id"])
    if "required" in raw_item:
        parsed["required"] = bool(raw_item["required"])
    if "multi" in raw_item:
        parsed["multi"] = bool(raw_item["multi"])
    if "contains" in raw_item:
        parsed["contains"] = bool(raw_item["contains"])
    if "value" in raw_item:
        parsed["value"] = raw_item["value"]
    if "operator" in raw_item:
        parsed["operator"] = str(raw_item["operator"])

    if not any(key in parsed for key in ("field", "field_path", "field_type")):
        return None
    return parsed


def _merge_template_filters(existing: Any, matched_template_ids: list[str]) -> Any:
    matched = {str(item) for item in matched_template_ids}
    if existing is None:
        return sorted(matched)
    if isinstance(existing, (list, tuple, set)):
        existing_values = {str(item) for item in existing}
    else:
        existing_values = {str(existing)}
    return sorted(existing_values & matched)


def _values_at_path(value: Any, path_segments: list[str]) -> list[Any]:
    if not path_segments:
        return [value]
    if isinstance(value, list):
        values: list[Any] = []
        for item in value:
            values.extend(_values_at_path(item, path_segments))
        return values
    if not isinstance(value, dict):
        return []
    segment = path_segments[0]
    if segment not in value:
        return []
    return _values_at_path(value[segment], path_segments[1:])


def _value_matches(actual: Any, expected: Any, operator: str) -> bool:
    if operator in {"eq", "exact", "=", "=="}:
        return str(actual) == str(expected)
    if operator == "in":
        expected_values = expected if isinstance(expected, list) else [expected]
        return any(str(actual) == str(item) for item in expected_values)
    if operator in {"gt", "gte", "lt", "lte"}:
        return _numeric_compare(actual, expected, operator)
    return str(expected).casefold() in str(actual).casefold()


def _numeric_compare(actual: Any, expected: Any, operator: str) -> bool:
    try:
        actual_number = float(actual)
        expected_number = float(expected)
    except Exception:  # noqa: BLE001
        return False
    if operator == "gt":
        return actual_number > expected_number
    if operator == "gte":
        return actual_number >= expected_number
    if operator == "lt":
        return actual_number < expected_number
    return actual_number <= expected_number


def _optional_int(value: Any) -> int | None:
    try:
        return int(value)
    except Exception:  # noqa: BLE001
        return None
