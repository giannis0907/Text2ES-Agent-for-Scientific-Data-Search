"""Response finalization, logging, and LLM summarization methods."""

from __future__ import annotations

import json
import logging
from typing import Any

from domain.errors import ExternalServiceError
from service.text2es_agent.constants import _SUMMARY_SCHEMA
from service.text2es_agent.prompts import _summary_messages
from service.text2es_agent.response import (
    _build_user_search_plan,
    _compact_agent_response,
    _compact_results,
    _compact_tool_results,
    _new_trace_id,
    _response_warnings,
)


class Text2ESResponseMixin:
    """Response finalization, logging, and LLM summarization methods."""

    def _finalize_agent_response(
        self,
        response: dict[str, Any],
        *,
        response_mode: str,
    ) -> dict[str, Any]:
        """Attach trace, warnings, and public search-plan metadata."""
        response["trace_id"] = _new_trace_id()
        response["search_plan"] = _build_user_search_plan(response)
        response["warnings"] = _response_warnings(response)
        self._log_agent_response(response)
        if response_mode == "debug":
            return response
        return _compact_agent_response(response)

    def _log_agent_response(self, response: dict[str, Any]) -> None:
        """Write structured logs for an agent response."""
        trace_id = response.get("trace_id")
        self.logger.info(
            "text2es_agent_query trace_id=%s status=%s answer=%s",
            trace_id,
            response.get("status"),
            response.get("answer") or "",
        )
        if self.logger.isEnabledFor(logging.DEBUG):
            self.logger.debug(
                "text2es_agent_query_trace trace_id=%s payload=%s",
                trace_id,
                json.dumps(response, ensure_ascii=False, default=str),
            )

    def _summarize(
        self,
        *,
        question: str,
        llm_plan: dict[str, Any],
        raw_results: dict[str, Any],
        tool_results: dict[str, Any],
        execution_trace: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Ask the LLM to summarize executed results for the user."""
        compact_results = _compact_results(raw_results)
        compact_tool_results = _compact_tool_results(tool_results)
        try:
            return self.llm_client.generate_json(
                messages=_summary_messages(
                    question=question,
                    llm_plan=llm_plan,
                    raw_results=compact_results,
                    tool_results=compact_tool_results,
                    execution_trace=execution_trace,
                ),
                response_schema=_SUMMARY_SCHEMA,
            )
        except ExternalServiceError as exc:
            self.logger.warning("text2es_summary_fallback reason=%s", exc.message)
            return self._fallback_summary(
                raw_results=compact_results,
                tool_results=compact_tool_results,
                reason=exc.message,
            )

    def _fallback_summary(
        self,
        *,
        raw_results: dict[str, Any],
        tool_results: dict[str, Any],
        reason: str,
    ) -> dict[str, Any]:
        """Build a deterministic summary when the LLM summarizer is unavailable."""
        download_urls: list[str] = []
        for tool_result in tool_results.values():
            if not isinstance(tool_result, dict) or tool_result.get("status") != "ok":
                continue
            payload = tool_result.get("result")
            if isinstance(payload, dict) and payload.get("download_url"):
                download_urls.append(str(payload["download_url"]))

        if download_urls:
            answer = "已生成附件下载链接：" + "；".join(download_urls)
            evidence = [{"type": "download_url", "value": item} for item in download_urls]
        else:
            total = sum(
                int(result.get("total") or 0)
                for result in raw_results.values()
                if isinstance(result, dict)
            )
            answer = f"查询已完成，找到 {total} 条记录。"
            evidence = []

        return {
            "answer": answer,
            "evidence": evidence,
            "confidence": "medium",
            "limitations": [f"LLM summary unavailable: {reason}"],
            "next_actions": [],
        }
