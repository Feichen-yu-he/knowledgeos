from uuid import uuid4

import pytest

from core.config import Settings
from modules.document.object_write import (
    RECONCILABLE_OBJECT_WRITE_STATES,
    UNRESOLVED_OBJECT_WRITE_STATES,
    DocumentObjectWriteIntent,
    ObjectWriteIdentity,
    ObjectWriteState,
)
from repositories.base import Base


def test_object_write_metadata_is_registered() -> None:
    table = Base.metadata.tables["document_object_write_intents"]

    assert table.c.state.type.enums == [state.value for state in ObjectWriteState]
    assert table.c.document_id.unique
    assert table.c.ingestion_job_id.unique
    assert table.c.object_key.unique
    assert table.c.last_error.type.length == 1000


def test_object_write_state_sets_keep_manual_review_unresolved_but_not_reconcilable() -> None:
    assert UNRESOLVED_OBJECT_WRITE_STATES == frozenset(
        {
            ObjectWriteState.RESERVED,
            ObjectWriteState.OBJECT_VERIFIED,
            ObjectWriteState.CLEANUP_PENDING,
            ObjectWriteState.MANUAL_REVIEW,
        }
    )
    assert RECONCILABLE_OBJECT_WRITE_STATES == frozenset(
        {
            ObjectWriteState.RESERVED,
            ObjectWriteState.OBJECT_VERIFIED,
            ObjectWriteState.CLEANUP_PENDING,
        }
    )


def test_object_write_identity_is_an_immutable_complete_reservation_snapshot() -> None:
    identity = ObjectWriteIdentity(
        intent_id=uuid4(),
        document_id=uuid4(),
        ingestion_job_id=uuid4(),
        tenant_id=uuid4(),
        knowledge_base_id=uuid4(),
        document_family_id=uuid4(),
        version=2,
        source_document_id=uuid4(),
        object_key="tenants/t/kb/k/documents/d/v2/file.pdf",
        expected_checksum="a" * 64,
        file_size_bytes=42,
        mime_type="application/pdf",
    )

    assert identity.version == 2
    assert identity.object_key.endswith("file.pdf")
    with pytest.raises(AttributeError):
        identity.version = 3  # type: ignore[misc]


def test_object_write_model_has_the_frozen_recovery_constraints_and_indexes() -> None:
    table = DocumentObjectWriteIntent.__table__
    constraint_names = {constraint.name for constraint in table.constraints}
    index_names = {index.name for index in table.indexes}

    assert {
        "uq_document_object_write_tenant_kb_family_version",
        "ck_document_object_write_version_positive",
        "ck_document_object_write_file_size_nonnegative",
        "ck_document_object_write_attempt_nonnegative",
        "ck_document_object_write_failure_nonnegative",
        "ck_document_object_write_failure_within_attempts",
        "ck_document_object_write_lease_consistency",
        "ck_document_object_write_terminal_timestamps",
    } <= constraint_names
    assert {
        "uq_document_object_write_unresolved_family",
        "ix_document_object_write_due",
        "ix_document_object_write_tenant_created",
        "ix_document_object_write_state_created",
    } <= index_names
    predicates = {
        index.name: str(index.dialect_options["postgresql"]["where"])
        for index in table.indexes
        if index.name
        in {"uq_document_object_write_unresolved_family", "ix_document_object_write_due"}
    }
    assert predicates["uq_document_object_write_unresolved_family"] == (
        "state IN ('reserved'::document_object_write_state, "
        "'object_verified'::document_object_write_state, "
        "'cleanup_pending'::document_object_write_state, "
        "'manual_review'::document_object_write_state)"
    )
    assert predicates["ix_document_object_write_due"] == (
        "state IN ('reserved'::document_object_write_state, "
        "'object_verified'::document_object_write_state, "
        "'cleanup_pending'::document_object_write_state)"
    )


def test_object_write_settings_require_safe_lease() -> None:
    with pytest.raises(ValueError, match="object write reconciler lease"):
        Settings(
            object_write_reconciler_lease_seconds=10,
            object_storage_operation_timeout_seconds=8,
            object_write_reconciler_writeback_margin_seconds=3,
        )


def test_object_write_lease_covers_delete_head_and_writeback_budget() -> None:
    with pytest.raises(ValueError, match="object write reconciler lease"):
        Settings(
            object_write_reconciler_lease_seconds=24,
            object_storage_operation_timeout_seconds=10,
            object_write_reconciler_writeback_margin_seconds=5,
        )


def test_object_write_grace_covers_the_maximum_inflight_writer_budget() -> None:
    with pytest.raises(ValueError, match="object write reconciler grace"):
        Settings(
            object_write_reconciler_grace_seconds=60,
            object_write_reconciler_lease_seconds=70,
            object_storage_operation_timeout_seconds=30,
            object_write_reconciler_writeback_margin_seconds=5,
        )


def test_object_write_retry_bounds_are_validated() -> None:
    with pytest.raises(ValueError, match="object write reconciler retry base"):
        Settings(
            object_write_reconciler_retry_base_seconds=11,
            object_write_reconciler_retry_max_seconds=10,
        )
