"""One-shot Git repository import orchestration (E10).

Pulls text/markdown files from a repository via :class:`connectors.git.GitConnector`
and feeds each into the existing ingestion pipeline (quality → fingerprint → chunk →
embed → index → persist), reusing the worker's own functions rather than re-implementing
them.  Git documents have no object key, so a synthetic ``git://<repo>/<path>`` key is
stored in ``documents.object_key`` and the source path is recorded in each chunk's
``metadata_json.source_object_id``.

Idempotency comes from the existing SimHash fingerprint: importing the same repo again
skips documents whose fingerprint already matches a ready document in the same scope.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from connectors.git import GitConnector
from core.config import Settings, get_settings
from core.errors import FinalizationError, ProcessingError
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3Embedder
from indexing.qdrant_index import QdrantIndex
from processing.chunking import CHUNKER_VERSION, clean_and_chunk
from processing.quality import score_quality
from processing.simhash import compute_simhash, encode_fingerprint
from repositories.database import (
    ChunkRecord,
    DocumentRecord,
    DocumentStatus,
    Repository,
    SourceType,
    make_repository,
)

logger = logging.getLogger(__name__)

MIN_UUID = UUID(int=0)


async def import_git_repo(
    settings: Settings,
    *,
    repo_url: str,
    branch: str,
    tenant_id: UUID,
    knowledge_base_id: UUID,
    created_by_user_id: UUID | None = None,
    embedder_factory: Callable[[Settings], BgeM3Embedder] = BgeM3Embedder,
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
    index_factory: Callable[[Settings], QdrantIndex] = QdrantIndex,
) -> dict[str, int]:
    """Import a Git repo's text files and return ``{imported, skipped}``."""
    repository, engine = repository_factory(settings.database_url)
    try:
        embedder = embedder_factory(settings)
        await asyncio.to_thread(embedder.warmup)
        index = index_factory(settings)
        await index.ensure_collection()
        if created_by_user_id is None:
            created_by_user_id = await _first_user_in_tenant(repository, tenant_id)
        parsed_documents = await GitConnector(repo_url, branch).fetch()

        imported = 0
        skipped = 0
        for parsed in parsed_documents:
            full_text = "\n".join(segment.text for segment in parsed.segments)
            fingerprint = encode_fingerprint(compute_simhash(full_text))
            duplicates = await repository.find_near_duplicates(
                tenant_id=tenant_id,
                knowledge_base_id=knowledge_base_id,
                exclude_document_id=MIN_UUID,
                exclude_document_family_id=MIN_UUID,
                fingerprint=fingerprint,
                threshold=settings.dedup_threshold,
            )
            if duplicates:
                skipped += 1
                continue
            quality = score_quality(parsed)
            chunks = clean_and_chunk(
                parsed,
                target_size=settings.chunk_target_size,
                overlap=settings.chunk_overlap,
            )
            await _import_one(
                repository,
                index,
                embedder,
                tenant_id=tenant_id,
                knowledge_base_id=knowledge_base_id,
                created_by_user_id=created_by_user_id,
                repo_url=repo_url,
                parsed=parsed,
                chunks=chunks,
                fingerprint=fingerprint,
                quality=quality,
                full_text=full_text,
            )
            imported += 1
        return {"imported": imported, "skipped": skipped}
    finally:
        await engine.dispose()


async def _first_user_in_tenant(repository: Repository, tenant_id: UUID) -> UUID:
    async with repository.session_factory() as session:
        result = await session.execute(
            text("SELECT id FROM users WHERE tenant_id = :tenant_id LIMIT 1"),
            {"tenant_id": tenant_id},
        )
        row = result.first()
    if row is None:
        raise ProcessingError("import_failed", "no user found in the target tenant")
    return row[0]


async def _import_one(
    repository: Repository,
    index: QdrantIndex,
    embedder: BgeM3Embedder,
    *,
    tenant_id: UUID,
    knowledge_base_id: UUID,
    created_by_user_id: UUID,
    repo_url: str,
    parsed: object,
    chunks: list[object],
    fingerprint: str,
    quality: float,
    full_text: str,
) -> None:
    document_id = uuid4()
    source_object_id = parsed.source_object_id or "git-import"
    object_key = f"git://{repo_url}/{source_object_id}"
    checksum = hashlib.sha256(full_text.encode()).hexdigest()
    mime_type = "text/markdown" if source_object_id.endswith((".md", ".markdown")) else "text/plain"

    id_by_ordinal = {chunk.ordinal: uuid4() for chunk in chunks}
    records = [
        ChunkRecord(
            id=id_by_ordinal[chunk.ordinal],
            tenant_id=tenant_id,
            document_id=document_id,
            ordinal=chunk.ordinal,
            content=chunk.content,
            content_hash=chunk.content_hash,
            search_text=chunk.search_text,
            parent_chunk_id=(
                id_by_ordinal[chunk.parent_ordinal] if chunk.parent_ordinal is not None else None
            ),
            title=chunk.title,
            section_path=chunk.section_path or None,
            page_number=chunk.page_number,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            metadata_json={
                "parser_version": "connector",
                "chunker_version": CHUNKER_VERSION,
                "source_type": "connector",
                "source_object_id": source_object_id,
                "embedding_model": embedder.settings.embedding_model_name,
                "embedding_model_version": embedder.settings.embedding_model_version,
            },
        )
        for chunk in chunks
    ]
    retrieval_records = [
        record for record, chunk in zip(records, chunks, strict=True) if not chunk.is_parent
    ]
    vectors = embedder.embed([record.content for record in retrieval_records])
    document = DocumentRecord(
        id=document_id,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_family_id=uuid4(),
        version=1,
        is_current=True,
        status=DocumentStatus.READY,
        original_filename=source_object_id,
        object_key=object_key,
        mime_type=mime_type,
        source_type=SourceType.CONNECTOR,
        checksum=checksum,
        file_size_bytes=len(full_text.encode()),
        created_by_user_id=created_by_user_id,
        security_level=1,
        quality_score=quality,
        fingerprint=fingerprint,
    )
    point_ids = [record.id for record in retrieval_records]
    try:
        await index.replace_document(document=document, chunks=retrieval_records, vectors=vectors)
    except ProcessingError:
        await index.delete_point_ids(point_ids)
        raise
    try:
        async with repository.session_factory.begin() as session:
            session.add(document)
            await session.flush()  # document row must exist before chunk FKs reference it
            session.add_all(records)
    except Exception as error:
        await index.delete_point_ids(point_ids)
        raise FinalizationError(
            "PostgreSQL import finalization failed after vector indexing"
        ) from error


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Import a Git repository's text files")
    parser.add_argument("--repo-url", required=True)
    parser.add_argument("--branch", default="main")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--knowledge-base-id", required=True)
    parser.add_argument(
        "--created-by-user-id", help="Creator user id; defaults to the first user in the tenant"
    )
    args = parser.parse_args()
    result = asyncio.run(
        import_git_repo(
            get_settings(),
            repo_url=args.repo_url,
            branch=args.branch,
            tenant_id=UUID(args.tenant_id),
            knowledge_base_id=UUID(args.knowledge_base_id),
            created_by_user_id=UUID(args.created_by_user_id) if args.created_by_user_id else None,
        )
    )
    print(f"import complete: imported={result['imported']} skipped={result['skipped']}")


if __name__ == "__main__":
    main()
