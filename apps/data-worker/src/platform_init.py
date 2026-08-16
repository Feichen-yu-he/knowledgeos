"""One-shot platform readiness initialization for the Worker model and Qdrant collection."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from core.config import Settings, get_settings
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3Embedder
from indexing.qdrant_index import QdrantIndex
from processing.tokenization import warm_tokenization

logger = logging.getLogger(__name__)


async def run_platform_initialization(
    settings: Settings,
    *,
    embedder_factory: Callable[[Settings], BgeM3Embedder] = BgeM3Embedder,
    index_factory: Callable[[Settings], QdrantIndex] = QdrantIndex,
) -> None:
    """Validate only model and Qdrant readiness; never connect to Redis or PostgreSQL."""
    embedder = embedder_factory(settings)
    await asyncio.to_thread(embedder.warmup)
    warm_tokenization()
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
