from __future__ import annotations

from pathlib import Path

from domain.models import MetaObject, RecordKey, RecordObject, TemplateDefinition
from infrastructure.object_storage.local_fs import LocalFSAdapter
from repository.index_repository import InMemoryIndexRepository
from repository.object_repository import RecordObjectRepository
from repository.template_index_repository import TemplateIndexRepository
from service.search_service import SearchService


def test_records_search_uses_field_template_index_and_backsource_filter(tmp_path: Path) -> None:
    template_index = TemplateIndexRepository()
    template_index.rebuild(
        [
            _template(1, "Experiment", {"temperature": {"r": True, "t": 2, "misc": {"unit": "K"}}}),
            _template(2, "Sample", {"sample_name": {"r": True, "t": 1}}),
        ]
    )
    index_repo = InMemoryIndexRepository()
    record_repo = RecordObjectRepository(LocalFSAdapter(tmp_path / "objects"))
    records = [
        _record("r-300", 1, {"temperature": 300}),
        _record("r-500", 1, {"temperature": 500}),
        _record("r-sample", 2, {"sample_name": "temperature 500"}),
    ]
    docs = []
    for record in records:
        object_key = record_repo.save(record)
        template_index.replace_record(record)
        docs.append(_index_doc(record, object_key))
    index_repo.bulk_index(docs)

    service = SearchService(index_repo, template_index, record_repo)
    template_filtered = service.search_records(
        query_text=None,
        filters={"field_filters": [{"field": "temperature"}]},
        size=10,
        offset=0,
    )
    assert template_filtered["total"] == 2
    assert {item["record_id"] for item in template_filtered["items"]} == {"r-300", "r-500"}
    assert template_filtered["query_plan"]["matched_template_ids"] == ["1"]

    value_filtered = service.search_records(
        query_text=None,
        filters={"field_filters": [{"field": "temperature", "value": 500, "operator": "eq"}]},
        size=10,
        offset=0,
    )
    assert value_filtered["total"] == 1
    assert value_filtered["items"][0]["record_id"] == "r-500"
    assert value_filtered["query_plan"]["matched_record_ids"] == ["r-500"]
    assert value_filtered["query_plan"]["record_backsource_filter_applied"] is False


def _template(template_id: int, title: str, content: dict) -> TemplateDefinition:
    return TemplateDefinition(
        template_id=template_id,
        title=title,
        category_id=100,
        category_name="A",
        fields={
            "title": title,
            "category": 100,
            "content": {
                "_ord": list(content.keys()),
                **content,
            },
        },
    )


def _record(dataset_id: str, template_id: int, content: dict) -> RecordObject:
    return RecordObject(
        key=RecordKey(
            user_id="u1",
            template_id=template_id,
            project_id="p1",
            subject_id="s1",
            scope_flag="subject",
            vis_flag=1,
        ),
        dataset_id=dataset_id,
        record_id=dataset_id,
        metas=[
            MetaObject(
                id="m1",
                title=dataset_id,
                doi=None,
                abstract="",
                keywords=[],
                purpose="",
                reference="",
                contributor="u1",
                source="",
                method="",
                reviewer=None,
                institution="",
                review_time=None,
                public_date=None,
                content=content,
                files=[],
            )
        ],
    )


def _index_doc(record: RecordObject, object_key: str) -> dict:
    return {
        "record_id": record.record_id or record.dataset_id,
        "record_object_key": object_key,
        "attachment_ids": [],
        "user_id": record.key.user_id,
        "template_id": str(record.key.template_id),
        "project_id": record.key.project_id,
        "subject_id": record.key.subject_id,
        "key_user_id": record.key.user_id,
        "key_template_id": str(record.key.template_id),
        "key_project_id": record.key.project_id,
        "key_subject_id": record.key.subject_id,
        "key_scope_flag": record.key.scope_flag,
        "key_vis_flag": record.key.vis_flag,
        "template_title": "",
        "meta_titles": [record.dataset_id],
        "meta_abstracts": [],
        "meta_keywords": [],
        "meta_text": record.dataset_id,
        "content_text": str(record.metas[0].content),
        "attachment_summary": {},
    }
