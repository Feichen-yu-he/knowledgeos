"""Executable worker entrypoint."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from core.config import Settings, get_settings
from core.errors import FinalizationError
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3Embedder
from indexing.qdrant_index import QdrantIndex
from processing.tokenization import warm_tokenization
from repositories.database import make_repository
from services.ingestion import IngestionService, ProcessingDisposition
from storage.object_storage import ObjectStorage
from stream_queue.consumer import StreamConsumer
from stream_queue.events import EventValidationError, parse_event

logger = logging.getLogger(__name__)


async def handle(
    consumer: StreamConsumer, service: IngestionService, message_id: str, fields: dict[str, str]
) -> None:
    try:
        event = parse_event(fields)
    except EventValidationError:
        logger.exception("invalid_ingestion_event message_id=%s", message_id)
        await consumer.ack(message_id)
        return
    heartbeat_task = asyncio.create_task(_heartbeat(consumer, message_id))
    try:
        disposition = await service.process(event)
    finally:
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task
    if disposition == ProcessingDisposition.ACK:
        await consumer.ack(message_id)


async def process_entry(
    consumer: StreamConsumer, service: IngestionService, message_id: str, fields: dict[str, str]
) -> None:
    """Handle one entry without letting a finalization failure stop the worker.

    A finalization failure means PostgreSQL did not durably record a terminal state, so the
    Stream entry must remain un-ACKed. Re-raising would crash the whole worker and stall every
    other message; logging and continuing keeps the entry pending for a later recovery pass.
    """
    try:
        await handle(consumer, service, message_id, fields)
    except FinalizationError:
        logger.exception("finalization_pending_message_kept message_id=%s", message_id)


async def _heartbeat(consumer: StreamConsumer, message_id: str) -> None:
    while True:
        await asyncio.sleep(consumer.settings.worker_processing_heartbeat_ms / 1000)
        await consumer.heartbeat(message_id)


async def run() -> None:
    await run_worker(get_settings())


async def run_worker(
    settings: Settings,
    *,
    embedder_factory: Callable[[Settings], BgeM3Embedder] = BgeM3Embedder,
    index_factory: Callable[[Settings], QdrantIndex] = QdrantIndex,
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
    consumer_factory: Callable[[Settings], StreamConsumer] = StreamConsumer,
    storage_factory: Callable[[Settings], ObjectStorage] = ObjectStorage,
) -> None:
    """Warm models first; only a successful preflight may create or consume a Redis group."""
    embedder = embedder_factory(settings)
    await asyncio.to_thread(embedder.warmup)
    warm_tokenization()
    index = index_factory(settings)
    await index.ensure_collection()
    repository, engine = repository_factory(settings.database_url)
    consumer = consumer_factory(settings)
    service = IngestionService(
        repository=repository,
        storage=storage_factory(settings),
        embedder=embedder,
        index=index,
        settings=settings,
    )
    await consumer.ensure_group()
    try:
        async for message_id, fields in consumer.pending_for_this_consumer():
            await process_entry(consumer, service, message_id, fields)
        async for message_id, fields in consumer.reclaim_stale_pending():
            await process_entry(consumer, service, message_id, fields)
        while True:
            async for message_id, fields in consumer.reclaim_stale_pending():
                await process_entry(consumer, service, message_id, fields)
            for message_id, fields in await consumer.new_messages():
                await process_entry(consumer, service, message_id, fields)
    finally:
        await consumer.close()
        await engine.dispose()


def main() -> None:
    configure_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
