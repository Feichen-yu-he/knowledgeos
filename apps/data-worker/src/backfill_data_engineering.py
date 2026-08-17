"""One-shot, idempotent backfill of document ``quality_score`` + ``fingerprint``.

Migration 0007 added the columns but pre-existing documents still carry NULL.  This
command recomputes both values for READY + current documents by re-parsing the original
object with the exact functions the ingestion path uses, then updates only those two
document columns.  It never touches chunks, vectors, or Qdrant.

Idempotency: by default only documents with a NULL ``quality_score`` or ``fingerprint``
are processed, so re-running after a successful backfill is a no-op.  ``--force``
recomputes every READY + current document regardless.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import Settings, get_settings
from core.errors import ProcessingError
from core.logging import configure_logging
from parsers.document_parser import parse_document
from processing.quality import score_quality
from processing.simhash import compute_simhash, encode_fingerprint
from repositories.database import DocumentRecord, DocumentStatus, make_repository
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
    """Recompute ``quality_score`` and ``fingerprint`` for eligible documents.

    Returns ``{"documents": processed, "failed": failed}``; ``documents`` counts
    successfully updated documents (or counted candidates under ``--dry-run``).
    """
    repository, engine = repository_factory(settings.database_url)
    try:
        async with repository.session_factory() as session:
            statement = select(
                DocumentRecord.id,
                DocumentRecord.object_key,
                DocumentRecord.mime_type,
                DocumentRecord.original_filename,
            ).where(
                DocumentRecord.status == DocumentStatus.READY,
                DocumentRecord.is_current.is_(True),
            )
            if not force:
                statement = statement.where(
                    or_(
                        DocumentRecord.quality_score.is_(None),
                        DocumentRecord.fingerprint.is_(None),
                    )
                )
            if tenant_filter:
                statement = statement.where(DocumentRecord.tenant_id.in_(tenant_filter))
            targets = (await session.execute(statement)).all()
        if dry_run:
            return {"documents": len(targets), "failed": 0}

        storage = storage_factory(settings)
        processed = 0
        failed = 0
        for document_id, object_key, mime_type, filename in targets:
            try:
                content = await storage.download(object_key)
                parsed = parse_document(content=content, mime_type=mime_type, filename=filename)
                fingerprint = encode_fingerprint(
                    compute_simhash("\n".join(segment.text for segment in parsed.segments))
                )
                quality = score_quality(parsed)
                await _update_document(
                    repository.session_factory, document_id, fingerprint, quality
                )
                processed += 1
            except ProcessingError as error:
                logger.warning(
                    "backfill_document_failed document_id=%s code=%s",
                    document_id,
                    error.code,
                )
                failed += 1
        return {"documents": processed, "failed": failed}
    finally:
        await engine.dispose()


async def _update_document(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: UUID,
    fingerprint: str,
    quality: float,
) -> None:
    async with session_factory() as session:
        await session.execute(
            update(DocumentRecord)
            .where(DocumentRecord.id == document_id)
            .values(quality_score=quality, fingerprint=fingerprint)
        )
        await session.commit()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Backfill document quality_score + fingerprint")
    parser.add_argument(
        "--dry-run", action="store_true", help="Count eligible documents without writing"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Recompute every READY+current document, not only NULL rows",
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
        "backfill complete: "
        f"documents={result['documents']} failed={result['failed']} "
        f"dry_run={args.dry_run} force={args.force}"
    )


if __name__ == "__main__":
    main()
