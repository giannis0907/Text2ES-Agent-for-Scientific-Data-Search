"""Small normalization helpers shared across planner, DSL, and attachment code."""

from __future__ import annotations

import json
from typing import Any


def _dedupe_strings(values: list[str]) -> list[str]:
    """Deduplicate strings while preserving their original order."""
    deduped: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value not in seen:
            deduped.append(value)
            seen.add(value)
    return deduped


def _dedupe_dicts(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate dictionaries by serialized content while preserving order."""
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for value in values:
        marker = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        if marker in seen:
            continue
        deduped.append(value)
        seen.add(marker)
    return deduped


def _normalize_extension(value: Any) -> str:
    """Normalize a file extension for attachment filtering."""
    return str(value).strip().lower().lstrip(".")


def _as_list(value: Any) -> list[Any]:
    """Return a value as a list without splitting strings."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]



__all__ = ['_dedupe_strings', '_dedupe_dicts', '_normalize_extension', '_as_list']

