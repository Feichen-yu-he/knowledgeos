"""Lazy, validated sentence-transformers adapter for BGE-M3 dense vectors."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Protocol

from core.config import Settings
from core.errors import ProcessingError

VECTOR_SIZE = 1024


class SentenceModel(Protocol):
    max_seq_length: int

    def encode(self, sentences: Sequence[str], **kwargs: object) -> object: ...


class BgeM3Embedder:
    """Generate validated, normalized dense BGE-M3 embeddings in configured batches."""

    def __init__(
        self,
        settings: Settings,
        model_factory: Callable[..., SentenceModel] | None = None,
    ) -> None:
        self.settings = settings
        self._model_factory = model_factory
        self._model: SentenceModel | None = None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts or any(not text.strip() for text in texts):
            raise ProcessingError("embedding_failed", "Cannot embed an empty chunk")
        model = self._get_model()
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.settings.embedding_batch_size):
            batch = texts[start : start + self.settings.embedding_batch_size]
            try:
                encoded = model.encode(
                    batch,
                    batch_size=self.settings.embedding_batch_size,
                    normalize_embeddings=self.settings.embedding_normalize,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
            except Exception as error:
                raise ProcessingError(
                    "embedding_failed", "BGE-M3 embedding generation failed"
                ) from error
            vectors.extend([list(vector) for vector in encoded])
        if len(vectors) != len(texts):
            raise ProcessingError(
                "embedding_failed", "Embedding output count does not match chunks"
            )
        for vector in vectors:
            if len(vector) != VECTOR_SIZE:
                raise ProcessingError("embedding_failed", "Embedding vector dimension must be 1024")
            if not all(math.isfinite(float(value)) for value in vector):
                raise ProcessingError(
                    "embedding_failed", "Embedding vector contains non-finite values"
                )
        return vectors

    def warmup(self) -> None:
        """Load BGE-M3 eagerly and verify one real dense vector before queue consumption."""
        self.embed(["KnowledgeOS BGE-M3 startup readiness check."])

    def _get_model(self) -> SentenceModel:
        if self._model is None:
            factory = self._model_factory
            if factory is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError as error:  # Keeps unit tests lightweight and errors diagnosable.
                    raise ProcessingError(
                        "embedding_failed", "sentence-transformers is unavailable"
                    ) from error
                factory = SentenceTransformer
            try:
                self._model = factory(
                    self.settings.embedding_model_name,
                    device=self.settings.embedding_device,
                    cache_folder=self.settings.embedding_cache_dir,
                )
                self._model.max_seq_length = self.settings.embedding_max_sequence_length
            except ProcessingError:
                raise
            except Exception as error:
                raise ProcessingError(
                    "embedding_failed", "BGE-M3 model could not be loaded"
                ) from error
        return self._model
