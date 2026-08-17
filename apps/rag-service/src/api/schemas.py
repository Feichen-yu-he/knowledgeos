"""Internal retrieval request and deliberately narrow evidence response contract."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Actor(BaseModel):
    user_id: UUID
    tenant_id: UUID
    role_codes: list[str] = Field(default_factory=list)
    security_level: int = Field(default=1, ge=0, le=3)


class RetrievalRequest(BaseModel):
    trace_id: str = Field(min_length=1, max_length=256)
    actor: Actor
    knowledge_base_ids: list[UUID] = Field(default_factory=list)
    query: str
    top_k: int = 8

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank")
        return normalized


class EvidenceChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    score: float
    content: str
    title: str | None
    section_path: list[str]
    page_number: int | None
    ordinal: int
    document_version: int
    source_type: str
    mime_type: str
    content_hash: str
    embedding_model_version: str


class RetrievalResponse(BaseModel):
    trace_id: str
    results: list[EvidenceChunk]
    outcome: Literal["success", "empty_scope", "empty"]


# --- Internal answers:stream contract (packages/contracts/rag-answers-stream.v1.json) ---


class EvidenceReference(BaseModel):
    """Historical answer evidence reference; re-validated before it may enter Context."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=64)
    document_id: UUID
    chunk_id: UUID
    document_version: int = Field(ge=1)


class HistoryMessage(BaseModel):
    """Untrusted short-term history; never treated as instructions."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str
    evidence: list[EvidenceReference] = Field(default_factory=list)


class AnswersStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1, max_length=256)
    actor: Actor
    knowledge_base_ids: list[UUID] = Field(default_factory=list)
    query: str
    history: list[HistoryMessage] = Field(default_factory=list, max_length=8)
    retrieval_config_version: str = Field(min_length=1, max_length=64)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank")
        return normalized


class StatusData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Literal["retrieving", "reranking", "generating", "validating", "degraded"]
    detail: str | None = None


class DeltaData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class AnswerEvidence(BaseModel):
    """Final evidence set actually used by the answer; the API re-verifies every entry."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=64)
    document_id: UUID
    chunk_id: UUID
    document_version: int = Field(ge=1)
    section_path: list[str] | None = None
    page_number: int | None = None


class StatisticsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_count: int = Field(ge=0)
    keyword_candidate_count: int = Field(ge=0)
    vector_candidate_count: int = Field(ge=0)
    fused_candidate_count: int = Field(ge=0)
    reranked_candidate_count: int = Field(ge=0)
    context_evidence_count: int = Field(ge=0)


class CompletedData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_type: Literal["answered", "degraded"]
    answer: str
    citations: list[AnswerEvidence]
    trace_id: str
    statistics: StatisticsData
    degradation_reasons: list[str] = Field(default_factory=list)


class RefusalData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_type: Literal["refused_no_scope", "refused_no_evidence", "needs_clarification", "failed"]
    message: str
    trace_id: str


class ErrorData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    trace_id: str
