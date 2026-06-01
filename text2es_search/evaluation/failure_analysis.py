from __future__ import annotations

from typing import Any


def failure_types_from_score(score_breakdown: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for check in score_breakdown.get("checks") or []:
        if not isinstance(check, dict) or check.get("passed"):
            continue
        failure_type = check.get("failure_type")
        if failure_type:
            failures.append(str(failure_type))
    if score_breakdown.get("execution", {}).get("empty_results"):
        failures.append("empty_results")
    return sorted(set(failures))


def repair_hint_for_failures(failure_types: list[str]) -> str:
    hints = {
        "wrong_operation": "Select the operation that matches the expected task type before compiling DSL.",
        "missing_template_field_constraint": "Use a template_field constraint before applying physical ES filters.",
        "missing_file_extension_constraint": "Add an attachment file_extension constraint and filter attachment_extensions.",
        "unknown_field_error": "Do not use business field names as physical ES fields; resolve them through template index.",
        "empty_results": "Check whether constraints are too strict or mapped to the wrong field.",
        "attachment_filter_failure": "After record search, run attachment selection and verify the requested extension.",
        "wrong_aggregation": "Compile the aggregation over the expected group_by field and compare bucket counts.",
        "hallucinated_evidence": "Only cite record_id/file_id values present in raw_results or tool_results.",
        "missing_expected_records": "Ensure expected record_ids are present in the executed result set.",
    }
    return " ".join(hints[item] for item in failure_types if item in hints)
