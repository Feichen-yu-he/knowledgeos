"""One-shot, idempotent backfill of ``document_chunks.search_text``.

Existing chunks predate the keyword-search column and therefore carry ``search_text``
NULL. This command walks every tenant and fills the column from the chunk ``content``
using the same :func:`processing.tokenization.normalize_search_text` the ingestion path
applies to new chunks. PostgreSQL derives ``search_vector`` from ``search_text`` with the
``simple`` config, so filling the text alone is sufficient; the GIN-indexed tsvector is
maintained by the database.

The command is safe to re-run: it only touches rows whose ``search_text`` is NULL (or, with
``--full``, recomputes every row from the current algorithm). Progress is per-tenant and
keyset-paginated on the primary key, so an interrupted run resumes without duplicating work.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import Settings, get_settings
from core.logging import configure_logging
from processing.tokenization import normalize_search_text
from repositories.database import ChunkRecord, make_repository

logger = logging.getLogger(__name__)

MIN_UUID = UUID(int=0)


async def _tenant_ids(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    full: bool,
    tenant_filter: list[UUID] | None,
) -> list[UUID]:
    statement = select(ChunkRecord.tenant_id).distinct()
    if not full:
        statement = statement.where(ChunkRecord.search_text.is_(None))
    if tenant_filter:
        statement = statement.where(ChunkRecord.tenant_id.in_(tenant_filter))
    async with session_factory() as session:
        return list((await session.scalars(statement)).all())


async def _backfill_tenant(
    session_factory: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    *,
    batch_size: int,
    full: bool,
    dry_run: bool,
) -> int:
    count = 0
    last_id = MIN_UUID
    while True:
        async with session_factory() as session:
            statement = select(ChunkRecord).where(
                ChunkRecord.tenant_id == tenant_id,
                ChunkRecord.id > last_id,
            )
            if not full:
                statement = statement.where(ChunkRecord.search_text.is_(None))
            chunks = list(
                (await session.scalars(statement.order_by(ChunkRecord.id).limit(batch_size))).all()
            )
            if not chunks:
                break
            for chunk in chunks:
                last_id = chunk.id
                count += 1
                if not dry_run:
                    chunk.search_text = normalize_search_text(chunk.content)
            if not dry_run:
                await session.commit()
    return count


async def run_backfill(
    settings: Settings,
    *,
    batch_size: int = 500,
    full: bool = False,
    dry_run: bool = False,
    tenant_filter: list[UUID] | None = None,
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
) -> dict[str, int]:
    """Fill ``search_text`` for every eligible chunk and return the work summary."""
    repository, engine = repository_factory(settings.database_url)
    try:
        tenant_ids = await _tenant_ids(
            repository.session_factory, full=full, tenant_filter=tenant_filter
        )
        total = 0
        for tenant_id in tenant_ids:
            count = await _backfill_tenant(
                repository.session_factory,
                tenant_id,
                batch_size=batch_size,
                full=full,
                dry_run=dry_run,
            )
            logger.info("backfill_tenant_complete tenant_id=%s chunks=%s", tenant_id, count)
            total += count
        return {"tenants": len(tenant_ids), "chunks": total}
    finally:
        await engine.dispose()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Backfill document_chunks.search_text")
    parser.add_argument("--batch-size", type=int, default=500, help="Rows per commit (default 500)")
    parser.add_argument(
        "--full",
        action="store_true",
        help="Recompute search_text for every chunk, not only NULL rows",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Count eligible chunks without writing"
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
            batch_size=args.batch_size,
            full=args.full,
            dry_run=args.dry_run,
            tenant_filter=tenant_filter,
        )
    )
    print(
        "backfill complete: "
        f"tenants={result['tenants']} chunks={result['chunks']} "
        f"dry_run={args.dry_run} full={args.full}"
    )


if __name__ == "__main__":
    main()
