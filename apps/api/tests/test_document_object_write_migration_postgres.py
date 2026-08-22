from __future__ import annotations

import importlib.util
import os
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
MIGRATION_PATH = (
    REPOSITORY_ROOT
    / "apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py"
)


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
def real_postgres_schema() -> Iterator[tuple[Engine, str]]:
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured for real PostgreSQL migration tests")

    engine = sa.create_engine(
        make_url(database_url).set(drivername="postgresql+psycopg"),
        poolclass=sa.pool.NullPool,
    )
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
    except sa.exc.OperationalError:
        engine.dispose()
        pytest.fail("TEST_DATABASE_URL is configured but PostgreSQL is unavailable", pytrace=False)

    schema = f"object_write_0012_{uuid4().hex[:12]}"
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {_quote(connection, schema)}")
        yield engine, schema
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {_quote(connection, schema)} CASCADE")
        engine.dispose()


def test_object_write_migration_upgrade_downgrade_upgrade_and_constraints(
    monkeypatch: pytest.MonkeyPatch,
    real_postgres_schema: tuple[Engine, str],
) -> None:
    engine, schema = real_postgres_schema
    migration = _load_migration("object_write_migration_real_postgres")

    with engine.connect() as connection:
        connection.exec_driver_sql(f"SET search_path TO {_quote(connection, schema)}, pg_catalog")
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "upgrade")
        table = _qualified(connection, schema, "document_object_write_intents")
        enum_type = _qualified(connection, schema, "document_object_write_state")
        indexes = (
            connection.execute(
                sa.text(
                    """
                SELECT index_relation.relname
                FROM pg_catalog.pg_class AS index_relation
                JOIN pg_catalog.pg_index AS index_metadata
                  ON index_metadata.indexrelid = index_relation.oid
                WHERE index_metadata.indrelid = to_regclass(:table_name)
                """
                ),
                {"table_name": table},
            )
            .scalars()
            .all()
        )
        assert {
            "uq_document_object_write_unresolved_family",
            "ix_document_object_write_due",
        } <= set(indexes)

        with pytest.raises(sa.exc.IntegrityError):
            connection.exec_driver_sql(
                f"INSERT INTO {table} (id, document_id, ingestion_job_id, tenant_id, "
                "knowledge_base_id, document_family_id, version, object_key, expected_checksum, "
                "file_size_bytes, mime_type, state, trace_id) VALUES ("
                f"'{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}', "
                f"'{uuid4()}', 1, 'negative-size', 'checksum', -1, 'text/plain', "
                f"'reserved'::{enum_type}, 'trace')"
            )
        connection.rollback()
        connection.exec_driver_sql(f"SET search_path TO {_quote(connection, schema)}, pg_catalog")
        connection.exec_driver_sql(
            f"INSERT INTO {table} (id, document_id, ingestion_job_id, tenant_id, "
            "knowledge_base_id, document_family_id, version, object_key, expected_checksum, "
            "file_size_bytes, mime_type, state, trace_id) VALUES ("
            f"'{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}', "
            f"'{uuid4()}', 1, 'reserved', 'checksum', 1, 'text/plain', "
            f"'reserved'::{enum_type}, 'trace')"
        )
        connection.commit()

        with pytest.raises(RuntimeError, match="unresolved document object write intents exist"):
            _run_direct_revision(monkeypatch, connection, migration, "downgrade")
        connection.rollback()
        connection.exec_driver_sql(f"SET search_path TO {_quote(connection, schema)}, pg_catalog")
        assert connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one() == 1
        connection.exec_driver_sql(f"DELETE FROM {table}")
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "downgrade")
        assert (
            connection.exec_driver_sql(
                "SELECT to_regclass('document_object_write_intents')"
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                sa.text("SELECT to_regtype('document_object_write_state')")
            ).scalar_one()
            is None
        )
        connection.commit()
        _run_direct_revision(monkeypatch, connection, migration, "upgrade")
        assert connection.exec_driver_sql(
            "SELECT to_regclass('document_object_write_intents')"
        ).scalar_one()
