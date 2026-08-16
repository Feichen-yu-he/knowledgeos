"""Request and response DTOs for conversation, message streaming, citation, and feedback.

The public wire shapes mirror packages/contracts/conversations-api.openapi.v1.json:
no internal object ids (document_id / chunk_id / tenant_id), no model or reranker
parameters, and only server-verified citation display metadata.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from modules.conversation.models import (
    ConversationStatus,
    FeedbackRating,
    MessageRole,
    MessageStatus,
    ResultType,
)


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=512)
    knowledge_base_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("knowledge_base_ids")
    @classmethod
    def dedupe_knowledge_base_ids(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class StreamMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(max_length=2000)
    knowledge_base_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank")
        return normalized

    @field_validator("knowledge_base_ids")
    @classmethod
    def dedupe_knowledge_base_ids(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class SubmitFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: FeedbackRating
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class ConversationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    title: str | None
    status: ConversationStatus
    knowledge_base_scope: list[UUID]
    created_at: datetime
    updated_at: datetime


class ConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    title: str | None
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    items: list[ConversationSummary]


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(max_length=64)
    original_filename: str | None = None
    document_version: int = Field(ge=1)
    section_path: list[str] | None = None
    page_number: int | None = Field(default=None, ge=1)
    title: str | None = None
    chunk_snapshot: str
    ordinal: int = Field(ge=0)


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    message_id: UUID
    rating: FeedbackRating
    reason: str | None = None
    created_at: datetime
    updated_at: datetime


class MessageDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    ordinal: int = Field(ge=0)
    role: MessageRole
    content: str
    status: MessageStatus
    result_type: ResultType | None = None
    trace_id: str
    llm_model: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    my_feedback: Feedback | None = None
    created_at: datetime


class ConversationDetail(ConversationResponse):
    messages: list[MessageDetail]


class StatusEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Literal["retrieving", "reranking", "generating", "validating", "degraded"]
    detail: str | None = None


class DeltaEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class CompletedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: UUID
    answer: str
    citations: list[Citation]
    result_type: Literal["answered", "degraded"]
    trace_id: str


class RefusalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: UUID
    result_type: Literal["refused_no_scope", "refused_no_evidence", "needs_clarification", "failed"]
    message: str
    trace_id: str


class ErrorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    trace_id: str
