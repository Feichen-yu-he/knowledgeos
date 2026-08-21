"""Redis Streams publisher used by the durable PostgreSQL outbox relay."""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from core.config import Settings, get_settings


class IngestionQueueError(RuntimeError):
    """Raised when Redis cannot accept an outbox relay publication."""


class IngestionQueue:
    """Long-lived Redis Streams producer owned by the independent relay process."""

    def __init__(self, settings: Settings, *, redis: Any | None = None) -> None:
        self.stream_name = settings.ingestion_stream_name
        self.max_len = settings.ingestion_stream_max_len
        self._redis = redis or Redis.from_url(settings.redis_url, decode_responses=True)

    async def publish(self, payload: dict[str, str]) -> str:
        """Append one frozen outbox payload and return its Redis Stream entry identifier."""
        try:
            entry_id = await self._redis.xadd(
                self.stream_name,
                payload,
                maxlen=self.max_len,
                approximate=True,
            )
        except RedisError as error:
            raise IngestionQueueError("Unable to publish ingestion job event") from error
        return str(entry_id)

    async def close(self) -> None:
        """Release this relay producer's Redis connections during shutdown."""
        await self._redis.aclose()


def get_ingestion_queue() -> IngestionQueue:
    """Create a Redis Streams producer configured from Settings."""
    return IngestionQueue(get_settings())
