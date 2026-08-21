from dataclasses import dataclass
from uuid import uuid4

import pytest

from core.config import Settings
from indexing.qdrant_index import QdrantIndex, build_payload
from repositories.database import SourceType


class Client:
    pass


class DeleteClient(Client):
    def __init__(self) -> None:
        self.deleted: list[dict[str, object]] = []

    def delete(self, **kwargs: object) -> None:
        self.deleted.append(kwargs)


@pytest.mark.asyncio
async def test_initialization_and_validation_delegate_to_distinct_lifecycle_modes() -> None:
    index = QdrantIndex(Settings(), client=Client())
    events: list[str] = []

    async def initialize_alias() -> None:
        events.append("initialize_alias")

    async def validate_runtime_alias() -> None:
        events.append("validate_runtime_alias")

    index.lifecycle.initialize_alias = initialize_alias
    index.lifecycle.validate_runtime_alias = validate_runtime_alias

    await index.initialize_collection()
    await index.validate_collection()

    assert events == ["initialize_alias", "validate_runtime_alias"]


@pytest.mark.asyncio
async def test_document_deletion_is_tenant_scoped_and_waits_for_qdrant() -> None:
    client = DeleteClient()
    tenant_id, document_id = uuid4(), uuid4()
    await QdrantIndex(Settings(), client=client).delete_points_by_document(
        tenant_id=tenant_id, document_id=document_id
    )
    request = client.deleted[0]
    assert request["wait"] is True
    conditions = request["points_selector"].must
    assert [(condition.key, condition.match.value) for condition in conditions] == [
        ("tenant_id", str(tenant_id)),
        ("document_id", str(document_id)),
    ]


@dataclass
class Document:
    tenant_id: object = uuid4()
    knowledge_base_id: object = uuid4()
    id: object = uuid4()
    version: int = 1
    source_type: SourceType = SourceType.UPLOAD
    mime_type: str = "text/plain"
    object_key: str = "must-not-appear"
    security_level: int = 2


@dataclass
class Chunk:
    id: object = uuid4()
    ordinal: int = 0
    content: str = "safe searchable content"
    content_hash: str = "a" * 64
    title: str | None = "Heading"
    section_path: list[str] | None = None
    page_number: int | None = None
    metadata_json: dict[str, object] | None = None

    def __post_init__(self) -> None:
        if self.metadata_json is None:
            self.metadata_json = {
                "embedding_model": "BAAI/bge-m3",
                "embedding_model_version": "bge-m3-v1",
            }


def test_payload_is_filter_complete_and_contains_no_storage_or_secret_fields() -> None:
    payload = build_payload(document=Document(), chunk=Chunk())
    assert {"tenant_id", "knowledge_base_id", "document_id", "chunk_id"} <= payload.keys()
    assert payload["document_status"] == "ready"
    assert payload["security_level"] == 2
    assert payload["embedding_model_version"] == "bge-m3-v1"
    encoded = str(payload).lower()
    assert "object_key" not in payload and "must-not-appear" not in encoded
    assert "jwt" not in payload and "cookie" not in payload and "minio" not in payload


def test_payload_allows_rebuild_to_override_stale_embedding_metadata() -> None:
    payload = build_payload(
        document=Document(),
        chunk=Chunk(),
        embedding_model_name="BAAI/bge-m3-v2",
        embedding_model_version="bge-m3-v2",
    )

    assert payload["embedding_model"] == "BAAI/bge-m3-v2"
    assert payload["embedding_model_version"] == "bge-m3-v2"
