"""Response DTOs for the admin-only document-lineage trace."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from modules.conversation.models import MessageRole, MessageStatus, ResultType
from modules.document.models import DocumentSourceType


class LineageProcessingVersions(BaseModel):
    """Processing versions stamped into a chunk at ingestion time."""

    model_config = ConfigDict(extra="forbid")

    parser_version: str | None
    chunker_version: str | None
    embedding_model_version: str | None


class LineageChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: UUID
    content: str
    parent_chunk_id: UUID | None
    processing: LineageProcessingVersions
    chunk_available: bool = True


class LineageDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    original_filename: str
    version: int
    source_type: DocumentSourceType
    checksum: str
    object_key: str


class LineageCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    document_version: int
    section_path: list[str] | None
    page_number: int | None
    document: LineageDocument | None
    chunk: LineageChunk
    parent_chunk: LineageChunk | None


class MessageLineageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: UUID
    conversation_id: UUID
    role: MessageRole
    status: MessageStatus
    result_type: ResultType | None
    trace_id: str
    answer: str
    citations: list[LineageCitation]
