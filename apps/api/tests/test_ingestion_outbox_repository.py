from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from modules.ingestion.outbox_repository import PostgresOutboxRepository


class ResultWithRowcount:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount

    def all(self) -> list[tuple[object, ...]]:
        return []


class AggregateResult:
    def one(self) -> tuple[int, int, int, None]:
        return 0, 0, 0, None


class ReturnedRows:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows

    def all(self) -> list[tuple[object, ...]]:
        return self.rows


class AsyncSessionContext:
    def __init__(self, session: object) -> None:
        self.session = session

    async def __aenter__(self) -> object:
        return self.session

    async def __aexit__(self, *_: object) -> None:
        return None


class StatementSession:
    def __init__(self, *, rowcount: int = 0) -> None:
        self.executed: list[object] = []
        self.rowcount = rowcount

    async def execute(self, statement: object) -> ResultWithRowcount:
        self.executed.append(statement)
        return ResultWithRowcount(self.rowcount)


class MetricsSession:
    def __init__(self) -> None:
        self.last_error_statement: object | None = None

    async def execute(self, _: object) -> AggregateResult:
        return AggregateResult()

    async def scalar(self, statement: object) -> None:
        self.last_error_statement = statement
        return None


class ClaimSession:
    def __init__(self, row: tuple[object, ...]) -> None:
        self.row = row
        self.claim_statement: object | None = None

    async def execute(self, statement: object) -> ReturnedRows:
        self.claim_statement = statement
        return ReturnedRows([self.row])


class StatementSessionFactory:
    def __init__(self, session: object) -> None:
        self.session = session

    def begin(self) -> AsyncSessionContext:
        return AsyncSessionContext(self.session)

    def __call__(self) -> AsyncSessionContext:
        return AsyncSessionContext(self.session)


@pytest.mark.asyncio
async def test_mark_completed_sql_preserves_a_nonexpired_active_lease() -> None:
    session = StatementSession()
    repository = PostgresOutboxRepository(StatementSessionFactory(session))  # type: ignore[arg-type]

    await repository.mark_completed()

    update_sql = str(session.executed[0].compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "clock_timestamp()" in update_sql
    assert "ingestion_job_outbox.lease_owner IS NULL" in update_sql
    assert "ingestion_job_outbox.lease_expires_at <=" in update_sql


@pytest.mark.asyncio
async def test_metrics_last_error_sql_only_reads_uncompleted_backlog() -> None:
    session = MetricsSession()
    repository = PostgresOutboxRepository(StatementSessionFactory(session))  # type: ignore[arg-type]

    metrics = await repository.metrics()

    assert metrics.last_error is None
    assert session.last_error_statement is not None
    last_error_sql = str(
        session.last_error_statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
    )
    assert "ingestion_job_outbox.completed_at IS NULL" in last_error_sql


@pytest.mark.asyncio
async def test_record_published_returns_false_when_no_active_lease_row_is_updated() -> None:
    session = StatementSession(rowcount=0)
    repository = PostgresOutboxRepository(StatementSessionFactory(session))  # type: ignore[arg-type]

    recorded = await repository.record_published(
        job_id=uuid4(),
        owner="relay-a",
        republish_delay_seconds=60,
        stream_id="10-0",
    )

    assert recorded is False


@pytest.mark.asyncio
async def test_record_failed_returns_true_when_the_active_lease_row_is_updated() -> None:
    session = StatementSession(rowcount=1)
    repository = PostgresOutboxRepository(StatementSessionFactory(session))  # type: ignore[arg-type]

    recorded = await repository.record_failed(
        job_id=uuid4(),
        owner="relay-a",
        retry_delay_seconds=2,
        error="IngestionQueueError: unavailable",
    )

    assert recorded is True


@pytest.mark.asyncio
async def test_claim_due_derives_due_and_lease_times_from_the_database_clock() -> None:
    job_id = uuid4()
    session = ClaimSession((job_id, {"job_id": str(job_id)}, 0))
    repository = PostgresOutboxRepository(StatementSessionFactory(session))  # type: ignore[arg-type]

    claimed = await repository.claim_due(
        owner="relay-database-clock",
        lease_seconds=30,
        batch_size=1,
    )

    assert [item.job_id for item in claimed] == [job_id]
    assert session.claim_statement is not None
    claim_sql = str(
        session.claim_statement.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
    )
    assert "clock_timestamp()" in claim_sql
    assert "FOR UPDATE OF ingestion_job_outbox, ingestion_jobs SKIP LOCKED" in claim_sql
    assert "ingestion_job_outbox.next_attempt_at <=" in claim_sql
    assert "ingestion_job_outbox.lease_expires_at <=" in claim_sql
