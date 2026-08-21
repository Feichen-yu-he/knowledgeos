from __future__ import annotations

import importlib.util
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, PrimaryKeyConstraint
from sqlalchemy.dialects.postgresql import JSONB

from modules.ingestion.models import IngestionJob

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OUTBOX_MIGRATION_PATH = (
    REPOSITORY_ROOT / "apps/api/src/migrations/versions/20260821_0010_ingestion_job_outbox.py"
)
ACTIVE_JOB_MIGRATION_PATH = (
    REPOSITORY_ROOT
    / "apps/api/src/migrations/versions/20260821_0011_ingestion_job_active_unique.py"
)
COMPOSE_PATH = REPOSITORY_ROOT / "infra/compose/docker-compose.yml"


def _load_migration(
    path: Path = OUTBOX_MIGRATION_PATH,
    module_name: str = "ingestion_outbox_migration",
) -> ModuleType:
    assert path.is_file(), f"migration is missing: {path.name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _normalize_sql(statement: object) -> str:
    normalized = " ".join(str(statement).split()).lower()
    return normalized.replace("( ", "(").replace(" )", ")")


class _RecordingMigrationContext:
    def __init__(self, *, as_sql: bool = False) -> None:
        self.as_sql = as_sql
        self.in_autocommit_block = False
        self.autocommit_entries = 0
        self.catalog_queries: list[str] = []

    @contextmanager
    def autocommit_block(self) -> Iterator[None]:
        assert not self.in_autocommit_block
        self.in_autocommit_block = True
        self.autocommit_entries += 1
        try:
            yield
        finally:
            self.in_autocommit_block = False


class _ScalarResult:
    def __init__(self, value: bool) -> None:
        self.value = value

    def scalar_one(self) -> bool:
        return self.value


def _run_active_job_migration(
    monkeypatch,
    operation: str,
    *,
    invalid_index_exists: bool = False,
    offline_mode: bool = False,
) -> tuple[ModuleType, _RecordingMigrationContext, list[tuple[str, bool]]]:
    migration = _load_migration(ACTIVE_JOB_MIGRATION_PATH, "active_job_unique_migration")
    context = _RecordingMigrationContext(as_sql=offline_mode)
    statements: list[tuple[str, bool]] = []
    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(
            (_normalize_sql(statement), context.in_autocommit_block)
        ),
    )
    monkeypatch.setattr(
        migration.op,
        "get_bind",
        lambda: type(
            "RecordingBind",
            (),
            {
                "execute": lambda _, statement: (
                    context.catalog_queries.append(_normalize_sql(statement)),
                    _ScalarResult(invalid_index_exists),
                )[1]
            },
        )(),
    )
    getattr(migration, operation)()
    return migration, context, statements


def test_ingestion_outbox_migration_matches_the_frozen_orm_and_backfill_contract(
    monkeypatch,
) -> None:
    migration = _load_migration()
    created_tables: list[sa.Table] = []
    created_indexes: list[tuple[str, str, tuple[str, ...], dict[str, object]]] = []
    statements: list[str] = []

    def capture_table(name: str, *items: object) -> sa.Table:
        table = sa.Table(name, sa.MetaData(), *items)
        created_tables.append(table)
        return table

    monkeypatch.setattr(migration.op, "create_table", capture_table)
    monkeypatch.setattr(
        migration.op,
        "create_index",
        lambda name, table, columns, **options: created_indexes.append(
            (name, table, tuple(columns), options)
        ),
    )
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(str(statement)),
    )

    migration.upgrade()

    assert migration.revision == "20260821_0010"
    assert migration.down_revision == "20260817_0009"
    assert len(created_tables) == 1
    table = created_tables[0]
    assert table.name == "ingestion_job_outbox"

    columns = {column.name: column for column in table.columns}
    assert set(columns) == {
        "job_id",
        "tenant_id",
        "payload",
        "next_attempt_at",
        "attempt_count",
        "failure_count",
        "lease_owner",
        "lease_expires_at",
        "first_published_at",
        "last_published_at",
        "completed_at",
        "last_attempt_at",
        "last_stream_id",
        "last_error",
        "created_at",
    }
    assert isinstance(columns["payload"].type, JSONB)
    assert columns["last_error"].type.length == 1000
    assert columns["last_stream_id"].type.length == 64
    assert columns["lease_owner"].type.length == 255

    primary_keys = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, PrimaryKeyConstraint)
    ]
    assert len(primary_keys) == 1
    assert tuple(primary_keys[0].columns.keys()) == ("job_id",)
    foreign_keys = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    ]
    assert len(foreign_keys) == 1
    assert tuple(foreign_keys[0].column_keys) == ("job_id",)
    assert [element.target_fullname for element in foreign_keys[0].elements] == [
        "ingestion_jobs.id"
    ]
    assert foreign_keys[0].ondelete == "RESTRICT"

    checks = {
        item.name: str(item.sqltext)
        for item in table.constraints
        if isinstance(item, CheckConstraint)
    }
    assert checks == {
        "ck_ingestion_outbox_attempt_nonnegative": "attempt_count >= 0",
        "ck_ingestion_outbox_failure_nonnegative": "failure_count >= 0",
        "ck_ingestion_outbox_failure_within_attempts": "failure_count <= attempt_count",
        "ck_ingestion_outbox_lease_consistency": (
            "(lease_owner IS NULL) = (lease_expires_at IS NULL)"
        ),
        "ck_ingestion_outbox_publish_timestamps": (
            "(first_published_at IS NULL AND last_published_at IS NULL) "
            "OR (first_published_at IS NOT NULL AND last_published_at >= first_published_at)"
        ),
    }

    indexes = {
        name: (table_name, index_columns, options)
        for name, table_name, index_columns, options in created_indexes
    }
    assert set(indexes) == {
        "ix_ingestion_job_outbox_tenant_id",
        "ix_ingestion_job_outbox_due",
        "ix_ingestion_job_outbox_tenant_created",
    }
    assert indexes["ix_ingestion_job_outbox_tenant_id"] == (
        "ingestion_job_outbox",
        ("tenant_id",),
        {"unique": False},
    )
    assert indexes["ix_ingestion_job_outbox_tenant_created"] == (
        "ingestion_job_outbox",
        ("tenant_id", "created_at"),
        {"unique": False},
    )
    due_table, due_columns, due_options = indexes["ix_ingestion_job_outbox_due"]
    assert due_table == "ingestion_job_outbox"
    assert due_columns == ("next_attempt_at", "created_at")
    assert due_options["unique"] is False
    assert str(due_options["postgresql_where"]) == "completed_at IS NULL"

    assert len(statements) == 1
    backfill = " ".join(statements[0].split()).lower()
    for required in (
        "insert into ingestion_job_outbox",
        "jsonb_build_object",
        "'event_version', '2'",
        "'event_type', 'ingestion_job.queued'",
        "'security_level', d.security_level::text",
        "'occurred_at'",
        "'trace_id', 'ingestion-outbox-recovery:' || j.id::text",
        "from ingestion_jobs as j",
        "join documents as d on d.id = j.document_id and d.tenant_id = j.tenant_id",
        "where j.status = 'queued'",
        "on conflict (job_id) do nothing",
    ):
        assert required in backfill
    assert backfill.count("j.created_at") >= 3


def test_active_job_unique_migration_extends_the_outbox_revision_chain() -> None:
    outbox_migration = _load_migration()
    active_job_migration = _load_migration(
        ACTIVE_JOB_MIGRATION_PATH,
        "active_job_unique_revision_migration",
    )

    assert outbox_migration.revision == "20260821_0010"
    assert active_job_migration.revision == "20260821_0011"
    assert active_job_migration.down_revision == outbox_migration.revision


def test_active_job_unique_migration_fails_closed_then_creates_index_concurrently(
    monkeypatch,
) -> None:
    _, context, statements = _run_active_job_migration(monkeypatch, "upgrade")

    assert context.autocommit_entries == 1
    assert len(statements) == 2
    duplicate_check, create_index = statements

    assert duplicate_check[1] is False
    for required in (
        "if exists",
        "from ingestion_jobs",
        "status in ('queued'::ingestion_job_status, 'running'::ingestion_job_status)",
        "group by tenant_id, document_id",
        "having count(*) > 1",
        "raise exception",
        "resolve queued/running duplicates",
        "does not modify or delete jobs",
    ):
        assert required in duplicate_check[0]
    for forbidden_mutation in (
        "delete from ingestion_jobs",
        "update ingestion_jobs",
        "insert into ingestion_jobs",
    ):
        assert forbidden_mutation not in duplicate_check[0]

    assert create_index[1] is True
    assert create_index[0] == (
        "create unique index concurrently uq_ingestion_jobs_active_document "
        "on ingestion_jobs (tenant_id, document_id) "
        "where status in ('queued'::ingestion_job_status, "
        "'running'::ingestion_job_status);"
    )


def test_ingestion_job_orm_index_matches_the_migration_definition(monkeypatch) -> None:
    indexes = {index.name: index for index in IngestionJob.__table__.indexes}
    index = indexes["uq_ingestion_jobs_active_document"]
    orm_columns = tuple(column.name for column in index.columns)
    orm_predicate = _normalize_sql(index.dialect_options["postgresql"]["where"])

    assert index.unique is True
    assert orm_columns == ("tenant_id", "document_id")
    assert orm_predicate == (
        "status in ('queued'::ingestion_job_status, 'running'::ingestion_job_status)"
    )

    _, _, statements = _run_active_job_migration(monkeypatch, "upgrade")
    create_index = statements[-1][0]
    assert f"create unique index concurrently {index.name}" in create_index
    assert f"on ingestion_jobs ({', '.join(orm_columns)}) where {orm_predicate}" in create_index


def test_active_job_unique_migration_recovers_an_invalid_concurrent_build(
    monkeypatch,
) -> None:
    _, context, statements = _run_active_job_migration(
        monkeypatch,
        "upgrade",
        invalid_index_exists=True,
    )

    assert context.autocommit_entries == 2
    assert len(context.catalog_queries) == 1
    catalog_query = context.catalog_queries[0]
    for required in (
        "from pg_catalog.pg_class as index_relation",
        "join pg_catalog.pg_index as index_metadata",
        "index_relation.relname = 'uq_ingestion_jobs_active_document'",
        "indexed_table.relname = 'ingestion_jobs'",
        "not index_metadata.indisvalid",
    ):
        assert required in catalog_query
    assert statements[-2:] == [
        (
            "drop index concurrently if exists uq_ingestion_jobs_active_document;",
            True,
        ),
        (
            "create unique index concurrently uq_ingestion_jobs_active_document "
            "on ingestion_jobs (tenant_id, document_id) "
            "where status in ('queued'::ingestion_job_status, "
            "'running'::ingestion_job_status);",
            True,
        ),
    ]


def test_active_job_unique_migration_offline_mode_skips_catalog_queries(
    monkeypatch,
) -> None:
    _, context, statements = _run_active_job_migration(
        monkeypatch,
        "upgrade",
        invalid_index_exists=True,
        offline_mode=True,
    )

    assert context.catalog_queries == []
    assert context.autocommit_entries == 1
    assert len(statements) == 2
    assert statements[-1][0].startswith(
        "create unique index concurrently uq_ingestion_jobs_active_document"
    )


def test_active_job_unique_migration_downgrade_is_concurrent_and_symmetric(
    monkeypatch,
) -> None:
    _, context, statements = _run_active_job_migration(monkeypatch, "downgrade")

    assert context.autocommit_entries == 1
    assert statements == [
        (
            "drop index concurrently if exists uq_ingestion_jobs_active_document;",
            True,
        )
    ]


def test_compose_runs_the_relay_as_an_independent_api_image_process() -> None:
    compose = COMPOSE_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"(?ms)^  ingestion-relay:\n(?P<body>.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)",
        compose,
    )
    assert match is not None, "ingestion-relay Compose service is missing"
    relay = match.group("body")

    assert "image: knowledgeos-api:local" in relay
    assert 'command: ["uv", "run", "--no-sync", "python", "-m", "modules.ingestion.relay"]' in relay
    assert "restart: unless-stopped" in relay
    assert "DATABASE_URL:" in relay
    assert "REDIS_URL: redis://redis:6379/0" in relay
    for setting in (
        "INGESTION_OUTBOX_POLL_SECONDS",
        "INGESTION_OUTBOX_COMPENSATION_SECONDS",
        "INGESTION_OUTBOX_BATCH_SIZE",
        "INGESTION_OUTBOX_LEASE_SECONDS",
        "INGESTION_OUTBOX_PUBLISH_TIMEOUT_SECONDS",
        "INGESTION_OUTBOX_RETRY_BASE_SECONDS",
        "INGESTION_OUTBOX_RETRY_MAX_SECONDS",
        "INGESTION_OUTBOX_REPUBLISH_SECONDS",
        "INGESTION_OUTBOX_WRITEBACK_MARGIN_SECONDS",
    ):
        assert f"{setting}:" in relay
    assert (
        "INGESTION_OUTBOX_WRITEBACK_MARGIN_SECONDS: ${INGESTION_OUTBOX_WRITEBACK_MARGIN_SECONDS:-5}"
    ) in relay
    for dependency, condition in (
        ("postgres", "service_healthy"),
        ("redis", "service_healthy"),
        ("migrate", "service_completed_successfully"),
    ):
        assert re.search(
            rf"(?m)^      {dependency}:\n        condition: {condition}$",
            relay,
        )
    assert re.search(r"(?m)^      api:$", relay) is None
    assert re.search(r"(?m)^      rag-service:$", relay) is None
