# ruff: noqa: E501

"""Add the third-stage (data engineering) schema.

Extends documents with a quality score and a semantic-dedup fingerprint, and
document_chunks with a parent-chunk reference (Parent-Child chunking) and a
per-chunk quality score.

Revision ID: 20260817_0007
Revises: 20260816_0006
Create Date: 2026-08-17 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260817_0007"
down_revision: str | Sequence[str] | None = "20260816_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Document-level quality score (0..1) and semantic-dedup SimHash fingerprint.
    op.add_column(
        "documents",
        sa.Column("quality_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
    )
    op.create_index("ix_documents_fingerprint", "documents", ["fingerprint"], unique=False)

    # Parent-Child chunking: a chunk may point at a parent chunk in the same
    # tenant (the parent holds the larger structural unit; the child is the
    # precise retrieval unit). Also a per-chunk quality score.
    op.add_column(
        "document_chunks",
        sa.Column("parent_chunk_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "document_chunks",
        sa.Column("quality_score", sa.Float(), nullable=True),
    )
    op.create_foreign_key(
        "fk_document_chunks_parent_same_tenant",
        "document_chunks",
        "document_chunks",
        ["tenant_id", "parent_chunk_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_document_chunks_parent_chunk_id",
        "document_chunks",
        ["parent_chunk_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_parent_chunk_id", table_name="document_chunks")
    op.drop_constraint(
        "fk_document_chunks_parent_same_tenant", "document_chunks", type_="foreignkey"
    )
    op.drop_column("document_chunks", "quality_score")
    op.drop_column("document_chunks", "parent_chunk_id")
    op.drop_index("ix_documents_fingerprint", table_name="documents")
    op.drop_column("documents", "fingerprint")
    op.drop_column("documents", "quality_score")
