"""Plan and tool-call validation methods."""

from __future__ import annotations

from typing import Any

from service.text2es_agent.constants import _MAX_TOOL_CALLS, _SUPPORTED_TOOL_NAMES
from service.text2es_agent.validation import _validate_dsl, _validate_operation_plan


class Text2ESValidationMixin:
    """Plan and tool-call validation methods."""

    def _validate_plan(self, plan: dict[str, Any], selected_indices: list[str]) -> list[str]:
        """Validate all compiled query and operation-plan structures."""
        errors: list[str] = []
        if plan.get("intent") not in {"search", "aggregate", "multi_index_join", "postprocess"}:
            errors.append("intent must be one of search, aggregate, multi_index_join, postprocess")
        errors.extend(_validate_operation_plan(plan.get("operation_plan")))
        queries = plan.get("queries")
        if not isinstance(queries, list) or not queries:
            if not _has_direct_record_lookup(plan):
                errors.append("queries must be a non-empty list")
            errors.extend(self._validate_tool_calls(plan.get("tool_calls") or []))
            return errors

        seen_aliases: set[str] = set()
        for index, query_plan in enumerate(queries):
            if not isinstance(query_plan, dict):
                errors.append(f"queries[{index}] must be an object")
                continue
            alias = str(query_plan.get("alias") or "").strip()
            target_index = str(query_plan.get("index") or "").strip()
            dsl = query_plan.get("dsl")
            if not alias:
                errors.append(f"queries[{index}].alias is required")
            elif alias in seen_aliases:
                errors.append(f"duplicate query alias: {alias}")
            seen_aliases.add(alias)
            if target_index not in selected_indices:
                errors.append(f"query `{alias or index}` targets disallowed index `{target_index}`")
            if not isinstance(dsl, dict):
                errors.append(f"query `{alias or index}` dsl must be an object")
            else:
                errors.extend(_validate_dsl(alias or str(index), dsl, self.dsl_max_size))
        errors.extend(self._validate_tool_calls(plan.get("tool_calls") or []))
        return errors

    def _validate_tool_calls(self, tool_calls: Any) -> list[str]:
        """Validate planned read-only tool calls."""
        if not isinstance(tool_calls, list):
            return ["tool_calls must be an array when provided"]
        errors: list[str] = []
        if len(tool_calls) > _MAX_TOOL_CALLS:
            errors.append(f"tool_calls must contain at most {_MAX_TOOL_CALLS} items")
        seen_aliases: set[str] = set()
        for index, tool_call in enumerate(tool_calls):
            if not isinstance(tool_call, dict):
                errors.append(f"tool_calls[{index}] must be an object")
                continue
            alias = str(tool_call.get("alias") or "").strip()
            name = str(tool_call.get("name") or "").strip()
            args = tool_call.get("args")
            if not alias:
                errors.append(f"tool_calls[{index}].alias is required")
            elif alias in seen_aliases:
                errors.append(f"duplicate tool alias: {alias}")
            seen_aliases.add(alias)
            if name not in _SUPPORTED_TOOL_NAMES:
                errors.append(f"tool `{alias or index}` has unsupported name `{name}`")
            if not isinstance(args, dict):
                errors.append(f"tool `{alias or index}` args must be an object")
        return errors


def _has_direct_record_lookup(plan: dict[str, Any]) -> bool:
    """Return whether the plan uses the deterministic primary-key read path."""
    tool_calls = plan.get("tool_calls")
    if not isinstance(tool_calls, list) or len(tool_calls) != 1:
        return False
    tool_call = tool_calls[0]
    if not isinstance(tool_call, dict) or tool_call.get("name") != "get_record":
        return False
    args = tool_call.get("args")
    dataset_id = args.get("dataset_id") if isinstance(args, dict) else None
    return isinstance(dataset_id, str) and bool(dataset_id.strip()) and not dataset_id.startswith("$")
