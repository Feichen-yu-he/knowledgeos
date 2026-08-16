"""FastAPI dependencies for the trusted, database-backed authorization context."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.security import (
    AuthenticationConfigurationError,
    TokenValidationError,
    decode_access_token,
)
from modules.identity.auth_service import AuthContext, CurrentUser, load_current_user
from modules.identity.models import UserStatus
from repositories.session import get_db_session

AUTHENTICATION_ERROR_DETAIL = "Authentication required"


def _authentication_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=AUTHENTICATION_ERROR_DETAIL,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CurrentUser:
    """Resolve the cookie token to a live user and database-fresh role context."""
    settings = get_settings()
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        raise _authentication_error()
    try:
        claims = decode_access_token(token, settings=settings)
    except TokenValidationError:
        raise _authentication_error() from None
    except AuthenticationConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is unavailable",
        ) from None

    current_user = await load_current_user(
        session,
        claims=claims,
        trace_id=getattr(request.state, "trace_id", "unknown"),
    )
    if current_user is None:
        raise _authentication_error()
    return current_user


async def require_active_user(
    current_user: Annotated[CurrentUser, Depends(require_current_user)],
) -> CurrentUser:
    """Require an active identity after token and tenant validation has succeeded."""
    if current_user.auth.user_status is not UserStatus.ACTIVE:
        raise _authentication_error()
    return current_user


def require_role(*role_codes: str) -> Callable[..., AuthContext]:
    """Return a dependency requiring one of the supplied live role codes."""
    allowed_role_codes = frozenset(role_codes)
    if not allowed_role_codes:
        raise ValueError("At least one role code is required")

    async def dependency(
        current_user: Annotated[CurrentUser, Depends(require_active_user)],
    ) -> AuthContext:
        if allowed_role_codes.isdisjoint(current_user.auth.role_codes):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return current_user.auth

    return dependency
