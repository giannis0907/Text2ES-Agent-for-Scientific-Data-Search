from __future__ import annotations

from base64 import b64encode
from pathlib import Path

import pytest

from domain.errors import NotFoundError
from domain.models import MetaObject, RecordKey, RecordObject
from infrastructure.object_storage.local_fs import LocalFSAdapter
from repository.attachment_metadata_repository import (
    AttachmentDataRepository,
    AttachmentMetadataRepository,
)
from repository.attachment_repository import AttachmentRepository
from repository.index_repository import InMemoryIndexRepository
from repository.object_repository import RecordObjectRepository
from repository.template_repository import TemplateRepository
from service.attachment_service import AttachmentService


def _build_service(tmp_path: Path) -> tuple[AttachmentService, RecordObjectRepository]:
    storage = LocalFSAdapter(tmp_path / "objects")
    record_repo = RecordObjectRepository(storage)
    attachment_repo = AttachmentRepository()
    metadata_repo = AttachmentMetadataRepository(storage)
    data_repo = AttachmentDataRepository(storage)
    index_repo = InMemoryIndexRepository()
    template_repo = TemplateRepository()
    service = AttachmentService(
        attachment_repository=attachment_repo,
        attachment_metadata_repository=metadata_repo,
        attachment_data_repository=data_repo,
        record_repository=record_repo,
        index_repository=index_repo,
        template_repository=template_repo,
    )
    record = RecordObject(
        key=RecordKey(
            user_id="u1",
            template_id=1,
            project_id="p1",
            subject_id="s1",
            scope_flag="subject",
            vis_flag=1,
        ),
        dataset_id="d-ops",
        metas=[
            MetaObject(
                id="m1",
                title="ops",
                doi=None,
                abstract="",
                keywords=[],
                purpose="",
                reference="",
                contributor="u1",
                source="",
                method="",
                reviewer="u1",
                institution="",
                review_time=None,
                public_date=None,
                content={},
                files=[],
            )
        ],
        record_id="d-ops",
    )
    record_repo.save(record)
    return service, record_repo


def test_multi_object_attachment_create_replace_delete(tmp_path: Path) -> None:
    service, record_repo = _build_service(tmp_path)
    file_id = "30a43f93-90f2-4ae8-8df8-e7ea0b18c5d3"

    created = service.create_attachment(
        dataset_id="d-ops",
        meta_id="m1",
        file_id=file_id,
        filename="created.txt",
        content_base64=b64encode(b"created").decode("ascii"),
        is_image=False,
    )
    assert created["operation"] == "created"
    stream, filename, _ = service.get_attachment_stream(file_id)
    with stream:
        assert filename == "created.txt"
        assert stream.read() == b"created"
    availability = service.check_download_availability([file_id])
    assert availability["available"][0]["file_id"] == file_id
    assert service.build_attachment_download_url(file_id)["download_url"].endswith(f"/{file_id}/stream")

    replaced = service.replace_attachment_content(
        file_id=file_id,
        content_base64=b64encode(b"replaced").decode("ascii"),
    )
    assert replaced["operation"] == "replaced"
    stream, _, _ = service.get_attachment_stream(file_id)
    with stream:
        assert stream.read() == b"replaced"

    deleted = service.delete_attachment_content(file_id)
    assert deleted["operation"] == "deleted"
    metadata = service.get_attachment_metadata(file_id)
    assert metadata["dangling"] is True
    assert metadata["object_key"] is None
    availability = service.check_download_availability([file_id])
    assert availability["available"] == []
    assert availability["unavailable"][0]["reason"] == "dangling_attachment"
    with pytest.raises(NotFoundError):
        service.get_attachment_stream(file_id)

    record = record_repo.get("d-ops").to_dict()
    attachment = record["metas"][0]["files"][0]
    assert attachment["dangling"] is True
    assert file_id in record["attachment_ids"]
