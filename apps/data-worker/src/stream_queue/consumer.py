"""Redis Streams consumer-group lifecycle and polling."""

from __future__ import annotations

import logging
from asyncio import sleep
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TypeVar

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from core.config import Settings

logger = logging.getLogger(__name__)
Result = TypeVar("Result")


class StreamConsumer:
    def __init__(self, settings: Settings, redis: Redis | None = None) -> None:
        self.settings = settings
        self.stream_name = settings.ingestion_stream_name
        self.group = settings.ingestion_consumer_group
        self.consumer = settings.consumer_name
        self.block_ms = settings.worker_poll_block_ms
        self.batch_size = settings.worker_batch_size
        self.claim_idle_ms = settings.worker_pending_claim_idle_ms
        self.nogroup_max_attempts = settings.worker_redis_nogroup_max_attempts
        self.nogroup_backoff_ms = settings.worker_redis_nogroup_backoff_ms
        self.redis = redis or Redis.from_url(settings.redis_url, decode_responses=True)

    async def ensure_group(self) -> None:
        try:
            await self.redis.xgroup_create(self.stream_name, self.group, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    async def pending_for_this_consumer(self) -> AsyncIterator[tuple[str, dict[str, str]]]:
        """Yield one startup batch assigned to this consumer without spinning on non-ACKed work."""
        response = await self._retry_after_nogroup(
            lambda: self.redis.xreadgroup(
                self.group,
                self.consumer,
                {self.stream_name: "0"},
                count=self.batch_size,
            )
        )
        for entry in _entries(response):
            yield entry

    async def reclaim_stale_pending(self) -> AsyncIterator[tuple[str, dict[str, str]]]:
        """Claim only inactive PEL entries from any consumer using Redis' idle-time guard."""
        start_id = "0-0"
        while True:
            response = await self._retry_after_nogroup(
                lambda start_id=start_id: self.redis.xautoclaim(
                    self.stream_name,
                    self.group,
                    self.consumer,
                    min_idle_time=self.claim_idle_ms,
                    start_id=start_id,
                    count=self.batch_size,
                )
            )
            if response is None:
                return
            next_id, entries, _deleted = response
            for message_id, fields in entries:
                yield str(message_id), dict(fields)
            if next_id == "0-0" or not entries:
                return
            start_id = str(next_id)

    async def new_messages(self) -> list[tuple[str, dict[str, str]]]:
        response = await self._retry_after_nogroup(
            lambda: self.redis.xreadgroup(
                self.group,
                self.consumer,
                {self.stream_name: ">"},
                count=self.batch_size,
                block=self.block_ms,
            )
        )
        return _entries(response)

    async def ack(self, message_id: str) -> None:
        await self._retry_after_nogroup(
            lambda: self.redis.xack(self.stream_name, self.group, message_id)
        )

    async def heartbeat(self, message_id: str) -> None:
        """Refresh this worker's PEL idle timer without changing message ownership."""
        await self._retry_after_nogroup(
            lambda: self.redis.xclaim(
                self.stream_name,
                self.group,
                self.consumer,
                min_idle_time=0,
                message_ids=[message_id],
                idle=0,
                justid=True,
            )
        )

    async def close(self) -> None:
        await self.redis.aclose()

    async def _retry_after_nogroup(
        self, operation: Callable[[], Awaitable[Result]]
    ) -> Result | None:
        try:
            return await operation()
        except ResponseError as error:
            if "NOGROUP" not in str(error).upper():
                raise
        for attempt in range(1, self.nogroup_max_attempts + 1):
            logger.warning(
                "redis_nogroup_recreating stream=%s group=%s attempt=%s max_attempts=%s",
                self.stream_name,
                self.group,
                attempt,
                self.nogroup_max_attempts,
            )
            try:
                await self.ensure_group()
                await sleep((self.nogroup_backoff_ms * attempt) / 1000)
                return await operation()
            except ResponseError as error:
                if "NOGROUP" not in str(error).upper():
                    raise
        logger.error(
            "redis_nogroup_recovery_exhausted stream=%s group=%s attempts=%s",
            self.stream_name,
            self.group,
            self.nogroup_max_attempts,
        )
        return None


def _entries(response: object) -> list[tuple[str, dict[str, str]]]:
    entries: list[tuple[str, dict[str, str]]] = []
    for _, messages in response or []:  # redis-py response shape: [(stream, [(id, fields)])]
        entries.extend((str(message_id), dict(fields)) for message_id, fields in messages)
    return entries
