# ruff: noqa: E501

"""Add document-level security levels for P1-3 access filtering.

``security_level`` is an integer rank (0=public, 1=internal, 2=confidential,
3=restricted). A user may retrieve documents whose level is at or below their
own level; the admin role is treated as level 3. Both columns default to
1 (internal) so existing rows keep working under the same filtering semantics.

Revision ID: 20260817_0008
Revises: 20260817_0007
Create Date: 2026-08-17 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260817_0008"
down_revision: str | Sequence[str] | None = "20260817_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "security_level",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "security_level",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.create_check_constraint(
        "ck_documents_security_level_range",
        "documents",
        "security_level >= 0 AND security_level <= 3",
    )
    op.create_check_constraint(
        "ck_users_security_level_range",
        "users",
        "security_level >= 0 AND security_level <= 3",
    )


def downgrade() -> None:
    op.drop_constraint("ck_users_security_level_range", "users", type_="check")
    op.drop_constraint("ck_documents_security_level_range", "documents", type_="check")
    op.drop_column("users", "security_level")
    op.drop_column("documents", "security_level")
