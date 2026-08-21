"""Offline full index rebuild + alias switch for embedding-model upgrades (P1-5).

A model upgrade does not mutate the live collection in place.  Instead the whole
index is rebuilt into a new versioned collection, verified, and only then exposed
through an alias switch; the old collection is kept for rollback.  The rebuild
reuses the worker's own embedder and payload builder, never re-implementing them.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    PointStruct,
    VectorParams,
)
from sqlalchemy import select

from core.config import Settings, get_settings
from core.errors import ProcessingError
from core.logging import configure_logging
from embedding.bge_m3 import VECTOR_SIZE, BgeM3Embedder
from indexing.qdrant_index import build_payload
from indexing.qdrant_lifecycle import QdrantLifecycle
from repositories.database import ChunkRecord, DocumentRecord, DocumentStatus, make_repository

logger = logging.getLogger(__name__)


def _make_qdrant_client(settings: Settings) -> QdrantClient:
    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return QdrantClient(url=settings.qdrant_url, api_key=api_key)


async def rebuild_collection(
    settings: Settings,
    *,
    new_collection_name: str,
    embedder_factory: Callable[[Settings], BgeM3Embedder] = BgeM3Embedder,
    client: QdrantClient | None = None,
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
) -> dict[str, int]:
    """Rebuild every ready, current document's retrieval chunks into a new collection.

    Idempotent: refuses to overwrite an existing collection.  Parent chunks are
    excluded (``metadata_json.is_parent`` is not ``true``) because they are
    context-expansion units stored in PostgreSQL only, never vector-indexed.
    """
    if new_collection_name != settings.qdrant_expected_physical_collection_name:
        raise ProcessingError(
            "rebuild_failed", "rebuild target does not match configured physical collection"
        )
    qdrant = client or _make_qdrant_client(settings)
    try:
        collection_exists = await asyncio.to_thread(qdrant.collection_exists, new_collection_name)
    except Exception as error:
        raise ProcessingError(
            "rebuild_failed", "Qdrant rebuild target existence check failed"
        ) from error
    if collection_exists:
        raise ProcessingError("rebuild_failed", f"collection {new_collection_name} already exists")
    try:
        await asyncio.to_thread(
            qdrant.create_collection,
            collection_name=new_collection_name,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )
    except Exception as error:
        raise ProcessingError(
            "rebuild_failed", "Qdrant rebuild target collection creation failed"
        ) from error
    embedder = embedder_factory(settings)
    await asyncio.to_thread(embedder.warmup)
    repository, engine = repository_factory(settings.database_url)
    try:
        async with repository.session_factory() as session:
            documents = list(
                (
                    await session.scalars(
                        select(DocumentRecord).where(
                            DocumentRecord.status == DocumentStatus.READY,
                            DocumentRecord.is_current.is_(True),
                        )
                    )
                ).all()
            )
        total_chunks = 0
        for document in documents:
            async with repository.session_factory() as session:
                chunks = list(
                    (
                        await session.scalars(
                            select(ChunkRecord).where(
                                ChunkRecord.document_id == document.id,
                                ChunkRecord.metadata_json["is_parent"].astext.is_distinct_from(
                                    "true"
                                ),
                            )
                        )
                    ).all()
                )
            if not chunks:
                continue
            vectors = embedder.embed([chunk.content for chunk in chunks])
            points = [
                PointStruct(
                    id=str(chunk.id),
                    vector=vector,
                    payload=build_payload(
                        document=document,
                        chunk=chunk,
                        embedding_model_name=settings.embedding_model_name,
                        embedding_model_version=settings.embedding_model_version,
                    ),
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
            try:
                await asyncio.to_thread(
                    qdrant.upsert,
                    collection_name=new_collection_name,
                    points=points,
                    wait=True,
                )
            except Exception as error:
                raise ProcessingError(
                    "rebuild_failed", "Qdrant rebuild point upsert failed"
                ) from error
            total_chunks += len(chunks)
        lifecycle = QdrantLifecycle(settings, qdrant)
        stats = await lifecycle.validate_physical(
            new_collection_name,
            expected_version=settings.embedding_model_version,
            error_code="rebuild_failed",
        )
        if stats.total_points != total_chunks:
            raise ProcessingError(
                "rebuild_failed",
                f"count mismatch: expected {total_chunks}, got {stats.total_points}",
            )
        if stats.version_points != total_chunks:
            raise ProcessingError(
                "rebuild_failed",
                "Qdrant collection payload version count does not match rebuilt chunk count",
            )
        return {"documents": len(documents), "chunks": total_chunks}
    finally:
        await engine.dispose()


async def switch_alias(
    settings: Settings,
    *,
    target_collection: str,
    client: QdrantClient,
) -> None:
    """Guard and switch the configured Alias (also used for rollback)."""
    await QdrantLifecycle(settings, client).switch_alias(target_collection)


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Rebuild index / switch alias")
    parser.add_argument("--rebuild", metavar="COLLECTION", help="Rebuild into a new collection")
    parser.add_argument("--switch-alias", metavar="ALIAS", help="Switch an alias")
    parser.add_argument("--to", metavar="COLLECTION", help="Target collection for --switch-alias")
    args = parser.parse_args()
    settings = get_settings()
    if args.rebuild:
        if args.rebuild != settings.qdrant_expected_physical_collection_name:
            raise ProcessingError(
                "rebuild_failed",
                "rebuild target does not match configured physical collection",
            )
        client = _make_qdrant_client(settings)
        result = asyncio.run(
            rebuild_collection(settings, new_collection_name=args.rebuild, client=client)
        )
        print(f"rebuild complete: documents={result['documents']} chunks={result['chunks']}")
    elif args.switch_alias:
        if args.switch_alias != settings.qdrant_collection_name:
            parser.error("--switch-alias must equal configured Qdrant Alias")
        if not args.to:
            parser.error("--switch-alias requires --to")
        client = _make_qdrant_client(settings)
        asyncio.run(switch_alias(settings, target_collection=args.to, client=client))
        print(f"alias {settings.qdrant_collection_name} -> {args.to}")
    else:
        parser.error("specify --rebuild or --switch-alias")


if __name__ == "__main__":
    main()
