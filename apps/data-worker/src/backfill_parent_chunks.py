"""One-shot, idempotent backfill of parent chunks for pre-existing flat chunks.

Migration 0007 introduced Parent-Child chunking, but documents ingested before it carry
flat chunks (``parent_chunk_id`` NULL) with no parent to expand into.  This command
re-parses each eligible document, re-chunks it with the current Parent-Child logic, and
aligns the existing flat chunks by ``content_hash`` to the newly produced child chunks,
inserting a parent chunk where a child has one.  Existing ``chunk_id`` values and the
citation reference chain are never touched; parent chunks are written to PostgreSQL only
and never enter Qdrant (no re-embedding, no vector work).

Alignment uses exact ``content_hash`` matching: the ``_split_segment``/``_clean_segment``
logic is unchanged from the flat-chunk era, so re-chunking with the same target/overlap
reproduces the existing child contents verbatim.  Chunks whose hash does not match (e.g.
cut under a different historical target size) are left self-contained.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import Settings, get_settings
from core.errors import ProcessingError
from core.logging import configure_logging
from parsers.document_parser import PARSER_VERSION, parse_document
from processing.chunking import CHUNKER_VERSION, Chunk, clean_and_chunk
from repositories.database import ChunkRecord, DocumentRecord, DocumentStatus, make_repository
from storage.object_storage import ObjectStorage

logger = logging.getLogger(__name__)


async def run_backfill(
    settings: Settings,
    *,
    dry_run: bool = False,
    force: bool = False,
    tenant_filter: list[UUID] | None = None,
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
    storage_factory: Callable[[Settings], ObjectStorage] = ObjectStorage,
) -> dict[str, int]:
    """Attach parent chunks to eligible flat chunks and return a work summary."""
    repository, engine = repository_factory(settings.database_url)
    try:
        async with repository.session_factory() as session:
            doc_statement = select(
                DocumentRecord.id,
                DocumentRecord.tenant_id,
                DocumentRecord.object_key,
                DocumentRecord.mime_type,
                DocumentRecord.original_filename,
            ).where(
                DocumentRecord.status == DocumentStatus.READY,
                DocumentRecord.is_current.is_(True),
            )
            if not force:
                doc_statement = doc_statement.where(
                    ~exists().where(
                        ChunkRecord.document_id == DocumentRecord.id,
                        ChunkRecord.parent_chunk_id.is_not(None),
                    )
                )
            if tenant_filter:
                doc_statement = doc_statement.where(DocumentRecord.tenant_id.in_(tenant_filter))
            documents = (await session.execute(doc_statement)).all()

        storage = storage_factory(settings)
        chunks_seen = 0
        aligned = 0
        parents_created = 0
        failed = 0
        for document_id, tenant_id, object_key, mime_type, filename in documents:
            try:
                content = await storage.download(object_key)
                parsed = parse_document(content=content, mime_type=mime_type, filename=filename)
                new_chunks = clean_and_chunk(
                    parsed,
                    target_size=settings.chunk_target_size,
                    overlap=settings.chunk_overlap,
                )
                async with repository.session_factory() as session:
                    existing = list(
                        (
                            await session.scalars(
                                select(ChunkRecord)
                                .where(ChunkRecord.document_id == document_id)
                                .order_by(ChunkRecord.ordinal)
                            )
                        ).all()
                    )
                result = await _backfill_document(
                    repository.session_factory,
                    document_id=document_id,
                    tenant_id=tenant_id,
                    new_chunks=new_chunks,
                    existing=existing,
                    dry_run=dry_run,
                )
                chunks_seen += result["chunks_seen"]
                aligned += result["aligned"]
                parents_created += result["parents_created"]
                failed += result["failed"]
            except ProcessingError as error:
                logger.warning(
                    "parent_backfill_document_failed document_id=%s code=%s",
                    document_id,
                    error.code,
                )
                failed += 1
        return {
            "documents": len(documents),
            "chunks_seen": chunks_seen,
            "aligned": aligned,
            "parents_created": parents_created,
            "failed": failed,
        }
    finally:
        await engine.dispose()


async def _backfill_document(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    document_id: UUID,
    tenant_id: UUID,
    new_chunks: list[Chunk],
    existing: list[ChunkRecord],
    dry_run: bool,
) -> dict[str, int]:
    new_parents = [chunk for chunk in new_chunks if chunk.is_parent]
    new_parent_by_ordinal = {chunk.ordinal: chunk for chunk in new_parents}
    new_non_parent_by_hash = {
        chunk.content_hash: chunk for chunk in new_chunks if not chunk.is_parent
    }
    parent_hash_set = {chunk.content_hash for chunk in new_parents}

    # Reuse an already-inserted parent chunk (idempotent under --force).
    parent_id_by_hash: dict[str, UUID] = {
        record.content_hash: record.id
        for record in existing
        if record.content_hash in parent_hash_set
    }
    next_ordinal = max((record.ordinal for record in existing), default=-1) + 1

    aligned = 0
    parents_created = 0
    failed = 0
    for record in existing:
        if record.parent_chunk_id is not None or record.content_hash in parent_hash_set:
            continue  # already parented, or an existing parent chunk
        matched = new_non_parent_by_hash.get(record.content_hash)
        if matched is None:
            failed += 1  # alignment miss; leave self-contained
            continue
        if matched.parent_ordinal is None:
            continue  # self-contained chunk needs no parent
        aligned += 1
        parent = new_parent_by_ordinal[matched.parent_ordinal]
        parent_id = parent_id_by_hash.get(parent.content_hash)
        if parent_id is None:
            parent_id = uuid4()
            parents_created += 1
            if not dry_run:
                await _insert_parent(
                    session_factory,
                    parent=parent,
                    document_id=document_id,
                    tenant_id=tenant_id,
                    ordinal=next_ordinal,
                    parent_id=parent_id,
                )
            parent_id_by_hash[parent.content_hash] = parent_id
            next_ordinal += 1
        if not dry_run:
            await _set_parent(session_factory, record.id, parent_id)
    return {
        "chunks_seen": len(existing),
        "aligned": aligned,
        "parents_created": parents_created,
        "failed": failed,
    }


async def _insert_parent(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    parent: Chunk,
    document_id: UUID,
    tenant_id: UUID,
    ordinal: int,
    parent_id: UUID,
) -> None:
    async with session_factory() as session:
        session.add(
            ChunkRecord(
                id=parent_id,
                tenant_id=tenant_id,
                document_id=document_id,
                ordinal=ordinal,
                content=parent.content,
                content_hash=parent.content_hash,
                search_text=None,  # parent chunks must not be keyword-matched
                parent_chunk_id=None,
                title=parent.title,
                section_path=parent.section_path or None,
                page_number=parent.page_number,
                char_start=parent.char_start,
                char_end=parent.char_end,
                metadata_json={
                    "is_parent": True,
                    "parser_version": PARSER_VERSION,
                    "chunker_version": CHUNKER_VERSION,
                },
            )
        )
        await session.commit()


async def _set_parent(
    session_factory: async_sessionmaker[AsyncSession], chunk_id: UUID, parent_id: UUID
) -> None:
    async with session_factory() as session:
        await session.execute(
            update(ChunkRecord).where(ChunkRecord.id == chunk_id).values(parent_chunk_id=parent_id)
        )
        await session.commit()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Backfill parent chunks for flat documents")
    parser.add_argument(
        "--dry-run", action="store_true", help="Count eligible chunks/parents without writing"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Recompute parents even for documents that already have them",
    )
    parser.add_argument(
        "--tenant-id",
        dest="tenant_ids",
        action="append",
        default=None,
        help="Restrict to a tenant id (repeatable); defaults to all tenants",
    )
    args = parser.parse_args()
    tenant_filter = [UUID(value) for value in args.tenant_ids] if args.tenant_ids else None
    result = asyncio.run(
        run_backfill(
            get_settings(),
            dry_run=args.dry_run,
            force=args.force,
            tenant_filter=tenant_filter,
        )
    )
    print(
        "parent backfill complete: "
        f"documents={result['documents']} chunks_seen={result['chunks_seen']} "
        f"aligned={result['aligned']} parents_created={result['parents_created']} "
        f"failed={result['failed']} dry_run={args.dry_run} force={args.force}"
    )


if __name__ == "__main__":
    main()
