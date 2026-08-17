"""Best-effort Redis Streams publisher for durable PostgreSQL ingestion jobs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from core.config import Settings, get_settings
from modules.ingestion.models import IngestionJob, IngestionJobType

INGESTION_EVENT_VERSION = "2"
INGESTION_QUEUED_EVENT_TYPE = "ingestion_job.queued"


class IngestionQueueError(RuntimeError):
    """Raised when Redis cannot accept a best-effort ingestion routing event."""


@dataclass(frozen=True, slots=True)
class IngestionJobQueuedEvent:
    """The strongly typed form of packages/contracts/ingestion-job-event.v2.json."""

    job_id: UUID
    tenant_id: UUID
    document_id: UUID
    job_type: IngestionJobType
    security_level: int
    occurred_at: datetime
    trace_id: str

    def as_stream_fields(self) -> dict[str, str]:
        """Convert the event to string-only Redis Stream fields without sensitive payload data."""
        return {
            "event_version": INGESTION_EVENT_VERSION,
            "event_type": INGESTION_QUEUED_EVENT_TYPE,
            "job_id": str(self.job_id),
            "tenant_id": str(self.tenant_id),
            "document_id": str(self.document_id),
            "job_type": self.job_type.value,
            "security_level": str(self.security_level),
            "occurred_at": self.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "trace_id": self.trace_id,
        }


class IngestionQueue:
    """Redis Streams producer; PostgreSQL remains authoritative when publish fails."""

    def __init__(self, settings: Settings) -> None:
        self.stream_name = settings.ingestion_stream_name
        self.max_len = settings.ingestion_stream_max_len
        self._redis = Redis.from_url(settings.redis_url, decode_responses=True)

    async def publish_queued_job(
        self, *, job: IngestionJob, security_level: int, trace_id: str
    ) -> str:
        """Append a versioned queued-job event and return its Redis Stream entry identifier."""
        event = IngestionJobQueuedEvent(
            job_id=job.id,
            tenant_id=job.tenant_id,
            document_id=job.document_id,
            job_type=job.job_type,
            security_level=security_level,
            occurred_at=datetime.now(UTC),
            trace_id=trace_id,
        )
        try:
            entry_id = await self._redis.xadd(
                self.stream_name,
                event.as_stream_fields(),
                maxlen=self.max_len,
                approximate=True,
            )
        except RedisError as error:
            raise IngestionQueueError("Unable to publish ingestion job event") from error
        finally:
            await self.close()
        return str(entry_id)

    async def close(self) -> None:
        """Release this producer's Redis connections during application shutdown."""
        await self._redis.aclose()


def get_ingestion_queue() -> IngestionQueue:
    """Create a request-scoped Redis Streams producer configured from Settings."""
    return IngestionQueue(get_settings())
