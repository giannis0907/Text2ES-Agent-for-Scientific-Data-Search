from __future__ import annotations

from domain.models import MetaObject, RecordKey, RecordObject, TemplateDefinition
from infrastructure.sqlite_db import SqliteDB
from repository.template_index_repository import TemplateIndexRepository


def test_template_index_repository_persists_internal_and_mapping_indexes(tmp_path) -> None:
    db_path = tmp_path / "state.sqlite3"
    repo = TemplateIndexRepository(db=SqliteDB(db_path))
    template = TemplateDefinition(
        template_id=1,
        title="Experiment",
        category_id=100,
        category_name="A",
        fields={
            "title": "Experiment",
            "category": 100,
            "content": {
                "_ord": ["system", "measurements"],
                "system": {"r": True, "t": 1},
                "measurements": {
                    "r": True,
                    "t": 8,
                    "misc": {
                        "_head": ["temperature", "plot"],
                        "temperature": {"r": True, "t": 2, "misc": {"unit": "K"}},
                        "plot": {"t": 4, "misc": {"multi": True}},
                    },
                },
            },
        },
    )

    stats = repo.rebuild([template])
    assert stats == {"template_internal_fields": 4, "field_template_mappings": 4}

    restarted = TemplateIndexRepository(db=SqliteDB(db_path))
    fields = restarted.list_template_fields("1")
    assert [item["field_path"] for item in fields] == [
        "system",
        "measurements",
        "measurements > temperature",
        "measurements > plot",
    ]
    assert fields[2]["field_type"] == 2
    assert fields[2]["unit"] == "K"

    temperature_mappings = restarted.search_field_mappings(field="temperature")
    assert len(temperature_mappings) == 1
    assert temperature_mappings[0]["template_id"] == "1"
    assert temperature_mappings[0]["field_path"] == "measurements > temperature"

    file_mappings = restarted.search_field_mappings(field_type=4, multi=True)
    assert len(file_mappings) == 1
    assert file_mappings[0]["field_path"] == "measurements > plot"

    record = RecordObject(
        key=RecordKey(
            user_id="u1",
            template_id=1,
            project_id="p1",
            subject_id="s1",
            scope_flag="subject",
            vis_flag=1,
        ),
        dataset_id="r-1",
        record_id="r-1",
        metas=[
            MetaObject(
                id="m1",
                title="",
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
                content={"measurements": [{"temperature": 300, "plot": "file-1"}]},
                files=[],
            )
        ],
    )
    restarted.replace_record(record)

    record_ids = restarted.search_record_ids_for_mappings(
        temperature_mappings,
        value=300,
        operator="eq",
    )
    assert record_ids == ["r-1"]
    assert restarted.stats()["template_field_record_records"] == 1
