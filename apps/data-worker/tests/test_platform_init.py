import pytest

from core.config import Settings
from core.errors import ProcessingError
from platform_init import BgeRerankerPrewarmer, run_platform_initialization


class Embedder:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    def warmup(self) -> None:
        self.events.append("warmup")


class Reranker:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    def warmup(self) -> None:
        self.events.append("reranker")


class Index:
    def __init__(self, _: Settings, events: list[str]) -> None:
        self.events = events

    async def initialize_collection(self) -> None:
        self.events.append("initialize_collection")

    async def validate_collection(self) -> None:
        self.events.append("validate_collection")


@pytest.mark.asyncio
async def test_platform_initialization_warms_models_then_initializes_collection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[str] = []
    await run_platform_initialization(
        Settings(),
        embedder_factory=lambda settings: Embedder(settings, events),
        reranker_factory=lambda settings: Reranker(settings, events),
        index_factory=lambda settings: Index(settings, events),
    )
    assert events == ["warmup", "reranker", "initialize_collection"]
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


@pytest.mark.asyncio
async def test_platform_initialization_stops_before_qdrant_on_reranker_failure() -> None:
    events: list[str] = []

    def failing_reranker(_: Settings) -> object:
        class FailingReranker:
            def warmup(self) -> None:
                raise ProcessingError("reranker_prewarm_failed", "reranker unavailable")

        return FailingReranker()

    def unexpected_index(_: Settings) -> object:
        raise AssertionError("Qdrant must not initialize after reranker failure")

    with pytest.raises(ProcessingError, match="reranker unavailable"):
        await run_platform_initialization(
            Settings(),
            embedder_factory=lambda settings: Embedder(settings, events),
            reranker_factory=failing_reranker,
            index_factory=unexpected_index,
        )


class RecordingCrossEncoder:
    """Captures constructor kwargs without loading a real model."""

    instances: list[dict] = []

    def __init__(self, model_name: str, **kwargs: object) -> None:
        RecordingCrossEncoder.instances.append({"model_name": model_name, **kwargs})

    def predict(self, pairs, **kwargs: object):
        return [0.5] * len(pairs)


def test_reranker_prewarm_uses_current_parameter_names(monkeypatch) -> None:
    import sentence_transformers

    RecordingCrossEncoder.instances = []
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", RecordingCrossEncoder)
    BgeRerankerPrewarmer(Settings()).warmup()

    kwargs = RecordingCrossEncoder.instances[0]
    assert kwargs["model_name"] == "BAAI/bge-reranker-v2-m3"
    assert kwargs["max_length"] == 512
    assert kwargs["cache_folder"] == Settings().embedding_cache_dir
    assert kwargs["activation_fn"] is not None
    assert "cache_dir" not in kwargs
    assert "default_activation_function" not in kwargs


def test_reranker_prewarm_uses_configured_max_length(monkeypatch) -> None:
    import sentence_transformers

    RecordingCrossEncoder.instances = []
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", RecordingCrossEncoder)
    BgeRerankerPrewarmer(Settings(reranker_max_length=1024)).warmup()

    assert RecordingCrossEncoder.instances[0]["max_length"] == 1024
