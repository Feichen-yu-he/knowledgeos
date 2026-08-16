"""Explicit, development-only local identity bootstrap command."""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from core.config import get_settings
from core.security import hash_password
from modules.identity.models import Role, RoleStatus, User, UserRole, UserStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import AsyncSessionLocal

DEVELOPMENT_ENVS = frozenset({"development", "dev", "local", "test"})
DEFAULT_ROLE_CODES = ("admin", "knowledge_manager", "employee")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a local KnowledgeOS tenant, administrator, and foundation roles."
    )
    parser.add_argument("--tenant-name", required=True)
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-password", required=True)
    parser.add_argument("--admin-display-name", required=True)
    parser.add_argument(
        "--role-code",
        action="append",
        help="Foundation role code. Repeat to override the development defaults.",
    )
    return parser.parse_args()


async def bootstrap_development_identity(args: argparse.Namespace) -> None:
    """Persist one development tenant, its administrator, and tenant-scoped base roles."""
    settings = get_settings()
    if settings.app_env.lower() not in DEVELOPMENT_ENVS:
        raise RuntimeError(
            "The local identity bootstrap command is restricted to development environments"
        )

    role_codes = tuple(dict.fromkeys(args.role_code or DEFAULT_ROLE_CODES))
    if "admin" not in role_codes:
        raise ValueError("At least the admin role code is required for the bootstrap administrator")

    async with AsyncSessionLocal() as session:
        async with session.begin():
            existing_tenant = await session.scalar(
                select(Tenant.id).where(Tenant.slug == args.tenant_slug)
            )
            if existing_tenant is not None:
                raise ValueError(f"Tenant slug already exists: {args.tenant_slug}")

            tenant = Tenant(
                name=args.tenant_name,
                slug=args.tenant_slug,
                status=TenantStatus.ACTIVE,
            )
            session.add(tenant)
            await session.flush()

            admin = User(
                tenant_id=tenant.id,
                email=args.admin_email.strip().lower(),
                display_name=args.admin_display_name,
                password_hash=hash_password(args.admin_password),
                status=UserStatus.ACTIVE,
            )
            session.add(admin)
            await session.flush()

            roles = [
                Role(
                    tenant_id=tenant.id,
                    code=role_code,
                    display_name=role_code.replace("_", " ").title(),
                    status=RoleStatus.ACTIVE,
                )
                for role_code in role_codes
            ]
            session.add_all(roles)
            await session.flush()

            admin_role = next(role for role in roles if role.code == "admin")
            session.add(UserRole(tenant_id=tenant.id, user_id=admin.id, role_id=admin_role.id))


def main() -> None:
    """Run the development-only bootstrap command."""
    asyncio.run(bootstrap_development_identity(parse_arguments()))


if __name__ == "__main__":
    main()
