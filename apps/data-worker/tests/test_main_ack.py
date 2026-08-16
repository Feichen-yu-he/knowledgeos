from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from core.errors import FinalizationError
from main import handle
from services.ingestion import ProcessingDisposition
from stream_queue.events import IngestionEvent


def fields() -> dict[str, str]:
    from datetime import UTC, datetime

    return {
        "event_version": "1",
        "event_type": "ingestion_job.queued",
        "job_id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "document_id": str(uuid4()),
        "job_type": "ingest",
        "occurred_at": datetime.now(UTC).isoformat(),
        "trace_id": "ack-test",
    }


class Consumer:
    def __init__(self) -> None:
        self.settings = type("Settings", (), {"worker_processing_heartbeat_ms": 60_000})()
        self.ack = AsyncMock()
        self.heartbeat = AsyncMock()


class Service:
    def __init__(self, result: str | Exception) -> None:
        self.result = result

    async def process(self, _: IngestionEvent) -> str:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.asyncio
async def test_pending_disposition_is_never_acked() -> None:
    consumer = Consumer()
    await handle(consumer, Service(ProcessingDisposition.PENDING), "1-0", fields())
    consumer.ack.assert_not_awaited()


@pytest.mark.asyncio
async def test_terminal_disposition_is_acked() -> None:
    consumer = Consumer()
    await handle(consumer, Service(ProcessingDisposition.ACK), "1-0", fields())
    consumer.ack.assert_awaited_once_with("1-0")


@pytest.mark.asyncio
async def test_postgres_terminal_failure_stays_pending() -> None:
    consumer = Consumer()
    with pytest.raises(FinalizationError):
        await handle(consumer, Service(FinalizationError("commit failed")), "1-0", fields())
    consumer.ack.assert_not_awaited()
