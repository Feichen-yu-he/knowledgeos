"""Strict API-backend client for the internal authorized vector retrieval endpoint."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from time import perf_counter
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config import Settings


class RagServiceConfigurationError(RuntimeError):
    """Raised when the internal service token has not been securely configured."""


class RagServiceUnavailableError(RuntimeError):
    """Raised for timeouts, non-success responses, and unsafe internal response payloads."""

    def __init__(self, category: str, *, elapsed_ms: float = 0.0) -> None:
        super().__init__(category)
        self.elapsed_ms = elapsed_ms


class _InternalActor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    tenant_id: UUID
    role_codes: list[str]
    security_level: int = Field(ge=0, le=3, default=1)


class _InternalRetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1, max_length=256)
    actor: _InternalActor
    knowledge_base_ids: list[UUID]
    query: str
    top_k: int


class InternalRetrievalResult(BaseModel):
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


class InternalRetrievalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    results: list[InternalRetrievalResult]
    outcome: Literal["success", "empty_scope", "empty"]


class InternalHistoryEvidence(BaseModel):
    """A historical citation reference re-validated by the RAG service before reuse."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=64)
    document_id: UUID
    chunk_id: UUID
    document_version: int = Field(ge=1)


class InternalHistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str
    evidence: list[InternalHistoryEvidence] = Field(default_factory=list)


class _InternalAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1, max_length=256)
    actor: _InternalActor
    knowledge_base_ids: list[UUID]
    query: str = Field(min_length=1, max_length=2000)
    history: list[InternalHistoryMessage] = Field(max_length=8)
    retrieval_config_version: str = Field(min_length=1, max_length=64)


class InternalAnswerEvidence(BaseModel):
    """Final evidence used by the answer; the API re-verifies each entry before persisting."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1, max_length=64)
    document_id: UUID
    chunk_id: UUID
    document_version: int = Field(ge=1)
    section_path: list[str] | None = None
    page_number: int | None = Field(default=None, ge=1)


class InternalAnswerStatistics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_count: int = Field(ge=0)
    keyword_candidate_count: int = Field(ge=0)
    vector_candidate_count: int = Field(ge=0)
    fused_candidate_count: int = Field(ge=0)
    reranked_candidate_count: int = Field(ge=0)
    context_evidence_count: int = Field(ge=0)


class InternalStatusData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Literal["retrieving", "reranking", "generating", "validating", "degraded"]
    detail: str | None = None


class InternalDeltaData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class InternalCompletedData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_type: Literal["answered", "degraded"]
    answer: str
    citations: list[InternalAnswerEvidence]
    trace_id: str
    statistics: InternalAnswerStatistics
    degradation_reasons: list[str] | None = None


class InternalRefusalData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_type: Literal["refused_no_scope", "refused_no_evidence", "needs_clarification", "failed"]
    message: str
    trace_id: str


class InternalErrorData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    trace_id: str


@dataclass(frozen=True, slots=True)
class AnswerStreamEvent:
    """One typed internal answers:stream event after schema validation."""

    kind: Literal["status", "delta", "completed", "refusal", "error"]
    data: (
        InternalStatusData
        | InternalDeltaData
        | InternalCompletedData
        | InternalRefusalData
        | InternalErrorData
    )


@dataclass(frozen=True, slots=True)
class RagServiceCallResult:
    response: InternalRetrievalResponse
    elapsed_ms: float


class RagServiceClient:
    """A narrow client that never forwards browser credentials or caller controlled filters."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.rag_service_base_url.rstrip("/")
        self.timeout_seconds = settings.rag_service_timeout_seconds
        self.stream_timeout_seconds = settings.rag_stream_timeout_seconds
        self._internal_token = (
            settings.rag_internal_service_token.get_secret_value()
            if settings.rag_internal_service_token
            else ""
        )
        if not self._internal_token:
            raise RagServiceConfigurationError("RAG_INTERNAL_SERVICE_TOKEN must be configured")

    async def vector_search(
        self,
        *,
        trace_id: str,
        actor_user_id: UUID,
        actor_tenant_id: UUID,
        actor_role_codes: tuple[str, ...],
        knowledge_base_ids: list[UUID],
        query: str,
        top_k: int,
    ) -> RagServiceCallResult:
        """Call the allowed internal endpoint and strictly validate its evidence-only payload."""
        request = _InternalRetrievalRequest(
            trace_id=trace_id,
            actor=_InternalActor(
                user_id=actor_user_id,
                tenant_id=actor_tenant_id,
                role_codes=list(actor_role_codes),
            ),
            knowledge_base_ids=knowledge_base_ids,
            query=query,
            top_k=top_k,
        )
        started = perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    f"{self.base_url}/internal/v1/retrievals/vector-search",
                    headers={"X-KnowledgeOS-Internal-Token": self._internal_token},
                    json=request.model_dump(mode="json"),
                )
            if response.status_code != httpx.codes.OK:
                raise RagServiceUnavailableError(
                    f"internal_status_{response.status_code}",
                    elapsed_ms=(perf_counter() - started) * 1000,
                )
            payload = InternalRetrievalResponse.model_validate(response.json())
        except RagServiceUnavailableError:
            raise
        except (httpx.HTTPError, ValidationError, ValueError) as error:
            raise RagServiceUnavailableError(
                type(error).__name__, elapsed_ms=(perf_counter() - started) * 1000
            ) from error
        return RagServiceCallResult(
            response=payload,
            elapsed_ms=(perf_counter() - started) * 1000,
        )

    async def stream_answer(
        self,
        *,
        trace_id: str,
        actor_user_id: UUID,
        actor_tenant_id: UUID,
        actor_role_codes: tuple[str, ...],
        actor_security_level: int,
        knowledge_base_ids: list[UUID],
        query: str,
        history: list[InternalHistoryMessage],
        retrieval_config_version: str,
    ) -> AsyncGenerator[AnswerStreamEvent, None]:
        """Stream the internal answers:stream endpoint and validate each SSE event."""
        request = _InternalAnswerRequest(
            trace_id=trace_id,
            actor=_InternalActor(
                user_id=actor_user_id,
                tenant_id=actor_tenant_id,
                role_codes=list(actor_role_codes),
                security_level=actor_security_level,
            ),
            knowledge_base_ids=knowledge_base_ids,
            query=query,
            history=history,
            retrieval_config_version=retrieval_config_version,
        )
        try:
            async with httpx.AsyncClient(timeout=self.stream_timeout_seconds) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/internal/v1/answers:stream",
                    headers={"X-KnowledgeOS-Internal-Token": self._internal_token},
                    json=request.model_dump(mode="json"),
                ) as response:
                    if response.status_code != httpx.codes.OK:
                        raise RagServiceUnavailableError(f"internal_status_{response.status_code}")
                    async for event in _parse_answer_stream(response.aiter_lines()):
                        yield event
        except RagServiceUnavailableError:
            raise
        except (httpx.HTTPError, ValidationError, ValueError) as error:
            raise RagServiceUnavailableError(type(error).__name__) from error


async def _parse_answer_stream(lines: AsyncIterator[str]) -> AsyncIterator[AnswerStreamEvent]:
    """Parse an internal SSE byte stream into schema-validated answer events."""
    event_name = "message"
    data_lines: list[str] = []
    async for line in lines:
        if line == "":
            if data_lines:
                yield _dispatch_answer_event(event_name, "\n".join(data_lines))
                event_name = "message"
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[len("event:") :].strip()
        elif line.startswith("data:"):
            raw = line[len("data:") :]
            data_lines.append(raw[1:] if raw.startswith(" ") else raw)
    if data_lines:
        yield _dispatch_answer_event(event_name, "\n".join(data_lines))


def _dispatch_answer_event(event_name: str, data_json: str) -> AnswerStreamEvent:
    if event_name == "status":
        return AnswerStreamEvent("status", InternalStatusData.model_validate_json(data_json))
    if event_name == "delta":
        return AnswerStreamEvent("delta", InternalDeltaData.model_validate_json(data_json))
    if event_name == "completed":
        return AnswerStreamEvent("completed", InternalCompletedData.model_validate_json(data_json))
    if event_name == "refusal":
        return AnswerStreamEvent("refusal", InternalRefusalData.model_validate_json(data_json))
    if event_name == "error":
        return AnswerStreamEvent("error", InternalErrorData.model_validate_json(data_json))
    raise ValueError(f"unknown internal answer event: {event_name}")
