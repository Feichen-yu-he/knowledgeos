"""Server-Sent Events answer streaming orchestration and safe finalization.

The browser only ever connects to this API. It relays the internal RAG answers
stream as public SSE events, re-verifies every citation against PostgreSQL before
emitting ``completed``, and persists the assistant message, citations, and RAG-run
facts in each terminal state. Internal tokens, prompts, and upstream error detail
never reach the client.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from uuid import UUID

from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.schemas.conversation import (
    Citation,
    CompletedEvent,
    DeltaEvent,
    ErrorEvent,
    RefusalEvent,
    StatusEvent,
)
from clients.rag_service import (
    AnswerStreamEvent,
    InternalCompletedData,
    InternalHistoryMessage,
    RagServiceClient,
    RagServiceConfigurationError,
    RagServiceUnavailableError,
)
from core.config import Settings
from modules.conversation.models import (
    Message,
    MessageCitation,
    MessageStatus,
    RagRun,
    ResultType,
)
from repositories.session import AsyncSessionLocal
from services.citation_service import CitationVerificationError, VerifiedCitation, verify_citations

logger = logging.getLogger(__name__)

NO_SCOPE_MESSAGE = "当前已授权知识库中没有可用资料，无法回答该问题。"
NO_EVIDENCE_MESSAGE = "当前已授权知识库中没有足以支持该问题的有效资料，无法回答。"
ANSWER_UNAVAILABLE_MESSAGE = "回答生成失败，请稍后重试。"

# Poll interval for detecting a client disconnect during silent phases (rerank,
# provider stall) where no SSE event arrives for seconds.
DISCONNECT_POLL_SECONDS = 1.0


class ClientDisconnectedError(Exception):
    """Raised internally when the browser disconnects mid-stream."""


def format_sse(event: str, data: BaseModel) -> str:
    return f"event: {event}\ndata: {data.model_dump_json()}\n\n"


def build_answer_stream_response(generator: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def stream_answer_events(
    *,
    tenant_id: UUID,
    user_id: UUID,
    role_codes: tuple[str, ...],
    security_level: int,
    trace_id: str,
    conversation_id: UUID,
    allowed_scope: list[UUID],
    history: list[InternalHistoryMessage],
    query: str,
    assistant_message_id: UUID,
    rag_run_id: UUID,
    settings: Settings,
    client_factory: Callable[[], RagServiceClient],
    request: Request,
) -> AsyncIterator[str]:
    """Relay one RAG answer stream to the browser as public SSE, failing closed."""
    try:
        if not allowed_scope:
            async with AsyncSessionLocal() as session:
                await _finalize_refusal(
                    session,
                    tenant_id=tenant_id,
                    assistant_message_id=assistant_message_id,
                    rag_run_id=rag_run_id,
                    result_type=ResultType.REFUSED_NO_SCOPE,
                    content=NO_SCOPE_MESSAGE,
                )
            yield format_sse(
                "refusal",
                RefusalEvent(
                    message_id=assistant_message_id,
                    result_type="refused_no_scope",
                    message=NO_SCOPE_MESSAGE,
                    trace_id=trace_id,
                ),
            )
            return

        client = client_factory()
        async with AsyncSessionLocal() as session:
            try:
                async for event in _iter_events_with_disconnect(
                    client.stream_answer(
                        trace_id=trace_id,
                        actor_user_id=user_id,
                        actor_tenant_id=tenant_id,
                        actor_role_codes=role_codes,
                        actor_security_level=security_level,
                        knowledge_base_ids=allowed_scope,
                        query=query,
                        history=history,
                        retrieval_config_version=settings.rag_retrieval_config_version,
                    ),
                    request=request,
                ):
                    if event.kind == "status":
                        yield format_sse(
                            "status", StatusEvent(stage=event.data.stage, detail=event.data.detail)
                        )
                    elif event.kind == "delta":
                        yield format_sse("delta", DeltaEvent(text=event.data.text))
                    elif event.kind == "completed":
                        _require_matching_trace(event.data.trace_id, trace_id)
                        yield await _relay_completed(
                            session,
                            tenant_id=tenant_id,
                            allowed_scope=allowed_scope,
                            assistant_message_id=assistant_message_id,
                            rag_run_id=rag_run_id,
                            trace_id=trace_id,
                            completed=event.data,
                        )
                        return
                    elif event.kind == "refusal":
                        _require_matching_trace(event.data.trace_id, trace_id)
                        await _finalize_refusal(
                            session,
                            tenant_id=tenant_id,
                            assistant_message_id=assistant_message_id,
                            rag_run_id=rag_run_id,
                            result_type=ResultType(event.data.result_type),
                            content=event.data.message,
                        )
                        yield format_sse(
                            "refusal",
                            RefusalEvent(
                                message_id=assistant_message_id,
                                result_type=event.data.result_type,
                                message=event.data.message,
                                trace_id=trace_id,
                            ),
                        )
                        return
                    elif event.kind == "error":
                        _require_matching_trace(event.data.trace_id, trace_id)
                        logger.warning(
                            "rag_answer_error trace_id=%s code=%s", trace_id, event.data.code
                        )
                        await _finalize_failed(
                            session,
                            tenant_id=tenant_id,
                            assistant_message_id=assistant_message_id,
                            rag_run_id=rag_run_id,
                        )
                        yield format_sse(
                            "error",
                            ErrorEvent(
                                code="rag_error",
                                message=ANSWER_UNAVAILABLE_MESSAGE,
                                trace_id=trace_id,
                            ),
                        )
                        return
            except ClientDisconnectedError:
                logger.info(
                    "client_disconnected trace_id=%s conversation_id=%s", trace_id, conversation_id
                )
                await _finalize_cancelled(
                    session,
                    tenant_id=tenant_id,
                    assistant_message_id=assistant_message_id,
                    rag_run_id=rag_run_id,
                )
                return
            except RagServiceUnavailableError as error:
                logger.warning("rag_answer_unavailable trace_id=%s category=%s", trace_id, error)
                await session.rollback()
                await _finalize_failed(
                    session,
                    tenant_id=tenant_id,
                    assistant_message_id=assistant_message_id,
                    rag_run_id=rag_run_id,
                )
                yield format_sse(
                    "error",
                    ErrorEvent(
                        code="rag_unavailable",
                        message=ANSWER_UNAVAILABLE_MESSAGE,
                        trace_id=trace_id,
                    ),
                )
                return
    except RagServiceConfigurationError:
        logger.error("rag_answer_misconfigured trace_id=%s", trace_id)
        await _finalize_failed_fresh(tenant_id, assistant_message_id, rag_run_id)
        yield format_sse(
            "error",
            ErrorEvent(
                code="rag_unavailable", message=ANSWER_UNAVAILABLE_MESSAGE, trace_id=trace_id
            ),
        )
    except asyncio.CancelledError:
        logger.info(
            "answer_stream_cancelled trace_id=%s conversation_id=%s", trace_id, conversation_id
        )
        try:
            await asyncio.shield(
                _finalize_cancelled_fresh(tenant_id, assistant_message_id, rag_run_id)
            )
        except asyncio.CancelledError:
            logger.warning("cancelled_finalize_shield_interrupted trace_id=%s", trace_id)
        raise
    except Exception:  # noqa: BLE001 - fail closed on any unexpected stream error
        logger.exception("answer_stream_failed trace_id=%s", trace_id)
        await _finalize_failed_fresh(tenant_id, assistant_message_id, rag_run_id)
        yield format_sse(
            "error",
            ErrorEvent(
                code="internal_error", message=ANSWER_UNAVAILABLE_MESSAGE, trace_id=trace_id
            ),
        )


async def _iter_events_with_disconnect(
    stream: AsyncGenerator[AnswerStreamEvent, None],
    *,
    request: Request,
) -> AsyncGenerator[AnswerStreamEvent, None]:
    """Yield answer events, checking for client disconnect every poll interval.

    The disconnect check runs before every awaited event (so a burst of deltas can
    be interrupted immediately) and, via the poll timeout, during silent phases
    such as reranking. On disconnect the generator raises
    :class:`ClientDisconnectedError`; the upstream RAG stream is closed in the
    ``finally`` block either way.
    """
    iterator = stream.__aiter__()
    pending = asyncio.create_task(iterator.__anext__())
    try:
        while True:
            if await request.is_disconnected():
                raise ClientDisconnectedError
            done, _ = await asyncio.wait({pending}, timeout=DISCONNECT_POLL_SECONDS)
            if pending not in done:
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                return
            pending = asyncio.create_task(iterator.__anext__())
            yield event
    finally:
        pending.cancel()
        with contextlib.suppress(Exception):
            await asyncio.gather(pending, return_exceptions=True)
        with contextlib.suppress(Exception):
            await stream.aclose()


async def _relay_completed(
    session,
    *,
    tenant_id: UUID,
    allowed_scope: list[UUID],
    assistant_message_id: UUID,
    rag_run_id: UUID,
    trace_id: str,
    completed: InternalCompletedData,
) -> str:
    try:
        verified = await verify_citations(
            session,
            tenant_id=tenant_id,
            allowed_knowledge_base_ids=allowed_scope,
            citations=completed.citations,
        )
    except CitationVerificationError:
        await session.rollback()
        await _finalize_refusal(
            session,
            tenant_id=tenant_id,
            assistant_message_id=assistant_message_id,
            rag_run_id=rag_run_id,
            result_type=ResultType.REFUSED_NO_EVIDENCE,
            content=NO_EVIDENCE_MESSAGE,
        )
        return format_sse(
            "refusal",
            RefusalEvent(
                message_id=assistant_message_id,
                result_type="refused_no_evidence",
                message=NO_EVIDENCE_MESSAGE,
                trace_id=trace_id,
            ),
        )

    if not verified:
        await session.rollback()
        await _finalize_refusal(
            session,
            tenant_id=tenant_id,
            assistant_message_id=assistant_message_id,
            rag_run_id=rag_run_id,
            result_type=ResultType.REFUSED_NO_EVIDENCE,
            content=NO_EVIDENCE_MESSAGE,
        )
        return format_sse(
            "refusal",
            RefusalEvent(
                message_id=assistant_message_id,
                result_type="refused_no_evidence",
                message=NO_EVIDENCE_MESSAGE,
                trace_id=trace_id,
            ),
        )

    await _finalize_completed(
        session,
        tenant_id=tenant_id,
        assistant_message_id=assistant_message_id,
        rag_run_id=rag_run_id,
        completed=completed,
        verified=verified,
    )
    return format_sse(
        "completed",
        CompletedEvent(
            message_id=assistant_message_id,
            answer=completed.answer,
            citations=[_verified_to_citation(citation) for citation in verified],
            result_type=completed.result_type,
            trace_id=trace_id,
        ),
    )


async def _finalize_refusal(
    session,
    *,
    tenant_id: UUID,
    assistant_message_id: UUID,
    rag_run_id: UUID,
    result_type: ResultType,
    content: str,
) -> None:
    assistant = await session.get(Message, assistant_message_id)
    if assistant is not None and assistant.tenant_id == tenant_id:
        assistant.content = content
        assistant.status = MessageStatus.COMPLETED
        assistant.result_type = result_type
    run = await session.get(RagRun, rag_run_id)
    if run is not None and run.tenant_id == tenant_id:
        run.result_type = result_type
    await session.commit()


async def _finalize_completed(
    session,
    *,
    tenant_id: UUID,
    assistant_message_id: UUID,
    rag_run_id: UUID,
    completed: InternalCompletedData,
    verified: list[VerifiedCitation],
) -> None:
    assistant = await session.get(Message, assistant_message_id)
    if assistant is not None and assistant.tenant_id == tenant_id:
        assistant.content = completed.answer
        assistant.status = MessageStatus.COMPLETED
        assistant.result_type = ResultType(completed.result_type)

    run = await session.get(RagRun, rag_run_id)
    if run is not None and run.tenant_id == tenant_id:
        statistics = completed.statistics
        run.result_type = ResultType(completed.result_type)
        run.degraded = completed.result_type == "degraded"
        run.degradation_reasons = completed.degradation_reasons or []
        run.keyword_candidate_count = statistics.keyword_candidate_count
        run.vector_candidate_count = statistics.vector_candidate_count
        run.fused_candidate_count = statistics.fused_candidate_count
        run.reranked_candidate_count = statistics.reranked_candidate_count
        run.context_evidence_count = statistics.context_evidence_count

    for citation in verified:
        session.add(
            MessageCitation(
                tenant_id=tenant_id,
                message_id=assistant_message_id,
                evidence_id=citation.evidence_id,
                document_id=citation.document_id,
                chunk_id=citation.chunk_id,
                document_version=citation.document_version,
                section_path=citation.section_path,
                page_number=citation.page_number,
                chunk_content_snapshot=citation.chunk_content_snapshot,
                title=citation.title,
                original_filename=citation.original_filename,
                display_metadata={},
                ordinal=citation.ordinal,
            )
        )
    await session.commit()


async def _finalize_failed(
    session, *, tenant_id: UUID, assistant_message_id: UUID, rag_run_id: UUID
) -> None:
    assistant = await session.get(Message, assistant_message_id)
    if assistant is not None and assistant.tenant_id == tenant_id:
        assistant.status = MessageStatus.FAILED
        assistant.result_type = ResultType.FAILED
    run = await session.get(RagRun, rag_run_id)
    if run is not None and run.tenant_id == tenant_id:
        run.result_type = ResultType.FAILED
    await session.commit()


async def _finalize_cancelled(
    session, *, tenant_id: UUID, assistant_message_id: UUID, rag_run_id: UUID
) -> None:
    assistant = await session.get(Message, assistant_message_id)
    if assistant is not None and assistant.tenant_id == tenant_id:
        assistant.status = MessageStatus.CANCELLED
    await session.commit()


async def _finalize_failed_fresh(
    tenant_id: UUID, assistant_message_id: UUID, rag_run_id: UUID
) -> None:
    async with AsyncSessionLocal() as session:
        await _finalize_failed(
            session,
            tenant_id=tenant_id,
            assistant_message_id=assistant_message_id,
            rag_run_id=rag_run_id,
        )


async def _finalize_cancelled_fresh(
    tenant_id: UUID, assistant_message_id: UUID, rag_run_id: UUID
) -> None:
    async with AsyncSessionLocal() as session:
        await _finalize_cancelled(
            session,
            tenant_id=tenant_id,
            assistant_message_id=assistant_message_id,
            rag_run_id=rag_run_id,
        )


def _require_matching_trace(received: str, expected: str) -> None:
    if received != expected:
        raise ValueError("internal answer stream trace_id mismatch")


def _verified_to_citation(verified: VerifiedCitation) -> Citation:
    return Citation(
        evidence_id=verified.evidence_id,
        original_filename=verified.original_filename,
        document_version=verified.document_version,
        section_path=verified.section_path,
        page_number=verified.page_number,
        title=verified.title,
        chunk_snapshot=verified.chunk_content_snapshot,
        ordinal=verified.ordinal,
    )
