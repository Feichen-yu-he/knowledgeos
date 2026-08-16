"""One-shot platform readiness initialization for the Worker model and Qdrant collection."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from core.config import Settings, get_settings
from core.errors import ProcessingError
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3Embedder
from indexing.qdrant_index import QdrantIndex
from processing.tokenization import warm_tokenization

logger = logging.getLogger(__name__)


class BgeRerankerPrewarmer:
    """Load the BGE reranker cross-encoder so model-init seeds the shared model cache.

    Rag-service loads the same model offline from ``embedding_cache_dir``; a successful
    prewarm here is what makes that offline load hit the cache instead of downloading.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def warmup(self) -> None:
        try:
            from sentence_transformers import CrossEncoder
            from torch import nn
        except ImportError as error:
            raise ProcessingError(
                "reranker_prewarm_failed", "sentence-transformers is unavailable"
            ) from error
        try:
            model = CrossEncoder(
                self.settings.reranker_model_name,
                device=self.settings.reranker_device,
                trust_remote_code=True,
                cache_folder=self.settings.embedding_cache_dir,
                activation_fn=nn.Sigmoid(),
                max_length=self.settings.reranker_max_length,
            )
            model.predict(
                [("KnowledgeOS BGE reranker startup readiness check.", "启动就绪检查。")],
                batch_size=1,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        except ProcessingError:
            raise
        except Exception as error:
            raise ProcessingError(
                "reranker_prewarm_failed", "BGE reranker model could not be prewarmed"
            ) from error


async def run_platform_initialization(
    settings: Settings,
    *,
    embedder_factory: Callable[[Settings], BgeM3Embedder] = BgeM3Embedder,
    reranker_factory: Callable[[Settings], BgeRerankerPrewarmer] = BgeRerankerPrewarmer,
    index_factory: Callable[[Settings], QdrantIndex] = QdrantIndex,
) -> None:
    """Validate only model and Qdrant readiness; never connect to Redis or PostgreSQL."""
    embedder = embedder_factory(settings)
    await asyncio.to_thread(embedder.warmup)
    warm_tokenization()
    reranker = reranker_factory(settings)
    await asyncio.to_thread(reranker.warmup)
    index = index_factory(settings)
    await index.ensure_collection()
    print("KNOWLEDGEOS_PLATFORM_INIT_OK")


def main() -> None:
    configure_logging()
    try:
        asyncio.run(run_platform_initialization(get_settings()))
    except Exception:
        logger.exception("platform_initialization_failed")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
