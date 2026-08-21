"""Prevent more than one active ingestion job per document (online-only).

This revision depends on live PostgreSQL catalog state and intentionally rejects
Alembic offline/as_sql execution before emitting any revision SQL.

Revision ID: 20260821_0011
Revises: 20260821_0010
Create Date: 2026-08-21 00:00:01
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision: str = "20260821_0011"
down_revision: str | Sequence[str] | None = "20260821_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX_NAME = "uq_ingestion_jobs_active_document"
_KEY_COLUMNS = ("tenant_id", "document_id")
_STATUS_TYPE_NAME = "ingestion_job_status"
_ONLINE_ONLY_ERROR = (
    "20260821_0011 depends on the live PostgreSQL catalog; run an online Alembic "
    "upgrade or downgrade. Do not manually execute incomplete offline output."
)
_DUPLICATE_ERROR = (
    "Cannot create uq_ingestion_jobs_active_document: duplicate active ingestion "
    "jobs exist. Resolve queued/running duplicates for each (tenant_id, document_id) "
    "pair before retrying; this migration does not modify or delete jobs."
)


@dataclass(frozen=True)
class _TargetTable:
    table_oid: int
    schema_oid: int
    schema_name: str
    table_name: str
    status_type_schema: str
    status_type_name: str


@dataclass(frozen=True)
class _IndexDefinition:
    index_oid: int
    table_oid: int
    is_unique: bool
    is_valid: bool
    key_column_count: int
    total_column_count: int
    column_names: tuple[str | None, ...]
    predicate_sql: str | None
    has_expressions: bool
    access_method: str


class _IndexState(Enum):
    MISSING = "missing"
    EXACT_VALID = "exact valid"
    EXACT_INVALID = "exact invalid"
    CONFLICT = "conflict"


def _require_online_mode() -> None:
    if op.get_context().as_sql:
        raise RuntimeError(_ONLINE_ONLY_ERROR)


def _resolve_target_table(bind: Connection) -> _TargetTable:
    row = (
        bind.execute(
            sa.text(
                """
                SELECT
                    table_relation.oid AS table_oid,
                    table_relation.relnamespace AS schema_oid,
                    table_namespace.nspname AS schema_name,
                    table_relation.relname AS table_name,
                    status_type_namespace.nspname AS status_type_schema,
                    status_type.typname AS status_type_name,
                    status_type.typtype AS status_type_kind
                FROM pg_catalog.pg_class AS table_relation
                JOIN pg_catalog.pg_namespace AS table_namespace
                  ON table_namespace.oid = table_relation.relnamespace
                JOIN pg_catalog.pg_attribute AS status_column
                  ON status_column.attrelid = table_relation.oid
                 AND status_column.attname = 'status'
                 AND status_column.attnum > 0
                 AND NOT status_column.attisdropped
                JOIN pg_catalog.pg_type AS status_type
                  ON status_type.oid = status_column.atttypid
                JOIN pg_catalog.pg_namespace AS status_type_namespace
                  ON status_type_namespace.oid = status_type.typnamespace
                WHERE table_relation.oid = to_regclass('ingestion_jobs')
                  AND table_relation.relkind IN ('r', 'p')
                """
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise RuntimeError(
            "20260821_0011 could not resolve a real ingestion_jobs table through "
            "PostgreSQL search_path; no migration SQL was executed."
        )
    if row["status_type_kind"] != "e" or row["status_type_name"] != _STATUS_TYPE_NAME:
        raise RuntimeError(
            "20260821_0011 requires ingestion_jobs.status to use the native "
            "PostgreSQL ingestion_job_status enum; no migration SQL was executed."
        )
    return _TargetTable(
        table_oid=int(row["table_oid"]),
        schema_oid=int(row["schema_oid"]),
        schema_name=str(row["schema_name"]),
        table_name=str(row["table_name"]),
        status_type_schema=str(row["status_type_schema"]),
        status_type_name=str(row["status_type_name"]),
    )


def _read_named_index(
    bind: Connection,
    target: _TargetTable,
) -> _IndexDefinition | None:
    row = (
        bind.execute(
            sa.text(
                """
                SELECT
                    index_relation.oid AS index_oid,
                    index_metadata.indrelid AS table_oid,
                    index_metadata.indisunique AS is_unique,
                    index_metadata.indisvalid AS is_valid,
                    index_metadata.indnkeyatts AS key_column_count,
                    index_metadata.indnatts AS total_column_count,
                    ARRAY(
                        SELECT indexed_attribute.attname
                        FROM unnest(index_metadata.indkey) WITH ORDINALITY
                          AS indexed_key(attribute_number, position)
                        LEFT JOIN pg_catalog.pg_attribute AS indexed_attribute
                          ON indexed_attribute.attrelid = index_metadata.indrelid
                         AND indexed_attribute.attnum = indexed_key.attribute_number
                        ORDER BY indexed_key.position
                    ) AS column_names,
                    pg_catalog.pg_get_expr(
                        index_metadata.indpred,
                        index_metadata.indrelid,
                        FALSE
                    ) AS predicate_sql,
                    index_metadata.indexprs IS NOT NULL AS has_expressions,
                    access_method.amname AS access_method
                FROM pg_catalog.pg_class AS index_relation
                JOIN pg_catalog.pg_namespace AS index_namespace
                  ON index_namespace.oid = index_relation.relnamespace
                JOIN pg_catalog.pg_index AS index_metadata
                  ON index_metadata.indexrelid = index_relation.oid
                JOIN pg_catalog.pg_am AS access_method
                  ON access_method.oid = index_relation.relam
                WHERE index_namespace.oid = :schema_oid
                  AND index_relation.relname = :index_name
                  AND index_relation.relkind = 'i'
                """
            ),
            {"schema_oid": target.schema_oid, "index_name": _INDEX_NAME},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return _IndexDefinition(
        index_oid=int(row["index_oid"]),
        table_oid=int(row["table_oid"]),
        is_unique=bool(row["is_unique"]),
        is_valid=bool(row["is_valid"]),
        key_column_count=int(row["key_column_count"]),
        total_column_count=int(row["total_column_count"]),
        column_names=tuple(row["column_names"]),
        predicate_sql=row["predicate_sql"],
        has_expressions=bool(row["has_expressions"]),
        access_method=str(row["access_method"]),
    )


def _quote_identifier(bind: Connection, identifier: str) -> str:
    return bind.dialect.identifier_preparer.quote_identifier(identifier)


def _qualified_identifier(bind: Connection, schema: str, identifier: str) -> str:
    return f"{_quote_identifier(bind, schema)}.{_quote_identifier(bind, identifier)}"


def _qualified_enum_type(bind: Connection, target: _TargetTable) -> str:
    return _qualified_identifier(
        bind,
        target.status_type_schema,
        target.status_type_name,
    )


def _expected_predicate_sql(bind: Connection, target: _TargetTable) -> str:
    enum_type = _qualified_enum_type(bind, target)
    return f"{_quote_identifier(bind, 'status')} IN ('queued'::{enum_type}, 'running'::{enum_type})"


def _predicate_is_equivalent(
    bind: Connection,
    target: _TargetTable,
    predicate_sql: str | None,
) -> bool:
    if predicate_sql is None:
        return False

    enum_type = _qualified_enum_type(bind, target)
    expected_predicate = _expected_predicate_sql(bind, target)
    comparison_sql = sa.text(
        f"""
        WITH candidate_statuses ({_quote_identifier(bind, "status")}) AS (
            SELECT unnest(pg_catalog.enum_range(NULL::{enum_type}))
            UNION ALL
            SELECT NULL::{enum_type}
        )
        SELECT COALESCE(
            bool_and(
                (({predicate_sql}) IS TRUE) =
                (({expected_predicate}) IS TRUE)
            ),
            FALSE
        )
        FROM candidate_statuses
        """
    )
    try:
        with bind.begin_nested():
            return bool(bind.execute(comparison_sql).scalar_one())
    except sa.exc.DBAPIError:
        return False


def _classify_index(
    bind: Connection,
    target: _TargetTable,
    existing: _IndexDefinition | None,
) -> tuple[_IndexState, str | None]:
    if existing is None:
        return _IndexState.MISSING, None
    if existing.table_oid != target.table_oid:
        return _IndexState.CONFLICT, "the same-name index belongs to a different table"
    if not existing.is_unique:
        return _IndexState.CONFLICT, "the same-name index is not unique"
    if existing.key_column_count != 2 or existing.total_column_count != 2:
        return (
            _IndexState.CONFLICT,
            "the same-name index has unexpected key/include columns",
        )
    if existing.has_expressions or existing.column_names != _KEY_COLUMNS:
        return _IndexState.CONFLICT, "the same-name index has different key columns"
    if existing.access_method != "btree":
        return _IndexState.CONFLICT, "the same-name index uses a different access method"
    if not _predicate_is_equivalent(bind, target, existing.predicate_sql):
        return _IndexState.CONFLICT, "the same-name index has a different predicate"
    if existing.is_valid:
        return _IndexState.EXACT_VALID, None
    return _IndexState.EXACT_INVALID, None


def _has_active_duplicates(bind: Connection, target: _TargetTable) -> bool:
    table = _qualified_identifier(bind, target.schema_name, target.table_name)
    predicate = _expected_predicate_sql(bind, target)
    tenant_id = _quote_identifier(bind, "tenant_id")
    document_id = _quote_identifier(bind, "document_id")
    return bool(
        bind.execute(
            sa.text(
                f"""
                SELECT EXISTS (
                    SELECT 1
                    FROM {table}
                    WHERE {predicate}
                    GROUP BY {tenant_id}, {document_id}
                    HAVING COUNT(*) > 1
                )
                """
            )
        ).scalar_one()
    )


def _create_index_sql(bind: Connection, target: _TargetTable) -> sa.TextClause:
    index_name = _quote_identifier(bind, _INDEX_NAME)
    table = _qualified_identifier(bind, target.schema_name, target.table_name)
    columns = ", ".join(_quote_identifier(bind, column) for column in _KEY_COLUMNS)
    predicate = _expected_predicate_sql(bind, target)
    return sa.text(
        f"CREATE UNIQUE INDEX CONCURRENTLY {index_name} ON {table} ({columns}) WHERE {predicate}"
    )


def _drop_index_sql(bind: Connection, target: _TargetTable) -> sa.TextClause:
    index = _qualified_identifier(bind, target.schema_name, _INDEX_NAME)
    return sa.text(f"DROP INDEX CONCURRENTLY {index}")


def _raise_conflict(reason: str | None) -> None:
    raise RuntimeError(
        f"20260821_0011 found a conflicting {_INDEX_NAME}: {reason}. "
        "The migration did not DROP or modify the existing index; resolve the "
        "catalog conflict explicitly before retrying."
    )


def upgrade() -> None:
    _require_online_mode()
    bind = op.get_bind()
    target = _resolve_target_table(bind)
    existing = _read_named_index(bind, target)
    state, conflict_reason = _classify_index(bind, target, existing)

    if state is _IndexState.CONFLICT:
        _raise_conflict(conflict_reason)
    if state is _IndexState.EXACT_VALID:
        return
    if _has_active_duplicates(bind, target):
        raise RuntimeError(_DUPLICATE_ERROR)
    if state is _IndexState.EXACT_INVALID:
        with op.get_context().autocommit_block():
            op.execute(_drop_index_sql(bind, target))
    with op.get_context().autocommit_block():
        op.execute(_create_index_sql(bind, target))


def downgrade() -> None:
    _require_online_mode()
    bind = op.get_bind()
    target = _resolve_target_table(bind)
    existing = _read_named_index(bind, target)
    state, conflict_reason = _classify_index(bind, target, existing)

    if state is _IndexState.MISSING:
        return
    if state is _IndexState.CONFLICT:
        _raise_conflict(conflict_reason)
    with op.get_context().autocommit_block():
        op.execute(_drop_index_sql(bind, target))
