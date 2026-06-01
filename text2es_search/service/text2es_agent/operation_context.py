"""Local embedding retrieval for project-specific operation routing context."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any

from service.text2es_agent.constants import _TOOL_DEFINITIONS

_EMBEDDING_DIMENSIONS = 2048
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_./-]+|[\u4e00-\u9fff]")

_OPERATION_CONTEXTS: list[dict[str, Any]] = [
    {
        "context_id": "operation:scope_resolution",
        "context_type": "operation",
        "operation": "scope_resolution",
        "description": "Resolve corpus, category, project, subject, or template scope before data retrieval.",
        "examples": ["有哪些数据分类", "查询某个项目下有哪些数据"],
        "recommended_tools": [],
        "recommended_workflow": ["SCOPE_RESOLUTION", "INTENT_CLASSIFICATION", "ANSWER_SUMMARY"],
    },
    {
        "context_id": "operation:template_resolution",
        "context_type": "operation",
        "operation": "template_resolution",
        "description": "Resolve scientific-data templates and their business fields.",
        "examples": ["有哪些模板", "这个分类下有哪些模板字段"],
        "recommended_tools": ["template_resolution"],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "SCHEMA_RESOLUTION",
            "ANSWER_SUMMARY",
        ],
    },
    {
        "context_id": "operation:field_query",
        "context_type": "operation",
        "operation": "field_query",
        "description": "Search records using template business fields that are not physical Elasticsearch fields.",
        "examples": ["查找样品名称包含 ZIF 的数据", "查询水稳定性为良好的样品"],
        "recommended_tools": ["template_field_index", "record_search"],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "SCHEMA_RESOLUTION",
            "TEMPLATE_FIELD_LOOKUP",
            "QUERY_PLANNING",
            "RECORD_SEARCH",
            "ANSWER_SUMMARY",
        ],
    },
    {
        "context_id": "operation:record_search",
        "context_type": "operation",
        "operation": "record_search",
        "description": "Search record metadata or fetch one record by record_id or dataset_id.",
        "examples": ["查找水稳定性数据", "查询 record_id 为 zif-1003 的记录"],
        "recommended_tools": ["record_search", "get_record"],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "SCHEMA_RESOLUTION",
            "QUERY_PLANNING",
            "RECORD_SEARCH",
            "ANSWER_SUMMARY",
        ],
    },
    {
        "context_id": "operation:attachment_search",
        "context_type": "operation",
        "operation": "attachment_search",
        "description": "Search records first, then expand and filter scientific-data attachments by file type or name.",
        "examples": ["查找带 cif 附件的数据", "找出具有 SEM 图片的记录", "查询 asc 文件"],
        "recommended_tools": ["record_search", "attachment_selection"],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "SCHEMA_RESOLUTION",
            "QUERY_PLANNING",
            "RECORD_SEARCH",
            "RESULT_REVIEW",
            "ATTACHMENT_SELECTION",
            "ANSWER_SUMMARY",
        ],
    },
    {
        "context_id": "operation:download",
        "context_type": "operation",
        "operation": "download",
        "description": "Select attachment files, request confirmation, then build safe download URLs.",
        "examples": ["下载 cif 附件", "获取文件下载链接"],
        "recommended_tools": [
            "record_search",
            "attachment_selection",
            "download_confirmation",
            "build_attachment_download_url",
        ],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "SCHEMA_RESOLUTION",
            "QUERY_PLANNING",
            "RECORD_SEARCH",
            "RESULT_REVIEW",
            "ATTACHMENT_SELECTION",
            "DOWNLOAD_CONFIRMATION",
            "DOWNLOAD_EXECUTION",
            "ANSWER_SUMMARY",
        ],
    },
    {
        "context_id": "operation:aggregation",
        "context_type": "operation",
        "operation": "aggregation",
        "description": "Compute corpus statistics using safe Elasticsearch aggregations over approved dimensions.",
        "examples": ["统计每种附件类型的数据量", "哪个项目的数据最多"],
        "recommended_tools": ["aggregation"],
        "recommended_workflow": [
            "SCOPE_RESOLUTION",
            "INTENT_CLASSIFICATION",
            "QUERY_PLANNING",
            "AGGREGATION",
            "ANSWER_SUMMARY",
        ],
    },
]


def retrieve_operation_context(
    *,
    question: str,
    context: dict[str, Any] | None = None,
    top_k: int = 8,
) -> dict[str, Any]:
    """Retrieve project operation, tool, and experience documents by cosine similarity."""
    documents = _operation_context_documents(context or {})
    query_embedding = _hash_embedding(question)
    ranked: list[dict[str, Any]] = []
    for document in documents:
        score = _cosine_similarity(query_embedding, _hash_embedding(_document_text(document)))
        ranked.append({**copy.deepcopy(document), "relevance_score": round(score, 6)})
    ranked.sort(key=lambda item: (-float(item["relevance_score"]), str(item["context_id"])))
    selected = ranked[: max(0, int(top_k))]
    return {
        "strategy": "local_hash_embedding_cosine",
        "embedding_dimensions": _EMBEDDING_DIMENSIONS,
        "query": question,
        "top_k": max(0, int(top_k)),
        "catalog": {
            "operations": [item["operation"] for item in _OPERATION_CONTEXTS],
            "tools": [item["name"] for item in _TOOL_DEFINITIONS],
        },
        "available_context_count": len(documents),
        "selected_context_ids": [item["context_id"] for item in selected],
        "selected_contexts": selected,
        "usage": (
            "Use retrieved project contexts as routing references. The LLM must decide the operation, "
            "tools, and workflow. Retrieved contexts are not execution evidence."
        ),
    }


def context_with_operation_retrieval(
    context: dict[str, Any],
    retrieval: dict[str, Any],
) -> dict[str, Any]:
    """Attach compact retrieval output to the planner context."""
    return {
        **context,
        "operation_context_retrieval": retrieval,
    }


def _operation_context_documents(context: dict[str, Any]) -> list[dict[str, Any]]:
    documents = [copy.deepcopy(item) for item in _OPERATION_CONTEXTS]
    documents.extend(_tool_contexts())
    documents.extend(_experience_contexts(context))
    return documents


def _tool_contexts() -> list[dict[str, Any]]:
    return [
        {
            "context_id": f"tool:{item['name']}",
            "context_type": "tool",
            "tool": item["name"],
            "description": item["description"],
            "args": copy.deepcopy(item["args"]),
            "risk": "read_only",
        }
        for item in _TOOL_DEFINITIONS
    ]


def _experience_contexts(context: dict[str, Any]) -> list[dict[str, Any]]:
    skill_memory = context.get("skill_memory") if isinstance(context.get("skill_memory"), dict) else {}
    contexts: list[dict[str, Any]] = []
    for skill in skill_memory.get("skills") or []:
        if not isinstance(skill, dict) or not skill.get("skill_id"):
            continue
        contexts.append(
            {
                "context_id": f"experience:{skill['skill_id']}",
                "context_type": "experience",
                "skill_id": skill["skill_id"],
                "question_pattern": skill.get("question_pattern"),
                "recommended_operation": skill.get("recommended_operation"),
                "constraints_pattern": copy.deepcopy(skill.get("constraints_pattern") or []),
                "operation_plan_pattern": copy.deepcopy(skill.get("operation_plan_pattern") or {}),
                "tool_sequence": copy.deepcopy(skill.get("tool_sequence") or []),
            }
        )
    return contexts


def _document_text(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, default=str)


def _hash_embedding(text: str, *, dimensions: int = _EMBEDDING_DIMENSIONS) -> list[float]:
    """Build a deterministic local text embedding from tokens and character n-grams."""
    normalized = " ".join(str(text or "").casefold().split())
    features = [f"token:{item}" for item in _TOKEN_PATTERN.findall(normalized)]
    compact = normalized.replace(" ", "")
    for size in (2, 3, 4):
        features.extend(f"ngram:{compact[index:index + size]}" for index in range(max(0, len(compact) - size + 1)))
    vector = [0.0] * dimensions
    for feature in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(item * item for item in vector))
    return [item / norm for item in vector] if norm else vector


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    return sum(left_item * right_item for left_item, right_item in zip(left, right))


__all__ = [
    "context_with_operation_retrieval",
    "retrieve_operation_context",
]
