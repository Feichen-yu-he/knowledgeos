from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

import pytest
from qdrant_client.models import (
    CreateAliasOperation,
    DeleteAliasOperation,
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from core.config import Settings
from core.errors import ProcessingError
from rebuild_collection import build_switch_operations, rebuild_collection, switch_alias
from repositories.database import SourceType


def test_switch_operations_delete_then_create_target() -> None:
    ops = build_switch_operations("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v2")
    assert isinstance(ops[0], DeleteAliasOperation)
    assert isinstance(ops[1], CreateAliasOperation)
    assert ops[1].create_alias.collection_name == "knowledgeos-bge-m3-v2"
    assert ops[1].create_alias.alias_name == "knowledgeos-bge-m3-current"


class FakeClient:
    def __init__(
        self,
        *,
        exists: bool = False,
        total_count_override: int | None = None,
        version_count_override: int | None = None,
    ) -> None:
        self._exists = exists
        self.total_count_override = total_count_override
        self.version_count_override = version_count_override
        self.alias_operations: list[list[object]] = []
        self.created: list[str] = []
        self.upserts: list[tuple[str, list[PointStruct]]] = []
        self.count_calls: list[tuple[str, Filter | None, bool]] = []

    def collection_exists(self, name: str) -> bool:
        return self._exists

    def create_collection(self, **kwargs: object) -> None:
        self.created.append(str(kwargs["collection_name"]))

    def upsert(self, *, collection_name: str, points: list, wait: bool) -> None:
        self.upserts.append((collection_name, points))

    def get_collection(self, name: str) -> object:
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(vectors=VectorParams(size=1024, distance=Distance.COSINE))
            )
        )

    def count(
        self,
        name: str,
        *,
        count_filter: Filter | None = None,
        exact: bool,
    ) -> object:
        self.count_calls.append((name, count_filter, exact))
        points = [point for _, batch in self.upserts for point in batch]
        if count_filter is None:
            count = (
                self.total_count_override if self.total_count_override is not None else len(points)
            )
        else:
            condition = count_filter.must[0]
            assert isinstance(condition, FieldCondition)
            assert isinstance(condition.match, MatchValue)
            count = sum(point.payload[condition.key] == condition.match.value for point in points)
            if self.version_count_override is not None:
                count = self.version_count_override
        return SimpleNamespace(count=count)

    def update_collection_aliases(self, change_aliases_operations: list[object]) -> None:
        self.alias_operations.append(change_aliases_operations)


async def test_switch_alias_points_at_target() -> None:
    client = FakeClient()
    await switch_alias("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v2", client)
    assert len(client.alias_operations) == 1
    ops = client.alias_operations[0]
    assert isinstance(ops[0], DeleteAliasOperation)
    assert ops[1].create_alias.collection_name == "knowledgeos-bge-m3-v2"


async def test_rollback_switches_back_to_old_collection() -> None:
    client = FakeClient()
    await switch_alias("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v1", client)
    assert client.alias_operations[0][1].create_alias.collection_name == "knowledgeos-bge-m3-v1"


async def test_rebuild_refuses_existing_collection() -> None:
    client = FakeClient(exists=True)
    with pytest.raises(ProcessingError, match="already exists"):
        await rebuild_collection(
            Settings(), new_collection_name="knowledgeos-bge-m3-v1", client=client
        )


@dataclass
class Document:
    tenant_id: object = uuid4()
    knowledge_base_id: object = uuid4()
    id: object = uuid4()
    version: int = 1
    source_type: SourceType = SourceType.UPLOAD
    mime_type: str = "text/plain"
    security_level: int = 2


@dataclass
class Chunk:
    id: object = uuid4()
    ordinal: int = 0
    content: str = "current retrieval chunk"
    content_hash: str = "b" * 64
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


class FakeScalarResult:
    def __init__(self, records: list[object]) -> None:
        self.records = records

    def all(self) -> list[object]:
        return self.records


class FakeSession(AbstractAsyncContextManager["FakeSession"]):
    def __init__(self, records: list[object]) -> None:
        self.records = records

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def scalars(self, statement: object) -> FakeScalarResult:
        return FakeScalarResult(self.records)


class FakeSessionFactory:
    def __init__(self, records_by_session: list[list[object]]) -> None:
        self.records_by_session = records_by_session
        self.calls = 0

    def __call__(self) -> FakeSession:
        records = self.records_by_session[self.calls]
        self.calls += 1
        return FakeSession(records)


class FakeRepository:
    def __init__(self, document: Document, chunk: Chunk) -> None:
        self.session_factory = FakeSessionFactory([[document], [chunk]])


class FakeEngine:
    async def dispose(self) -> None:
        return None


class FakeEmbedder:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def warmup(self) -> None:
        return None

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 1024 for _ in texts]


def v2_settings() -> Settings:
    return Settings(
        qdrant_expected_physical_collection_name="knowledgeos-bge-m3-v2",
        embedding_model_name="BAAI/bge-m3-v2",
        embedding_model_version="bge-m3-v2",
    )


def fake_repository_factory(document: Document, chunk: Chunk):
    def factory(database_url: str) -> tuple[FakeRepository, FakeEngine]:
        return FakeRepository(document, chunk), FakeEngine()

    return factory


async def test_v2_rebuild_forces_v2_payload_and_validates_total_and_version_counts() -> None:
    document, chunk = Document(), Chunk()
    client = FakeClient()

    result = await rebuild_collection(
        v2_settings(),
        new_collection_name="knowledgeos-bge-m3-v2",
        client=client,
        embedder_factory=FakeEmbedder,
        repository_factory=fake_repository_factory(document, chunk),
    )

    assert result == {"documents": 1, "chunks": 1}
    point = client.upserts[0][1][0]
    assert isinstance(point, PointStruct)
    assert point.payload["embedding_model"] == "BAAI/bge-m3-v2"
    assert point.payload["embedding_model_version"] == "bge-m3-v2"
    assert client.count_calls[0] == ("knowledgeos-bge-m3-v2", None, True)
    collection_name, version_filter, exact = client.count_calls[1]
    assert collection_name == "knowledgeos-bge-m3-v2"
    assert exact is True
    assert version_filter == Filter(
        must=[
            FieldCondition(
                key="embedding_model_version",
                match=MatchValue(value="bge-m3-v2"),
            )
        ]
    )


async def test_rebuild_refuses_destination_other_than_configured_physical_name() -> None:
    client = FakeClient()
    document, chunk = Document(), Chunk()

    with pytest.raises(ProcessingError, match="rebuild target does not match"):
        await rebuild_collection(
            v2_settings(),
            new_collection_name="knowledgeos-bge-m3-v3",
            client=client,
            embedder_factory=FakeEmbedder,
            repository_factory=fake_repository_factory(document, chunk),
        )

    assert client.created == []


async def test_rebuild_rejects_total_count_mismatch() -> None:
    document, chunk = Document(), Chunk()

    with pytest.raises(ProcessingError, match="count mismatch"):
        await rebuild_collection(
            v2_settings(),
            new_collection_name="knowledgeos-bge-m3-v2",
            client=FakeClient(total_count_override=0),
            embedder_factory=FakeEmbedder,
            repository_factory=fake_repository_factory(document, chunk),
        )


async def test_rebuild_rejects_payload_version_count_mismatch() -> None:
    document, chunk = Document(), Chunk()

    with pytest.raises(ProcessingError, match="payload version"):
        await rebuild_collection(
            v2_settings(),
            new_collection_name="knowledgeos-bge-m3-v2",
            client=FakeClient(version_count_override=0),
            embedder_factory=FakeEmbedder,
            repository_factory=fake_repository_factory(document, chunk),
        )
