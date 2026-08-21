"""Independent transactional-outbox relay for Redis ingestion routing events."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

from clients.ingestion_queue import IngestionQueue
from core.config import Settings, get_settings
from core.logging import configure_logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ClaimedOutbox:
    job_id: UUID
    payload: dict[str, str]
    failure_count: int


@dataclass(frozen=True, slots=True)
class DispatchResult:
    claimed: int
    published: int
    failed: int
    lost_lease: int


@dataclass(frozen=True, slots=True)
class MaintenanceResult:
    completed: int
    backfilled: int
    metrics: object


class Publisher(Protocol):
    async def publish(self, payload: dict[str, str]) -> str: ...


class OutboxRepository(Protocol):
    async def claim_due(
        self,
        *,
        owner: str,
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedOutbox]: ...

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool: ...

    async def record_published(
        self,
        *,
        job_id: UUID,
        owner: str,
        republish_delay_seconds: float,
        stream_id: str,
    ) -> bool: ...

    async def mark_completed(self) -> int: ...

    async def backfill_queued(self, *, batch_size: int) -> int: ...

    async def metrics(self) -> object: ...


def sanitize_delivery_error(error: Exception) -> str:
    message = " ".join(str(error).split())
    message = re.sub(
        r"(?i)(rediss?://[^:\s/@]*:)[^@\s]+@",
        r"\1***@",
        message,
    )
    message = re.sub(
        r"(?i)([?&](?:password|passwd|token|secret|api[_-]?key)=)[^&\s]+",
        r"\1***",
        message,
    )
    return f"{type(error).__name__}: {message}"[:1000]


class IngestionOutboxRelay:
    def __init__(
        self,
        *,
        repository: OutboxRepository,
        publisher: Publisher,
        owner: str,
        batch_size: int,
        lease_seconds: float,
        retry_base_seconds: float,
        retry_max_seconds: float,
        republish_seconds: float,
        publish_timeout_seconds: float,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.owner = owner
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.republish_seconds = republish_seconds
        self.publish_timeout_seconds = publish_timeout_seconds

    async def dispatch_once(self) -> DispatchResult:
        claimed = await self.repository.claim_due(
            owner=self.owner,
            lease_seconds=self.lease_seconds,
            batch_size=self.batch_size,
        )
        outcomes = await asyncio.gather(*(self._deliver(item=item) for item in claimed))
        published = sum(outcome[0] for outcome in outcomes)
        failed = sum(outcome[1] for outcome in outcomes)
        lost_lease = sum(outcome[2] for outcome in outcomes)
        return DispatchResult(
            claimed=len(claimed),
            published=published,
            failed=failed,
            lost_lease=lost_lease,
        )

    async def _deliver(self, *, item: ClaimedOutbox) -> tuple[int, int, int]:
        started_at = time.perf_counter()
        try:
            async with asyncio.timeout(self.publish_timeout_seconds):
                stream_id = await self.publisher.publish(item.payload)
        except Exception as error:
            delay = self._retry_delay(failure_count=item.failure_count)
            recorded = await self.repository.record_failed(
                job_id=item.job_id,
                owner=self.owner,
                retry_delay_seconds=delay,
                error=sanitize_delivery_error(error),
            )
            self._log_delivery(
                job_id=item.job_id,
                outcome="failed",
                started_at=started_at,
                lost_lease=not recorded,
            )
            return (0, 1, 0) if recorded else (0, 0, 1)
        recorded = await self.repository.record_published(
            job_id=item.job_id,
            owner=self.owner,
            republish_delay_seconds=self.republish_seconds,
            stream_id=stream_id,
        )
        self._log_delivery(
            job_id=item.job_id,
            outcome="published",
            started_at=started_at,
            lost_lease=not recorded,
        )
        return (1, 0, 0) if recorded else (0, 0, 1)

    def _log_delivery(
        self,
        *,
        job_id: UUID,
        outcome: str,
        started_at: float,
        lost_lease: bool,
    ) -> None:
        log = logger.warning if lost_lease else logger.info
        log(
            "ingestion_outbox_delivery owner=%s job_id=%s outcome=%s duration_ms=%.3f "
            "lost_lease=%s",
            self.owner,
            job_id,
            outcome,
            (time.perf_counter() - started_at) * 1000,
            str(lost_lease).lower(),
        )

    def _retry_delay(self, *, failure_count: int) -> float:
        if self.retry_base_seconds >= self.retry_max_seconds:
            return self.retry_max_seconds
        exponent_before_cap = math.ceil(
            math.log2(self.retry_max_seconds) - math.log2(self.retry_base_seconds)
        )
        if failure_count >= exponent_before_cap:
            return self.retry_max_seconds
        return math.ldexp(self.retry_base_seconds, failure_count)

    async def maintain_once(self) -> MaintenanceResult:
        completed = await self.repository.mark_completed()
        backfilled = await self.repository.backfill_queued(batch_size=self.batch_size)
        metrics = await self.repository.metrics()
        return MaintenanceResult(
            completed=completed,
            backfilled=backfilled,
            metrics=metrics,
        )


async def relay_forever(
    relay: IngestionOutboxRelay,
    *,
    poll_seconds: float,
    compensation_seconds: float,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    next_maintenance_at = 0.0
    while True:
        monotonic_now = time.monotonic()
        if monotonic_now >= next_maintenance_at:
            try:
                maintenance = await relay.maintain_once()
                metrics = maintenance.metrics
                logger.info(
                    "ingestion_outbox_maintenance completed=%s backfilled=%s backlog=%s "
                    "never_published=%s failures=%s oldest=%s last_error=%s",
                    maintenance.completed,
                    maintenance.backfilled,
                    getattr(metrics, "backlog_count", "unknown"),
                    getattr(metrics, "never_published_count", "unknown"),
                    getattr(metrics, "failure_count", "unknown"),
                    getattr(metrics, "oldest_created_at", None),
                    getattr(metrics, "last_error", None),
                )
            except Exception:
                logger.exception("ingestion_outbox_maintenance_failed")
            next_maintenance_at = monotonic_now + compensation_seconds
        try:
            result = await relay.dispatch_once()
            if result.claimed:
                logger.info(
                    "ingestion_outbox_dispatch claimed=%s published=%s failed=%s lost_lease=%s",
                    result.claimed,
                    result.published,
                    result.failed,
                    result.lost_lease,
                )
        except Exception:
            logger.exception("ingestion_outbox_dispatch_failed")
        await sleep(poll_seconds)


async def run_relay(settings: Settings) -> None:
    """Run the relay as its own API-image process, independent of FastAPI lifespan."""
    from modules.ingestion.outbox_repository import PostgresOutboxRepository
    from repositories.session import AsyncSessionLocal, dispose_engine

    publisher = IngestionQueue(settings)
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4()}"
    relay = IngestionOutboxRelay(
        repository=PostgresOutboxRepository(AsyncSessionLocal),
        publisher=publisher,
        owner=owner,
        batch_size=settings.ingestion_outbox_batch_size,
        lease_seconds=settings.ingestion_outbox_lease_seconds,
        retry_base_seconds=settings.ingestion_outbox_retry_base_seconds,
        retry_max_seconds=settings.ingestion_outbox_retry_max_seconds,
        republish_seconds=settings.ingestion_outbox_republish_seconds,
        publish_timeout_seconds=settings.ingestion_outbox_publish_timeout_seconds,
    )
    try:
        await relay_forever(
            relay,
            poll_seconds=settings.ingestion_outbox_poll_seconds,
            compensation_seconds=settings.ingestion_outbox_compensation_seconds,
        )
    finally:
        await publisher.close()
        await dispose_engine()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_relay(settings))


if __name__ == "__main__":
    main()
