"""Document upload, object persistence, and ingestion-job creation orchestration."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas.document import (
    DeletedDocumentResponse,
    DocumentListItemResponse,
    DocumentResponse,
    IngestionJobResponse,
    LatestIngestionJobResponse,
    UploadedDocumentResponse,
)
from clients.ingestion_queue import IngestionQueue, IngestionQueueError, get_ingestion_queue
from clients.object_storage import ObjectStorageClient, ObjectStorageError
from core.config import Settings
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.identity.auth_service import CurrentUser
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)
from modules.knowledge_base.service import (
    KnowledgeBaseForbiddenError,
    KnowledgeBaseNotFoundError,
    has_tenant_management_role,
)

logger = logging.getLogger(__name__)

ALLOWED_DOCUMENT_TYPES: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf"}),
    ".docx": frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/octet-stream",
        }
    ),
    ".md": frozenset({"text/markdown", "text/plain", "application/octet-stream"}),
    ".markdown": frozenset({"text/markdown", "text/plain", "application/octet-stream"}),
    ".txt": frozenset({"text/plain", "application/octet-stream"}),
}

_CANONICAL_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
}


class DocumentValidationError(ValueError):
    """Raised when a multipart upload cannot become a valid document."""


class DocumentNotFoundError(LookupError):
    """Raised for unavailable, cross-tenant, or hidden documents."""


class DocumentRetryConflictError(ValueError):
    """Raised when a document is not eligible for a new reprocessing task."""


class DocumentDeleteConflictError(ValueError):
    """Raised when an in-flight document cannot safely transition to deleted."""


class DocumentVersionConflictError(ValueError):
    """Raised when a document cannot safely accept a replacement version."""


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    original_filename: str
    safe_filename: str
    mime_type: str
    content: bytes
    checksum: str


async def validate_upload(
    *, filename: str | None, content_type: str | None, content: bytes, settings: Settings
) -> ValidatedUpload:
    """Validate Sprint 0 formats and calculate the fixed SHA-256 document checksum."""
    if not filename:
        raise DocumentValidationError("A file name is required")

    original_filename = Path(filename).name.strip()
    if not original_filename or len(original_filename) > 512:
        raise DocumentValidationError("File name is invalid")
    safe_filename = _safe_filename(original_filename)
    suffix = Path(safe_filename).suffix.lower()
    allowed_mime_types = ALLOWED_DOCUMENT_TYPES.get(suffix)
    if allowed_mime_types is None:
        raise DocumentValidationError("Only PDF, DOCX, Markdown, and TXT files are supported")
    if not content:
        raise DocumentValidationError("Empty files are not supported")
    if len(content) > settings.document_upload_max_bytes:
        raise DocumentValidationError("File exceeds the configured upload size limit")

    normalized_content_type = (content_type or "application/octet-stream").split(";", 1)[0].lower()
    if normalized_content_type not in allowed_mime_types:
        raise DocumentValidationError("File MIME type does not match the supported format")
    mime_type = _canonical_mime_type(suffix, normalized_content_type)
    return ValidatedUpload(
        original_filename=original_filename,
        safe_filename=safe_filename,
        mime_type=mime_type,
        content=content,
        checksum=hashlib.sha256(content).hexdigest(),
    )


async def upload_document(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
    upload: ValidatedUpload,
    object_storage: ObjectStorageClient,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
    ingestion_queue: IngestionQueue | None = None,
) -> UploadedDocumentResponse:
    """Store an object then atomically persist its document metadata and queued ingest job."""
    knowledge_base, member_role = await _get_visible_knowledge_base(
        session, current_user=current_user, knowledge_base_id=knowledge_base_id
    )
    if not _can_upload(current_user=current_user, member_role=member_role):
        raise KnowledgeBaseForbiddenError

    owner = _normalize_governance_owner(owner)
    _validate_governance_dates(effective_date, expiry_date)

    document_id = uuid4()
    document_family_id = uuid4()
    object_key = build_document_object_key(
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base.id,
        document_id=document_id,
        version=1,
        safe_filename=upload.safe_filename,
    )
    try:
        await object_storage.put_bytes(
            key=object_key, content=upload.content, content_type=upload.mime_type
        )
    except ObjectStorageError:
        logger.exception(
            "document_object_upload_failed trace_id=%s tenant_id=%s knowledge_base_id=%s",
            current_user.auth.trace_id,
            current_user.auth.tenant_id,
            knowledge_base_id,
        )
        raise

    document = Document(
        id=document_id,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base.id,
        document_family_id=document_family_id,
        version=1,
        is_current=True,
        status=DocumentStatus.UPLOADED,
        source_type=DocumentSourceType.UPLOAD,
        original_filename=upload.original_filename,
        object_key=object_key,
        mime_type=upload.mime_type,
        file_size_bytes=len(upload.content),
        # Sprint 0 stores the lowercase SHA-256 digest in the legacy checksum field.
        checksum=upload.checksum,
        created_by_user_id=current_user.auth.user_id,
        security_level=security_level,
        owner=owner,
        effective_date=effective_date,
        expiry_date=expiry_date,
    )
    job = IngestionJob(
        tenant_id=current_user.auth.tenant_id,
        document_id=document.id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.QUEUED,
        current_stage="uploaded",
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    try:
        session.add_all([document, job])
        await session.flush()
        await session.commit()
    except Exception as error:
        await session.rollback()
        await _compensate_object_upload(
            object_storage=object_storage,
            object_key=object_key,
            current_user=current_user,
            cause=error,
        )
        raise

    await _publish_queued_job(
        ingestion_queue=ingestion_queue or get_ingestion_queue(),
        job=job,
        current_user=current_user,
        security_level=document.security_level,
    )

    return UploadedDocumentResponse(
        document=_to_document_response(document), ingestion_job=_to_ingestion_job_response(job)
    )


async def create_document_version(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    document_id: UUID,
    upload: ValidatedUpload,
    object_storage: ObjectStorageClient,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
    ingestion_queue: IngestionQueue | None = None,
) -> UploadedDocumentResponse:
    """Upload a non-current replacement that becomes current only after worker finalization.

    The current version remains the sole retrievable version while the candidate is queued or
    processing.  A failed candidate deliberately stays in history as non-current evidence of the
    attempt and can be retried or replaced by a later version.
    """
    source = await session.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.tenant_id == current_user.auth.tenant_id,
        )
        .with_for_update()
    )
    if source is None:
        raise DocumentNotFoundError
    _, member_role = await _get_visible_knowledge_base(
        session,
        current_user=current_user,
        knowledge_base_id=source.knowledge_base_id,
    )
    if not _can_upload(current_user=current_user, member_role=member_role):
        raise KnowledgeBaseForbiddenError

    # Governance metadata is inherited from the current version unless the request
    # supplies a value (or an explicit blank owner, which clears it).
    owner = source.owner if owner is None else _normalize_governance_owner(owner)
    effective_date = source.effective_date if effective_date is None else effective_date
    expiry_date = source.expiry_date if expiry_date is None else expiry_date
    _validate_governance_dates(effective_date, expiry_date)

    if not source.is_current:
        raise DocumentVersionConflictError("Only the current document version can be replaced")
    if source.status not in {DocumentStatus.READY, DocumentStatus.FAILED}:
        raise DocumentVersionConflictError("Document is not eligible for a replacement version")

    family_documents = list(
        (
            await session.scalars(
                select(Document)
                .where(
                    Document.tenant_id == source.tenant_id,
                    Document.knowledge_base_id == source.knowledge_base_id,
                    Document.document_family_id == source.document_family_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if any(
        not item.is_current and item.status in {DocumentStatus.UPLOADED, DocumentStatus.PROCESSING}
        for item in family_documents
    ):
        raise DocumentVersionConflictError("A replacement version is already being processed")

    next_version = max(item.version for item in family_documents) + 1
    replacement_id = uuid4()
    object_key = build_document_object_key(
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=source.knowledge_base_id,
        document_id=replacement_id,
        version=next_version,
        safe_filename=upload.safe_filename,
    )
    try:
        await object_storage.put_bytes(
            key=object_key, content=upload.content, content_type=upload.mime_type
        )
    except ObjectStorageError:
        logger.exception(
            "document_version_object_upload_failed trace_id=%s tenant_id=%s document_id=%s",
            current_user.auth.trace_id,
            current_user.auth.tenant_id,
            source.id,
        )
        raise

    replacement = Document(
        id=replacement_id,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=source.knowledge_base_id,
        document_family_id=source.document_family_id,
        version=next_version,
        is_current=False,
        status=DocumentStatus.UPLOADED,
        source_type=DocumentSourceType.UPLOAD,
        original_filename=upload.original_filename,
        object_key=object_key,
        mime_type=upload.mime_type,
        file_size_bytes=len(upload.content),
        checksum=upload.checksum,
        created_by_user_id=current_user.auth.user_id,
        security_level=security_level,
        owner=owner,
        effective_date=effective_date,
        expiry_date=expiry_date,
    )
    job = IngestionJob(
        tenant_id=current_user.auth.tenant_id,
        document_id=replacement.id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.QUEUED,
        current_stage="uploaded",
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    try:
        session.add_all([replacement, job])
        await session.flush()
        await session.commit()
    except Exception as error:
        await session.rollback()
        await _compensate_object_upload(
            object_storage=object_storage,
            object_key=object_key,
            current_user=current_user,
            cause=error,
        )
        raise

    await _publish_queued_job(
        ingestion_queue=ingestion_queue or get_ingestion_queue(),
        job=job,
        current_user=current_user,
        security_level=replacement.security_level,
    )
    return UploadedDocumentResponse(
        document=_to_document_response(replacement), ingestion_job=_to_ingestion_job_response(job)
    )


async def list_documents(
    session: AsyncSession, *, current_user: CurrentUser, knowledge_base_id: UUID
) -> list[DocumentListItemResponse]:
    """List all document states in a visible knowledge base with their newest task summary."""
    await _get_visible_knowledge_base(
        session, current_user=current_user, knowledge_base_id=knowledge_base_id
    )
    latest_job_id = (
        select(IngestionJob.id)
        .where(
            IngestionJob.tenant_id == current_user.auth.tenant_id,
            IngestionJob.document_id == Document.id,
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .limit(1)
        .correlate(Document)
        .scalar_subquery()
    )
    statement = (
        select(Document, IngestionJob)
        .outerjoin(
            IngestionJob,
            and_(
                IngestionJob.id == latest_job_id,
                IngestionJob.tenant_id == Document.tenant_id,
            ),
        )
        .where(
            Document.tenant_id == current_user.auth.tenant_id,
            Document.knowledge_base_id == knowledge_base_id,
            Document.status != DocumentStatus.DELETED,
        )
        .order_by(Document.document_family_id, Document.version.desc(), Document.created_at.desc())
    )
    return [
        DocumentListItemResponse(
            **_to_document_response(document).model_dump(),
            latest_ingestion_job=_to_latest_ingestion_job_response(job) if job else None,
        )
        for document, job in (await session.execute(statement)).all()
    ]


async def retry_document_ingestion(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    document_id: UUID,
    ingestion_queue: IngestionQueue | None = None,
) -> IngestionJobResponse:
    """Append a reprocess task only when the current failed document's latest task also failed."""
    document = await session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.tenant_id == current_user.auth.tenant_id,
        )
    )
    if document is None:
        raise DocumentNotFoundError
    _, member_role = await _get_visible_knowledge_base(
        session,
        current_user=current_user,
        knowledge_base_id=document.knowledge_base_id,
    )
    if not _can_upload(current_user=current_user, member_role=member_role):
        raise KnowledgeBaseForbiddenError

    latest_job = await session.scalar(
        select(IngestionJob)
        .where(
            IngestionJob.tenant_id == current_user.auth.tenant_id,
            IngestionJob.document_id == document.id,
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .limit(1)
    )
    if document.status is not DocumentStatus.FAILED or latest_job is None:
        raise DocumentRetryConflictError("Document is not eligible for retry")
    if latest_job.status is not IngestionJobStatus.FAILED:
        raise DocumentRetryConflictError("Document is not eligible for retry")

    retry_job = IngestionJob(
        tenant_id=current_user.auth.tenant_id,
        document_id=document.id,
        job_type=IngestionJobType.REPROCESS,
        status=IngestionJobStatus.QUEUED,
        current_stage="uploaded",
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    try:
        document.status = DocumentStatus.UPLOADED
        document.failure_reason = None
        session.add(retry_job)
        await session.flush()
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await _publish_queued_job(
        ingestion_queue=ingestion_queue or get_ingestion_queue(),
        job=retry_job,
        current_user=current_user,
        security_level=document.security_level,
    )
    return _to_ingestion_job_response(retry_job)


async def delete_document(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    document_id: UUID,
    ingestion_queue: IngestionQueue | None = None,
) -> DeletedDocumentResponse:
    """Soft-delete a ready/failed document and append one durable delete job.

    A repeat request returns the original deletion job without publishing a duplicate event.
    Source objects and document chunks deliberately remain available for worker-side cleanup and
    audit.
    """
    document = await session.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.tenant_id == current_user.auth.tenant_id,
        )
        .with_for_update()
    )
    if document is None:
        raise DocumentNotFoundError
    _, member_role = await _get_visible_knowledge_base(
        session,
        current_user=current_user,
        knowledge_base_id=document.knowledge_base_id,
    )
    if not _can_upload(current_user=current_user, member_role=member_role):
        raise KnowledgeBaseForbiddenError

    if document.status is DocumentStatus.DELETED:
        delete_job = await _latest_delete_job(session, document=document)
        if delete_job is None:
            raise DocumentDeleteConflictError("Deleted document has no delete job")
        await session.refresh(document)
        await session.refresh(delete_job)
        return DeletedDocumentResponse(
            document=_to_document_response(document),
            ingestion_job=_to_ingestion_job_response(delete_job),
        )
    if document.status not in {DocumentStatus.READY, DocumentStatus.FAILED}:
        raise DocumentDeleteConflictError("Document is not eligible for deletion")

    delete_job = IngestionJob(
        tenant_id=current_user.auth.tenant_id,
        document_id=document.id,
        job_type=IngestionJobType.DELETE,
        status=IngestionJobStatus.QUEUED,
        current_stage="queued",
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    try:
        document.status = DocumentStatus.DELETED
        document.deleted_at = datetime.now(UTC)
        session.add(delete_job)
        await session.flush()
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await session.refresh(document)
    await session.refresh(delete_job)
    await _publish_queued_job(
        ingestion_queue=ingestion_queue or get_ingestion_queue(),
        job=delete_job,
        current_user=current_user,
        security_level=document.security_level,
    )
    return DeletedDocumentResponse(
        document=_to_document_response(document),
        ingestion_job=_to_ingestion_job_response(delete_job),
    )


async def resolve_ready_document_metadata(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    knowledge_base_ids: list[UUID],
    document_ids: set[UUID],
) -> dict[tuple[UUID, UUID], str]:
    """Return current ready document filenames only for browser-safe retrieval evidence."""
    if not document_ids or not knowledge_base_ids:
        return {}
    return {
        (document_id, knowledge_base_id): original_filename
        for document_id, knowledge_base_id, original_filename in (
            await session.execute(
                select(Document.id, Document.knowledge_base_id, Document.original_filename).where(
                    Document.tenant_id == tenant_id,
                    Document.knowledge_base_id.in_(knowledge_base_ids),
                    Document.id.in_(document_ids),
                    Document.status == DocumentStatus.READY,
                    Document.is_current.is_(True),
                )
            )
        ).all()
    }


def build_document_object_key(
    *, tenant_id: UUID, knowledge_base_id: UUID, document_id: UUID, version: int, safe_filename: str
) -> str:
    """Return the immutable tenant-scoped source-object path used by the worker later."""
    return (
        f"tenants/{tenant_id}/knowledge-bases/{knowledge_base_id}/documents/"
        f"{document_id}/v{version}/{safe_filename}"
    )


async def _get_visible_knowledge_base(
    session: AsyncSession, *, current_user: CurrentUser, knowledge_base_id: UUID
) -> tuple[KnowledgeBase, KnowledgeBaseMemberRole | None]:
    knowledge_base = await session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.tenant_id == current_user.auth.tenant_id,
            KnowledgeBase.status != KnowledgeBaseStatus.DELETED,
        )
    )
    if knowledge_base is None:
        raise KnowledgeBaseNotFoundError
    member_role = await session.scalar(
        select(KnowledgeBaseMember.member_role).where(
            KnowledgeBaseMember.tenant_id == current_user.auth.tenant_id,
            KnowledgeBaseMember.knowledge_base_id == knowledge_base_id,
            KnowledgeBaseMember.user_id == current_user.auth.user_id,
        )
    )
    if not has_tenant_management_role(current_user) and member_role is None:
        raise KnowledgeBaseNotFoundError
    return knowledge_base, member_role


def _can_upload(*, current_user: CurrentUser, member_role: KnowledgeBaseMemberRole | None) -> bool:
    return has_tenant_management_role(current_user) or member_role in {
        KnowledgeBaseMemberRole.OWNER,
        KnowledgeBaseMemberRole.EDITOR,
    }


async def _compensate_object_upload(
    *,
    object_storage: ObjectStorageClient,
    object_key: str,
    current_user: CurrentUser,
    cause: Exception,
) -> None:
    try:
        await object_storage.delete_object(key=object_key)
    except ObjectStorageError:
        logger.exception(
            "document_object_cleanup_failed trace_id=%s tenant_id=%s object_key=%s db_error=%s",
            current_user.auth.trace_id,
            current_user.auth.tenant_id,
            object_key,
            type(cause).__name__,
        )
    else:
        logger.warning(
            "document_database_write_failed_object_cleaned trace_id=%s tenant_id=%s object_key=%s "
            "db_error=%s",
            current_user.auth.trace_id,
            current_user.auth.tenant_id,
            object_key,
            type(cause).__name__,
        )


async def _publish_queued_job(
    *,
    ingestion_queue: IngestionQueue,
    job: IngestionJob,
    current_user: CurrentUser,
    security_level: int,
) -> None:
    """Best-effort post-commit event publication; queued PostgreSQL facts are never rolled back."""
    try:
        await ingestion_queue.publish_queued_job(
            job=job, security_level=security_level, trace_id=current_user.auth.trace_id
        )
    except IngestionQueueError:
        logger.exception(
            "ingestion_job_event_publish_failed trace_id=%s tenant_id=%s document_id=%s job_id=%s",
            current_user.auth.trace_id,
            job.tenant_id,
            job.document_id,
            job.id,
        )


def _safe_filename(filename: str) -> str:
    basename = Path(filename).name.strip()
    safe_characters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
    safe_filename = "".join(
        character if character in safe_characters else "_" for character in basename
    )
    if not safe_filename or safe_filename in {".", ".."}:
        raise DocumentValidationError("File name is invalid")
    return safe_filename[:255]


def _canonical_mime_type(suffix: str, uploaded_mime_type: str) -> str:
    if uploaded_mime_type != "application/octet-stream":
        return uploaded_mime_type
    return _CANONICAL_MIME_TYPES.get(suffix, "application/octet-stream")


def _normalize_governance_owner(owner: str | None) -> str | None:
    if owner is None:
        return None
    normalized = owner.strip()
    return normalized or None


def _validate_governance_dates(effective_date: date | None, expiry_date: date | None) -> None:
    if effective_date is not None and expiry_date is not None and expiry_date < effective_date:
        raise DocumentValidationError("expiry_date must not be earlier than effective_date")


def _to_document_response(document: Document) -> DocumentResponse:
    return DocumentResponse(
        id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        document_family_id=document.document_family_id,
        original_filename=document.original_filename,
        mime_type=document.mime_type,
        file_size_bytes=document.file_size_bytes,
        status=document.status,
        source_type=document.source_type,
        version=document.version,
        is_current=document.is_current,
        owner=document.owner,
        effective_date=document.effective_date,
        expiry_date=document.expiry_date,
        created_at=document.created_at,
        updated_at=document.updated_at,
        failure_reason=document.failure_reason,
    )


async def _latest_delete_job(session: AsyncSession, *, document: Document) -> IngestionJob | None:
    return await session.scalar(
        select(IngestionJob)
        .where(
            IngestionJob.tenant_id == document.tenant_id,
            IngestionJob.document_id == document.id,
            IngestionJob.job_type == IngestionJobType.DELETE,
        )
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .limit(1)
    )


def _to_ingestion_job_response(job: IngestionJob) -> IngestionJobResponse:
    return IngestionJobResponse(
        id=job.id,
        document_id=job.document_id,
        job_type=job.job_type,
        status=job.status,
        current_stage=job.current_stage,
        progress=job.progress,
        retry_count=job.retry_count,
        max_retries=job.max_retries,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
    )


def _to_latest_ingestion_job_response(job: IngestionJob) -> LatestIngestionJobResponse:
    return LatestIngestionJobResponse(
        id=job.id,
        document_id=job.document_id,
        job_type=job.job_type,
        status=job.status,
        current_stage=job.current_stage,
        progress=job.progress,
        retry_count=job.retry_count,
        max_retries=job.max_retries,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
    )
