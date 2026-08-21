from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.engine import Connection, Engine, make_url

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPOSITORY_ROOT / "apps/api"
MIGRATIONS_PATH = REPOSITORY_ROOT / "apps/api/src/migrations"
ALEMBIC_CONFIG_PATH = API_ROOT / "alembic.ini"
MIGRATION_PATH = MIGRATIONS_PATH / "versions/20260821_0011_ingestion_job_active_unique.py"
INDEX_NAME = "uq_ingestion_jobs_active_document"


def _load_migration(module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _quote(connection: Connection, identifier: str) -> str:
    return connection.dialect.identifier_preparer.quote_identifier(identifier)


def _qualified(connection: Connection, schema: str, identifier: str) -> str:
    return f"{_quote(connection, schema)}.{_quote(connection, identifier)}"


def _set_search_path(connection: Connection, decoy_schema: str, target_schema: str) -> None:
    connection.exec_driver_sql(
        f"SET search_path TO {_quote(connection, decoy_schema)}, "
        f"{_quote(connection, target_schema)}, pg_catalog"
    )


def _prepare_minimal_schema(
    connection: Connection,
    target_schema: str,
    decoy_schema: str,
) -> None:
    _set_search_path(connection, decoy_schema, target_schema)
    enum_type = _qualified(connection, target_schema, "ingestion_job_status")
    table = _qualified(connection, target_schema, "ingestion_jobs")
    version_table = _qualified(connection, decoy_schema, "alembic_version")
    connection.exec_driver_sql(
        f"CREATE TYPE {enum_type} AS ENUM ('queued', 'running', 'succeeded', 'failed', 'cancelled')"
    )
    connection.exec_driver_sql(
        f"CREATE TABLE {table} ("
        "tenant_id UUID NOT NULL, "
        "document_id UUID NOT NULL, "
        f"status {enum_type} NOT NULL)"
    )
    connection.exec_driver_sql(f"CREATE TABLE {version_table} (version_num VARCHAR(32) NOT NULL)")
    connection.execute(
        sa.text(f"INSERT INTO {version_table} (version_num) VALUES (:revision)"),
        {"revision": "20260821_0010"},
    )


def _create_exact_index(connection: Connection, target_schema: str) -> None:
    table = _qualified(connection, target_schema, "ingestion_jobs")
    enum_type = _qualified(connection, target_schema, "ingestion_job_status")
    connection.exec_driver_sql(
        f'CREATE UNIQUE INDEX "{INDEX_NAME}" ON {table} '
        '("tenant_id", "document_id") '
        f"WHERE \"status\" IN ('queued'::{enum_type}, 'running'::{enum_type})"
    )


def _index_metadata(connection: Connection, target_schema: str) -> dict[str, object] | None:
    qualified_index = _qualified(connection, target_schema, INDEX_NAME)
    row = (
        connection.execute(
            sa.text(
                """
                SELECT index_relation.oid AS index_oid,
                       index_metadata.indisvalid AS is_valid,
                       index_metadata.indisunique AS is_unique
                FROM pg_catalog.pg_class AS index_relation
                JOIN pg_catalog.pg_index AS index_metadata
                  ON index_metadata.indexrelid = index_relation.oid
                WHERE index_relation.oid = to_regclass(:qualified_index)
                """
            ),
            {"qualified_index": qualified_index},
        )
        .mappings()
        .one_or_none()
    )
    return None if row is None else dict(row)


def _run_direct_revision(
    monkeypatch: pytest.MonkeyPatch,
    connection: Connection,
    migration: ModuleType,
    operation: str,
) -> None:
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))
    with context.begin_transaction():
        getattr(migration, operation)()


@pytest.fixture
def real_postgres_schema() -> Iterator[tuple[Engine, str, str]]:
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured for real PostgreSQL migration tests")

    sync_url = make_url(database_url).set(drivername="postgresql+psycopg")
    engine = sa.create_engine(sync_url, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
    except sa.exc.OperationalError:
        engine.dispose()
        pytest.fail(
            "TEST_DATABASE_URL is configured but PostgreSQL is unavailable",
            pytrace=False,
        )

    suffix = uuid4().hex[:12]
    target_schema = f"p0_0011_target_{suffix}"
    decoy_schema = f"p0_0011_current_{suffix}"
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {_quote(connection, target_schema)}")
            connection.exec_driver_sql(f"CREATE SCHEMA {_quote(connection, decoy_schema)}")
            _prepare_minimal_schema(connection, target_schema, decoy_schema)
        yield engine, target_schema, decoy_schema
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {_quote(connection, target_schema)} CASCADE")
            connection.exec_driver_sql(f"DROP SCHEMA {_quote(connection, decoy_schema)} CASCADE")
        engine.dispose()


def test_real_alembic_exact_valid_retry_advances_revision_outside_current_schema(
    real_postgres_schema: tuple[Engine, str, str],
) -> None:
    engine, target_schema, decoy_schema = real_postgres_schema
    with engine.begin() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        _create_exact_index(connection, target_schema)
        before = _index_metadata(connection, target_schema)
        assert before is not None
        assert connection.exec_driver_sql("SELECT current_schema()").scalar_one() == decoy_schema
        resolved_schema = connection.execute(
            sa.text(
                """
                SELECT namespace.nspname
                FROM pg_catalog.pg_class AS relation
                JOIN pg_catalog.pg_namespace AS namespace
                  ON namespace.oid = relation.relnamespace
                WHERE relation.oid = to_regclass('ingestion_jobs')
                """
            )
        ).scalar_one()
        assert resolved_schema == target_schema

    configured_url = (
        make_url(os.environ["TEST_DATABASE_URL"])
        .set(drivername="postgresql+psycopg")
        .update_query_dict({"options": f"-csearch_path={decoy_schema},{target_schema},pg_catalog"})
        .render_as_string(hide_password=False)
        .replace("%", "%%")
    )
    environment = os.environ.copy()
    environment["DATABASE_URL"] = configured_url
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_CONFIG_PATH),
            "upgrade",
            "20260821_0011",
        ],
        cwd=API_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    with engine.connect() as connection:
        version_table = _qualified(connection, decoy_schema, "alembic_version")
        assert (
            connection.exec_driver_sql(f"SELECT version_num FROM {version_table}").scalar_one()
            == "20260821_0011"
        )
        after = _index_metadata(connection, target_schema)
        assert after is not None
        assert after["index_oid"] == before["index_oid"]
        assert after["is_valid"] is True


def test_real_missing_and_exact_invalid_upgrade_states_are_retryable(
    monkeypatch: pytest.MonkeyPatch,
    real_postgres_schema: tuple[Engine, str, str],
) -> None:
    engine, target_schema, decoy_schema = real_postgres_schema
    migration = _load_migration("active_unique_real_retry")

    with engine.connect() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "upgrade")
        created = _index_metadata(connection, target_schema)
        assert created is not None
        assert created["is_valid"] is True

    table: str
    enum_type: str
    qualified_index: str
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        table = _qualified(connection, target_schema, "ingestion_jobs")
        enum_type = _qualified(connection, target_schema, "ingestion_job_status")
        qualified_index = _qualified(connection, target_schema, INDEX_NAME)
        connection.exec_driver_sql(f"DROP INDEX CONCURRENTLY {qualified_index}")
        connection.exec_driver_sql(
            f"INSERT INTO {table} (tenant_id, document_id, status) VALUES "
            "('00000000-0000-0000-0000-000000000001', "
            "'00000000-0000-0000-0000-000000000002', "
            f"'queued'::{enum_type}), "
            "('00000000-0000-0000-0000-000000000001', "
            "'00000000-0000-0000-0000-000000000002', "
            f"'queued'::{enum_type})"
        )
        with pytest.raises(sa.exc.IntegrityError):
            connection.exec_driver_sql(
                f'CREATE UNIQUE INDEX CONCURRENTLY "{INDEX_NAME}" ON {table} '
                '("tenant_id", "document_id") '
                f"WHERE \"status\" IN ('queued'::{enum_type}, "
                f"'running'::{enum_type})"
            )
        invalid = _index_metadata(connection, target_schema)
        assert invalid is not None
        assert invalid["is_valid"] is False
        connection.exec_driver_sql(
            f"UPDATE {table} SET status = 'succeeded'::{enum_type} "
            "WHERE ctid = ("
            f"SELECT ctid FROM {table} WHERE status = 'queued'::{enum_type} LIMIT 1)"
        )

    with engine.connect() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "upgrade")
        repaired = _index_metadata(connection, target_schema)
        assert repaired is not None
        assert repaired["is_valid"] is True
        assert repaired["is_unique"] is True


def test_real_downgrade_missing_exact_and_conflict_states_are_targeted(
    monkeypatch: pytest.MonkeyPatch,
    real_postgres_schema: tuple[Engine, str, str],
) -> None:
    engine, target_schema, decoy_schema = real_postgres_schema
    migration = _load_migration("active_unique_real_downgrade")

    with engine.begin() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        _create_exact_index(connection, target_schema)

    with engine.connect() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "downgrade")
        assert _index_metadata(connection, target_schema) is None
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "downgrade")
        assert _index_metadata(connection, target_schema) is None

    with engine.begin() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        table = _qualified(connection, target_schema, "ingestion_jobs")
        connection.exec_driver_sql(
            f'CREATE INDEX "{INDEX_NAME}" ON {table} ("document_id", "tenant_id")'
        )
        conflict = _index_metadata(connection, target_schema)
        assert conflict is not None

    with engine.connect() as connection:
        _set_search_path(connection, decoy_schema, target_schema)
        connection.commit()
        with pytest.raises(RuntimeError, match="not unique"):
            _run_direct_revision(monkeypatch, connection, migration, "downgrade")
        preserved = _index_metadata(connection, target_schema)
        assert preserved is not None
        assert preserved["index_oid"] == conflict["index_oid"]
