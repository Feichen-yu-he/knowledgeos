"""Database-backed local authentication and real-time authorization-context loading."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import AccessTokenClaims, verify_password
from modules.identity.models import Role, RoleStatus, User, UserRole, UserStatus
from modules.tenant.models import Tenant, TenantStatus


@dataclass(frozen=True, slots=True)
class AuthContext:
    user_id: UUID
    tenant_id: UUID
    user_status: UserStatus
    role_codes: tuple[str, ...]
    trace_id: str


@dataclass(frozen=True, slots=True)
class CurrentUser:
    user: User
    tenant: Tenant
    auth: AuthContext


async def authenticate_local_user(
    session: AsyncSession, *, email: str, password: str, trace_id: str
) -> CurrentUser | None:
    """Authenticate one active local user without exposing account-existence information."""
    users = list(
        (
            await session.scalars(
                select(User).where(User.email == email.strip().lower()).order_by(User.id)
            )
        ).all()
    )
    if len(users) != 1:
        return None

    user = users[0]
    password_ok = await asyncio.to_thread(verify_password, password, user.password_hash)
    if user.status is not UserStatus.ACTIVE or not password_ok:
        return None
    return await _build_current_user(
        session,
        user=user,
        expected_tenant_id=user.tenant_id,
        trace_id=trace_id,
    )


async def load_current_user(
    session: AsyncSession, *, claims: AccessTokenClaims, trace_id: str
) -> CurrentUser | None:
    """Load live user and roles, rejecting a token whose tenant differs from database state."""
    user = await session.get(User, claims.user_id)
    if user is None:
        return None
    return await _build_current_user(
        session,
        user=user,
        expected_tenant_id=claims.tenant_id,
        trace_id=trace_id,
    )


async def _build_current_user(
    session: AsyncSession, *, user: User, expected_tenant_id: UUID, trace_id: str
) -> CurrentUser | None:
    if user.tenant_id != expected_tenant_id:
        return None
    tenant = await session.get(Tenant, user.tenant_id)
    if tenant is None or tenant.status is not TenantStatus.ACTIVE:
        return None
    role_codes = await _load_active_role_codes(session, user_id=user.id, tenant_id=user.tenant_id)
    return CurrentUser(
        user=user,
        tenant=tenant,
        auth=AuthContext(
            user_id=user.id,
            tenant_id=user.tenant_id,
            user_status=user.status,
            role_codes=role_codes,
            trace_id=trace_id,
        ),
    )


async def _load_active_role_codes(
    session: AsyncSession, *, user_id: UUID, tenant_id: UUID
) -> tuple[str, ...]:
    statement: Select[tuple[str]] = (
        select(Role.code)
        .join(
            UserRole,
            (UserRole.role_id == Role.id) & (UserRole.tenant_id == Role.tenant_id),
        )
        .where(
            UserRole.tenant_id == tenant_id,
            UserRole.user_id == user_id,
            Role.status == RoleStatus.ACTIVE,
        )
    )
    role_codes = (await session.scalars(statement)).all()
    return tuple(sorted(set(role_codes)))
