"""Versioned Qdrant collection lifecycle, payloads, and point operations."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from core.config import Settings
from core.errors import ProcessingError
from embedding.bge_m3 import VECTOR_SIZE
from parsers.document_parser import PARSER_VERSION
from processing.chunking import CHUNKER_VERSION
from repositories.database import ChunkRecord, DocumentRecord


class QdrantIndex:
    """All Qdrant state is reconstructible from PostgreSQL chunks and document metadata."""

    def __init__(self, settings: Settings, client: QdrantClient | None = None) -> None:
        self.settings = settings
        self.collection = settings.qdrant_collection_name
        api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        self.client = client or QdrantClient(url=settings.qdrant_url, api_key=api_key)

    async def ensure_collection(self) -> None:
        try:
            physical = await asyncio.to_thread(self._resolve_physical_name)
            exists = await asyncio.to_thread(self.client.collection_exists, physical)
            if not exists:
                if physical != self.collection:
                    # An alias points at a missing physical collection; never create a
                    # physical collection under the alias name by accident.
                    raise ProcessingError(
                        "indexing_failed",
                        f"alias {self.collection} points to missing collection {physical}",
                    )
                await asyncio.to_thread(
                    self.client.create_collection,
                    collection_name=physical,
                    vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
                )
                return
            info = await asyncio.to_thread(self.client.get_collection, physical)
            params = info.config.params.vectors
            if not isinstance(params, VectorParams):
                raise ProcessingError(
                    "indexing_failed", "Qdrant collection must use one dense vector"
                )
            if params.size != VECTOR_SIZE or params.distance != Distance.COSINE:
                raise ProcessingError(
                    "indexing_failed",
                    "Qdrant collection vector configuration must be 1024-dimensional cosine",
                )
        except ProcessingError:
            raise
        except Exception as error:
            raise ProcessingError(
                "indexing_failed", "Qdrant collection could not be initialized"
            ) from error

    def _resolve_physical_name(self) -> str:
        """Return the physical collection name behind ``self.collection``.

        If ``self.collection`` is an alias, follow it to its physical collection;
        otherwise treat it as a physical name.  This prevents ``ensure_collection``
        from creating a physical collection named after an alias.
        """
        try:
            response = self.client.get_aliases()
        except Exception:
            return self.collection
        for alias in response.aliases:
            if alias.alias_name == self.collection:
                return alias.collection_name
        return self.collection

    async def replace_document(
        self,
        *,
        document: DocumentRecord,
        chunks: list[ChunkRecord],
        vectors: list[list[float]],
    ) -> list[UUID]:
        if len(chunks) != len(vectors):
            raise ProcessingError("indexing_failed", "Qdrant point count does not match embeddings")
        await self.delete_points_by_document(document_id=document.id, tenant_id=document.tenant_id)
        point_ids = [chunk.id for chunk in chunks]
        try:
            for batch_start in range(0, len(chunks), self.settings.qdrant_upsert_batch_size):
                batch_chunks = chunks[
                    batch_start : batch_start + self.settings.qdrant_upsert_batch_size
                ]
                batch_vectors = vectors[
                    batch_start : batch_start + self.settings.qdrant_upsert_batch_size
                ]
                points = [
                    PointStruct(
                        id=str(chunk.id),
                        vector=vector,
                        payload=build_payload(document=document, chunk=chunk),
                    )
                    for chunk, vector in zip(batch_chunks, batch_vectors, strict=True)
                ]
                await asyncio.to_thread(
                    self.client.upsert,
                    collection_name=self.collection,
                    points=points,
                    wait=True,
                )
            await self._verify_points(point_ids)
        except ProcessingError:
            raise
        except Exception as error:
            raise ProcessingError(
                "indexing_failed", "Qdrant point upsert or verification failed"
            ) from error
        return point_ids

    async def _verify_points(self, point_ids: Iterable[UUID]) -> None:
        ids = list(point_ids)
        try:
            points = await asyncio.to_thread(
                self.client.retrieve,
                collection_name=self.collection,
                ids=[str(point_id) for point_id in ids],
                with_payload=False,
                with_vectors=False,
            )
        except Exception as error:
            raise ProcessingError("indexing_failed", "Qdrant point verification failed") from error
        if {str(point.id) for point in points} != {str(point_id) for point_id in ids}:
            raise ProcessingError("indexing_failed", "Qdrant did not persist every expected point")

    async def delete_points_by_document(self, *, document_id: UUID, tenant_id: UUID) -> None:
        try:
            await asyncio.to_thread(
                self.client.delete,
                collection_name=self.collection,
                points_selector=Filter(
                    must=[
                        FieldCondition(key="tenant_id", match=MatchValue(value=str(tenant_id))),
                        FieldCondition(key="document_id", match=MatchValue(value=str(document_id))),
                    ]
                ),
                wait=True,
            )
        except Exception as error:
            raise ProcessingError(
                "indexing_failed", "Qdrant document-point deletion failed"
            ) from error

    async def delete_point_ids(self, point_ids: Iterable[UUID]) -> None:
        ids = list(point_ids)
        if not ids:
            return
        try:
            await asyncio.to_thread(
                self.client.delete,
                collection_name=self.collection,
                points_selector=[str(point_id) for point_id in ids],
                wait=True,
            )
        except Exception:
            # Best-effort compensation; the original persistence error remains authoritative.
            return


def build_payload(*, document: DocumentRecord, chunk: ChunkRecord) -> dict[str, Any]:
    """Build flat, filter-first, credential-free Qdrant metadata from authoritative records."""
    metadata = chunk.metadata_json
    return {
        "tenant_id": str(document.tenant_id),
        "knowledge_base_id": str(document.knowledge_base_id),
        "document_id": str(document.id),
        "chunk_id": str(chunk.id),
        "document_version": document.version,
        "document_status": "ready",
        "security_level": document.security_level,
        "source_type": document.source_type.value,
        "mime_type": document.mime_type,
        "ordinal": chunk.ordinal,
        "title": chunk.title,
        "section_path": chunk.section_path or [],
        "page_number": chunk.page_number,
        "content_hash": chunk.content_hash,
        "content": chunk.content,
        "embedding_model": document_embedding_name(metadata),
        "embedding_model_version": document_embedding_version(metadata),
        "parser_version": metadata.get("parser_version", PARSER_VERSION),
        "chunker_version": metadata.get("chunker_version", CHUNKER_VERSION),
        "indexed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


def document_embedding_name(metadata: dict[str, object]) -> str:
    return str(metadata["embedding_model"])


def document_embedding_version(metadata: dict[str, object]) -> str:
    return str(metadata["embedding_model_version"])
