"""Conversation, message streaming, and feedback HTTP endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_active_user
from api.schemas.conversation import (
    ConversationDetail,
    ConversationListResponse,
    ConversationResponse,
    CreateConversationRequest,
    Feedback,
    StreamMessageRequest,
    SubmitFeedbackRequest,
)
from clients.rag_service import RagServiceClient
from core.config import get_settings
from modules.conversation.models import Conversation, ConversationStatus
from modules.identity.auth_service import CurrentUser
from repositories.session import get_db_session
from services.answer_stream import build_answer_stream_response, stream_answer_events
from services.conversation_service import (
    ConversationNotFoundError,
    FeedbackTargetError,
    InvalidScopeError,
    TurnInFlightError,
    archive_conversation,
    begin_message_turn,
    create_conversation,
    get_conversation_detail,
    list_conversations,
    submit_feedback,
)

conversations_router = APIRouter(prefix="/conversations")
messages_router = APIRouter(prefix="/messages")


def get_rag_answer_client_factory() -> Callable[[], RagServiceClient]:
    """Lazily construct the streaming client so empty scopes never need configuration."""
    return lambda: RagServiceClient(get_settings())


@conversations_router.post(
    "", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED
)
async def post_conversation(
    payload: CreateConversationRequest,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationResponse:
    return await create_conversation(
        session,
        current_user=current_user,
        title=payload.title,
        knowledge_base_ids=payload.knowledge_base_ids,
    )


@conversations_router.get("", response_model=ConversationListResponse)
async def get_conversations(
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationListResponse:
    return ConversationListResponse(
        items=await list_conversations(session, current_user=current_user)
    )


@conversations_router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationDetail:
    try:
        return await get_conversation_detail(
            session, current_user=current_user, conversation_id=conversation_id
        )
    except ConversationNotFoundError:
        raise _conversation_not_found() from None


@conversations_router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    try:
        await archive_conversation(
            session, current_user=current_user, conversation_id=conversation_id
        )
    except ConversationNotFoundError:
        raise _conversation_not_found() from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@conversations_router.post("/{conversation_id}/messages:stream")
async def post_message_stream(
    conversation_id: UUID,
    payload: StreamMessageRequest,
    request: Request,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rag_answer_client_factory: Annotated[
        Callable[[], RagServiceClient], Depends(get_rag_answer_client_factory)
    ],
) -> StreamingResponse:
    settings = get_settings()
    trace_id = request.state.trace_id
    if len(payload.query) > settings.retrieval_query_max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="query exceeds the configured maximum length",
        )

    conversation = await session.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.tenant_id == current_user.auth.tenant_id,
            Conversation.created_by_user_id == current_user.auth.user_id,
            Conversation.status != ConversationStatus.ARCHIVED,
        )
        .with_for_update()
    )
    if conversation is None:
        raise _conversation_not_found()

    try:
        turn = await begin_message_turn(
            session,
            current_user=current_user,
            conversation=conversation,
            query=payload.query,
            trace_id=trace_id,
            requested_ids=payload.knowledge_base_ids,
            settings=settings,
        )
    except InvalidScopeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Requested knowledge bases are outside the conversation scope",
        ) from None
    except TurnInFlightError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another message is still being generated",
        ) from None

    generator = stream_answer_events(
        tenant_id=current_user.auth.tenant_id,
        user_id=current_user.auth.user_id,
        role_codes=current_user.auth.role_codes,
        security_level=_resolve_actor_security_level(current_user),
        trace_id=trace_id,
        conversation_id=conversation_id,
        allowed_scope=turn.allowed_scope,
        history=turn.history,
        query=payload.query,
        assistant_message_id=turn.reserved.assistant_message_id,
        rag_run_id=turn.reserved.rag_run_id,
        settings=settings,
        client_factory=rag_answer_client_factory,
        request=request,
    )
    return build_answer_stream_response(generator)


@messages_router.post("/{message_id}/feedback", response_model=Feedback)
async def post_message_feedback(
    message_id: UUID,
    payload: SubmitFeedbackRequest,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Feedback:
    try:
        return await submit_feedback(
            session,
            current_user=current_user,
            message_id=message_id,
            rating=payload.rating,
            reason=payload.reason,
        )
    except ConversationNotFoundError:
        raise _message_not_found() from None
    except FeedbackTargetError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Feedback is only allowed on assistant messages",
        ) from None


def _conversation_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")


def _message_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")


def _resolve_actor_security_level(current_user: CurrentUser) -> int:
    """Return the highest document security level the actor may retrieve.

    The admin role is treated as level 3 regardless of the stored user level;
    otherwise the user's own ``users.security_level`` applies.
    """
    if "admin" in current_user.auth.role_codes:
        return 3
    return current_user.user.security_level
