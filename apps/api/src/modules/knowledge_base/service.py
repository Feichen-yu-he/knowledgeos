"""Tenant-scoped knowledge-base and membership operations with server-side authorization."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import case, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas.knowledge_base import KnowledgeBaseMemberResponse, KnowledgeBaseResponse
from modules.document.models import Document, DocumentStatus
from modules.identity.auth_service import CurrentUser
from modules.identity.models import User, UserStatus
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)

TENANT_MANAGER_ROLE_CODES = frozenset({"admin", "knowledge_manager"})


class KnowledgeBaseNotFoundError(LookupError):
    """Raised for absent, cross-tenant, deleted, or otherwise hidden knowledge bases."""


class KnowledgeBaseForbiddenError(PermissionError):
    """Raised when a visible member lacks the required management role."""


class KnowledgeBaseConflictError(ValueError):
    """Raised for tenant-local duplicate names or membership records."""


class KnowledgeBaseDeleteConflictError(ValueError):
    """Raised when a knowledge base cannot be deleted because it still contains documents."""


@dataclass(frozen=True, slots=True)
class _KnowledgeBaseRow:
    knowledge_base: KnowledgeBase
    member_role: KnowledgeBaseMemberRole | None
    document_count: int
    member_count: int


def has_tenant_management_role(current_user: CurrentUser) -> bool:
    """Return whether a user has a tenant-wide knowledge-base management role."""
    return not TENANT_MANAGER_ROLE_CODES.isdisjoint(current_user.auth.role_codes)


async def list_knowledge_bases(
    session: AsyncSession, *, current_user: CurrentUser
) -> list[KnowledgeBaseResponse]:
    """List only knowledge bases visible to the active user within their tenant."""
    tenant_id = current_user.auth.tenant_id
    member_role = (
        select(KnowledgeBaseMember.member_role)
        .where(
            KnowledgeBaseMember.tenant_id == tenant_id,
            KnowledgeBaseMember.knowledge_base_id == KnowledgeBase.id,
            KnowledgeBaseMember.user_id == current_user.auth.user_id,
        )
        .correlate(KnowledgeBase)
        .scalar_subquery()
    )
    document_count = (
        select(func.count(Document.id))
        .where(
            Document.tenant_id == tenant_id,
            Document.knowledge_base_id == KnowledgeBase.id,
            Document.status != DocumentStatus.DELETED,
        )
        .correlate(KnowledgeBase)
        .scalar_subquery()
    )
    member_count = (
        select(func.count(KnowledgeBaseMember.id))
        .where(
            KnowledgeBaseMember.tenant_id == tenant_id,
            KnowledgeBaseMember.knowledge_base_id == KnowledgeBase.id,
        )
        .correlate(KnowledgeBase)
        .scalar_subquery()
    )
    statement = select(KnowledgeBase, member_role, document_count, member_count).where(
        KnowledgeBase.tenant_id == tenant_id,
        KnowledgeBase.status != KnowledgeBaseStatus.DELETED,
    )
    if not has_tenant_management_role(current_user):
        statement = statement.where(
            exists(
                select(1).where(
                    KnowledgeBaseMember.tenant_id == tenant_id,
                    KnowledgeBaseMember.knowledge_base_id == KnowledgeBase.id,
                    KnowledgeBaseMember.user_id == current_user.auth.user_id,
                )
            )
        )
    statement = statement.order_by(KnowledgeBase.updated_at.desc(), KnowledgeBase.id.desc())
    rows = (await session.execute(statement)).all()
    return [_to_knowledge_base_response(_KnowledgeBaseRow(*row)) for row in rows]


async def create_knowledge_base(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    name: str,
    description: str | None,
) -> KnowledgeBaseResponse:
    """Create a knowledge base and its creator-owner membership in one transaction."""
    if not has_tenant_management_role(current_user):
        raise KnowledgeBaseForbiddenError

    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("Knowledge-base name must not be blank")
    normalized_description = description.strip() if description is not None else None
    if normalized_description == "":
        normalized_description = None

    try:
        existing_id = await session.scalar(
            select(KnowledgeBase.id).where(
                KnowledgeBase.tenant_id == current_user.auth.tenant_id,
                KnowledgeBase.name == normalized_name,
            )
        )
        if existing_id is not None:
            raise KnowledgeBaseConflictError("Knowledge-base name already exists")

        knowledge_base = KnowledgeBase(
            tenant_id=current_user.auth.tenant_id,
            name=normalized_name,
            description=normalized_description,
            status=KnowledgeBaseStatus.ACTIVE,
            created_by_user_id=current_user.auth.user_id,
        )
        session.add(knowledge_base)
        await session.flush()
        session.add(
            KnowledgeBaseMember(
                tenant_id=current_user.auth.tenant_id,
                knowledge_base_id=knowledge_base.id,
                user_id=current_user.auth.user_id,
                member_role=KnowledgeBaseMemberRole.OWNER,
            )
        )
        await session.flush()
        await session.commit()
    except KnowledgeBaseConflictError:
        await session.rollback()
        raise
    except IntegrityError as error:
        await session.rollback()
        raise KnowledgeBaseConflictError("Knowledge-base name already exists") from error

    return KnowledgeBaseResponse(
        id=knowledge_base.id,
        name=knowledge_base.name,
        description=knowledge_base.description,
        status=knowledge_base.status,
        member_role=KnowledgeBaseMemberRole.OWNER,
        document_count=0,
        member_count=1,
        created_at=knowledge_base.created_at,
        updated_at=knowledge_base.updated_at,
    )


async def list_knowledge_base_members(
    session: AsyncSession, *, current_user: CurrentUser, knowledge_base_id: UUID
) -> list[KnowledgeBaseMemberResponse]:
    """Return members only after tenant-wide or membership visibility is established."""
    await _get_visible_knowledge_base(
        session,
        current_user=current_user,
        knowledge_base_id=knowledge_base_id,
    )
    role_order = case(
        (KnowledgeBaseMember.member_role == KnowledgeBaseMemberRole.OWNER, 0),
        (KnowledgeBaseMember.member_role == KnowledgeBaseMemberRole.EDITOR, 1),
        else_=2,
    )
    statement = (
        select(KnowledgeBaseMember, User.email, User.display_name)
        .join(
            User,
            (User.id == KnowledgeBaseMember.user_id)
            & (User.tenant_id == KnowledgeBaseMember.tenant_id),
        )
        .where(
            KnowledgeBaseMember.tenant_id == current_user.auth.tenant_id,
            KnowledgeBaseMember.knowledge_base_id == knowledge_base_id,
        )
        .order_by(role_order, KnowledgeBaseMember.created_at, KnowledgeBaseMember.user_id)
    )
    return [
        KnowledgeBaseMemberResponse(
            user_id=member.user_id,
            email=email,
            display_name=display_name,
            member_role=member.member_role,
            created_at=member.created_at,
        )
        for member, email, display_name in (await session.execute(statement)).all()
    ]


async def add_knowledge_base_member(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
    user_id: UUID,
    member_role: KnowledgeBaseMemberRole,
) -> KnowledgeBaseMemberResponse:
    """Add an active same-tenant user when the requester has tenant or owner authority."""
    requester_role = await _get_member_role(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
        user_id=current_user.auth.user_id,
    )
    knowledge_base = await _get_tenant_knowledge_base(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
    )
    if knowledge_base is None:
        raise KnowledgeBaseNotFoundError
    if not has_tenant_management_role(current_user):
        if requester_role is None:
            raise KnowledgeBaseNotFoundError
        if requester_role is not KnowledgeBaseMemberRole.OWNER:
            raise KnowledgeBaseForbiddenError

    target_user = await session.scalar(
        select(User).where(
            User.id == user_id,
            User.tenant_id == current_user.auth.tenant_id,
            User.status == UserStatus.ACTIVE,
        )
    )
    if target_user is None:
        raise KnowledgeBaseNotFoundError

    try:
        existing_member_id = await session.scalar(
            select(KnowledgeBaseMember.id).where(
                KnowledgeBaseMember.tenant_id == current_user.auth.tenant_id,
                KnowledgeBaseMember.knowledge_base_id == knowledge_base_id,
                KnowledgeBaseMember.user_id == user_id,
            )
        )
        if existing_member_id is not None:
            raise KnowledgeBaseConflictError("Knowledge-base member already exists")
        member = KnowledgeBaseMember(
            tenant_id=current_user.auth.tenant_id,
            knowledge_base_id=knowledge_base_id,
            user_id=user_id,
            member_role=member_role,
        )
        session.add(member)
        await session.flush()
        await session.commit()
    except KnowledgeBaseConflictError:
        await session.rollback()
        raise
    except IntegrityError as error:
        await session.rollback()
        raise KnowledgeBaseConflictError("Knowledge-base member already exists") from error

    return KnowledgeBaseMemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        display_name=target_user.display_name,
        member_role=member.member_role,
        created_at=member.created_at,
    )


async def delete_knowledge_base(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
) -> None:
    """Soft-delete an empty knowledge base that the requester manages or owns.

    Deleting only moves the status to ``deleted``; the existing ``status != deleted`` and
    ``status == active`` filters then hide it from listings and retrieval without leaving any
    orphaned document vectors, because the caller must first delete every non-deleted document.
    """
    knowledge_base = await _get_tenant_knowledge_base(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
    )
    if knowledge_base is None:
        raise KnowledgeBaseNotFoundError
    requester_role = await _get_member_role(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
        user_id=current_user.auth.user_id,
    )
    if not has_tenant_management_role(current_user):
        if requester_role is None:
            raise KnowledgeBaseNotFoundError
        if requester_role is not KnowledgeBaseMemberRole.OWNER:
            raise KnowledgeBaseForbiddenError

    has_documents = await session.scalar(
        select(Document.id)
        .where(
            Document.tenant_id == current_user.auth.tenant_id,
            Document.knowledge_base_id == knowledge_base_id,
            Document.status != DocumentStatus.DELETED,
        )
        .limit(1)
    )
    if has_documents is not None:
        raise KnowledgeBaseDeleteConflictError(
            "Knowledge base still contains documents; delete them first"
        )

    knowledge_base.status = KnowledgeBaseStatus.DELETED
    await session.commit()


async def _get_visible_knowledge_base(
    session: AsyncSession, *, current_user: CurrentUser, knowledge_base_id: UUID
) -> KnowledgeBase:
    knowledge_base = await _get_tenant_knowledge_base(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
    )
    if knowledge_base is None:
        raise KnowledgeBaseNotFoundError
    if has_tenant_management_role(current_user):
        return knowledge_base
    member_role = await _get_member_role(
        session,
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base_id,
        user_id=current_user.auth.user_id,
    )
    if member_role is None:
        raise KnowledgeBaseNotFoundError
    return knowledge_base


async def _get_tenant_knowledge_base(
    session: AsyncSession, *, tenant_id: UUID, knowledge_base_id: UUID
) -> KnowledgeBase | None:
    return await session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.status != KnowledgeBaseStatus.DELETED,
        )
    )


async def _get_member_role(
    session: AsyncSession, *, tenant_id: UUID, knowledge_base_id: UUID, user_id: UUID
) -> KnowledgeBaseMemberRole | None:
    return await session.scalar(
        select(KnowledgeBaseMember.member_role).where(
            KnowledgeBaseMember.tenant_id == tenant_id,
            KnowledgeBaseMember.knowledge_base_id == knowledge_base_id,
            KnowledgeBaseMember.user_id == user_id,
        )
    )


def _to_knowledge_base_response(row: _KnowledgeBaseRow) -> KnowledgeBaseResponse:
    return KnowledgeBaseResponse(
        id=row.knowledge_base.id,
        name=row.knowledge_base.name,
        description=row.knowledge_base.description,
        status=row.knowledge_base.status,
        member_role=row.member_role,
        document_count=row.document_count,
        member_count=row.member_count,
        created_at=row.knowledge_base.created_at,
        updated_at=row.knowledge_base.updated_at,
    )
