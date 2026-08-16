"""Database-backed, request-time knowledge-base access-scope resolution."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.identity.auth_service import CurrentUser
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseMember, KnowledgeBaseStatus
from modules.knowledge_base.service import has_tenant_management_role


async def resolve_accessible_knowledge_base_ids(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    requested_ids: list[UUID] | None = None,
) -> list[UUID]:
    """Return the request-time tenant-safe intersection of active KB access and requested IDs."""
    statement = select(KnowledgeBase.id).where(
        KnowledgeBase.tenant_id == current_user.auth.tenant_id,
        KnowledgeBase.status == KnowledgeBaseStatus.ACTIVE,
    )
    if requested_ids:
        statement = statement.where(KnowledgeBase.id.in_(set(requested_ids)))
    if not has_tenant_management_role(current_user):
        statement = statement.join(
            KnowledgeBaseMember,
            (KnowledgeBaseMember.tenant_id == KnowledgeBase.tenant_id)
            & (KnowledgeBaseMember.knowledge_base_id == KnowledgeBase.id),
        ).where(KnowledgeBaseMember.user_id == current_user.auth.user_id)
    return list((await session.scalars(statement.order_by(KnowledgeBase.id))).all())
