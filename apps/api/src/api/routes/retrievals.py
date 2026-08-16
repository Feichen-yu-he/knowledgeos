"""Public retrieval endpoint with database-authorized scope and fail-closed RAG proxying."""

from __future__ import annotations

import logging
from collections.abc import Callable
from time import perf_counter
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_active_user
from api.schemas.retrieval import (
    RetrievalSearchRequest,
    RetrievalSearchResponse,
    RetrievalSearchResult,
)
from clients.rag_service import (
    InternalRetrievalResponse,
    RagServiceClient,
    RagServiceConfigurationError,
    RagServiceUnavailableError,
)
from core.config import get_settings
from modules.document.service import resolve_ready_document_metadata
from modules.identity.auth_service import CurrentUser
from modules.knowledge_base.access import resolve_accessible_knowledge_base_ids
from repositories.session import get_db_session

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/retrievals")


def get_rag_service_client_factory() -> Callable[[], RagServiceClient]:
    """Lazily construct the client so empty scopes never need service configuration."""
    return lambda: RagServiceClient(get_settings())


@router.post("/search", response_model=RetrievalSearchResponse)
async def post_retrieval_search(
    request: Request,
    payload: RetrievalSearchRequest,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rag_service_factory: Annotated[
        Callable[[], RagServiceClient], Depends(get_rag_service_client_factory)
    ],
) -> RetrievalSearchResponse:
    """Search only active knowledge bases dynamically authorized by the API database."""
    settings = get_settings()
    trace_id = request.state.trace_id
    started = perf_counter()
    requested_count = len(payload.knowledge_base_ids)
    if len(payload.query) > settings.retrieval_query_max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="query exceeds the configured maximum length",
        )
    allowed_ids = await resolve_accessible_knowledge_base_ids(
        session,
        current_user=current_user,
        requested_ids=payload.knowledge_base_ids or None,
    )
    if not allowed_ids:
        _log_search(
            trace_id=trace_id,
            current_user=current_user,
            requested_count=requested_count,
            allowed_count=0,
            query_length=len(payload.query),
            candidate_result_count=0,
            filtered_result_count=0,
            result_count=0,
            rag_call_ms=0,
            total_ms=(perf_counter() - started) * 1000,
            outcome="empty_scope",
        )
        return RetrievalSearchResponse(trace_id=trace_id, results=[])

    rag_call_ms = 0.0
    try:
        rag_service = rag_service_factory()
        call_result = await rag_service.vector_search(
            trace_id=trace_id,
            actor_user_id=current_user.auth.user_id,
            actor_tenant_id=current_user.auth.tenant_id,
            actor_role_codes=current_user.auth.role_codes,
            knowledge_base_ids=allowed_ids,
            query=payload.query,
            top_k=settings.retrieval_default_top_k,
        )
        rag_call_ms = call_result.elapsed_ms
        _validate_internal_response(
            response=call_result.response,
            trace_id=trace_id,
            allowed_knowledge_base_ids=set(allowed_ids),
            top_k=settings.retrieval_default_top_k,
        )
    except (RagServiceConfigurationError, RagServiceUnavailableError, ValueError) as error:
        if isinstance(error, RagServiceUnavailableError):
            rag_call_ms = error.elapsed_ms
        error_category = (
            str(error) if isinstance(error, RagServiceUnavailableError) else type(error).__name__
        )
        _log_search(
            trace_id=trace_id,
            current_user=current_user,
            requested_count=requested_count,
            allowed_count=len(allowed_ids),
            query_length=len(payload.query),
            candidate_result_count=0,
            filtered_result_count=0,
            result_count=0,
            rag_call_ms=rag_call_ms,
            total_ms=(perf_counter() - started) * 1000,
            outcome="unavailable",
            error_category=error_category,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="检索服务暂时不可用",
        ) from None

    ready_document_metadata = await resolve_ready_document_metadata(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_ids=allowed_ids,
        document_ids={result.document_id for result in call_result.response.results},
    )
    candidate_results = [
        (
            result,
            ready_document_metadata[(result.document_id, result.knowledge_base_id)],
        )
        for result in call_result.response.results
        if (result.document_id, result.knowledge_base_id) in ready_document_metadata
    ]
    candidate_result_count = len(candidate_results)
    filtered_result_count = sum(
        result.score < settings.retrieval_min_score for result, _ in candidate_results
    )
    results = [
        RetrievalSearchResult(**result.model_dump(), original_filename=original_filename)
        for result, original_filename in candidate_results
        if result.score >= settings.retrieval_min_score
    ]
    if results:
        outcome = "success"
    elif candidate_result_count and filtered_result_count == candidate_result_count:
        outcome = "low_relevance"
    else:
        outcome = "empty"
    _log_search(
        trace_id=trace_id,
        current_user=current_user,
        requested_count=requested_count,
        allowed_count=len(allowed_ids),
        query_length=len(payload.query),
        candidate_result_count=candidate_result_count,
        filtered_result_count=filtered_result_count,
        result_count=len(results),
        rag_call_ms=rag_call_ms,
        total_ms=(perf_counter() - started) * 1000,
        outcome=outcome,
    )
    return RetrievalSearchResponse(trace_id=trace_id, results=results)


def _validate_internal_response(
    *,
    response: InternalRetrievalResponse,
    trace_id: str,
    allowed_knowledge_base_ids: set[UUID],
    top_k: int,
) -> None:
    """Reject any malformed or authorization-expanding response before it reaches the browser."""
    if (
        response.trace_id != trace_id
        or len(response.results) > top_k
        or (response.outcome == "success" and not response.results)
        or (response.outcome != "success" and response.results)
    ):
        raise ValueError("Unsafe internal retrieval response")
    if any(
        result.knowledge_base_id not in allowed_knowledge_base_ids for result in response.results
    ):
        raise ValueError("Unsafe internal retrieval response")


def _log_search(
    *,
    trace_id: str,
    current_user: CurrentUser,
    requested_count: int,
    allowed_count: int,
    query_length: int,
    candidate_result_count: int,
    filtered_result_count: int,
    result_count: int,
    rag_call_ms: float,
    total_ms: float,
    outcome: str,
    error_category: str | None = None,
) -> None:
    logger.info(
        "public_retrieval_completed trace_id=%s actor_user_id=%s tenant_id=%s "
        "requested_knowledge_base_count=%d allowed_knowledge_base_count=%d query_char_count=%d "
        "candidate_result_count=%d filtered_result_count=%d result_count=%d rag_call_ms=%.2f "
        "total_ms=%.2f outcome=%s error_category=%s",
        trace_id,
        current_user.auth.user_id,
        current_user.auth.tenant_id,
        requested_count,
        allowed_count,
        query_length,
        candidate_result_count,
        filtered_result_count,
        result_count,
        rag_call_ms,
        total_ms,
        outcome,
        error_category or "none",
    )
