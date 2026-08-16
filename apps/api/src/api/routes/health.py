"""Non-business operational endpoints."""

from fastapi import APIRouter, Request, status

from api.schemas.system import HealthResponse
from core.config import get_settings

router = APIRouter()


@router.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check(request: Request) -> HealthResponse:
    """Return application liveness without probing external dependencies."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        trace_id=request.state.trace_id,
    )
