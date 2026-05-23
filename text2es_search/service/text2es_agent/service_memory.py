"""Conversation memory loading, compaction, and persistence methods."""

from __future__ import annotations

from typing import Any

from service.text2es_agent.constants import _MAX_MEMORY_TURNS
from service.text2es_agent.observation import _results_observation
from service.text2es_agent.response import (
    _compact_memory,
    _compact_plan_for_memory,
    _failure_reasons_from_response,
    _merge_field_mapping_memory,
    _merge_known_constraints,
    _merge_successful_strategies,
    _turn_from_response,
)


class Text2ESMemoryMixin:
    """Conversation memory loading, compaction, and persistence methods."""

    def _load_memory(self, *, session_id: str | None, reset: bool) -> dict[str, Any] | None:
        """Load conversation memory for a session."""
        if not session_id or self.conversation_repository is None:
            return None
        if reset:
            self.conversation_repository.clear(session_id)
            return {"session_id": session_id, "turns": []}
        return self.conversation_repository.get(session_id) or {"session_id": session_id, "turns": []}

    def _context_with_memory(
        self,
        context: dict[str, Any],
        memory: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Attach compact memory to the planning context."""
        if not memory:
            return context
        merged = dict(context)
        merged["conversation_memory"] = _compact_memory(memory)
        return merged

    def _save_memory(
        self,
        *,
        session_id: str | None,
        existing_memory: dict[str, Any] | None,
        response: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Persist the current turn into conversation memory."""
        if not session_id or self.conversation_repository is None:
            return None
        memory = dict(existing_memory or {"session_id": session_id, "turns": []})
        turns = list(memory.get("turns") or [])
        turn = _turn_from_response(response)
        turns.append(turn)
        memory["session_id"] = session_id
        memory["turns"] = turns[-_MAX_MEMORY_TURNS:]
        memory["last_turn"] = turn
        memory["last_plan"] = _compact_plan_for_memory(response.get("llm_plan") or {})
        memory["last_result_observation"] = _results_observation(response.get("raw_results") or {})
        memory["last_answer"] = response.get("answer") or ""
        memory["known_constraints"] = _merge_known_constraints(
            memory.get("known_constraints") or [],
            (response.get("llm_plan") or {}).get("constraints") or [],
        )
        memory["field_mappings"] = _merge_field_mapping_memory(
            memory.get("field_mappings") or {},
            response.get("plan_candidates") or [],
        )
        memory["last_failure_reasons"] = _failure_reasons_from_response(response)
        memory["successful_strategies"] = _merge_successful_strategies(
            memory.get("successful_strategies") or [],
            response,
        )
        self.conversation_repository.save(session_id, memory)
        return memory
