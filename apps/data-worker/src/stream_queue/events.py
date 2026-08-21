"""Strict semantic validation for immutable ingestion-event v1 and v2 contracts."""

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
    security_level: int | None = None


_V1_FIELDS = {
    "event_version",
    "event_type",
    "job_id",
    "tenant_id",
    "document_id",
    "job_type",
    "occurred_at",
    "trace_id",
}
_V2_FIELDS = _V1_FIELDS | {"security_level"}
_FIELDS_BY_VERSION = {"1": _V1_FIELDS, "2": _V2_FIELDS}
_JOB_TYPES = {"ingest", "reprocess", "delete"}


def parse_event(fields: dict[str, str]) -> IngestionEvent:
    """Validate exactly the fields and semantics defined by the declared event version."""
    version = fields.get("event_version")
    expected_fields = _FIELDS_BY_VERSION.get(version or "")
    if expected_fields is None:
        raise EventValidationError("unsupported event version")
    if set(fields) != expected_fields:
        raise EventValidationError(f"event fields do not exactly match ingestion-event v{version}")
    if fields["event_type"] != "ingestion_job.queued":
        raise EventValidationError("unsupported event type")
    if fields["job_type"] not in _JOB_TYPES:
        raise EventValidationError("unsupported job type")
    trace_id = fields["trace_id"]
    if not trace_id or len(trace_id) > 255:
        raise EventValidationError("trace_id must contain 1 to 255 characters")
    security_level: int | None = None
    if version == "2":
        raw_security_level = fields["security_level"]
        if raw_security_level not in {"0", "1", "2", "3"}:
            raise EventValidationError("security_level must be an integer between 0 and 3")
        security_level = int(raw_security_level)
    try:
        occurred_at = datetime.fromisoformat(fields["occurred_at"].replace("Z", "+00:00"))
        event = IngestionEvent(
            job_id=UUID(fields["job_id"]),
            tenant_id=UUID(fields["tenant_id"]),
            document_id=UUID(fields["document_id"]),
            job_type=fields["job_type"],
            occurred_at=occurred_at,
            trace_id=trace_id,
            security_level=security_level,
        )
    except (KeyError, ValueError) as error:
        raise EventValidationError("event contains invalid UUID or RFC3339 timestamp") from error
    if event.occurred_at.tzinfo is None or event.occurred_at.utcoffset() is None:
        raise EventValidationError("occurred_at must include a timezone")
    return event
