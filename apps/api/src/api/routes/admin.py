"""Admin-only operational endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_role
from api.schemas.lineage import MessageLineageResponse
from api.schemas.quality_dashboard import QualityDashboardResponse
from modules.identity.auth_service import AuthContext
from repositories.session import get_db_session
from services.lineage import MessageLineageNotFoundError, get_message_lineage
from services.quality_dashboard import get_quality_dashboard as build_quality_dashboard

router = APIRouter(prefix="/admin")


@router.get("/quality-dashboard", response_model=QualityDashboardResponse)
async def get_quality_dashboard(
    auth: Annotated[AuthContext, Depends(require_role("admin"))],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> QualityDashboardResponse:
    """Return the tenant's data-engineering quality and processing metrics."""
    return await build_quality_dashboard(session, tenant_id=auth.tenant_id)


@router.get("/lineage/{message_id}", response_model=MessageLineageResponse)
async def get_message_lineage_route(
    message_id: UUID,
    auth: Annotated[AuthContext, Depends(require_role("admin"))],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MessageLineageResponse:
    """Return the answer-to-source trace chain for one message."""
    try:
        return await get_message_lineage(session, tenant_id=auth.tenant_id, message_id=message_id)
    except MessageLineageNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Message not found"
        ) from None
