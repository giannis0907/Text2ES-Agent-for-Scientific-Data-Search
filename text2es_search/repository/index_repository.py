from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any

from domain.errors import ExternalServiceError

try:
    from elasticsearch import Elasticsearch
    from elasticsearch.helpers import bulk
except Exception:  # noqa: BLE001
    Elasticsearch = None  # type: ignore[assignment]
    bulk = None  # type: ignore[assignment]


class IndexRepository(ABC):
    @abstractmethod
    def ensure_index(self, *, recreate: bool = False) -> None:
        raise NotImplementedError

    @abstractmethod
    def bulk_index(self, docs: list[dict[str, Any]]) -> int:
        raise NotImplementedError

    @abstractmethod
    def search(
        self,
        *,
        query_text: str | None,
        filters: dict[str, Any] | None = None,
        size: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def search_dsl(self, *, index: str, dsl: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_mapping(self, *, index: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def health(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def clear(self) -> dict[str, Any]:
        raise NotImplementedError


class InMemoryIndexRepository(IndexRepository):
    def __init__(self) -> None:
        self._docs_by_id: dict[str, dict[str, Any]] = {}

    def ensure_index(self, *, recreate: bool = False) -> None:
        if recreate:
            self._docs_by_id.clear()

    def bulk_index(self, docs: list[dict[str, Any]]) -> int:
        for doc in docs:
            record_id = str(doc["record_id"])
            self._docs_by_id[record_id] = doc
        return len(docs)

    def search(
        self,
        *,
        query_text: str | None,
        filters: dict[str, Any] | None = None,
        size: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        filtered = list(self._docs_by_id.values())
        filters = filters or {}
        for key, value in filters.items():
            filtered = [doc for doc in filtered if _matches_filter(doc.get(key), value)]

        if query_text:
            lowered = query_text.lower()
            filtered = [
                doc
                for doc in filtered
                if lowered in json.dumps(doc, ensure_ascii=False).lower()
            ]

        total = len(filtered)
        page = filtered[offset : offset + size]
        hits = [
            {
                "_id": item["record_id"],
                "_score": 1.0,
                "_source": item,
            }
            for item in page
        ]
        return {"total": total, "hits": hits}

    def health(self) -> dict[str, Any]:
        return {"status": "ok", "backend": "in-memory", "doc_count": len(self._docs_by_id)}

    def search_dsl(self, *, index: str, dsl: dict[str, Any]) -> dict[str, Any]:
        docs = [
            doc
            for doc in self._docs_by_id.values()
            if _matches_dsl_query(doc, dsl.get("query") or {"match_all": {}})
        ]
        offset = max(0, int(dsl.get("from") or 0))
        size = max(0, int(dsl.get("size") if dsl.get("size") is not None else 10))
        page = docs[offset : offset + size]
        hits = [
            {
                "_id": item["record_id"],
                "_score": 1.0,
                "_source": item,
            }
            for item in page
        ]
        return {
            "hits": {"total": {"value": len(docs)}, "hits": hits},
            "aggregations": _compute_aggs(docs, dsl.get("aggs") or dsl.get("aggregations") or {}),
        }

    def get_mapping(self, *, index: str) -> dict[str, Any]:
        properties: dict[str, dict[str, str]] = {}
        for doc in self._docs_by_id.values():
            for key, value in doc.items():
                properties.setdefault(key, {"type": _infer_mapping_type(value)})
        return {index: {"mappings": {"properties": properties}}}

    def clear(self) -> dict[str, Any]:
        deleted = len(self._docs_by_id)
        self._docs_by_id.clear()
        return {"backend": "in-memory", "deleted_docs": deleted}


class ElasticsearchIndexRepository(IndexRepository):
    def __init__(
        self,
        *,
        es_url: str,
        index_name: str,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        if Elasticsearch is None:
            raise ExternalServiceError("elasticsearch package is not installed")
        self.index_name = index_name
        auth = (username, password) if username and password else None
        self.client = Elasticsearch(es_url, basic_auth=auth)

    def ensure_index(self, *, recreate: bool = False) -> None:
        try:
            exists = self.client.indices.exists(index=self.index_name)
            if recreate and exists:
                self.client.indices.delete(index=self.index_name)
                exists = False
            if not exists:
                self.client.indices.create(
                    index=self.index_name,
                    mappings={
                        "properties": {
                            "record_id": {"type": "keyword"},
                            "record_object_key": {"type": "keyword"},
                            "attachment_ids": {"type": "keyword"},
                            "user_id": {"type": "keyword"},
                            "template_id": {"type": "keyword"},
                            "project_id": {"type": "keyword"},
                            "subject_id": {"type": "keyword"},
                            "key_user_id": {"type": "keyword"},
                            "key_template_id": {"type": "keyword"},
                            "key_project_id": {"type": "keyword"},
                            "key_subject_id": {"type": "keyword"},
                            "key_scope_flag": {"type": "keyword"},
                            "key_vis_flag": {"type": "integer"},
                            "template_title": {"type": "text"},
                            "meta_titles": {"type": "text"},
                            "meta_abstracts": {"type": "text"},
                            "meta_keywords": {"type": "text"},
                            "meta_methods": {"type": "keyword"},
                            "meta_sources": {"type": "keyword"},
                            "meta_contributors": {"type": "keyword"},
                            "meta_reviewers": {"type": "keyword"},
                            "meta_text": {"type": "text"},
                            "content_text": {"type": "text"},
                            "attachment_file_names": {"type": "keyword"},
                            "attachment_extensions": {"type": "keyword"},
                            "has_attachments": {"type": "boolean"},
                            "attachment_summary": {"type": "object", "enabled": True},
                        }
                    },
                )
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to ensure Elasticsearch index",
                details={"index_name": self.index_name, "reason": str(exc)},
            ) from exc

    def bulk_index(self, docs: list[dict[str, Any]]) -> int:
        if not docs:
            return 0
        try:
            if bulk is None:
                raise RuntimeError("elasticsearch.helpers.bulk unavailable")
            actions = [
                {
                    "_index": self.index_name,
                    "_id": str(doc["record_id"]),
                    "_source": doc,
                }
                for doc in docs
            ]
            success, _ = bulk(self.client, actions)
            self.client.indices.refresh(index=self.index_name)
            return int(success)
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to bulk index documents",
                details={"index_name": self.index_name, "reason": str(exc)},
            ) from exc

    def search(
        self,
        *,
        query_text: str | None,
        filters: dict[str, Any] | None = None,
        size: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        filters = filters or {}
        must: list[dict[str, Any]] = []
        filter_queries: list[dict[str, Any]] = []

        if query_text:
            must.append(
                {
                    "multi_match": {
                        "query": query_text,
                        "fields": [
                            "meta_titles^3",
                            "meta_abstracts^2",
                            "meta_keywords^2",
                            "meta_text",
                            "content_text",
                            "template_title",
                        ],
                    }
                }
            )
        else:
            must.append({"match_all": {}})

        for key, value in filters.items():
            if isinstance(value, (list, tuple, set)):
                filter_queries.append({"terms": {key: [item for item in value]}})
            else:
                filter_queries.append({"term": {key: value}})

        query_body = {
            "query": {
                "bool": {
                    "must": must,
                    "filter": filter_queries,
                }
            },
            "from": offset,
            "size": size,
        }
        try:
            result = self.client.search(index=self.index_name, body=query_body)
            total = result["hits"]["total"]["value"]
            hits = result["hits"]["hits"]
            return {"total": total, "hits": hits}
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to search Elasticsearch",
                details={"reason": str(exc), "index_name": self.index_name},
            ) from exc

    def health(self) -> dict[str, Any]:
        try:
            ping = self.client.ping()
            count = 0
            index_exists = False
            if ping:
                index_exists = bool(self.client.indices.exists(index=self.index_name))
                count = self.client.count(index=self.index_name)["count"] if index_exists else 0
            return {
                "status": "ok" if ping else "down",
                "backend": "elasticsearch",
                "index_name": self.index_name,
                "index_exists": index_exists,
                "doc_count": count,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "down",
                "backend": "elasticsearch",
                "index_name": self.index_name,
                "reason": str(exc),
            }

    def search_dsl(self, *, index: str, dsl: dict[str, Any]) -> dict[str, Any]:
        try:
            return _to_plain_jsonable(self.client.search(index=index, body=dsl))
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to search Elasticsearch with DSL",
                details={"reason": str(exc), "index_name": index},
            ) from exc

    def get_mapping(self, *, index: str) -> dict[str, Any]:
        try:
            return _to_plain_jsonable(self.client.indices.get_mapping(index=index))
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to get Elasticsearch mapping",
                details={"reason": str(exc), "index_name": index},
            ) from exc

    def clear(self) -> dict[str, Any]:
        try:
            exists = bool(self.client.indices.exists(index=self.index_name))
            if exists:
                self.client.indices.delete(index=self.index_name)
            return {
                "backend": "elasticsearch",
                "index_name": self.index_name,
                "deleted_index": exists,
            }
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to clear Elasticsearch index",
                details={"index_name": self.index_name, "reason": str(exc)},
            ) from exc


def _matches_filter(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (list, tuple, set)):
        return any(_matches_filter(actual, item) for item in expected)
    if isinstance(actual, list):
        return any(str(item) == str(expected) for item in actual)
    return str(actual) == str(expected)


def _matches_dsl_query(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    if not query or "match_all" in query:
        return True
    if "term" in query:
        field, expected = next(iter(query["term"].items()))
        if isinstance(expected, dict):
            expected = expected.get("value")
        return _matches_filter(_value_at_field(doc, field), expected)
    if "terms" in query:
        field, expected_values = next(iter(query["terms"].items()))
        return _matches_filter(_value_at_field(doc, field), expected_values)
    if "match" in query:
        field, expected = next(iter(query["match"].items()))
        value = _value_at_field(doc, field)
        return str(expected).lower() in json.dumps(value, ensure_ascii=False).lower()
    if "multi_match" in query:
        spec = query["multi_match"]
        expected = str(spec.get("query") or "").lower()
        fields = [str(field).split("^", 1)[0] for field in spec.get("fields", [])]
        haystack = " ".join(
            json.dumps(_value_at_field(doc, field), ensure_ascii=False).lower()
            for field in fields
        )
        return expected in haystack
    if "bool" in query:
        bool_query = query["bool"]
        for clause in _as_list(bool_query.get("must")):
            if not _matches_dsl_query(doc, clause):
                return False
        for clause in _as_list(bool_query.get("filter")):
            if not _matches_dsl_query(doc, clause):
                return False
        for clause in _as_list(bool_query.get("must_not")):
            if _matches_dsl_query(doc, clause):
                return False
        should = _as_list(bool_query.get("should"))
        if should and not any(_matches_dsl_query(doc, clause) for clause in should):
            return False
        return True
    return False


def _compute_aggs(docs: list[dict[str, Any]], aggs: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, spec in aggs.items():
        if not isinstance(spec, dict):
            continue
        if "terms" in spec:
            field = spec["terms"].get("field")
            size = int(spec["terms"].get("size") or 10)
            counts: dict[str, int] = {}
            for doc in docs:
                for value in _as_list(_value_at_field(doc, field)):
                    counts[str(value)] = counts.get(str(value), 0) + 1
            buckets = [
                {"key": key, "doc_count": count}
                for key, count in sorted(counts.items(), key=lambda item: item[1], reverse=True)[:size]
            ]
            result[name] = {"buckets": buckets}
            continue
        for metric in ("avg", "min", "max", "sum", "value_count", "count"):
            if metric not in spec:
                continue
            field = spec[metric].get("field")
            values = [
                value
                for doc in docs
                for value in _as_list(_value_at_field(doc, field))
                if value is not None
            ]
            numeric_values = [_optional_float(value) for value in values]
            numeric_values = [value for value in numeric_values if value is not None]
            if metric in {"value_count", "count"}:
                result[name] = {"value": len(values)}
            elif metric == "avg":
                result[name] = {"value": sum(numeric_values) / len(numeric_values) if numeric_values else None}
            elif metric == "min":
                result[name] = {"value": min(numeric_values) if numeric_values else None}
            elif metric == "max":
                result[name] = {"value": max(numeric_values) if numeric_values else None}
            elif metric == "sum":
                result[name] = {"value": sum(numeric_values) if numeric_values else None}
            break
    return result


def _value_at_field(doc: dict[str, Any], field: str | None) -> Any:
    if not field:
        return None
    value: Any = doc
    for segment in str(field).split("."):
        if isinstance(value, dict):
            value = value.get(segment)
        else:
            return None
    return value


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _optional_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _infer_mapping_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, list) and value:
        return _infer_mapping_type(value[0])
    if isinstance(value, dict):
        return "object"
    return "keyword"


def _to_plain_jsonable(value: Any) -> Any:
    body = getattr(value, "body", None)
    if body is not None:
        return _to_plain_jsonable(body)
    if isinstance(value, dict):
        return {str(key): _to_plain_jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_plain_jsonable(item) for item in value]
    if isinstance(value, tuple):
        return [_to_plain_jsonable(item) for item in value]
    return value
