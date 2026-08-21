from datetime import UTC, datetime
from uuid import uuid4

import pytest

from stream_queue.events import EventValidationError, parse_event


def valid_fields(version: str = "1") -> dict[str, str]:
    fields = {
        "event_version": version,
        "event_type": "ingestion_job.queued",
        "job_id": str(uuid4()),
        "tenant_id": str(uuid4()),
        "document_id": str(uuid4()),
        "job_type": "ingest",
        "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "trace_id": "test-trace",
    }
    if version == "2":
        fields["security_level"] = "2"
    return fields


def test_v1_event_is_parsed_without_security_level() -> None:
    event = parse_event(valid_fields("1"))
    assert event.job_type == "ingest"
    assert event.security_level is None


def test_v1_event_rejects_v2_security_level_field() -> None:
    fields = valid_fields("1")
    fields["security_level"] = "1"
    with pytest.raises(EventValidationError):
        parse_event(fields)


@pytest.mark.parametrize("value", ["0", "3"])
def test_v2_event_requires_and_parses_security_level_boundaries(value: str) -> None:
    fields = valid_fields("2")
    fields["security_level"] = value
    assert parse_event(fields).security_level == int(value)


def test_v2_event_without_security_level_is_rejected() -> None:
    fields = valid_fields("2")
    del fields["security_level"]
    with pytest.raises(EventValidationError):
        parse_event(fields)


@pytest.mark.parametrize("value", ["-1", "4", "abc", "1.0"])
def test_v2_event_with_invalid_security_level_is_rejected(value: str) -> None:
    fields = valid_fields("2")
    fields["security_level"] = value
    with pytest.raises(EventValidationError):
        parse_event(fields)


def test_unknown_event_version_is_rejected() -> None:
    fields = valid_fields("2")
    fields["event_version"] = "3"
    with pytest.raises(EventValidationError):
        parse_event(fields)


@pytest.mark.parametrize("version", ["1", "2"])
def test_each_version_rejects_missing_contract_field(version: str) -> None:
    fields = valid_fields(version)
    del fields["trace_id"]
    with pytest.raises(EventValidationError):
        parse_event(fields)


@pytest.mark.parametrize(
    "change",
    [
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
