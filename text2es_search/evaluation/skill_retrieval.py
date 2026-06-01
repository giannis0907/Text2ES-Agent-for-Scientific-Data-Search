from __future__ import annotations

import copy
import re
from difflib import SequenceMatcher
from typing import Any

from repository.evaluation_repository import EvaluationRepository

_SLOT_PATTERN = re.compile(r"<[^>]+>")
_UUID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"(?![A-Za-z0-9])"
)


def retrieve_skills(
    *,
    evaluation_repository: EvaluationRepository,
    experiment_id: str,
    question: str,
    top_k: int = 3,
    min_score: float = 0.8,
) -> dict[str, Any]:
    """Retrieve prompt-safe successful traces using only the user-visible question."""
    skills = evaluation_repository.list_skills(experiment_id=experiment_id)
    ranked = []
    for skill in skills:
        score = _question_pattern_score(question, str(skill.get("question_pattern") or ""))
        if score < min_score:
            continue
        ranked.append(_prompt_skill(skill, score))
    ranked.sort(key=lambda item: (-float(item["relevance_score"]), str(item["skill_id"])))
    selected = ranked[: max(0, int(top_k))]
    return {
        "enabled": True,
        "query": question,
        "strategy": "question_pattern_similarity",
        "top_k": max(0, int(top_k)),
        "min_score": min_score,
        "available_skill_count": len(skills),
        "selected_skill_ids": [item["skill_id"] for item in selected],
        "selected_skills": selected,
    }


def disabled_skill_retrieval(*, question: str, top_k: int) -> dict[str, Any]:
    return {
        "enabled": False,
        "query": question,
        "strategy": "disabled",
        "top_k": max(0, int(top_k)),
        "available_skill_count": None,
        "selected_skill_ids": [],
        "selected_skills": [],
    }


def skill_memory_context(retrieval: dict[str, Any]) -> dict[str, Any] | None:
    skills = list(retrieval.get("selected_skills") or [])
    if not skills:
        return None
    return {
        "source": "evaluation.skill_library",
        "retrieval_strategy": retrieval.get("strategy"),
        "retrieval_query": retrieval.get("query"),
        "skills": skills,
        "usage": (
            "Use these successful traces as planning references only. Adapt slots to the current "
            "question. Current schema and execution results remain authoritative evidence."
        ),
    }


def _question_pattern_score(question: str, pattern: str) -> float:
    normalized_question = _normalize_text(question)
    normalized_pattern = _normalize_text(pattern)
    if not normalized_question or not normalized_pattern:
        return 0.0
    if re.fullmatch(_slot_regex(normalized_pattern), normalized_question):
        return 1.0
    literal_pattern = _normalize_text(_SLOT_PATTERN.sub(" ", normalized_pattern))
    return round(SequenceMatcher(None, literal_pattern, normalized_question).ratio(), 4)


def _slot_regex(pattern: str) -> str:
    parts = _SLOT_PATTERN.split(pattern)
    slots = _SLOT_PATTERN.findall(pattern)
    pieces: list[str] = []
    for index, part in enumerate(parts):
        pieces.append(re.escape(part))
        if index < len(slots):
            pieces.append(".+?")
    return "".join(pieces)


def _prompt_skill(skill: dict[str, Any], score: float) -> dict[str, Any]:
    trace = skill.get("successful_trace") if isinstance(skill.get("successful_trace"), dict) else {}
    dynamic_values = [
        str(item.get("value"))
        for item in trace.get("constraints") or []
        if isinstance(item, dict) and item.get("value") is not None
    ]
    return {
        "skill_id": skill.get("skill_id"),
        "relevance_score": score,
        "question_pattern": skill.get("question_pattern"),
        "recommended_operation": skill.get("operation"),
        "constraints_pattern": copy.deepcopy(skill.get("constraints_pattern") or []),
        "operation_plan_pattern": _redact_dynamic_values(trace.get("operation_plan") or {}, dynamic_values),
        "query_outline": _redact_dynamic_values(trace.get("queries") or [], dynamic_values),
        "tool_sequence": copy.deepcopy(trace.get("tool_sequence") or []),
    }


def _redact_dynamic_values(value: Any, dynamic_values: list[str]) -> Any:
    if isinstance(value, dict):
        return {key: _redact_dynamic_values(item, dynamic_values) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_dynamic_values(item, dynamic_values) for item in value]
    if not isinstance(value, str):
        return value
    redacted = value
    for dynamic_value in sorted(dynamic_values, key=len, reverse=True):
        if dynamic_value:
            redacted = redacted.replace(dynamic_value, "<value>")
    return _UUID_PATTERN.sub("<value>", redacted)


def _normalize_text(value: str) -> str:
    return " ".join(value.strip().lower().split())
