"""Lazy BGE-M3 query embedding with explicit dense-vector validation."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Protocol

from core.config import Settings
from core.errors import RetrievalError

VECTOR_SIZE = 1024


class SentenceModel(Protocol):
    max_seq_length: int

    def encode(self, sentences: Sequence[str], **kwargs: object) -> object: ...


class BgeM3QueryEmbedder:
    """Produce one normalized dense query vector; no document embedding happens here."""

    def __init__(
        self, settings: Settings, model_factory: Callable[..., SentenceModel] | None = None
    ) -> None:
        self.settings = settings
        self._model_factory = model_factory
        self._model: SentenceModel | None = None

    def embed_query(self, query: str) -> list[float]:
        if not query.strip():
            raise RetrievalError("embedding_failed", "Cannot embed an empty query")
        try:
            encoded = self._get_model().encode(
                [query],
                normalize_embeddings=self.settings.embedding_normalize,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
            vector = list(encoded[0])  # type: ignore[index]
        except RetrievalError:
            raise
        except Exception as error:
            raise RetrievalError("embedding_failed", "BGE-M3 query embedding failed") from error
        if len(vector) != VECTOR_SIZE:
            raise RetrievalError(
                "embedding_failed", "Query embedding vector dimension must be 1024"
            )
        if not all(math.isfinite(float(value)) for value in vector):
            raise RetrievalError("embedding_failed", "Query embedding contains non-finite values")
        return [float(value) for value in vector]

    def warmup(self) -> None:
        """Load the configured model and validate a safe fixed startup embedding."""
        self.embed_query("KnowledgeOS BGE-M3 startup readiness check.")

    def _get_model(self) -> SentenceModel:
        if self._model is None:
            factory = self._model_factory
            if factory is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError as error:
                    raise RetrievalError(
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
            except RetrievalError:
                raise
            except Exception as error:
                raise RetrievalError(
                    "embedding_failed", "BGE-M3 model could not be loaded"
                ) from error
        return self._model
