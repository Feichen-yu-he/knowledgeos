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
