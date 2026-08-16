from unittest.mock import AsyncMock

import pytest

from core.config import Settings
from core.errors import ProcessingError
from main import run_worker


class StopWorker(RuntimeError):
    pass


class FailingEmbedder:
    def __init__(self, _: Settings) -> None:
        pass

    def warmup(self) -> None:
        raise ProcessingError("embedding_failed", "model unavailable")


class ReadyEmbedder:
    def __init__(self, _: Settings) -> None:
        self.warmed = False

    def warmup(self) -> None:
        self.warmed = True


class Index:
    def __init__(self, _: Settings) -> None:
        self.ready = False

    async def ensure_collection(self) -> None:
        self.ready = True


class Engine:
    def __init__(self) -> None:
        self.dispose = AsyncMock()


class Consumer:
    def __init__(self, _: Settings) -> None:
        self.ensure_group = AsyncMock()
        self.close = AsyncMock()

    async def pending_for_this_consumer(self):
        if False:
            yield "", {}

    async def reclaim_stale_pending(self):
        if False:
            yield "", {}

    async def new_messages(self):
        raise StopWorker


def unexpected_factory(_: Settings):
    raise AssertionError("consumer setup must not happen before warmup")


@pytest.mark.asyncio
async def test_warmup_failure_never_enters_redis_consumption() -> None:
    with pytest.raises(ProcessingError, match="model unavailable"):
        await run_worker(
            Settings(),
            embedder_factory=FailingEmbedder,
            index_factory=unexpected_factory,
            consumer_factory=unexpected_factory,
        )


@pytest.mark.asyncio
async def test_successful_warmup_precedes_consumer_group_setup() -> None:
    engine = Engine()
    consumer = Consumer(Settings())
    created: dict[str, object] = {}

    def embedder_factory(settings: Settings) -> ReadyEmbedder:
        embedder = ReadyEmbedder(settings)
        created["embedder"] = embedder
        return embedder

    def consumer_factory(_: Settings) -> Consumer:
        assert created["embedder"].warmed
        return consumer

    with pytest.raises(StopWorker):
        await run_worker(
            Settings(),
            embedder_factory=embedder_factory,
            index_factory=Index,
            repository_factory=lambda _: (object(), engine),
            consumer_factory=consumer_factory,
            storage_factory=lambda _: object(),
        )
    consumer.ensure_group.assert_awaited_once()
    consumer.close.assert_awaited_once()
    engine.dispose.assert_awaited_once()
