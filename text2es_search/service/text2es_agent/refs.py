"""Reference resolution for planned tool-call arguments."""

from __future__ import annotations

from typing import Any

from domain.errors import BadRequestError

from service.text2es_agent.constants import _MISSING
from service.text2es_agent.observation import _result_total


def _results_for_refs(raw_results: dict[str, Any]) -> dict[str, Any]:
    """Normalize raw search results into a tool-reference context."""
    normalized: dict[str, Any] = {}
    for alias, result in raw_results.items():
        hits = []
        for hit in ((result.get("hits") or {}).get("hits") or []):
            if not isinstance(hit, dict):
                continue
            hits.append(
                {
                    "id": hit.get("_id"),
                    "score": hit.get("_score"),
                    "source": hit.get("_source", {}),
                    "_source": hit.get("_source", {}),
                }
            )
        normalized[alias] = {
            "total": _result_total(result),
            "hits": hits,
            "aggregations": result.get("aggregations") or result.get("aggs") or {},
        }
    return normalized


def _resolve_refs(value: Any, ref_context: dict[str, Any]) -> Any:
    """Resolve string references inside planned tool-call arguments."""
    if isinstance(value, dict):
        return {key: _resolve_refs(item, ref_context) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_refs(item, ref_context) for item in value]
    if isinstance(value, str) and value.startswith("$"):
        resolved = _value_at_ref(ref_context, value[1:])
        if resolved is _MISSING:
            raise BadRequestError(f"Unresolved result reference: {value}")
        return resolved
    return value


def _value_at_ref(context: Any, path: str) -> Any:
    """Read a nested value from a result reference path."""
    value = context
    for token in _parse_ref_path(path):
        if isinstance(token, int):
            if not isinstance(value, list) or token < 0 or token >= len(value):
                return _MISSING
            value = value[token]
            continue
        if not isinstance(value, dict) or token not in value:
            return _MISSING
        value = value[token]
    return value


def _parse_ref_path(path: str) -> list[str | int]:
    """Parse dotted and indexed reference paths into tokens."""
    tokens: list[str | int] = []
    for part in path.split("."):
        remainder = part
        while remainder:
            if "[" not in remainder:
                tokens.append(remainder)
                break
            before, _, after = remainder.partition("[")
            if before:
                tokens.append(before)
            index_text, _, tail = after.partition("]")
            try:
                tokens.append(int(index_text))
            except ValueError:
                tokens.append(index_text)
            remainder = tail
    return [token for token in tokens if token != ""]


def _required_string_arg(args: dict[str, Any], key: str, *, fallback_key: str | None = None) -> str:
    """Read and validate a required string tool argument."""
    value = args.get(key)
    if value is None and fallback_key is not None:
        value = args.get(fallback_key)
    if value is None or str(value).strip() == "":
        raise BadRequestError(f"Tool argument `{key}` is required")
    return str(value)



__all__ = ['_results_for_refs', '_resolve_refs', '_value_at_ref', '_parse_ref_path', '_required_string_arg']

