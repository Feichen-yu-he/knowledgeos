"""Request and response DTOs for tenant-scoped knowledge-base management."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from modules.knowledge_base.models import KnowledgeBaseMemberRole, KnowledgeBaseStatus


class CreateKnowledgeBaseRequest(BaseModel):
    name: str = Field(max_length=255)
    description: str | None = None


class AddKnowledgeBaseMemberRequest(BaseModel):
    user_id: UUID
    member_role: KnowledgeBaseMemberRole


class KnowledgeBaseResponse(BaseModel):
    id: UUID
    name: str
    description: str | None
    status: KnowledgeBaseStatus
    member_role: KnowledgeBaseMemberRole | None
    document_count: int
    member_count: int
    created_at: datetime
    updated_at: datetime


class KnowledgeBaseListResponse(BaseModel):
    items: list[KnowledgeBaseResponse]


class KnowledgeBaseMemberResponse(BaseModel):
    user_id: UUID
    email: str
    display_name: str
    member_role: KnowledgeBaseMemberRole
    created_at: datetime


class KnowledgeBaseMemberListResponse(BaseModel):
    items: list[KnowledgeBaseMemberResponse]
