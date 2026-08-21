# ruff: noqa: E501

"""Add the durable ingestion-job outbox and recover queued jobs.

Revision ID: 20260821_0010
Revises: 20260817_0009
Create Date: 2026-08-21 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260821_0010"
down_revision: str | Sequence[str] | None = "20260817_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ingestion_job_outbox",
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "failure_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("lease_owner", sa.String(length=255), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_stream_id", sa.String(length=64), nullable=True),
        sa.Column("last_error", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_ingestion_outbox_attempt_nonnegative",
        ),
        sa.CheckConstraint(
            "failure_count >= 0",
            name="ck_ingestion_outbox_failure_nonnegative",
        ),
        sa.CheckConstraint(
            "failure_count <= attempt_count",
            name="ck_ingestion_outbox_failure_within_attempts",
        ),
        sa.CheckConstraint(
            "(lease_owner IS NULL) = (lease_expires_at IS NULL)",
            name="ck_ingestion_outbox_lease_consistency",
        ),
        sa.CheckConstraint(
            "(first_published_at IS NULL AND last_published_at IS NULL) "
            "OR (first_published_at IS NOT NULL AND last_published_at >= first_published_at)",
            name="ck_ingestion_outbox_publish_timestamps",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["ingestion_jobs.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index(
        "ix_ingestion_job_outbox_tenant_id",
        "ingestion_job_outbox",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_job_outbox_due",
        "ingestion_job_outbox",
        ["next_attempt_at", "created_at"],
        unique=False,
        postgresql_where=sa.text("completed_at IS NULL"),
    )
    op.create_index(
        "ix_ingestion_job_outbox_tenant_created",
        "ingestion_job_outbox",
        ["tenant_id", "created_at"],
        unique=False,
    )

    op.execute(
        sa.text(
            """
            INSERT INTO ingestion_job_outbox (
                job_id,
                tenant_id,
                payload,
                next_attempt_at,
                created_at
            )
            SELECT
                j.id,
                j.tenant_id,
                jsonb_build_object(
                    'event_version', '2',
                    'event_type', 'ingestion_job.queued',
                    'job_id', j.id::text,
                    'tenant_id', j.tenant_id::text,
                    'document_id', j.document_id::text,
                    'job_type', j.job_type::text,
                    'security_level', d.security_level::text,
                    'occurred_at', to_char(
                        j.created_at AT TIME ZONE 'UTC',
                        'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'
                    ),
                    'trace_id', 'ingestion-outbox-recovery:' || j.id::text
                ),
                j.created_at,
                j.created_at
            FROM ingestion_jobs AS j
            JOIN documents AS d
              ON d.id = j.document_id
             AND d.tenant_id = j.tenant_id
            LEFT JOIN ingestion_job_outbox AS existing_outbox
              ON existing_outbox.job_id = j.id
            WHERE j.status = 'queued'
              AND existing_outbox.job_id IS NULL
            ON CONFLICT (job_id) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_ingestion_job_outbox_tenant_created", table_name="ingestion_job_outbox")
    op.drop_index("ix_ingestion_job_outbox_due", table_name="ingestion_job_outbox")
    op.drop_index("ix_ingestion_job_outbox_tenant_id", table_name="ingestion_job_outbox")
    op.drop_table("ingestion_job_outbox")
