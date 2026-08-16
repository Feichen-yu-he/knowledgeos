from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ResponseError

from core.config import Settings
from stream_queue.consumer import StreamConsumer


@pytest.mark.asyncio
async def test_consumer_group_creation_is_idempotent() -> None:
    redis = AsyncMock()
    redis.xgroup_create.side_effect = ResponseError("BUSYGROUP Consumer Group name already exists")
    consumer = StreamConsumer(Settings(), redis=redis)
    await consumer.ensure_group()
    redis.xgroup_create.assert_awaited_once()


@pytest.mark.asyncio
async def test_pending_messages_are_read_before_new_messages() -> None:
    redis = AsyncMock()
    redis.xreadgroup.return_value = [("knowledgeos:ingestion:v1", [("1-0", {"x": "1"})])]
    consumer = StreamConsumer(Settings(), redis=redis)
    assert [entry async for entry in consumer.pending_for_this_consumer()] == [("1-0", {"x": "1"})]
    assert redis.xreadgroup.await_args_list[0].args[2] == {"knowledgeos:ingestion:v1": "0"}
    assert redis.xreadgroup.await_count == 1


@pytest.mark.asyncio
async def test_old_consumer_pending_is_claimed_only_after_idle_threshold() -> None:
    redis = AsyncMock()
    redis.xautoclaim.side_effect = [
        ("0-0", [("1-0", {"event_version": "1"})], []),
    ]
    settings = Settings(worker_pending_claim_idle_ms=300_000)
    consumer = StreamConsumer(settings, redis=redis)
    assert [entry async for entry in consumer.reclaim_stale_pending()] == [
        ("1-0", {"event_version": "1"})
    ]
    assert redis.xautoclaim.await_args.kwargs["min_idle_time"] == 300_000


@pytest.mark.asyncio
async def test_heartbeat_resets_idle_without_ack() -> None:
    redis = AsyncMock()
    consumer = StreamConsumer(Settings(), redis=redis)
    await consumer.heartbeat("1-0")
    redis.xclaim.assert_awaited_once()
    assert redis.xclaim.await_args.kwargs["idle"] == 0


@pytest.mark.asyncio
async def test_nogroup_on_read_recreates_group_then_retries() -> None:
    redis = AsyncMock()
    redis.xreadgroup.side_effect = [ResponseError("NOGROUP missing"), []]
    consumer = StreamConsumer(Settings(), redis=redis)
    assert await consumer.new_messages() == []
    redis.xgroup_create.assert_awaited_once()
    assert redis.xreadgroup.await_count == 2


@pytest.mark.asyncio
async def test_nogroup_on_reclaim_recreates_group_then_retries() -> None:
    redis = AsyncMock()
    redis.xautoclaim.side_effect = [ResponseError("NOGROUP missing"), ("0-0", [], [])]
    consumer = StreamConsumer(Settings(), redis=redis)
    assert [entry async for entry in consumer.reclaim_stale_pending()] == []
    redis.xgroup_create.assert_awaited_once()
    assert redis.xautoclaim.await_count == 2


@pytest.mark.asyncio
async def test_nogroup_on_heartbeat_recreates_group_then_retries() -> None:
    redis = AsyncMock()
    redis.xclaim.side_effect = [ResponseError("NOGROUP missing"), []]
    consumer = StreamConsumer(Settings(), redis=redis)
    await consumer.heartbeat("1-0")
    redis.xgroup_create.assert_awaited_once()
    assert redis.xclaim.await_count == 2


@pytest.mark.asyncio
async def test_multiple_nogroup_recoveries_eventually_continue_reading() -> None:
    redis = AsyncMock()
    redis.xreadgroup.side_effect = [ResponseError("NOGROUP"), ResponseError("NOGROUP"), []]
    consumer = StreamConsumer(
        Settings(worker_redis_nogroup_max_attempts=3, worker_redis_nogroup_backoff_ms=1),
        redis=redis,
    )
    assert await consumer.new_messages() == []
    assert redis.xgroup_create.await_count == 2
    assert redis.xreadgroup.await_count == 3


@pytest.mark.asyncio
async def test_multiple_nogroup_recoveries_eventually_continue_claiming() -> None:
    redis = AsyncMock()
    redis.xautoclaim.side_effect = [
        ResponseError("NOGROUP"),
        ResponseError("NOGROUP"),
        ("0-0", [], []),
    ]
    consumer = StreamConsumer(
        Settings(worker_redis_nogroup_max_attempts=3, worker_redis_nogroup_backoff_ms=1),
        redis=redis,
    )
    assert [entry async for entry in consumer.reclaim_stale_pending()] == []
    assert redis.xgroup_create.await_count == 2
    assert redis.xautoclaim.await_count == 3


@pytest.mark.asyncio
async def test_multiple_nogroup_recoveries_eventually_continue_heartbeat_and_ack() -> None:
    redis = AsyncMock()
    redis.xclaim.side_effect = [ResponseError("NOGROUP"), ResponseError("NOGROUP"), []]
    redis.xack.side_effect = [ResponseError("NOGROUP"), ResponseError("NOGROUP"), 1]
    consumer = StreamConsumer(
        Settings(worker_redis_nogroup_max_attempts=3, worker_redis_nogroup_backoff_ms=1),
        redis=redis,
    )
    await consumer.heartbeat("1-0")
    await consumer.ack("1-0")
    assert redis.xclaim.await_count == 3
    assert redis.xack.await_count == 3
    assert redis.xgroup_create.await_count == 4


@pytest.mark.asyncio
async def test_exhausted_nogroup_leaves_read_operation_safe_to_retry_later() -> None:
    redis = AsyncMock()
    redis.xreadgroup.side_effect = [ResponseError("NOGROUP")] * 4
    consumer = StreamConsumer(
        Settings(worker_redis_nogroup_max_attempts=3, worker_redis_nogroup_backoff_ms=1),
        redis=redis,
    )
    assert await consumer.new_messages() == []
    assert redis.xgroup_create.await_count == 3
    assert redis.xreadgroup.await_count == 4
