"""Execution observation and conservative self-repair for generated plans."""

from __future__ import annotations

import copy
from typing import Any

from service.text2es_agent.constants import _RESULT_SAMPLE_LIMIT, _STRICT_FILTER_FIELDS, _TEXT_SEARCH_FIELDS
from service.text2es_agent.dsl import _add_filter_to_dsl
from service.text2es_agent.utils import _as_list


def _result_total(result: dict[str, Any]) -> int | None:
    """Extract the total hit count from an Elasticsearch response."""
    total = ((result.get("hits") or {}).get("total") or {})
    if isinstance(total, dict):
        value = total.get("value")
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    try:
        return int(total)
    except (TypeError, ValueError):
        return None


def _should_reflect_on_results(raw_results: dict[str, Any]) -> bool:
    """Return whether raw search results require another planning attempt."""
    if not raw_results:
        return False
    totals = [_result_total(result) for result in raw_results.values()]
    known_totals = [total for total in totals if total is not None]
    return bool(known_totals) and all(total == 0 for total in known_totals)


def _results_observation(raw_results: dict[str, Any]) -> dict[str, Any]:
    """Summarize result counts and samples for reflection and memory."""
    return {
        alias: {
            "total": _result_total(result),
            "sample_count": len(((result.get("hits") or {}).get("hits") or [])[:_RESULT_SAMPLE_LIMIT]),
        }
        for alias, result in raw_results.items()
    }


def _build_execution_observation(
    *,
    plan: dict[str, Any],
    raw_results: dict[str, Any],
    tool_results: dict[str, Any],
    schema_context: dict[str, Any],
    requested_size: int | None,
    dsl_max_size: int,
) -> dict[str, Any]:
    """Build a normalized observation from queries, tools, and schema context."""
    result_observation = _results_observation(raw_results)
    unknown_fields = _unknown_dsl_fields(plan, schema_context)
    tool_errors = [
        {
            "alias": alias,
            "name": result.get("name"),
            "error": result.get("error"),
        }
        for alias, result in tool_results.items()
        if isinstance(result, dict) and result.get("status") == "error"
    ]
    too_many_results = []
    threshold = max(1, requested_size or dsl_max_size or 10)
    for alias, observation in result_observation.items():
        total = observation.get("total")
        if isinstance(total, int) and total > threshold:
            too_many_results.append({"alias": alias, "total": total, "threshold": threshold})

    empty_results = bool(result_observation) and all(
        observation.get("total") == 0 for observation in result_observation.values()
    )
    failure_reasons: list[str] = []
    if empty_results:
        failure_reasons.append("empty_results")
    if unknown_fields:
        failure_reasons.append("unknown_dsl_fields")
    if tool_errors:
        failure_reasons.append("tool_errors")
    if too_many_results:
        failure_reasons.append("too_many_results")
    return {
        "result_observation": result_observation,
        "empty_results": empty_results,
        "unknown_fields": unknown_fields,
        "tool_errors": tool_errors,
        "too_many_results": too_many_results,
        "failure_reasons": failure_reasons,
    }


def _should_reflect_on_observation(observation: dict[str, Any]) -> bool:
    """Return whether the observation should trigger reflection."""
    return bool(
        observation.get("empty_results")
        or observation.get("unknown_fields")
        or observation.get("tool_errors")
    )


def _unknown_dsl_fields(
    plan: dict[str, Any],
    schema_context: dict[str, Any],
) -> list[dict[str, Any]]:
    """Find DSL field references that are absent from the index mapping."""
    unknown: list[dict[str, Any]] = []
    for query in plan.get("queries") or []:
        if not isinstance(query, dict):
            continue
        index = str(query.get("index") or "")
        mapping_fields = _mapping_fields(schema_context, index)
        if not mapping_fields:
            continue
        fields = sorted(_dsl_field_refs(query.get("dsl") or {}))
        unknown_fields = [
            field
            for field in fields
            if field not in mapping_fields and not field.endswith(".keyword")
        ]
        if unknown_fields:
            unknown.append(
                {
                    "alias": query.get("alias"),
                    "index": index,
                    "fields": unknown_fields,
                }
            )
    return unknown


def _mapping_fields(schema_context: dict[str, Any], index: str) -> set[str]:
    """Return all flattened mapping fields for an index."""
    mapping = (schema_context.get("mappings") or {}).get(index) or {}
    properties = ((mapping.get(index) or {}).get("mappings") or {}).get("properties") or {}
    if not properties:
        properties = (mapping.get("mappings") or {}).get("properties") or {}
    return _flatten_mapping_properties(properties)


def _flatten_mapping_properties(properties: dict[str, Any], prefix: str = "") -> set[str]:
    """Flatten nested Elasticsearch mapping properties into dotted paths."""
    fields: set[str] = set()
    for name, spec in properties.items():
        field = f"{prefix}.{name}" if prefix else str(name)
        fields.add(field)
        if isinstance(spec, dict) and isinstance(spec.get("properties"), dict):
            fields.update(_flatten_mapping_properties(spec["properties"], field))
    return fields


def _dsl_field_refs(value: Any) -> set[str]:
    """Collect physical field references from a DSL fragment."""
    fields: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"term", "terms", "match", "range"} and isinstance(child, dict):
                if key == "terms" and "field" in child:
                    fields.add(str(child["field"]))
                    continue
                fields.update(str(field) for field in child)
                continue
            if key == "exists" and isinstance(child, dict) and child.get("field"):
                fields.add(str(child["field"]))
                continue
            if key == "multi_match" and isinstance(child, dict):
                fields.update(str(field).split("^", 1)[0] for field in child.get("fields") or [])
                continue
            if key in {"sort"}:
                fields.update(_sort_field_refs(child))
                continue
            if key in {"terms", "avg", "min", "max", "sum", "value_count", "count"} and isinstance(child, dict):
                field = child.get("field")
                if field:
                    fields.add(str(field))
            fields.update(_dsl_field_refs(child))
    elif isinstance(value, list):
        for item in value:
            fields.update(_dsl_field_refs(item))
    return fields


def _sort_field_refs(value: Any) -> set[str]:
    """Collect field references from a sort clause."""
    fields: set[str] = set()
    for item in _as_list(value):
        if isinstance(item, str):
            fields.add(item)
        elif isinstance(item, dict):
            fields.update(str(field) for field in item)
    return fields


def _refine_plan_from_observation(
    plan: dict[str, Any],
    observation: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply conservative deterministic repairs based on execution feedback."""
    actions: list[dict[str, Any]] = []
    refined = copy.deepcopy(plan)
    unknown_fields_by_alias = {
        str(item.get("alias") or ""): set(item.get("fields") or [])
        for item in observation.get("unknown_fields") or []
    }
    for query in refined.get("queries") or []:
        if not isinstance(query, dict):
            continue
        alias = str(query.get("alias") or "")
        dsl = query.get("dsl")
        if not isinstance(dsl, dict):
            continue
        unknown_fields = unknown_fields_by_alias.get(alias) or set()
        if unknown_fields:
            query["dsl"], replaced = _replace_unknown_field_clauses_with_text_search(dsl, unknown_fields)
            if replaced:
                actions.append(
                    {
                        "type": "replace_unknown_fields_with_text_search",
                        "alias": alias,
                        "fields": sorted(unknown_fields),
                    }
                )
        if observation.get("empty_results"):
            query["dsl"], relaxed = _relax_non_strict_term_clauses(query.get("dsl") or {})
            if relaxed:
                actions.append({"type": "relax_term_to_match", "alias": alias, "count": relaxed})
        if _has_download_tool_error(observation):
            _add_filter_to_dsl(query["dsl"], {"term": {"has_attachments": True}})
            actions.append({"type": "add_filter", "alias": alias, "field": "has_attachments", "value": True})
    return refined, actions


def _replace_unknown_field_clauses_with_text_search(
    value: Any,
    unknown_fields: set[str],
) -> tuple[Any, int]:
    """Replace business-field DSL clauses with safe text search."""
    if isinstance(value, list):
        replaced_total = 0
        items = []
        for item in value:
            repaired, replaced = _replace_unknown_field_clauses_with_text_search(item, unknown_fields)
            items.append(repaired)
            replaced_total += replaced
        return items, replaced_total
    if not isinstance(value, dict):
        return value, 0

    for operator in ("term", "terms", "match", "range"):
        child = value.get(operator)
        if isinstance(child, dict):
            matched_fields = [field for field in child if str(field) in unknown_fields]
            if matched_fields:
                text_values = [child[field] for field in matched_fields]
                query_text = " ".join(str(_term_value_text(item)) for item in text_values if item is not None)
                return {"multi_match": {"query": query_text, "fields": _TEXT_SEARCH_FIELDS}}, len(matched_fields)

    repaired: dict[str, Any] = {}
    replaced_total = 0
    for key, child in value.items():
        repaired_child, replaced = _replace_unknown_field_clauses_with_text_search(child, unknown_fields)
        repaired[key] = repaired_child
        replaced_total += replaced
    return repaired, replaced_total


def _relax_non_strict_term_clauses(value: Any) -> tuple[Any, int]:
    """Relax non-identity term filters into match clauses."""
    if isinstance(value, list):
        relaxed_total = 0
        items = []
        for item in value:
            repaired, relaxed = _relax_non_strict_term_clauses(item)
            items.append(repaired)
            relaxed_total += relaxed
        return items, relaxed_total
    if not isinstance(value, dict):
        return value, 0

    term = value.get("term")
    if isinstance(term, dict) and len(term) == 1:
        field, raw = next(iter(term.items()))
        if str(field) not in _STRICT_FILTER_FIELDS:
            return {"match": {field: _term_value(raw)}}, 1

    repaired: dict[str, Any] = {}
    relaxed_total = 0
    for key, child in value.items():
        repaired_child, relaxed = _relax_non_strict_term_clauses(child)
        repaired[key] = repaired_child
        relaxed_total += relaxed
    return repaired, relaxed_total


def _term_value(value: Any) -> Any:
    """Unwrap term query values into raw comparable values."""
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def _term_value_text(value: Any) -> str:
    """Convert a term query value into text for fallback search."""
    value = _term_value(value)
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    return str(value)


def _has_download_tool_error(observation: dict[str, Any]) -> bool:
    """Return whether a download URL tool call failed."""
    return any(
        item.get("name") == "build_attachment_download_url"
        for item in observation.get("tool_errors") or []
    )



__all__ = ['_result_total', '_should_reflect_on_results', '_results_observation', '_build_execution_observation', '_should_reflect_on_observation', '_unknown_dsl_fields', '_mapping_fields', '_flatten_mapping_properties', '_dsl_field_refs', '_sort_field_refs', '_refine_plan_from_observation', '_replace_unknown_field_clauses_with_text_search', '_relax_non_strict_term_clauses', '_term_value', '_term_value_text', '_has_download_tool_error']

