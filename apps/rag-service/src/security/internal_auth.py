"""Constant-time internal service token validation."""

from __future__ import annotations

from secrets import compare_digest
from typing import Annotated

from fastapi import Header, HTTPException, Request, status

from core.config import Settings, get_settings

INTERNAL_TOKEN_HEADER = "X-KnowledgeOS-Internal-Token"


def require_internal_token(
    request: Request,
    token: Annotated[str | None, Header(alias=INTERNAL_TOKEN_HEADER)] = None,
) -> None:
    """Reject missing and invalid tokens without logging either token value."""
    active_settings: Settings = getattr(request.app.state, "settings", get_settings())
    expected = active_settings.rag_internal_service_token.get_secret_value()
    if token is None or not compare_digest(token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
