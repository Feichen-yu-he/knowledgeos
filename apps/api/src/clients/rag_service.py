"""Strict API-backend client for the internal authorized vector retrieval endpoint."""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class RagServiceCallResult:
    response: InternalRetrievalResponse
    elapsed_ms: float


class RagServiceClient:
    """A narrow client that never forwards browser credentials or caller controlled filters."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.rag_service_base_url.rstrip("/")
        self.timeout_seconds = settings.rag_service_timeout_seconds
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
