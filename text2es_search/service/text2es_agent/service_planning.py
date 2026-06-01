"""LLM plan generation and candidate selection methods."""

from __future__ import annotations

from typing import Any

from service.text2es_agent.constants import _PLAN_SCHEMA
from service.text2es_agent.operation_context import (
    context_with_operation_retrieval,
    retrieve_operation_context,
)
from service.text2es_agent.planner import (
    _compile_plan_with_deterministic_planner,
    _planning_strategy,
    _score_plan_candidate,
)
from service.text2es_agent.prompts import _messages


class Text2ESPlanningMixin:
    """LLM plan generation and candidate selection methods."""

    def _generate_plan(
        self,
        *,
        question: str,
        size: int | None,
        offset: int,
        context: dict[str, Any],
        schema_context: dict[str, Any],
        reflection_context: dict[str, Any] | None = None,
        planning_strategy: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Generate one raw operation plan from the LLM."""
        return self.llm_client.generate_json(
            messages=_messages(
                question=question,
                size=size,
                offset=offset,
                context=context,
                schema_context=schema_context,
                dsl_max_size=self.dsl_max_size,
                reflection_context=reflection_context,
                planning_strategy=planning_strategy,
            ),
            response_schema=_PLAN_SCHEMA,
        )

    def _select_plan(
        self,
        *,
        question: str,
        size: int | None,
        offset: int,
        context: dict[str, Any],
        schema_context: dict[str, Any],
        reflection_context: dict[str, Any] | None,
        selected_indices: list[str],
        candidate_count: int,
    ) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
        """Generate, compile, validate, and score candidate plans."""
        operation_context_retrieval = retrieve_operation_context(
            question=question,
            context=context,
        )
        planner_context = context_with_operation_retrieval(context, operation_context_retrieval)
        candidates: list[dict[str, Any]] = []
        for index in range(candidate_count):
            strategy = _planning_strategy(index)
            plan = self._generate_plan(
                question=question,
                size=size,
                offset=offset,
                context=planner_context,
                schema_context=schema_context,
                reflection_context=reflection_context,
                planning_strategy=strategy,
            )
            compiled_plan, planner_output = _compile_plan_with_deterministic_planner(
                plan,
                default_index=selected_indices[0] if selected_indices else "",
                default_size=size,
                default_offset=offset,
                dsl_max_size=self.dsl_max_size,
                template_index_repository=self.template_index_repository,
                template_repository=self.template_repository,
                question=question,
            )
            validation_errors = self._validate_plan(compiled_plan, selected_indices)
            candidates.append(
                {
                    "candidate_id": f"candidate_{index + 1}",
                    "strategy": strategy["name"],
                    "score": _score_plan_candidate(compiled_plan, validation_errors, self.dsl_max_size),
                    "validation_errors": validation_errors,
                    "raw_llm_plan": plan,
                    "operation_context_retrieval": operation_context_retrieval,
                    "planner_output": planner_output,
                    "llm_plan": compiled_plan,
                }
            )
        selected = max(candidates, key=lambda item: item["score"])
        selected["selected"] = True
        return selected["llm_plan"], selected["validation_errors"], candidates
