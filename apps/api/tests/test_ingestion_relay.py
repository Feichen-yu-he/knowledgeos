from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from clients.ingestion_queue import IngestionQueue, IngestionQueueError
from core.config import Settings
from modules.ingestion.outbox_repository import OutboxMetrics
from modules.ingestion.relay import (
    ClaimedOutbox,
    IngestionOutboxRelay,
    MaintenanceResult,
    relay_forever,
    sanitize_delivery_error,
)


@dataclass
class RecordedFailure:
    job_id: UUID
    owner: str
    attempted_at: datetime
    next_attempt_at: datetime
    error: str


class RecordingRepository:
    def __init__(self, claims: list[list[ClaimedOutbox]]) -> None:
        self.claims = claims
        self.failures: list[RecordedFailure] = []
        self.published: list[dict[str, object]] = []
        self.fail_publish_record_once = False
        self.completed = 3
        self.backfilled = 2
        self.metric_snapshot = OutboxMetrics(7, 4, 5, None, "RedisError: unavailable")

    async def claim_due(self, **_: object) -> list[ClaimedOutbox]:
        return self.claims.pop(0) if self.claims else []

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        attempted_at: datetime,
        next_attempt_at: datetime,
        error: str,
    ) -> None:
        self.failures.append(RecordedFailure(job_id, owner, attempted_at, next_attempt_at, error))

    async def record_published(self, **values: object) -> None:
        if self.fail_publish_record_once:
            self.fail_publish_record_once = False
            raise RuntimeError("database unavailable after XADD")
        self.published.append(values)

    async def mark_completed(self, *, now: datetime) -> int:
        assert now.tzinfo is not None
        return self.completed

    async def backfill_queued(self, *, batch_size: int) -> int:
        assert batch_size > 0
        return self.backfilled

    async def metrics(self) -> OutboxMetrics:
        return self.metric_snapshot


class SequencedPublisher:
    def __init__(self, outcomes: list[str | Exception]) -> None:
        self.outcomes = outcomes
        self.payloads: list[dict[str, str]] = []

    async def publish(self, payload: dict[str, str]) -> str:
        self.payloads.append(payload)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class IterationRelay:
    def __init__(self) -> None:
        self.maintenance_calls = 0
        self.dispatch_calls = 0

    async def maintain_once(self, *, now: datetime) -> MaintenanceResult:
        self.maintenance_calls += 1
        return MaintenanceResult(0, 0, object())

    async def dispatch_once(self, *, now: datetime):  # type: ignore[no-untyped-def]
        self.dispatch_calls += 1
        return type("Dispatch", (), {"claimed": 0, "published": 0, "failed": 0})()


class RecordingRedis:
    def __init__(self) -> None:
        self.xadds: list[tuple[str, dict[str, str], int, bool]] = []
        self.closed = False

    async def xadd(
        self,
        stream: str,
        payload: dict[str, str],
        *,
        maxlen: int,
        approximate: bool,
    ) -> str:
        self.xadds.append((stream, payload, maxlen, approximate))
        return "31-0"

    async def aclose(self) -> None:
        self.closed = True


class ConcurrentPublisher:
    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def publish(self, payload: dict[str, str]) -> str:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        return f"{payload['job_id']}-0"


def delivery(job_id: UUID | None = None, *, failure_count: int = 0) -> ClaimedOutbox:
    job_id = job_id or uuid4()
    return ClaimedOutbox(
        job_id=job_id,
        payload={
            "event_version": "2",
            "event_type": "ingestion_job.queued",
            "job_id": str(job_id),
        },
        failure_count=failure_count,
    )


@pytest.mark.asyncio
async def test_redis_failure_is_persisted_then_a_later_attempt_can_publish() -> None:
    item = delivery()
    repository = RecordingRepository([[item], [item]])
    publisher = SequencedPublisher(
        [IngestionQueueError("redis://user:secret@redis:6379 unavailable"), "17-0"]
    )
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=publisher,
        owner="relay-a",
        batch_size=10,
        lease_seconds=30,
        retry_base_seconds=2.0,
        retry_max_seconds=30.0,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    first_attempt = datetime(2026, 8, 21, 11, 0, tzinfo=UTC)

    first_result = await relay.dispatch_once(now=first_attempt)
    second_result = await relay.dispatch_once(now=first_attempt + timedelta(seconds=2))

    assert (first_result.claimed, first_result.published, first_result.failed) == (1, 0, 1)
    assert (second_result.claimed, second_result.published, second_result.failed) == (1, 1, 0)
    assert repository.failures[0].next_attempt_at == first_attempt + timedelta(seconds=2)
    assert "secret" not in repository.failures[0].error
    assert repository.published[0]["stream_id"] == "17-0"


@pytest.mark.asyncio
async def test_crash_after_xadd_redelivers_the_same_job_after_lease_recovery() -> None:
    item = delivery()
    repository = RecordingRepository([[item], [item]])
    repository.fail_publish_record_once = True
    publisher = SequencedPublisher(["20-0", "21-0"])
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=publisher,
        owner="relay-a",
        batch_size=1,
        lease_seconds=5,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    started_at = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)

    with pytest.raises(RuntimeError, match="database unavailable after XADD"):
        await relay.dispatch_once(now=started_at)
    recovered = await relay.dispatch_once(now=started_at + timedelta(seconds=6))

    assert recovered.published == 1
    assert publisher.payloads == [item.payload, item.payload]
    assert repository.published[0]["stream_id"] == "21-0"


@pytest.mark.asyncio
async def test_retry_backoff_is_exponential_and_capped() -> None:
    item = delivery(failure_count=8)
    repository = RecordingRepository([[item]])
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=SequencedPublisher([IngestionQueueError("unavailable")]),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=2,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    attempted_at = datetime(2026, 8, 21, 12, 30, tzinfo=UTC)

    await relay.dispatch_once(now=attempted_at)

    assert repository.failures[0].next_attempt_at == attempted_at + timedelta(seconds=30)


@pytest.mark.asyncio
async def test_retry_backoff_does_not_overflow_after_many_failures() -> None:
    item = delivery(failure_count=10_000)
    repository = RecordingRepository([[item]])
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=SequencedPublisher([IngestionQueueError("unavailable")]),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=2.0,
        retry_max_seconds=30.0,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    attempted_at = datetime(2026, 8, 21, 12, 35, tzinfo=UTC)

    await relay.dispatch_once(now=attempted_at)

    assert repository.failures[0].next_attempt_at == attempted_at + timedelta(seconds=30)


def test_retry_backoff_handles_a_subnormal_positive_base_without_integer_conversion() -> None:
    smallest_positive_float = float.fromhex("0x0.0000000000001p-1022")
    relay = IngestionOutboxRelay(
        repository=RecordingRepository([]),
        publisher=SequencedPublisher([]),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=smallest_positive_float,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    delay = relay._retry_delay(failure_count=1024)  # noqa: SLF001

    assert delay == math.ldexp(smallest_positive_float, 1024)


@pytest.mark.asyncio
async def test_claimed_batch_publishes_concurrently_within_one_lease_window() -> None:
    first = delivery()
    second = delivery()
    repository = RecordingRepository([[first, second]])
    publisher = ConcurrentPublisher()
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=publisher,
        owner="relay-a",
        batch_size=2,
        lease_seconds=5,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    result = await relay.dispatch_once(now=datetime(2026, 8, 21, 12, 45, tzinfo=UTC))

    assert result.published == 2
    assert publisher.max_active == 2


@pytest.mark.parametrize(
    ("redis_url", "redacted_url"),
    [
        ("redis://alice:super-secret@redis:6379/0", "redis://alice:***@redis:6379/0"),
        ("redis://:super-secret@redis:6379/0", "redis://:***@redis:6379/0"),
    ],
)
def test_delivery_errors_are_single_line_redacted_and_bounded(
    redis_url: str, redacted_url: str
) -> None:
    error = RuntimeError(f"{redis_url}\n" + ("x" * 2000))

    sanitized = sanitize_delivery_error(error)

    assert sanitized.startswith(f"RuntimeError: {redacted_url} ")
    assert "super-secret" not in sanitized
    assert "\n" not in sanitized
    assert len(sanitized) == 1000


def test_delivery_errors_redact_credential_like_query_parameters() -> None:
    error = RuntimeError(
        "redis://redis:6379/0?password=query-secret&token=query-token&socket_timeout=5"
    )

    sanitized = sanitize_delivery_error(error)

    assert "query-secret" not in sanitized
    assert "query-token" not in sanitized
    assert "password=***" in sanitized
    assert "token=***" in sanitized
    assert "socket_timeout=5" in sanitized


def test_relay_settings_reject_a_lease_shorter_than_publish_timeout() -> None:
    with pytest.raises(ValidationError, match="lease must exceed publish timeout"):
        Settings(
            ingestion_outbox_lease_seconds=2,
            ingestion_outbox_publish_timeout_seconds=3,
        )


def test_relay_settings_reject_an_inverted_retry_window() -> None:
    with pytest.raises(ValidationError, match="retry base must not exceed retry max"):
        Settings(
            ingestion_outbox_retry_base_seconds=10,
            ingestion_outbox_retry_max_seconds=5,
        )


@pytest.mark.asyncio
async def test_queue_keeps_its_connection_open_between_relay_publications() -> None:
    redis = RecordingRedis()
    settings = Settings(
        ingestion_stream_name="knowledgeos:test:relay",
        ingestion_stream_max_len=123,
    )
    queue = IngestionQueue(settings, redis=redis)  # type: ignore[arg-type]
    payload = {"event_version": "2", "job_id": str(uuid4())}

    stream_id = await queue.publish(payload)

    assert stream_id == "31-0"
    assert redis.xadds == [("knowledgeos:test:relay", payload, 123, True)]
    assert redis.closed is False
    await queue.close()
    assert redis.closed is True


@pytest.mark.asyncio
async def test_maintenance_completes_claimed_jobs_and_backfills_missing_queued_jobs() -> None:
    repository = RecordingRepository([])
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=SequencedPublisher([]),
        owner="relay-a",
        batch_size=25,
        lease_seconds=30,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    result = await relay.maintain_once(now=datetime(2026, 8, 21, 14, 0, tzinfo=UTC))

    assert result == MaintenanceResult(
        completed=3,
        backfilled=2,
        metrics=repository.metric_snapshot,
    )


@pytest.mark.asyncio
async def test_relay_loop_runs_maintenance_separately_from_fastapi_lifespan() -> None:
    relay = IterationRelay()
    sleeps: list[float] = []

    async def stop_after_first_iteration(delay: float) -> None:
        sleeps.append(delay)
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await relay_forever(
            relay,  # type: ignore[arg-type]
            poll_seconds=0.25,
            compensation_seconds=60,
            sleep=stop_after_first_iteration,
        )

    assert relay.maintenance_calls == 1
    assert relay.dispatch_calls == 1
    assert sleeps == [0.25]
