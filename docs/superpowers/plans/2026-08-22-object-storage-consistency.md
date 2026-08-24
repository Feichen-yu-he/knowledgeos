# Object Storage Consistency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make API document uploads recoverable across PostgreSQL and MinIO without changing the existing successful HTTP contract or ever deleting an object that may be referenced by committed database facts.

**Architecture:** Persist a PostgreSQL Object Write Intent before every API-owned object mutation, write and verify the immutable MinIO object outside document-family locks, then atomically create `Document + IngestionJob + Outbox` and mark the intent referenced. A separate leased Reconciler resolves crashes and ambiguous outcomes by checking authoritative PostgreSQL facts before any exact-object cleanup.

**Tech Stack:** Python 3.13 tests / Python 3.11 containers, FastAPI, SQLAlchemy 2 async, Alembic, PostgreSQL native enums and partial indexes, boto3/botocore, MinIO/S3, pytest, Docker Compose, Ruff.

**Spec:** `docs/superpowers/specs/2026-08-22-object-storage-consistency-design.md`

## Global Constraints

- Start from spec commit `8131b8d049392a0beee4aaf341bff1748cb6ea39` on branch `codex/object-storage-consistency`.
- Preserve `POST /api/v1/knowledge-bases/{knowledge_base_id}/documents`, `POST /api/v1/documents/{document_id}/versions`, and their existing successful 201 response schemas.
- Do not modify `apps/web/**`, `apps/data-worker/**`, `apps/rag-service/**`, `packages/contracts/**`, or Qdrant lifecycle behavior.
- Do not add a public upload-session endpoint, presigned upload, or idempotency-key contract.
- No MinIO call may execute while a document, document family, or object-write intent row lock is held.
- Any exception returned by PostgreSQL `commit()` is an ambiguous result; do not infer rollback from exception type.
- Automatic deletion requires authoritative-primary proof that no matching Document/Job/Outbox exists and exact key/size/checksum ownership of the object.
- `manual_review` never triggers automatic overwrite or deletion and blocks another unresolved version intent for the same family.
- All synchronous boto3 calls run outside the event loop with bounded timeouts.
- Reconciler lease duration must be at least object-operation timeout plus writeback margin.
- Use TDD for every behavior: record focused RED, make the minimum implementation GREEN, run the focused regression, and commit before the next task.
- Preserve existing user work and worktrees; do not amend, merge, push, force, or delete branches during task implementation.

---

## File Map

### New production files

- `apps/api/src/modules/document/object_write.py`: Object Write state enum, ORM model, immutable DTOs, and state predicates.
- `apps/api/src/modules/document/object_write_service.py`: reservation, object verification, finalization, ambiguous-commit readback, and safe upload orchestration.
- `apps/api/src/modules/document/object_write_repository.py`: Reconciler claims, authoritative reference inspection, lease-checked writeback, metrics, and PostgreSQL-clock scheduling.
- `apps/api/src/modules/document/object_write_reconciler.py`: storage-facing recovery decision engine, retry policy, cancellation handling, loop, and standalone process entrypoint.
- `apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py`: additive enum/table/index migration and guarded downgrade.

### New test files

- `apps/api/tests/test_document_object_write.py`: ORM metadata, state predicates, DTO construction, and configuration rules.
- `apps/api/tests/test_document_object_write_migration.py`: migration/ORM parity and guarded downgrade unit tests.
- `apps/api/tests/test_document_object_write_migration_postgres.py`: real PostgreSQL upgrade/downgrade/upgrade and constraint tests.
- `apps/api/tests/test_object_storage_client.py`: conditional PUT, stat normalization, conflict, safe errors, and delete-readback unit tests.
- `apps/api/tests/test_object_write_service.py`: reservation/finalization/ambiguous-result orchestration with deterministic fakes.
- `apps/api/tests/test_object_write_repository.py`: claim, reference inspection, lease, state writeback, and metrics tests.
- `apps/api/tests/test_object_write_reconciler.py`: recovery matrix, backoff, cancellation, and loop tests.
- `apps/api/tests/test_object_write_integration.py`: real PostgreSQL + MinIO upload, crash recovery, concurrent version, and multi-owner tests.

### Existing files to modify

- `apps/api/src/core/config.py`: bounded object-write and object-storage timeout settings.
- `apps/api/src/clients/object_storage.py`: immutable conditional write and structured stat interface.
- `apps/api/src/modules/__init__.py`: register the new ORM model.
- `apps/api/src/modules/document/service.py`: delegate upload/version orchestration and guard delete during unresolved family intent.
- `apps/api/src/api/routes/documents.py`: map safe object-write availability errors to existing 503 behavior.
- `apps/api/tests/test_domain_metadata.py`: include the new table and timestamp/constraint assertions.
- `apps/api/tests/test_knowledge_base_routes.py`: preserve public route behavior and remove obsolete immediate-compensation assertions.
- `apps/api/tests/conftest.py`: expose the existing isolated PostgreSQL/MinIO settings to the new real tests without weakening fail-fast configuration.
- `infra/compose/docker-compose.yml`: add the independent Reconciler process and validated settings.
- `infra/README.md`: document states, recovery, operations, deployment, and rollback.

---

### Task 1: Freeze the Intent Schema, Migration, and Configuration Contract

**Files:**
- Create: `apps/api/src/modules/document/object_write.py`
- Create: `apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py`
- Create: `apps/api/tests/test_document_object_write.py`
- Create: `apps/api/tests/test_document_object_write_migration.py`
- Create: `apps/api/tests/test_document_object_write_migration_postgres.py`
- Modify: `apps/api/src/modules/__init__.py`
- Modify: `apps/api/src/core/config.py`
- Modify: `apps/api/tests/test_domain_metadata.py`

**Interfaces:**
- Produces: `ObjectWriteState`, `DocumentObjectWriteIntent`, `ObjectWriteIdentity`, `UNRESOLVED_OBJECT_WRITE_STATES`, `RECONCILABLE_OBJECT_WRITE_STATES`.
- Produces settings: `object_write_reconciler_poll_seconds`, `object_write_reconciler_batch_size`, `object_write_reconciler_lease_seconds`, `object_write_reconciler_grace_seconds`, `object_write_reconciler_retry_base_seconds`, `object_write_reconciler_retry_max_seconds`, `object_write_reconciler_max_failures`, `object_storage_operation_timeout_seconds`, `object_write_reconciler_writeback_margin_seconds`.
- Consumes: existing `Base`, `enum_values`, PostgreSQL model conventions, migration head `20260821_0011`.

- [ ] **Step 1: Write metadata and Settings RED tests**

Add exact assertions equivalent to:

```python
def test_object_write_metadata_is_registered() -> None:
    table = Base.metadata.tables["document_object_write_intents"]
    assert table.c.state.type.enums == [state.value for state in ObjectWriteState]
    assert table.c.document_id.unique
    assert table.c.ingestion_job_id.unique
    assert table.c.object_key.unique
    assert table.c.last_error.type.length == 1000


def test_object_write_settings_require_safe_lease() -> None:
    with pytest.raises(ValueError, match="object write reconciler lease"):
        Settings(
            object_write_reconciler_lease_seconds=10,
            object_storage_operation_timeout_seconds=8,
            object_write_reconciler_writeback_margin_seconds=3,
        )


def test_object_write_retry_bounds_are_validated() -> None:
    with pytest.raises(ValueError, match="object write reconciler retry base"):
        Settings(
            object_write_reconciler_retry_base_seconds=11,
            object_write_reconciler_retry_max_seconds=10,
        )
```

Update the domain table count and expected timestamp map so the new table is mandatory.

- [ ] **Step 2: Write migration RED tests**

Load revision `20260822_0012` like the existing migration unit tests and assert:

```python
assert migration.revision == "20260822_0012"
assert migration.down_revision == "20260821_0011"
assert created_table.name == "document_object_write_intents"
assert "uq_document_object_write_document_id" in constraint_names
assert "uq_document_object_write_ingestion_job_id" in constraint_names
assert "uq_document_object_write_object_key" in constraint_names
assert "uq_document_object_write_unresolved_family" in index_names
assert "ix_document_object_write_due" in index_names
```

Add a downgrade test whose fake bind reports one `reserved` row and require a
`RuntimeError` containing `unresolved document object write intents exist`; verify no
drop operation is recorded.

- [ ] **Step 3: Run the focused tests and capture RED**

Run:

```bash
cd apps/api
uv run pytest \
  tests/test_document_object_write.py \
  tests/test_document_object_write_migration.py \
  tests/test_domain_metadata.py -q
```

Expected: collection/import failures because the enum, model, migration, and Settings
fields do not exist.

- [ ] **Step 4: Implement the enum, DTO, and ORM model**

Create the following public shape in `object_write.py`:

```python
class ObjectWriteState(StrEnum):
    RESERVED = "reserved"
    OBJECT_VERIFIED = "object_verified"
    REFERENCED = "referenced"
    CLEANUP_PENDING = "cleanup_pending"
    CLEANED = "cleaned"
    MANUAL_REVIEW = "manual_review"


UNRESOLVED_OBJECT_WRITE_STATES = frozenset(
    {
        ObjectWriteState.RESERVED,
        ObjectWriteState.OBJECT_VERIFIED,
        ObjectWriteState.CLEANUP_PENDING,
        ObjectWriteState.MANUAL_REVIEW,
    }
)
RECONCILABLE_OBJECT_WRITE_STATES = frozenset(
    {
        ObjectWriteState.RESERVED,
        ObjectWriteState.OBJECT_VERIFIED,
        ObjectWriteState.CLEANUP_PENDING,
    }
)


@dataclass(frozen=True, slots=True)
class ObjectWriteIdentity:
    intent_id: UUID
    document_id: UUID
    ingestion_job_id: UUID
    tenant_id: UUID
    knowledge_base_id: UUID
    document_family_id: UUID
    version: int
    source_document_id: UUID | None
    object_key: str
    expected_checksum: str
    file_size_bytes: int
    mime_type: str
```

Implement `DocumentObjectWriteIntent` with every field and constraint from spec section
5. Use PostgreSQL partial predicates that name the exact unresolved/reconcilable enum
values; do not use `completed_at IS NULL` as a substitute because `manual_review` is
terminal but must continue blocking a family.

- [ ] **Step 5: Add Settings defaults and cross-field validation**

Use these defaults:

```python
object_write_reconciler_poll_seconds: float = Field(default=2, gt=0, le=60)
object_write_reconciler_batch_size: int = Field(default=50, ge=1, le=500)
object_write_reconciler_lease_seconds: float = Field(default=30, gt=0, le=300)
object_write_reconciler_grace_seconds: float = Field(default=600, ge=60, le=86_400)
object_write_reconciler_retry_base_seconds: float = Field(default=5, gt=0, le=300)
object_write_reconciler_retry_max_seconds: float = Field(default=900, gt=0, le=86_400)
object_write_reconciler_max_failures: int = Field(default=20, ge=1, le=1000)
object_storage_operation_timeout_seconds: float = Field(default=10, gt=0, le=120)
object_write_reconciler_writeback_margin_seconds: float = Field(default=5, gt=0, le=60)
```

Extend the existing model validator with the lease/timeout/margin and retry-bound rules.

- [ ] **Step 6: Implement migration 0012**

Create the native enum, table, constraints, and indexes exactly matching the ORM. The
downgrade must query unresolved states before dropping anything:

```sql
SELECT count(*)
FROM document_object_write_intents
WHERE state IN (
  'reserved'::document_object_write_state,
  'object_verified'::document_object_write_state,
  'cleanup_pending'::document_object_write_state,
  'manual_review'::document_object_write_state
)
```

If count is non-zero, raise the frozen safe error. Otherwise drop indexes/table and then
drop `document_object_write_state` with `checkfirst=False`.

- [ ] **Step 7: Run focused GREEN and real migration tests**

Run:

```bash
cd apps/api
uv run pytest \
  tests/test_document_object_write.py \
  tests/test_document_object_write_migration.py \
  tests/test_domain_metadata.py -q
TEST_DATABASE_URL="$TEST_DATABASE_URL" uv run pytest \
  tests/test_document_object_write_migration_postgres.py -q
uv run alembic heads
uv run ruff check .
uv run ruff format --check .
```

Expected: all focused tests pass; Alembic reports only `20260822_0012 (head)`. When
`TEST_DATABASE_URL` is configured but unavailable, the PostgreSQL test must fail rather
than skip.

- [ ] **Step 8: Commit Task 1**

```bash
git add apps/api/src/modules/document/object_write.py \
  apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py \
  apps/api/src/modules/__init__.py apps/api/src/core/config.py \
  apps/api/tests/test_document_object_write.py \
  apps/api/tests/test_document_object_write_migration.py \
  apps/api/tests/test_document_object_write_migration_postgres.py \
  apps/api/tests/test_domain_metadata.py
git diff --cached --check
git commit -m "feat(api): persist document object write intents"
```

---

### Task 2: Make Object Writes Immutable and Readback-Verifiable

**Files:**
- Modify: `apps/api/src/clients/object_storage.py`
- Create: `apps/api/tests/test_object_storage_client.py`

**Interfaces:**
- Produces: `OBJECT_CHECKSUM_METADATA_KEY`, `StoredObject`, `ObjectStorageConflictError`.
- Produces: `ObjectStorageClient.put_bytes_if_absent(...) -> StoredObject`, `ObjectStorageClient.stat_object(...) -> StoredObject | None`.
- Preserves: `delete_object(key: str) -> None` for idempotent mutation; callers must use `stat_object` for confirmation.
- Consumes: `Settings.object_storage_operation_timeout_seconds` from Task 1.

- [ ] **Step 1: Write conditional-write and stat RED tests**

Use a recording fake boto client and construct the adapter with `__new__` to avoid real
credentials. Assert:

```python
stored = await storage.put_bytes_if_absent(
    key="tenants/t/kb/k/documents/d/v1/a.txt",
    content=b"body",
    content_type="text/plain",
    checksum_sha256="230d8358dc8e8890b4c58deeb62912ee2f20357ae92a5cc861b98e68fe31acb5",
)
assert fake.put_calls[0]["IfNoneMatch"] == "*"
assert fake.put_calls[0]["Metadata"][OBJECT_CHECKSUM_METADATA_KEY] == stored.checksum_sha256
assert stored.content_length == 4
```

Cover HEAD 404 returning `None`, metadata normalization to lowercase, content length,
ETag trimming, and credential-bearing provider errors producing only safe messages.
For conditional-PUT 409/412, require an immediate HEAD: an exact size/checksum returns the
existing `StoredObject`, while an absent or mismatched object raises
`ObjectStorageConflictError`. Non-404 HEAD errors raise `ObjectStorageError`.

- [ ] **Step 2: Run the focused tests and capture RED**

```bash
cd apps/api
uv run pytest tests/test_object_storage_client.py -q
```

Expected: import/attribute failures for the new DTO, conflict error, and methods.

- [ ] **Step 3: Implement the exact adapter contract**

Add:

```python
OBJECT_CHECKSUM_METADATA_KEY = "knowledgeos-sha256"


@dataclass(frozen=True, slots=True)
class StoredObject:
    content_length: int
    etag: str | None
    checksum_sha256: str | None


class ObjectStorageConflictError(ObjectStorageError):
    """The immutable destination already exists or cannot be proven to belong to this write."""
```

`put_bytes_if_absent` must call boto3 `put_object` with `IfNoneMatch="*"`, content type,
body, and checksum metadata inside `asyncio.timeout`. After PUT, and also after a
conditional 409/412 response, it must call `stat_object`; exact identity returns the
`StoredObject`, absence raises a stable availability error, and nonmatching
size/checksum raises `ObjectStorageConflictError`. Do not return the raw boto error.

`stat_object` must run `head_object` in `asyncio.to_thread`, return `None` only for a
confirmed 404, and never reinterpret 401/403/5xx as absence.

- [ ] **Step 4: Prove timeout and cancellation leave an ambiguous result**

Add tests where the fake blocking PUT completes after the awaiting task is cancelled or
times out. Timeout raises a safe availability error; caller cancellation remains
`CancelledError`. In both cases a later `stat_object` may observe the exact object. Do
not add an inline delete to either path.

- [ ] **Step 5: Run focused GREEN, Ruff, and formatting**

```bash
cd apps/api
uv run pytest tests/test_object_storage_client.py -q
uv run ruff check src/clients/object_storage.py tests/test_object_storage_client.py
uv run ruff format --check src/clients/object_storage.py tests/test_object_storage_client.py
```

- [ ] **Step 6: Commit Task 2**

```bash
git add apps/api/src/clients/object_storage.py apps/api/tests/test_object_storage_client.py
git diff --cached --check
git commit -m "fix(api): make document object writes immutable"
```

---

### Task 3: Orchestrate Reservation, Finalization, and Ambiguous Commit Readback

**Files:**
- Create: `apps/api/src/modules/document/object_write_service.py`
- Create: `apps/api/tests/test_object_write_service.py`
- Modify: `apps/api/src/modules/document/service.py`
- Modify: `apps/api/src/api/routes/documents.py`
- Modify: `apps/api/tests/test_knowledge_base_routes.py`

**Interfaces:**
- Produces: `ObjectWriteUnavailableError`, `ObjectWriteConflictError`, `ReservedObjectWrite`, `FinalizedObjectWrite`.
- Produces: `reserve_initial_write(...)`, `reserve_version_write(...)`, `write_and_finalize(...)`, `readback_finalized_write(...)`.
- Preserves: existing `upload_document(...)` and `create_document_version(...)` call signatures and response DTOs; add only an optional injected `session_factory` defaulting to `AsyncSessionLocal` for tests.
- Consumes: Task 1 identity/model/settings and Task 2 immutable storage interface.

Freeze the orchestration signatures used by `service.py`:

```python
async def reserve_initial_write(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
    upload: ValidatedUpload,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
) -> ReservedObjectWrite: ...


async def reserve_version_write(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    document_id: UUID,
    upload: ValidatedUpload,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
) -> ReservedObjectWrite: ...


async def write_and_finalize(
    session: AsyncSession,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    reservation: ReservedObjectWrite,
    upload: ValidatedUpload,
    object_storage: ObjectStorageClient,
) -> FinalizedObjectWrite: ...


async def readback_finalized_write(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
) -> FinalizedObjectWrite | None: ...
```

- [ ] **Step 1: Write reservation and lock-release RED tests**

Create deterministic IDs and a fake session that records commits and row-lock lifetime.
Require this event order for a version upload:

```python
assert events == [
    "family_lock_acquired",
    "intent_inserted",
    "reservation_committed",
    "family_lock_released",
    "object_put_started",
    "object_head_verified",
    "finalization_started",
    "finalization_committed",
]
```

Add a real PostgreSQL barrier test in `test_knowledge_base_routes.py`: block MinIO PUT,
then use a second session to acquire the source Document `FOR UPDATE NOWAIT`. It must
succeed while PUT is blocked.

- [ ] **Step 2: Write ambiguous outcome RED tests**

Cover these exact scenarios:

```python
async def test_put_error_with_exact_head_continues_to_finalize(): ...
async def test_commit_applies_then_raises_and_readback_returns_success(): ...
async def test_commit_unknown_and_readback_unavailable_never_deletes(): ...
async def test_partial_readback_enters_manual_review_without_delete(): ...
async def test_reservation_commit_error_never_starts_put_without_exact_intent_readback(): ...
async def test_cancel_during_put_propagates_and_leaves_reconcilable_intent(): ...
```

Each delete prohibition test must assert `storage.delete_calls == []`.

- [ ] **Step 3: Run focused RED**

```bash
cd apps/api
uv run pytest \
  tests/test_object_write_service.py \
  tests/test_knowledge_base_routes.py::test_upload_releases_database_locks_before_object_put \
  tests/test_knowledge_base_routes.py::test_version_upload_releases_family_lock_before_object_put \
  -q
```

Expected: new service imports/functions are absent and the current version upload retains
the row lock while calling object storage.

- [ ] **Step 4: Implement reservation DTOs and short transactions**

Define:

```python
@dataclass(frozen=True, slots=True)
class ReservedObjectWrite:
    identity: ObjectWriteIdentity
    original_filename: str
    safe_filename: str
    security_level: int
    owner: str | None
    effective_date: date | None
    expiry_date: date | None
    created_by_user_id: UUID


@dataclass(frozen=True, slots=True)
class FinalizedObjectWrite:
    document: Document
    ingestion_job: IngestionJob
```

`reserve_initial_write` allocates intent/document/job/family IDs and commits the intent.
`reserve_version_write` briefly locks and validates the current family, allocates the next
version, inserts the intent, and commits before returning. Catch reservation commit errors,
rollback, and use a new authoritative session to require an exact intent before allowing
the object PUT.

- [ ] **Step 5: Implement exact storage verification and finalization**

`write_and_finalize` must:

1. call `put_bytes_if_absent`;
2. on any non-cancellation `ObjectStorageError`, call `stat_object` and continue only on
   exact size and checksum; confirmed absence remains unavailable, unavailable HEAD
   retains the intent, and mismatched identity raises `ObjectWriteConflictError`;
3. mark `object_verified` in a short transaction;
4. lock the intent, require no active lease and an eligible state, revalidate the
   knowledge base/family, insert Document with the predetermined ID, insert Job with the
   predetermined ID, stage the existing v2 outbox, and mark the intent referenced;
5. explicitly call commit so the commit boundary is known;
6. on commit exception, rollback and call `readback_finalized_write` using a new session.

`readback_finalized_write` returns success only when Document, Job, Outbox, and Intent
all match tenant, IDs, family, version, object key, checksum, and job type. Absence returns
an unavailable result and schedules cleanup after grace; any partial/mismatched state
becomes `manual_review`.

- [ ] **Step 6: Wire existing service and routes without changing success contracts**

Keep `upload_document` and `create_document_version` as the route-facing functions but
delegate their object write paths to the new service. Map `ObjectWriteUnavailableError`
to the same safe 503 class used for object-storage unavailability. Map active-family and
object ownership conflicts to existing 409 behavior.

Remove `_compensate_object_upload` and update the old tests that expected immediate
deletion. Replace them with assertions that a durable `cleanup_pending` intent exists and
that no request-path delete occurred.

In `delete_document`, query unresolved intents for the document family under the same
lock and raise `DocumentDeleteConflictError` when one exists.

- [ ] **Step 7: Add concurrency and public-contract GREEN tests**

Add real integration assertions:

```python
assert response.status_code == 201
assert set(response.json()) == {"document", "ingestion_job"}
assert persisted_intent.state is ObjectWriteState.REFERENCED
assert persisted_intent.document_id == persisted_document.id
assert persisted_intent.ingestion_job_id == persisted_job.id
```

Run two concurrent version reservations and require one 201 and one 409. Start a version
reservation and require delete of its current document to return 409. Verify the existing
initial/version happy-path response JSON has no new field.

- [ ] **Step 8: Run focused and API regression GREEN**

```bash
cd apps/api
uv run pytest \
  tests/test_object_write_service.py \
  tests/test_knowledge_base_routes.py -q
uv run ruff check .
uv run ruff format --check .
```

- [ ] **Step 9: Commit Task 3**

```bash
git add apps/api/src/modules/document/object_write_service.py \
  apps/api/src/modules/document/service.py apps/api/src/api/routes/documents.py \
  apps/api/tests/test_object_write_service.py \
  apps/api/tests/test_knowledge_base_routes.py
git diff --cached --check
git commit -m "fix(api): reconcile document upload commit outcomes"
```

---

### Task 4: Implement the Leased PostgreSQL Recovery Repository

**Files:**
- Create: `apps/api/src/modules/document/object_write_repository.py`
- Create: `apps/api/tests/test_object_write_repository.py`

**Interfaces:**
- Produces: `ClaimedObjectWrite`, `ReferenceStatus`, `ReferenceInspection`, `ObjectWriteMetrics`, `PostgresObjectWriteRepository`.
- Produces repository methods: `claim_due`, `inspect_reference`, `record_referenced`, `defer_until_grace`, `record_cleaned`, `record_manual_review`, `record_failed`, `metrics`.
- Consumes: Task 1 model/identity/state and existing `async_sessionmaker[AsyncSession]` pattern.

Use these immutable public result shapes so Task 5 has no inferred fields:

```python
@dataclass(frozen=True, slots=True)
class ClaimedObjectWrite:
    identity: ObjectWriteIdentity
    state: ObjectWriteState
    cleanup_after: datetime
    failure_count: int
    database_now: datetime


@dataclass(frozen=True, slots=True)
class ObjectWriteMetrics:
    backlog_count: int
    manual_review_count: int
    failure_count: int
    oldest_unresolved_at: datetime | None
    last_error: str | None
```

Repository signatures are:

```python
async def claim_due(*, owner: str, lease_seconds: float, batch_size: int) -> list[ClaimedObjectWrite]: ...
async def inspect_reference(*, intent_id: UUID) -> ReferenceInspection: ...
async def record_referenced(*, intent_id: UUID, owner: str) -> bool: ...
async def defer_until_grace(*, intent_id: UUID, owner: str, cleanup_after: datetime) -> bool: ...
async def record_cleaned(*, intent_id: UUID, owner: str) -> bool: ...
async def record_manual_review(*, intent_id: UUID, owner: str, error: str) -> bool: ...
async def record_failed(*, intent_id: UUID, owner: str, retry_delay_seconds: float, error: str) -> bool: ...
async def metrics() -> ObjectWriteMetrics: ...
```

- [ ] **Step 1: Write claim and lease RED tests**

Require a claim query equivalent to:

```sql
SELECT ...
FROM document_object_write_intents
WHERE state IN ('reserved', 'object_verified', 'cleanup_pending')
  AND next_attempt_at <= clock_timestamp()
  AND (lease_owner IS NULL OR lease_expires_at <= clock_timestamp())
ORDER BY next_attempt_at, created_at
FOR UPDATE SKIP LOCKED
LIMIT :batch_size
```

The update must set owner and expiry from PostgreSQL `clock_timestamp()`, not an
application-provided timestamp.

Add tests for two owners claiming disjoint rows, an unexpired lease not being reclaimed,
an expired lease being reclaimed, and batch/order behavior.

- [ ] **Step 2: Write reference-inspection RED tests**

Define:

```python
class ReferenceStatus(StrEnum):
    ABSENT = "absent"
    EXACT = "exact"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class ReferenceInspection:
    status: ReferenceStatus
    reason: str | None = None
```

Test exact matching of Document + predetermined Job + same-ID Outbox. Any subset,
wrong object key/checksum/family/version/tenant/job type, or a Document with a different
Job returns `CONFLICT`; only all three business facts absent returns `ABSENT`.

- [ ] **Step 3: Write lease-checked writeback and metrics RED tests**

Every writeback must include `WHERE id=:id AND lease_owner=:owner` and return a boolean
from row count. Test lost-owner writes return false without changing state. Metrics must
exclude referenced/cleaned history from backlog and last error.

- [ ] **Step 4: Run focused RED**

```bash
cd apps/api
uv run pytest tests/test_object_write_repository.py -q
```

Expected: repository types and methods are absent.

- [ ] **Step 5: Implement repository transactions**

Follow the ingestion outbox repository's short-transaction pattern, but use the new
state predicates. `claim_due` returns immutable `ClaimedObjectWrite` objects with identity,
state, cleanup time, failure count, and lease owner.

State writes must set timestamps with PostgreSQL `clock_timestamp()`. `record_failed`
increments attempt/failure counts, saves a sanitized error, clears the lease, and schedules
retry. When the resulting failure count reaches the configured maximum, callers use
`record_manual_review` rather than another retry.

- [ ] **Step 6: Run focused GREEN against real PostgreSQL**

```bash
cd apps/api
TEST_DATABASE_URL="$TEST_DATABASE_URL" uv run pytest \
  tests/test_object_write_repository.py -q
uv run ruff check src/modules/document/object_write_repository.py \
  tests/test_object_write_repository.py
uv run ruff format --check src/modules/document/object_write_repository.py \
  tests/test_object_write_repository.py
```

- [ ] **Step 7: Commit Task 4**

```bash
git add apps/api/src/modules/document/object_write_repository.py \
  apps/api/tests/test_object_write_repository.py
git diff --cached --check
git commit -m "feat(api): lease object write recovery work"
```

---

### Task 5: Implement the Reconciler Decision Engine and Safe Cancellation

**Files:**
- Create: `apps/api/src/modules/document/object_write_reconciler.py`
- Create: `apps/api/tests/test_object_write_reconciler.py`

**Interfaces:**
- Produces: `ReconcileResult`, `ObjectWriteReconciler`, `sanitize_object_write_error`, `reconciler_forever`, `run_reconciler`, `main`.
- Consumes: `PostgresObjectWriteRepository`, `ObjectStorageClient.stat_object`, `ObjectStorageClient.delete_object`, and Task 1 Settings.

Freeze the decision result and callable boundaries:

```python
class ReconcileResult(StrEnum):
    REFERENCED = "referenced"
    CLEANED = "cleaned"
    DEFERRED = "deferred"
    MANUAL_REVIEW = "manual_review"
    FAILED = "failed"
    LOST_LEASE = "lost_lease"


async def reconcile_item(item: ClaimedObjectWrite) -> ReconcileResult: ...
async def reconcile_once() -> Counter[ReconcileResult]: ...
async def reconciler_forever(
    reconciler: ObjectWriteReconciler, *, poll_seconds: float
) -> None: ...
```

- [ ] **Step 1: Write the complete recovery-matrix RED tests**

Use protocol fakes and cover:

```python
async def test_exact_reference_marks_referenced_without_storage_delete(): ...
async def test_conflicting_reference_enters_manual_review_without_storage_delete(): ...
async def test_absent_reference_before_grace_is_deferred(): ...
async def test_absent_reference_and_absent_object_marks_cleaned(): ...
async def test_exact_orphan_after_grace_is_deleted_and_404_confirmed(): ...
async def test_object_metadata_conflict_enters_manual_review_without_delete(): ...
async def test_delete_error_then_404_readback_marks_cleaned(): ...
async def test_delete_error_and_unavailable_readback_retries(): ...
async def test_retry_exhaustion_enters_manual_review_without_forced_delete(): ...
```

Every non-delete branch explicitly asserts `storage.delete_calls == []`.

- [ ] **Step 2: Write cancellation and lease-safety RED tests**

Use a blocking synchronous delete behind `asyncio.to_thread`. Cancel the outer Reconciler
task after deletion starts. Require:

- the delete thread is allowed to reach a bounded final outcome;
- a HEAD readback occurs before cancellation propagates;
- one delete call is issued;
- a second owner cannot claim before the configured lease boundary;
- self-cancellation or timeout cannot mark `cleaned` without confirmed 404;
- original `TimeoutError`/`ConnectionError` remains in the exception cause chain while
  logs and `last_error` contain only a sanitized message.

- [ ] **Step 3: Run focused RED**

```bash
cd apps/api
uv run pytest tests/test_object_write_reconciler.py -q
```

Expected: missing module/types and no recovery decisions.

- [ ] **Step 4: Implement deterministic reconciliation order**

`ObjectWriteReconciler.reconcile_item` must execute this exact order for each claim:

```python
inspection = await repository.inspect_reference(intent_id=item.identity.intent_id)
if inspection.status is ReferenceStatus.EXACT:
    return await repository.record_referenced(...)
if inspection.status is ReferenceStatus.CONFLICT:
    return await repository.record_manual_review(...)
if item.cleanup_after > item.database_now:
    return await repository.defer_until_grace(...)
stored = await storage.stat_object(key=item.identity.object_key)
if stored is None:
    return await repository.record_cleaned(...)
if not exact_object_identity(item, stored):
    return await repository.record_manual_review(...)
await bounded_delete_and_readback(item)
```

Never call object storage before reference inspection. Never translate unavailable HEAD
to absence.

- [ ] **Step 5: Implement bounded retry and cancellation behavior**

Use exponential backoff capped by Settings. Run boto calls with the object-operation
timeout. For a delete already dispatched to a thread, retain a task reference and shield
the safe readback sequence long enough to observe its bounded outcome before re-raising
outer cancellation. A cancelled or timed-out operation with no confirmed readback leaves
the leased intent retryable; it never writes `cleaned`.

`sanitize_object_write_error` must redact URL userinfo and query parameters named
password, token, secret, or API key and truncate to 1000 characters.

- [ ] **Step 6: Implement the standalone loop and process entrypoint**

Follow the existing ingestion relay lifecycle:

```python
async def run_reconciler(settings: Settings) -> None:
    repository = PostgresObjectWriteRepository(AsyncSessionLocal)
    storage = ObjectStorageClient(settings)
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4()}"
    reconciler = ObjectWriteReconciler(...)
    try:
        await reconciler_forever(reconciler, poll_seconds=settings.object_write_reconciler_poll_seconds)
    finally:
        await dispose_engine()
```

The loop logs claimed/referenced/cleaned/deferred/manual-review/failed/lost-lease counts
and metrics without logging object content or provider response bodies.

- [ ] **Step 7: Run GREEN and repeat cancellation cases**

```bash
cd apps/api
uv run pytest tests/test_object_write_reconciler.py -q
for run in 1 2 3 4 5; do
  uv run pytest tests/test_object_write_reconciler.py -q -k 'cancel or timeout or lost_lease'
done
uv run ruff check src/modules/document/object_write_reconciler.py \
  tests/test_object_write_reconciler.py
uv run ruff format --check src/modules/document/object_write_reconciler.py \
  tests/test_object_write_reconciler.py
```

- [ ] **Step 8: Commit Task 5**

```bash
git add apps/api/src/modules/document/object_write_reconciler.py \
  apps/api/tests/test_object_write_reconciler.py
git diff --cached --check
git commit -m "feat(api): reconcile incomplete document object writes"
```

---

### Task 6: Prove Real PostgreSQL/MinIO Behavior and Wire Deployment

**Files:**
- Create: `apps/api/tests/test_object_write_integration.py`
- Modify: `apps/api/tests/conftest.py`
- Modify: `apps/api/tests/test_api_integration_runner.py`
- Modify: `apps/api/tests/test_ingestion_outbox_deployment.py`
- Modify: `infra/compose/docker-compose.yml`
- Modify: `infra/README.md`

**Interfaces:**
- Produces Compose service `object-write-reconciler` using the API image.
- Produces real-infrastructure gates that fail when configured PostgreSQL or MinIO is unreachable and never convert unavailable infrastructure into skips.
- Consumes all Tasks 1-5 interfaces.

- [ ] **Step 1: Write Compose and runner RED tests**

Extend deployment parsing to require:

```python
assert service["command"] == [
    "uv", "run", "--no-sync", "python", "-m",
    "modules.document.object_write_reconciler",
]
assert service["restart"] == "unless-stopped"
assert service["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
assert service["depends_on"]["postgres"]["condition"] == "service_healthy"
assert service["depends_on"]["minio-init"]["condition"] == "service_completed_successfully"
```

Require all nine Settings values to be passed with the defaults frozen in Task 1. Add a
runner subprocess test proving a configured but unreachable MinIO endpoint fails the
suite rather than skipping or returning pytest usage error.

- [ ] **Step 2: Write real PostgreSQL/MinIO RED tests**

The integration file must fail fast unless all existing test infrastructure variables are
present. Cover:

1. conditional PUT creates once and a second write receives conflict without overwrite;
2. HEAD returns the exact length and SHA-256 metadata;
3. normal initial and version upload finish with referenced intents;
4. a reserved+uploaded intent with no Document is retained before grace and cleaned after
   a test-controlled database timestamp advances;
5. a referenced object is never deleted;
6. two repository owners claim disjoint intents;
7. two concurrent version requests yield one success and one conflict;
8. online migration upgrade/downgrade/upgrade succeeds when resolved and downgrade
   refuses unresolved rows.

- [ ] **Step 3: Run focused RED**

```bash
cd apps/api
uv run pytest \
  tests/test_ingestion_outbox_deployment.py \
  tests/test_api_integration_runner.py -q
cd ../..
bash infra/scripts/run-api-integration-tests.sh
```

Expected: Compose service/config assertions and real object-write tests fail before
deployment wiring exists.

- [ ] **Step 4: Add the Compose service and configuration**

Add `object-write-reconciler` beside `ingestion-relay`, reusing the API build/image. Give
it PostgreSQL and MinIO settings only; do not inject Redis, RAG, model, or Qdrant secrets.
Set all object-write settings explicitly from environment defaults. Depend on migration,
PostgreSQL health, and MinIO initialization.

Do not bind the process to FastAPI lifespan and do not expose a host port.

- [ ] **Step 5: Implement real integration fixtures and failure gates**

Reuse `TEST_DATABASE_URL`, `TEST_OBJECT_STORAGE_BUCKET`, and the isolated MinIO endpoint
already exported by `run-api-integration-tests.sh`. Generate per-test object prefixes and
delete only keys created by that test. Do not call `down -v` or touch development volumes.

If a required configured service cannot be reached, raise a test failure with
`PostgreSQL is unavailable` or `Object storage is unavailable`; do not call
`pytest.skip` after configuration is present.

- [ ] **Step 6: Document operations and rollback**

In `infra/README.md`, document:

- state meanings and the 600-second default grace;
- backlog, oldest unresolved age, failure, and manual-review queries;
- that manual-review objects are retained;
- migration -> Reconciler -> API deployment order;
- API/Reconciler stop -> old API rollback order;
- prohibition on downgrade with unresolved intents;
- report-only, read-only use of `sync_documents.py` for historical drift; the Reconciler
  never invokes it.

- [ ] **Step 7: Run full post-implementation verification**

Create an ignored `.env.test` only from `.env.test.example` when absent, then run:

```bash
bash infra/scripts/run-api-integration-tests.sh
cd apps/api
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
cd ../data-worker
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
cd ../rag-service
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
cd ../web
pnpm test
pnpm typecheck
pnpm lint
pnpm build
cd ../../infra/compose
docker compose --env-file .env.example -f docker-compose.yml config --quiet
docker compose --env-file .env.test.example -f docker-compose.test.yml config --quiet
docker compose --env-file .env.example --env-file .env.test.example \
  -f docker-compose.yml -f docker-compose.test.yml config --quiet
cd ../..
bash -n infra/scripts/run-api-integration-tests.sh
bash -n infra/scripts/run-qdrant-lifecycle-integration-tests.sh
bash infra/scripts/run-qdrant-lifecycle-integration-tests.sh
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
git diff --check
```

Requirements: API integration has zero skips; normal Worker and RAG suites have zero
skips; Web build succeeds; real Qdrant lifecycle still passes; all temporary test
containers/networks are removed; remove the temporary ignored `.env.test` if this task
created it; tracked worktree is clean except intended changes.

- [ ] **Step 8: Commit Task 6**

```bash
git add apps/api/tests/test_object_write_integration.py \
  apps/api/tests/conftest.py apps/api/tests/test_api_integration_runner.py \
  apps/api/tests/test_ingestion_outbox_deployment.py \
  infra/compose/docker-compose.yml infra/README.md
git diff --cached --check
git commit -m "test(api): verify object write recovery in Docker"
```

- [ ] **Step 9: Perform final scope and safety review**

Run:

```bash
git status --short
git log --oneline 8131b8d..HEAD
git diff --stat 8131b8d..HEAD
rg -n '_compensate_object_upload|put_bytes\(' apps/api/src
rg -n 'delete_object' apps/api/src/modules/document apps/api/src/clients/object_storage.py
rg -n 'document_object_write' apps/web apps/data-worker apps/rag-service packages/contracts || true
```

The old unconditional compensation function and old unguarded upload method must have no
production callers. Every document-object delete must be traceable to the reference-first
Reconciler. Restricted directories must have no diff. Do not merge or push the feature
branch; hand the clean branch and verification report back for independent review.
