"""Track the current retrievable member of each immutable document family.

Revision ID: 20260815_0004
Revises: 20260812_0003
Create Date: 2026-08-15 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260815_0004"
down_revision: str | Sequence[str] | None = "20260812_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index(
        "uq_documents_tenant_kb_family_current",
        "documents",
        ["tenant_id", "knowledge_base_id", "document_family_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )


def downgrade() -> None:
    op.drop_index("uq_documents_tenant_kb_family_current", table_name="documents")
    op.drop_column("documents", "is_current")
