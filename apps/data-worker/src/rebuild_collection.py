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
    CreateAlias,
    CreateAliasOperation,
    DeleteAlias,
    DeleteAliasOperation,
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


def build_switch_operations(alias_name: str, target_collection: str) -> list[object]:
    """Return the alias operations that point ``alias_name`` at ``target_collection``."""
    return [
        DeleteAliasOperation(delete_alias=DeleteAlias(alias_name=alias_name)),
        CreateAliasOperation(
            create_alias=CreateAlias(collection_name=target_collection, alias_name=alias_name)
        ),
    ]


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
    qdrant = client or QdrantClient(url=settings.qdrant_url)
    if new_collection_name != settings.qdrant_expected_physical_collection_name:
        raise ProcessingError(
            "rebuild_failed", "rebuild target does not match configured physical collection"
        )
    if qdrant.collection_exists(new_collection_name):
        raise ProcessingError("rebuild_failed", f"collection {new_collection_name} already exists")
    await asyncio.to_thread(
        qdrant.create_collection,
        collection_name=new_collection_name,
        vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
    )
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
            await asyncio.to_thread(
                qdrant.upsert, collection_name=new_collection_name, points=points, wait=True
            )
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


async def switch_alias(alias_name: str, target_collection: str, client: QdrantClient) -> None:
    """Atomically point ``alias_name`` at ``target_collection`` (also used for rollback)."""
    await asyncio.to_thread(
        client.update_collection_aliases,
        change_aliases_operations=build_switch_operations(alias_name, target_collection),
    )


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Rebuild index / switch alias")
    parser.add_argument("--rebuild", metavar="COLLECTION", help="Rebuild into a new collection")
    parser.add_argument("--switch-alias", metavar="ALIAS", help="Switch an alias")
    parser.add_argument("--to", metavar="COLLECTION", help="Target collection for --switch-alias")
    args = parser.parse_args()
    settings = get_settings()
    client = QdrantClient(url=settings.qdrant_url)
    if args.rebuild:
        result = asyncio.run(
            rebuild_collection(settings, new_collection_name=args.rebuild, client=client)
        )
        print(f"rebuild complete: documents={result['documents']} chunks={result['chunks']}")
    elif args.switch_alias:
        if not args.to:
            parser.error("--switch-alias requires --to")
        asyncio.run(switch_alias(args.switch_alias, args.to, client))
        print(f"alias {args.switch_alias} -> {args.to}")
    else:
        parser.error("specify --rebuild or --switch-alias")


if __name__ == "__main__":
    main()
