"""Replace the knowledge-base tenant/name unique constraint with a partial unique index.

Soft-deleted knowledge bases must release their (tenant_id, name) pair so a new
knowledge base can reuse the name after deletion.  The legacy full-table unique
constraint is replaced with a partial unique index covering only non-deleted rows
(status <> 'deleted'), mirroring the documents is_current partial index pattern.

Revision ID: 20260816_0005
Revises: 20260815_0004
Create Date: 2026-08-16 00:00:00

An earlier uncommitted draft migration had already applied the drop-and-recreate
to the development database before being rolled back (alembic_version reset to
20260815_0004).  Both operations are therefore guarded so this migration is
idempotent across the two possible database states: fresh databases still carry
the legacy constraint, while the development database already carries the
partial index.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260816_0005"
down_revision: str | Sequence[str] | None = "20260815_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEGACY_CONSTRAINT = "uq_knowledge_bases_tenant_name"
PARTIAL_INDEX = "uq_knowledge_bases_tenant_name_live"


def _unique_constraint_names(bind) -> set[str]:
    inspector = sa.inspect(bind)
    return {
        constraint["name"] for constraint in inspector.get_unique_constraints("knowledge_bases")
    }


def _index_names(bind) -> set[str]:
    inspector = sa.inspect(bind)
    return {index["name"] for index in inspector.get_indexes("knowledge_bases")}


def upgrade() -> None:
    bind = op.get_bind()
    if LEGACY_CONSTRAINT in _unique_constraint_names(bind):
        op.drop_constraint(LEGACY_CONSTRAINT, "knowledge_bases", type_="unique")
    if PARTIAL_INDEX not in _index_names(bind):
        op.create_index(
            PARTIAL_INDEX,
            "knowledge_bases",
            ["tenant_id", "name"],
            unique=True,
            postgresql_where=sa.text("status <> 'deleted'"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if PARTIAL_INDEX in _index_names(bind):
        op.drop_index(PARTIAL_INDEX, table_name="knowledge_bases")
    if LEGACY_CONSTRAINT not in _unique_constraint_names(bind):
        op.create_unique_constraint(LEGACY_CONSTRAINT, "knowledge_bases", ["tenant_id", "name"])
