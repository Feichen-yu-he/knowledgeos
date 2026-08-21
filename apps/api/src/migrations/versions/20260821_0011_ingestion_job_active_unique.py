"""Prevent more than one active ingestion job per document.

Revision ID: 20260821_0011
Revises: 20260821_0010
Create Date: 2026-08-21 00:00:01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260821_0011"
down_revision: str | Sequence[str] | None = "20260821_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _invalid_active_job_index_exists() -> bool:
    if op.get_context().as_sql:
        return False
    result = op.get_bind().execute(
        sa.text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_catalog.pg_class AS index_relation
                JOIN pg_catalog.pg_namespace AS index_namespace
                  ON index_namespace.oid = index_relation.relnamespace
                JOIN pg_catalog.pg_index AS index_metadata
                  ON index_metadata.indexrelid = index_relation.oid
                JOIN pg_catalog.pg_class AS indexed_table
                  ON indexed_table.oid = index_metadata.indrelid
                JOIN pg_catalog.pg_namespace AS table_namespace
                  ON table_namespace.oid = indexed_table.relnamespace
                WHERE index_namespace.nspname = current_schema()
                  AND table_namespace.nspname = current_schema()
                  AND index_relation.relname = 'uq_ingestion_jobs_active_document'
                  AND indexed_table.relname = 'ingestion_jobs'
                  AND NOT index_metadata.indisvalid
            )
            """
        )
    )
    return bool(result.scalar_one())


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1
                    FROM ingestion_jobs
                    WHERE status IN (
                        'queued'::ingestion_job_status,
                        'running'::ingestion_job_status
                    )
                    GROUP BY tenant_id, document_id
                    HAVING COUNT(*) > 1
                ) THEN
                    RAISE EXCEPTION USING
                        MESSAGE = 'Cannot create uq_ingestion_jobs_active_document: '
                            'duplicate active ingestion jobs exist.',
                        HINT = 'Resolve queued/running duplicates for each '
                            '(tenant_id, document_id) pair before retrying; this migration '
                            'does not modify or delete jobs.';
                END IF;
            END
            $$;
            """
        )
    )

    if _invalid_active_job_index_exists():
        with op.get_context().autocommit_block():
            op.execute(
                sa.text(
                    """
                    DROP INDEX CONCURRENTLY IF EXISTS uq_ingestion_jobs_active_document;
                    """
                )
            )

    with op.get_context().autocommit_block():
        op.execute(
            sa.text(
                """
                CREATE UNIQUE INDEX CONCURRENTLY uq_ingestion_jobs_active_document
                ON ingestion_jobs (tenant_id, document_id)
                WHERE status IN (
                    'queued'::ingestion_job_status,
                    'running'::ingestion_job_status
                );
                """
            )
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            sa.text(
                """
                DROP INDEX CONCURRENTLY IF EXISTS uq_ingestion_jobs_active_document;
                """
            )
        )
