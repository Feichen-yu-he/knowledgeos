from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from modules.document.service import DocumentNotFoundError, retry_document_ingestion
from modules.ingestion.models import IngestionJob, IngestionJobType
from modules.ingestion.outbox import (
    INGESTION_EVENT_VERSION,
    INGESTION_QUEUED_EVENT_TYPE,
    IngestionJobOutbox,
    build_ingestion_outbox,
    recovery_trace_id,
    stage_ingestion_outbox,
)


class RecordingSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, entity: object) -> None:
        self.added.append(entity)


class CapturingScalarSession:
    def __init__(self) -> None:
        self.statements: list[object] = []

    async def scalar(self, statement: object) -> None:
        self.statements.append(statement)
        return None


def test_build_outbox_snapshots_the_complete_v2_event() -> None:
    job_id = uuid4()
    tenant_id = uuid4()
    document_id = uuid4()
    occurred_at = datetime(2026, 8, 21, 9, 30, tzinfo=UTC)
    job = IngestionJob(
        id=job_id,
        tenant_id=tenant_id,
        document_id=document_id,
        job_type=IngestionJobType.REPROCESS,
    )

    outbox = build_ingestion_outbox(
        job=job,
        security_level=2,
        trace_id="request-trace",
        occurred_at=occurred_at,
    )

    assert outbox.job_id == job_id
    assert outbox.tenant_id == tenant_id
    assert outbox.payload == {
        "event_version": INGESTION_EVENT_VERSION,
        "event_type": INGESTION_QUEUED_EVENT_TYPE,
        "job_id": str(job_id),
        "tenant_id": str(tenant_id),
        "document_id": str(document_id),
        "job_type": "reprocess",
        "security_level": "2",
        "occurred_at": "2026-08-21T09:30:00Z",
        "trace_id": "request-trace",
    }
    assert outbox.next_attempt_at == occurred_at


def test_recovery_trace_id_is_stable_and_safe_for_the_event_contract() -> None:
    job_id = uuid4()

    first = recovery_trace_id(job_id)
    second = recovery_trace_id(job_id)

    assert first == second == f"ingestion-outbox-recovery:{job_id}"
    assert len(first) <= 255


def test_stage_outbox_adds_one_durable_fact_to_the_business_transaction() -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=uuid4(),
        document_id=uuid4(),
        job_type=IngestionJobType.DELETE,
    )
    session = RecordingSession()

    outbox = stage_ingestion_outbox(
        session,  # type: ignore[arg-type]
        job=job,
        security_level=3,
        trace_id="delete-trace",
        occurred_at=datetime(2026, 8, 21, 10, 0, tzinfo=UTC),
    )

    assert session.added == [outbox]
    assert isinstance(outbox, IngestionJobOutbox)
    assert outbox.payload["job_type"] == "delete"


def test_outbox_normalizes_trace_ids_to_the_v2_contract_boundary() -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=uuid4(),
        document_id=uuid4(),
        job_type=IngestionJobType.INGEST,
    )
    occurred_at = datetime(2026, 8, 21, 10, 30, tzinfo=UTC)

    long_trace = build_ingestion_outbox(
        job=job,
        security_level=1,
        trace_id=f"  {'x' * 300}  ",
        occurred_at=occurred_at,
    )
    blank_trace = build_ingestion_outbox(
        job=job,
        security_level=1,
        trace_id="   ",
        occurred_at=occurred_at,
    )

    assert long_trace.payload["trace_id"] == "x" * 255
    assert blank_trace.payload["trace_id"] == recovery_trace_id(job.id)


@pytest.mark.asyncio
async def test_manual_retry_locks_the_document_before_checking_eligibility() -> None:
    session = CapturingScalarSession()
    tenant_id = uuid4()
    current_user = SimpleNamespace(auth=SimpleNamespace(tenant_id=tenant_id))

    with pytest.raises(DocumentNotFoundError):
        await retry_document_ingestion(
            session,  # type: ignore[arg-type]
            current_user=current_user,  # type: ignore[arg-type]
            document_id=uuid4(),
        )

    statement = session.statements[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "FOR UPDATE" in sql
