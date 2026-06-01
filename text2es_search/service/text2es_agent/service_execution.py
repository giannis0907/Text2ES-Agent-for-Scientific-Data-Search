"""ES query execution, read-only tool calls, and attachment download planning methods."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from domain.errors import BadRequestError
from service.text2es_agent.attachments import (
    _DOWNLOAD_CONFIRMATION_LIMIT,
    _attachment_candidates_from_record,
    _candidate_matches_attachment_plan,
    _download_candidate_file_ids,
    _operation_candidate_limit,
)
from service.text2es_agent.observation import _result_total
from service.text2es_agent.refs import _required_string_arg, _resolve_refs, _results_for_refs
from service.text2es_agent.response import _compact_results, _compact_tool_results


class Text2ESExecutionMixin:
    """ES query execution, read-only tool calls, and attachment download planning methods."""

    def _execute_queries(
        self,
        llm_plan: dict[str, Any],
        execution_trace: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute all query plans against the configured index repository."""
        raw_results: dict[str, Any] = {}
        for query_plan in llm_plan.get("queries") or []:
            alias = str(query_plan.get("alias") or "").strip()
            target_index = str(query_plan.get("index") or "").strip()
            dsl = query_plan.get("dsl") or {}
            result = self.index_repository.search_dsl(index=target_index, dsl=dsl)
            raw_results[alias] = result
            execution_trace.append(
                {
                    "stage": "execute_query",
                    "alias": alias,
                    "index": target_index,
                    "total": _result_total(result),
                }
            )
        return raw_results

    def _execute_tool_calls(
        self,
        tool_calls: list[dict[str, Any]],
        raw_results: dict[str, Any],
        execution_trace: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute validated read-only tool calls with resolved references."""
        tool_results: dict[str, Any] = {}
        normalized_results = _results_for_refs(raw_results)
        ref_context = {**normalized_results, "results": normalized_results, "raw_results": raw_results}
        for tool_call in tool_calls:
            alias = str(tool_call.get("alias") or "").strip()
            name = str(tool_call.get("name") or "").strip()
            raw_args = tool_call.get("args") or {}
            args = raw_args
            try:
                args = _resolve_refs(raw_args, ref_context)
                result = self._execute_tool(name, args)
                tool_results[alias] = {"status": "ok", "name": name, "args": args, "result": result}
                trace_status = "ok"
            except Exception as exc:  # noqa: BLE001
                tool_results[alias] = {
                    "status": "error",
                    "name": name,
                    "args": raw_args,
                    "error": str(exc),
                }
                trace_status = "error"
            execution_trace.append(
                {
                    "stage": "direct_record_lookup"
                    if name == "get_record" and _is_literal_record_lookup(args)
                    else "execute_tool",
                    "alias": alias,
                    "name": name,
                    "status": trace_status,
                }
            )
        return tool_results

    def _execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one supported read-only tool call."""
        if name == "get_record":
            if self.record_service is None:
                raise BadRequestError("record_service is not configured")
            dataset_id = _required_string_arg(args, "dataset_id", fallback_key="record_id")
            return self.record_service.get_record(dataset_id)
        if name == "get_attachment_info":
            if self.attachment_service is None:
                raise BadRequestError("attachment_service is not configured")
            file_id = _required_string_arg(args, "file_id")
            return self.attachment_service.get_attachment_info(file_id)
        if name == "get_attachment_metadata":
            if self.attachment_service is None:
                raise BadRequestError("attachment_service is not configured")
            file_id = _required_string_arg(args, "file_id")
            return self.attachment_service.get_attachment_metadata(file_id)
        if name == "build_attachment_download_url":
            file_id = _required_string_arg(args, "file_id")
            if self.attachment_service is not None and hasattr(
                self.attachment_service,
                "build_attachment_download_url",
            ):
                return self.attachment_service.build_attachment_download_url(file_id)
            return {
                "file_id": file_id,
                "download_url": f"/api/v1/attachments/{quote(file_id, safe='')}/stream",
            }
        raise BadRequestError(f"Unsupported tool: {name}")

    def _execute_operation_plan_tools(
        self,
        llm_plan: dict[str, Any],
        raw_results: dict[str, Any],
        execution_trace: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute deterministic tools implied by the operation plan."""
        operation_plan = llm_plan.get("operation_plan") if isinstance(llm_plan.get("operation_plan"), dict) else {}
        operation = operation_plan.get("operation")
        if operation not in {"attachment_search", "download"}:
            return {}
        candidates = self._attachment_candidates_from_results(operation_plan, raw_results)
        result = {
            "total": len(candidates),
            "items": candidates,
            "filters": operation_plan.get("attachment_filters") or {},
            "download_selection": operation_plan.get("download_selection") or {},
        }
        execution_trace.append(
            {
                "stage": "attachment_selection",
                "operation": operation,
                "candidate_count": len(candidates),
            }
        )
        return {
            "attachment_candidates": {
                "status": "ok",
                "name": "attachment_selection",
                "args": {
                    "operation": operation,
                    "target_level": operation_plan.get("target_level"),
                },
                "result": result,
            }
        }

    def _attachment_candidates_from_results(
        self,
        operation_plan: dict[str, Any],
        raw_results: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Resolve search hits back to records and collect matching attachments."""
        if self.record_service is None:
            return []
        normalized_results = _results_for_refs(raw_results)
        candidates: list[dict[str, Any]] = []
        for result in normalized_results.values():
            for hit in result.get("hits") or []:
                source = hit.get("source") if isinstance(hit, dict) else {}
                record_id = source.get("record_id") if isinstance(source, dict) else None
                if not record_id:
                    continue
                try:
                    record = self.record_service.get_record(str(record_id))
                except Exception:  # noqa: BLE001
                    continue
                candidates.extend(_attachment_candidates_from_record(record))

        file_ids = [item["file_id"] for item in candidates if item.get("file_id")]
        availability_by_file_id: dict[str, dict[str, Any]] = {}
        if self.attachment_service is not None and hasattr(
            self.attachment_service,
            "check_download_availability",
        ):
            availability = self.attachment_service.check_download_availability(file_ids)
            for item in [*(availability.get("available") or []), *(availability.get("unavailable") or [])]:
                if isinstance(item, dict) and item.get("file_id"):
                    availability_by_file_id[str(item["file_id"])] = item

        enriched: list[dict[str, Any]] = []
        for candidate in candidates:
            availability = availability_by_file_id.get(str(candidate.get("file_id"))) or {}
            item = {
                **candidate,
                "downloadable": bool(availability.get("downloadable")),
                "download_reason": availability.get("reason"),
            }
            if _candidate_matches_attachment_plan(item, operation_plan):
                enriched.append(item)

        limit = _operation_candidate_limit(operation_plan)
        return enriched[:limit]

    def _build_download_confirmation_result(
        self,
        *,
        llm_plan: dict[str, Any],
        raw_results: dict[str, Any],
        operation_tool_results: dict[str, Any],
        selected_file_ids: list[str] | None,
    ) -> dict[str, Any]:
        """Build the availability report used before generating download URLs."""
        candidate_file_ids = _download_candidate_file_ids(
            llm_plan=llm_plan,
            raw_results=raw_results,
            operation_tool_results=operation_tool_results,
            selected_file_ids=selected_file_ids,
        )
        too_many = len(candidate_file_ids) > _DOWNLOAD_CONFIRMATION_LIMIT
        checked_ids = candidate_file_ids[:_DOWNLOAD_CONFIRMATION_LIMIT]
        if self.attachment_service is not None and hasattr(
            self.attachment_service,
            "check_download_availability",
        ):
            availability = self.attachment_service.check_download_availability(checked_ids)
        else:
            availability = {
                "total": len(checked_ids),
                "available": [{"file_id": item, "downloadable": True} for item in checked_ids],
                "unavailable": [],
            }
        result = {
            "need_confirmation": True,
            "risk": "batch_download" if len(candidate_file_ids) > 1 else "single_download",
            "candidate_file_ids": checked_ids,
            "candidate_count": len(candidate_file_ids),
            "limit": _DOWNLOAD_CONFIRMATION_LIMIT,
            "too_many": too_many,
            "availability": availability,
            "confirm_instructions": (
                "Call agent-query again with confirm_download=true and selected_file_ids to build download URLs."
            ),
        }
        status = "error" if not checked_ids else "needs_confirmation"
        return {
            "status": status,
            "name": "download_confirmation",
            "args": {"file_ids": checked_ids},
            "result": result,
        }


def _is_literal_record_lookup(args: dict[str, Any]) -> bool:
    dataset_id = args.get("dataset_id") or args.get("record_id")
    return isinstance(dataset_id, str) and bool(dataset_id.strip()) and not dataset_id.startswith("$")
