from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from clients.ingestion_queue import IngestionQueue, IngestionQueueError
from core.config import Settings
from modules.ingestion import relay as relay_module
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
    retry_delay_seconds: float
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

    async def claim_due(
        self, *, owner: str, lease_seconds: float, batch_size: int
    ) -> list[ClaimedOutbox]:
        assert owner
        assert lease_seconds > 0
        assert batch_size > 0
        return self.claims.pop(0) if self.claims else []

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool:
        self.failures.append(RecordedFailure(job_id, owner, retry_delay_seconds, error))
        return True

    async def record_published(self, **values: object) -> bool:
        if self.fail_publish_record_once:
            self.fail_publish_record_once = False
            raise RuntimeError("database unavailable after XADD")
        self.published.append(values)
        return True

    async def mark_completed(self) -> int:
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

    async def maintain_once(self) -> MaintenanceResult:
        self.maintenance_calls += 1
        return MaintenanceResult(0, 0, object())

    async def dispatch_once(self):  # type: ignore[no-untyped-def]
        self.dispatch_calls += 1
        return type("Dispatch", (), {"claimed": 0, "published": 0, "failed": 0, "lost_lease": 0})()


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


class CompletionTimeRepository:
    def __init__(
        self,
        item: ClaimedOutbox,
        *,
        published_writeback: bool = True,
        failed_writeback: bool = True,
    ) -> None:
        self.item = item
        self.published_writeback = published_writeback
        self.failed_writeback = failed_writeback
        self.publisher_finished = False
        self.republish_delay_seconds: float | None = None
        self.retry_delay_seconds: float | None = None
        self.last_error: str | None = None

    async def claim_due(
        self, *, owner: str, lease_seconds: float, batch_size: int
    ) -> list[ClaimedOutbox]:
        assert owner == "relay-a"
        assert lease_seconds == 30
        assert batch_size == 1
        return [self.item]

    async def record_published(
        self,
        *,
        job_id: UUID,
        owner: str,
        republish_delay_seconds: float,
        stream_id: str,
    ) -> bool:
        assert self.publisher_finished is True
        assert job_id == self.item.job_id
        assert owner == "relay-a"
        assert stream_id == "clock-1"
        self.republish_delay_seconds = republish_delay_seconds
        return self.published_writeback

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool:
        assert job_id == self.item.job_id
        assert owner == "relay-a"
        self.retry_delay_seconds = retry_delay_seconds
        self.last_error = error
        return self.failed_writeback

    async def mark_completed(self) -> int:
        return 1

    async def backfill_queued(self, *, batch_size: int) -> int:
        assert batch_size == 1
        return 0

    async def metrics(self) -> OutboxMetrics:
        return OutboxMetrics(0, 0, 0, None, None)


class DelayedPublisher:
    def __init__(self, repository: CompletionTimeRepository) -> None:
        self.repository = repository

    async def publish(self, payload: dict[str, str]) -> str:
        await asyncio.sleep(0.01)
        self.repository.publisher_finished = True
        return "clock-1"


class NeverPublisher:
    async def publish(self, payload: dict[str, str]) -> str:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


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
async def test_dispatch_delegates_all_wall_clock_timestamps_to_the_repository() -> None:
    repository = CompletionTimeRepository(delivery())
    relay = IngestionOutboxRelay(
        repository=repository,  # type: ignore[arg-type]
        publisher=DelayedPublisher(repository),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    result = await relay.dispatch_once()

    assert result.published == 1
    assert repository.republish_delay_seconds == 60


@pytest.mark.asyncio
async def test_maintenance_delegates_completion_time_to_the_repository() -> None:
    repository = CompletionTimeRepository(delivery())
    relay = IngestionOutboxRelay(
        repository=repository,  # type: ignore[arg-type]
        publisher=DelayedPublisher(repository),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    result = await relay.maintain_once()

    assert result.completed == 1


@pytest.mark.asyncio
async def test_successful_publish_with_a_lost_lease_is_not_counted_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    item = delivery()
    repository = CompletionTimeRepository(item, published_writeback=False)
    relay = IngestionOutboxRelay(
        repository=repository,  # type: ignore[arg-type]
        publisher=DelayedPublisher(repository),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    caplog.set_level(logging.INFO, logger="modules.ingestion.relay")

    result = await relay.dispatch_once()

    assert (result.published, result.failed, result.lost_lease) == (0, 0, 1)
    assert f"owner=relay-a job_id={item.job_id}" in caplog.text
    assert "duration_ms=" in caplog.text
    assert "lost_lease=true" in caplog.text


@pytest.mark.asyncio
async def test_failed_publish_with_a_lost_lease_is_not_counted() -> None:
    item = delivery()
    repository = CompletionTimeRepository(item, failed_writeback=False)
    relay = IngestionOutboxRelay(
        repository=repository,  # type: ignore[arg-type]
        publisher=SequencedPublisher([IngestionQueueError("unavailable")]),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=2,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )

    result = await relay.dispatch_once()

    assert (result.published, result.failed, result.lost_lease) == (0, 0, 1)


@pytest.mark.asyncio
async def test_publish_timeout_is_recorded_after_the_timeout_completes() -> None:
    item = delivery()
    repository = CompletionTimeRepository(item)
    relay = IngestionOutboxRelay(
        repository=repository,  # type: ignore[arg-type]
        publisher=NeverPublisher(),
        owner="relay-a",
        batch_size=1,
        lease_seconds=30,
        retry_base_seconds=2,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=0.01,
    )

    result = await relay.dispatch_once()

    assert (result.published, result.failed, result.lost_lease) == (0, 1, 0)
    assert repository.retry_delay_seconds == 2
    assert repository.last_error is not None
    assert repository.last_error.startswith("TimeoutError:")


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
    first_result = await relay.dispatch_once()
    second_result = await relay.dispatch_once()

    assert (first_result.claimed, first_result.published, first_result.failed) == (1, 0, 1)
    assert (second_result.claimed, second_result.published, second_result.failed) == (1, 1, 0)
    assert repository.failures[0].retry_delay_seconds == 2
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
    with pytest.raises(RuntimeError, match="database unavailable after XADD"):
        await relay.dispatch_once()
    recovered = await relay.dispatch_once()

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
    await relay.dispatch_once()

    assert repository.failures[0].retry_delay_seconds == 30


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
    await relay.dispatch_once()

    assert repository.failures[0].retry_delay_seconds == 30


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

    result = await relay.dispatch_once()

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


def test_relay_settings_reserve_an_explicit_database_writeback_margin() -> None:
    with pytest.raises(ValidationError, match="writeback margin"):
        Settings(
            ingestion_outbox_lease_seconds=6,
            ingestion_outbox_publish_timeout_seconds=5,
            ingestion_outbox_writeback_margin_seconds=2,
        )


def test_relay_settings_accept_the_exact_database_writeback_margin_boundary() -> None:
    settings = Settings(
        ingestion_outbox_lease_seconds=7,
        ingestion_outbox_publish_timeout_seconds=5,
        ingestion_outbox_writeback_margin_seconds=2,
    )

    assert settings.ingestion_outbox_lease_seconds == 7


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

    result = await relay.maintain_once()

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


@pytest.mark.asyncio
async def test_relay_loop_does_not_consult_the_application_wall_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ExplodingApplicationClock:
        @classmethod
        def now(cls, *_: object, **__: object) -> None:
            raise AssertionError("application wall clock must not control delivery")

    monkeypatch.setattr(relay_module, "datetime", ExplodingApplicationClock, raising=False)
    relay = IterationRelay()

    async def stop_after_first_iteration(_: float) -> None:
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
