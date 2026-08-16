"""Request and response DTOs for the local authentication boundary."""

from uuid import UUID

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class AuthenticatedUserResponse(BaseModel):
    id: UUID
    email: str
    display_name: str


class TenantResponse(BaseModel):
    id: UUID
    name: str
    slug: str


class AuthMeResponse(BaseModel):
    user: AuthenticatedUserResponse
    tenant: TenantResponse
    roles: list[str]
