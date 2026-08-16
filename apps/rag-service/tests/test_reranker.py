from __future__ import annotations

import math

import pytest

from core.config import Settings
from core.errors import RetrievalError
from retrieval.reranker import BgeCrossEncoderReranker, _safe_score


def settings(**overrides: object) -> Settings:
    return Settings(rag_internal_service_token="t", **overrides)  # type: ignore[arg-type]


class FakeModel:
    def __init__(self, scores: list[float] | None = None, *, error: bool = False) -> None:
        self.scores = scores or []
        self.error = error
        self.last_kwargs: dict = {}

    def predict(self, pairs, **kwargs: object):
        self.last_kwargs = kwargs
        if self.error:
            raise RuntimeError("boom")
        return self.scores or [0.5] * len(pairs)


class RecordingCrossEncoder:
    """Captures constructor kwargs without loading a real model."""

    instances: list[dict] = []

    def __init__(self, model_name: str, **kwargs: object) -> None:
        RecordingCrossEncoder.instances.append({"model_name": model_name, **kwargs})

    def predict(self, pairs, **kwargs: object):
        return [0.5] * len(pairs)


def test_cross_encoder_constructor_uses_current_parameter_names(monkeypatch) -> None:
    import sentence_transformers

    RecordingCrossEncoder.instances = []
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", RecordingCrossEncoder)
    BgeCrossEncoderReranker(settings())._get_model()

    kwargs = RecordingCrossEncoder.instances[0]
    assert kwargs["model_name"] == "BAAI/bge-reranker-v2-m3"
    assert kwargs["max_length"] == 512
    assert kwargs["cache_folder"] == settings().embedding_cache_dir
    assert kwargs["activation_fn"] is not None
    assert "cache_dir" not in kwargs
    assert "default_activation_function" not in kwargs


def test_cross_encoder_uses_configured_max_length(monkeypatch) -> None:
    import sentence_transformers

    RecordingCrossEncoder.instances = []
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", RecordingCrossEncoder)
    BgeCrossEncoderReranker(settings(reranker_max_length=1024))._get_model()

    assert RecordingCrossEncoder.instances[0]["max_length"] == 1024


def test_rerank_empty_passages_returns_empty() -> None:
    assert BgeCrossEncoderReranker(settings()).rerank("query", []) == []


def test_rerank_returns_scores_from_model() -> None:
    model = FakeModel(scores=[0.9, 0.2])
    reranker = BgeCrossEncoderReranker(settings(), model_factory=lambda: model)
    assert reranker.rerank("query", ["a", "b"]) == [0.9, 0.2]


def test_rerank_forwards_batch_size_to_model() -> None:
    model = FakeModel()
    reranker = BgeCrossEncoderReranker(settings(reranker_batch_size=8), model_factory=lambda: model)
    reranker.rerank("query", ["a", "b"])
    assert model.last_kwargs["batch_size"] == 8


def test_model_predict_failure_maps_to_retrieval_error() -> None:
    reranker = BgeCrossEncoderReranker(settings(), model_factory=lambda: FakeModel(error=True))
    with pytest.raises(RetrievalError, match="reranker"):
        reranker.rerank("query", ["a"])


def test_non_finite_scores_are_sanitized() -> None:
    assert _safe_score(float("inf")) == 0.0
    assert _safe_score(float("nan")) == 0.0
    assert _safe_score("not-a-number") == 0.0
    assert _safe_score(0.75) == 0.75
    assert math.isfinite(_safe_score(0.75))
