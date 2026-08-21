# Qdrant Lifecycle Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `knowledgeos-bge-m3-current` a fail-closed logical Alias backed by an explicitly versioned physical Qdrant Collection, with safe initialization, rebuild, switching, and rollback.

**Architecture:** Add a focused `QdrantLifecycle` component that reads Alias and physical catalogs separately, validates schema and payload versions, and owns initial Alias creation and guarded switching. `QdrantIndex` continues to own point operations through the logical Alias, while platform initialization creates initial state and ordinary Worker/Git startup only validates it. Rebuild writes only the configured physical target and forces the current embedding version into every payload.

**Tech Stack:** Python 3.11+, Pydantic Settings 2, qdrant-client 1.14, pytest/pytest-asyncio, Docker Compose, Qdrant 1.13.4

**Spec:** `docs/superpowers/specs/2026-08-21-qdrant-lifecycle-contract-design.md`

## Global Constraints

- Logical Alias: `knowledgeos-bge-m3-current`.
- Physical Collection: exactly `knowledgeos-${EMBEDDING_MODEL_VERSION}`.
- Default physical v1: `knowledgeos-bge-m3-v1`.
- `platform-init` is the only automatic creator of initial physical Collection and Alias state.
- Ordinary Worker and Git import validate only; they never create or repair Qdrant state.
- Normal reads and writes use the Alias; rebuild and lifecycle tools use physical names.
- Alias lookup, catalog lookup, schema validation, payload validation, switch, and readback fail closed.
- Never automatically delete or migrate a physical Collection named like the logical Alias.
- Never modify public HTTP, event, SSE, or `contracts/**` files.
- Preserve old physical Collections for rollback.
- Every production-code step follows RED → GREEN and ends in an independent commit.

---

### Task 1: Freeze Settings and Compose Naming Contract

**Files:**
- Create: `apps/data-worker/tests/test_qdrant_lifecycle_config.py`
- Modify: `apps/data-worker/src/core/config.py`
- Modify: `infra/compose/docker-compose.yml`

**Interfaces:**
- Produces: `Settings.qdrant_collection_name: str`
- Produces: `Settings.qdrant_expected_physical_collection_name: str`
- Preserves: `Settings.embedding_model_version: str`
- Enforces: `qdrant_expected_physical_collection_name == f"knowledgeos-{embedding_model_version}"`

- [ ] **Step 1: Write failing Settings and Compose contract tests**

Create `apps/data-worker/tests/test_qdrant_lifecycle_config.py` with tests equivalent to:

```python
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import Settings

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPOSITORY_ROOT / "infra/compose/docker-compose.yml"


def test_qdrant_lifecycle_defaults_use_alias_and_explicit_v1_physical_name() -> None:
    settings = Settings()
    assert settings.qdrant_collection_name == "knowledgeos-bge-m3-current"
    assert settings.qdrant_expected_physical_collection_name == "knowledgeos-bge-m3-v1"
    assert settings.qdrant_expected_physical_collection_name == (
        f"knowledgeos-{settings.embedding_model_version}"
    )


@pytest.mark.parametrize(
    ("alias", "physical", "version"),
    [
        ("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v1", "bge-m3-v2"),
        ("knowledgeos-bge-m3-v1", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
        ("knowledgeos-other-current", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
        ("current", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
    ],
)
def test_qdrant_lifecycle_rejects_inconsistent_names(
    alias: str, physical: str, version: str
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            qdrant_collection_name=alias,
            qdrant_expected_physical_collection_name=physical,
            embedding_model_version=version,
        )


def test_compose_injects_the_three_lifecycle_values_into_init_and_worker() -> None:
    compose = COMPOSE_PATH.read_text(encoding="utf-8")
    expected_line = (
        "QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME: "
        "${QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME:-knowledgeos-bge-m3-v1}"
    )
    assert compose.count(expected_line) == 2
    assert compose.count("QDRANT_COLLECTION_NAME: ${QDRANT_COLLECTION_NAME:-knowledgeos-bge-m3-current}") >= 2
    assert compose.count("EMBEDDING_MODEL_VERSION: ${EMBEDDING_MODEL_VERSION:-bge-m3-v1}") >= 2
```

- [ ] **Step 2: Run the tests and verify RED**

Run:

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle_config.py -q
```

Expected: failures because the expected physical setting does not exist and the Worker default still names v1 directly.

- [ ] **Step 3: Implement the Settings invariant**

In `apps/data-worker/src/core/config.py`:

```python
from typing import Self

from pydantic import Field, SecretStr, model_validator


class Settings(BaseSettings):
    qdrant_collection_name: str = "knowledgeos-bge-m3-current"
    qdrant_expected_physical_collection_name: str = "knowledgeos-bge-m3-v1"
    embedding_model_version: str = "bge-m3-v1"

    @model_validator(mode="after")
    def validate_qdrant_lifecycle_names(self) -> Self:
        expected = f"knowledgeos-{self.embedding_model_version}"
        if self.qdrant_collection_name != "knowledgeos-bge-m3-current":
            raise ValueError("Qdrant logical Alias must be knowledgeos-bge-m3-current")
        if self.qdrant_expected_physical_collection_name != expected:
            raise ValueError("Qdrant expected physical collection must match embedding version")
        if self.qdrant_collection_name == self.qdrant_expected_physical_collection_name:
            raise ValueError("Qdrant logical Alias and physical collection must differ")
        return self
```

Keep one definition of `embedding_model_version`; place the validator after the relevant fields.

- [ ] **Step 4: Inject the physical name in Compose**

Add this exact environment entry to both `model-init` and `data-worker`:

```yaml
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME: ${QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME:-knowledgeos-bge-m3-v1}
```

Do not add it to RAG; RAG reads the Alias and filters by `EMBEDDING_MODEL_VERSION`.

- [ ] **Step 5: Verify GREEN and Compose rendering**

Run:

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle_config.py -q
cd ../../infra/compose
docker compose --env-file .env.example -f docker-compose.yml config --quiet
```

Expected: tests pass and Compose exits 0.

- [ ] **Step 6: Commit Task 1**

```bash
git add apps/data-worker/src/core/config.py \
  apps/data-worker/tests/test_qdrant_lifecycle_config.py \
  infra/compose/docker-compose.yml
git commit -m "feat(data-worker): freeze Qdrant lifecycle names"
```

---

### Task 2: Add Fail-Closed Catalog and Physical Validation

**Files:**
- Create: `apps/data-worker/src/indexing/qdrant_lifecycle.py`
- Create: `apps/data-worker/tests/test_qdrant_lifecycle.py`

**Interfaces:**
- Produces: `CatalogState(alias_target: str | None, physical_names: frozenset[str])`
- Produces: `CollectionStats(total_points: int, version_points: int | None)`
- Produces: `QdrantLifecycle.validate_runtime_alias() -> CollectionStats`
- Produces: `QdrantLifecycle.validate_physical(collection_name, expected_version, error_code) -> CollectionStats`
- Consumes: Task 1 Settings fields.

- [ ] **Step 1: Write a stateful fake Qdrant client**

In `apps/data-worker/tests/test_qdrant_lifecycle.py`, implement a fake with explicit `aliases`, `collections`, `collection_info`, `total_counts`, and `version_counts`. Its methods must match the real client names. Start from this complete behavior model and extend only the failure controls required by each test:

```python
class FakeQdrantClient:
    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}
        self.collections: dict[str, VectorParams] = {}
        self.total_counts: dict[str, int] = {}
        self.version_counts: dict[tuple[str, str], int] = {}
        self.events: list[str] = []

    def get_aliases(self) -> object:
        self.events.append("get_aliases")
        return SimpleNamespace(
            aliases=[
                SimpleNamespace(alias_name=alias, collection_name=collection)
                for alias, collection in self.aliases.items()
            ]
        )

    def get_collections(self) -> object:
        self.events.append("get_collections")
        return SimpleNamespace(
            collections=[SimpleNamespace(name=name) for name in self.collections]
        )

    def get_collection(self, collection_name: str) -> object:
        self.events.append(f"get_collection:{collection_name}")
        params = self.collections[collection_name]
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=params)))

    def count(
        self,
        collection_name: str,
        count_filter: Filter | None = None,
        exact: bool = True,
    ) -> object:
        assert exact is True
        if count_filter is None:
            count = self.total_counts.get(collection_name, 0)
        else:
            condition = count_filter.must[0]
            count = self.version_counts.get(
                (collection_name, str(condition.match.value)),
                0,
            )
        return SimpleNamespace(count=count)

    def create_collection(self, *, collection_name: str, vectors_config: VectorParams) -> None:
        self.events.append(f"create_collection:{collection_name}")
        self.collections[collection_name] = vectors_config
        self.total_counts[collection_name] = 0

    def update_collection_aliases(self, change_aliases_operations: list[object]) -> None:
        self.events.append("update_collection_aliases")
        for operation in change_aliases_operations:
            if isinstance(operation, DeleteAliasOperation):
                self.aliases.pop(operation.delete_alias.alias_name, None)
            elif isinstance(operation, CreateAliasOperation):
                create = operation.create_alias
                self.aliases[create.alias_name] = create.collection_name
```

Have `count()` distinguish the unfiltered total from the filter on `embedding_model_version` so tests assert the exact filter is used.

- [ ] **Step 2: Write failing catalog and validation tests**

Cover these separate behaviors with tests named:

- `test_catalog_lookup_failure_does_not_fall_back_to_physical_name`
- `test_physical_collection_named_like_alias_is_a_conflict`
- `test_validation_requires_the_alias_to_exist`
- `test_alias_target_must_equal_configured_physical_name`
- `test_alias_target_must_exist_in_physical_catalog`
- `test_target_requires_one_dense_cosine_1024_vector`
- `test_nonempty_target_requires_every_point_to_match_version`
- `test_empty_expected_target_is_valid_before_first_ingestion`
- `test_correct_alias_schema_and_payload_version_are_valid`

For each failure assert `ProcessingError.code == "indexing_failed"` and a stable safe-message fragment.

- [ ] **Step 3: Run the tests and verify RED**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle.py -q
```

Expected: import failure because `indexing.qdrant_lifecycle` does not exist.

- [ ] **Step 4: Implement lifecycle types and fail-closed catalog reads**

Create `apps/data-worker/src/indexing/qdrant_lifecycle.py` around these public types:

```python
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, VectorParams

from core.config import Settings
from core.errors import ProcessingError
from embedding.bge_m3 import VECTOR_SIZE


@dataclass(frozen=True)
class CatalogState:
    alias_target: str | None
    physical_names: frozenset[str]


@dataclass(frozen=True)
class CollectionStats:
    total_points: int
    version_points: int | None


class QdrantLifecycle:
    def __init__(self, settings: Settings, client: QdrantClient) -> None:
        self.settings = settings
        self.client = client

    async def read_catalog(self, *, error_code: str = "indexing_failed") -> CatalogState:
        try:
            aliases = await asyncio.to_thread(self.client.get_aliases)
            collections = await asyncio.to_thread(self.client.get_collections)
        except Exception as error:
            raise ProcessingError(error_code, "Qdrant Alias and collection catalog is unavailable") from error
        alias_target = next(
            (
                item.collection_name
                for item in aliases.aliases
                if item.alias_name == self.settings.qdrant_collection_name
            ),
            None,
        )
        return CatalogState(
            alias_target=alias_target,
            physical_names=frozenset(item.name for item in collections.collections),
        )
```

Never catch a catalog exception and return the logical name.

- [ ] **Step 5: Implement schema and payload validation**

Implement `validate_physical(self, collection_name: str, *, expected_version: str | None, error_code: str = "indexing_failed") -> CollectionStats` and `validate_runtime_alias(self) -> CollectionStats` as public async methods.

`validate_physical()` must:

1. Read `get_collection(collection_name)` and require a single `VectorParams` with `size == VECTOR_SIZE` and `distance == Distance.COSINE`.
2. Call `count(collection_name, exact=True)` for total points.
3. When `expected_version` is not `None`, call `count(collection_name, count_filter=Filter(must=[FieldCondition(key="embedding_model_version", match=MatchValue(value=expected_version))]), exact=True)`.
4. Reject `total_points > 0 and version_points != total_points`.
5. Convert all Qdrant transport failures into `ProcessingError(error_code, safe_message)` without treating them as absence.

`validate_runtime_alias()` must read the catalog, reject a physical Collection with the logical Alias name, require the Alias, require its target to equal the expected physical name, require that target in `physical_names`, then call `validate_physical(settings.qdrant_expected_physical_collection_name, expected_version=settings.embedding_model_version)`.

- [ ] **Step 6: Verify GREEN**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle.py -q
uv run ruff check src/indexing/qdrant_lifecycle.py tests/test_qdrant_lifecycle.py
uv run ruff format --check src/indexing/qdrant_lifecycle.py tests/test_qdrant_lifecycle.py
```

- [ ] **Step 7: Commit Task 2**

```bash
git add apps/data-worker/src/indexing/qdrant_lifecycle.py \
  apps/data-worker/tests/test_qdrant_lifecycle.py
git commit -m "feat(data-worker): validate Qdrant lifecycle state"
```

---

### Task 3: Make Platform Init the Only Initial Creator

**Files:**
- Modify: `apps/data-worker/src/indexing/qdrant_lifecycle.py`
- Modify: `apps/data-worker/src/indexing/qdrant_index.py`
- Modify: `apps/data-worker/src/platform_init.py`
- Modify: `apps/data-worker/src/main.py`
- Modify: `apps/data-worker/src/git_import.py`
- Modify: `apps/data-worker/tests/test_qdrant_lifecycle.py`
- Modify: `apps/data-worker/tests/test_qdrant_index.py`
- Modify: `apps/data-worker/tests/test_platform_init.py`
- Modify: `apps/data-worker/tests/test_startup_preflight.py`
- Modify: `apps/data-worker/tests/test_git_import.py`

**Interfaces:**
- Produces: `QdrantLifecycle.initialize_alias() -> None`
- Produces: `QdrantIndex.initialize_collection() -> None`
- Produces: `QdrantIndex.validate_collection() -> None`
- Removes internal call sites of: `QdrantIndex.ensure_collection()`
- Consumes: Task 2 validation APIs.

- [ ] **Step 1: Write failing initialization state tests**

Add tests that assert call order and final catalog state:

- `test_fresh_init_creates_expected_physical_then_alias_and_reads_back`
- `test_existing_expected_physical_only_adds_missing_alias`
- `test_correct_existing_alias_is_idempotent`
- `test_init_rejects_physical_collection_named_like_alias`
- `test_init_rejects_existing_wrong_alias_target`
- `test_init_rejects_alias_readback_mismatch`

The fake client must mutate its Alias state when it receives `CreateAliasOperation`, and record `create_collection`, `update_collection_aliases`, and catalog reads in sequence.

- [ ] **Step 2: Write failing ownership/wiring tests**

Update fakes to expose distinct methods and assert:

```python
class Index:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    async def initialize_collection(self) -> None:
        self.events.append("initialize_collection")

    async def validate_collection(self) -> None:
        self.events.append("validate_collection")
```

- `run_platform_initialization()` calls only `initialize_collection()`.
- `run_worker()` calls only `validate_collection()` before repository and Redis construction.
- `import_git_repo()` calls only `validate_collection()`.
- A validation failure prevents consumer-group creation.

- [ ] **Step 3: Run focused tests and verify RED**

```bash
cd apps/data-worker
uv run pytest \
  tests/test_qdrant_lifecycle.py \
  tests/test_qdrant_index.py \
  tests/test_platform_init.py \
  tests/test_startup_preflight.py \
  tests/test_git_import.py -q
```

Expected: missing initialization/validation methods and old `ensure_collection()` calls.

- [ ] **Step 4: Implement initial creation**

In `QdrantLifecycle.initialize_alias()`:

1. Read the catalog and reject the logical-name physical conflict.
2. If an Alias exists, require the configured target and run normal validation; never switch it implicitly.
3. If no Alias exists and the expected physical Collection is missing, create it with `VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE)`.
4. Validate the expected physical Collection and payload version.
5. Submit one `CreateAliasOperation` without a delete operation.
6. Read the catalog again and require the exact requested mapping.

Wrap creation/update failures in `ProcessingError("indexing_failed", "Qdrant initial collection and Alias could not be created")`; never delete a Collection during recovery.

- [ ] **Step 5: Split QdrantIndex startup modes**

Replace the old ambiguous `ensure_collection()` behavior with explicit delegates. After the constructor creates `self.client`, construct `self.lifecycle = QdrantLifecycle(settings, self.client)`, then add:

```python
class QdrantIndex:
    async def initialize_collection(self) -> None:
        await self.lifecycle.initialize_alias()

    async def validate_collection(self) -> None:
        await self.lifecycle.validate_runtime_alias()
```

Delete `_resolve_physical_name()` and its silent fallback. Point replace/delete/retrieve calls continue using `self.collection`, the logical Alias.

- [ ] **Step 6: Wire ownership at call sites**

Apply these exact call choices:

```python
# platform_init.py
await index.initialize_collection()

# main.py and git_import.py
await index.validate_collection()
```

Do not add creation to Worker or Git paths.

- [ ] **Step 7: Verify GREEN and startup ordering**

```bash
cd apps/data-worker
uv run pytest \
  tests/test_qdrant_lifecycle.py \
  tests/test_qdrant_index.py \
  tests/test_platform_init.py \
  tests/test_startup_preflight.py \
  tests/test_git_import.py -q
rg -n "ensure_collection" src tests
```

Expected: focused tests pass; `rg` finds no production call to the removed ambiguous method.

- [ ] **Step 8: Commit Task 3**

```bash
git add apps/data-worker/src/indexing/qdrant_lifecycle.py \
  apps/data-worker/src/indexing/qdrant_index.py \
  apps/data-worker/src/platform_init.py \
  apps/data-worker/src/main.py \
  apps/data-worker/src/git_import.py \
  apps/data-worker/tests/test_qdrant_lifecycle.py \
  apps/data-worker/tests/test_qdrant_index.py \
  apps/data-worker/tests/test_platform_init.py \
  apps/data-worker/tests/test_startup_preflight.py \
  apps/data-worker/tests/test_git_import.py
git commit -m "fix(data-worker): make platform init own Qdrant creation"
```

---

### Task 4: Make Rebuild Payload Version Authoritative

**Files:**
- Modify: `apps/data-worker/src/indexing/qdrant_index.py`
- Modify: `apps/data-worker/src/rebuild_collection.py`
- Modify: `apps/data-worker/tests/test_qdrant_index.py`
- Modify: `apps/data-worker/tests/test_rebuild_collection.py`

**Interfaces:**
- Extends: `build_payload(*, document: DocumentRecord, chunk: ChunkRecord, embedding_model_name: str | None = None, embedding_model_version: str | None = None)`
- Preserves: normal ingestion defaults to authoritative Chunk metadata.
- Enforces: rebuild destination equals `settings.qdrant_expected_physical_collection_name`.
- Consumes: `QdrantLifecycle.validate_physical()`.

- [ ] **Step 1: Write failing payload override tests**

Add a focused test:

```python
def test_payload_allows_rebuild_to_override_stale_embedding_metadata() -> None:
    payload = build_payload(
        document=Document(),
        chunk=Chunk(),
        embedding_model_name="BAAI/bge-m3-v2",
        embedding_model_version="bge-m3-v2",
    )
    assert payload["embedding_model"] == "BAAI/bge-m3-v2"
    assert payload["embedding_model_version"] == "bge-m3-v2"
```

Keep the existing test proving the default still reads v1 metadata.

- [ ] **Step 2: Write failing rebuild tests with real PointStruct payload inspection**

Expand the rebuild fake repository/session and embedder so one ready current Document yields one retrieval Chunk whose metadata says v1 while Settings says v2. Add these tests:

- `test_v2_rebuild_forces_v2_payload_and_validates_total_and_version_counts`
- `test_rebuild_refuses_destination_other_than_configured_physical_name`
- `test_rebuild_rejects_total_count_mismatch`
- `test_rebuild_rejects_payload_version_count_mismatch`

The fake Qdrant client must retain full `PointStruct` instances and record both exact count calls.

- [ ] **Step 3: Run focused tests and verify RED**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_index.py tests/test_rebuild_collection.py -q
```

Expected: override arguments are unsupported and rebuild copies v1 metadata.

- [ ] **Step 4: Add explicit payload overrides**

Change the builder signature and only override when values are supplied. Compute the two payload values before the existing return statement:

```python
def build_payload(
    *,
    document: DocumentRecord,
    chunk: ChunkRecord,
    embedding_model_name: str | None = None,
    embedding_model_version: str | None = None,
) -> dict[str, Any]:
    metadata = chunk.metadata_json
    payload_embedding_model = embedding_model_name or document_embedding_name(metadata)
    payload_embedding_version = (
        embedding_model_version or document_embedding_version(metadata)
    )
```

In the existing payload dictionary, replace only the two embedding entries with:

```python
"embedding_model": payload_embedding_model,
"embedding_model_version": payload_embedding_version,
```

- [ ] **Step 5: Enforce rebuild destination and version counts**

Before creation:

```python
if new_collection_name != settings.qdrant_expected_physical_collection_name:
    raise ProcessingError("rebuild_failed", "rebuild target does not match configured physical collection")
```

Build every point with:

```python
payload=build_payload(
    document=document,
    chunk=chunk,
    embedding_model_name=settings.embedding_model_name,
    embedding_model_version=settings.embedding_model_version,
)
```

After all upserts call:

```python
lifecycle = QdrantLifecycle(settings, qdrant)
stats = await lifecycle.validate_physical(
    new_collection_name,
    expected_version=settings.embedding_model_version,
    error_code="rebuild_failed",
)
```

Require both `stats.total_points == total_chunks` and `stats.version_points == total_chunks`.

- [ ] **Step 6: Verify GREEN**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_index.py tests/test_rebuild_collection.py -q
```

- [ ] **Step 7: Commit Task 4**

```bash
git add apps/data-worker/src/indexing/qdrant_index.py \
  apps/data-worker/src/rebuild_collection.py \
  apps/data-worker/tests/test_qdrant_index.py \
  apps/data-worker/tests/test_rebuild_collection.py
git commit -m "fix(data-worker): stamp rebuild payload version"
```

---

### Task 5: Guard Alias Switching and Rollback

**Files:**
- Modify: `apps/data-worker/src/indexing/qdrant_lifecycle.py`
- Modify: `apps/data-worker/src/rebuild_collection.py`
- Modify: `apps/data-worker/tests/test_qdrant_lifecycle.py`
- Modify: `apps/data-worker/tests/test_rebuild_collection.py`

**Interfaces:**
- Produces: `QdrantLifecycle.switch_alias(target_collection: str) -> None`
- Changes: `switch_alias(settings: Settings, target_collection: str, client: QdrantClient) -> None`
- Preserves: one Qdrant request containing delete-old and create-new Alias operations.

- [ ] **Step 1: Write failing switch decision tests**

Cover each decision separately:

- `test_switch_requires_existing_alias_and_source_collection`
- `test_switch_target_must_equal_configured_physical_name`
- `test_switch_prevalidates_target_schema_and_payload_version`
- `test_nonempty_source_cannot_switch_to_empty_target`
- `test_already_on_valid_target_is_idempotent`
- `test_switch_updates_alias_once_and_reads_back_requested_target`
- `test_switch_failure_with_old_alias_still_present_fails`
- `test_switch_timeout_is_success_when_readback_observes_new_target`
- `test_success_response_with_wrong_readback_fails`
- `test_rollback_v2_to_v1_uses_restored_v1_settings`

The fake client must support failure modes before mutation and after mutation to model transport ambiguity.

- [ ] **Step 2: Run focused tests and verify RED**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle.py tests/test_rebuild_collection.py -q
```

Expected: existing switch performs no preflight and no readback.

- [ ] **Step 3: Implement switch preflight**

`QdrantLifecycle.switch_alias()` must:

1. Require `target_collection == settings.qdrant_expected_physical_collection_name`.
2. Read the catalog and reject logical-name physical conflict.
3. Require the current Alias and its physical source target.
4. Validate source schema/count with `expected_version=None` because an upgrade source may be the previous version.
5. Validate target schema/count with `expected_version=settings.embedding_model_version`.
6. Reject `source.total_points > 0 and target.total_points == 0`.
7. Return without update when already on the valid target.

- [ ] **Step 4: Implement atomic update and readback**

Build one operation list:

```python
[
    DeleteAliasOperation(delete_alias=DeleteAlias(alias_name=logical_alias)),
    CreateAliasOperation(
        create_alias=CreateAlias(
            alias_name=logical_alias,
            collection_name=target_collection,
        )
    ),
]
```

Call `update_collection_aliases()` once. Whether it returns or raises, read the catalog again:

- observed target equals requested target: success;
- observed target differs: raise `ProcessingError("rebuild_failed", "Qdrant Alias switch could not be confirmed")`;
- readback itself fails: fail closed and chain the transport error.

Do not delete Collections in any failure path.

- [ ] **Step 5: Route CLI switch and rollback through Settings**

Change the wrapper to:

```python
async def switch_alias(
    settings: Settings,
    *,
    target_collection: str,
    client: QdrantClient,
) -> None:
    await QdrantLifecycle(settings, client).switch_alias(target_collection)
```

Update `main()` and tests. Rollback tests must construct restored v1 Settings rather than switching to v1 while Settings still expects v2.

- [ ] **Step 6: Verify GREEN**

```bash
cd apps/data-worker
uv run pytest tests/test_qdrant_lifecycle.py tests/test_rebuild_collection.py -q
```

- [ ] **Step 7: Commit Task 5**

```bash
git add apps/data-worker/src/indexing/qdrant_lifecycle.py \
  apps/data-worker/src/rebuild_collection.py \
  apps/data-worker/tests/test_qdrant_lifecycle.py \
  apps/data-worker/tests/test_rebuild_collection.py
git commit -m "fix(data-worker): preflight Qdrant Alias switches"
```

---

### Task 6: Add Ephemeral Docker Qdrant Acceptance Test and Operator Documentation

**Files:**
- Create: `apps/data-worker/integration_tests/test_qdrant_lifecycle.py`
- Create: `infra/scripts/run-qdrant-lifecycle-integration-tests.sh`
- Modify: `apps/data-worker/README.md`

**Interfaces:**
- Consumes: `TEST_QDRANT_URL` only in the explicit integration runner.
- Preserves: default `uv run pytest` collection under `apps/data-worker/tests`; Docker tests do not add normal-suite skips.
- Produces: isolated Compose project `knowledgeos-qdrant-lifecycle-test` with no volumes.

- [ ] **Step 1: Write the real Qdrant lifecycle test**

Create `apps/data-worker/integration_tests/test_qdrant_lifecycle.py`. Require `TEST_QDRANT_URL`; fail rather than skip when the explicit runner invokes the file. Use the real `QdrantClient` and fixed test-only names against the ephemeral container.

The test must:

1. Initialize fresh v1 state and assert the physical Collection exists while `current` is only an Alias.
2. Upsert one v1 point with a non-zero 1024-dimensional vector and v1 payload.
3. Create and populate physical v2 with one v2 point.
4. Switch with v2 Settings and read back `current -> v2`.
5. Restore v1 Settings and switch back to v1.
6. Assert both physical Collections still exist after rollback.

Use `try/finally` only to close the client; do not delete Collections because the whole no-volume container is removed by the runner.

- [ ] **Step 2: Verify the test cannot pass without infrastructure**

```bash
cd apps/data-worker
env -u TEST_QDRANT_URL uv run pytest integration_tests/test_qdrant_lifecycle.py -q
```

Expected: non-zero with an explicit `TEST_QDRANT_URL is required` message, not a skip.

- [ ] **Step 3: Create the isolated runner**

Create `infra/scripts/run-qdrant-lifecycle-integration-tests.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_dir="$repo_root/infra/compose"
test_env="$compose_dir/.env.test"
project_name="knowledgeos-qdrant-lifecycle-test"

if [[ ! -f "$test_env" ]]; then
  echo "Create $test_env from .env.test.example before running Qdrant lifecycle tests." >&2
  exit 2
fi

cleanup() {
  docker compose --project-name "$project_name" --env-file "$test_env" \
    -f "$compose_dir/docker-compose.test.yml" down --remove-orphans
}
trap cleanup EXIT

docker compose --project-name "$project_name" --env-file "$test_env" \
  -f "$compose_dir/docker-compose.test.yml" up -d --wait qdrant

cd "$repo_root/apps/data-worker"
TEST_QDRANT_URL="http://127.0.0.1:6433" \
  uv run pytest integration_tests/test_qdrant_lifecycle.py -q
```

Do not call `down -v`, do not use the development Compose project, and do not declare volumes.

- [ ] **Step 4: Document operator commands and maintenance fence**

Update `apps/data-worker/README.md` with:

- logical and physical naming contract;
- the three environment variables;
- platform-init versus normal startup ownership;
- rebuild, switch, and rollback command examples;
- maintenance-fence ordering;
- explicit physical-`current` conflict handling;
- note that old Collections are retained and Alias mapping must be recorded separately from snapshots.

- [ ] **Step 5: Run the Docker acceptance test and normal suite**

```bash
bash infra/scripts/run-qdrant-lifecycle-integration-tests.sh
cd apps/data-worker
uv run pytest -q
```

Expected: real lifecycle test passes; normal Worker suite has zero skips.

- [ ] **Step 6: Commit Task 6**

```bash
git add apps/data-worker/integration_tests/test_qdrant_lifecycle.py \
  apps/data-worker/README.md \
  infra/scripts/run-qdrant-lifecycle-integration-tests.sh
git commit -m "test(data-worker): verify Qdrant lifecycle in Docker"
```

---

### Task 7: Full Verification and Independent Review

**Files:**
- Verify only unless review finds an issue.
- Any review fix must be a new commit; do not amend prior commits.

**Interfaces:**
- Consumes all Task 1–6 deliverables.
- Produces final evidence and a merge/no-merge recommendation.

- [ ] **Step 1: Run Worker full verification**

```bash
cd apps/data-worker
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Require zero failures and zero skipped tests in the normal Worker suite.

- [ ] **Step 2: Run real Qdrant lifecycle verification**

```bash
bash infra/scripts/run-qdrant-lifecycle-integration-tests.sh
```

Require fresh initialization, v1→v2 switch, and v2→v1 rollback to pass against Qdrant 1.13.4.

- [ ] **Step 3: Re-run API and Compose gates affected by shared infrastructure**

```bash
bash infra/scripts/run-api-integration-tests.sh
cd infra/compose
docker compose --env-file .env.example -f docker-compose.yml config --quiet
docker compose --env-file .env.test.example -f docker-compose.test.yml config --quiet
docker compose --env-file .env.example --env-file .env.test.example \
  -f docker-compose.yml -f docker-compose.test.yml config --quiet
```

Require API integration zero skip and all Compose renders to exit 0.

- [ ] **Step 4: Re-run the RAG Alias/version contract tests**

```bash
cd apps/rag-service
uv run pytest tests/test_config.py tests/test_qdrant.py tests/test_retrieval.py -q
```

This confirms RAG still addresses the logical Alias and filters the configured payload version.

- [ ] **Step 5: Verify repository state**

```bash
git diff --check "$(git merge-base main HEAD)" HEAD
git status --short
git log --oneline main..HEAD
```

Require a clean worktree and only planned files in the branch range.

- [ ] **Step 6: Request independent read-only code review**

Review `main..HEAD` against the approved spec, focusing on:

- fail-closed catalog errors;
- distinction between Alias and physical Collection;
- initial-create ownership;
- payload-version counting;
- ambiguous switch readback;
- rollback with restored Settings;
- Docker isolation and absence of development-volume mutations.

Fix Critical and Important findings in new commits, repeat affected tests, and request re-review.

- [ ] **Step 7: Hand off without merge or push**

Report branch, worktree, commit list, full test counts, Docker evidence, review findings, and remaining operational risks. Do not merge or push until the main controller approves.
