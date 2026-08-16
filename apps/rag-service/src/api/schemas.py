"""Internal retrieval request and deliberately narrow evidence response contract."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Actor(BaseModel):
    user_id: UUID
    tenant_id: UUID
    role_codes: list[str] = Field(default_factory=list)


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
