"""Conversation, message, RAG-run, citation, and feedback persistence models.

These tables freeze the second-stage Q&A loop: a conversation records the frozen
authorized knowledge-base scope, a user message triggers one RAG run, the assistant
message stores the generated answer and its model/prompt versions, citations
snapshot the exact evidence chunks that supported it, and feedback records the
user's verdict.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from modules._types import enum_values
from repositories.base import Base


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(StrEnum):
    PENDING = "pending"
    STREAMING = "streaming"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResultType(StrEnum):
    ANSWERED = "answered"
    REFUSED_NO_SCOPE = "refused_no_scope"
    REFUSED_NO_EVIDENCE = "refused_no_evidence"
    NEEDS_CLARIFICATION = "needs_clarification"
    DEGRADED = "degraded"
    FAILED = "failed"


class FeedbackRating(StrEnum):
    HELPFUL = "helpful"
    NOT_HELPFUL = "not_helpful"


class Conversation(Base):
    """A user-owned Q&A session with a frozen authorized knowledge-base scope."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "created_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_creator_same_tenant",
            ondelete="RESTRICT",
        ),
        Index("ix_conversations_tenant_created_by", "tenant_id", "created_by_user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_by_user_id: Mapped[UUID] = mapped_column(nullable=False)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[ConversationStatus] = mapped_column(
        Enum(
            ConversationStatus,
            name="conversation_status",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'active'"),
    )
    # Server-computed snapshot of the authorized knowledge-base UUIDs at creation
    # time; later messages may only narrow, never widen, this scope.
    knowledge_base_scope: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RagRun(Base):
    """Durable trace of one retrieval-to-generation execution; never stores secrets."""

    __tablename__ = "rag_runs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_rag_runs_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_rag_runs_conversation_same_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "keyword_candidate_count >= 0", name="ck_rag_runs_keyword_count_nonnegative"
        ),
        CheckConstraint("vector_candidate_count >= 0", name="ck_rag_runs_vector_count_nonnegative"),
        CheckConstraint("fused_candidate_count >= 0", name="ck_rag_runs_fused_count_nonnegative"),
        CheckConstraint(
            "reranked_candidate_count >= 0", name="ck_rag_runs_reranked_count_nonnegative"
        ),
        CheckConstraint(
            "context_evidence_count >= 0", name="ck_rag_runs_context_count_nonnegative"
        ),
        Index("ix_rag_runs_tenant_conversation", "tenant_id", "conversation_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    conversation_id: Mapped[UUID] = mapped_column(nullable=False)
    knowledge_base_scope: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    keyword_candidate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    vector_candidate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    fused_candidate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    reranked_candidate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    context_evidence_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    result_type: Mapped[ResultType | None] = mapped_column(
        Enum(ResultType, name="result_type", native_enum=True, values_callable=enum_values),
        nullable=True,
    )
    degraded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    degradation_reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Stage timings in whole milliseconds; null means the stage never ran.
    retrieval_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fusion_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rerank_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    generation_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reranker_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rag_pipeline_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Message(Base):
    """A single user question or assistant answer inside one conversation."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_messages_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_messages_conversation_same_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "rag_run_id"],
            ["rag_runs.tenant_id", "rag_runs.id"],
            name="fk_messages_rag_run_same_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordinal >= 0", name="ck_messages_ordinal_nonnegative"),
        Index("ix_messages_tenant_conversation", "tenant_id", "conversation_id"),
        # At most one message (the assistant answer) may reference a given run.
        Index(
            "uq_messages_rag_run",
            "tenant_id",
            "rag_run_id",
            unique=True,
            postgresql_where=text("rag_run_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    conversation_id: Mapped[UUID] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    role: Mapped[MessageRole] = mapped_column(
        Enum(MessageRole, name="message_role", native_enum=True, values_callable=enum_values),
        nullable=False,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[MessageStatus] = mapped_column(
        Enum(MessageStatus, name="message_status", native_enum=True, values_callable=enum_values),
        nullable=False,
        server_default=text("'pending'"),
    )
    result_type: Mapped[ResultType | None] = mapped_column(
        Enum(ResultType, name="result_type", native_enum=True, values_callable=enum_values),
        nullable=True,
    )
    # One trace_id covers the whole question/answer turn, shared with rag_runs.
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False)
    llm_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rag_run_id: Mapped[UUID | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MessageCitation(Base):
    """Frozen snapshot of one cited evidence chunk backing a generated answer."""

    __tablename__ = "message_citations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_message_citations_tenant_id"),
        UniqueConstraint(
            "tenant_id", "message_id", "evidence_id", name="uq_message_citations_message_evidence"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["messages.tenant_id", "messages.id"],
            name="fk_message_citations_message_same_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_message_citations_document_same_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "chunk_id"],
            ["document_chunks.tenant_id", "document_chunks.id"],
            name="fk_message_citations_chunk_same_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "document_version >= 1", name="ck_message_citations_document_version_positive"
        ),
        CheckConstraint("ordinal >= 0", name="ck_message_citations_ordinal_nonnegative"),
        CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="ck_message_citations_page_number_positive",
        ),
        Index("ix_message_citations_tenant_message", "tenant_id", "message_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    message_id: Mapped[UUID] = mapped_column(nullable=False)
    # Server-assigned stable evidence id (E1, E2, ...) valid within one RAG run.
    evidence_id: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(nullable=False)
    document_version: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Chunk text frozen at answer time so history stays readable after document
    # updates or deletion; never used as a source for re-authorization.
    chunk_content_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    display_metadata: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    ordinal: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MessageFeedback(Base):
    """A user's current helpful/not-helpful verdict on a single assistant answer."""

    __tablename__ = "message_feedback"
    __table_args__ = (
        # One current feedback row per user per message; overwrite, never append.
        UniqueConstraint(
            "tenant_id", "message_id", "user_id", name="uq_message_feedback_message_user"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["messages.tenant_id", "messages.id"],
            name="fk_message_feedback_message_same_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_message_feedback_user_same_tenant",
            ondelete="CASCADE",
        ),
        Index("ix_message_feedback_tenant_user", "tenant_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    message_id: Mapped[UUID] = mapped_column(nullable=False)
    user_id: Mapped[UUID] = mapped_column(nullable=False)
    rating: Mapped[FeedbackRating] = mapped_column(
        Enum(FeedbackRating, name="feedback_rating", native_enum=True, values_callable=enum_values),
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
