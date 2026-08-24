from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections import Counter, deque
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from clients.object_storage import StoredObject
from modules.document import object_write_reconciler as reconciler_module
from modules.document.object_write import ObjectWriteIdentity, ObjectWriteState
from modules.document.object_write_reconciler import (
    ObjectWriteReconciler,
    ReconcileResult,
    reconciler_forever,
    sanitize_object_write_error,
)
from modules.document.object_write_repository import (
    ClaimedObjectWrite,
    ObjectWriteMetrics,
    ReferenceInspection,
    ReferenceStatus,
)


class FakeRepository:
    def __init__(
        self,
        *,
        inspection: ReferenceInspection | BaseException | None = None,
        writeback_results: dict[str, bool] | None = None,
        claimed: list[ClaimedObjectWrite] | None = None,
    ) -> None:
        self.inspection = inspection or ReferenceInspection(ReferenceStatus.ABSENT)
        self.writeback_results = writeback_results or {}
        self.claimed = list(claimed or [])
        self.lease_is_live = True
        self.claim_calls: list[dict[str, object]] = []
        self.inspect_calls: list[UUID] = []
        self.renew_calls: list[dict[str, object]] = []
        self.referenced_calls: list[dict[str, object]] = []
        self.deferred_calls: list[dict[str, object]] = []
        self.cleaned_calls: list[dict[str, object]] = []
        self.manual_review_calls: list[dict[str, object]] = []
        self.failed_manual_review_calls: list[dict[str, object]] = []
        self.failed_calls: list[dict[str, object]] = []
        self.metrics_value = ObjectWriteMetrics(
            backlog_count=0,
            manual_review_count=0,
            failure_count=0,
            oldest_unresolved_at=None,
            last_error=None,
        )

    async def claim_due(
        self,
        *,
        owner: str,
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedObjectWrite]:
        self.claim_calls.append(
            {"owner": owner, "lease_seconds": lease_seconds, "batch_size": batch_size}
        )
        if self.lease_is_live and not self.claimed:
            return []
        claimed, self.claimed = self.claimed[:batch_size], self.claimed[batch_size:]
        if claimed:
            self.lease_is_live = True
        return claimed

    async def inspect_reference(self, *, intent_id: UUID) -> ReferenceInspection:
        self.inspect_calls.append(intent_id)
        if isinstance(self.inspection, BaseException):
            raise self.inspection
        return self.inspection

    async def record_referenced(self, *, intent_id: UUID, owner: str) -> bool:
        self.referenced_calls.append({"intent_id": intent_id, "owner": owner})
        return self._writeback("referenced")

    async def renew_lease_for_delete(
        self,
        *,
        intent_id: UUID,
        owner: str,
        lease_seconds: float,
    ) -> bool:
        self.renew_calls.append(
            {
                "intent_id": intent_id,
                "owner": owner,
                "lease_seconds": lease_seconds,
            }
        )
        return self.writeback_results.get("renew_lease_for_delete", True)

    async def defer_until_grace(
        self,
        *,
        intent_id: UUID,
        owner: str,
        cleanup_after: datetime,
    ) -> bool:
        self.deferred_calls.append(
            {"intent_id": intent_id, "owner": owner, "cleanup_after": cleanup_after}
        )
        return self._writeback("deferred")

    async def record_cleaned(self, *, intent_id: UUID, owner: str) -> bool:
        self.cleaned_calls.append({"intent_id": intent_id, "owner": owner})
        return self._writeback("cleaned")

    async def record_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool:
        self.manual_review_calls.append({"intent_id": intent_id, "owner": owner, "error": error})
        return self._writeback("manual_review")

    async def record_failed(
        self,
        *,
        intent_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool:
        self.failed_calls.append(
            {
                "intent_id": intent_id,
                "owner": owner,
                "retry_delay_seconds": retry_delay_seconds,
                "error": error,
            }
        )
        return self._writeback("failed")

    async def record_failed_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool:
        self.failed_manual_review_calls.append(
            {"intent_id": intent_id, "owner": owner, "error": error}
        )
        return self._writeback("failed_manual_review")

    async def metrics(self) -> ObjectWriteMetrics:
        return self.metrics_value

    def _writeback(self, name: str) -> bool:
        recorded = self.writeback_results.get(name, True)
        if recorded:
            self.lease_is_live = False
        return recorded


class FakeStorage:
    def __init__(
        self,
        *,
        stats: list[StoredObject | None | BaseException] | None = None,
        delete_error: BaseException | None = None,
    ) -> None:
        self._stats = deque(stats or [None])
        self._last_stat: StoredObject | None | BaseException = self._stats[-1]
        self.delete_error = delete_error
        self.stat_calls: list[str] = []
        self.delete_calls: list[str] = []

    async def stat_object(self, *, key: str) -> StoredObject | None:
        self.stat_calls.append(key)
        result = self._stats.popleft() if self._stats else self._last_stat
        self._last_stat = result
        if isinstance(result, BaseException):
            raise result
        return result

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)
        if self.delete_error is not None:
            raise self.delete_error


class ExpiringBatchRepository(FakeRepository):
    def __init__(self, items: list[ClaimedObjectWrite]) -> None:
        super().__init__(claimed=items)
        self.lease_is_live = False
        self.first_intent_id = items[0].identity.intent_id
        self.first_inspection_started = asyncio.Event()
        self.release_first_inspection = asyncio.Event()
        self.initial_deadlines: dict[UUID, float] = {}
        self.deadlines: dict[UUID, float] = {}

    async def claim_due(
        self,
        *,
        owner: str,
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedObjectWrite]:
        self.claim_calls.append(
            {"owner": owner, "lease_seconds": lease_seconds, "batch_size": batch_size}
        )
        claimed, self.claimed = self.claimed[:batch_size], self.claimed[batch_size:]
        claimed_at = time.monotonic()
        for item in claimed:
            deadline = claimed_at + lease_seconds
            self.initial_deadlines[item.identity.intent_id] = deadline
            self.deadlines[item.identity.intent_id] = deadline
        return claimed

    async def inspect_reference(self, *, intent_id: UUID) -> ReferenceInspection:
        self.inspect_calls.append(intent_id)
        if intent_id == self.first_intent_id:
            self.first_inspection_started.set()
            await self.release_first_inspection.wait()
            return ReferenceInspection(ReferenceStatus.EXACT)
        return ReferenceInspection(ReferenceStatus.ABSENT)

    async def renew_lease_for_delete(
        self,
        *,
        intent_id: UUID,
        owner: str,
        lease_seconds: float,
    ) -> bool:
        self.renew_calls.append(
            {
                "intent_id": intent_id,
                "owner": owner,
                "lease_seconds": lease_seconds,
            }
        )
        now = time.monotonic()
        if now >= self.deadlines[intent_id]:
            return False
        self.deadlines[intent_id] = now + lease_seconds
        return True

    async def record_referenced(self, *, intent_id: UUID, owner: str) -> bool:
        self.referenced_calls.append({"intent_id": intent_id, "owner": owner})
        return time.monotonic() < self.deadlines[intent_id]

    async def record_cleaned(self, *, intent_id: UUID, owner: str) -> bool:
        self.cleaned_calls.append({"intent_id": intent_id, "owner": owner})
        return time.monotonic() < self.deadlines[intent_id]


class KeyedExactStorage:
    def __init__(self, items: list[ClaimedObjectWrite]) -> None:
        self.items = {item.identity.object_key: item for item in items}
        self.stat_counts = {key: 0 for key in self.items}
        self.stat_calls: list[str] = []
        self.delete_calls: list[str] = []
        self.delete_started_at: dict[str, float] = {}

    async def stat_object(self, *, key: str) -> StoredObject | None:
        self.stat_calls.append(key)
        self.stat_counts[key] += 1
        if self.stat_counts[key] > 1:
            return None
        return _stored_object(self.items[key])

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)
        self.delete_started_at[key] = time.monotonic()


class BlockingThreadDeleteStorage(FakeStorage):
    def __init__(self, *, stored: StoredObject) -> None:
        super().__init__(stats=[stored])
        self.delete_started = threading.Event()
        self.release_delete = threading.Event()
        self.delete_finished = threading.Event()
        self.deleted = False

    async def stat_object(self, *, key: str) -> StoredObject | None:
        self.stat_calls.append(key)
        return None if self.deleted else self._last_stat  # type: ignore[return-value]

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)

        def blocking_delete() -> None:
            self.delete_started.set()
            try:
                if not self.release_delete.wait(timeout=2):
                    raise TimeoutError("test delete release was not signalled")
                self.deleted = True
            finally:
                self.delete_finished.set()

        await asyncio.to_thread(blocking_delete)


class SelfCancellingDeleteStorage(FakeStorage):
    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        await asyncio.sleep(0)


class ThreadTimeoutDeleteStorage(FakeStorage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.delete_started = threading.Event()
        self.release_delete = threading.Event()
        self.delete_finished = threading.Event()

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)

        def blocking_delete() -> None:
            self.delete_started.set()
            try:
                if not self.release_delete.wait(timeout=2):
                    raise TimeoutError("test delete release was not signalled")
                raise TimeoutError("provider delete timed out")
            finally:
                self.delete_finished.set()

        await asyncio.to_thread(blocking_delete)


class WorstCaseSequenceStorage(FakeStorage):
    def __init__(self, *, item: ClaimedObjectWrite, operation_delay: float) -> None:
        super().__init__()
        self.item = item
        self.operation_delay = operation_delay
        self.stat_count = 0

    async def stat_object(self, *, key: str) -> StoredObject | None:
        self.stat_calls.append(key)
        self.stat_count += 1
        await asyncio.sleep(self.operation_delay)
        return _stored_object(self.item) if self.stat_count == 1 else None

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)
        await asyncio.sleep(self.operation_delay)


class TimedRenewalRepository(FakeRepository):
    def __init__(self, *, writeback_delay: float) -> None:
        super().__init__()
        self.writeback_delay = writeback_delay
        self.renewed_at: float | None = None
        self.lease_deadline: float | None = None
        self.writeback_at: float | None = None

    async def renew_lease_for_delete(
        self,
        *,
        intent_id: UUID,
        owner: str,
        lease_seconds: float,
    ) -> bool:
        renewed = await super().renew_lease_for_delete(
            intent_id=intent_id,
            owner=owner,
            lease_seconds=lease_seconds,
        )
        self.renewed_at = time.monotonic()
        self.lease_deadline = self.renewed_at + lease_seconds
        return renewed

    async def record_cleaned(self, *, intent_id: UUID, owner: str) -> bool:
        await asyncio.sleep(self.writeback_delay)
        self.writeback_at = time.monotonic()
        assert self.lease_deadline is not None
        if self.writeback_at >= self.lease_deadline:
            return False
        return await super().record_cleaned(intent_id=intent_id, owner=owner)


def _claimed_item(
    *,
    cleanup_delta: timedelta = timedelta(seconds=-1),
    failure_count: int = 0,
) -> ClaimedObjectWrite:
    database_now = datetime(2026, 8, 22, 12, tzinfo=UTC)
    identity = ObjectWriteIdentity(
        intent_id=uuid4(),
        document_id=uuid4(),
        ingestion_job_id=uuid4(),
        tenant_id=uuid4(),
        knowledge_base_id=uuid4(),
        document_family_id=uuid4(),
        version=3,
        source_document_id=uuid4(),
        object_key="documents/tenant/kb/family/v3/source.txt",
        expected_checksum="a" * 64,
        file_size_bytes=23,
        mime_type="text/plain",
    )
    return ClaimedObjectWrite(
        identity=identity,
        state=ObjectWriteState.OBJECT_VERIFIED,
        cleanup_after=database_now + cleanup_delta,
        failure_count=failure_count,
        database_now=database_now,
    )


def _stored_object(item: ClaimedObjectWrite) -> StoredObject:
    return StoredObject(
        content_length=item.identity.file_size_bytes,
        etag="provider-etag-is-not-an-identity",
        checksum_sha256=item.identity.expected_checksum,
    )


def _reconciler(
    repository: FakeRepository,
    storage: FakeStorage,
    *,
    owner: str = "reconciler-a",
    max_failures: int = 3,
    operation_timeout_seconds: float = 0.1,
) -> ObjectWriteReconciler:
    return ObjectWriteReconciler(
        repository=repository,
        storage=storage,
        owner=owner,
        batch_size=7,
        lease_seconds=0.5,
        retry_base_seconds=2,
        retry_max_seconds=10,
        max_failures=max_failures,
        operation_timeout_seconds=operation_timeout_seconds,
    )


def _cause_chain(error: BaseException) -> list[BaseException]:
    causes: list[BaseException] = []
    current: BaseException | None = error
    while current is not None:
        causes.append(current)
        current = current.__cause__
    return causes


@pytest.mark.asyncio
async def test_exact_reference_marks_referenced_without_storage_delete() -> None:
    item = _claimed_item()
    repository = FakeRepository(inspection=ReferenceInspection(ReferenceStatus.EXACT))
    storage = FakeStorage(stats=[AssertionError("storage must not be inspected")])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.REFERENCED
    assert repository.inspect_calls == [item.identity.intent_id]
    assert repository.referenced_calls == [
        {"intent_id": item.identity.intent_id, "owner": "reconciler-a"}
    ]
    assert storage.stat_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_conflicting_reference_enters_manual_review_without_storage_delete() -> None:
    item = _claimed_item()
    repository = FakeRepository(
        inspection=ReferenceInspection(ReferenceStatus.CONFLICT, "reference facts conflict")
    )
    storage = FakeStorage(stats=[AssertionError("storage must not be inspected")])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.MANUAL_REVIEW
    assert repository.manual_review_calls == [
        {
            "intent_id": item.identity.intent_id,
            "owner": "reconciler-a",
            "error": "reference facts conflict",
        }
    ]
    assert storage.stat_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_absent_reference_before_grace_is_deferred() -> None:
    item = _claimed_item(cleanup_delta=timedelta(minutes=4))
    repository = FakeRepository()
    storage = FakeStorage(stats=[AssertionError("storage must not be inspected")])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.DEFERRED
    assert repository.deferred_calls == [
        {
            "intent_id": item.identity.intent_id,
            "owner": "reconciler-a",
            "cleanup_after": item.cleanup_after,
        }
    ]
    assert storage.stat_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_absent_reference_and_absent_object_marks_cleaned() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(stats=[None])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.CLEANED
    assert storage.stat_calls == [item.identity.object_key]
    assert repository.cleaned_calls == [
        {"intent_id": item.identity.intent_id, "owner": "reconciler-a"}
    ]
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_exact_orphan_after_grace_is_deleted_and_404_confirmed() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(stats=[_stored_object(item), None])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.CLEANED
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert storage.delete_calls == [item.identity.object_key]
    assert repository.cleaned_calls == [
        {"intent_id": item.identity.intent_id, "owner": "reconciler-a"}
    ]


@pytest.mark.asyncio
async def test_renewed_lease_covers_worst_case_delete_head_and_writeback_sequence() -> None:
    item = _claimed_item()
    repository = TimedRenewalRepository(writeback_delay=0.015)
    storage = WorstCaseSequenceStorage(item=item, operation_delay=0.04)
    reconciler = _reconciler(
        repository,
        storage,
        operation_timeout_seconds=0.05,
    )
    reconciler.lease_seconds = 0.12

    result = await reconciler.reconcile_item(item)

    assert result is ReconcileResult.CLEANED
    assert repository.renewed_at is not None
    assert repository.writeback_at is not None
    assert repository.writeback_at - repository.renewed_at < reconciler.lease_seconds
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]


@pytest.mark.asyncio
async def test_object_metadata_conflict_enters_manual_review_without_delete() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(
        stats=[
            StoredObject(
                content_length=item.identity.file_size_bytes,
                etag=None,
                checksum_sha256="b" * 64,
            )
        ]
    )

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.MANUAL_REVIEW
    assert len(repository.manual_review_calls) == 1
    assert repository.manual_review_calls[0]["error"] == "object metadata conflicts with intent"
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_delete_error_then_404_readback_marks_cleaned() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(
        stats=[_stored_object(item), None],
        delete_error=ConnectionError("delete acknowledgement unavailable"),
    )

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.CLEANED
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert len(repository.cleaned_calls) == 1
    assert repository.failed_calls == []


@pytest.mark.asyncio
async def test_delete_error_and_unavailable_readback_retries() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(
        stats=[_stored_object(item), ConnectionError("HEAD readback unavailable")],
        delete_error=ConnectionError("DELETE acknowledgement unavailable"),
    )

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert repository.cleaned_calls == []
    assert repository.failed_calls[0]["retry_delay_seconds"] == 2


@pytest.mark.asyncio
async def test_retry_exhaustion_enters_manual_review_without_forced_delete() -> None:
    item = _claimed_item(failure_count=2)
    repository = FakeRepository()
    storage = FakeStorage(stats=[ConnectionError("object HEAD unavailable")])

    result = await _reconciler(repository, storage, max_failures=3).reconcile_item(item)

    assert result is ReconcileResult.MANUAL_REVIEW
    assert len(repository.failed_manual_review_calls) == 1
    assert repository.manual_review_calls == []
    assert repository.failed_calls == []
    assert repository.cleaned_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_per_intent_audit_log_has_safe_context_and_explicit_lost_lease(
    caplog: pytest.LogCaptureFixture,
) -> None:
    item = _claimed_item(failure_count=4)
    repository = FakeRepository(writeback_results={"cleaned": False})
    storage = FakeStorage(stats=[None])

    with caplog.at_level(logging.INFO, logger=reconciler_module.__name__):
        result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.LOST_LEASE
    audit_lines = [
        record.getMessage()
        for record in caplog.records
        if "document_object_write_reconcile_intent" in record.getMessage()
    ]
    assert len(audit_lines) == 1
    audit = audit_lines[0]
    assert f"tenant_id={item.identity.tenant_id}" in audit
    assert f"prior_state={item.state.value}" in audit
    assert "attempt=1" in audit
    assert "outcome=lost_lease" in audit
    assert "lost_lease=true" in audit
    assert re.search(r"duration_ms=\d+\.\d{3}", audit)
    assert item.identity.object_key not in audit
    assert "content" not in audit.lower()
    assert "provider body" not in audit.lower()


@pytest.mark.asyncio
async def test_unavailable_initial_head_is_not_treated_as_absence() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = FakeStorage(stats=[ConnectionError("object HEAD unavailable")])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert repository.cleaned_calls == []
    assert len(repository.failed_calls) == 1
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_reference_inspection_failure_retries_without_storage_access() -> None:
    item = _claimed_item()
    repository = FakeRepository(inspection=ConnectionError("primary unavailable"))
    storage = FakeStorage(stats=[AssertionError("storage must not be inspected")])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert len(repository.failed_calls) == 1
    assert storage.stat_calls == []
    assert storage.delete_calls == []


@pytest.mark.parametrize(
    ("failure_count", "expected_delay"),
    [(0, 2), (1, 4), (2, 8), (3, 10), (30, 10)],
)
@pytest.mark.asyncio
async def test_failure_backoff_is_exponential_and_capped(
    failure_count: int,
    expected_delay: float,
) -> None:
    item = _claimed_item(failure_count=failure_count)
    repository = FakeRepository(inspection=ConnectionError("primary unavailable"))
    storage = FakeStorage()

    result = await _reconciler(repository, storage, max_failures=100).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert repository.failed_calls[0]["retry_delay_seconds"] == expected_delay
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_lost_lease_writeback_returns_lost_lease() -> None:
    item = _claimed_item()
    repository = FakeRepository(writeback_results={"cleaned": False})
    storage = FakeStorage(stats=[None])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.LOST_LEASE
    assert len(repository.cleaned_calls) == 1
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_delete_requires_current_live_lease_renewal() -> None:
    item = _claimed_item()
    repository = FakeRepository(writeback_results={"renew_lease_for_delete": False})
    storage = FakeStorage(stats=[_stored_object(item), None])

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.LOST_LEASE
    assert repository.renew_calls == [
        {
            "intent_id": item.identity.intent_id,
            "owner": "reconciler-a",
            "lease_seconds": 0.5,
        }
    ]
    assert storage.delete_calls == []
    assert repository.cleaned_calls == []


@pytest.mark.asyncio
async def test_reconcile_once_claims_one_row_at_a_time_and_counts_results() -> None:
    item = _claimed_item()
    repository = FakeRepository(
        inspection=ReferenceInspection(ReferenceStatus.EXACT),
        claimed=[item],
    )
    repository.lease_is_live = False
    storage = FakeStorage()
    reconciler = _reconciler(repository, storage)

    counts = await reconciler.reconcile_once()

    assert counts == Counter({ReconcileResult.REFERENCED: 1})
    assert repository.claim_calls == [
        {"owner": "reconciler-a", "lease_seconds": 0.5, "batch_size": 1},
        {"owner": "reconciler-a", "lease_seconds": 0.5, "batch_size": 1},
    ]
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_slow_first_item_does_not_age_later_claim_before_delete() -> None:
    items = [_claimed_item(), _claimed_item()]
    repository = ExpiringBatchRepository(items)
    storage = KeyedExactStorage(items)
    reconciler = _reconciler(
        repository,
        storage,  # type: ignore[arg-type]
        operation_timeout_seconds=0.01,
    )
    reconciler.batch_size = 2
    reconciler.lease_seconds = 0.05
    task = asyncio.create_task(reconciler.reconcile_once())
    await asyncio.wait_for(repository.first_inspection_started.wait(), timeout=1)
    first_deadline = repository.initial_deadlines[items[0].identity.intent_id]

    remaining = max(0.0, first_deadline - time.monotonic())
    await asyncio.sleep(remaining + 0.01)
    repository.release_first_inspection.set()
    counts = await task

    second = items[1]
    second_id = second.identity.intent_id
    second_key = second.identity.object_key
    assert counts == Counter(
        {
            ReconcileResult.LOST_LEASE: 1,
            ReconcileResult.CLEANED: 1,
        }
    )
    assert [call["batch_size"] for call in repository.claim_calls] == [1, 1]
    assert repository.initial_deadlines[second_id] > first_deadline
    assert storage.delete_started_at[second_key] < repository.initial_deadlines[second_id]


@pytest.mark.asyncio
async def test_outer_cancellation_waits_for_delete_readback_before_propagating() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = BlockingThreadDeleteStorage(stored=_stored_object(item))
    reconciler = _reconciler(
        repository,
        storage,
        operation_timeout_seconds=1,
    )
    reconciler.lease_seconds = 2
    task = asyncio.create_task(reconciler.reconcile_item(item))

    try:
        started = await asyncio.wait_for(asyncio.to_thread(storage.delete_started.wait), timeout=1)
        assert started is True
        task.cancel()
        await asyncio.sleep(0)

        assert task.done() is False
        assert (
            await repository.claim_due(
                owner="reconciler-b",
                lease_seconds=2,
                batch_size=1,
            )
            == []
        )
        assert storage.delete_calls == [item.identity.object_key]
        assert repository.cleaned_calls == []
    finally:
        storage.release_delete.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert storage.delete_calls == [item.identity.object_key]
    assert repository.cleaned_calls == [
        {"intent_id": item.identity.intent_id, "owner": "reconciler-a"}
    ]


@pytest.mark.asyncio
async def test_outer_cancel_across_timeout_waits_for_sync_delete_terminal_outcome() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = BlockingThreadDeleteStorage(stored=_stored_object(item))
    reconciler = _reconciler(
        repository,
        storage,
        operation_timeout_seconds=0.01,
    )
    task = asyncio.create_task(reconciler.reconcile_item(item))
    assert await asyncio.wait_for(asyncio.to_thread(storage.delete_started.wait), timeout=1)

    task.cancel()
    try:
        await asyncio.sleep(0.03)
        assert task.done() is False
        assert storage.delete_finished.is_set() is False
        assert repository.failed_calls == []
        assert repository.cleaned_calls == []
    finally:
        storage.release_delete.set()
        assert await asyncio.to_thread(storage.delete_finished.wait, 1)

    with pytest.raises(asyncio.CancelledError):
        await task
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert repository.failed_calls == []
    assert repository.cleaned_calls == [
        {"intent_id": item.identity.intent_id, "owner": "reconciler-a"}
    ]


@pytest.mark.asyncio
async def test_self_cancellation_without_404_never_marks_cleaned() -> None:
    item = _claimed_item()
    repository = FakeRepository()
    storage = SelfCancellingDeleteStorage(
        stats=[_stored_object(item), ConnectionError("readback unavailable")]
    )

    result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert repository.cleaned_calls == []
    assert len(repository.failed_calls) == 1


@pytest.mark.asyncio
async def test_delete_timeout_without_404_never_marks_cleaned_and_preserves_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = _claimed_item()
    repository = FakeRepository()
    stored = _stored_object(item)
    storage = ThreadTimeoutDeleteStorage(stats=[stored, stored])
    captured: list[BaseException] = []
    real_sanitizer = sanitize_object_write_error

    def capture_error(error: BaseException) -> str:
        captured.append(error)
        return real_sanitizer(error)

    monkeypatch.setattr(reconciler_module, "sanitize_object_write_error", capture_error)

    task = asyncio.create_task(
        _reconciler(
            repository,
            storage,
            operation_timeout_seconds=0.01,
        ).reconcile_item(item)
    )
    assert await asyncio.to_thread(storage.delete_started.wait, 1)
    try:
        await asyncio.sleep(0.03)
        assert task.done() is False
        assert repository.failed_calls == []
    finally:
        storage.release_delete.set()
        assert await asyncio.to_thread(storage.delete_finished.wait, 1)

    result = await task

    assert result is ReconcileResult.FAILED
    assert storage.delete_calls == [item.identity.object_key]
    assert storage.stat_calls == [item.identity.object_key, item.identity.object_key]
    assert repository.cleaned_calls == []
    assert any(isinstance(cause, TimeoutError) for cause in _cause_chain(captured[0]))


@pytest.mark.asyncio
async def test_connection_error_cause_is_retained_but_persistence_and_logs_are_redacted(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    item = _claimed_item()
    sensitive_error = ConnectionError(
        "provider https://alice:hunter2@objects.example.test/bucket"
        "?password=raw-password&token=raw-token&secret=raw-secret&api_key=raw-key"
    )
    repository = FakeRepository(inspection=sensitive_error)
    storage = FakeStorage()
    captured: list[BaseException] = []
    real_sanitizer = sanitize_object_write_error

    def capture_error(error: BaseException) -> str:
        captured.append(error)
        return real_sanitizer(error)

    monkeypatch.setattr(reconciler_module, "sanitize_object_write_error", capture_error)

    with caplog.at_level(logging.WARNING, logger=reconciler_module.__name__):
        result = await _reconciler(repository, storage).reconcile_item(item)

    assert result is ReconcileResult.FAILED
    assert any(isinstance(cause, ConnectionError) for cause in _cause_chain(captured[0]))
    persisted_error = str(repository.failed_calls[0]["error"])
    combined_text = f"{persisted_error}\n{caplog.text}"
    for secret in ["alice", "hunter2", "raw-password", "raw-token", "raw-secret", "raw-key"]:
        assert secret not in combined_text
    assert storage.delete_calls == []


def test_sanitize_object_write_error_redacts_url_userinfo_sensitive_query_and_length() -> None:
    error = RuntimeError(
        "  failed\n at s3+https://alice:hunter2@objects.example.test/path"
        "?password=raw-password&Token=raw-token&secret=raw-secret&API-key=raw-key&safe=visible "
        + "x"
        * 1200
    )

    sanitized = sanitize_object_write_error(error)

    assert len(sanitized) == 1000
    assert "s3+https://***@objects.example.test" in sanitized
    assert "password=***" in sanitized
    assert "Token=***" in sanitized
    assert "secret=***" in sanitized
    assert "API-key=***" in sanitized
    assert "safe=visible" in sanitized
    for secret in ["alice", "hunter2", "raw-password", "raw-token", "raw-secret", "raw-key"]:
        assert secret not in sanitized


@pytest.mark.asyncio
async def test_reconciler_forever_logs_decision_counts_and_sanitized_metrics(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class LoopRepository:
        async def metrics(self) -> ObjectWriteMetrics:
            return ObjectWriteMetrics(
                backlog_count=4,
                manual_review_count=1,
                failure_count=3,
                oldest_unresolved_at=datetime(2026, 8, 22, tzinfo=UTC),
                last_error="ConnectionError: https://***@objects.test?token=***",
            )

    class LoopReconciler:
        def __init__(self) -> None:
            self.repository = LoopRepository()
            self.calls = 0

        async def reconcile_once(self) -> Counter[ReconcileResult]:
            self.calls += 1
            if self.calls > 1:
                raise asyncio.CancelledError
            return Counter(
                {
                    ReconcileResult.REFERENCED: 1,
                    ReconcileResult.CLEANED: 1,
                    ReconcileResult.DEFERRED: 1,
                    ReconcileResult.MANUAL_REVIEW: 1,
                    ReconcileResult.FAILED: 1,
                    ReconcileResult.LOST_LEASE: 1,
                }
            )

    loop_reconciler = LoopReconciler()
    with caplog.at_level(logging.INFO, logger=reconciler_module.__name__):
        with pytest.raises(asyncio.CancelledError):
            await reconciler_forever(loop_reconciler, poll_seconds=0)  # type: ignore[arg-type]

    assert loop_reconciler.calls == 2
    assert "claimed=6" in caplog.text
    assert "referenced=1" in caplog.text
    assert "cleaned=1" in caplog.text
    assert "deferred=1" in caplog.text
    assert "manual_review=1" in caplog.text
    assert "failed=1" in caplog.text
    assert "lost_lease=1" in caplog.text
    assert "backlog=4" in caplog.text
    assert "https://***@objects.test?token=***" in caplog.text


@pytest.mark.asyncio
async def test_run_reconciler_wires_settings_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeRepository()
    storage = FakeStorage()
    disposed: list[bool] = []
    captured: dict[str, Any] = {}

    monkeypatch.setattr(reconciler_module, "PostgresObjectWriteRepository", lambda _: repository)
    monkeypatch.setattr(reconciler_module, "ObjectStorageClient", lambda _: storage)

    from repositories import session as session_module

    monkeypatch.setattr(session_module, "AsyncSessionLocal", object())

    async def dispose_engine() -> None:
        disposed.append(True)

    async def stop_after_wiring(
        reconciler: ObjectWriteReconciler,
        *,
        poll_seconds: float,
    ) -> None:
        captured["reconciler"] = reconciler
        captured["poll_seconds"] = poll_seconds

    monkeypatch.setattr(session_module, "dispose_engine", dispose_engine)
    monkeypatch.setattr(reconciler_module, "reconciler_forever", stop_after_wiring)
    settings = SimpleNamespace(
        object_write_reconciler_poll_seconds=1.5,
        object_write_reconciler_batch_size=11,
        object_write_reconciler_lease_seconds=31,
        object_write_reconciler_retry_base_seconds=3,
        object_write_reconciler_retry_max_seconds=30,
        object_write_reconciler_max_failures=8,
        object_storage_operation_timeout_seconds=10,
    )

    await reconciler_module.run_reconciler(settings)  # type: ignore[arg-type]

    wired = captured["reconciler"]
    assert isinstance(wired, ObjectWriteReconciler)
    assert wired.repository is repository
    assert wired.storage is storage
    assert wired.batch_size == 11
    assert wired.lease_seconds == 31
    assert wired.retry_base_seconds == 3
    assert wired.retry_max_seconds == 30
    assert wired.max_failures == 8
    assert wired.operation_timeout_seconds == 10
    assert captured["poll_seconds"] == 1.5
    assert disposed == [True]
