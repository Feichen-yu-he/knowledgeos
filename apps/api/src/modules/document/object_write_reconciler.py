"""Reference-first recovery for incomplete document object writes."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import socket
import time
from collections import Counter
from collections.abc import Awaitable
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from clients.object_storage import ObjectStorageClient, StoredObject
from core.config import Settings, get_settings
from core.logging import configure_logging
from modules.document.object_write_repository import (
    ClaimedObjectWrite,
    ObjectWriteMetrics,
    PostgresObjectWriteRepository,
    ReferenceInspection,
    ReferenceStatus,
)

logger = logging.getLogger(__name__)


class ReconcileResult(StrEnum):
    REFERENCED = "referenced"
    CLEANED = "cleaned"
    DEFERRED = "deferred"
    MANUAL_REVIEW = "manual_review"
    FAILED = "failed"
    LOST_LEASE = "lost_lease"


class ObjectWriteRepository(Protocol):
    async def claim_due(
        self,
        *,
        owner: str,
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedObjectWrite]: ...

    async def inspect_reference(self, *, intent_id: UUID) -> ReferenceInspection: ...

    async def renew_lease_for_delete(
        self,
        *,
        intent_id: UUID,
        owner: str,
        lease_seconds: float,
    ) -> bool: ...

    async def record_referenced(self, *, intent_id: UUID, owner: str) -> bool: ...

    async def defer_until_grace(
        self,
        *,
        intent_id: UUID,
        owner: str,
        cleanup_after: datetime,
    ) -> bool: ...

    async def record_cleaned(self, *, intent_id: UUID, owner: str) -> bool: ...

    async def record_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool: ...

    async def record_failed(
        self,
        *,
        intent_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool: ...

    async def record_failed_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool: ...

    async def metrics(self) -> ObjectWriteMetrics: ...


class ObjectStore(Protocol):
    async def stat_object(self, *, key: str) -> StoredObject | None: ...

    async def delete_object(self, *, key: str) -> None: ...


class _ObjectWriteOperationError(RuntimeError):
    """A safe internal description whose cause retains the technical failure."""


def sanitize_object_write_error(error: BaseException) -> str:
    """Return a bounded single-line error with URL credentials and secrets redacted."""
    message = " ".join(str(error).split())
    message = re.sub(
        r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s?#@]*@",
        r"\1***@",
        message,
    )
    message = re.sub(
        r"(?i)([?&](?:password|token|secret|api[_-]?key)=)[^&#\s]*",
        r"\1***",
        message,
    )
    return f"{type(error).__name__}: {message}"[:1000]


def exact_object_identity(item: ClaimedObjectWrite, stored: StoredObject) -> bool:
    """Require the immutable length and application SHA-256 metadata to match."""
    return (
        stored.content_length == item.identity.file_size_bytes
        and stored.checksum_sha256 == item.identity.expected_checksum
    )


def _operation_error(message: str, cause: BaseException) -> _ObjectWriteOperationError:
    try:
        raise _ObjectWriteOperationError(message) from cause
    except _ObjectWriteOperationError as error:
        return error


class ObjectWriteReconciler:
    def __init__(
        self,
        *,
        repository: ObjectWriteRepository,
        storage: ObjectStore,
        owner: str,
        batch_size: int,
        lease_seconds: float,
        retry_base_seconds: float,
        retry_max_seconds: float,
        max_failures: int,
        operation_timeout_seconds: float,
    ) -> None:
        self.repository = repository
        self.storage = storage
        self.owner = owner
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.max_failures = max_failures
        self.operation_timeout_seconds = operation_timeout_seconds

    async def reconcile_item(self, item: ClaimedObjectWrite) -> ReconcileResult:
        started_at = time.monotonic()
        try:
            result = await self._reconcile_item(item)
        except asyncio.CancelledError:
            self._log_intent_result(
                item,
                started_at=started_at,
                outcome="cancelled",
                lost_lease=False,
            )
            raise
        except BaseException:
            self._log_intent_result(
                item,
                started_at=started_at,
                outcome="exception",
                lost_lease=False,
            )
            raise
        self._log_intent_result(
            item,
            started_at=started_at,
            outcome=result.value,
            lost_lease=result is ReconcileResult.LOST_LEASE,
        )
        return result

    async def _reconcile_item(self, item: ClaimedObjectWrite) -> ReconcileResult:
        try:
            inspection = await self.repository.inspect_reference(intent_id=item.identity.intent_id)
        except asyncio.CancelledError:
            raise
        except Exception as cause:
            return await self._record_failure(
                item,
                _operation_error("authoritative reference inspection failed", cause),
            )

        if inspection.status is ReferenceStatus.EXACT:
            return await self._record_writeback(
                self.repository.record_referenced(
                    intent_id=item.identity.intent_id,
                    owner=self.owner,
                ),
                success=ReconcileResult.REFERENCED,
                action="record referenced",
            )
        if inspection.status is ReferenceStatus.CONFLICT:
            return await self._record_writeback(
                self.repository.record_manual_review(
                    intent_id=item.identity.intent_id,
                    owner=self.owner,
                    error=inspection.reason or "authoritative reference facts conflict",
                ),
                success=ReconcileResult.MANUAL_REVIEW,
                action="record reference conflict",
            )
        if item.cleanup_after > item.database_now:
            return await self._record_writeback(
                self.repository.defer_until_grace(
                    intent_id=item.identity.intent_id,
                    owner=self.owner,
                    cleanup_after=item.cleanup_after,
                ),
                success=ReconcileResult.DEFERRED,
                action="defer until cleanup grace",
            )

        try:
            stored = await self._stat_object(key=item.identity.object_key)
        except asyncio.CancelledError:
            raise
        except _ObjectWriteOperationError as error:
            return await self._record_failure(item, error)
        if stored is None:
            return await self._record_cleaned(item)
        if not exact_object_identity(item, stored):
            return await self._record_writeback(
                self.repository.record_manual_review(
                    intent_id=item.identity.intent_id,
                    owner=self.owner,
                    error="object metadata conflicts with intent",
                ),
                success=ReconcileResult.MANUAL_REVIEW,
                action="record object metadata conflict",
            )
        try:
            renewed = await self.repository.renew_lease_for_delete(
                intent_id=item.identity.intent_id,
                owner=self.owner,
                lease_seconds=self.lease_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception as cause:
            return await self._record_failure(
                item,
                _operation_error("delete lease renewal failed", cause),
            )
        if not renewed:
            return ReconcileResult.LOST_LEASE
        return await self._await_cancellation_safe(
            self._bounded_delete_and_readback(item),
        )

    async def reconcile_once(self) -> Counter[ReconcileResult]:
        results: Counter[ReconcileResult] = Counter()
        for _ in range(self.batch_size):
            claimed = await self.repository.claim_due(
                owner=self.owner,
                lease_seconds=self.lease_seconds,
                batch_size=1,
            )
            if not claimed:
                break
            results[await self.reconcile_item(claimed[0])] += 1
        return results

    async def _bounded_delete_and_readback(
        self,
        item: ClaimedObjectWrite,
    ) -> ReconcileResult:
        delete_error = await self._delete_object(key=item.identity.object_key)
        try:
            stored = await self._stat_object(key=item.identity.object_key)
        except asyncio.CancelledError as cause:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                task.uncancel()
            return await self._record_failure(
                item,
                _operation_error("object delete readback was cancelled", cause),
            )
        except _ObjectWriteOperationError as error:
            return await self._record_failure(item, error)

        if stored is None:
            return await self._record_cleaned(item)
        if delete_error is not None:
            return await self._record_failure(item, delete_error)
        return await self._record_failure(
            item,
            _ObjectWriteOperationError("object remains present after delete"),
        )

    async def _delete_object(self, *, key: str) -> _ObjectWriteOperationError | None:
        delete_task = asyncio.create_task(self.storage.delete_object(key=key))
        try:
            async with asyncio.timeout(self.operation_timeout_seconds):
                await asyncio.shield(delete_task)
        except TimeoutError as cause:
            timeout_error = _operation_error("object delete timed out", cause)
            try:
                await asyncio.shield(delete_task)
            except asyncio.CancelledError as terminal_cause:
                return _operation_error("object delete was cancelled", terminal_cause)
            except Exception as terminal_cause:
                return _operation_error("object delete failed", terminal_cause)
            return timeout_error
        except asyncio.CancelledError as cause:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                task.uncancel()
            return _operation_error("object delete was cancelled", cause)
        except Exception as cause:
            return _operation_error("object delete failed", cause)
        return None

    async def _stat_object(self, *, key: str) -> StoredObject | None:
        try:
            async with asyncio.timeout(self.operation_timeout_seconds):
                return await self.storage.stat_object(key=key)
        except TimeoutError as cause:
            raise _ObjectWriteOperationError("object read timed out") from cause
        except Exception as cause:
            raise _ObjectWriteOperationError("object read failed") from cause

    async def _record_cleaned(self, item: ClaimedObjectWrite) -> ReconcileResult:
        return await self._record_writeback(
            self.repository.record_cleaned(
                intent_id=item.identity.intent_id,
                owner=self.owner,
            ),
            success=ReconcileResult.CLEANED,
            action="record cleaned",
        )

    async def _record_failure(
        self,
        item: ClaimedObjectWrite,
        error: BaseException,
    ) -> ReconcileResult:
        sanitized = sanitize_object_write_error(error)
        if item.failure_count + 1 >= self.max_failures:
            return await self._record_writeback(
                self.repository.record_failed_manual_review(
                    intent_id=item.identity.intent_id,
                    owner=self.owner,
                    error=sanitized,
                ),
                success=ReconcileResult.MANUAL_REVIEW,
                action="record retry exhaustion",
            )
        return await self._record_writeback(
            self.repository.record_failed(
                intent_id=item.identity.intent_id,
                owner=self.owner,
                retry_delay_seconds=self._retry_delay(
                    failure_count=item.failure_count,
                ),
                error=sanitized,
            ),
            success=ReconcileResult.FAILED,
            action="record failed attempt",
        )

    def _log_intent_result(
        self,
        item: ClaimedObjectWrite,
        *,
        started_at: float,
        outcome: str,
        lost_lease: bool,
    ) -> None:
        duration_ms = (time.monotonic() - started_at) * 1000
        log_result = logger.warning if outcome in {"exception", "failed"} else logger.info
        log_result(
            "document_object_write_reconcile_intent intent_id=%s tenant_id=%s prior_state=%s "
            "attempt=%s duration_ms=%.3f outcome=%s lost_lease=%s",
            item.identity.intent_id,
            item.identity.tenant_id,
            item.state.value,
            item.attempt_count + 1,
            duration_ms,
            outcome,
            str(lost_lease).lower(),
        )

    async def _record_writeback(
        self,
        operation: Awaitable[bool],
        *,
        success: ReconcileResult,
        action: str,
    ) -> ReconcileResult:
        del action
        try:
            recorded = await operation
        except asyncio.CancelledError:
            raise
        except Exception:
            return ReconcileResult.FAILED
        return success if recorded else ReconcileResult.LOST_LEASE

    async def _await_cancellation_safe(
        self,
        operation: Awaitable[ReconcileResult],
    ) -> ReconcileResult:
        safe_task = asyncio.create_task(operation)
        outer_cancellation: asyncio.CancelledError | None = None
        while True:
            try:
                result = await asyncio.shield(safe_task)
                break
            except asyncio.CancelledError as cancellation:
                current = asyncio.current_task()
                if current is None or not current.cancelling():
                    raise
                if outer_cancellation is None:
                    outer_cancellation = cancellation
                current.uncancel()
        if outer_cancellation is not None:
            raise outer_cancellation
        return result

    def _retry_delay(self, *, failure_count: int) -> float:
        if self.retry_base_seconds >= self.retry_max_seconds:
            return self.retry_max_seconds
        exponent_before_cap = math.ceil(
            math.log2(self.retry_max_seconds) - math.log2(self.retry_base_seconds)
        )
        if failure_count >= exponent_before_cap:
            return self.retry_max_seconds
        return math.ldexp(self.retry_base_seconds, failure_count)


async def reconciler_forever(
    reconciler: ObjectWriteReconciler,
    *,
    poll_seconds: float,
) -> None:
    while True:
        try:
            counts = await reconciler.reconcile_once()
            metrics = await reconciler.repository.metrics()
            last_error = (
                sanitize_object_write_error(RuntimeError(metrics.last_error))
                if metrics.last_error
                else None
            )
            logger.info(
                "document_object_write_reconcile claimed=%s referenced=%s cleaned=%s "
                "deferred=%s manual_review=%s failed=%s lost_lease=%s backlog=%s "
                "manual_review_backlog=%s failures=%s oldest=%s last_error=%s",
                sum(counts.values()),
                counts[ReconcileResult.REFERENCED],
                counts[ReconcileResult.CLEANED],
                counts[ReconcileResult.DEFERRED],
                counts[ReconcileResult.MANUAL_REVIEW],
                counts[ReconcileResult.FAILED],
                counts[ReconcileResult.LOST_LEASE],
                metrics.backlog_count,
                metrics.manual_review_count,
                metrics.failure_count,
                metrics.oldest_unresolved_at,
                last_error,
            )
        except asyncio.CancelledError:
            raise
        except Exception as cause:
            error = _operation_error("reconciler cycle failed", cause)
            logger.warning(
                "document_object_write_reconcile_cycle_failed error=%s",
                sanitize_object_write_error(error),
            )
        await asyncio.sleep(poll_seconds)


async def run_reconciler(settings: Settings) -> None:
    """Run recovery independently from the FastAPI application lifespan."""
    from repositories.session import AsyncSessionLocal, dispose_engine

    repository = PostgresObjectWriteRepository(AsyncSessionLocal)
    storage = ObjectStorageClient(settings)
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4()}"
    reconciler = ObjectWriteReconciler(
        repository=repository,
        storage=storage,
        owner=owner,
        batch_size=settings.object_write_reconciler_batch_size,
        lease_seconds=settings.object_write_reconciler_lease_seconds,
        retry_base_seconds=settings.object_write_reconciler_retry_base_seconds,
        retry_max_seconds=settings.object_write_reconciler_retry_max_seconds,
        max_failures=settings.object_write_reconciler_max_failures,
        operation_timeout_seconds=settings.object_storage_operation_timeout_seconds,
    )
    try:
        await reconciler_forever(
            reconciler,
            poll_seconds=settings.object_write_reconciler_poll_seconds,
        )
    finally:
        await dispose_engine()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_reconciler(settings))


if __name__ == "__main__":
    main()
