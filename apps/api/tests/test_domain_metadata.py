from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from modules import ALL_MODELS
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document, DocumentStatus
from modules.identity.models import Department, Role, User, UserRole
from modules.ingestion.models import IngestionJob, IngestionJobStatus
from modules.ingestion.outbox import IngestionJobOutbox
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseMember
from repositories.base import Base


def _unique_constraint_names(table_name: str) -> set[str]:
    return {
        constraint.name
        for constraint in Base.metadata.tables[table_name].constraints
        if isinstance(constraint, UniqueConstraint)
    }


def _check_constraint_names(table_name: str) -> set[str]:
    return {
        constraint.name
        for constraint in Base.metadata.tables[table_name].constraints
        if isinstance(constraint, CheckConstraint)
    }


def test_metadata_includes_all_domain_tables() -> None:
    assert len(ALL_MODELS) == 17
    assert set(Base.metadata.tables) == {
        "tenants",
        "users",
        "departments",
        "roles",
        "user_roles",
        "knowledge_bases",
        "knowledge_base_members",
        "documents",
        "document_chunks",
        "ingestion_jobs",
        "ingestion_job_outbox",
        "document_object_write_intents",
        "conversations",
        "messages",
        "rag_runs",
        "message_citations",
        "message_feedback",
    }
    for table_name in Base.metadata.tables:
        if table_name != "tenants":
            assert Base.metadata.tables[table_name].c.tenant_id.nullable is False

    timestamp_columns = {
        "tenants": ("created_at", "updated_at"),
        "users": ("created_at", "updated_at"),
        "departments": ("created_at", "updated_at"),
        "roles": ("created_at", "updated_at"),
        "user_roles": ("created_at",),
        "knowledge_bases": ("created_at", "updated_at"),
        "knowledge_base_members": ("created_at",),
        "documents": ("created_at", "updated_at", "deleted_at"),
        "document_chunks": ("created_at", "updated_at"),
        "ingestion_jobs": ("created_at", "started_at", "completed_at"),
        "ingestion_job_outbox": (
            "created_at",
            "next_attempt_at",
            "lease_expires_at",
            "first_published_at",
            "last_published_at",
            "completed_at",
            "last_attempt_at",
        ),
        "document_object_write_intents": (
            "created_at",
            "next_attempt_at",
            "lease_expires_at",
            "last_attempt_at",
            "object_verified_at",
            "referenced_at",
            "cleanup_after",
            "completed_at",
        ),
        "conversations": ("created_at", "updated_at"),
        "messages": ("created_at",),
        "rag_runs": ("created_at",),
        "message_citations": ("created_at",),
        "message_feedback": ("created_at", "updated_at"),
    }
    for table_name, column_names in timestamp_columns.items():
        for column_name in column_names:
            assert Base.metadata.tables[table_name].c[column_name].type.timezone is True


def test_tenant_scoped_unique_constraints_and_same_tenant_foreign_keys() -> None:
    assert {"uq_users_tenant_email", "uq_users_tenant_id"} <= _unique_constraint_names("users")
    assert {"uq_roles_tenant_code", "uq_roles_tenant_id"} <= _unique_constraint_names("roles")
    assert "uq_kb_members_tenant_kb_user" in _unique_constraint_names("knowledge_base_members")
    assert "uq_documents_tenant_kb_family_version" in _unique_constraint_names("documents")
    assert "uq_document_chunks_tenant_document_ordinal" in _unique_constraint_names(
        "document_chunks"
    )

    user_role_foreign_keys = {
        constraint.name
        for constraint in UserRole.__table__.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    }
    assert user_role_foreign_keys == {
        "fk_user_roles_role_same_tenant",
        "fk_user_roles_user_same_tenant",
    }

    code_index = next(
        index
        for index in Department.__table__.indexes
        if index.name == "uq_departments_tenant_code_when_present"
    )
    assert code_index.unique
    assert str(code_index.dialect_options["postgresql"]["where"]) == "code IS NOT NULL"


def test_document_and_ingestion_statuses_and_database_checks() -> None:
    assert Document.__table__.c.status.type.enums == [status.value for status in DocumentStatus]
    assert IngestionJob.__table__.c.status.type.enums == [
        status.value for status in IngestionJobStatus
    ]
    assert {
        "ck_documents_version_positive",
        "ck_documents_file_size_nonnegative",
        "ck_documents_soft_delete_consistency",
    } <= _check_constraint_names("documents")
    assert {
        "ck_ingestion_jobs_progress_range",
        "ck_ingestion_jobs_retry_count_nonnegative",
        "ck_ingestion_jobs_max_retries_nonnegative",
        "ck_ingestion_jobs_retry_count_within_max",
    } <= _check_constraint_names("ingestion_jobs")
    assert {
        "ck_ingestion_outbox_attempt_nonnegative",
        "ck_ingestion_outbox_failure_nonnegative",
        "ck_ingestion_outbox_failure_within_attempts",
        "ck_ingestion_outbox_lease_consistency",
        "ck_ingestion_outbox_publish_timestamps",
    } <= _check_constraint_names("ingestion_job_outbox")
    assert IngestionJobOutbox.__table__.c.last_error.type.length == 1000

    assert KnowledgeBase.__table__.c.tenant_id.nullable is False
    assert KnowledgeBaseMember.__table__.c.tenant_id.nullable is False
    assert User.__table__.c.tenant_id.nullable is False
    assert User.__table__.c.password_hash.nullable is True
    assert Role.__table__.c.tenant_id.nullable is False


def test_document_chunk_metadata_constraints_and_indexes() -> None:
    assert {
        "ck_document_chunks_ordinal_nonnegative",
        "ck_document_chunks_page_number_positive",
        "ck_document_chunks_char_start_nonnegative",
        "ck_document_chunks_char_end_nonnegative",
        "ck_document_chunks_char_range_valid",
    } <= _check_constraint_names("document_chunks")
    assert {index.name for index in DocumentChunk.__table__.indexes} >= {
        "ix_document_chunks_tenant_document",
        "ix_document_chunks_document_ordinal",
        "ix_document_chunks_parent_chunk_id",
    }
    document_foreign_keys = {
        constraint.name
        for constraint in DocumentChunk.__table__.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    }
    assert document_foreign_keys == {
        "fk_document_chunks_document_same_tenant",
        "fk_document_chunks_parent_same_tenant",
    }
