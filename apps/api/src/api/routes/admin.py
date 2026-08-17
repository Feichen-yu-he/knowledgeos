"""Admin-only operational endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_role
from api.schemas.quality_dashboard import QualityDashboardResponse
from modules.identity.auth_service import AuthContext
from repositories.session import get_db_session
from services.quality_dashboard import get_quality_dashboard as build_quality_dashboard

router = APIRouter(prefix="/admin")


@router.get("/quality-dashboard", response_model=QualityDashboardResponse)
async def get_quality_dashboard(
    auth: Annotated[AuthContext, Depends(require_role("admin"))],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> QualityDashboardResponse:
    """Return the tenant's data-engineering quality and processing metrics."""
    return await build_quality_dashboard(session, tenant_id=auth.tenant_id)
