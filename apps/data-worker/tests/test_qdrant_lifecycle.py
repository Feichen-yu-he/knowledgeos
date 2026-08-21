import asyncio
import threading
from types import SimpleNamespace

import pytest
from qdrant_client.models import (
    CreateAliasOperation,
    DeleteAliasOperation,
    Distance,
    Filter,
    VectorParams,
)

from core.config import Settings
from core.errors import ProcessingError
from indexing.qdrant_lifecycle import CollectionStats, QdrantLifecycle


class FakeQdrantClient:
    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}
        self.collections: dict[str, VectorParams] = {}
        self.collection_info: dict[str, object] = {}
        self.total_counts: dict[str, int] = {}
        self.version_counts: dict[tuple[str, str], int] = {}
        self.events: list[str] = []
        self.count_filters: list[Filter | None] = []
        self.aliases_error: Exception | None = None
        self.collections_error: Exception | None = None
        self.collection_error: Exception | None = None
        self.total_count_error: Exception | None = None
        self.version_count_error: Exception | None = None
        self.alias_readback_target: str | None = None
        self.alias_update_error_before_mutation: Exception | None = None
        self.alias_update_error_after_mutation: Exception | None = None
        self.alias_update_cancel_before_mutation = False
        self.alias_update_cancel_after_mutation = False
        self.alias_readback_error: Exception | None = None
        self.alias_readback_cancel = False
        self.alias_operations: list[list[object]] = []
        self.block_alias_update = False
        self.alias_update_started = threading.Event()
        self.alias_update_release = threading.Event()
        self.block_alias_readback = False
        self.alias_readback_started = threading.Event()
        self.alias_readback_release = threading.Event()

    def get_aliases(self) -> object:
        self.events.append("get_aliases")
        if self.aliases_error is not None:
            raise self.aliases_error
        if self.alias_operations and self.alias_readback_error is not None:
            raise self.alias_readback_error
        if self.alias_operations and self.alias_readback_cancel:
            raise asyncio.CancelledError
        if self.alias_operations and self.block_alias_readback:
            self.alias_readback_started.set()
            if not self.alias_readback_release.wait(timeout=5):
                raise TimeoutError("test did not release Alias readback")
        return SimpleNamespace(
            aliases=[
                SimpleNamespace(alias_name=alias, collection_name=collection)
                for alias, collection in self.aliases.items()
            ]
        )

    def get_collections(self) -> object:
        self.events.append("get_collections")
        if self.collections_error is not None:
            raise self.collections_error
        return SimpleNamespace(
            collections=[SimpleNamespace(name=name) for name in self.collections]
        )

    def get_collection(self, collection_name: str) -> object:
        self.events.append(f"get_collection:{collection_name}")
        if self.collection_error is not None:
            raise self.collection_error
        return self.collection_info[collection_name]

    def count(
        self,
        collection_name: str,
        count_filter: Filter | None = None,
        exact: bool = True,
    ) -> object:
        assert exact is True
        self.count_filters.append(count_filter)
        if count_filter is None:
            if self.total_count_error is not None:
                raise self.total_count_error
            count = self.total_counts.get(collection_name, 0)
        else:
            if self.version_count_error is not None:
                raise self.version_count_error
            condition = count_filter.must[0]
            count = self.version_counts.get(
                (collection_name, str(condition.match.value)),
                0,
            )
        return SimpleNamespace(count=count)

    def create_collection(
        self,
        *,
        collection_name: str,
        vectors_config: VectorParams,
    ) -> None:
        self.events.append(f"create_collection:{collection_name}")
        self.collections[collection_name] = vectors_config
        self.collection_info[collection_name] = collection_info(vectors_config)
        self.total_counts[collection_name] = 0

    def update_collection_aliases(self, change_aliases_operations: list[object]) -> None:
        self.events.append("update_collection_aliases")
        self.alias_operations.append(change_aliases_operations)
        if self.block_alias_update:
            self.alias_update_started.set()
            if not self.alias_update_release.wait(timeout=5):
                raise TimeoutError("test did not release Alias update")
        if self.alias_update_error_before_mutation is not None:
            raise self.alias_update_error_before_mutation
        if self.alias_update_cancel_before_mutation:
            raise asyncio.CancelledError
        for operation in change_aliases_operations:
            if isinstance(operation, DeleteAliasOperation):
                self.aliases.pop(operation.delete_alias.alias_name, None)
            elif isinstance(operation, CreateAliasOperation):
                create = operation.create_alias
                self.aliases[create.alias_name] = (
                    self.alias_readback_target or create.collection_name
                )
        if self.alias_update_error_after_mutation is not None:
            raise self.alias_update_error_after_mutation
        if self.alias_update_cancel_after_mutation:
            raise asyncio.CancelledError


def collection_info(params: object) -> object:
    return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=params)))


def add_collection(client: FakeQdrantClient, name: str, params: VectorParams) -> None:
    client.collections[name] = params
    client.collection_info[name] = collection_info(params)


def add_expected_collection(client: FakeQdrantClient) -> None:
    add_collection(
        client,
        "knowledgeos-bge-m3-v1",
        VectorParams(
            size=1024,
            distance=Distance.COSINE,
        ),
    )


def add_correct_alias(client: FakeQdrantClient) -> None:
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v1"


def v2_settings() -> Settings:
    return Settings(
        qdrant_expected_physical_collection_name="knowledgeos-bge-m3-v2",
        embedding_model_version="bge-m3-v2",
    )


def add_switch_collections(
    client: FakeQdrantClient,
    *,
    source_points: int = 1,
    target_points: int = 1,
    target_version_points: int | None = None,
) -> None:
    add_expected_collection(client)
    add_collection(
        client,
        "knowledgeos-bge-m3-v2",
        VectorParams(size=1024, distance=Distance.COSINE),
    )
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v1"
    client.total_counts["knowledgeos-bge-m3-v1"] = source_points
    client.total_counts["knowledgeos-bge-m3-v2"] = target_points
    client.version_counts[("knowledgeos-bge-m3-v2", "bge-m3-v2")] = (
        target_points if target_version_points is None else target_version_points
    )


def assert_indexing_failure(error: ProcessingError, fragment: str) -> None:
    assert_processing_failure(error, "indexing_failed", fragment)


def assert_processing_failure(error: ProcessingError, code: str, fragment: str) -> None:
    assert error.code == code
    assert fragment in error.safe_message


@pytest.mark.asyncio
async def test_catalog_lookup_failure_does_not_fall_back_to_physical_name() -> None:
    client = FakeQdrantClient()
    client.aliases_error = RuntimeError("offline")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "Alias and collection catalog is unavailable")
    assert client.events == ["get_aliases"]


@pytest.mark.asyncio
async def test_collection_catalog_failure_uses_provided_error_code() -> None:
    client = FakeQdrantClient()
    client.collections_error = RuntimeError("offline")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).read_catalog(error_code="preflight_failed")

    assert_processing_failure(
        raised.value,
        "preflight_failed",
        "Alias and collection catalog is unavailable",
    )


@pytest.mark.asyncio
async def test_physical_collection_named_like_alias_is_a_conflict() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_expected_collection(client)
    add_collection(
        client,
        "knowledgeos-bge-m3-current",
        VectorParams(size=1024, distance=Distance.COSINE),
    )

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "physical collection must not use logical Alias name")
    assert "knowledgeos-bge-m3-current" in raised.value.safe_message


@pytest.mark.asyncio
async def test_validation_requires_the_alias_to_exist() -> None:
    client = FakeQdrantClient()
    add_expected_collection(client)

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "Qdrant Alias is missing")


@pytest.mark.asyncio
async def test_alias_target_must_equal_configured_physical_name() -> None:
    client = FakeQdrantClient()
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v0"
    client.collections["knowledgeos-bge-m3-v0"] = VectorParams(
        size=1024,
        distance=Distance.COSINE,
    )

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "Alias target must equal configured physical collection")


@pytest.mark.asyncio
async def test_alias_target_must_exist_in_physical_catalog() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "Alias target is missing from physical catalog")


@pytest.mark.asyncio
async def test_target_requires_one_dense_cosine_1024_vector() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_collection(
        client,
        "knowledgeos-bge-m3-v1",
        VectorParams(size=768, distance=Distance.DOT),
    )

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "one 1024-dimensional cosine vector")


@pytest.mark.asyncio
async def test_target_rejects_named_vector_mapping() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_expected_collection(client)
    named_vectors: dict[str, VectorParams] = {
        "dense": VectorParams(size=1024, distance=Distance.COSINE)
    }
    client.collection_info["knowledgeos-bge-m3-v1"] = collection_info(named_vectors)

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(raised.value, "one 1024-dimensional cosine vector")


@pytest.mark.asyncio
async def test_collection_info_failure_uses_provided_error_code() -> None:
    client = FakeQdrantClient()
    client.collection_error = RuntimeError("offline")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_physical(
            "knowledgeos-bge-m3-v1",
            expected_version=None,
            error_code="preflight_failed",
        )

    assert_processing_failure(
        raised.value,
        "preflight_failed",
        "physical collection schema is unavailable",
    )


@pytest.mark.asyncio
async def test_unfiltered_count_failure_uses_provided_error_code() -> None:
    client = FakeQdrantClient()
    add_expected_collection(client)
    client.total_count_error = RuntimeError("offline")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_physical(
            "knowledgeos-bge-m3-v1",
            expected_version=None,
            error_code="preflight_failed",
        )

    assert_processing_failure(
        raised.value,
        "preflight_failed",
        "physical collection point counts are unavailable",
    )


@pytest.mark.asyncio
async def test_filtered_version_count_failure_uses_provided_error_code() -> None:
    client = FakeQdrantClient()
    add_expected_collection(client)
    client.version_count_error = RuntimeError("offline")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_physical(
            "knowledgeos-bge-m3-v1",
            expected_version="bge-m3-v1",
            error_code="preflight_failed",
        )

    assert_processing_failure(
        raised.value,
        "preflight_failed",
        "physical collection point counts are unavailable",
    )


@pytest.mark.asyncio
async def test_nonempty_target_requires_every_point_to_match_version() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_expected_collection(client)
    client.total_counts["knowledgeos-bge-m3-v1"] = 3
    client.version_counts[("knowledgeos-bge-m3-v1", "bge-m3-v1")] = 2

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert_indexing_failure(
        raised.value,
        "payload version does not match expected embedding model version",
    )


@pytest.mark.asyncio
async def test_empty_expected_target_is_valid_before_first_ingestion() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_expected_collection(client)

    stats = await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert stats == CollectionStats(total_points=0, version_points=0)


@pytest.mark.asyncio
async def test_correct_alias_schema_and_payload_version_are_valid() -> None:
    client = FakeQdrantClient()
    add_correct_alias(client)
    add_expected_collection(client)
    client.total_counts["knowledgeos-bge-m3-v1"] = 3
    client.version_counts[("knowledgeos-bge-m3-v1", "bge-m3-v1")] = 3

    stats = await QdrantLifecycle(Settings(), client).validate_runtime_alias()

    assert stats == CollectionStats(total_points=3, version_points=3)
    assert client.count_filters[0] is None
    version_filter = client.count_filters[1]
    assert version_filter is not None
    assert version_filter.must[0].key == "embedding_model_version"
    assert version_filter.must[0].match.value == "bge-m3-v1"


@pytest.mark.asyncio
async def test_fresh_init_creates_expected_physical_then_alias_and_reads_back() -> None:
    client = FakeQdrantClient()

    await QdrantLifecycle(Settings(), client).initialize_alias()

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}
    assert client.events == [
        "get_aliases",
        "get_collections",
        "create_collection:knowledgeos-bge-m3-v1",
        "get_collection:knowledgeos-bge-m3-v1",
        "update_collection_aliases",
        "get_aliases",
        "get_collections",
    ]
    params = client.collections["knowledgeos-bge-m3-v1"]
    assert params.size == 1024
    assert params.distance == Distance.COSINE


@pytest.mark.asyncio
async def test_existing_expected_physical_only_adds_missing_alias() -> None:
    client = FakeQdrantClient()
    add_expected_collection(client)

    await QdrantLifecycle(Settings(), client).initialize_alias()

    assert client.events == [
        "get_aliases",
        "get_collections",
        "get_collection:knowledgeos-bge-m3-v1",
        "update_collection_aliases",
        "get_aliases",
        "get_collections",
    ]
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}


@pytest.mark.asyncio
async def test_correct_existing_alias_is_idempotent() -> None:
    client = FakeQdrantClient()
    add_expected_collection(client)
    add_correct_alias(client)

    await QdrantLifecycle(Settings(), client).initialize_alias()

    assert client.events == [
        "get_aliases",
        "get_collections",
        "get_collection:knowledgeos-bge-m3-v1",
    ]
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}


@pytest.mark.asyncio
async def test_init_rejects_physical_collection_named_like_alias() -> None:
    client = FakeQdrantClient()
    add_collection(
        client,
        "knowledgeos-bge-m3-current",
        VectorParams(size=1024, distance=Distance.COSINE),
    )

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).initialize_alias()

    assert_indexing_failure(raised.value, "physical collection must not use logical Alias name")
    assert client.events == ["get_aliases", "get_collections"]


@pytest.mark.asyncio
async def test_init_rejects_existing_wrong_alias_target() -> None:
    client = FakeQdrantClient()
    add_collection(
        client,
        "knowledgeos-bge-m3-v0",
        VectorParams(size=1024, distance=Distance.COSINE),
    )
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v0"

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).initialize_alias()

    assert_indexing_failure(raised.value, "Alias target must equal configured physical collection")
    assert client.events == ["get_aliases", "get_collections"]


@pytest.mark.asyncio
async def test_init_rejects_alias_readback_mismatch() -> None:
    client = FakeQdrantClient()
    client.alias_readback_target = "knowledgeos-bge-m3-v0"

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(Settings(), client).initialize_alias()

    assert_indexing_failure(
        raised.value, "Alias readback does not match configured physical collection"
    )
    assert client.events[-2:] == ["get_aliases", "get_collections"]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["missing_alias", "missing_source"])
async def test_switch_requires_existing_alias_and_source_collection(state: str) -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    if state == "missing_alias":
        client.aliases.clear()
    else:
        client.collections.pop("knowledgeos-bge-m3-v1")
        client.collection_info.pop("knowledgeos-bge-m3-v1")

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(raised.value, "rebuild_failed", "Qdrant Alias source")
    assert client.alias_operations == []


@pytest.mark.asyncio
async def test_switch_target_must_equal_configured_physical_name() -> None:
    client = FakeQdrantClient()

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v3")

    assert_processing_failure(
        raised.value,
        "rebuild_failed",
        "switch target does not match configured physical collection",
    )
    assert client.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_target", ["schema", "payload_version"])
async def test_switch_prevalidates_target_schema_and_payload_version(
    invalid_target: str,
) -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    if invalid_target == "schema":
        add_collection(
            client,
            "knowledgeos-bge-m3-v2",
            VectorParams(size=768, distance=Distance.DOT),
        )
    else:
        client.version_counts[("knowledgeos-bge-m3-v2", "bge-m3-v2")] = 0

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(raised.value, "rebuild_failed", "Qdrant collection")
    assert client.alias_operations == []


@pytest.mark.asyncio
async def test_nonempty_source_cannot_switch_to_empty_target() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client, source_points=1, target_points=0)

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(
        raised.value,
        "rebuild_failed",
        "non-empty Alias source cannot switch to empty target",
    )
    assert client.aliases["knowledgeos-bge-m3-current"] == "knowledgeos-bge-m3-v1"
    assert client.alias_operations == []


@pytest.mark.asyncio
async def test_already_on_valid_target_is_idempotent() -> None:
    client = FakeQdrantClient()
    add_collection(
        client,
        "knowledgeos-bge-m3-v2",
        VectorParams(size=1024, distance=Distance.COSINE),
    )
    client.aliases["knowledgeos-bge-m3-current"] = "knowledgeos-bge-m3-v2"
    client.total_counts["knowledgeos-bge-m3-v2"] = 2
    client.version_counts[("knowledgeos-bge-m3-v2", "bge-m3-v2")] = 2

    await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert client.alias_operations == []
    assert len(client.count_filters) == 3
    assert client.count_filters[-1] is not None


@pytest.mark.asyncio
async def test_switch_updates_alias_once_and_reads_back_requested_target() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)

    await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert len(client.alias_operations) == 1
    operations = client.alias_operations[0]
    assert len(operations) == 2
    assert isinstance(operations[0], DeleteAliasOperation)
    assert operations[0].delete_alias.alias_name == "knowledgeos-bge-m3-current"
    assert isinstance(operations[1], CreateAliasOperation)
    assert operations[1].create_alias.alias_name == "knowledgeos-bge-m3-current"
    assert operations[1].create_alias.collection_name == "knowledgeos-bge-m3-v2"
    assert client.events.count("get_aliases") == 2
    assert client.events.count("get_collections") == 2


@pytest.mark.asyncio
async def test_switch_failure_with_old_alias_still_present_fails() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    update_error = TimeoutError("request outcome unknown")
    client.alias_update_error_before_mutation = update_error

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(
        raised.value, "rebuild_failed", "Qdrant Alias switch could not be confirmed"
    )
    assert raised.value.__cause__ is update_error
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}
    assert set(client.collections) == {
        "knowledgeos-bge-m3-v1",
        "knowledgeos-bge-m3-v2",
    }


@pytest.mark.asyncio
async def test_switch_timeout_is_success_when_readback_observes_new_target() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.alias_update_error_after_mutation = TimeoutError("request outcome unknown")

    await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert len(client.alias_operations) == 1


@pytest.mark.asyncio
async def test_success_response_with_wrong_readback_fails() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.alias_readback_target = "knowledgeos-bge-m3-v1"

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(
        raised.value, "rebuild_failed", "Qdrant Alias switch could not be confirmed"
    )
    assert raised.value.__cause__ is None
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}


@pytest.mark.asyncio
async def test_switch_readback_failure_fails_closed_and_chains_transport_error() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    readback_error = ConnectionError("catalog unavailable")
    client.alias_readback_error = readback_error

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(
        raised.value, "rebuild_failed", "Qdrant Alias switch could not be confirmed"
    )
    assert raised.value.__cause__ is readback_error


@pytest.mark.asyncio
async def test_update_and_readback_failures_chain_readback_transport_error() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    update_error = TimeoutError("update outcome unknown")
    readback_error = ConnectionError("catalog unavailable")
    client.alias_update_error_before_mutation = update_error
    client.alias_readback_error = readback_error

    with pytest.raises(ProcessingError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert_processing_failure(
        raised.value, "rebuild_failed", "Qdrant Alias switch could not be confirmed"
    )
    assert raised.value.__cause__ is readback_error
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}


@pytest.mark.asyncio
async def test_cancellation_waits_for_alias_update_and_readback_before_propagating() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.block_alias_update = True
    client.block_alias_readback = True
    switch_task = asyncio.create_task(
        QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")
    )

    assert await asyncio.to_thread(client.alias_update_started.wait, 5)
    switch_task.cancel()
    await asyncio.sleep(0)
    client.alias_update_release.set()
    assert await asyncio.to_thread(client.alias_readback_started.wait, 5)
    switch_task.cancel()
    await asyncio.sleep(0)
    client.alias_readback_release.set()

    with pytest.raises(asyncio.CancelledError):
        await switch_task

    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert len(client.alias_operations) == 1
    assert client.events.count("get_aliases") == 2
    assert client.events.count("get_collections") == 2


@pytest.mark.asyncio
async def test_client_cancellation_before_mutation_reads_back_then_propagates() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.alias_update_cancel_before_mutation = True

    with pytest.raises(asyncio.CancelledError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    confirmation_error = raised.value.__cause__
    assert isinstance(confirmation_error, ProcessingError)
    assert_processing_failure(
        confirmation_error,
        "rebuild_failed",
        "Qdrant Alias switch could not be confirmed",
    )
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}
    assert len(client.alias_operations) == 1
    assert client.events.count("get_aliases") == 2
    assert client.events.count("get_collections") == 2


@pytest.mark.asyncio
async def test_client_cancellation_after_mutation_reads_back_then_propagates() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.alias_update_cancel_after_mutation = True

    with pytest.raises(asyncio.CancelledError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    assert raised.value.__cause__ is None
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert len(client.alias_operations) == 1
    assert client.events.count("get_aliases") == 2
    assert client.events.count("get_collections") == 2


@pytest.mark.asyncio
async def test_self_cancelled_readback_propagates_after_safe_confirmation_failure() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.alias_readback_cancel = True

    with pytest.raises(asyncio.CancelledError) as raised:
        await QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")

    confirmation_error = raised.value.__cause__
    assert isinstance(confirmation_error, ProcessingError)
    assert_processing_failure(
        confirmation_error,
        "rebuild_failed",
        "Qdrant Alias switch could not be confirmed",
    )
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert client.events.count("get_aliases") == 2


@pytest.mark.asyncio
async def test_outer_cancellation_retains_update_failure_cause_after_readback() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.block_alias_update = True
    update_error = TimeoutError("update outcome unknown")
    client.alias_update_error_before_mutation = update_error
    switch_task = asyncio.create_task(
        QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")
    )

    assert await asyncio.to_thread(client.alias_update_started.wait, 5)
    switch_task.cancel()
    await asyncio.sleep(0)
    client.alias_update_release.set()

    with pytest.raises(asyncio.CancelledError) as raised:
        await switch_task

    confirmation_error = raised.value.__cause__
    assert isinstance(confirmation_error, ProcessingError)
    assert_processing_failure(
        confirmation_error,
        "rebuild_failed",
        "Qdrant Alias switch could not be confirmed",
    )
    assert confirmation_error.__cause__ is update_error
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v1"}
    assert client.events.count("get_aliases") == 2


@pytest.mark.asyncio
async def test_outer_cancellation_retains_readback_failure_cause() -> None:
    client = FakeQdrantClient()
    add_switch_collections(client)
    client.block_alias_update = True
    readback_error = ConnectionError("catalog unavailable")
    client.alias_readback_error = readback_error
    switch_task = asyncio.create_task(
        QdrantLifecycle(v2_settings(), client).switch_alias("knowledgeos-bge-m3-v2")
    )

    assert await asyncio.to_thread(client.alias_update_started.wait, 5)
    switch_task.cancel()
    await asyncio.sleep(0)
    client.alias_update_release.set()

    with pytest.raises(asyncio.CancelledError) as raised:
        await switch_task

    confirmation_error = raised.value.__cause__
    assert isinstance(confirmation_error, ProcessingError)
    assert_processing_failure(
        confirmation_error,
        "rebuild_failed",
        "Qdrant Alias switch could not be confirmed",
    )
    assert confirmation_error.__cause__ is readback_error
    assert client.aliases == {"knowledgeos-bge-m3-current": "knowledgeos-bge-m3-v2"}
    assert client.events.count("get_aliases") == 2
