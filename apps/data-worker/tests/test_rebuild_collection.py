import sys
import threading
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

import rebuild_collection as rebuild_module
from core.config import Settings
from core.errors import ProcessingError
from rebuild_collection import rebuild_collection, switch_alias
from repositories.database import SourceType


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
        self.count_results: list[int] = []
        self.aliases: dict[str, str] = {}
        self.physical_collections: set[str] = set()
        self.collection_counts: dict[str, int] = {}
        self.collection_version_counts: dict[tuple[str, str], int] = {}
        self.collection_exists_error: Exception | None = None
        self.create_collection_error: Exception | None = None
        self.upsert_error: Exception | None = None
        self.collection_exists_thread_id: int | None = None
        self.create_collection_thread_id: int | None = None
        self.upsert_thread_id: int | None = None

    def collection_exists(self, name: str) -> bool:
        self.collection_exists_thread_id = threading.get_ident()
        if self.collection_exists_error is not None:
            raise self.collection_exists_error
        return self._exists

    def create_collection(self, **kwargs: object) -> None:
        self.create_collection_thread_id = threading.get_ident()
        if self.create_collection_error is not None:
            raise self.create_collection_error
        collection_name = str(kwargs["collection_name"])
        self.created.append(collection_name)
        self.physical_collections.add(collection_name)

    def upsert(self, *, collection_name: str, points: list, wait: bool) -> None:
        self.upsert_thread_id = threading.get_ident()
        if self.upsert_error is not None:
            raise self.upsert_error
        self.upserts.append((collection_name, points))

    def get_collection(self, name: str) -> object:
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(vectors=VectorParams(size=1024, distance=Distance.COSINE))
            )
        )

    def get_aliases(self) -> object:
        return SimpleNamespace(
            aliases=[
                SimpleNamespace(alias_name=alias, collection_name=collection)
                for alias, collection in self.aliases.items()
            ]
        )

    def get_collections(self) -> object:
        return SimpleNamespace(
            collections=[SimpleNamespace(name=name) for name in self.physical_collections]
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
                self.total_count_override
                if self.total_count_override is not None
                else self.collection_counts.get(name, len(points))
            )
        else:
            condition = count_filter.must[0]
            assert isinstance(condition, FieldCondition)
            assert isinstance(condition.match, MatchValue)
            count = sum(point.payload[condition.key] == condition.match.value for point in points)
            count = self.collection_version_counts.get((name, str(condition.match.value)), count)
            if self.version_count_override is not None:
                count = self.version_count_override
        self.count_results.append(count)
        return SimpleNamespace(count=count)

    def update_collection_aliases(self, change_aliases_operations: list[object]) -> None:
        self.alias_operations.append(change_aliases_operations)
        for operation in change_aliases_operations:
            if isinstance(operation, DeleteAliasOperation):
                self.aliases.pop(operation.delete_alias.alias_name, None)
            elif isinstance(operation, CreateAliasOperation):
                create = operation.create_alias
                self.aliases[create.alias_name] = create.collection_name


def test_cli_rejects_alias_other_than_configured_name_without_switching(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    switch_calls: list[str] = []

    async def record_switch(
        settings: Settings,
        *,
        target_collection: str,
        client: object,
    ) -> None:
        switch_calls.append(target_collection)

    monkeypatch.setattr(rebuild_module, "configure_logging", lambda: None)
    monkeypatch.setattr(rebuild_module, "get_settings", Settings)
    monkeypatch.setattr(rebuild_module, "QdrantClient", lambda **_: object())
    monkeypatch.setattr(rebuild_module, "switch_alias", record_switch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "rebuild_collection.py",
            "--switch-alias",
            "knowledgeos-other-current",
            "--to",
            "knowledgeos-bge-m3-v1",
        ],
    )

    with pytest.raises(SystemExit) as raised:
        rebuild_module.main()

    assert raised.value.code == 2
    assert "must equal configured Qdrant Alias" in capsys.readouterr().err
    assert switch_calls == []


@pytest.mark.parametrize("api_key", [None, "qdrant-test-secret"])
@pytest.mark.parametrize("operation", ["rebuild", "switch"])
def test_cli_forwards_url_and_revealed_optional_api_key_to_qdrant_client(
    operation: str,
    api_key: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_kwargs: list[dict[str, object]] = []
    constructed_client = object()
    received_clients: list[object] = []

    def construct_client(**kwargs: object) -> object:
        client_kwargs.append(kwargs)
        return constructed_client

    async def record_rebuild(
        settings: Settings,
        *,
        new_collection_name: str,
        client: object,
    ) -> dict[str, int]:
        received_clients.append(client)
        return {"documents": 0, "chunks": 0}

    async def record_switch(
        settings: Settings,
        *,
        target_collection: str,
        client: object,
    ) -> None:
        received_clients.append(client)

    arguments = (
        ["rebuild_collection.py", "--rebuild", "knowledgeos-bge-m3-v1"]
        if operation == "rebuild"
        else [
            "rebuild_collection.py",
            "--switch-alias",
            "knowledgeos-bge-m3-current",
            "--to",
            "knowledgeos-bge-m3-v1",
        ]
    )
    settings = Settings(qdrant_api_key=api_key)
    monkeypatch.setattr(rebuild_module, "configure_logging", lambda: None)
    monkeypatch.setattr(rebuild_module, "get_settings", lambda: settings)
    monkeypatch.setattr(rebuild_module, "QdrantClient", construct_client)
    monkeypatch.setattr(rebuild_module, "rebuild_collection", record_rebuild)
    monkeypatch.setattr(rebuild_module, "switch_alias", record_switch)
    monkeypatch.setattr(sys, "argv", arguments)

    rebuild_module.main()

    assert client_kwargs == [{"url": settings.qdrant_url, "api_key": api_key}]
    assert received_clients == [constructed_client]


async def test_rollback_v2_to_v1_uses_restored_v1_settings() -> None:
    client = FakeClient()
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v2"
    client.physical_collections.update({"knowledgeos-bge-m3-v1", "knowledgeos-bge-m3-v2"})
    client.collection_counts.update({"knowledgeos-bge-m3-v1": 1, "knowledgeos-bge-m3-v2": 1})
    client.collection_version_counts[("knowledgeos-bge-m3-v1", "bge-m3-v1")] = 1

    await switch_alias(
        Settings(),
        target_collection="knowledgeos-bge-m3-v1",
        client=client,
    )

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}
    assert client.alias_operations[0][1].create_alias.collection_name == "knowledgeos-bge-m3-v1"


async def test_rebuild_refuses_existing_collection() -> None:
    client = FakeClient(exists=True)
    with pytest.raises(ProcessingError, match="already exists"):
        await rebuild_collection(
            Settings(), new_collection_name="knowledgeos-bge-m3-v1", client=client
        )


async def test_rebuild_rejects_target_before_constructing_client_or_factories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"client": 0, "embedder": 0, "warmup": 0, "repository": 0}

    class GuardEmbedder(FakeEmbedder):
        def warmup(self) -> None:
            calls["warmup"] += 1

    def construct_client(**kwargs: object) -> object:
        calls["client"] += 1
        return object()

    def construct_embedder(settings: Settings) -> GuardEmbedder:
        calls["embedder"] += 1
        return GuardEmbedder(settings)

    def construct_repository(database_url: str) -> tuple["FakeRepository", "FakeEngine"]:
        calls["repository"] += 1
        return FakeRepository(Document(), Chunk()), FakeEngine()

    monkeypatch.setattr(rebuild_module, "QdrantClient", construct_client)

    with pytest.raises(ProcessingError) as raised:
        await rebuild_collection(
            v2_settings(),
            new_collection_name="knowledgeos-bge-m3-v3",
            embedder_factory=construct_embedder,
            repository_factory=construct_repository,
        )

    assert raised.value.code == "rebuild_failed"
    assert raised.value.safe_message == (
        "rebuild target does not match configured physical collection"
    )
    assert calls == {"client": 0, "embedder": 0, "warmup": 0, "repository": 0}


async def test_rebuild_wraps_collection_exists_failure_with_safe_error() -> None:
    transport_error = PermissionError("authorization header qdrant-secret rejected")
    client = FakeClient()
    client.collection_exists_error = transport_error

    with pytest.raises(ProcessingError) as raised:
        await rebuild_collection(
            Settings(),
            new_collection_name="knowledgeos-bge-m3-v1",
            client=client,
        )

    assert raised.value.code == "rebuild_failed"
    assert raised.value.safe_message == "Qdrant rebuild target existence check failed"
    assert raised.value.__cause__ is transport_error
    assert client.collection_exists_thread_id != threading.get_ident()


async def test_rebuild_wraps_collection_creation_failure_with_safe_error() -> None:
    transport_error = ConnectionError("https://qdrant.internal/private failed")
    client = FakeClient()
    client.create_collection_error = transport_error

    with pytest.raises(ProcessingError) as raised:
        await rebuild_collection(
            Settings(),
            new_collection_name="knowledgeos-bge-m3-v1",
            client=client,
        )

    assert raised.value.code == "rebuild_failed"
    assert raised.value.safe_message == "Qdrant rebuild target collection creation failed"
    assert raised.value.__cause__ is transport_error
    assert client.create_collection_thread_id != threading.get_ident()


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


def empty_repository_factory(database_url: str) -> tuple[FakeRepository, FakeEngine]:
    repository = FakeRepository(Document(), Chunk())
    repository.session_factory = FakeSessionFactory([[]])
    return repository, FakeEngine()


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


async def test_zero_chunk_rebuild_validates_exact_zero_counts_and_succeeds() -> None:
    client = FakeClient()

    result = await rebuild_collection(
        v2_settings(),
        new_collection_name="knowledgeos-bge-m3-v2",
        client=client,
        embedder_factory=FakeEmbedder,
        repository_factory=empty_repository_factory,
    )

    assert result == {"documents": 0, "chunks": 0}
    assert client.upserts == []
    assert client.count_results == [0, 0]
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


async def test_rebuild_wraps_upsert_failure_with_safe_error() -> None:
    transport_error = PermissionError("api key qdrant-secret rejected")
    client = FakeClient()
    client.upsert_error = transport_error
    document, chunk = Document(), Chunk()

    with pytest.raises(ProcessingError) as raised:
        await rebuild_collection(
            v2_settings(),
            new_collection_name="knowledgeos-bge-m3-v2",
            client=client,
            embedder_factory=FakeEmbedder,
            repository_factory=fake_repository_factory(document, chunk),
        )

    assert raised.value.code == "rebuild_failed"
    assert raised.value.safe_message == "Qdrant rebuild point upsert failed"
    assert raised.value.__cause__ is transport_error
    assert client.upsert_thread_id != threading.get_ident()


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
