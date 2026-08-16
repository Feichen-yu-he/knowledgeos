"""Local login, logout, and current-user endpoints for Sprint 0."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_active_user
from api.schemas.auth import AuthenticatedUserResponse, AuthMeResponse, LoginRequest, TenantResponse
from core.config import get_settings
from core.security import AuthenticationConfigurationError, create_access_token
from modules.identity.auth_service import CurrentUser, authenticate_local_user
from repositories.session import get_db_session

router = APIRouter(prefix="/auth")


@router.post("/login", response_model=AuthMeResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthMeResponse:
    """Authenticate an active local user and set a short-lived HttpOnly access cookie."""
    current_user = await authenticate_local_user(
        session,
        email=payload.email,
        password=payload.password,
        trace_id=getattr(request.state, "trace_id", "unknown"),
    )
    if current_user is None:
        raise _invalid_login_error()

    settings = get_settings()
    try:
        access_token = create_access_token(
            user_id=current_user.auth.user_id,
            tenant_id=current_user.auth.tenant_id,
            settings=settings,
        )
    except AuthenticationConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is unavailable",
        ) from None

    response.set_cookie(
        key=settings.auth_cookie_name,
        value=access_token,
        max_age=settings.auth_access_token_ttl_minutes * 60,
        httponly=settings.auth_cookie_httponly,
        secure=settings.auth_cookie_secure,
        samesite=settings.auth_cookie_samesite,
        domain=settings.auth_cookie_domain,
        path="/",
    )
    return _to_auth_response(current_user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout() -> Response:
    """Clear the access cookie without disclosing or persisting token state."""
    settings = get_settings()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        key=settings.auth_cookie_name,
        domain=settings.auth_cookie_domain,
        path="/",
        secure=settings.auth_cookie_secure,
        httponly=settings.auth_cookie_httponly,
        samesite=settings.auth_cookie_samesite,
    )
    return response


@router.get("/me", response_model=AuthMeResponse)
async def get_me(
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
) -> AuthMeResponse:
    """Return the current active user and roles loaded from the database for this request."""
    return _to_auth_response(current_user)


def _to_auth_response(current_user: CurrentUser) -> AuthMeResponse:
    return AuthMeResponse(
        user=AuthenticatedUserResponse(
            id=current_user.user.id,
            email=current_user.user.email,
            display_name=current_user.user.display_name,
        ),
        tenant=TenantResponse(
            id=current_user.tenant.id,
            name=current_user.tenant.name,
            slug=current_user.tenant.slug,
        ),
        roles=list(current_user.auth.role_codes),
    )


def _invalid_login_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password",
        headers={"WWW-Authenticate": "Bearer"},
    )
