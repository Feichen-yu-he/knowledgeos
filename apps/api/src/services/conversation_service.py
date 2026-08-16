"""Conversation, message, and feedback application services.

The conversation freezes an authorized knowledge-base scope at creation time; later
messages may only narrow that scope. Scope resolution reuses the database-backed
access check so membership revocation, knowledge-base deletion, and tenant changes
are always reflected at request time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas.conversation import (
    Citation,
    ConversationDetail,
    ConversationResponse,
    ConversationSummary,
    Feedback,
    MessageDetail,
)
from clients.rag_service import InternalHistoryEvidence, InternalHistoryMessage
from core.config import Settings
from modules.conversation.models import (
    Conversation,
    ConversationStatus,
    FeedbackRating,
    Message,
    MessageCitation,
    MessageFeedback,
    MessageRole,
    MessageStatus,
    RagRun,
)
from modules.identity.auth_service import CurrentUser
from modules.knowledge_base.access import resolve_accessible_knowledge_base_ids

logger = logging.getLogger(__name__)

DERIVED_TITLE_MAX_LENGTH = 80

# Streaming messages older than this are unrecoverable orphans (the stream
# timeout is 300s), so they are self-healed to cancelled on read.
STREAMING_ORPHAN_MAX_AGE_SECONDS = 600


class ConversationNotFoundError(LookupError):
    """Raised for absent, cross-tenant, or other-user conversations and messages."""


class InvalidScopeError(ValueError):
    """Raised when a requested scope is not a subset of the conversation scope."""


class TurnInFlightError(ValueError):
    """Raised when another message for the conversation is still being generated."""


class FeedbackTargetError(ValueError):
    """Raised when feedback targets a non-assistant message."""


@dataclass(frozen=True, slots=True)
class ReservedTurn:
    user_message_id: UUID
    assistant_message_id: UUID
    rag_run_id: UUID


@dataclass(frozen=True, slots=True)
class TurnContext:
    allowed_scope: list[UUID]
    history: list[InternalHistoryMessage]
    reserved: ReservedTurn


async def create_conversation(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    title: str | None,
    knowledge_base_ids: list[UUID],
) -> ConversationResponse:
    """Create a conversation with a frozen snapshot of the authorized scope."""
    allowed_scope = await resolve_accessible_knowledge_base_ids(
        session,
        current_user=current_user,
        requested_ids=knowledge_base_ids or None,
    )
    conversation = Conversation(
        tenant_id=current_user.auth.tenant_id,
        created_by_user_id=current_user.auth.user_id,
        title=title,
        status=ConversationStatus.ACTIVE,
        knowledge_base_scope=[str(item) for item in allowed_scope],
    )
    session.add(conversation)
    await session.flush()
    await session.commit()
    await session.refresh(conversation)
    return _to_conversation_response(conversation)


async def list_conversations(
    session: AsyncSession, *, current_user: CurrentUser
) -> list[ConversationSummary]:
    """Return the current user's own non-archived conversations, newest activity first."""
    rows = (
        await session.scalars(
            select(Conversation)
            .where(
                Conversation.tenant_id == current_user.auth.tenant_id,
                Conversation.created_by_user_id == current_user.auth.user_id,
                Conversation.status != ConversationStatus.ARCHIVED,
            )
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        )
    ).all()
    return [_to_conversation_summary(conversation) for conversation in rows]


async def get_conversation_detail(
    session: AsyncSession, *, current_user: CurrentUser, conversation_id: UUID
) -> ConversationDetail:
    """Return one owned conversation with its messages, citations, and own feedback."""
    conversation = await _load_owned_conversation(
        session, current_user=current_user, conversation_id=conversation_id
    )
    if conversation is None:
        raise ConversationNotFoundError

    await _self_heal_orphan_streaming_messages(
        session, tenant_id=current_user.auth.tenant_id, conversation_id=conversation_id
    )
    await session.commit()

    messages = list(
        (
            await session.scalars(
                select(Message)
                .where(
                    Message.tenant_id == current_user.auth.tenant_id,
                    Message.conversation_id == conversation_id,
                )
                .order_by(Message.ordinal.asc())
            )
        ).all()
    )
    assistant_message_ids = [
        message.id for message in messages if message.role is MessageRole.ASSISTANT
    ]
    citations_by_message = await _load_citations_by_message(
        session,
        tenant_id=current_user.auth.tenant_id,
        message_ids=assistant_message_ids,
    )
    feedback_by_message = await _load_feedback_by_message(
        session,
        tenant_id=current_user.auth.tenant_id,
        user_id=current_user.auth.user_id,
        message_ids=assistant_message_ids,
    )
    return _to_conversation_detail(
        conversation,
        [
            _to_message_detail(
                message,
                citations=citations_by_message.get(message.id, []),
                feedback=feedback_by_message.get(message.id),
            )
            for message in messages
        ],
    )


async def begin_message_turn(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    conversation: Conversation,
    query: str,
    trace_id: str,
    requested_ids: list[UUID],
    settings: Settings,
) -> TurnContext:
    """Resolve scope, build history, and reserve one message turn atomically.

    The caller must have loaded ``conversation`` with ``with_for_update`` so the
    in-flight check and ordinal allocation are serialized across processes. This
    function commits the reservation so the pending assistant message becomes
    visible to concurrent requests (which then receive a 409).
    """
    tenant_id = current_user.auth.tenant_id
    conversation_scope = {UUID(item) for item in conversation.knowledge_base_scope}
    if requested_ids:
        requested_set = set(requested_ids)
        if not requested_set <= conversation_scope:
            raise InvalidScopeError("requested scope is not a subset of the conversation scope")
        candidate = sorted(requested_set)
    else:
        candidate = sorted(conversation_scope)

    if candidate:
        allowed_scope = await resolve_accessible_knowledge_base_ids(
            session, current_user=current_user, requested_ids=candidate
        )
    else:
        allowed_scope = []

    history = await _build_conversation_history(
        session,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
        limit=settings.rag_history_limit,
    )
    reserved = await _reserve_message_turn(
        session,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
        query=query,
        trace_id=trace_id,
        allowed_scope=allowed_scope,
        rag_pipeline_version=settings.rag_retrieval_config_version,
    )

    if conversation.title is None:
        conversation.title = _derive_title(query)
    conversation.updated_at = datetime.now(UTC)
    await session.commit()

    return TurnContext(allowed_scope=allowed_scope, history=history, reserved=reserved)


async def submit_feedback(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    message_id: UUID,
    rating: FeedbackRating,
    reason: str | None,
) -> Feedback:
    """Upsert the current user's feedback on one assistant message they own."""
    message = await session.scalar(
        select(Message)
        .join(
            Conversation,
            and_(
                Conversation.id == Message.conversation_id,
                Conversation.tenant_id == Message.tenant_id,
            ),
        )
        .where(
            Message.id == message_id,
            Message.tenant_id == current_user.auth.tenant_id,
            Conversation.created_by_user_id == current_user.auth.user_id,
            Conversation.status != ConversationStatus.ARCHIVED,
        )
    )
    if message is None:
        raise ConversationNotFoundError
    if message.role is not MessageRole.ASSISTANT:
        raise FeedbackTargetError

    feedback = await session.scalar(
        select(MessageFeedback).where(
            MessageFeedback.tenant_id == current_user.auth.tenant_id,
            MessageFeedback.message_id == message_id,
            MessageFeedback.user_id == current_user.auth.user_id,
        )
    )
    if feedback is None:
        feedback = MessageFeedback(
            tenant_id=current_user.auth.tenant_id,
            message_id=message_id,
            user_id=current_user.auth.user_id,
            rating=rating,
            reason=reason,
        )
        session.add(feedback)
    else:
        feedback.rating = rating
        feedback.reason = reason
    await session.flush()
    await session.commit()
    await session.refresh(feedback)
    return _to_feedback(feedback)


async def archive_conversation(
    session: AsyncSession, *, current_user: CurrentUser, conversation_id: UUID
) -> None:
    """Soft-delete (archive) an owned conversation; absent, archived, or foreign is a 404."""
    conversation = await session.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.tenant_id == current_user.auth.tenant_id,
            Conversation.created_by_user_id == current_user.auth.user_id,
        )
        .with_for_update()
    )
    if conversation is None or conversation.status is ConversationStatus.ARCHIVED:
        raise ConversationNotFoundError
    conversation.status = ConversationStatus.ARCHIVED
    await session.commit()


async def _self_heal_orphan_streaming_messages(
    session: AsyncSession, *, tenant_id: UUID, conversation_id: UUID
) -> None:
    """Mark stale in-flight streaming messages as cancelled so history never sticks."""
    cutoff = datetime.now(UTC) - timedelta(seconds=STREAMING_ORPHAN_MAX_AGE_SECONDS)
    await session.execute(
        update(Message)
        .where(
            Message.tenant_id == tenant_id,
            Message.conversation_id == conversation_id,
            Message.status == MessageStatus.STREAMING,
            Message.created_at < cutoff,
        )
        .values(status=MessageStatus.CANCELLED)
    )


async def _load_owned_conversation(
    session: AsyncSession, *, current_user: CurrentUser, conversation_id: UUID
) -> Conversation | None:
    return await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.tenant_id == current_user.auth.tenant_id,
            Conversation.created_by_user_id == current_user.auth.user_id,
            Conversation.status != ConversationStatus.ARCHIVED,
        )
    )


async def _build_conversation_history(
    session: AsyncSession, *, tenant_id: UUID, conversation_id: UUID, limit: int
) -> list[InternalHistoryMessage]:
    """Return the most recent completed messages with their frozen citations."""
    messages = list(
        (
            await session.scalars(
                select(Message)
                .where(
                    Message.tenant_id == tenant_id,
                    Message.conversation_id == conversation_id,
                    Message.status == MessageStatus.COMPLETED,
                )
                .order_by(Message.ordinal.asc())
            )
        ).all()
    )[-limit:]
    assistant_message_ids = [
        message.id for message in messages if message.role is MessageRole.ASSISTANT
    ]
    citations_by_message = await _load_citations_by_message(
        session, tenant_id=tenant_id, message_ids=assistant_message_ids
    )

    history: list[InternalHistoryMessage] = []
    for message in messages:
        evidence: list[InternalHistoryEvidence] = []
        if message.role is MessageRole.ASSISTANT:
            evidence = [
                InternalHistoryEvidence(
                    evidence_id=citation.evidence_id,
                    document_id=citation.document_id,
                    chunk_id=citation.chunk_id,
                    document_version=citation.document_version,
                )
                for citation in citations_by_message.get(message.id, [])
            ]
        history.append(
            InternalHistoryMessage(
                role=message.role.value, content=message.content, evidence=evidence
            )
        )
    return history


async def _reserve_message_turn(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    conversation_id: UUID,
    query: str,
    trace_id: str,
    allowed_scope: list[UUID],
    rag_pipeline_version: str,
) -> ReservedTurn:
    """Insert the user message plus a pending assistant message and its RAG run."""
    in_flight = await session.scalar(
        select(Message.id)
        .where(
            Message.tenant_id == tenant_id,
            Message.conversation_id == conversation_id,
            Message.role == MessageRole.ASSISTANT,
            Message.status.in_([MessageStatus.PENDING, MessageStatus.STREAMING]),
        )
        .limit(1)
    )
    if in_flight is not None:
        raise TurnInFlightError

    next_ordinal = (
        int(
            await session.scalar(
                select(func.coalesce(func.max(Message.ordinal), -1)).where(
                    Message.tenant_id == tenant_id,
                    Message.conversation_id == conversation_id,
                )
            )
        )
        + 1
    )

    rag_run = RagRun(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        knowledge_base_scope=[str(item) for item in sorted(allowed_scope)],
        rag_pipeline_version=rag_pipeline_version,
    )
    session.add(rag_run)
    await session.flush()

    user_message = Message(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        ordinal=next_ordinal,
        role=MessageRole.USER,
        content=query,
        status=MessageStatus.COMPLETED,
        trace_id=trace_id,
    )
    assistant_message = Message(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        ordinal=next_ordinal + 1,
        role=MessageRole.ASSISTANT,
        content="",
        status=MessageStatus.STREAMING,
        trace_id=trace_id,
        rag_run_id=rag_run.id,
    )
    session.add_all([user_message, assistant_message])
    await session.flush()
    return ReservedTurn(
        user_message_id=user_message.id,
        assistant_message_id=assistant_message.id,
        rag_run_id=rag_run.id,
    )


async def _load_citations_by_message(
    session: AsyncSession, *, tenant_id: UUID, message_ids: list[UUID]
) -> dict[UUID, list[MessageCitation]]:
    if not message_ids:
        return {}
    citations: dict[UUID, list[MessageCitation]] = {}
    for citation in (
        await session.scalars(
            select(MessageCitation)
            .where(
                MessageCitation.tenant_id == tenant_id,
                MessageCitation.message_id.in_(message_ids),
            )
            .order_by(MessageCitation.ordinal.asc())
        )
    ).all():
        citations.setdefault(citation.message_id, []).append(citation)
    return citations


async def _load_feedback_by_message(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID, message_ids: list[UUID]
) -> dict[UUID, MessageFeedback]:
    if not message_ids:
        return {}
    return {
        feedback.message_id: feedback
        for feedback in (
            await session.scalars(
                select(MessageFeedback).where(
                    MessageFeedback.tenant_id == tenant_id,
                    MessageFeedback.user_id == user_id,
                    MessageFeedback.message_id.in_(message_ids),
                )
            )
        ).all()
    }


def _derive_title(query: str) -> str:
    title = query.strip()
    return title if len(title) <= DERIVED_TITLE_MAX_LENGTH else title[:DERIVED_TITLE_MAX_LENGTH]


def _to_conversation_response(conversation: Conversation) -> ConversationResponse:
    return ConversationResponse(
        id=conversation.id,
        title=conversation.title,
        status=conversation.status,
        knowledge_base_scope=[UUID(item) for item in conversation.knowledge_base_scope],
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _to_conversation_summary(conversation: Conversation) -> ConversationSummary:
    return ConversationSummary(
        id=conversation.id,
        title=conversation.title,
        status=conversation.status,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _to_conversation_detail(
    conversation: Conversation, messages: list[MessageDetail]
) -> ConversationDetail:
    return ConversationDetail(
        id=conversation.id,
        title=conversation.title,
        status=conversation.status,
        knowledge_base_scope=[UUID(item) for item in conversation.knowledge_base_scope],
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=messages,
    )


def _to_message_detail(
    message: Message, *, citations: list[MessageCitation], feedback: MessageFeedback | None
) -> MessageDetail:
    return MessageDetail(
        id=message.id,
        ordinal=message.ordinal,
        role=message.role,
        content=message.content,
        status=message.status,
        result_type=message.result_type,
        trace_id=message.trace_id,
        llm_model=message.llm_model,
        citations=[_to_citation(citation) for citation in citations],
        my_feedback=_to_feedback(feedback) if feedback is not None else None,
        created_at=message.created_at,
    )


def _to_citation(citation: MessageCitation) -> Citation:
    return Citation(
        evidence_id=citation.evidence_id,
        original_filename=citation.original_filename,
        document_version=citation.document_version,
        section_path=citation.section_path,
        page_number=citation.page_number,
        title=citation.title,
        chunk_snapshot=citation.chunk_content_snapshot,
        ordinal=citation.ordinal,
    )


def _to_feedback(feedback: MessageFeedback) -> Feedback:
    return Feedback(
        id=feedback.id,
        message_id=feedback.message_id,
        rating=feedback.rating,
        reason=feedback.reason,
        created_at=feedback.created_at,
        updated_at=feedback.updated_at,
    )
