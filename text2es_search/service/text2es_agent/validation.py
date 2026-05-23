"""Safety validation and user-gating helpers for plans and DSL."""

from __future__ import annotations

from typing import Any

from service.text2es_agent.constants import (
    _ALLOWED_DSL_TOP_LEVEL_KEYS,
    _FORBIDDEN_DSL_KEYS,
    _OPERATION_VALUES,
    _TARGET_LEVEL_VALUES,
)


def _validate_dsl(alias: str, dsl: dict[str, Any], dsl_max_size: int) -> list[str]:
    """Validate a read-only ES DSL fragment against safety rules."""
    errors: list[str] = []
    unknown_keys = sorted(set(dsl) - _ALLOWED_DSL_TOP_LEVEL_KEYS)
    if unknown_keys:
        errors.append(f"query `{alias}` has unsupported DSL top-level keys: {', '.join(unknown_keys)}")
    if _contains_forbidden_dsl_key(dsl):
        errors.append(f"query `{alias}` contains forbidden DSL keys")
    size = dsl.get("size")
    if size is not None:
        try:
            parsed_size = int(size)
        except (TypeError, ValueError):
            errors.append(f"query `{alias}` size must be an integer")
        else:
            if parsed_size < 0 or parsed_size > dsl_max_size:
                errors.append(f"query `{alias}` size must be between 0 and {dsl_max_size}")
    offset = dsl.get("from")
    if offset is not None:
        try:
            if int(offset) < 0:
                errors.append(f"query `{alias}` from must be >= 0")
        except (TypeError, ValueError):
            errors.append(f"query `{alias}` from must be an integer")
    return errors


def _validate_operation_plan(raw_operation_plan: Any) -> list[str]:
    """Validate the canonical operation_plan structure."""
    if raw_operation_plan is None:
        return []
    if not isinstance(raw_operation_plan, dict):
        return ["operation_plan must be an object when provided"]
    errors: list[str] = []
    operation = raw_operation_plan.get("operation")
    if operation not in _OPERATION_VALUES:
        errors.append("operation_plan.operation is not supported")
    target_level = raw_operation_plan.get("target_level")
    if target_level not in _TARGET_LEVEL_VALUES:
        errors.append("operation_plan.target_level is not supported")
    scope = raw_operation_plan.get("scope")
    if scope is not None and not isinstance(scope, dict):
        errors.append("operation_plan.scope must be an object")
    for key in ("filters", "attachment_filters", "download_selection"):
        value = raw_operation_plan.get(key)
        if value is not None and not isinstance(value, dict):
            errors.append(f"operation_plan.{key} must be an object")
    field_filters = raw_operation_plan.get("field_filters")
    if field_filters is not None and not isinstance(field_filters, list):
        errors.append("operation_plan.field_filters must be an array")
    return errors


def _operation_plan_needs_clarification(plan: dict[str, Any]) -> bool:
    """Return whether the plan should ask the user for clarification."""
    operation_plan = plan.get("operation_plan") if isinstance(plan.get("operation_plan"), dict) else {}
    scope = operation_plan.get("scope") if isinstance(operation_plan.get("scope"), dict) else {}
    return bool(scope.get("need_clarification"))


def _clarification_answer(plan: dict[str, Any]) -> str:
    """Build the clarification answer for ambiguous operation plans."""
    operation_plan = plan.get("operation_plan") if isinstance(plan.get("operation_plan"), dict) else {}
    scope = operation_plan.get("scope") if isinstance(operation_plan.get("scope"), dict) else {}
    candidates = {
        key: scope.get(key)
        for key in ("category_candidates", "project_candidates", "subject_candidates", "template_candidates")
        if scope.get(key)
    }
    if candidates:
        return f"当前范围候选不够确定，请先确认查询范围：{json.dumps(candidates, ensure_ascii=False)}"
    return "当前查询范围不够确定，请补充 category、project、subject 或 template 信息。"


def _download_confirmation_required(plan: dict[str, Any], *, confirm_download: bool) -> bool:
    """Return whether a download operation must stop for confirmation."""
    if confirm_download:
        return False
    operation_plan = plan.get("operation_plan") if isinstance(plan.get("operation_plan"), dict) else {}
    if operation_plan.get("operation") == "download" or operation_plan.get("need_confirmation"):
        return True
    for constraint in plan.get("constraints") or []:
        if isinstance(constraint, dict) and constraint.get("type") == "need_download_url":
            return True
    return any(
        isinstance(item, dict) and item.get("name") == "build_attachment_download_url"
        for item in plan.get("tool_calls") or []
    )


def _compact_template_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    """Compact template field mappings for prompt context."""
    return {
        "template_id": str(mapping.get("template_id") or ""),
        "template_title": mapping.get("template_title") or "",
        "field_name": mapping.get("field_name") or "",
        "field_path": mapping.get("field_path") or "",
        "field_type": mapping.get("field_type"),
        "required": mapping.get("required"),
        "multi": mapping.get("multi"),
        "unit": mapping.get("unit"),
        "category_name": mapping.get("category_name"),
    }


def _contains_forbidden_dsl_key(value: Any) -> bool:
    """Return whether a DSL fragment contains forbidden keys."""
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key) in _FORBIDDEN_DSL_KEYS:
                return True
            if _contains_forbidden_dsl_key(child):
                return True
    if isinstance(value, list):
        return any(_contains_forbidden_dsl_key(item) for item in value)
    return False



__all__ = ['_validate_dsl', '_validate_operation_plan', '_operation_plan_needs_clarification', '_clarification_answer', '_download_confirmation_required', '_compact_template_mapping', '_contains_forbidden_dsl_key']

