from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from domain.models import TemplateDefinition
from infrastructure.sqlite_db import SqliteDB


@dataclass
class ProjectSubjectContext:
    projects: dict[str, dict[str, Any]]
    subject_to_project: dict[str, str]


class TemplateRepository:
    USERS_KV_KEY = "users"
    PROJECT_CTX_KV_KEY = "project_context"
    CATEGORY_TREE_KV_KEY = "category_tree"

    def __init__(self, db: SqliteDB | None = None) -> None:
        self._db = db
        self._templates: dict[str, TemplateDefinition] = {}
        self._users: dict[str, dict[str, Any]] = {}
        self._project_context = ProjectSubjectContext(projects={}, subject_to_project={})
        self._category_tree: dict[str, Any] = {}

    def set_templates(self, templates: list[TemplateDefinition]) -> None:
        if self._db:
            self._db.execute("DELETE FROM templates")
            self._db.executemany(
                "INSERT INTO templates(template_id, payload_json) VALUES (?, ?)",
                [
                    (
                        str(item.template_id),
                        json.dumps(item.to_dict(), ensure_ascii=False),
                    )
                    for item in templates
                ],
            )
            return
        self._templates = {str(item.template_id): item for item in templates}

    def get_template(self, template_id: str | int) -> TemplateDefinition | None:
        if self._db:
            row = self._db.fetchone(
                "SELECT payload_json FROM templates WHERE template_id = ?",
                (str(template_id),),
            )
            if not row:
                return None
            return TemplateDefinition.from_dict(json.loads(row["payload_json"]))
        return self._templates.get(str(template_id))

    def list_templates(self) -> list[TemplateDefinition]:
        if self._db:
            rows = self._db.fetchall("SELECT payload_json FROM templates ORDER BY template_id")
            return [TemplateDefinition.from_dict(json.loads(row["payload_json"])) for row in rows]
        return list(self._templates.values())

    def set_users(self, users: dict[str, dict[str, Any]]) -> None:
        if self._db:
            self._set_kv(self.USERS_KV_KEY, users)
            return
        self._users = users

    def users(self) -> dict[str, dict[str, Any]]:
        if self._db:
            payload = self._get_kv(self.USERS_KV_KEY)
            return payload if isinstance(payload, dict) else {}
        return self._users

    def set_project_context(self, context: ProjectSubjectContext) -> None:
        if self._db:
            self._set_kv(
                self.PROJECT_CTX_KV_KEY,
                {
                    "projects": context.projects,
                    "subject_to_project": context.subject_to_project,
                },
            )
            return
        self._project_context = context

    def project_context(self) -> ProjectSubjectContext:
        if self._db:
            payload = self._get_kv(self.PROJECT_CTX_KV_KEY)
            if isinstance(payload, dict):
                projects = payload.get("projects")
                subject_to_project = payload.get("subject_to_project")
                if isinstance(projects, dict) and isinstance(subject_to_project, dict):
                    return ProjectSubjectContext(
                        projects=projects,
                        subject_to_project={
                            str(key): str(value) for key, value in subject_to_project.items()
                        },
                    )
            return ProjectSubjectContext(projects={}, subject_to_project={})
        return self._project_context

    def set_category_tree(self, category_tree: dict[str, Any]) -> None:
        if self._db:
            self._set_kv(self.CATEGORY_TREE_KV_KEY, category_tree)
            return
        self._category_tree = category_tree

    def category_tree(self) -> dict[str, Any]:
        if self._db:
            payload = self._get_kv(self.CATEGORY_TREE_KV_KEY)
            return payload if isinstance(payload, dict) else {}
        return self._category_tree

    def _set_kv(self, key: str, payload: Any) -> None:
        assert self._db is not None
        self._db.execute(
            """
            INSERT INTO app_state_kv(key, payload_json)
            VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET payload_json = excluded.payload_json
            """,
            (key, json.dumps(payload, ensure_ascii=False)),
        )

    def _get_kv(self, key: str) -> Any:
        assert self._db is not None
        row = self._db.fetchone(
            "SELECT payload_json FROM app_state_kv WHERE key = ?",
            (key,),
        )
        if not row:
            return None
        return json.loads(row["payload_json"])
