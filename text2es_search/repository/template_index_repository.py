from __future__ import annotations

import json
import re
from typing import Any

from domain.models import RecordObject, TemplateDefinition
from infrastructure.sqlite_db import SqliteDB


_FIELD_PATH_SEPARATOR = " > "
_SPACE_RE = re.compile(r"\s+")
_SCHEMA_METADATA_KEYS = {"_ord", "_head", "t", "unit", "multi"}
_MISSING = object()


class TemplateIndexRepository:
    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._internal_index: list[dict[str, Any]] = []
        self._mapping_index: list[dict[str, Any]] = []
        self._record_index: list[dict[str, Any]] = []

    def rebuild(self, templates: list[TemplateDefinition]) -> dict[str, int]:
        internal_index: list[dict[str, Any]] = []
        mapping_index: list[dict[str, Any]] = []
        for template in templates:
            template_fields = _extract_template_fields(template)
            internal_index.extend(template_fields)
            mapping_index.extend(_mapping_rows_for(template_fields))

        if self._db:
            self._db.execute("DELETE FROM template_internal_index")
            self._db.execute("DELETE FROM field_template_mapping_index")
            self._db.execute("DELETE FROM template_field_record_index")
            self._db.executemany(
                """
                INSERT INTO template_internal_index(
                    template_id,
                    field_path,
                    field_name,
                    normalized_field_name,
                    parent_path,
                    depth,
                    field_order,
                    sort_key,
                    field_type,
                    required,
                    multi,
                    unit,
                    payload_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_internal_insert_params(item) for item in internal_index],
            )
            self._db.executemany(
                """
                INSERT INTO field_template_mapping_index(
                    normalized_field_name,
                    field_name,
                    template_id,
                    field_path,
                    field_type,
                    required,
                    multi,
                    payload_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_mapping_insert_params(item) for item in mapping_index],
            )
        else:
            self._internal_index = internal_index
            self._mapping_index = mapping_index
            self._record_index = []

        return {
            "template_internal_fields": len(internal_index),
            "field_template_mappings": len(mapping_index),
        }

    def clear_record_index(self) -> int:
        if self._db:
            return self._db.execute("DELETE FROM template_field_record_index")
        deleted = len(self._record_index)
        self._record_index = []
        return deleted

    def replace_record(self, record: RecordObject) -> int:
        record_id = record.record_id or record.dataset_id
        if self._db:
            self._db.execute(
                "DELETE FROM template_field_record_index WHERE record_id = ?",
                (record_id,),
            )
        else:
            self._record_index = [
                item for item in self._record_index if item["record_id"] != record_id
            ]
        return self.index_record(record)

    def index_record(self, record: RecordObject) -> int:
        template_id = str(record.key.template_id)
        template_fields = self.list_template_fields(template_id)
        if not template_fields:
            return 0

        record_id = record.record_id or record.dataset_id
        rows: list[dict[str, Any]] = []
        for meta in record.metas:
            for field in template_fields:
                path_segments = field.get("path_segments") or []
                values = _values_at_path(meta.content, path_segments)
                for value in values:
                    for indexable_value in _indexable_values(value):
                        value_text = _value_to_text(indexable_value)
                        row = {
                            "template_id": template_id,
                            "field_path": field["field_path"],
                            "field_name": field["field_name"],
                            "record_id": record_id,
                            "meta_id": meta.id,
                            "value": indexable_value,
                            "value_text": value_text,
                            "normalized_value_text": _normalize_value(value_text),
                            "numeric_value": _optional_float(indexable_value),
                        }
                        rows.append(row)

        if self._db:
            self._db.executemany(
                """
                INSERT INTO template_field_record_index(
                    template_id,
                    field_path,
                    field_name,
                    record_id,
                    meta_id,
                    value_text,
                    normalized_value_text,
                    numeric_value,
                    payload_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_record_insert_params(item) for item in rows],
            )
        else:
            self._record_index.extend(rows)
        return len(rows)

    def list_template_fields(self, template_id: str | int) -> list[dict[str, Any]]:
        if self._db:
            rows = self._db.fetchall(
                """
                SELECT payload_json
                FROM template_internal_index
                WHERE template_id = ?
                ORDER BY sort_key, field_path
                """,
                (str(template_id),),
            )
            return [json.loads(row["payload_json"]) for row in rows]

        return [
            item
            for item in sorted(
                self._internal_index,
                key=lambda row: (row.get("sort_key") or "", row.get("field_path") or ""),
            )
            if item["template_id"] == str(template_id)
        ]

    def search_field_mappings(
        self,
        *,
        field: str | None = None,
        field_type: int | None = None,
        template_id: str | int | None = None,
        required: bool | None = None,
        multi: bool | None = None,
        contains: bool = False,
    ) -> list[dict[str, Any]]:
        if self._db:
            clauses: list[str] = []
            params: list[Any] = []
            if field:
                normalized = _normalize_field_name(field)
                if contains:
                    clauses.append("normalized_field_name LIKE ?")
                    params.append(f"%{normalized}%")
                else:
                    clauses.append("normalized_field_name = ?")
                    params.append(normalized)
            if field_type is not None:
                clauses.append("field_type = ?")
                params.append(field_type)
            if template_id is not None:
                clauses.append("template_id = ?")
                params.append(str(template_id))
            if required is not None:
                clauses.append("required = ?")
                params.append(_bool_to_int(required))
            if multi is not None:
                clauses.append("multi = ?")
                params.append(_bool_to_int(multi))

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = self._db.fetchall(
                f"""
                SELECT payload_json
                FROM field_template_mapping_index
                {where_sql}
                ORDER BY normalized_field_name, template_id, field_path
                """,
                tuple(params),
            )
            return [json.loads(row["payload_json"]) for row in rows]

        filtered = list(self._mapping_index)
        if field:
            normalized = _normalize_field_name(field)
            if contains:
                filtered = [
                    item
                    for item in filtered
                    if normalized in item["normalized_field_name"]
                ]
            else:
                filtered = [
                    item
                    for item in filtered
                    if item["normalized_field_name"] == normalized
                ]
        if field_type is not None:
            filtered = [item for item in filtered if item.get("field_type") == field_type]
        if template_id is not None:
            filtered = [item for item in filtered if item["template_id"] == str(template_id)]
        if required is not None:
            filtered = [item for item in filtered if item.get("required") is required]
        if multi is not None:
            filtered = [item for item in filtered if item.get("multi") is multi]
        return sorted(
            filtered,
            key=lambda row: (
                row.get("normalized_field_name") or "",
                row.get("template_id") or "",
                row.get("field_path") or "",
            ),
        )

    def search_record_ids_for_mappings(
        self,
        mappings: list[dict[str, Any]],
        *,
        value: Any = _MISSING,
        operator: str = "contains",
    ) -> list[str]:
        record_ids: set[str] = set()
        for mapping in mappings:
            record_ids.update(
                self._search_record_ids_for_mapping(
                    template_id=str(mapping.get("template_id")),
                    field_path=str(mapping.get("field_path")),
                    value=value,
                    operator=operator,
                )
            )
        return sorted(record_ids)

    def _search_record_ids_for_mapping(
        self,
        *,
        template_id: str,
        field_path: str,
        value: Any = _MISSING,
        operator: str = "contains",
    ) -> list[str]:
        if self._db:
            clauses = ["template_id = ?", "field_path = ?"]
            params: list[Any] = [template_id, field_path]
            value_sql, value_params = _value_filter_sql(value=value, operator=operator)
            if value_sql:
                clauses.append(value_sql)
                params.extend(value_params)
            rows = self._db.fetchall(
                f"""
                SELECT DISTINCT record_id
                FROM template_field_record_index
                WHERE {' AND '.join(clauses)}
                ORDER BY record_id
                """,
                tuple(params),
            )
            return [str(row["record_id"]) for row in rows]

        return sorted(
            {
                item["record_id"]
                for item in self._record_index
                if item["template_id"] == template_id
                and item["field_path"] == field_path
                and _record_index_value_matches(item, value=value, operator=operator)
            }
        )

    def stats(self) -> dict[str, int]:
        if self._db:
            internal_count = self._db.fetchone("SELECT COUNT(*) AS count FROM template_internal_index")
            mapping_count = self._db.fetchone(
                "SELECT COUNT(*) AS count FROM field_template_mapping_index"
            )
            template_count = self._db.fetchone(
                "SELECT COUNT(DISTINCT template_id) AS count FROM template_internal_index"
            )
            return {
                "templates_indexed": int(template_count["count"] if template_count else 0),
                "template_internal_fields": int(internal_count["count"] if internal_count else 0),
                "field_template_mappings": int(mapping_count["count"] if mapping_count else 0),
                "template_field_record_rows": int(
                    self._db.fetchone("SELECT COUNT(*) AS count FROM template_field_record_index")["count"]
                ),
                "template_field_record_records": int(
                    self._db.fetchone(
                        "SELECT COUNT(DISTINCT record_id) AS count FROM template_field_record_index"
                    )["count"]
                ),
            }
        return {
            "templates_indexed": len({item["template_id"] for item in self._internal_index}),
            "template_internal_fields": len(self._internal_index),
            "field_template_mappings": len(self._mapping_index),
            "template_field_record_rows": len(self._record_index),
            "template_field_record_records": len({item["record_id"] for item in self._record_index}),
        }


def _extract_template_fields(template: TemplateDefinition) -> list[dict[str, Any]]:
    fields = template.fields if isinstance(template.fields, dict) else {}
    content_schema = fields.get("content")
    if not isinstance(content_schema, dict):
        return []
    template_id = str(template.template_id)
    return list(
        _walk_schema(
            schema=content_schema,
            template=template,
            template_id=template_id,
            parent_segments=[],
            order_path=[],
        )
    )


def _walk_schema(
    *,
    schema: dict[str, Any],
    template: TemplateDefinition,
    template_id: str,
    parent_segments: list[str],
    order_path: list[int],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, field_name in enumerate(_ordered_field_names(schema)):
        field_spec = schema.get(field_name)
        if not isinstance(field_spec, dict):
            continue
        path_segments = [*parent_segments, field_name]
        current_order_path = [*order_path, index]
        field_path = _format_path(path_segments)
        parent_path = _format_path(parent_segments) if parent_segments else None
        field_type = _optional_int(field_spec.get("t"))
        misc = field_spec.get("misc") if isinstance(field_spec.get("misc"), dict) else {}
        required = bool(field_spec["r"]) if "r" in field_spec else None
        row = {
            "template_id": template_id,
            "template_title": template.title,
            "category_id": template.category_id,
            "category_name": template.category_name,
            "field_path": field_path,
            "path_segments": path_segments,
            "field_name": field_name,
            "normalized_field_name": _normalize_field_name(field_name),
            "parent_path": parent_path,
            "depth": len(parent_segments),
            "field_order": index,
            "sort_key": _format_sort_key(current_order_path),
            "field_type": field_type,
            "required": required,
            "multi": bool(misc.get("multi", False)),
            "unit": _optional_str(misc.get("unit")),
            "raw": field_spec,
        }
        rows.append(row)
        if isinstance(misc, dict):
            rows.extend(
                _walk_schema(
                    schema=misc,
                    template=template,
                    template_id=template_id,
                    parent_segments=path_segments,
                    order_path=current_order_path,
                )
            )
    return rows


def _ordered_field_names(schema: dict[str, Any]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    order = schema.get("_ord") or schema.get("_head") or []
    if isinstance(order, list):
        for item in order:
            name = str(item)
            if name not in seen and _is_field_spec(schema.get(name)):
                names.append(name)
                seen.add(name)

    for key, value in schema.items():
        name = str(key)
        if name in seen or name in _SCHEMA_METADATA_KEYS:
            continue
        if _is_field_spec(value):
            names.append(name)
            seen.add(name)
    return names


def _is_field_spec(value: Any) -> bool:
    return isinstance(value, dict) and (
        "t" in value
        or "r" in value
        or "misc" in value
        or any(_is_field_spec(child) for child in value.values())
    )


def _mapping_rows_for(internal_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "normalized_field_name": item["normalized_field_name"],
            "field_name": item["field_name"],
            "template_id": item["template_id"],
            "template_title": item["template_title"],
            "category_id": item["category_id"],
            "category_name": item["category_name"],
            "field_path": item["field_path"],
            "path_segments": item["path_segments"],
            "field_type": item["field_type"],
            "required": item["required"],
            "multi": item["multi"],
            "unit": item["unit"],
        }
        for item in internal_rows
    ]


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


def _indexable_values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, int, float, bool)):
        return [value]
    if isinstance(value, list):
        values: list[Any] = []
        for item in value:
            values.extend(_indexable_values(item))
        return values
    if isinstance(value, dict):
        values: list[Any] = []
        for item in value.values():
            values.extend(_indexable_values(item))
        return values
    return [str(value)]


def _record_insert_params(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item["template_id"],
        item["field_path"],
        item["field_name"],
        item["record_id"],
        item["meta_id"],
        item["value_text"],
        item["normalized_value_text"],
        item["numeric_value"],
        json.dumps(item, ensure_ascii=False),
    )


def _record_index_value_matches(
    item: dict[str, Any],
    *,
    value: Any = _MISSING,
    operator: str = "contains",
) -> bool:
    if value is _MISSING:
        return True
    operator = operator.lower()
    if operator in {"eq", "exact", "=", "=="}:
        return item["normalized_value_text"] == _normalize_value(_value_to_text(value))
    if operator == "in":
        values = value if isinstance(value, list) else [value]
        normalized_values = {_normalize_value(_value_to_text(item)) for item in values}
        return item["normalized_value_text"] in normalized_values
    if operator in {"gt", "gte", "lt", "lte"}:
        return _numeric_record_value_matches(item["numeric_value"], value, operator)
    return _normalize_value(_value_to_text(value)) in item["normalized_value_text"]


def _value_filter_sql(*, value: Any = _MISSING, operator: str = "contains") -> tuple[str | None, list[Any]]:
    if value is _MISSING:
        return None, []
    operator = operator.lower()
    if operator in {"eq", "exact", "=", "=="}:
        return "normalized_value_text = ?", [_normalize_value(_value_to_text(value))]
    if operator == "in":
        values = value if isinstance(value, list) else [value]
        placeholders = ", ".join("?" for _ in values)
        return (
            f"normalized_value_text IN ({placeholders})",
            [_normalize_value(_value_to_text(item)) for item in values],
        )
    if operator in {"gt", "gte", "lt", "lte"}:
        comparator = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
        try:
            numeric_value = float(value)
        except Exception:  # noqa: BLE001
            return "1 = 0", []
        return f"numeric_value IS NOT NULL AND numeric_value {comparator} ?", [numeric_value]
    return "normalized_value_text LIKE ?", [f"%{_normalize_value(_value_to_text(value))}%"]


def _numeric_record_value_matches(actual: float | None, expected: Any, operator: str) -> bool:
    if actual is None:
        return False
    try:
        expected_number = float(expected)
    except Exception:  # noqa: BLE001
        return False
    if operator == "gt":
        return actual > expected_number
    if operator == "gte":
        return actual >= expected_number
    if operator == "lt":
        return actual < expected_number
    return actual <= expected_number


def _value_to_text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _normalize_value(value: str) -> str:
    return _SPACE_RE.sub(" ", str(value).strip().casefold())


def _internal_insert_params(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item["template_id"],
        item["field_path"],
        item["field_name"],
        item["normalized_field_name"],
        item["parent_path"],
        item["depth"],
        item["field_order"],
        item["sort_key"],
        item["field_type"],
        _optional_bool_to_int(item["required"]),
        _bool_to_int(item["multi"]),
        item["unit"],
        json.dumps(item, ensure_ascii=False),
    )


def _mapping_insert_params(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        item["normalized_field_name"],
        item["field_name"],
        item["template_id"],
        item["field_path"],
        item["field_type"],
        _optional_bool_to_int(item["required"]),
        _bool_to_int(item["multi"]),
        json.dumps(item, ensure_ascii=False),
    )


def _format_path(path_segments: list[str]) -> str:
    return _FIELD_PATH_SEPARATOR.join(path_segments)


def _format_sort_key(order_path: list[int]) -> str:
    return ".".join(f"{item:04d}" for item in order_path)


def _normalize_field_name(field_name: str) -> str:
    return _SPACE_RE.sub(" ", str(field_name).strip().casefold())


def _optional_int(value: Any) -> int | None:
    try:
        return int(value)
    except Exception:  # noqa: BLE001
        return None


def _optional_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except Exception:  # noqa: BLE001
        return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _optional_bool_to_int(value: bool | None) -> int | None:
    if value is None:
        return None
    return _bool_to_int(value)


def _bool_to_int(value: bool) -> int:
    return 1 if value else 0
