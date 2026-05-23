from __future__ import annotations

from domain.errors import NotFoundError
from repository.template_index_repository import TemplateIndexRepository
from repository.template_repository import TemplateRepository


class TemplateService:
    def __init__(
        self,
        template_repository: TemplateRepository,
        template_index_repository: TemplateIndexRepository | None = None,
    ) -> None:
        self.template_repository = template_repository
        self.template_index_repository = template_index_repository

    def list_templates(self, *, keyword: str | None = None) -> list[dict]:
        templates = self.template_repository.list_templates()
        if keyword:
            lowered = keyword.lower()
            templates = [
                item for item in templates if lowered in item.title.lower()
            ]
        return [item.to_dict() for item in templates]

    def get_template(self, template_id: str | int) -> dict:
        template = self.template_repository.get_template(template_id)
        if not template:
            raise NotFoundError(
                f"Template {template_id} not found",
                details={"template_id": template_id},
            )
        return template.to_dict()

    def list_template_fields(self, template_id: str | int) -> list[dict]:
        template = self.template_repository.get_template(template_id)
        if not template:
            raise NotFoundError(
                f"Template {template_id} not found",
                details={"template_id": template_id},
            )
        if not self.template_index_repository:
            return []
        return self.template_index_repository.list_template_fields(template_id)

    def search_field_template_mappings(
        self,
        *,
        field: str | None = None,
        field_type: int | None = None,
        template_id: str | int | None = None,
        required: bool | None = None,
        multi: bool | None = None,
        contains: bool = False,
    ) -> list[dict]:
        if not self.template_index_repository:
            return []
        return self.template_index_repository.search_field_mappings(
            field=field,
            field_type=field_type,
            template_id=template_id,
            required=required,
            multi=multi,
            contains=contains,
        )

    def template_index_stats(self) -> dict:
        if not self.template_index_repository:
            return {
                "templates_indexed": 0,
                "template_internal_fields": 0,
                "field_template_mappings": 0,
                "template_field_record_rows": 0,
                "template_field_record_records": 0,
            }
        return self.template_index_repository.stats()

    def search_field_record_ids(
        self,
        *,
        field: str | None = None,
        field_path: str | None = None,
        field_type: int | None = None,
        template_id: str | int | None = None,
        required: bool | None = None,
        multi: bool | None = None,
        contains: bool = False,
        value: str | None = None,
        operator: str = "contains",
    ) -> list[str]:
        if not self.template_index_repository:
            return []
        mappings = self.template_index_repository.search_field_mappings(
            field=field,
            field_type=field_type,
            template_id=template_id,
            required=required,
            multi=multi,
            contains=contains,
        )
        if field_path:
            mappings = [
                item
                for item in mappings
                if item.get("field_path") == field_path
                or item.get("field_path", "").endswith(f" > {field_path}")
            ]
        if value is None:
            return self.template_index_repository.search_record_ids_for_mappings(mappings)
        return self.template_index_repository.search_record_ids_for_mappings(
            mappings,
            value=value,
            operator=operator,
        )
