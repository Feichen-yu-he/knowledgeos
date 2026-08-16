"""The single backend-only vector retrieval endpoint."""

from __future__ import annotations

import logging
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from api.dependencies import get_retrieval_service
from api.schemas import RetrievalRequest, RetrievalResponse
from core.config import Settings
from core.errors import RetrievalError
from retrieval.service import VectorRetrievalService
from security.internal_auth import require_internal_token

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/internal/v1/retrievals/vector-search",
    response_model=RetrievalResponse,
    dependencies=[Depends(require_internal_token)],
)
async def vector_search(
    request: Request,
    payload: RetrievalRequest,
    service: Annotated[VectorRetrievalService, Depends(get_retrieval_service)],
) -> RetrievalResponse:
    """Search only the back-end-computed scope; never accept a caller-controlled tenant switch."""
    settings: Settings = request.app.state.settings
    _validate_request_bounds(payload, settings)
    started = perf_counter()
    error_category: str | None = None
    embedding_ms = 0.0
    qdrant_ms = 0.0
    candidate_result_count = 0
    result_count = 0
    outcome = "empty"
    try:
        execution = await service.retrieve(payload)
        result_count = len(execution.results)
        embedding_ms = execution.embedding_ms
        qdrant_ms = execution.qdrant_ms
        candidate_result_count = execution.candidate_result_count
        outcome = execution.outcome
        return RetrievalResponse(
            trace_id=payload.trace_id,
            results=execution.results,
            outcome=outcome,
        )
    except RetrievalError as error:
        error_category = error.category
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Retrieval service is temporarily unavailable",
        ) from error
    finally:
        logger.info(
            "retrieval_completed trace_id=%s tenant_id=%s knowledge_base_count=%d "
            "query_char_count=%d top_k=%d candidate_result_count=%d result_count=%d outcome=%s "
            "embedding_ms=%.2f qdrant_ms=%.2f total_ms=%.2f "
            "error_category=%s",
            payload.trace_id,
            payload.actor.tenant_id,
            len(payload.knowledge_base_ids),
            len(payload.query),
            payload.top_k,
            candidate_result_count,
            result_count,
            outcome,
            embedding_ms,
            qdrant_ms,
            (perf_counter() - started) * 1000,
            error_category or "none",
        )


def _validate_request_bounds(payload: RetrievalRequest, settings: Settings) -> None:
    if len(payload.query) > settings.query_max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"query must not exceed {settings.query_max_length} characters",
        )
    if not 1 <= payload.top_k <= settings.retrieval_max_top_k:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"top_k must be between 1 and {settings.retrieval_max_top_k}",
        )
