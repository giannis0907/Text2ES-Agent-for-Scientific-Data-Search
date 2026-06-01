"""High-level Text2ES agent orchestration service.

The service owns request/session orchestration. Supporting methods for planning,
execution, schema context, response shaping, memory, and validation live in
``service.text2es_agent`` modules so this file stays focused on the state
machine.
"""

from __future__ import annotations

import logging
from typing import Any

from infrastructure.llm_client import LLMClient
from repository.conversation_repository import ConversationRepository
from repository.index_repository import IndexRepository
from repository.template_index_repository import TemplateIndexRepository
from service.text2es_agent.attachments import (
    _apply_confirmed_download_selection,
    _download_confirmation_answer,
)
from service.text2es_agent.constants import _MAX_PLAN_CANDIDATES, _MAX_REFLECTION_ROUNDS
from service.text2es_agent.observation import (
    _build_execution_observation,
    _refine_plan_from_observation,
    _should_reflect_on_observation,
)
from service.text2es_agent.operation_context import (
    context_with_operation_retrieval,
    retrieve_operation_context,
)
from service.text2es_agent.planner import (
    _compile_plan_with_deterministic_planner,
    _selected_strategy,
)
from service.text2es_agent.response import _normalize_agent_response_mode
from service.text2es_agent.service_execution import Text2ESExecutionMixin
from service.text2es_agent.service_memory import Text2ESMemoryMixin
from service.text2es_agent.service_planning import Text2ESPlanningMixin
from service.text2es_agent.service_response import Text2ESResponseMixin
from service.text2es_agent.service_schema import Text2ESSchemaMixin
from service.text2es_agent.service_validation import Text2ESValidationMixin
from service.text2es_agent.validation import (
    _clarification_answer,
    _download_confirmation_required,
    _operation_plan_needs_clarification,
)


class Text2ESAgentService(
    Text2ESPlanningMixin,
    Text2ESExecutionMixin,
    Text2ESSchemaMixin,
    Text2ESMemoryMixin,
    Text2ESResponseMixin,
    Text2ESValidationMixin,
):
    """Coordinates Text2ES planning, execution, review, and response shaping."""

    def __init__(
        self,
        *,
        llm_client: LLMClient,
        index_repository: IndexRepository,
        template_index_repository: TemplateIndexRepository | None = None,
        template_repository: Any | None = None,
        conversation_repository: ConversationRepository | None = None,
        record_service: Any | None = None,
        attachment_service: Any | None = None,
        allowed_indices: list[str],
        dsl_max_size: int,
    ) -> None:
        """Initialize the service with repositories, services, and safety limits."""
        self.llm_client = llm_client
        self.index_repository = index_repository
        self.template_index_repository = template_index_repository
        self.template_repository = template_repository
        self.conversation_repository = conversation_repository
        self.record_service = record_service
        self.attachment_service = attachment_service
        self.allowed_indices = allowed_indices
        self.dsl_max_size = max(0, dsl_max_size)
        self.logger = logging.getLogger(self.__class__.__name__)

    def plan(
        self,
        *,
        question: str,
        size: int | None = None,
        offset: int = 0,
        context: dict[str, Any] | None = None,
        indices: list[str] | None = None,
    ) -> dict[str, Any]:
        """Return the generated operation/DSL plan without executing it."""
        selected_indices = self._selected_indices(indices)
        schema_context = self._schema_context(selected_indices)
        operation_context_retrieval = retrieve_operation_context(
            question=question,
            context=context or {},
        )
        llm_plan = self._generate_plan(
            question=question,
            size=size,
            offset=offset,
            context=context_with_operation_retrieval(context or {}, operation_context_retrieval),
            schema_context=schema_context,
        )
        compiled_plan, planner_output = _compile_plan_with_deterministic_planner(
            llm_plan,
            default_index=selected_indices[0] if selected_indices else "",
            default_size=size,
            default_offset=offset,
            dsl_max_size=self.dsl_max_size,
            template_index_repository=self.template_index_repository,
            template_repository=self.template_repository,
            question=question,
        )
        validation_errors = self._validate_plan(compiled_plan, selected_indices)
        return {
            "question": question,
            "schema_context": schema_context,
            "llm_plan": compiled_plan,
            "raw_llm_plan": llm_plan,
            "operation_context_retrieval": operation_context_retrieval,
            "planner_output": planner_output,
            "validation_errors": validation_errors,
            "execution_trace": [],
        }

    def agent_query(
        self,
        *,
        question: str,
        size: int | None = None,
        offset: int = 0,
        context: dict[str, Any] | None = None,
        indices: list[str] | None = None,
        max_reflection_rounds: int = 1,
        session_id: str | None = None,
        reset: bool = False,
        candidate_count: int = 1,
        response_mode: str = "compact",
        confirm_download: bool = False,
        selected_file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run the full agent-query state machine for one user request.

        The flow intentionally starts with an operation plan rather than ES DSL:
        scope/intent/schema are resolved first, then deterministic helpers
        compile safe queries and tool calls for records, attachments, download
        confirmation, or aggregation.
        """
        normalized_response_mode = _normalize_agent_response_mode(response_mode)

        # Shared context for every attempt: selected index schema, conversation
        # memory, and any explicit download confirmation from the caller.
        selected_indices = self._selected_indices(indices)
        schema_context = self._schema_context(selected_indices)
        memory = self._load_memory(session_id=session_id, reset=reset)
        agent_context = self._context_with_memory(context or {}, memory)
        if confirm_download or selected_file_ids:
            agent_context = {
                **agent_context,
                "download_confirmation": {
                    "confirmed": bool(confirm_download),
                    "selected_file_ids": selected_file_ids or [],
                },
            }
        max_rounds = min(max(0, max_reflection_rounds), _MAX_REFLECTION_ROUNDS)
        plan_candidate_count = min(max(1, candidate_count), _MAX_PLAN_CANDIDATES)
        execution_trace: list[dict[str, Any]] = []
        reflection_context: dict[str, Any] | None = None
        last_plan: dict[str, Any] | None = None
        last_validation_errors: list[str] = []
        last_raw_results: dict[str, Any] = {}
        last_tool_results: dict[str, Any] = {}
        last_plan_candidates: list[dict[str, Any]] = []
        last_execution_observation: dict[str, Any] = {}

        for attempt in range(max_rounds + 1):
            # 1. Let the LLM propose an operation-centric plan, then compile it
            # deterministically into safe filters, DSL, and planned tool calls.
            llm_plan, validation_errors, plan_candidates = self._select_plan(
                question=question,
                size=size,
                offset=offset,
                context=agent_context,
                schema_context=schema_context,
                reflection_context=reflection_context,
                selected_indices=selected_indices,
                candidate_count=plan_candidate_count,
            )
            last_plan = llm_plan
            last_validation_errors = validation_errors
            last_plan_candidates = plan_candidates
            selected_candidate = next(
                (item for item in plan_candidates if item.get("selected")),
                {},
            )
            operation_context_retrieval = selected_candidate.get("operation_context_retrieval") or {}
            execution_trace.append(
                {
                    "stage": "operation_context_retrieval",
                    "attempt": attempt,
                    "strategy": operation_context_retrieval.get("strategy"),
                    "selected_context_ids": operation_context_retrieval.get("selected_context_ids") or [],
                }
            )
            execution_trace.append(
                {
                    "stage": "select_plan",
                    "attempt": attempt,
                    "candidate_count": len(plan_candidates),
                    "selected_strategy": _selected_strategy(plan_candidates, llm_plan),
                    "validation_errors": validation_errors,
                }
            )
            if validation_errors:
                if attempt < max_rounds:
                    reflection_context = {
                        "reason": "validation_errors",
                        "previous_plan": llm_plan,
                        "validation_errors": validation_errors,
                    }
                    execution_trace.append(
                        {
                            "stage": "reflect",
                            "attempt": attempt,
                            "reason": "validation_errors",
                        }
                    )
                    continue
                response = {
                    "question": question,
                    "session_id": session_id,
                    "status": "invalid_plan",
                    "schema_context": schema_context,
                    "llm_plan": llm_plan,
                    "plan_candidates": plan_candidates,
                    "validation_errors": validation_errors,
                    "raw_results": {},
                    "tool_results": {},
                    "llm_summary": None,
                    "answer": "",
                    "execution_observation": {},
                    "execution_trace": execution_trace,
                }
                response["memory"] = self._save_memory(
                    session_id=session_id,
                    existing_memory=memory,
                    response=response,
                )
                return self._finalize_agent_response(
                    response,
                    response_mode=normalized_response_mode,
                )

            # 2. Clarification happens before touching ES: low-confidence scope
            # or ambiguous template/field intent should be surfaced to the user.
            if _operation_plan_needs_clarification(llm_plan):
                response = {
                    "question": question,
                    "session_id": session_id,
                    "status": "needs_clarification",
                    "schema_context": schema_context,
                    "llm_plan": llm_plan,
                    "plan_candidates": plan_candidates,
                    "validation_errors": [],
                    "raw_results": {},
                    "tool_results": {},
                    "llm_summary": None,
                    "answer": _clarification_answer(llm_plan),
                    "execution_observation": {},
                    "execution_trace": execution_trace,
                }
                response["memory"] = self._save_memory(
                    session_id=session_id,
                    existing_memory=memory,
                    response=response,
                )
                return self._finalize_agent_response(
                    response,
                    response_mode=normalized_response_mode,
                )

            # 3. Execute record/aggregation searches first.  The observation
            # pass can broaden empty or invalid plans before running tools.
            raw_results = self._execute_queries(llm_plan, execution_trace)
            last_raw_results = raw_results
            execution_observation = _build_execution_observation(
                plan=llm_plan,
                raw_results=raw_results,
                tool_results={},
                schema_context=schema_context,
                requested_size=size,
                dsl_max_size=self.dsl_max_size,
            )
            last_execution_observation = execution_observation
            refined_plan, refine_actions = _refine_plan_from_observation(
                llm_plan,
                execution_observation,
            )
            if refine_actions and attempt < max_rounds:
                llm_plan = refined_plan
                last_plan = llm_plan
                execution_trace.append(
                    {
                        "stage": "refine",
                        "attempt": attempt,
                        "reason": "execution_observation",
                        "actions": refine_actions,
                    }
                )
                raw_results = self._execute_queries(llm_plan, execution_trace)
                last_raw_results = raw_results
                execution_observation = _build_execution_observation(
                    plan=llm_plan,
                    raw_results=raw_results,
                    tool_results={},
                    schema_context=schema_context,
                    requested_size=size,
                    dsl_max_size=self.dsl_max_size,
                )
                last_execution_observation = execution_observation

            if _should_reflect_on_observation(execution_observation) and attempt < max_rounds:
                reflection_context = {
                    "reason": "execution_observation",
                    "previous_plan": llm_plan,
                    "execution_observation": execution_observation,
                    "instruction": (
                        "Revise the plan conservatively based on execution_observation. "
                        "For empty results, broaden text search or relax strict filters. "
                        "For unknown fields, do not reuse those fields as physical ES fields; "
                        "prefer constraints, template_field, or content_text/meta_text search."
                    ),
                }
                execution_trace.append(
                    {
                        "stage": "reflect",
                        "attempt": attempt,
                        "reason": "execution_observation",
                        "observation": execution_observation,
                    }
                )
                continue

            # 4. Operation-level tools expand records into attachment candidates.
            # Downloads stop at confirmation unless the caller already confirmed.
            operation_tool_results = self._execute_operation_plan_tools(
                llm_plan,
                raw_results,
                execution_trace,
            )
            if _download_confirmation_required(llm_plan, confirm_download=confirm_download):
                tool_results = {
                    **operation_tool_results,
                    "download_confirmation": self._build_download_confirmation_result(
                        llm_plan=llm_plan,
                        raw_results=raw_results,
                        operation_tool_results=operation_tool_results,
                        selected_file_ids=selected_file_ids,
                    ),
                }
                execution_observation = _build_execution_observation(
                    plan=llm_plan,
                    raw_results=raw_results,
                    tool_results=tool_results,
                    schema_context=schema_context,
                    requested_size=size,
                    dsl_max_size=self.dsl_max_size,
                )
                response = {
                    "question": question,
                    "session_id": session_id,
                    "status": "needs_confirmation",
                    "schema_context": schema_context,
                    "llm_plan": llm_plan,
                    "plan_candidates": plan_candidates,
                    "validation_errors": [],
                    "raw_results": raw_results,
                    "tool_results": tool_results,
                    "llm_summary": None,
                    "answer": _download_confirmation_answer(tool_results["download_confirmation"]),
                    "execution_observation": execution_observation,
                    "execution_trace": execution_trace,
                }
                response["memory"] = self._save_memory(
                    session_id=session_id,
                    existing_memory=memory,
                    response=response,
                )
                return self._finalize_agent_response(
                    response,
                    response_mode=normalized_response_mode,
                )
            if confirm_download:
                llm_plan = _apply_confirmed_download_selection(
                    llm_plan,
                    selected_file_ids=selected_file_ids,
                    operation_tool_results=operation_tool_results,
                )
                last_plan = llm_plan

            # 5. Execute any remaining explicit tool calls and summarize the
            # final state in a user-facing, explainable response.
            tool_results = {
                **operation_tool_results,
                **self._execute_tool_calls(llm_plan.get("tool_calls") or [], raw_results, execution_trace),
            }
            last_tool_results = tool_results
            execution_observation = _build_execution_observation(
                plan=llm_plan,
                raw_results=raw_results,
                tool_results=tool_results,
                schema_context=schema_context,
                requested_size=size,
                dsl_max_size=self.dsl_max_size,
            )
            last_execution_observation = execution_observation
            refined_plan, refine_actions = _refine_plan_from_observation(
                llm_plan,
                execution_observation,
            )
            if refine_actions and attempt < max_rounds:
                llm_plan = refined_plan
                last_plan = llm_plan
                execution_trace.append(
                    {
                        "stage": "refine",
                        "attempt": attempt,
                        "reason": "tool_observation",
                        "actions": refine_actions,
                    }
                )
                raw_results = self._execute_queries(llm_plan, execution_trace)
                last_raw_results = raw_results
                tool_results = self._execute_tool_calls(
                    llm_plan.get("tool_calls") or [],
                    raw_results,
                    execution_trace,
                )
                last_tool_results = tool_results
                execution_observation = _build_execution_observation(
                    plan=llm_plan,
                    raw_results=raw_results,
                    tool_results=tool_results,
                    schema_context=schema_context,
                    requested_size=size,
                    dsl_max_size=self.dsl_max_size,
                )
                last_execution_observation = execution_observation
            llm_summary = self._summarize(
                question=question,
                llm_plan=llm_plan,
                raw_results=raw_results,
                tool_results=tool_results,
                execution_trace=execution_trace,
            )
            execution_trace.append({"stage": "summarize", "attempt": attempt})
            response = {
                "question": question,
                "session_id": session_id,
                "status": "completed",
                "schema_context": schema_context,
                "llm_plan": llm_plan,
                "plan_candidates": plan_candidates,
                "validation_errors": [],
                "raw_results": raw_results,
                "tool_results": tool_results,
                "llm_summary": llm_summary,
                "answer": llm_summary.get("answer", ""),
                "execution_observation": execution_observation,
                "execution_trace": execution_trace,
            }
            response["memory"] = self._save_memory(
                session_id=session_id,
                existing_memory=memory,
                response=response,
            )
            return self._finalize_agent_response(
                response,
                response_mode=normalized_response_mode,
            )

        llm_summary = self._summarize(
            question=question,
            llm_plan=last_plan or {},
            raw_results=last_raw_results,
            tool_results=last_tool_results,
            execution_trace=execution_trace,
        )
        execution_trace.append({"stage": "summarize", "attempt": max_rounds})
        response = {
            "question": question,
            "session_id": session_id,
            "status": "completed",
            "schema_context": schema_context,
            "llm_plan": last_plan or {},
            "plan_candidates": last_plan_candidates,
            "validation_errors": last_validation_errors,
            "raw_results": last_raw_results,
            "tool_results": last_tool_results,
            "llm_summary": llm_summary,
            "answer": llm_summary.get("answer", ""),
            "execution_observation": last_execution_observation,
            "execution_trace": execution_trace,
        }
        response["memory"] = self._save_memory(
            session_id=session_id,
            existing_memory=memory,
            response=response,
        )
        return self._finalize_agent_response(
            response,
            response_mode=normalized_response_mode,
        )
