"""Deterministic ES DSL assembly helpers."""

from __future__ import annotations

from typing import Any

from repository.template_index_repository import TemplateIndexRepository

from service.text2es_agent.constants import _TEXT_SEARCH_FIELDS
from service.text2es_agent.utils import _as_list, _normalize_extension


def _default_query_size(default_size: int | None, dsl_max_size: int) -> int:
    """Clamp the requested query size to the configured safety limit."""
    if default_size is None:
        return min(10, dsl_max_size)
    return min(max(0, int(default_size)), dsl_max_size)


def _apply_constraint_to_query(
    query: dict[str, Any],
    constraint: dict[str, Any],
    *,
    template_index_repository: TemplateIndexRepository | None = None,
) -> dict[str, Any] | None:
    """Compile one normalized operation constraint into the ES query DSL."""
    constraint_type = constraint.get("type")
    value = constraint.get("value")
    if constraint_type != "template_field" and (value is None or value == ""):
        return None
    dsl = query.get("dsl")
    if not isinstance(dsl, dict):
        return None
    if constraint_type == "file_extension":
        extensions = [_normalize_extension(item) for item in _as_list(value)]
        extensions = [item for item in extensions if item]
        if not extensions:
            return None
        filter_query = _term_or_terms_filter("attachment_extensions", extensions)
        _add_filter_to_dsl(dsl, filter_query)
        return {"type": "add_filter", "field": "attachment_extensions", "value": extensions}
    if constraint_type == "record_id":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("record_id", values))
        return {"type": "add_filter", "field": "record_id", "value": values}
    if constraint_type == "template_id":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("key_template_id", values))
        return {"type": "add_filter", "field": "key_template_id", "value": values}
    if constraint_type == "project_id":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("key_project_id", values))
        return {"type": "add_filter", "field": "key_project_id", "value": values}
    if constraint_type == "subject_id":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("key_subject_id", values))
        return {"type": "add_filter", "field": "key_subject_id", "value": values}
    if constraint_type == "scope_flag":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("key_scope_flag", values))
        return {"type": "add_filter", "field": "key_scope_flag", "value": values}
    if constraint_type == "vis_flag":
        values = []
        for item in _as_list(value):
            try:
                values.append(int(item))
            except Exception:  # noqa: BLE001
                continue
        if not values:
            return None
        _add_filter_to_dsl(dsl, _term_or_terms_filter("key_vis_flag", values))
        return {"type": "add_filter", "field": "key_vis_flag", "value": values}
    if constraint_type == "meta_method":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("meta_methods", values))
        return {"type": "add_filter", "field": "meta_methods", "value": values}
    if constraint_type == "meta_source":
        values = [str(item) for item in _as_list(value) if str(item).strip()]
        _add_filter_to_dsl(dsl, _term_or_terms_filter("meta_sources", values))
        return {"type": "add_filter", "field": "meta_sources", "value": values}
    if constraint_type == "has_attachments":
        _add_filter_to_dsl(dsl, {"term": {"has_attachments": bool(value)}})
        return {"type": "add_filter", "field": "has_attachments", "value": bool(value)}
    if constraint_type == "attachment_file_name":
        _add_text_must_to_dsl(dsl, str(value), fields=["attachment_file_names"])
        return {"type": "add_text_query", "fields": ["attachment_file_names"], "value": str(value)}
    if constraint_type == "text":
        _add_text_must_to_dsl(dsl, str(value))
        return {"type": "add_text_query", "fields": _TEXT_SEARCH_FIELDS, "value": str(value)}
    if constraint_type == "template_field":
        return _apply_template_field_constraint_to_query(
            dsl,
            constraint,
            template_index_repository=template_index_repository,
        )
    return None


def _apply_template_field_constraint_to_query(
    dsl: dict[str, Any],
    constraint: dict[str, Any],
    *,
    template_index_repository: TemplateIndexRepository | None,
) -> dict[str, Any] | None:
    """Compile a template-field constraint through the template field index."""
    field_name = str(constraint.get("field") or "").strip()
    if not field_name:
        return None
    if template_index_repository is None:
        return {
            "type": "template_field_unavailable",
            "field": field_name,
            "reason": "template index repository is not configured",
        }

    mappings = template_index_repository.search_field_mappings(field=field_name)
    if not mappings:
        mappings = template_index_repository.search_field_mappings(field=field_name, contains=True)
    operator = str(constraint.get("operator") or "contains")
    value = constraint.get("value")
    if value is None:
        record_ids = template_index_repository.search_record_ids_for_mappings(mappings)
    else:
        record_ids = template_index_repository.search_record_ids_for_mappings(
            mappings,
            value=value,
            operator=operator,
        )

    if record_ids:
        filter_query = {"terms": {"record_id": record_ids}}
    else:
        filter_query = {"term": {"record_id": "__no_template_field_match__"}}
    _add_filter_to_dsl(dsl, filter_query)
    return {
        "type": "add_template_field_filter",
        "field": field_name,
        "operator": operator,
        "value": value,
        "matched_mappings": len(mappings),
        "matched_record_ids": record_ids,
    }


def _term_or_terms_filter(field: str, values: list[Any]) -> dict[str, Any]:
    """Build a term or terms filter depending on value cardinality."""
    if len(values) == 1:
        return {"term": {field: values[0]}}
    return {"terms": {field: values}}


def _add_filter_to_dsl(dsl: dict[str, Any], filter_query: dict[str, Any]) -> None:
    """Add a filter clause to a bool query without discarding existing clauses."""
    query = dsl.get("query") or {"match_all": {}}
    if isinstance(query, dict) and "bool" in query and isinstance(query["bool"], dict):
        bool_query = query["bool"]
    else:
        bool_query = {"must": [] if query == {"match_all": {}} else [query], "filter": []}
        dsl["query"] = {"bool": bool_query}
    filters = bool_query.get("filter")
    if filters is None:
        bool_query["filter"] = [filter_query]
    elif isinstance(filters, list):
        filters.append(filter_query)
    else:
        bool_query["filter"] = [filters, filter_query]


def _add_text_must_to_dsl(dsl: dict[str, Any], text: str, *, fields: list[str] | None = None) -> None:
    """Add a multi-field text search clause to a bool query."""
    query = dsl.get("query") or {"match_all": {}}
    text_query = {"multi_match": {"query": text, "fields": fields or _TEXT_SEARCH_FIELDS}}
    if query == {"match_all": {}}:
        dsl["query"] = text_query
        return
    if isinstance(query, dict) and "bool" in query and isinstance(query["bool"], dict):
        must = query["bool"].get("must")
        if must is None:
            query["bool"]["must"] = [text_query]
        elif isinstance(must, list):
            must.append(text_query)
        else:
            query["bool"]["must"] = [must, text_query]
        return
    dsl["query"] = {"bool": {"must": [query, text_query]}}



__all__ = ['_default_query_size', '_apply_constraint_to_query', '_apply_template_field_constraint_to_query', '_term_or_terms_filter', '_add_filter_to_dsl', '_add_text_must_to_dsl']

