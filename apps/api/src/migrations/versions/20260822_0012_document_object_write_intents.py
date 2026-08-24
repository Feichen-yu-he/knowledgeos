"""Persist durable document object-write intents.

Revision ID: 20260822_0012
Revises: 20260821_0011
Create Date: 2026-08-22 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260822_0012"
down_revision: str | Sequence[str] | None = "20260821_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OBJECT_WRITE_STATE_ENUM = postgresql.ENUM(
    "reserved",
    "object_verified",
    "referenced",
    "cleanup_pending",
    "cleaned",
    "manual_review",
    name="document_object_write_state",
    create_type=False,
)

_UNRESOLVED_STATES_SQL = """state IN (
    'reserved'::document_object_write_state,
    'object_verified'::document_object_write_state,
    'cleanup_pending'::document_object_write_state,
    'manual_review'::document_object_write_state
)"""
_RECONCILABLE_STATES_SQL = """state IN (
    'reserved'::document_object_write_state,
    'object_verified'::document_object_write_state,
    'cleanup_pending'::document_object_write_state
)"""


def upgrade() -> None:
    OBJECT_WRITE_STATE_ENUM.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "document_object_write_intents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("ingestion_job_id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_base_id", sa.UUID(), nullable=False),
        sa.Column("document_family_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_document_id", sa.UUID(), nullable=True),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("expected_checksum", sa.String(length=128), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("mime_type", sa.String(length=255), nullable=False),
        sa.Column(
            "state",
            OBJECT_WRITE_STATE_ENUM,
            server_default=sa.text("'reserved'"),
            nullable=False,
        ),
        sa.Column("trace_id", sa.String(length=255), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("lease_owner", sa.String(length=255), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=1000), nullable=True),
        sa.Column("object_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("referenced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleanup_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", name="uq_document_object_write_document_id"),
        sa.UniqueConstraint("ingestion_job_id", name="uq_document_object_write_ingestion_job_id"),
        sa.UniqueConstraint("object_key", name="uq_document_object_write_object_key"),
        sa.UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_family_id",
            "version",
            name="uq_document_object_write_tenant_kb_family_version",
        ),
        sa.CheckConstraint("version >= 1", name="ck_document_object_write_version_positive"),
        sa.CheckConstraint(
            "file_size_bytes >= 0", name="ck_document_object_write_file_size_nonnegative"
        ),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_document_object_write_attempt_nonnegative"
        ),
        sa.CheckConstraint(
            "failure_count >= 0", name="ck_document_object_write_failure_nonnegative"
        ),
        sa.CheckConstraint(
            "failure_count <= attempt_count",
            name="ck_document_object_write_failure_within_attempts",
        ),
        sa.CheckConstraint(
            "(lease_owner IS NULL) = (lease_expires_at IS NULL)",
            name="ck_document_object_write_lease_consistency",
        ),
        sa.CheckConstraint(
            "(state = 'referenced' AND referenced_at IS NOT NULL AND completed_at IS NOT NULL) "
            "OR ((state = 'cleaned' OR state = 'manual_review') "
            "AND referenced_at IS NULL AND completed_at IS NOT NULL) "
            "OR (state IN ('reserved', 'object_verified', 'cleanup_pending') "
            "AND referenced_at IS NULL AND completed_at IS NULL)",
            name="ck_document_object_write_terminal_timestamps",
        ),
    )
    op.create_index(
        "uq_document_object_write_unresolved_family",
        "document_object_write_intents",
        ["tenant_id", "knowledge_base_id", "document_family_id"],
        unique=True,
        postgresql_where=sa.text(_UNRESOLVED_STATES_SQL),
    )
    op.create_index(
        "ix_document_object_write_due",
        "document_object_write_intents",
        ["next_attempt_at", "created_at"],
        unique=False,
        postgresql_where=sa.text(_RECONCILABLE_STATES_SQL),
    )
    op.create_index(
        "ix_document_object_write_tenant_created",
        "document_object_write_intents",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_document_object_write_state_created",
        "document_object_write_intents",
        ["state", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE document_object_write_intents IN ACCESS EXCLUSIVE MODE"))
    unresolved_count = bind.scalar(
        sa.text(
            """
            SELECT count(*)
            FROM document_object_write_intents
            WHERE state IN (
              'reserved'::document_object_write_state,
              'object_verified'::document_object_write_state,
              'cleanup_pending'::document_object_write_state,
              'manual_review'::document_object_write_state
            )
            """
        )
    )
    if unresolved_count:
        raise RuntimeError(
            "Cannot downgrade: unresolved document object write intents exist; "
            "resolve them before removing the durable intent table."
        )

    op.drop_index(
        "ix_document_object_write_state_created", table_name="document_object_write_intents"
    )
    op.drop_index(
        "ix_document_object_write_tenant_created", table_name="document_object_write_intents"
    )
    op.drop_index("ix_document_object_write_due", table_name="document_object_write_intents")
    op.drop_index(
        "uq_document_object_write_unresolved_family",
        table_name="document_object_write_intents",
    )
    op.drop_table("document_object_write_intents")
    OBJECT_WRITE_STATE_ENUM.drop(op.get_bind(), checkfirst=False)
