"""Operation-centric planner normalization and deterministic query compilation."""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from repository.template_index_repository import TemplateIndexRepository

from service.text2es_agent.constants import (
    _AGGREGATION_FIELDS,
    _IMAGE_EXTENSIONS,
    _OPERATION_VALUES,
    _PLANNING_STRATEGIES,
    _TARGET_LEVEL_VALUES,
)
from service.text2es_agent.dsl import _apply_constraint_to_query, _default_query_size
from service.text2es_agent.utils import _as_list, _dedupe_strings

_RECORD_ID_QUERY_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:record_id|dataset_id)(?![A-Za-z0-9_])"
    r"\s*(?:为|是|=|:|：)?\s*([A-Za-z0-9][A-Za-z0-9_-]*)",
    re.IGNORECASE,
)

def _compile_plan_with_deterministic_planner(
    plan: dict[str, Any],
    *,
    default_index: str,
    default_size: int | None,
    default_offset: int,
    dsl_max_size: int,
    template_index_repository: TemplateIndexRepository | None = None,
    template_repository: Any | None = None,
    question: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Normalize the LLM plan and deterministically compile safe queries."""
    compiled = copy.deepcopy(plan)
    raw_operation_plan = compiled.get("operation_plan")
    operation_plan = _normalized_operation_plan(
        raw_operation_plan,
        fallback_plan=compiled,
        question=question,
        template_repository=template_repository,
        template_index_repository=template_index_repository,
    )
    compiled["operation_plan"] = operation_plan
    operation_constraints = _constraints_from_operation_plan(operation_plan)
    constraints = _dedupe_constraints(
        [
            *_normalized_constraints(compiled.get("constraints") or []),
            *operation_constraints,
        ]
    )
    question_record_id = _record_id_from_question(question)
    if question_record_id and not any(item.get("type") == "record_id" for item in constraints):
        constraints.insert(
            0,
            _constraint(
                "record_id",
                value=question_record_id,
                purpose="Compiled from explicit record_id in user question.",
            ),
    )
    compiled["constraints"] = constraints
    route_actions = [_llm_operation_route_action(operation_plan)]
    actions: list[dict[str, Any]] = []
    direct_record_id = _direct_record_lookup_id(
        operation_plan=operation_plan,
        constraints=constraints,
        question_record_id=question_record_id,
        tool_calls=compiled.get("tool_calls"),
    )
    if direct_record_id:
        actions.extend(route_actions)
        operation_plan["tools"] = ["get_record"]
        operation_plan["workflow"] = [
            "INTENT_CLASSIFICATION",
            "DIRECT_RECORD_LOOKUP",
            "ANSWER_SUMMARY",
        ]
        actions.append(
            {
                "type": "apply_direct_record_lookup_policy",
                "tools": operation_plan["tools"],
                "workflow": operation_plan["workflow"],
            }
        )
        actions.extend(_compile_direct_record_lookup(compiled, direct_record_id))
        compiled["queries"] = []
        return compiled, {
            "operation_plan": operation_plan,
            "constraints": constraints,
            "actions": actions,
            "changed": True,
            "usage": (
                "Deterministic planner recognized one exact record_id and compiled a direct "
                "read-only get_record tool call. Elasticsearch search is skipped."
            ),
        }
    if not constraints and operation_plan.get("operation") != "aggregation":
        return compiled, {
            "operation_plan": operation_plan,
            "constraints": [],
            "actions": route_actions,
            "changed": False,
        }

    queries = compiled.get("queries")
    if not isinstance(queries, list) or not queries:
        queries = [
            {
                "alias": "records",
                "index": default_index,
                "dsl": {"query": {"match_all": {}}, "size": _default_query_size(default_size, dsl_max_size)},
                "purpose": "Compiled default search from constraints.",
            }
        ]
        compiled["queries"] = queries
        actions.append({"type": "create_default_query", "alias": "records"})

    for query in queries:
        if not isinstance(query, dict):
            continue
        query.setdefault("alias", "records")
        query.setdefault("index", default_index)
        query.setdefault("purpose", "Compiled safe query from LLM constraints.")
        dsl = query.get("dsl")
        if not isinstance(dsl, dict):
            dsl = {"query": {"match_all": {}}}
            query["dsl"] = dsl
        dsl.setdefault("query", {"match_all": {}})
        dsl.setdefault("size", _default_query_size(default_size, dsl_max_size))
        if default_offset > 0:
            dsl.setdefault("from", default_offset)

        for constraint in constraints:
            action = _apply_constraint_to_query(
                query,
                constraint,
                template_index_repository=template_index_repository,
            )
            if action:
                actions.append(action)

    tool_actions = _compile_tool_calls_from_constraints(compiled, constraints)
    actions.extend(tool_actions)
    if operation_plan.get("operation") == "aggregation":
        for query in queries:
            if not isinstance(query, dict):
                continue
            action = _apply_aggregation_operation_to_query(query, operation_plan)
            if action:
                actions.append(action)
    actions.extend(route_actions)
    return compiled, {
        "operation_plan": operation_plan,
        "constraints": constraints,
        "actions": actions,
        "changed": bool(actions),
        "usage": (
            "Deterministic planner runs after LLM planning and compiles operation_plan plus "
            "declared constraints into safe DSL/tool calls."
        ),
    }


def _normalized_operation_plan(
    raw_operation_plan: Any,
    *,
    fallback_plan: dict[str, Any],
    question: str | None,
    template_repository: Any | None,
    template_index_repository: TemplateIndexRepository | None,
) -> dict[str, Any]:
    """Create the canonical operation_plan object used by agent-query."""
    raw = raw_operation_plan if isinstance(raw_operation_plan, dict) else {}
    raw_operation = str(raw.get("operation") or "").strip()
    operation = raw_operation if raw_operation in _OPERATION_VALUES else "record_search"
    target_level = str(raw.get("target_level") or "").strip()
    if target_level not in _TARGET_LEVEL_VALUES:
        target_level = _target_level_for_operation(operation)

    scope = raw.get("scope") if isinstance(raw.get("scope"), dict) else {}
    scope = _resolve_scope(
        scope,
        template_repository=template_repository,
        template_index_repository=template_index_repository,
    )
    filters = raw.get("filters") if isinstance(raw.get("filters"), dict) else {}
    attachment_filters = (
        raw.get("attachment_filters") if isinstance(raw.get("attachment_filters"), dict) else {}
    )
    download_selection = (
        raw.get("download_selection") if isinstance(raw.get("download_selection"), dict) else {}
    )
    field_filters = raw.get("field_filters") if isinstance(raw.get("field_filters"), list) else []
    workflow = raw.get("workflow") if isinstance(raw.get("workflow"), list) else []
    tools = raw.get("tools") if isinstance(raw.get("tools"), list) else []
    if not tools:
        tools = [
            str(item.get("name"))
            for item in fallback_plan.get("tool_calls", [])
            if isinstance(item, dict) and item.get("name")
        ]
    query = raw.get("query")
    if query is None:
        query = _query_from_constraints_or_question(
            fallback_plan,
            question,
            allow_question_fallback=bool(raw) and operation != "aggregation",
        )
    need_confirmation = bool(raw.get("need_confirmation")) or operation == "download"
    risk = raw.get("risk")
    if not risk and operation == "download":
        risk = "batch_download" if _download_selection_may_be_batch(download_selection) else "single_download"
    return {
        "operation": operation,
        "target_level": target_level,
        "scope": scope,
        "query": query,
        "filters": filters,
        "field_filters": [item for item in field_filters if isinstance(item, dict)],
        "attachment_filters": attachment_filters,
        "download_selection": download_selection,
        "group_by": raw.get("group_by"),
        "tools": _dedupe_strings([str(item) for item in tools if str(item).strip()]),
        "need_confirmation": need_confirmation,
        "risk": risk,
        "workflow": _dedupe_strings([str(item) for item in workflow if str(item).strip()]),
        "explain": (
            raw.get("explain")
            if raw_operation == operation and raw.get("explain")
            else _default_operation_explain(operation)
        ),
    }


def _llm_operation_route_action(operation_plan: dict[str, Any]) -> dict[str, Any]:
    """Record the retrieval-grounded LLM route without rewriting it."""
    return {
        "type": "accept_llm_operation_route",
        "source": "retrieval_grounded_llm",
        "operation": operation_plan.get("operation"),
        "tools": operation_plan.get("tools") or [],
        "workflow": operation_plan.get("workflow") or [],
    }


def _target_level_for_operation(operation: str) -> str:
    """Map an operation type to the data object level it targets."""
    return {
        "scope_resolution": "L1_category",
        "template_resolution": "L3_template",
        "field_query": "L4_record_meta",
        "record_search": "L4_record_meta",
        "attachment_search": "L5_file",
        "download": "L5_file",
        "aggregation": "L0_corpus",
    }.get(operation, "L4_record_meta")


def _default_operation_explain(operation: str) -> str:
    """Return a concise explanation for an inferred operation."""
    return {
        "scope_resolution": "Resolve the corpus/category/project/subject scope before searching.",
        "template_resolution": "Resolve relevant templates and fields before searching records.",
        "field_query": "Use the template field index for business fields, then search records safely.",
        "record_search": "Search record/meta objects with safe text and structured filters.",
        "attachment_search": "Search records first, then expand and filter record attachments.",
        "download": "Select downloadable file_ids and require confirmation before building URLs.",
        "aggregation": "Compile a safe Elasticsearch aggregation over approved indexed dimensions.",
    }.get(operation, "Compile a safe data operation plan before running Elasticsearch.")


def _resolve_scope(
    scope: dict[str, Any],
    *,
    template_repository: Any | None,
    template_index_repository: TemplateIndexRepository | None,
) -> dict[str, Any]:
    """Resolve category, project, subject, and template candidates for the plan."""
    resolved = dict(scope)
    category_candidates = _as_list(
        scope.get("category_candidates")
        or scope.get("categories")
        or scope.get("category")
        or scope.get("category_name")
    )
    template_ids = _as_list(scope.get("template_ids") or scope.get("template_id"))
    template_ids.extend(_template_ids_from_candidates(scope.get("template_candidates")))
    if category_candidates:
        template_ids.extend(
            _template_ids_for_category_candidates(
                category_candidates,
                template_repository=template_repository,
                template_index_repository=template_index_repository,
            )
        )
    if template_ids:
        resolved["template_ids"] = _dedupe_strings([str(item) for item in template_ids if str(item).strip()])
    resolved.setdefault("category_candidates", [str(item) for item in category_candidates if str(item).strip()])
    resolved.setdefault("project_candidates", _as_list(scope.get("project_candidates") or scope.get("project_id")))
    resolved.setdefault("subject_candidates", _as_list(scope.get("subject_candidates") or scope.get("subject_id")))
    resolved.setdefault("confidence", scope.get("confidence", 0.0))
    resolved.setdefault("need_clarification", bool(scope.get("need_clarification", False)))
    return resolved


def _template_ids_from_candidates(candidates: Any) -> list[str]:
    """Extract template identifiers from mixed candidate structures."""
    template_ids: list[str] = []
    for item in _as_list(candidates):
        if isinstance(item, dict):
            value = item.get("template_id") or item.get("id") or item.get("pk")
        else:
            value = item
        if value is not None and str(value).strip().isdigit():
            template_ids.append(str(value).strip())
    return template_ids


def _template_ids_for_category_candidates(
    category_candidates: list[Any],
    *,
    template_repository: Any | None,
    template_index_repository: TemplateIndexRepository | None,
) -> list[str]:
    """Find template identifiers that belong to category candidates."""
    candidate_texts = [str(item).strip().casefold() for item in category_candidates if str(item).strip()]
    if not candidate_texts:
        return []
    template_ids: list[str] = []
    if template_repository is not None:
        try:
            for template in template_repository.list_templates():
                category_id = str(template.category_id or "")
                category_name = str(template.category_name or "")
                haystack = f"{category_id} {category_name}".casefold()
                if any(text in haystack or haystack in text for text in candidate_texts):
                    template_ids.append(str(template.template_id))
        except Exception:  # noqa: BLE001
            pass
    if template_ids or template_index_repository is None:
        return template_ids
    try:
        for mapping in template_index_repository.search_field_mappings():
            category_id = str(mapping.get("category_id") or "")
            category_name = str(mapping.get("category_name") or "")
            haystack = f"{category_id} {category_name}".casefold()
            if any(text in haystack or haystack in text for text in candidate_texts):
                template_ids.append(str(mapping.get("template_id")))
    except Exception:  # noqa: BLE001
        return template_ids
    return _dedupe_strings([item for item in template_ids if item])


def _query_from_constraints_or_question(
    plan: dict[str, Any],
    question: str | None,
    *,
    allow_question_fallback: bool,
) -> str | None:
    """Choose the safest text query from constraints or the original question."""
    text_constraints = [
        item.get("value")
        for item in _normalized_constraints(plan.get("constraints") or [])
        if item.get("type") == "text" and item.get("value") is not None
    ]
    if text_constraints:
        return " ".join(str(item) for item in text_constraints)
    return question if allow_question_fallback else None


def _constraints_from_operation_plan(operation_plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Compile operation-plan filters into normalized planner constraints."""
    constraints: list[dict[str, Any]] = []
    operation = str(operation_plan.get("operation") or "")
    query = operation_plan.get("query")
    if isinstance(query, str) and query.strip() and operation not in {"scope_resolution", "template_resolution"}:
        constraints.append(
            {
                "type": "text",
                "field": None,
                "operator": "contains",
                "value": query.strip(),
                "purpose": "Compiled from operation_plan.query.",
            }
        )
    scope = operation_plan.get("scope") if isinstance(operation_plan.get("scope"), dict) else {}
    for template_id in _as_list(scope.get("template_ids")):
        constraints.append(_constraint("template_id", value=str(template_id), purpose="Compiled from scope.template_ids."))
    for project in _as_list(scope.get("project_candidates")):
        project_id = _candidate_identifier(project)
        if project_id:
            constraints.append(_constraint("project_id", value=project_id, purpose="Compiled from project scope."))
    for subject in _as_list(scope.get("subject_candidates")):
        subject_id = _candidate_identifier(subject)
        if subject_id:
            constraints.append(_constraint("subject_id", value=subject_id, purpose="Compiled from subject scope."))

    filters = operation_plan.get("filters") if isinstance(operation_plan.get("filters"), dict) else {}
    constraints.extend(_constraints_from_filters(filters))
    for field_filter in operation_plan.get("field_filters") or []:
        if not isinstance(field_filter, dict):
            continue
        field = field_filter.get("field") or field_filter.get("field_name") or field_filter.get("name")
        if not field:
            continue
        constraints.append(
            {
                "type": "template_field",
                "field": str(field),
                "operator": field_filter.get("operator") or "contains",
                "value": field_filter.get("value"),
                "purpose": "Compiled from operation_plan.field_filters.",
            }
        )

    attachment_filters = (
        operation_plan.get("attachment_filters")
        if isinstance(operation_plan.get("attachment_filters"), dict)
        else {}
    )
    constraints.extend(_constraints_from_attachment_filters(attachment_filters))
    if operation in {"attachment_search", "download"}:
        constraints.append(_constraint("has_attachments", value=True, purpose="Attachment operations require attached files."))
    if operation == "download":
        constraints.append(
            _constraint("need_download_url", value=True, purpose="Download operations build URLs only after confirmation.")
        )
    return _dedupe_constraints(constraints)


def _constraints_from_filters(filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert structured record filters into normalized constraints."""
    constraints: list[dict[str, Any]] = []
    key_map = {
        "template_id": "template_id",
        "template_ids": "template_id",
        "key_template_id": "template_id",
        "record_id": "record_id",
        "dataset_id": "record_id",
        "project_id": "project_id",
        "project_ids": "project_id",
        "key_project_id": "project_id",
        "subject_id": "subject_id",
        "subject_ids": "subject_id",
        "key_subject_id": "subject_id",
        "scope_flag": "scope_flag",
        "key_scope_flag": "scope_flag",
        "vis_flag": "vis_flag",
        "key_vis_flag": "vis_flag",
        "meta_method": "meta_method",
        "meta_methods": "meta_method",
        "method": "meta_method",
        "meta_source": "meta_source",
        "meta_sources": "meta_source",
        "source": "meta_source",
        "attachment_extensions": "file_extension",
        "extension": "file_extension",
        "has_attachments": "has_attachments",
    }
    for key, value in filters.items():
        constraint_type = key_map.get(str(key))
        if constraint_type:
            constraints.append(
                _constraint(
                    constraint_type,
                    value=value,
                    purpose=f"Compiled from operation_plan.filters.{key}.",
                )
            )
    return constraints


def _constraints_from_attachment_filters(filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert attachment filters into normalized constraints."""
    constraints: list[dict[str, Any]] = []
    extensions = (
        filters.get("extensions")
        or filters.get("attachment_extensions")
        or filters.get("extension")
        or filters.get("file_extension")
    )
    if extensions:
        constraints.append(_constraint("file_extension", value=extensions, purpose="Compiled from attachment filters."))
    keywords = filters.get("file_name_keywords") or filters.get("filename_keywords") or filters.get("file_name")
    for keyword in _as_list(keywords):
        if str(keyword).strip():
            constraints.append(
                _constraint(
                    "attachment_file_name",
                    value=str(keyword).strip(),
                    purpose="Compiled from attachment file-name filter.",
                )
            )
    if filters.get("is_image") or str(filters.get("attachment_type") or "").casefold() in {"image", "images", "sem"}:
        constraints.append(
            _constraint("file_extension", value=sorted(_IMAGE_EXTENSIONS), purpose="Compiled from image attachment filter.")
        )
    return constraints


def _constraint(constraint_type: str, *, value: Any, purpose: str) -> dict[str, Any]:
    """Build a normalized constraint dictionary."""
    return {
        "type": constraint_type,
        "field": None,
        "operator": "eq",
        "value": value,
        "purpose": purpose,
    }


def _candidate_identifier(candidate: Any) -> str | None:
    """Extract a stable identifier from a scope or template candidate."""
    if isinstance(candidate, dict):
        value = candidate.get("id") or candidate.get("project_id") or candidate.get("subject_id")
    else:
        value = candidate
    text = str(value or "").strip()
    return text or None


def _dedupe_constraints(constraints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicate constraints while preserving order."""
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for constraint in constraints:
        if not isinstance(constraint, dict):
            continue
        key = (
            str(constraint.get("type")),
            str(constraint.get("field")),
            str(constraint.get("operator")),
            json.dumps(
                _canonical_constraint_value(constraint.get("value")),
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(constraint)
    return deduped


def _canonical_constraint_value(value: Any) -> Any:
    """Treat scalar values and one-item lists as the same deterministic filter."""
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _download_selection_may_be_batch(download_selection: dict[str, Any]) -> bool:
    """Return whether a download selection can produce multiple files."""
    limit = download_selection.get("limit")
    try:
        return int(limit) != 1
    except Exception:  # noqa: BLE001
        return True


def _normalized_constraints(raw_constraints: Any) -> list[dict[str, Any]]:
    """Normalize raw constraint dictionaries from an LLM plan."""
    if not isinstance(raw_constraints, list):
        return []
    constraints: list[dict[str, Any]] = []
    for raw in raw_constraints:
        if not isinstance(raw, dict):
            continue
        constraint_type = str(raw.get("type") or "").strip()
        if not constraint_type:
            continue
        constraints.append(
            {
                "type": constraint_type,
                "field": raw.get("field"),
                "operator": raw.get("operator") or "eq",
                "value": raw.get("value"),
                "purpose": raw.get("purpose") or "",
            }
        )
    return constraints


def _compile_tool_calls_from_constraints(
    plan: dict[str, Any],
    constraints: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compile read-only tool calls implied by normalized constraints."""
    actions: list[dict[str, Any]] = []
    query_alias = _first_query_alias(plan)
    tool_calls = plan.get("tool_calls")
    if not isinstance(tool_calls, list):
        tool_calls = []
        plan["tool_calls"] = tool_calls
    existing_aliases = {
        str(item.get("alias") or "")
        for item in tool_calls
        if isinstance(item, dict)
    }
    for constraint in constraints:
        constraint_type = constraint.get("type")
        if constraint_type == "need_download_url" and "compiled_download_url" not in existing_aliases:
            tool_calls.append(
                {
                    "alias": "compiled_download_url",
                    "name": "build_attachment_download_url",
                    "args": {"file_id": f"$results.{query_alias}.hits[0].source.attachment_ids[0]"},
                    "purpose": "Compiled from download-url constraint.",
                }
            )
            existing_aliases.add("compiled_download_url")
            actions.append({"type": "add_tool_call", "name": "build_attachment_download_url"})
        if constraint_type == "need_record_detail" and "compiled_record_detail" not in existing_aliases:
            tool_calls.append(
                {
                    "alias": "compiled_record_detail",
                    "name": "get_record",
                    "args": {"dataset_id": f"$results.{query_alias}.hits[0].source.record_id"},
                    "purpose": "Compiled from record-detail constraint.",
                }
            )
            existing_aliases.add("compiled_record_detail")
            actions.append({"type": "add_tool_call", "name": "get_record"})
    return actions


def _record_id_from_question(question: str | None) -> str | None:
    """Extract one explicit record_id / dataset_id value from the user question."""
    matches = _dedupe_strings(_RECORD_ID_QUERY_PATTERN.findall(str(question or "")))
    return matches[0] if len(matches) == 1 else None


def _direct_record_lookup_id(
    *,
    operation_plan: dict[str, Any],
    constraints: list[dict[str, Any]],
    question_record_id: str | None,
    tool_calls: Any,
) -> str | None:
    """Return the literal id when a record lookup can safely bypass Elasticsearch."""
    if operation_plan.get("operation") != "record_search":
        return None
    record_ids = _dedupe_strings(
        [
            str(value)
            for constraint in constraints
            if constraint.get("type") == "record_id"
            for value in _as_list(constraint.get("value"))
            if str(value).strip()
        ]
    )
    if question_record_id and question_record_id not in record_ids:
        record_ids.append(question_record_id)
    if len(record_ids) != 1:
        return None
    record_id = record_ids[0]
    if isinstance(tool_calls, list) and tool_calls and not _is_matching_direct_record_tool_call(tool_calls, record_id):
        return None
    for constraint in constraints:
        if constraint.get("type") == "record_id":
            continue
        if constraint.get("type") != "text" or record_id not in str(constraint.get("value") or ""):
            return None
    return record_id


def _is_matching_direct_record_tool_call(tool_calls: list[Any], record_id: str) -> bool:
    """Allow an LLM-proposed literal get_record call when it matches the exact id."""
    if len(tool_calls) != 1 or not isinstance(tool_calls[0], dict):
        return False
    tool_call = tool_calls[0]
    args = tool_call.get("args")
    if tool_call.get("name") != "get_record" or not isinstance(args, dict):
        return False
    value = args.get("dataset_id") or args.get("record_id")
    return str(value or "").strip() == record_id


def _compile_direct_record_lookup(plan: dict[str, Any], record_id: str) -> list[dict[str, Any]]:
    """Attach a literal get_record tool call for an exact primary-key lookup."""
    plan["tool_calls"] = [
        {
            "alias": "direct_record_lookup",
            "name": "get_record",
            "args": {"dataset_id": record_id},
            "purpose": "Direct read-only lookup compiled from exact record_id.",
        }
    ]
    return [
        {
            "type": "add_tool_call",
            "name": "get_record",
            "mode": "direct_record_lookup",
            "dataset_id": record_id,
        },
        {
            "type": "skip_elasticsearch_query",
            "reason": "exact_record_id",
        },
    ]


def _apply_aggregation_operation_to_query(
    query: dict[str, Any],
    operation_plan: dict[str, Any],
) -> dict[str, Any] | None:
    """Attach a safe aggregation clause for supported group-by fields."""
    dsl = query.get("dsl")
    if not isinstance(dsl, dict):
        return None
    if dsl.get("aggs") or dsl.get("aggregations"):
        return None
    filters = operation_plan.get("filters") if isinstance(operation_plan.get("filters"), dict) else {}
    group_by = (
        operation_plan.get("group_by")
        or filters.get("group_by")
        or filters.get("aggregation_group_by")
        or (operation_plan.get("download_selection") or {}).get("group_by")
    )
    group_by_values = _as_list(group_by)
    if not group_by_values:
        query_text = operation_plan.get("query")
        inferred = _infer_aggregation_field_from_text(str(query_text or ""))
        if inferred:
            group_by_values = [inferred]
    if not group_by_values:
        return None
    aggs: dict[str, Any] = {}
    for raw_field in group_by_values:
        field = _AGGREGATION_FIELDS.get(str(raw_field), str(raw_field))
        if field not in set(_AGGREGATION_FIELDS.values()):
            continue
        aggs[f"by_{field}"] = {"terms": {"field": field, "size": 20}}
    if not aggs:
        return None
    dsl["aggs"] = aggs
    dsl["size"] = 0
    return {"type": "add_aggregation", "fields": list(aggs)}


def _infer_aggregation_field_from_text(text: str) -> str | None:
    """Infer an aggregation field from natural-language text."""
    lowered = text.casefold()
    if "附件" in lowered or "扩展" in lowered or "file" in lowered:
        return "attachment_extensions"
    if "模板" in lowered or "template" in lowered:
        return "template_id"
    if "项目" in lowered or "project" in lowered:
        return "project_id"
    if "课题" in lowered or "subject" in lowered:
        return "subject_id"
    if "方法" in lowered or "实验" in lowered or "计算" in lowered:
        return "meta_methods"
    if "来源" in lowered or "source" in lowered:
        return "meta_sources"
    return None


def _first_query_alias(plan: dict[str, Any]) -> str:
    """Return the first usable query alias from a plan."""
    queries = plan.get("queries")
    if isinstance(queries, list):
        for query in queries:
            if isinstance(query, dict) and str(query.get("alias") or "").strip():
                return str(query["alias"])
    return "records"


def _planning_strategy(index: int) -> dict[str, str]:
    """Return the planning strategy for a candidate index."""
    return _PLANNING_STRATEGIES[index % len(_PLANNING_STRATEGIES)]


def _score_plan_candidate(
    plan: dict[str, Any],
    validation_errors: list[str],
    dsl_max_size: int,
) -> int:
    """Score a compiled plan for candidate selection."""
    score = 100 - (len(validation_errors) * 50)
    queries = plan.get("queries") if isinstance(plan.get("queries"), list) else []
    tool_calls = plan.get("tool_calls") if isinstance(plan.get("tool_calls"), list) else []
    subtasks = plan.get("subtasks") if isinstance(plan.get("subtasks"), list) else []
    if queries:
        score += min(len(queries), 3) * 5
    if tool_calls:
        score += min(len(tool_calls), 3) * 3
    if subtasks:
        score += min(len(subtasks), 5) * 2
    if isinstance(plan.get("operation_plan"), dict):
        score += 4
    for query in queries:
        if not isinstance(query, dict):
            continue
        dsl = query.get("dsl") if isinstance(query.get("dsl"), dict) else {}
        size = dsl.get("size")
        if size is not None:
            try:
                parsed_size = int(size)
            except (TypeError, ValueError):
                continue
            if 0 <= parsed_size <= dsl_max_size:
                score += 2
    return score


def _selected_strategy(plan_candidates: list[dict[str, Any]], selected_plan: dict[str, Any]) -> str | None:
    """Return the strategy name for the selected candidate plan."""
    for candidate in plan_candidates:
        if candidate.get("llm_plan") == selected_plan:
            return str(candidate.get("strategy") or "")
    return None



__all__ = ['_compile_plan_with_deterministic_planner', '_normalized_operation_plan', '_llm_operation_route_action', '_target_level_for_operation', '_default_operation_explain', '_resolve_scope', '_template_ids_from_candidates', '_template_ids_for_category_candidates', '_query_from_constraints_or_question', '_constraints_from_operation_plan', '_constraints_from_filters', '_constraints_from_attachment_filters', '_constraint', '_candidate_identifier', '_dedupe_constraints', '_download_selection_may_be_batch', '_normalized_constraints', '_compile_tool_calls_from_constraints', '_record_id_from_question', '_direct_record_lookup_id', '_is_matching_direct_record_tool_call', '_compile_direct_record_lookup', '_apply_aggregation_operation_to_query', '_infer_aggregation_field_from_text', '_first_query_alias', '_planning_strategy', '_score_plan_candidate', '_selected_strategy']
