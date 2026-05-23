"""Response compaction, explainable search-plan shaping, and memory helpers."""

from __future__ import annotations

import json
import uuid
from typing import Any

from service.text2es_agent.constants import _AGENT_RESPONSE_MODES, _RESULT_SAMPLE_LIMIT
from service.text2es_agent.observation import _result_total, _results_observation
from service.text2es_agent.planner import _selected_strategy
from service.text2es_agent.utils import _dedupe_dicts, _dedupe_strings


def _compact_results(raw_results: dict[str, Any]) -> dict[str, Any]:
    """Compact raw search results for LLM summaries and API responses."""
    compacted: dict[str, Any] = {}
    for alias, result in raw_results.items():
        hits = []
        for hit in ((result.get("hits") or {}).get("hits") or [])[:_RESULT_SAMPLE_LIMIT]:
            source = hit.get("_source", {}) if isinstance(hit, dict) else {}
            hits.append(
                {
                    "id": hit.get("_id") if isinstance(hit, dict) else None,
                    "score": hit.get("_score") if isinstance(hit, dict) else None,
                    "source": _compact_source(source),
                }
            )
        compacted[alias] = {
            "total": _result_total(result),
            "hits": hits,
            "aggregations": result.get("aggregations") or result.get("aggs") or {},
        }
    return compacted


def _compact_source(source: dict[str, Any]) -> dict[str, Any]:
    """Keep only stable, user-relevant fields from an indexed source document."""
    keep_keys = [
        "record_id",
        "record_object_key",
        "key_template_id",
        "key_project_id",
        "key_subject_id",
        "key_scope_flag",
        "template_title",
        "meta_titles",
        "meta_keywords",
        "meta_methods",
        "meta_sources",
        "content_text",
        "attachment_ids",
        "attachment_extensions",
        "attachment_file_names",
        "attachment_summary",
    ]
    compacted = {key: source.get(key) for key in keep_keys if key in source}
    text = compacted.get("content_text")
    if isinstance(text, str) and len(text) > 500:
        compacted["content_text"] = f"{text[:500]}..."
    return compacted


def _compact_tool_results(tool_results: dict[str, Any]) -> dict[str, Any]:
    """Compact tool results for LLM summaries and API responses."""
    compacted: dict[str, Any] = {}
    for alias, result in tool_results.items():
        if not isinstance(result, dict):
            compacted[alias] = result
            continue
        payload = dict(result)
        tool_payload = payload.get("result")
        if isinstance(tool_payload, dict) and "metas" in tool_payload:
            payload["result"] = {
                "dataset_id": tool_payload.get("dataset_id"),
                "key": tool_payload.get("key"),
                "attachment_ids": tool_payload.get("attachment_ids"),
                "metas": [
                    {
                        "id": item.get("id"),
                        "title": item.get("title"),
                        "keywords": item.get("keywords"),
                        "attachment_ids": item.get("attachment_ids"),
                    }
                    for item in tool_payload.get("metas", [])[:_RESULT_SAMPLE_LIMIT]
                    if isinstance(item, dict)
                ],
            }
        compacted[alias] = payload
    return compacted


def _normalize_agent_response_mode(response_mode: str | None) -> str:
    """Normalize the requested response mode."""
    normalized = (response_mode or "compact").strip().lower()
    if normalized not in _AGENT_RESPONSE_MODES:
        raise BadRequestError(
            "Unsupported response_mode",
            details={"response_mode": response_mode, "allowed": sorted(_AGENT_RESPONSE_MODES)},
        )
    return normalized


def _new_trace_id() -> str:
    """Create a stable trace identifier for one agent response."""
    return f"text2es-{uuid.uuid4().hex[:12]}"


def _compact_agent_response(response: dict[str, Any]) -> dict[str, Any]:
    """Return the compact public response shape for agent-query."""
    llm_summary = response.get("llm_summary") if isinstance(response.get("llm_summary"), dict) else {}
    compacted: dict[str, Any] = {
        "question": response.get("question"),
        "session_id": response.get("session_id"),
        "status": response.get("status"),
        "answer": response.get("answer") or "",
        "search_plan": response.get("search_plan") or _build_user_search_plan(response),
        "results": _compact_results(response.get("raw_results") or {}),
        "tool_results": _compact_tool_results(response.get("tool_results") or {}),
        "warnings": response.get("warnings") or _response_warnings(response),
        "trace_id": response.get("trace_id"),
    }
    if llm_summary:
        compacted["summary"] = {
            "evidence": llm_summary.get("evidence") or [],
            "confidence": llm_summary.get("confidence"),
            "limitations": llm_summary.get("limitations") or [],
            "next_actions": llm_summary.get("next_actions") or [],
        }
    if response.get("validation_errors"):
        compacted["validation_errors"] = response.get("validation_errors")
    if response.get("memory") is not None:
        compacted["memory"] = _compact_memory(response.get("memory") or {})
    return compacted


def _build_user_search_plan(response: dict[str, Any]) -> dict[str, Any]:
    """Build an explainable search plan for the user-facing response."""
    plan = response.get("llm_plan") if isinstance(response.get("llm_plan"), dict) else {}
    return {
        "intent": plan.get("intent"),
        "operation_plan": _compact_operation_plan(plan.get("operation_plan")),
        "strategy": _selected_strategy(response.get("plan_candidates") or [], plan),
        "queries": [
            _compact_query_plan(item)
            for item in plan.get("queries", [])
            if isinstance(item, dict)
        ],
        "tools": [
            {
                "alias": item.get("alias"),
                "name": item.get("name"),
                "purpose": item.get("purpose"),
            }
            for item in plan.get("tool_calls", [])
            if isinstance(item, dict)
        ],
        "constraints": [
            {
                "type": item.get("type"),
                "field": item.get("field"),
                "operator": item.get("operator"),
                "value": item.get("value"),
                "purpose": item.get("purpose"),
            }
            for item in plan.get("constraints", [])
            if isinstance(item, dict)
        ],
        "answer_format": plan.get("answer_format"),
        "assumptions": plan.get("assumptions") or [],
        "warnings": plan.get("warnings") or [],
    }


def _compact_operation_plan(raw_operation_plan: Any) -> dict[str, Any]:
    """Compact the operation plan into response-safe fields."""
    if not isinstance(raw_operation_plan, dict):
        return {}
    return {
        "operation": raw_operation_plan.get("operation"),
        "target_level": raw_operation_plan.get("target_level"),
        "scope": raw_operation_plan.get("scope") or {},
        "query": raw_operation_plan.get("query"),
        "filters": raw_operation_plan.get("filters") or {},
        "field_filters": raw_operation_plan.get("field_filters") or [],
        "attachment_filters": raw_operation_plan.get("attachment_filters") or {},
        "download_selection": raw_operation_plan.get("download_selection") or {},
        "group_by": raw_operation_plan.get("group_by"),
        "tools": raw_operation_plan.get("tools") or [],
        "need_confirmation": bool(raw_operation_plan.get("need_confirmation")),
        "risk": raw_operation_plan.get("risk"),
        "workflow": raw_operation_plan.get("workflow") or [],
        "explain": raw_operation_plan.get("explain") or "",
    }


def _compact_query_plan(query_plan: dict[str, Any]) -> dict[str, Any]:
    """Compact one query plan into user-facing details."""
    dsl = query_plan.get("dsl") if isinstance(query_plan.get("dsl"), dict) else {}
    return {
        "alias": query_plan.get("alias"),
        "index": query_plan.get("index"),
        "purpose": query_plan.get("purpose"),
        "query_texts": _extract_dsl_query_texts(dsl),
        "searched_fields": _extract_dsl_search_fields(dsl),
        "filters": _extract_dsl_filters(dsl),
        "size": dsl.get("size"),
        "offset": dsl.get("from", 0),
    }


def _extract_dsl_query_texts(value: Any) -> list[str]:
    """Extract text-search strings from a DSL fragment."""
    texts: list[str] = []

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return
        for key in ("multi_match", "query_string", "simple_query_string"):
            payload = node.get(key)
            if isinstance(payload, dict) and payload.get("query") is not None:
                texts.append(str(payload.get("query")))
        for key in ("match", "match_phrase"):
            payload = node.get(key)
            if isinstance(payload, dict):
                for spec in payload.values():
                    if isinstance(spec, dict) and spec.get("query") is not None:
                        texts.append(str(spec.get("query")))
                    elif spec is not None and not isinstance(spec, dict):
                        texts.append(str(spec))
        for item in node.values():
            visit(item)

    visit(value)
    return _dedupe_strings(texts)


def _extract_dsl_search_fields(value: Any) -> list[str]:
    """Extract searched field names from a DSL fragment."""
    fields: list[str] = []

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return
        for key in ("multi_match", "query_string", "simple_query_string"):
            payload = node.get(key)
            if isinstance(payload, dict):
                fields.extend(str(item) for item in payload.get("fields") or [])
        for key in ("match", "match_phrase"):
            payload = node.get(key)
            if isinstance(payload, dict):
                fields.extend(str(item) for item in payload.keys())
        for item in node.values():
            visit(item)

    visit(value)
    return _dedupe_strings(fields)


def _extract_dsl_filters(value: Any) -> list[dict[str, Any]]:
    """Extract representative filters from a DSL fragment."""
    filters: list[dict[str, Any]] = []

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return
        for key in ("term", "terms", "range", "exists"):
            if key in node:
                filters.append({key: node[key]})
        for item in node.values():
            visit(item)

    visit(value)
    return _dedupe_dicts(filters)[:10]


def _response_warnings(response: dict[str, Any]) -> list[str]:
    """Build user-facing warnings from validation and execution observations."""
    warnings: list[str] = []
    plan = response.get("llm_plan") if isinstance(response.get("llm_plan"), dict) else {}
    warnings.extend(str(item) for item in plan.get("warnings", []) if item)
    observation = response.get("execution_observation") or {}
    if observation.get("empty_results"):
        warnings.append("查询没有命中结果。")
    for item in observation.get("unknown_fields") or []:
        alias = item.get("alias") if isinstance(item, dict) else None
        fields = item.get("fields") if isinstance(item, dict) else None
        warnings.append(f"查询计划包含未知字段：{alias or 'unknown'} {fields or ''}".strip())
    for item in observation.get("too_many_results") or []:
        if not isinstance(item, dict):
            continue
        warnings.append(
            f"命中结果较多：{item.get('alias')} 共 {item.get('total')} 条，"
            "已按当前计划返回样本结果。"
        )
    for item in observation.get("tool_errors") or []:
        if not isinstance(item, dict):
            continue
        warnings.append(
            f"工具调用失败：{item.get('alias')}({item.get('name')}): {item.get('error')}"
        )
    for error in response.get("validation_errors") or []:
        warnings.append(f"计划校验失败：{error}")
    return _dedupe_strings(warnings)


def _compact_memory(memory: dict[str, Any]) -> dict[str, Any]:
    """Compact persisted session memory before sending it to the planner."""
    turns = memory.get("turns") or []
    return {
        "session_id": memory.get("session_id"),
        "recent_turns": turns[-3:],
        "last_plan": memory.get("last_plan"),
        "last_result_observation": memory.get("last_result_observation"),
        "known_constraints": memory.get("known_constraints") or [],
        "field_mappings": memory.get("field_mappings") or {},
        "last_failure_reasons": memory.get("last_failure_reasons") or [],
        "successful_strategies": memory.get("successful_strategies") or [],
        "last_answer": memory.get("last_answer"),
        "usage": (
            "Use this memory to resolve follow-up requests, inherited constraints, "
            "previous result references, field mapping choices, failure reasons, "
            "successful planning strategies, and user preferences. Do not treat memory "
            "as proof unless supported by current query, schema context, or tool results."
        ),
    }


def _merge_known_constraints(
    existing: list[dict[str, Any]],
    new_constraints: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge newly successful constraints into session memory."""
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for constraint in [*existing, *new_constraints]:
        if not isinstance(constraint, dict):
            continue
        compact = {
            "type": constraint.get("type"),
            "field": constraint.get("field"),
            "operator": constraint.get("operator"),
            "value": constraint.get("value"),
            "purpose": constraint.get("purpose") or "",
        }
        key = (
            str(compact.get("type")),
            str(compact.get("field")),
            str(compact.get("operator")),
            json.dumps(compact.get("value"), ensure_ascii=False, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(compact)
    return merged[-12:]


def _merge_field_mapping_memory(
    existing: dict[str, Any],
    plan_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Merge template-field mapping decisions into session memory."""
    merged = dict(existing)
    for candidate in plan_candidates:
        if not isinstance(candidate, dict):
            continue
        for action in (candidate.get("planner_output") or {}).get("actions") or []:
            if not isinstance(action, dict) or action.get("type") != "add_template_field_filter":
                continue
            field = str(action.get("field") or "")
            if not field:
                continue
            merged[field] = {
                "operator": action.get("operator"),
                "matched_mappings": action.get("matched_mappings"),
                "last_matched_record_ids": action.get("matched_record_ids") or [],
            }
    return merged


def _failure_reasons_from_response(response: dict[str, Any]) -> list[str]:
    """Extract failure reasons from an agent response."""
    reasons = list((response.get("execution_observation") or {}).get("failure_reasons") or [])
    if response.get("validation_errors"):
        reasons.append("validation_errors")
    return sorted(set(reasons))


def _merge_successful_strategies(
    existing: list[str],
    response: dict[str, Any],
) -> list[str]:
    """Remember planning strategies that completed successfully."""
    strategies = list(existing)
    if response.get("status") == "completed" and not _failure_reasons_from_response(response):
        strategy = _selected_strategy(response.get("plan_candidates") or [], response.get("llm_plan") or {})
        if strategy and strategy not in strategies:
            strategies.append(strategy)
    return strategies[-8:]


def _turn_from_response(response: dict[str, Any]) -> dict[str, Any]:
    """Create a compact conversation turn from an agent response."""
    plan = response.get("llm_plan") or {}
    tool_results = response.get("tool_results") or {}
    return {
        "question": response.get("question"),
        "status": response.get("status"),
        "answer": response.get("answer") or "",
        "intent": plan.get("intent"),
        "operation": (plan.get("operation_plan") or {}).get("operation")
        if isinstance(plan.get("operation_plan"), dict)
        else None,
        "target_level": (plan.get("operation_plan") or {}).get("target_level")
        if isinstance(plan.get("operation_plan"), dict)
        else None,
        "query_aliases": [
            item.get("alias")
            for item in plan.get("queries", [])
            if isinstance(item, dict) and item.get("alias")
        ],
        "tool_aliases": list(tool_results.keys()),
        "validation_errors": response.get("validation_errors") or [],
        "failure_reasons": _failure_reasons_from_response(response),
        "result_observation": _results_observation(response.get("raw_results") or {}),
    }


def _compact_plan_for_memory(plan: dict[str, Any]) -> dict[str, Any]:
    """Persist a minimal plan snapshot for follow-up turns."""
    return {
        "intent": plan.get("intent"),
        "operation_plan": _compact_operation_plan(plan.get("operation_plan")),
        "queries": [
            {
                "alias": item.get("alias"),
                "index": item.get("index"),
                "purpose": item.get("purpose"),
            }
            for item in plan.get("queries", [])
            if isinstance(item, dict)
        ],
        "subtasks": [
            {
                "id": item.get("id"),
                "goal": item.get("goal"),
                "expected_output": item.get("expected_output"),
            }
            for item in plan.get("subtasks", [])
            if isinstance(item, dict)
        ],
        "constraints": [
            {
                "type": item.get("type"),
                "field": item.get("field"),
                "operator": item.get("operator"),
                "value": item.get("value"),
            }
            for item in plan.get("constraints", [])
            if isinstance(item, dict)
        ],
        "tool_calls": [
            {
                "alias": item.get("alias"),
                "name": item.get("name"),
                "purpose": item.get("purpose"),
            }
            for item in plan.get("tool_calls", [])
            if isinstance(item, dict)
        ],
        "assumptions": plan.get("assumptions") or [],
        "warnings": plan.get("warnings") or [],
    }



__all__ = ['_compact_results', '_compact_source', '_compact_tool_results', '_normalize_agent_response_mode', '_new_trace_id', '_compact_agent_response', '_build_user_search_plan', '_compact_operation_plan', '_compact_query_plan', '_extract_dsl_query_texts', '_extract_dsl_search_fields', '_extract_dsl_filters', '_response_warnings', '_compact_memory', '_merge_known_constraints', '_merge_field_mapping_memory', '_failure_reasons_from_response', '_merge_successful_strategies', '_turn_from_response', '_compact_plan_for_memory']

