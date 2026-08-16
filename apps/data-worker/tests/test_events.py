from datetime import UTC, datetime
from uuid import uuid4

import pytest

from stream_queue.events import EventValidationError, parse_event


def valid_fields() -> dict[str, str]:
    return {
        "event_version": "1",
        "event_type": "ingestion_job.queued",
        "job_id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "document_id": str(uuid4()),
        "job_type": "ingest",
        "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "trace_id": "test-trace",
    }


def test_valid_event_is_parsed() -> None:
    assert parse_event(valid_fields()).job_type == "ingest"


@pytest.mark.parametrize(
    "change",
    [
        {"event_version": "2"},
        {"event_type": "other"},
        {"job_id": "not-a-uuid"},
        {"occurred_at": "not-a-date"},
        {"trace_id": ""},
        {"extra": "forbidden"},
    ],
)
def test_invalid_event_is_rejected(change: dict[str, str]) -> None:
    fields = valid_fields()
    fields.update(change)
    with pytest.raises(EventValidationError):
        parse_event(fields)
