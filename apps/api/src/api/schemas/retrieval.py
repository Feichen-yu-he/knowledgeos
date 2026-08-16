"""Public retrieval request and evidence-only response DTOs."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RetrievalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    knowledge_base_ids: list[UUID] = Field(default_factory=list)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank")
        return normalized


class RetrievalSearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    original_filename: str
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


class RetrievalSearchResponse(BaseModel):
    trace_id: str
    results: list[RetrievalSearchResult]
