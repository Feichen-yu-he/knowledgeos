from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from sqlalchemy import CheckConstraint, PrimaryKeyConstraint, UniqueConstraint

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_PATH = (
    REPOSITORY_ROOT
    / "apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py"
)


def _load_migration(module_name: str) -> ModuleType:
    assert MIGRATION_PATH.is_file(), f"migration is missing: {MIGRATION_PATH.name}"
    spec = importlib.util.spec_from_file_location(module_name, MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_object_write_migration_matches_the_frozen_orm_contract(monkeypatch) -> None:
    migration = _load_migration("object_write_migration_contract")
    created_tables: list[sa.Table] = []
    created_indexes: list[tuple[str, str, tuple[str, ...], dict[str, object]]] = []
    created_enums: list[tuple[object, bool]] = []

    def capture_table(name: str, *items: object) -> sa.Table:
        table = sa.Table(name, sa.MetaData(), *items)
        created_tables.append(table)
        return table

    monkeypatch.setattr(migration.op, "get_bind", lambda: object())
    monkeypatch.setattr(
        migration.OBJECT_WRITE_STATE_ENUM,
        "create",
        lambda bind, checkfirst: created_enums.append((bind, checkfirst)),
    )
    monkeypatch.setattr(migration.op, "create_table", capture_table)
    monkeypatch.setattr(
        migration.op,
        "create_index",
        lambda name, table, columns, **options: created_indexes.append(
            (name, table, tuple(columns), options)
        ),
    )

    migration.upgrade()

    assert migration.revision == "20260822_0012"
    assert migration.down_revision == "20260821_0011"
    assert len(created_enums) == 1
    assert created_enums[0][1] is False
    assert len(created_tables) == 1
    table = created_tables[0]
    assert table.name == "document_object_write_intents"
    assert set(table.c.keys()) == {
        "id",
        "document_id",
        "ingestion_job_id",
        "tenant_id",
        "knowledge_base_id",
        "document_family_id",
        "version",
        "source_document_id",
        "object_key",
        "expected_checksum",
        "file_size_bytes",
        "mime_type",
        "state",
        "trace_id",
        "next_attempt_at",
        "attempt_count",
        "failure_count",
        "lease_owner",
        "lease_expires_at",
        "last_attempt_at",
        "last_error",
        "object_verified_at",
        "referenced_at",
        "cleanup_after",
        "completed_at",
        "created_at",
    }
    assert table.c.last_error.type.length == 1000
    assert table.c.object_key.type.length == 1024
    assert table.c.trace_id.type.length == 255
    assert table.c.lease_owner.type.length == 255
    assert any(isinstance(constraint, PrimaryKeyConstraint) for constraint in table.constraints)
    constraint_names = {constraint.name for constraint in table.constraints}
    assert {
        "uq_document_object_write_document_id",
        "uq_document_object_write_ingestion_job_id",
        "uq_document_object_write_object_key",
        "uq_document_object_write_tenant_kb_family_version",
    } <= constraint_names
    assert {
        "ck_document_object_write_version_positive",
        "ck_document_object_write_file_size_nonnegative",
        "ck_document_object_write_attempt_nonnegative",
        "ck_document_object_write_failure_nonnegative",
        "ck_document_object_write_failure_within_attempts",
        "ck_document_object_write_lease_consistency",
        "ck_document_object_write_terminal_timestamps",
    } <= {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    unique_constraints = {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert {
        "uq_document_object_write_document_id",
        "uq_document_object_write_ingestion_job_id",
        "uq_document_object_write_object_key",
        "uq_document_object_write_tenant_kb_family_version",
    } <= unique_constraints
    index_names = {name for name, _, _, _ in created_indexes}
    assert "uq_document_object_write_unresolved_family" in index_names
    assert "ix_document_object_write_due" in index_names
    assert {
        "ix_document_object_write_tenant_created",
        "ix_document_object_write_state_created",
    } <= index_names
    index_options = {name: options for name, _, _, options in created_indexes}
    assert "manual_review" in str(
        index_options["uq_document_object_write_unresolved_family"]["postgresql_where"]
    )
    assert "manual_review" not in str(
        index_options["ix_document_object_write_due"]["postgresql_where"]
    )


def test_object_write_migration_downgrade_fails_closed_with_unresolved_intents(monkeypatch) -> None:
    migration = _load_migration("object_write_migration_downgrade_guard")
    dropped: list[str] = []
    statements: list[str] = []

    class ReservedIntentBind:
        def execute(self, statement: object) -> None:
            statements.append(str(statement))

        def scalar(self, statement: object) -> int:
            statements.append(str(statement))
            return 1

    monkeypatch.setattr(migration.op, "get_bind", ReservedIntentBind)
    monkeypatch.setattr(migration.op, "drop_index", lambda name, **_: dropped.append(name))
    monkeypatch.setattr(migration.op, "drop_table", lambda name: dropped.append(name))
    monkeypatch.setattr(
        migration.OBJECT_WRITE_STATE_ENUM,
        "drop",
        lambda bind, checkfirst: dropped.append("document_object_write_state"),
    )

    with pytest.raises(RuntimeError, match="unresolved document object write intents exist"):
        migration.downgrade()

    assert len(statements) == 2
    assert statements[0].strip() == (
        "LOCK TABLE document_object_write_intents IN ACCESS EXCLUSIVE MODE"
    )
    assert "'reserved'::document_object_write_state" in statements[1]
    assert "'manual_review'::document_object_write_state" in statements[1]
    assert dropped == []
