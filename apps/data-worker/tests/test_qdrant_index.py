from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import pytest
from qdrant_client.models import Distance, VectorParams

from core.config import Settings
from core.errors import ProcessingError
from indexing.qdrant_index import QdrantIndex, build_payload
from repositories.database import SourceType


class Client:
    def __init__(self, exists: bool, params: object | None = None) -> None:
        self.exists = exists
        self.params = params
        self.created: list[dict[str, object]] = []
        self.aliases: list[object] = []

    def collection_exists(self, _: str) -> bool:
        return self.exists

    def create_collection(self, **kwargs: object) -> None:
        self.created.append(kwargs)

    def get_collection(self, _: str) -> object:
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=self.params)))

    def get_aliases(self) -> object:
        return SimpleNamespace(aliases=self.aliases)


class DeleteClient(Client):
    def __init__(self) -> None:
        super().__init__(True)
        self.deleted: list[dict[str, object]] = []

    def delete(self, **kwargs: object) -> None:
        self.deleted.append(kwargs)


@pytest.mark.asyncio
async def test_missing_collection_is_created_as_dense_cosine_1024() -> None:
    client = Client(False)
    await QdrantIndex(Settings(), client=client).ensure_collection()
    params = client.created[0]["vectors_config"]
    assert isinstance(params, VectorParams)
    assert params.size == 1024 and params.distance == Distance.COSINE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        VectorParams(size=384, distance=Distance.COSINE),
        VectorParams(size=1024, distance=Distance.DOT),
    ],
)
async def test_incompatible_collection_refuses_startup(params: VectorParams) -> None:
    with pytest.raises(ProcessingError, match="1024-dimensional cosine"):
        await QdrantIndex(Settings(), client=Client(True, params)).ensure_collection()


@pytest.mark.asyncio
async def test_alias_resolves_to_physical_collection() -> None:
    client = Client(True, VectorParams(size=1024, distance=Distance.COSINE))
    client.aliases = [
        SimpleNamespace(
            alias_name="knowledgeos-bge-m3-current",
            collection_name="knowledgeos-bge-m3-v1",
        )
    ]
    index = QdrantIndex(
        Settings(qdrant_collection_name="knowledgeos-bge-m3-current"), client=client
    )
    await (
        index.ensure_collection()
    )  # resolves canonical Alias to physical collection and validates it


@pytest.mark.asyncio
async def test_alias_to_missing_collection_is_rejected() -> None:
    client = Client(False)
    client.aliases = [
        SimpleNamespace(
            alias_name="knowledgeos-bge-m3-current",
            collection_name="knowledgeos-bge-m3-v1",
        )
    ]
    index = QdrantIndex(
        Settings(qdrant_collection_name="knowledgeos-bge-m3-current"), client=client
    )
    with pytest.raises(ProcessingError, match="points to missing"):
        await index.ensure_collection()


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
