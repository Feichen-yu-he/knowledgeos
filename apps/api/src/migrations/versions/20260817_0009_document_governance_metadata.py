# ruff: noqa: E501

"""Add document governance metadata for P2-1 (owner, effective/expiry dates).

``owner`` is a free-form responsible-party label; ``effective_date`` and
``expiry_date`` bound the period the document is considered authoritative.
The expiry guard keeps the dates ordered when both are present.

Revision ID: 20260817_0009
Revises: 20260817_0008
Create Date: 2026-08-17 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260817_0009"
down_revision: str | Sequence[str] | None = "20260817_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("owner", sa.String(length=255), nullable=True))
    op.add_column("documents", sa.Column("effective_date", sa.Date(), nullable=True))
    op.add_column("documents", sa.Column("expiry_date", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_documents_expiry_after_effective",
        "documents",
        "effective_date IS NULL OR expiry_date IS NULL OR expiry_date >= effective_date",
    )


def downgrade() -> None:
    op.drop_constraint("ck_documents_expiry_after_effective", "documents", type_="check")
    op.drop_column("documents", "expiry_date")
    op.drop_column("documents", "effective_date")
    op.drop_column("documents", "owner")
