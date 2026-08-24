from __future__ import annotations

import importlib.util
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, PrimaryKeyConstraint
from sqlalchemy.dialects.postgresql import JSONB

from core.config import Settings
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
TEST_COMPOSE_PATH = REPOSITORY_ROOT / "infra/compose/docker-compose.test.yml"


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


def test_ingestion_job_orm_index_matches_the_migration_definition() -> None:
    indexes = {index.name: index for index in IngestionJob.__table__.indexes}
    index = indexes["uq_ingestion_jobs_active_document"]
    orm_columns = tuple(column.name for column in index.columns)
    orm_predicate = _normalize_sql(index.dialect_options["postgresql"]["where"])

    assert index.unique is True
    assert orm_columns == ("tenant_id", "document_id")
    assert orm_predicate == (
        "status in ('queued'::ingestion_job_status, 'running'::ingestion_job_status)"
    )

    migration = _load_migration(
        ACTIVE_JOB_MIGRATION_PATH,
        "active_job_unique_orm_contract_migration",
    )
    bind = type(
        "PostgreSQLBind",
        (),
        {"dialect": sa.dialects.postgresql.dialect()},
    )()
    target = migration._TargetTable(
        table_oid=1,
        schema_oid=2,
        schema_name="public",
        table_name="ingestion_jobs",
        status_type_schema="public",
        status_type_name="ingestion_job_status",
    )
    create_index = _normalize_sql(migration._create_index_sql(bind, target))
    assert f'create unique index concurrently "{index.name}"' in create_index
    assert 'on "public"."ingestion_jobs" ("tenant_id", "document_id")' in create_index
    assert (
        'where "status" in (\'queued\'::"public"."ingestion_job_status", '
        '\'running\'::"public"."ingestion_job_status")'
    ) in create_index


@pytest.mark.parametrize("operation", ["upgrade", "downgrade"])
def test_active_job_unique_migration_offline_mode_fails_before_emitting_sql(
    monkeypatch,
    operation: str,
) -> None:
    migration = _load_migration(
        ACTIVE_JOB_MIGRATION_PATH,
        f"active_job_unique_offline_{operation}_migration",
    )
    context = _RecordingMigrationContext(as_sql=True)
    statements: list[str] = []
    bind_requests = 0

    def reject_bind_request() -> None:
        nonlocal bind_requests
        bind_requests += 1
        raise AssertionError("offline migration must not request a live bind")

    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(_normalize_sql(statement)),
    )
    monkeypatch.setattr(migration.op, "get_bind", reject_bind_request)

    with pytest.raises(RuntimeError) as exc_info:
        getattr(migration, operation)()

    message = str(exc_info.value).lower()
    assert "20260821_0011 depends on the live postgresql catalog" in message
    assert "online alembic upgrade or downgrade" in message
    assert "do not manually execute incomplete offline output" in message
    assert statements == []
    assert bind_requests == 0
    assert context.autocommit_entries == 0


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
    compose_defaults = {}
    for setting in (
        "INGESTION_OUTBOX_LEASE_SECONDS",
        "INGESTION_OUTBOX_PUBLISH_TIMEOUT_SECONDS",
        "INGESTION_OUTBOX_WRITEBACK_MARGIN_SECONDS",
    ):
        default_match = re.search(
            rf"(?m)^      {setting}: \$\{{{setting}:-(?P<default>[^}}]+)}}$",
            relay,
        )
        assert default_match is not None
        compose_defaults[setting] = float(default_match.group("default"))
    relay_settings = Settings(
        ingestion_outbox_lease_seconds=compose_defaults["INGESTION_OUTBOX_LEASE_SECONDS"],
        ingestion_outbox_publish_timeout_seconds=compose_defaults[
            "INGESTION_OUTBOX_PUBLISH_TIMEOUT_SECONDS"
        ],
        ingestion_outbox_writeback_margin_seconds=compose_defaults[
            "INGESTION_OUTBOX_WRITEBACK_MARGIN_SECONDS"
        ],
    )
    assert relay_settings.ingestion_outbox_lease_seconds == 30
    assert relay_settings.ingestion_outbox_publish_timeout_seconds == 5
    assert relay_settings.ingestion_outbox_writeback_margin_seconds == 5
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


def test_compose_runs_object_write_reconciliation_as_an_independent_api_image_process() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    service = compose["services"]["object-write-reconciler"]

    assert service["image"] == "knowledgeos-api:local"
    assert service["command"] == [
        "uv",
        "run",
        "--no-sync",
        "python",
        "-m",
        "modules.document.object_write_reconciler",
    ]
    assert service["restart"] == "unless-stopped"
    assert service["depends_on"] == {
        "migrate": {"condition": "service_completed_successfully"},
        "postgres": {"condition": "service_healthy"},
        "minio-init": {"condition": "service_completed_successfully"},
    }
    assert "ports" not in service

    expected_environment = {
        "DATABASE_URL": (
            "postgresql+asyncpg://${POSTGRES_USER:?POSTGRES_USER must be set}:"
            "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD must be set}@postgres:5432/"
            "${POSTGRES_DB:?POSTGRES_DB must be set}"
        ),
        "OBJECT_STORAGE_ENDPOINT_URL": "http://minio:9000",
        "OBJECT_STORAGE_ACCESS_KEY": "${MINIO_ROOT_USER:?MINIO_ROOT_USER must be set}",
        "OBJECT_STORAGE_SECRET_KEY": ("${MINIO_ROOT_PASSWORD:?MINIO_ROOT_PASSWORD must be set}"),
        "OBJECT_STORAGE_BUCKET": ("${MINIO_DOCUMENTS_BUCKET:?MINIO_DOCUMENTS_BUCKET must be set}"),
        "OBJECT_STORAGE_REGION": "${OBJECT_STORAGE_REGION:-us-east-1}",
        "OBJECT_STORAGE_USE_SSL": "false",
        "OBJECT_STORAGE_TLS_VERIFY": "false",
        "OBJECT_WRITE_RECONCILER_POLL_SECONDS": ("${OBJECT_WRITE_RECONCILER_POLL_SECONDS:-2}"),
        "OBJECT_WRITE_RECONCILER_BATCH_SIZE": ("${OBJECT_WRITE_RECONCILER_BATCH_SIZE:-50}"),
        "OBJECT_WRITE_RECONCILER_LEASE_SECONDS": ("${OBJECT_WRITE_RECONCILER_LEASE_SECONDS:-30}"),
        "OBJECT_WRITE_RECONCILER_GRACE_SECONDS": ("${OBJECT_WRITE_RECONCILER_GRACE_SECONDS:-600}"),
        "OBJECT_WRITE_RECONCILER_RETRY_BASE_SECONDS": (
            "${OBJECT_WRITE_RECONCILER_RETRY_BASE_SECONDS:-5}"
        ),
        "OBJECT_WRITE_RECONCILER_RETRY_MAX_SECONDS": (
            "${OBJECT_WRITE_RECONCILER_RETRY_MAX_SECONDS:-900}"
        ),
        "OBJECT_WRITE_RECONCILER_MAX_FAILURES": ("${OBJECT_WRITE_RECONCILER_MAX_FAILURES:-20}"),
        "OBJECT_STORAGE_OPERATION_TIMEOUT_SECONDS": (
            "${OBJECT_STORAGE_OPERATION_TIMEOUT_SECONDS:-10}"
        ),
        "OBJECT_WRITE_RECONCILER_WRITEBACK_MARGIN_SECONDS": (
            "${OBJECT_WRITE_RECONCILER_WRITEBACK_MARGIN_SECONDS:-5}"
        ),
    }
    assert service["environment"] == expected_environment


def test_compose_gives_api_and_reconciler_the_same_object_write_safety_settings() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    api_environment = compose["services"]["api"]["environment"]
    reconciler_environment = compose["services"]["object-write-reconciler"]["environment"]
    shared_setting_names = {
        "OBJECT_WRITE_RECONCILER_POLL_SECONDS",
        "OBJECT_WRITE_RECONCILER_BATCH_SIZE",
        "OBJECT_WRITE_RECONCILER_LEASE_SECONDS",
        "OBJECT_WRITE_RECONCILER_GRACE_SECONDS",
        "OBJECT_WRITE_RECONCILER_RETRY_BASE_SECONDS",
        "OBJECT_WRITE_RECONCILER_RETRY_MAX_SECONDS",
        "OBJECT_WRITE_RECONCILER_MAX_FAILURES",
        "OBJECT_STORAGE_OPERATION_TIMEOUT_SECONDS",
        "OBJECT_WRITE_RECONCILER_WRITEBACK_MARGIN_SECONDS",
    }

    assert {name: api_environment.get(name) for name in shared_setting_names} == {
        name: reconciler_environment[name] for name in shared_setting_names
    }

    api_settings = Settings(
        **{
            name.lower(): api_environment[name].removeprefix("${").split(":-", 1)[1][:-1]
            for name in shared_setting_names
        }
    )
    reconciler_settings = Settings(
        **{
            name.lower(): reconciler_environment[name].removeprefix("${").split(":-", 1)[1][:-1]
            for name in shared_setting_names
        }
    )
    assert api_settings.model_dump(include={name.lower() for name in shared_setting_names}) == (
        reconciler_settings.model_dump(include={name.lower() for name in shared_setting_names})
    )


def test_isolated_compose_keeps_image_data_paths_on_tmpfs() -> None:
    compose = yaml.safe_load(TEST_COMPOSE_PATH.read_text(encoding="utf-8"))

    expected_mounts = {
        "postgres": [{"type": "tmpfs", "target": "/var/lib/postgresql/data"}],
        "redis": [{"type": "tmpfs", "target": "/data"}],
        "minio": [{"type": "tmpfs", "target": "/data"}],
        "qdrant": [{"type": "tmpfs", "target": "/qdrant/storage"}],
    }
    for service_name, mounts in expected_mounts.items():
        assert compose["services"][service_name]["volumes"] == mounts
        assert "tmpfs" not in compose["services"][service_name]
    assert "volumes" not in compose
