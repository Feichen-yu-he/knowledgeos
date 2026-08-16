import math

import pytest

from core.config import Settings
from core.errors import ProcessingError
from embedding.bge_m3 import BgeM3Embedder


class Model:
    max_seq_length = 0

    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors

    def encode(self, sentences: list[str], **_: object) -> list[list[float]]:
        return self.vectors[: len(sentences)]


def factory(vectors: list[list[float]]):
    return lambda *_args, **_kwargs: Model(vectors)


def test_embedder_batches_and_validates_vectors() -> None:
    embedder = BgeM3Embedder(Settings(), model_factory=factory([[0.25] * 1024] * 2))
    assert len(embedder.embed(["one", "two"])) == 2


def test_warmup_loads_model_and_validates_one_vector() -> None:
    embedder = BgeM3Embedder(Settings(), model_factory=factory([[0.25] * 1024]))
    embedder.warmup()


@pytest.mark.parametrize("vector", [[0.0] * 1023, [math.nan] * 1024, [math.inf] * 1024])
def test_embedder_rejects_invalid_vectors(vector: list[float]) -> None:
    embedder = BgeM3Embedder(Settings(), model_factory=factory([vector]))
    with pytest.raises(ProcessingError, match="Embedding vector"):
        embedder.embed(["text"])


def test_embedder_rejects_empty_input() -> None:
    with pytest.raises(ProcessingError, match="empty chunk"):
        BgeM3Embedder(Settings(), model_factory=factory([])).embed([])
