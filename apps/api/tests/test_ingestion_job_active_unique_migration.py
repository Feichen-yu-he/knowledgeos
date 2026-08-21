from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy.dialects import postgresql

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_PATH = (
    REPOSITORY_ROOT
    / "apps/api/src/migrations/versions/20260821_0011_ingestion_job_active_unique.py"
)


def _load_migration(module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _normalize_sql(statement: object) -> str:
    return " ".join(str(statement).split())


class _MigrationContext:
    as_sql = False

    def __init__(self) -> None:
        self.in_autocommit_block = False
        self.autocommit_entries = 0

    @contextmanager
    def autocommit_block(self) -> Iterator[None]:
        assert not self.in_autocommit_block
        self.in_autocommit_block = True
        self.autocommit_entries += 1
        try:
            yield
        finally:
            self.in_autocommit_block = False


class _Bind:
    dialect = postgresql.dialect()


def _target(migration: ModuleType):
    return migration._TargetTable(  # noqa: SLF001
        table_oid=4242,
        schema_oid=73,
        schema_name="tenant-data",
        table_name="ingestion_jobs",
        status_type_schema="tenant-data",
        status_type_name="ingestion_job_status",
    )


def _index(migration: ModuleType, **overrides: object):
    values: dict[str, object] = {
        "index_oid": 5252,
        "table_oid": 4242,
        "is_unique": True,
        "is_valid": True,
        "key_column_count": 2,
        "total_column_count": 2,
        "column_names": ("tenant_id", "document_id"),
        "predicate_sql": "expected active predicate",
        "has_expressions": False,
        "access_method": "btree",
    }
    values.update(overrides)
    return migration._IndexDefinition(**values)  # noqa: SLF001


def _run_operation(
    monkeypatch: pytest.MonkeyPatch,
    migration: ModuleType,
    operation: str,
    *,
    existing_index: object | None,
    duplicates: bool = False,
) -> tuple[_MigrationContext, list[tuple[str, bool]]]:
    context = _MigrationContext()
    bind = _Bind()
    target = _target(migration)
    statements: list[tuple[str, bool]] = []

    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(migration.op, "get_bind", lambda: bind)
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(
            (_normalize_sql(statement), context.in_autocommit_block)
        ),
    )
    monkeypatch.setattr(migration, "_resolve_target_table", lambda _: target)
    monkeypatch.setattr(
        migration,
        "_read_named_index",
        lambda _bind, _target: existing_index,
    )
    monkeypatch.setattr(
        migration,
        "_predicate_is_equivalent",
        lambda _bind, _target, predicate: predicate == "expected active predicate",
    )
    monkeypatch.setattr(
        migration,
        "_has_active_duplicates",
        lambda _bind, _target: duplicates,
    )

    getattr(migration, operation)()
    return context, statements


def test_missing_index_is_created_on_the_resolved_schema(monkeypatch) -> None:
    migration = _load_migration("active_unique_missing")

    context, statements = _run_operation(
        monkeypatch,
        migration,
        "upgrade",
        existing_index=None,
    )

    assert context.autocommit_entries == 1
    assert statements == [
        (
            'CREATE UNIQUE INDEX CONCURRENTLY "uq_ingestion_jobs_active_document" '
            'ON "tenant-data"."ingestion_jobs" ("tenant_id", "document_id") '
            'WHERE "status" IN (\'queued\'::"tenant-data"."ingestion_job_status", '
            '\'running\'::"tenant-data"."ingestion_job_status")',
            True,
        )
    ]


def test_exact_valid_index_skips_create_so_revision_can_advance(monkeypatch) -> None:
    migration = _load_migration("active_unique_valid")

    context, statements = _run_operation(
        monkeypatch,
        migration,
        "upgrade",
        existing_index=_index(migration),
    )

    assert migration.down_revision == "20260821_0010"
    assert context.autocommit_entries == 0
    assert statements == []


def test_exact_invalid_index_is_the_only_index_dropped_then_recreated(monkeypatch) -> None:
    migration = _load_migration("active_unique_invalid")

    context, statements = _run_operation(
        monkeypatch,
        migration,
        "upgrade",
        existing_index=_index(migration, is_valid=False),
    )

    assert context.autocommit_entries == 2
    assert statements[0] == (
        'DROP INDEX CONCURRENTLY "tenant-data"."uq_ingestion_jobs_active_document"',
        True,
    )
    assert statements[1][0].startswith(
        'CREATE UNIQUE INDEX CONCURRENTLY "uq_ingestion_jobs_active_document" '
        'ON "tenant-data"."ingestion_jobs"'
    )


@pytest.mark.parametrize(
    ("overrides", "expected_reason"),
    [
        ({"table_oid": 9999}, "different table"),
        ({"is_unique": False}, "not unique"),
        ({"column_names": ("document_id", "tenant_id")}, "key columns"),
        ({"key_column_count": 3, "total_column_count": 3}, "key/include columns"),
        ({"key_column_count": 2, "total_column_count": 3}, "key/include columns"),
        ({"predicate_sql": "status = 'queued'"}, "predicate"),
    ],
)
def test_conflicting_same_name_index_is_rejected_without_drop(
    monkeypatch,
    overrides: dict[str, object],
    expected_reason: str,
) -> None:
    migration = _load_migration(f"active_unique_conflict_{expected_reason.replace('/', '_')}")
    context = _MigrationContext()
    statements: list[str] = []
    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Bind())
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(_normalize_sql(statement)),
    )
    monkeypatch.setattr(migration, "_resolve_target_table", lambda _: _target(migration))
    monkeypatch.setattr(
        migration,
        "_read_named_index",
        lambda _bind, _target: _index(migration, **overrides),
    )
    monkeypatch.setattr(
        migration,
        "_predicate_is_equivalent",
        lambda _bind, _target, predicate: predicate == "expected active predicate",
    )
    monkeypatch.setattr(
        migration,
        "_has_active_duplicates",
        lambda _bind, _target: False,
    )

    with pytest.raises(RuntimeError, match=expected_reason):
        migration.upgrade()

    assert statements == []
    assert context.autocommit_entries == 0


def test_duplicate_check_fails_closed_without_modifying_jobs_or_index(monkeypatch) -> None:
    migration = _load_migration("active_unique_duplicates")
    context = _MigrationContext()
    statements: list[str] = []
    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Bind())
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(str(statement)),
    )
    monkeypatch.setattr(migration, "_resolve_target_table", lambda _: _target(migration))
    monkeypatch.setattr(migration, "_read_named_index", lambda _bind, _target: None)
    monkeypatch.setattr(
        migration,
        "_has_active_duplicates",
        lambda _bind, _target: True,
    )

    with pytest.raises(RuntimeError) as exc_info:
        migration.upgrade()

    message = str(exc_info.value).lower()
    assert "resolve queued/running duplicates" in message
    assert "does not modify or delete jobs" in message
    assert statements == []
    assert context.autocommit_entries == 0


@pytest.mark.parametrize(
    ("existing", "expected_statement_count"),
    [("missing", 0), ("exact", 1)],
)
def test_downgrade_is_idempotent_and_only_drops_an_exact_index(
    monkeypatch,
    existing: str,
    expected_statement_count: int,
) -> None:
    migration = _load_migration(f"active_unique_downgrade_{existing}")
    index = None if existing == "missing" else _index(migration)

    context, statements = _run_operation(
        monkeypatch,
        migration,
        "downgrade",
        existing_index=index,
    )

    assert len(statements) == expected_statement_count
    assert context.autocommit_entries == expected_statement_count
    if statements:
        assert statements == [
            (
                'DROP INDEX CONCURRENTLY "tenant-data"."uq_ingestion_jobs_active_document"',
                True,
            )
        ]


def test_downgrade_rejects_a_conflicting_same_name_index_without_drop(monkeypatch) -> None:
    migration = _load_migration("active_unique_downgrade_conflict")
    context = _MigrationContext()
    statements: list[str] = []
    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Bind())
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(str(statement)),
    )
    monkeypatch.setattr(migration, "_resolve_target_table", lambda _: _target(migration))
    monkeypatch.setattr(
        migration,
        "_read_named_index",
        lambda _bind, _target: _index(migration, table_oid=9999),
    )
    monkeypatch.setattr(
        migration,
        "_predicate_is_equivalent",
        lambda _bind, _target, _predicate: True,
    )

    with pytest.raises(RuntimeError, match="different table"):
        migration.downgrade()

    assert statements == []
    assert context.autocommit_entries == 0


def test_target_table_resolution_uses_to_regclass_and_returns_its_real_namespace() -> None:
    migration = _load_migration("active_unique_resolve_schema")
    queries: list[str] = []

    class _MappingResult:
        def one_or_none(self):
            return {
                "table_oid": 4242,
                "schema_oid": 73,
                "schema_name": "searched_schema",
                "table_name": "ingestion_jobs",
                "status_type_schema": "searched_schema",
                "status_type_name": "ingestion_job_status",
                "status_type_kind": "e",
            }

    class _Result:
        def mappings(self) -> _MappingResult:
            return _MappingResult()

    class _CatalogBind(_Bind):
        def execute(self, statement):
            queries.append(_normalize_sql(statement).lower())
            return _Result()

    target = migration._resolve_target_table(_CatalogBind())  # noqa: SLF001

    assert target.schema_name == "searched_schema"
    assert len(queries) == 1
    assert "to_regclass('ingestion_jobs')" in queries[0]
    assert "current_schema" not in queries[0]
    assert "table_relation.relnamespace" in queries[0]


def test_named_index_catalog_query_loads_all_exactness_attributes() -> None:
    migration = _load_migration("active_unique_catalog")
    queries: list[str] = []

    class _MappingResult:
        def one_or_none(self):
            return None

    class _Result:
        def mappings(self) -> _MappingResult:
            return _MappingResult()

    class _CatalogBind(_Bind):
        def execute(self, statement, parameters):
            queries.append(_normalize_sql(statement).lower())
            assert parameters == {
                "schema_oid": 73,
                "index_name": "uq_ingestion_jobs_active_document",
            }
            return _Result()

    assert (
        migration._read_named_index(  # noqa: SLF001
            _CatalogBind(),
            _target(migration),
        )
        is None
    )

    query = queries[0]
    for required in (
        "index_namespace.oid = :schema_oid",
        "index_metadata.indrelid",
        "index_metadata.indisunique",
        "index_metadata.indisvalid",
        "index_metadata.indnkeyatts",
        "index_metadata.indnatts",
        "unnest(index_metadata.indkey)",
        "pg_catalog.pg_get_expr(",
        "index_metadata.indpred",
    ):
        assert required in query
