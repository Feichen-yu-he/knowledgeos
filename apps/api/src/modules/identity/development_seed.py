"""Explicit development/test seeder for a tenant administrator and employee identity."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.security import hash_password
from modules.identity.models import Role, RoleStatus, User, UserRole, UserStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import AsyncSessionLocal

DEVELOPMENT_ENVS = frozenset({"development", "dev", "local", "test"})
FOUNDATION_ROLE_CODES = ("admin", "knowledge_manager", "employee")


@dataclass(frozen=True, slots=True)
class SeededIdentityData:
    tenant_id: UUID
    admin_user_id: UUID
    employee_user_id: UUID


def ensure_development_or_test_environment(app_env: str) -> None:
    """Reject production-like environments before opening a database transaction."""
    if app_env.lower() not in DEVELOPMENT_ENVS:
        raise RuntimeError("The development identity seeder is restricted to development and test")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotently seed one local tenant with an admin and employee user."
    )
    parser.add_argument("--tenant-name", required=True)
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-password", required=True)
    parser.add_argument("--admin-display-name", required=True)
    parser.add_argument("--employee-email", required=True)
    parser.add_argument("--employee-password", required=True)
    parser.add_argument("--employee-display-name", required=True)
    return parser.parse_args()


async def seed_development_identities(args: argparse.Namespace) -> SeededIdentityData:
    """Create or refresh local-only identities and role grants inside one tenant."""
    ensure_development_or_test_environment(get_settings().app_env)
    admin_email = _normalize_email(args.admin_email)
    employee_email = _normalize_email(args.employee_email)
    if admin_email == employee_email:
        raise ValueError("Admin and employee email addresses must differ")

    async with AsyncSessionLocal() as session:
        async with session.begin():
            tenant = await _get_or_create_tenant(
                session,
                name=args.tenant_name.strip(),
                slug=args.tenant_slug.strip(),
            )
            roles = await _get_or_create_foundation_roles(session, tenant_id=tenant.id)
            admin = await _get_or_create_user(
                session,
                tenant_id=tenant.id,
                email=admin_email,
                password=args.admin_password,
                display_name=args.admin_display_name.strip(),
            )
            employee = await _get_or_create_user(
                session,
                tenant_id=tenant.id,
                email=employee_email,
                password=args.employee_password,
                display_name=args.employee_display_name.strip(),
            )
            await _ensure_role_grant(
                session, tenant_id=tenant.id, user_id=admin.id, role_id=roles["admin"].id
            )
            await _ensure_role_grant(
                session, tenant_id=tenant.id, user_id=employee.id, role_id=roles["employee"].id
            )
            return SeededIdentityData(
                tenant_id=tenant.id,
                admin_user_id=admin.id,
                employee_user_id=employee.id,
            )


async def _get_or_create_tenant(session: AsyncSession, *, name: str, slug: str) -> Tenant:
    if not name or not slug:
        raise ValueError("Tenant name and slug are required")
    tenant = await session.scalar(select(Tenant).where(Tenant.slug == slug))
    if tenant is None:
        tenant = Tenant(name=name, slug=slug, status=TenantStatus.ACTIVE)
        session.add(tenant)
        await session.flush()
    else:
        tenant.status = TenantStatus.ACTIVE
    return tenant


async def _get_or_create_foundation_roles(
    session: AsyncSession, *, tenant_id: UUID
) -> dict[str, Role]:
    existing_roles = {
        role.code: role
        for role in (
            await session.scalars(
                select(Role).where(
                    Role.tenant_id == tenant_id,
                    Role.code.in_(FOUNDATION_ROLE_CODES),
                )
            )
        ).all()
    }
    for role_code in FOUNDATION_ROLE_CODES:
        role = existing_roles.get(role_code)
        if role is None:
            role = Role(
                tenant_id=tenant_id,
                code=role_code,
                display_name=role_code.replace("_", " ").title(),
                status=RoleStatus.ACTIVE,
            )
            session.add(role)
            existing_roles[role_code] = role
        else:
            role.status = RoleStatus.ACTIVE
    await session.flush()
    return existing_roles


async def _get_or_create_user(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    email: str,
    password: str,
    display_name: str,
) -> User:
    if not password or not display_name:
        raise ValueError("Password and display name are required")
    user = await session.scalar(
        select(User).where(User.tenant_id == tenant_id, User.email == email)
    )
    if user is None:
        user = User(
            tenant_id=tenant_id,
            email=email,
            display_name=display_name,
            password_hash=hash_password(password),
            status=UserStatus.ACTIVE,
        )
        session.add(user)
        await session.flush()
    else:
        user.display_name = display_name
        user.password_hash = hash_password(password)
        user.status = UserStatus.ACTIVE
    return user


async def _ensure_role_grant(
    session: AsyncSession, *, tenant_id: UUID, user_id: UUID, role_id: UUID
) -> None:
    existing_grant = await session.scalar(
        select(UserRole.id).where(
            UserRole.tenant_id == tenant_id,
            UserRole.user_id == user_id,
            UserRole.role_id == role_id,
        )
    )
    if existing_grant is None:
        session.add(UserRole(tenant_id=tenant_id, user_id=user_id, role_id=role_id))


def _normalize_email(value: str) -> str:
    email = value.strip().lower()
    if not email:
        raise ValueError("Email is required")
    return email


def main() -> None:
    """Run the explicit local-only identity seeder."""
    asyncio.run(seed_development_identities(parse_arguments()))


if __name__ == "__main__":
    main()
