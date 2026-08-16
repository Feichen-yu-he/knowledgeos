import pytest

from core.config import Settings
from core.errors import ProcessingError
from platform_init import run_platform_initialization


class Embedder:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    def warmup(self) -> None:
        self.events.append("warmup")


class Index:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    async def ensure_collection(self) -> None:
        self.events.append("collection")


@pytest.mark.asyncio
async def test_platform_initialization_warms_model_then_validates_collection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[str] = []
    await run_platform_initialization(
        Settings(),
        embedder_factory=lambda settings: Embedder(settings, events),
        index_factory=lambda settings: Index(settings, events),
    )
    assert events == ["warmup", "collection"]
    assert "KNOWLEDGEOS_PLATFORM_INIT_OK" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_platform_initialization_stops_before_qdrant_on_warmup_failure() -> None:
    def failing_embedder(_: Settings) -> object:
        class FailingEmbedder:
            def warmup(self) -> None:
                raise ProcessingError("embedding_failed", "model unavailable")

        return FailingEmbedder()

    def unexpected_index(_: Settings) -> object:
        raise AssertionError("Qdrant must not initialize after warmup failure")

    with pytest.raises(ProcessingError, match="model unavailable"):
        await run_platform_initialization(
            Settings(), embedder_factory=failing_embedder, index_factory=unexpected_index
        )
