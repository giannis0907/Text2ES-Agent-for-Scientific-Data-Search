from __future__ import annotations

import json
import re
from typing import Any

from evaluation.failure_analysis import failure_types_from_score, repair_hint_for_failures
from evaluation.utils import as_list, file_ids_from_debug, record_ids_from_debug, result_hits, unique_strings


def verify_run(task: dict[str, Any], debug_response: dict[str, Any]) -> dict[str, Any]:
    """Score one agent debug response against a deterministic oracle task."""
    checks: list[dict[str, Any]] = []
    checks.extend(_plan_checks(task, debug_response))
    checks.extend(_execution_checks(task, debug_response))
    checks.extend(_answer_checks(task, debug_response))

    plan_score = _section_score(checks, "plan")
    execution_score = _section_score(checks, "execution")
    answer_score = _section_score(checks, "answer")
    score = round(0.3 * plan_score + 0.5 * execution_score + 0.2 * answer_score, 4)
    score_breakdown = {
        "plan": {"score": plan_score},
        "execution": {
            "score": execution_score,
            "empty_results": _empty_results(debug_response),
        },
        "answer": {"score": answer_score},
        "checks": checks,
    }
    failure_types = failure_types_from_score(score_breakdown)
    passed = score >= 0.8 and not failure_types
    return {
        "pass": passed,
        "score": score,
        "score_breakdown": score_breakdown,
        "failure_types": failure_types,
        "repair_hint": repair_hint_for_failures(failure_types),
    }


def _plan_checks(task: dict[str, Any], debug_response: dict[str, Any]) -> list[dict[str, Any]]:
    plan = debug_response.get("llm_plan") if isinstance(debug_response.get("llm_plan"), dict) else {}
    operation_plan = plan.get("operation_plan") if isinstance(plan.get("operation_plan"), dict) else {}
    actual_operation = operation_plan.get("operation")
    expected_operation = task.get("expected_operation")
    checks = [
        _check(
            "plan",
            "operation_matches",
            actual_operation == expected_operation,
            failure_type="wrong_operation",
            expected=expected_operation,
            actual=actual_operation,
        )
    ]
    actual_constraints = plan.get("constraints") or []
    for constraint in task.get("expected_constraints") or []:
        constraint_type = constraint.get("type")
        if constraint_type == "template_field":
            checks.append(
                _check(
                    "plan",
                    "template_field_constraint",
                    _has_template_field_constraint(actual_constraints, constraint),
                    failure_type="missing_template_field_constraint",
                    expected=constraint,
                    actual=actual_constraints,
                )
            )
        elif constraint_type == "file_extension":
            checks.append(
                _check(
                    "plan",
                    "file_extension_constraint",
                    _has_file_extension_constraint(actual_constraints, operation_plan, constraint),
                    failure_type="missing_file_extension_constraint",
                    expected=constraint,
                    actual={"constraints": actual_constraints, "operation_plan": operation_plan},
                )
            )
        elif constraint_type == "aggregation":
            expected_group_by = constraint.get("group_by")
            actual_group_by = operation_plan.get("group_by") or _aggregation_field_from_plan(plan)
            checks.append(
                _check(
                    "plan",
                    "aggregation_group_by",
                    actual_group_by == expected_group_by,
                    failure_type="wrong_aggregation",
                    expected=expected_group_by,
                    actual=actual_group_by,
                )
            )
    unknown_fields = (debug_response.get("execution_observation") or {}).get("unknown_fields") or []
    checks.append(
        _check(
            "plan",
            "no_unknown_dsl_fields",
            not unknown_fields,
            failure_type="unknown_field_error",
            expected=[],
            actual=unknown_fields,
        )
    )
    return checks


def _execution_checks(task: dict[str, Any], debug_response: dict[str, Any]) -> list[dict[str, Any]]:
    expected_result = task.get("expected_result") or {}
    actual_record_ids = set(record_ids_from_debug(debug_response))
    expected_record_ids = set(str(item) for item in expected_result.get("record_ids") or [])
    checks: list[dict[str, Any]] = []
    if expected_record_ids:
        checks.append(
            _check(
                "execution",
                "expected_records_present",
                bool(actual_record_ids & expected_record_ids),
                failure_type="missing_expected_records",
                expected=sorted(expected_record_ids),
                actual=sorted(actual_record_ids),
            )
        )
    if task.get("expected_operation") == "attachment_search":
        expected_file_ids = set(str(item) for item in expected_result.get("file_ids") or [])
        expected_extensions = set(str(item) for item in expected_result.get("file_extensions") or [])
        actual_file_ids = set(file_ids_from_debug(debug_response))
        actual_extensions = _extensions_from_debug(debug_response)
        checks.append(
            _check(
                "execution",
                "expected_attachments_present",
                bool(actual_file_ids & expected_file_ids) if expected_file_ids else bool(actual_extensions & expected_extensions),
                failure_type="attachment_filter_failure",
                expected={"file_ids": sorted(expected_file_ids), "extensions": sorted(expected_extensions)},
                actual={"file_ids": sorted(actual_file_ids), "extensions": sorted(actual_extensions)},
            )
        )
    if task.get("expected_operation") == "aggregation":
        checks.append(_aggregation_check(expected_result, debug_response))
    if _empty_results(debug_response):
        checks.append(
            _check(
                "execution",
                "non_empty_results",
                False,
                failure_type="empty_results",
                expected="non_empty",
                actual="empty",
            )
        )
    return checks


def _answer_checks(task: dict[str, Any], debug_response: dict[str, Any]) -> list[dict[str, Any]]:
    answer = str(debug_response.get("answer") or "")
    known_ids = set(record_ids_from_debug(debug_response)) | set(file_ids_from_debug(debug_response))
    expected_result = task.get("expected_result") or {}
    expected_ids = set(str(item) for item in expected_result.get("record_ids") or []) | set(
        str(item) for item in expected_result.get("file_ids") or []
    )
    mentioned_ids = set(_mentioned_hyphenated_ids(answer))
    execution_evidence = _execution_evidence_text(debug_response)
    hallucinated = sorted(
        item
        for item in mentioned_ids - known_ids - expected_ids
        if item not in execution_evidence
    )
    return [
        _check(
            "answer",
            "no_hallucinated_evidence",
            not hallucinated,
            failure_type="hallucinated_evidence",
            expected="only IDs from execution artifacts",
            actual=hallucinated,
        )
    ]


def _has_template_field_constraint(
    actual_constraints: list[dict[str, Any]],
    expected: dict[str, Any],
) -> bool:
    expected_field = str(expected.get("field") or "")
    for constraint in actual_constraints:
        if not isinstance(constraint, dict) or constraint.get("type") != "template_field":
            continue
        if str(constraint.get("field") or "") != expected_field:
            continue
        if expected.get("value") is not None and str(constraint.get("value") or "") != str(expected.get("value")):
            continue
        return True
    return False


def _has_file_extension_constraint(
    actual_constraints: list[dict[str, Any]],
    operation_plan: dict[str, Any],
    expected: dict[str, Any],
) -> bool:
    expected_value = str(expected.get("value") or "")
    for constraint in actual_constraints:
        if not isinstance(constraint, dict):
            continue
        if constraint.get("type") == "file_extension" and str(constraint.get("value") or "") == expected_value:
            return True
    attachment_filters = operation_plan.get("attachment_filters") or {}
    extensions = {str(item) for item in as_list(attachment_filters.get("extensions"))}
    return expected_value in extensions


def _aggregation_check(expected_result: dict[str, Any], debug_response: dict[str, Any]) -> dict[str, Any]:
    expected_buckets = {
        str(item.get("key")): int(item.get("doc_count") or 0)
        for item in expected_result.get("buckets") or []
        if isinstance(item, dict)
    }
    actual_buckets: dict[str, int] = {}
    for result in (debug_response.get("raw_results") or {}).values():
        for agg in (result.get("aggregations") or {}).values():
            if not isinstance(agg, dict):
                continue
            for bucket in agg.get("buckets") or []:
                if isinstance(bucket, dict):
                    actual_buckets[str(bucket.get("key"))] = int(bucket.get("doc_count") or 0)
    passed = bool(expected_buckets) and all(
        actual_buckets.get(key) == count for key, count in expected_buckets.items()
    )
    return _check(
        "execution",
        "aggregation_buckets_match",
        passed,
        failure_type="wrong_aggregation",
        expected=expected_buckets,
        actual=actual_buckets,
    )


def _aggregation_field_from_plan(plan: dict[str, Any]) -> str | None:
    for query in plan.get("queries") or []:
        if not isinstance(query, dict):
            continue
        for agg in ((query.get("dsl") or {}).get("aggs") or (query.get("dsl") or {}).get("aggregations") or {}).values():
            if isinstance(agg, dict) and isinstance(agg.get("terms"), dict):
                return agg["terms"].get("field")
    return None


def _extensions_from_debug(debug_response: dict[str, Any]) -> set[str]:
    extensions: list[str] = []
    for result in (debug_response.get("raw_results") or {}).values():
        for hit in result_hits(result):
            source = hit.get("_source") or hit.get("source") or {}
            if isinstance(source, dict):
                extensions.extend(str(item) for item in as_list(source.get("attachment_extensions")))
    for tool_result in (debug_response.get("tool_results") or {}).values():
        if not isinstance(tool_result, dict):
            continue
        extensions.extend(_extensions_from_payload(tool_result.get("result")))
    return set(unique_strings(extensions))


def _extensions_from_payload(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        values: list[str] = []
        for key in ("extension", "file_extension"):
            if payload.get(key):
                values.append(str(payload[key]).lstrip("."))
        for value in payload.values():
            values.extend(_extensions_from_payload(value))
        return values
    if isinstance(payload, list):
        values: list[str] = []
        for item in payload:
            values.extend(_extensions_from_payload(item))
        return values
    return []


def _empty_results(debug_response: dict[str, Any]) -> bool:
    if _has_aggregation_results(debug_response):
        return False
    observation = debug_response.get("execution_observation") or {}
    if observation.get("empty_results"):
        return True
    raw_results = debug_response.get("raw_results") or {}
    if not raw_results:
        return False
    return all(len(result_hits(result)) == 0 for result in raw_results.values())


def _has_aggregation_results(debug_response: dict[str, Any]) -> bool:
    for result in (debug_response.get("raw_results") or {}).values():
        for aggregation in (result.get("aggregations") or {}).values():
            if not isinstance(aggregation, dict):
                continue
            if aggregation.get("buckets"):
                return True
            if aggregation.get("value") is not None:
                return True
    return False


def _mentioned_hyphenated_ids(answer: str) -> list[str]:
    return re.findall(
        r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)+(?![A-Za-z0-9_-])",
        answer,
    )


def _execution_evidence_text(debug_response: dict[str, Any]) -> str:
    return json.dumps(
        {
            "raw_results": debug_response.get("raw_results") or {},
            "tool_results": debug_response.get("tool_results") or {},
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _section_score(checks: list[dict[str, Any]], section: str) -> float:
    section_checks = [check for check in checks if check.get("section") == section]
    if not section_checks:
        return 1.0
    return round(
        sum(1.0 if check.get("passed") else 0.0 for check in section_checks) / len(section_checks),
        4,
    )


def _check(
    section: str,
    name: str,
    passed: bool,
    *,
    failure_type: str,
    expected: Any,
    actual: Any,
) -> dict[str, Any]:
    return {
        "section": section,
        "name": name,
        "passed": bool(passed),
        "failure_type": None if passed else failure_type,
        "expected": expected,
        "actual": actual,
    }
