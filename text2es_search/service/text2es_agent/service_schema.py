"""Index, template, and scope catalog context methods."""

from __future__ import annotations

from typing import Any

from service.text2es_agent.constants import _TEMPLATE_SCHEMA_SAMPLE_LIMIT
from service.text2es_agent.validation import _compact_template_mapping


class Text2ESSchemaMixin:
    """Index, template, and scope catalog context methods."""

    def _selected_indices(self, indices: list[str] | None) -> list[str]:
        """Resolve allowed indices for the current request."""
        selected = [item for item in (indices or self.allowed_indices) if item]
        unknown = sorted(set(selected) - set(self.allowed_indices))
        if unknown:
            raise BadRequestError(
                "Requested indices are not allowed",
                details={"indices": unknown, "allowed_indices": self.allowed_indices},
            )
        return selected

    def _schema_context(self, indices: list[str]) -> dict[str, Any]:
        """Collect mapping, template, and scope context for planning."""
        context: dict[str, Any] = {"allowed_indices": indices, "mappings": {}}
        for index in indices:
            try:
                context["mappings"][index] = self.index_repository.get_mapping(index=index)
            except Exception as exc:  # noqa: BLE001
                context["mappings"][index] = {"available": False, "reason": str(exc)}
        context["template_index"] = self._template_schema_context()
        context["scope_catalog"] = self._scope_catalog_context()
        return context

    def _template_schema_context(self) -> dict[str, Any]:
        """Collect compact template-field context for the planner."""
        if self.template_index_repository is None:
            return {"available": False, "reason": "template index repository is not configured"}
        try:
            stats = self.template_index_repository.stats()
            mappings = self.template_index_repository.search_field_mappings()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": str(exc)}

        samples = [_compact_template_mapping(item) for item in mappings[:_TEMPLATE_SCHEMA_SAMPLE_LIMIT]]
        return {
            "available": True,
            "stats": stats,
            "sample_limit": _TEMPLATE_SCHEMA_SAMPLE_LIMIT,
            "sample_count": len(samples),
            "truncated": len(mappings) > len(samples),
            "field_mappings": samples,
            "usage": (
                "Template fields describe business schema paths stored in the template index. "
                "They are not automatically direct Elasticsearch fields. Use Elasticsearch mapping "
                "fields for DSL, and use template field names as planning context for content_text "
                "searches or service-side template field filters when such filters are supported."
            ),
        }

    def _scope_catalog_context(self) -> dict[str, Any]:
        """Collect category, project, subject, and template catalog context."""
        if self.template_repository is None:
            return {"available": False, "reason": "template repository is not configured"}
        try:
            templates = self.template_repository.list_templates()
            category_tree = self.template_repository.category_tree()
            project_context = self.template_repository.project_context()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": str(exc)}

        category_names = category_tree.get("id_name_map") if isinstance(category_tree, dict) else {}
        categories = [
            {"category_id": str(key), "category_name": str(value)}
            for key, value in list((category_names or {}).items())[:_TEMPLATE_SCHEMA_SAMPLE_LIMIT]
        ]
        projects = []
        for project_id, project in list(project_context.projects.items())[:_TEMPLATE_SCHEMA_SAMPLE_LIMIT]:
            if not isinstance(project, dict):
                continue
            projects.append(
                {
                    "project_id": str(project_id),
                    "project_name": project.get("name"),
                    "subject_ids": [
                        str(item.get("id"))
                        for item in project.get("subjects", [])
                        if isinstance(item, dict) and item.get("id")
                    ],
                }
            )
        return {
            "available": True,
            "template_count": len(templates),
            "category_sample": categories,
            "project_sample": projects,
            "usage": (
                "Use categories, projects, subjects, and templates to resolve the L0-L5 target scope "
                "before planning record search, attachment search, downloads, or aggregations."
            ),
        }
