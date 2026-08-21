"""BGE cross-encoder reranking with explicit fail-closed error paths."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Protocol

from core.config import Settings
from core.errors import RetrievalError


class RerankerModel(Protocol):
    def predict(self, pairs: Sequence[tuple[str, str]], **kwargs: object) -> object: ...


class Reranker(Protocol):
    """Scores (query, passage) pairs; raises RetrievalError when unusable."""

    def rerank(self, query: str, passages: list[str]) -> list[float]: ...

    def warmup(self) -> None: ...


class BgeCrossEncoderReranker:
    """bge-reranker-v2-m3 cross-encoder; callers fail closed when it is unavailable."""

    def __init__(
        self,
        settings: Settings,
        model_factory: Callable[[], RerankerModel] | None = None,
    ) -> None:
        self.settings = settings
        self._model_factory = model_factory
        self._model: RerankerModel | None = None

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        try:
            scores = self._get_model().predict(
                [(query, passage) for passage in passages],
                batch_size=self.settings.reranker_batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        except RetrievalError:
            raise
        except Exception as error:
            raise RetrievalError("reranker_failed", "BGE reranker scoring failed") from error
        return [_safe_score(value) for value in scores]  # type: ignore[index]

    def warmup(self) -> None:
        """Load the configured model and score one safe startup pair."""
        self.rerank("KnowledgeOS BGE reranker startup readiness check.", ["启动就绪检查。"])

    def _get_model(self) -> RerankerModel:
        if self._model is None:
            if self._model_factory is not None:
                self._model = self._model_factory()
            else:
                try:
                    from sentence_transformers import CrossEncoder
                    from torch import nn
                except ImportError as error:
                    raise RetrievalError(
                        "reranker_failed", "sentence-transformers is unavailable"
                    ) from error
                try:
                    self._model = CrossEncoder(
                        self.settings.reranker_model_name,
                        device=self.settings.reranker_device,
                        trust_remote_code=True,
                        cache_folder=self.settings.embedding_cache_dir,
                        activation_fn=nn.Sigmoid(),
                        max_length=self.settings.reranker_max_length,
                    )
                except RetrievalError:
                    raise
                except Exception as error:
                    raise RetrievalError(
                        "reranker_failed", "BGE reranker model could not be loaded"
                    ) from error
        return self._model


def _safe_score(value: object) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.0
    return score if math.isfinite(score) else 0.0
