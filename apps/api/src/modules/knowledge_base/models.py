"""Knowledge-base persistence models and membership boundary."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from modules._types import enum_values
from repositories.base import Base


class KnowledgeBaseStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"


class KnowledgeBaseMemberRole(StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class KnowledgeBase(Base):
    """Tenant-owned logical knowledge space and lifecycle record."""

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_knowledge_bases_tenant_id"),
        # Soft-deleted knowledge bases release their (tenant_id, name) pair so the
        # name can be reused after deletion; only non-deleted rows stay unique.
        Index(
            "uq_knowledge_bases_tenant_name_live",
            "tenant_id",
            "name",
            unique=True,
            postgresql_where=text("status <> 'deleted'"),
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_knowledge_bases_creator_same_tenant",
            ondelete="RESTRICT",
        ),
        Index("ix_knowledge_bases_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[KnowledgeBaseStatus] = mapped_column(
        Enum(
            KnowledgeBaseStatus,
            name="knowledge_base_status",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'active'"),
    )
    created_by_user_id: Mapped[UUID] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeBaseMember(Base):
    """Tenant-safe membership record for knowledge-base authorization."""

    __tablename__ = "knowledge_base_members"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "knowledge_base_id", "user_id", name="uq_kb_members_tenant_kb_user"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "knowledge_base_id"],
            ["knowledge_bases.tenant_id", "knowledge_bases.id"],
            name="fk_kb_members_knowledge_base_same_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_kb_members_user_same_tenant",
            ondelete="CASCADE",
        ),
        # Explicit name keeps the model aligned with the index migration 0001
        # created (the column-level default would render a different name).
        Index("ix_kb_members_tenant_id", "tenant_id"),
        Index("ix_kb_members_tenant_user", "tenant_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    knowledge_base_id: Mapped[UUID] = mapped_column(nullable=False)
    user_id: Mapped[UUID] = mapped_column(nullable=False)
    member_role: Mapped[KnowledgeBaseMemberRole] = mapped_column(
        Enum(
            KnowledgeBaseMemberRole,
            name="knowledge_base_member_role",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'viewer'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
