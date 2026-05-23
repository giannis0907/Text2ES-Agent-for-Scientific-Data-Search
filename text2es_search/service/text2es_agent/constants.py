"""Constants, tool definitions, and JSON response schemas for Text2ES planning."""

from __future__ import annotations

from typing import Any



_TEMPLATE_SCHEMA_SAMPLE_LIMIT = 100

_ALLOWED_DSL_TOP_LEVEL_KEYS = {
    "query",
    "aggs",
    "aggregations",
    "size",
    "from",
    "sort",
    "_source",
    "track_total_hits",
}

_FORBIDDEN_DSL_KEYS = {
    "script",
    "script_fields",
    "runtime_mappings",
    "knn",
    "suggest",
    "profile",
    "explain",
}

_MAX_TOOL_CALLS = 20

_MAX_REFLECTION_ROUNDS = 2

_MAX_MEMORY_TURNS = 8

_MAX_PLAN_CANDIDATES = 3

_RESULT_SAMPLE_LIMIT = 5

_AGENT_RESPONSE_MODES = {"compact", "debug"}

_DOWNLOAD_CONFIRMATION_LIMIT = 20

_OPERATION_VALUES = {
    "scope_resolution",
    "template_resolution",
    "field_query",
    "record_search",
    "attachment_search",
    "download",
    "aggregation",
}

_TARGET_LEVEL_VALUES = {
    "L0_corpus",
    "L1_category",
    "L2_project_subject",
    "L3_template",
    "L4_record_meta",
    "L5_file",
}

_AGGREGATION_FIELDS = {
    "template_id": "key_template_id",
    "key_template_id": "key_template_id",
    "project_id": "key_project_id",
    "key_project_id": "key_project_id",
    "subject_id": "key_subject_id",
    "key_subject_id": "key_subject_id",
    "meta_methods": "meta_methods",
    "meta_sources": "meta_sources",
    "attachment_extensions": "attachment_extensions",
    "has_attachments": "has_attachments",
    "key_scope_flag": "key_scope_flag",
}

_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "webp"}

_PLANNING_STRATEGIES = [
    {
        "name": "precision_first",
        "instruction": (
            "Prefer exact filters, keyword fields, and conservative result sizes when the user names "
            "specific templates, identifiers, file types, or project constraints."
        ),
    },
    {
        "name": "recall_first",
        "instruction": (
            "Prefer broader multi_match queries over strict terms when the user intent is exploratory "
            "or when Chinese business field names may only appear in content_text/meta_text."
        ),
    },
    {
        "name": "tool_augmented",
        "instruction": (
            "Prefer a search plan followed by read-only tool_calls when the user asks for full record "
            "details, attachment metadata, or download links."
        ),
    },
]

_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_record",
        "description": "Fetch a full record object by dataset_id / record_id.",
        "args": {"dataset_id": "string or $results.<alias>.hits[0].source.record_id"},
    },
    {
        "name": "get_attachment_info",
        "description": "Fetch attachment metadata plus reference_count by file_id.",
        "args": {"file_id": "string or $results.<alias>.hits[0].source.attachment_ids[0]"},
    },
    {
        "name": "get_attachment_metadata",
        "description": "Fetch raw attachment metadata by file_id.",
        "args": {"file_id": "string or $results.<alias>.hits[0].source.attachment_ids[0]"},
    },
    {
        "name": "build_attachment_download_url",
        "description": "Build a safe API download URL for an attachment stream by file_id.",
        "args": {"file_id": "string or $results.<alias>.hits[0].source.attachment_ids[0]"},
    },
]

_SUPPORTED_TOOL_NAMES = {item["name"] for item in _TOOL_DEFINITIONS}

_SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "answer": {"type": "string"},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": True,
                "properties": {
                    "source": {"type": "string"},
                    "detail": {"type": "string"},
                },
            },
        },
        "confidence": {"type": "string"},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "next_actions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer", "evidence", "confidence", "limitations", "next_actions"],
}

_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": ["search", "aggregate", "multi_index_join", "postprocess"]},
        "queries": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "alias": {"type": "string"},
                    "index": {"type": "string"},
                    "dsl": {"type": "object"},
                    "purpose": {"type": "string"},
                },
                "required": ["alias", "index", "dsl", "purpose"],
            },
        },
        "join": {
            "type": ["object", "null"],
            "additionalProperties": True,
        },
        "operation_plan": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": sorted(_OPERATION_VALUES),
                },
                "target_level": {
                    "type": "string",
                    "enum": sorted(_TARGET_LEVEL_VALUES),
                },
                "scope": {"type": "object", "additionalProperties": True},
                "query": {"type": ["string", "object", "null"], "additionalProperties": True},
                "filters": {"type": "object", "additionalProperties": True},
                "field_filters": {
                    "type": "array",
                    "items": {"type": "object", "additionalProperties": True},
                },
                "attachment_filters": {"type": "object", "additionalProperties": True},
                "download_selection": {"type": "object", "additionalProperties": True},
                "group_by": {
                    "type": ["string", "array", "null"],
                    "items": {"type": "string"},
                },
                "tools": {"type": "array", "items": {"type": "string"}},
                "need_confirmation": {"type": "boolean"},
                "risk": {"type": ["string", "null"]},
                "workflow": {"type": "array", "items": {"type": "string"}},
                "explain": {"type": "string"},
            },
            "required": [
                "operation",
                "target_level",
                "scope",
                "query",
                "filters",
                "field_filters",
                "attachment_filters",
                "download_selection",
                "tools",
                "need_confirmation",
                "risk",
                "workflow",
                "explain",
            ],
        },
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "alias": {"type": "string"},
                    "name": {"type": "string", "enum": sorted(_SUPPORTED_TOOL_NAMES)},
                    "args": {"type": "object", "additionalProperties": True},
                    "purpose": {"type": "string"},
                },
                "required": ["alias", "name", "args", "purpose"],
            },
        },
        "subtasks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "goal": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "expected_output": {"type": "string"},
                },
                "required": ["id", "goal", "depends_on", "expected_output"],
            },
        },
        "constraints": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": [
                            "text",
                            "file_extension",
                            "template_field",
                            "record_id",
                            "template_id",
                            "project_id",
                            "subject_id",
                            "scope_flag",
                            "vis_flag",
                            "meta_method",
                            "meta_source",
                            "has_attachments",
                            "attachment_file_name",
                            "need_download_url",
                            "need_record_detail",
                        ],
                    },
                    "field": {"type": ["string", "null"]},
                    "operator": {"type": ["string", "null"]},
                    "value": {
                        "type": ["string", "number", "boolean", "array", "null"],
                        "items": {"type": ["string", "number", "boolean", "null"]},
                    },
                    "purpose": {"type": "string"},
                },
                "required": ["type", "value", "purpose"],
            },
        },
        "postprocess_python": {"type": ["string", "null"]},
        "answer_format": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "intent",
        "queries",
        "join",
        "operation_plan",
        "postprocess_python",
        "answer_format",
        "assumptions",
        "warnings",
    ],
}

_STRICT_FILTER_FIELDS = {
    "record_id",
    "key_template_id",
    "key_project_id",
    "key_subject_id",
    "key_scope_flag",
    "key_vis_flag",
    "meta_methods",
    "meta_sources",
    "attachment_extensions",
    "has_attachments",
}

_MISSING = object()

_TEXT_SEARCH_FIELDS = [
    "meta_titles^3",
    "meta_abstracts^2",
    "meta_keywords^2",
    "meta_text",
    "content_text",
    "template_title",
]



__all__ = ['_TEMPLATE_SCHEMA_SAMPLE_LIMIT', '_ALLOWED_DSL_TOP_LEVEL_KEYS', '_FORBIDDEN_DSL_KEYS', '_MAX_TOOL_CALLS', '_MAX_REFLECTION_ROUNDS', '_MAX_MEMORY_TURNS', '_MAX_PLAN_CANDIDATES', '_RESULT_SAMPLE_LIMIT', '_AGENT_RESPONSE_MODES', '_DOWNLOAD_CONFIRMATION_LIMIT', '_OPERATION_VALUES', '_TARGET_LEVEL_VALUES', '_AGGREGATION_FIELDS', '_IMAGE_EXTENSIONS', '_PLANNING_STRATEGIES', '_TOOL_DEFINITIONS', '_SUPPORTED_TOOL_NAMES', '_SUMMARY_SCHEMA', '_PLAN_SCHEMA', '_STRICT_FILTER_FIELDS', '_MISSING', '_TEXT_SEARCH_FIELDS']

