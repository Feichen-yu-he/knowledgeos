from __future__ import annotations

import math

import pytest

from core.config import Settings
from core.errors import RetrievalError
from embedding.bge_m3 import BgeM3QueryEmbedder


class Model:
    max_seq_length = 0

    def __init__(self, vector: list[float]) -> None:
        self.vector = vector

    def encode(self, *_args: object, **_kwargs: object) -> list[list[float]]:
        return [self.vector]


def factory(vector: list[float]):
    return lambda *_args, **_kwargs: Model(vector)


def settings() -> Settings:
    return Settings(rag_internal_service_token="test")


def test_query_embedding_is_dense_1024() -> None:
    vector = BgeM3QueryEmbedder(settings(), factory([0.25] * 1024)).embed_query("query")
    assert len(vector) == 1024


def test_warmup_loads_the_model_once_and_reuses_it_for_first_retrieval() -> None:
    factory_calls = 0

    def tracking_factory(*_args: object, **_kwargs: object) -> Model:
        nonlocal factory_calls
        factory_calls += 1
        return Model([0.25] * 1024)

    embedder = BgeM3QueryEmbedder(settings(), tracking_factory)
    embedder.warmup()
    assert factory_calls == 1
    assert len(embedder.embed_query("first business query")) == 1024
    assert factory_calls == 1


def test_model_factory_receives_configured_cache_folder() -> None:
    received: dict[str, object] = {}

    def tracking_factory(*_args: object, **kwargs: object) -> Model:
        received.update(kwargs)
        return Model([0.25] * 1024)

    embedder = BgeM3QueryEmbedder(
        Settings(rag_internal_service_token="test", embedding_cache_dir="/tmp/model-cache"),
        tracking_factory,
    )
    embedder.warmup()
    assert received["cache_folder"] == "/tmp/model-cache"


@pytest.mark.parametrize("vector", [[0.0] * 1023, [math.nan] * 1024, [math.inf] * 1024])
def test_query_embedding_rejects_invalid_vectors(vector: list[float]) -> None:
    with pytest.raises(RetrievalError, match="Query embedding"):
        BgeM3QueryEmbedder(settings(), factory(vector)).embed_query("query")


def test_query_embedding_failure_is_sanitized() -> None:
    def failing_factory(*_args: object, **_kwargs: object):
        raise RuntimeError("model detail")

    with pytest.raises(RetrievalError, match="model could not be loaded"):
        BgeM3QueryEmbedder(settings(), failing_factory).embed_query("query")
