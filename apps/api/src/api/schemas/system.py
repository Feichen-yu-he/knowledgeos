"""Schemas for operational endpoints."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    trace_id: str
