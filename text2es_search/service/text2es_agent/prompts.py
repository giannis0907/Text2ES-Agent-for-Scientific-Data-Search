"""Prompt builders for operation planning and answer summarization."""

from __future__ import annotations

import json
from typing import Any

from service.text2es_agent.constants import _PLAN_SCHEMA, _SUMMARY_SCHEMA, _TOOL_DEFINITIONS
from service.text2es_agent.planner import _planning_strategy


def _messages(
    *,
    question: str,
    size: int | None,
    offset: int,
    context: dict[str, Any],
    schema_context: dict[str, Any],
    dsl_max_size: int,
    reflection_context: dict[str, Any] | None = None,
    planning_strategy: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Build the operation-planning LLM prompt."""
    system = (
        "You are a Text2ES data-operation planner for a template-driven scientific data platform. "
        "Return only a single JSON object that matches the provided schema. "
        "First decide which data object level the user is operating on: "
        "L0_corpus, L1_category, L2_project_subject, L3_template, L4_record_meta, or L5_file. "
        "Then classify the operation as scope_resolution, template_resolution, field_query, "
        "record_search, attachment_search, download, or aggregation. "
        "Fill operation_plan before writing Elasticsearch DSL. "
        "Generate safe Elasticsearch search DSL only after the operation plan is clear. "
        "Do not use scripts, updates, deletes, runtime mappings, knn, or expensive exploratory queries. "
        f"Keep every DSL size <= {dsl_max_size}. "
        "Use postprocess_python only when multiple query results must be joined or transformed. "
        "Use tool_calls only for supported read-only service actions after DSL execution. "
        "operation_plan.tools is different from tool_calls: it is a workflow work-unit list. "
        "It may include deterministic stages such as template_field_index, record_search, "
        "attachment_selection, download_confirmation, or aggregation even when those names are "
        "not callable service tools. "
        "Tool args may be literal strings or refs like $results.records.hits[0].source.attachment_ids[0]. "
        "The schema_context.mappings section contains physical Elasticsearch fields. "
        "The schema_context.template_index section contains business template fields for planning context; "
        "do not reference template field names as DSL fields unless they also appear in Elasticsearch mappings. "
        "For business fields such as 样品名称 or 水稳定性, put them in operation_plan.field_filters "
        "or constraints with type=template_field. "
        "When the user provides one exact record_id / dataset_id and only asks for that record, "
        "declare a record_id constraint. The deterministic planner will call get_record directly "
        "without Elasticsearch text search. "
        "Use context.operation_context_retrieval as project-specific routing context. It contains "
        "embedding-retrieved operation, tool, and successful-experience references. Decide the "
        "operation, required work units, and workflow yourself from the current question and context. "
        "When a retrieved operation context matches the question, copy its recommended_tools "
        "and recommended_workflow. Always fill operation_plan.workflow, and do not leave "
        "operation_plan.tools empty when the chosen operation needs work units. "
        "For attachments, plan record search first, then attachment selection. "
        "For downloads, set operation_plan.need_confirmation=true; download links must not be built "
        "until the user confirms. "
        "Do not wrap the JSON in Markdown or add any extra commentary."
    )
    user = {
        "question": question,
        "size": size,
        "offset": offset,
        "context": context,
        "schema_context": schema_context,
        "planning_strategy": planning_strategy or _planning_strategy(0),
        "available_tools": _TOOL_DEFINITIONS,
        "output_schema": _PLAN_SCHEMA,
        "instructions": [
            "Reply in JSON.",
            "The response must be one JSON object matching output_schema.",
            "Always include operation_plan. It is the primary middle plan: natural language -> data operation plan -> safe tools/DSL -> explainable answer.",
            "Use operation_plan.workflow to list only the needed stages from SCOPE_RESOLUTION, INTENT_CLASSIFICATION, SCHEMA_RESOLUTION, TEMPLATE_FIELD_LOOKUP, QUERY_PLANNING, RECORD_SEARCH, DIRECT_RECORD_LOOKUP, RESULT_REVIEW, ATTACHMENT_SELECTION, DOWNLOAD_CONFIRMATION, DOWNLOAD_EXECUTION, AGGREGATION, ANSWER_SUMMARY.",
            "Use subtasks to expose task decomposition when the query needs search, tool use, aggregation, or summarization steps.",
            "Prefer constraints for user goals such as text terms, file extensions, record ids, template ids, record details, or download links; the service will compile constraints after your response.",
            "When operation_plan.operation is download, do not assume download is allowed; expose candidate selection and need_confirmation.",
            "Use context.operation_context_retrieval.selected_contexts as routing references. They are not execution evidence. Select operation_plan.operation, operation_plan.tools, and operation_plan.workflow yourself.",
            "For the selected operation, copy recommended_tools and recommended_workflow from the most relevant retrieved operation context into operation_plan.tools and operation_plan.workflow. operation_plan.tools contains workflow work units, not only callable service tools. Keep template_field_index, record_search, attachment_selection, download_confirmation, aggregation, and required workflow stages when applicable.",
            "Follow planning_strategy, but never violate the schema, index whitelist, or DSL safety rules.",
            "Do not include any text outside the JSON object.",
        ],
    }
    if reflection_context is not None:
        user["reflection_context"] = reflection_context
        user["instructions"].append(
            "When reflection_context is present, produce a revised safe plan that addresses it."
        )
    skill_memory = context.get("skill_memory")
    if isinstance(skill_memory, dict) and skill_memory.get("skills"):
        user["instructions"].append(
            "When context.skill_memory.skills is present, use the retrieved successful traces as "
            "planning references. Adapt placeholders and values to the current question. Do not copy "
            "old record ids, file ids, or values, and do not treat skill memory as execution evidence."
        )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
    ]


def _summary_messages(
    *,
    question: str,
    llm_plan: dict[str, Any],
    raw_results: dict[str, Any],
    tool_results: dict[str, Any],
    execution_trace: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Build the answer-summarization LLM prompt."""
    system = (
        "You are a Text-to-Elasticsearch agent summarizer. "
        "Answer the user's question using only the query results, tool results, and trace. "
        "If evidence is weak or empty, say so clearly. "
        "Return only a single JSON object that matches the provided schema."
    )
    user = {
        "question": question,
        "selected_plan": llm_plan,
        "query_results": raw_results,
        "tool_results": tool_results,
        "execution_trace": execution_trace,
        "output_schema": _SUMMARY_SCHEMA,
        "instructions": [
            "Reply in JSON.",
            "The answer should be concise and mention dataset_id or file_id when useful.",
            "Do not invent facts not present in query_results or tool_results.",
        ],
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
    ]



__all__ = ['_messages', '_summary_messages']
