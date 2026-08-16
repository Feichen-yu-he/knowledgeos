"""The single backend-only vector retrieval endpoint plus the internal answers stream."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from answering.service import AnswersService
from api.dependencies import get_answers_service, get_retrieval_service
from api.schemas import (
    AnswersStreamRequest,
    ErrorData,
    RetrievalRequest,
    RetrievalResponse,
)
from core.config import Settings
from core.errors import RetrievalError
from retrieval.service import VectorRetrievalService
from security.internal_auth import require_internal_token

logger = logging.getLogger(__name__)
router = APIRouter()

_DISCONNECT_POLL_SECONDS = 0.2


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


@router.post(
    "/internal/v1/answers:stream",
    dependencies=[Depends(require_internal_token)],
)
async def answers_stream(
    request: Request,
    payload: AnswersStreamRequest,
    service: Annotated[AnswersService, Depends(get_answers_service)],
) -> StreamingResponse:
    """Run the authorized hybrid retrieval + generation pipeline as one SSE stream.

    The terminal event is exactly one of completed, refusal, or error. Client
    disconnects cancel the pipeline task so expensive generation never outlives
    the caller.
    """
    settings: Settings = request.app.state.settings
    if len(payload.query) > settings.query_max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"query must not exceed {settings.query_max_length} characters",
        )
    if payload.retrieval_config_version != settings.retrieval_config_version:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"unsupported retrieval_config_version {payload.retrieval_config_version!r}; "
                f"expected {settings.retrieval_config_version!r}"
            ),
        )
    events: asyncio.Queue[str | None] = asyncio.Queue()

    async def emit(name: str, data: BaseModel) -> None:
        await events.put(_format_sse_event(name, data))

    async def run_stream() -> None:
        try:
            await service.run(payload, emit)
        except RetrievalError as error:
            logger.warning(
                "answers_stream_failed trace_id=%s category=%s", payload.trace_id, error.category
            )
            await emit(
                "error",
                ErrorData(
                    code=error.category,
                    message="RAG 服务内部错误，请稍后重试。",
                    trace_id=payload.trace_id,
                ),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("answers_stream_failed trace_id=%s", payload.trace_id)
            await emit(
                "error",
                ErrorData(
                    code="internal_error",
                    message="RAG 服务内部错误，请稍后重试。",
                    trace_id=payload.trace_id,
                ),
            )
        finally:
            await events.put(None)

    async def event_source() -> AsyncIterator[str]:
        task = asyncio.create_task(run_stream())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(events.get(), timeout=_DISCONNECT_POLL_SECONDS)
                except TimeoutError:
                    if await request.is_disconnected():
                        break
                    continue
                if item is None:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _format_sse_event(name: str, data: BaseModel) -> str:
    return f"event: {name}\ndata: {data.model_dump_json()}\n\n"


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
