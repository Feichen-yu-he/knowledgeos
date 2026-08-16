"""Strict semantic validation for the immutable ingestion-event v1 contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


class EventValidationError(ValueError):
    """The Stream entry cannot safely route a database action."""


@dataclass(frozen=True, slots=True)
class IngestionEvent:
    job_id: UUID
    tenant_id: UUID
    document_id: UUID
    job_type: str
    occurred_at: datetime
    trace_id: str


_FIELDS = {
    "event_version",
    "event_type",
    "job_id",
    "tenant_id",
    "document_id",
    "job_type",
    "occurred_at",
    "trace_id",
}
_JOB_TYPES = {"ingest", "reprocess", "delete"}


def parse_event(fields: dict[str, str]) -> IngestionEvent:
    """Validate all v1 fields, including UUID and RFC3339 timestamp semantics."""
    if set(fields) != _FIELDS:
        raise EventValidationError("event fields do not exactly match ingestion-event v1")
    if fields["event_version"] != "1" or fields["event_type"] != "ingestion_job.queued":
        raise EventValidationError("unsupported event version or type")
    if fields["job_type"] not in _JOB_TYPES:
        raise EventValidationError("unsupported job type")
    trace_id = fields["trace_id"]
    if not trace_id or len(trace_id) > 255:
        raise EventValidationError("trace_id must contain 1 to 255 characters")
    try:
        occurred_at = datetime.fromisoformat(fields["occurred_at"].replace("Z", "+00:00"))
        event = IngestionEvent(
            job_id=UUID(fields["job_id"]),
            tenant_id=UUID(fields["tenant_id"]),
            document_id=UUID(fields["document_id"]),
            job_type=fields["job_type"],
            occurred_at=occurred_at,
            trace_id=trace_id,
        )
    except (KeyError, ValueError) as error:
        raise EventValidationError("event contains invalid UUID or RFC3339 timestamp") from error
    if event.occurred_at.tzinfo is None or event.occurred_at.utcoffset() is None:
        raise EventValidationError("occurred_at must include a timezone")
    return event
