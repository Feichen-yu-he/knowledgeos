"""Request and response DTOs for document upload and ingestion-job creation."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from modules.document.models import DocumentSourceType, DocumentStatus
from modules.ingestion.models import IngestionJobStatus, IngestionJobType


class IngestionJobResponse(BaseModel):
    id: UUID
    document_id: UUID
    job_type: IngestionJobType
    status: IngestionJobStatus
    current_stage: str
    progress: int
    retry_count: int
    max_retries: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class LatestIngestionJobResponse(BaseModel):
    id: UUID
    document_id: UUID
    job_type: IngestionJobType
    status: IngestionJobStatus
    current_stage: str
    progress: int
    retry_count: int
    max_retries: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class DocumentResponse(BaseModel):
    id: UUID
    knowledge_base_id: UUID
    document_family_id: UUID
    original_filename: str
    mime_type: str
    file_size_bytes: int
    status: DocumentStatus
    source_type: DocumentSourceType
    version: int
    is_current: bool
    owner: str | None
    effective_date: date | None
    expiry_date: date | None
    created_at: datetime
    updated_at: datetime
    failure_reason: str | None


class UploadedDocumentResponse(BaseModel):
    document: DocumentResponse
    ingestion_job: IngestionJobResponse


class DeletedDocumentResponse(BaseModel):
    document: DocumentResponse
    ingestion_job: IngestionJobResponse


class DocumentListItemResponse(DocumentResponse):
    latest_ingestion_job: LatestIngestionJobResponse | None


class DocumentListResponse(BaseModel):
    items: list[DocumentListItemResponse]
