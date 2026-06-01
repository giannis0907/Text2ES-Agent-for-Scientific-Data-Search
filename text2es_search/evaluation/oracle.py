from __future__ import annotations

from typing import Any

from evaluation.utils import all_docs_from_index, as_list, unique_strings


def check_candidate_feasibility(
    *,
    candidate: dict[str, Any],
    index_repository: Any,
    template_index_repository: Any | None,
    index: str,
    max_expected_records: int = 50,
) -> dict[str, Any]:
    """Compute deterministic expected results for a candidate task."""
    docs = all_docs_from_index(index_repository, index=index, size=1000)
    trace_steps: list[dict[str, Any]] = []
    filtered_docs = list(docs)

    for constraint in candidate.get("expected_constraints") or []:
        constraint_type = constraint.get("type")
        before = len(filtered_docs)
        if constraint_type == "record_id":
            value = str(constraint.get("value") or "")
            filtered_docs = [doc for doc in filtered_docs if str(doc.get("record_id") or "") == value]
        elif constraint_type == "file_extension":
            value = str(constraint.get("value") or "")
            filtered_docs = [
                doc
                for doc in filtered_docs
                if value in {str(item) for item in as_list(doc.get("attachment_extensions"))}
            ]
        elif constraint_type == "has_attachments":
            filtered_docs = [doc for doc in filtered_docs if bool(doc.get("has_attachments"))]
        elif constraint_type == "template_field":
            if template_index_repository is None:
                return _rejected(candidate, "template_index_unavailable", trace_steps)
            mappings = template_index_repository.search_field_mappings(
                field=constraint.get("field"),
                contains=False,
            )
            if not mappings:
                return _rejected(candidate, "template_field_mapping_not_found", trace_steps)
            value = constraint.get("value") if constraint.get("operator") != "exists" else _MISSING
            operator = str(constraint.get("operator") or "contains")
            if value is _MISSING:
                matched_record_ids = template_index_repository.search_record_ids_for_mappings(mappings)
            else:
                matched_record_ids = template_index_repository.search_record_ids_for_mappings(
                    mappings,
                    value=value,
                    operator=operator,
                )
            allowed = set(matched_record_ids)
            filtered_docs = [doc for doc in filtered_docs if str(doc.get("record_id") or "") in allowed]
        elif constraint_type == "aggregation":
            pass
        trace_steps.append(
            {
                "constraint": constraint,
                "before_count": before,
                "after_count": len(filtered_docs),
            }
        )

    aggregation_oracle: dict[str, Any] | None = None
    if candidate.get("expected_operation") == "aggregation":
        expected_result, aggregation_oracle = _aggregation_expected_result(
            candidate,
            index_repository=index_repository,
            index=index,
        )
    else:
        expected_result = _expected_result(candidate, filtered_docs)
    if candidate.get("expected_operation") == "aggregation":
        if not expected_result.get("buckets"):
            return _rejected(candidate, "empty_aggregation_buckets", trace_steps)
    elif not expected_result.get("record_ids"):
        return _rejected(candidate, "empty_expected_records", trace_steps)

    if (
        candidate.get("expected_operation") != "aggregation"
        and len(expected_result.get("record_ids") or []) > max_expected_records
    ):
        return _rejected(
            candidate,
            "too_many_expected_records",
            trace_steps,
            extra={"record_count": len(expected_result.get("record_ids") or [])},
        )

    return {
        "feasible": True,
        "expected_result": expected_result,
        "oracle": {
            "index": index,
            "trace_steps": trace_steps,
            "matched_record_count": len(expected_result.get("record_ids") or []),
            "matched_file_count": len(expected_result.get("file_ids") or []),
            **({"aggregation": aggregation_oracle} if aggregation_oracle else {}),
        },
        "reject_reason": None,
    }


def materialize_task(candidate: dict[str, Any], feasibility: dict[str, Any]) -> dict[str, Any]:
    return {
        "experiment_id": candidate["experiment_id"],
        "question": candidate["question"],
        "expected_operation": candidate["expected_operation"],
        "expected_constraints": candidate.get("expected_constraints") or [],
        "expected_result": feasibility.get("expected_result") or {},
        "oracle": {
            **(feasibility.get("oracle") or {}),
            "discovery": candidate.get("discovery") or {},
        },
        "tags": candidate.get("tags") or [],
        "difficulty": candidate.get("difficulty") or 1,
        "status": "pending",
    }


def _expected_result(candidate: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any]:
    record_ids = unique_strings([doc.get("record_id") for doc in docs if doc.get("record_id")])
    file_ids = unique_strings(
        [
            file_id
            for doc in docs
            for file_id in as_list(doc.get("attachment_ids"))
            if str(file_id).strip()
        ]
    )
    extensions = unique_strings(
        [
            extension
            for doc in docs
            for extension in as_list(doc.get("attachment_extensions"))
            if str(extension).strip()
        ]
    )
    result: dict[str, Any] = {
        "record_ids": record_ids,
        "file_ids": file_ids,
        "file_extensions": extensions,
    }
    return result


def _aggregation_expected_result(
    candidate: dict[str, Any],
    *,
    index_repository: Any,
    index: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    group_by = _aggregation_group_by(candidate)
    dsl = {
        "size": 0,
        "query": {"match_all": {}},
        "aggs": {
            "oracle_buckets": {
                "terms": {
                    "field": group_by,
                    "size": 50,
                }
            }
        },
    }
    raw_result = index_repository.search_dsl(index=index, dsl=dsl)
    buckets = [
        {"key": str(item.get("key")), "doc_count": int(item.get("doc_count") or 0)}
        for item in ((raw_result.get("aggregations") or {}).get("oracle_buckets") or {}).get("buckets") or []
        if isinstance(item, dict)
    ]
    return (
        {
            "record_ids": [],
            "file_ids": [],
            "file_extensions": [item["key"] for item in buckets],
            "group_by": group_by,
            "buckets": buckets,
        },
        {
            "dsl": dsl,
            "bucket_count": len(buckets),
        },
    )


def _aggregation_group_by(candidate: dict[str, Any]) -> str:
    for constraint in candidate.get("expected_constraints") or []:
        if constraint.get("type") == "aggregation" and constraint.get("group_by"):
            return str(constraint["group_by"])
    return "attachment_extensions"


def _rejected(
    candidate: dict[str, Any],
    reason: str,
    trace_steps: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "feasible": False,
        "expected_result": {},
        "oracle": {
            "trace_steps": trace_steps,
            "discovery": candidate.get("discovery") or {},
            **(extra or {}),
        },
        "reject_reason": reason,
    }


class _Missing:
    pass


_MISSING = _Missing()
