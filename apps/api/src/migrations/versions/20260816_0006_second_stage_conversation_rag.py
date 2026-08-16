# ruff: noqa: E501

"""Add the second-stage conversation, message, RAG-run, citation, and feedback schema.

Also extends document_chunks with the keyword-search pair (search_text and the
generated search_vector tsvector with a GIN index) and the tenant/id unique key
required before citations can reference chunks with a same-tenant foreign key.

Revision ID: 20260816_0006
Revises: 20260816_0005
Create Date: 2026-08-16 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260816_0006"
down_revision: str | Sequence[str] | None = "20260816_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

conversation_status = postgresql.ENUM(
    "active", "archived", name="conversation_status", create_type=False
)
message_role = postgresql.ENUM("user", "assistant", name="message_role", create_type=False)
message_status = postgresql.ENUM(
    "pending",
    "streaming",
    "completed",
    "failed",
    "cancelled",
    name="message_status",
    create_type=False,
)
result_type = postgresql.ENUM(
    "answered",
    "refused_no_scope",
    "refused_no_evidence",
    "needs_clarification",
    "degraded",
    "failed",
    name="result_type",
    create_type=False,
)
feedback_rating = postgresql.ENUM(
    "helpful", "not_helpful", name="feedback_rating", create_type=False
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in (
        conversation_status,
        message_role,
        message_status,
        result_type,
        feedback_rating,
    ):
        enum_type.create(bind, checkfirst=True)

    # Citation foreign keys require document_chunks to expose (tenant_id, id) as a
    # unique target; id is already the primary key, so this cannot conflict with
    # data.  Created before the tables that reference it.
    op.create_unique_constraint(
        "uq_document_chunks_tenant_id", "document_chunks", ["tenant_id", "id"]
    )

    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column(
            "status", conversation_status, server_default=sa.text("'active'"), nullable=False
        ),
        sa.Column(
            "knowledge_base_scope",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_creator_same_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id"),
    )
    op.create_index("ix_conversations_tenant_id", "conversations", ["tenant_id"], unique=False)
    op.create_index(
        "ix_conversations_tenant_created_by",
        "conversations",
        ["tenant_id", "created_by_user_id"],
        unique=False,
    )

    op.create_table(
        "rag_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column(
            "knowledge_base_scope",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "keyword_candidate_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "vector_candidate_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "fused_candidate_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "reranked_candidate_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "context_evidence_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("result_type", result_type, nullable=True),
        sa.Column("degraded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "degradation_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("retrieval_ms", sa.Integer(), nullable=True),
        sa.Column("fusion_ms", sa.Integer(), nullable=True),
        sa.Column("rerank_ms", sa.Integer(), nullable=True),
        sa.Column("generation_ms", sa.Integer(), nullable=True),
        sa.Column("total_ms", sa.Integer(), nullable=True),
        sa.Column("embedding_model_version", sa.String(length=64), nullable=True),
        sa.Column("reranker_model_version", sa.String(length=64), nullable=True),
        sa.Column("llm_model", sa.String(length=255), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("rag_pipeline_version", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "keyword_candidate_count >= 0", name="ck_rag_runs_keyword_count_nonnegative"
        ),
        sa.CheckConstraint(
            "vector_candidate_count >= 0", name="ck_rag_runs_vector_count_nonnegative"
        ),
        sa.CheckConstraint(
            "fused_candidate_count >= 0", name="ck_rag_runs_fused_count_nonnegative"
        ),
        sa.CheckConstraint(
            "reranked_candidate_count >= 0", name="ck_rag_runs_reranked_count_nonnegative"
        ),
        sa.CheckConstraint(
            "context_evidence_count >= 0", name="ck_rag_runs_context_count_nonnegative"
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_rag_runs_conversation_same_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_rag_runs_tenant_id"),
    )
    op.create_index("ix_rag_runs_tenant_id", "rag_runs", ["tenant_id"], unique=False)
    op.create_index(
        "ix_rag_runs_tenant_conversation",
        "rag_runs",
        ["tenant_id", "conversation_id"],
        unique=False,
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("ordinal", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("role", message_role, nullable=False),
        sa.Column("content", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("status", message_status, server_default=sa.text("'pending'"), nullable=False),
        sa.Column("result_type", result_type, nullable=True),
        sa.Column("trace_id", sa.String(length=255), nullable=False),
        sa.Column("llm_model", sa.String(length=255), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("rag_run_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("ordinal >= 0", name="ck_messages_ordinal_nonnegative"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_messages_conversation_same_tenant",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "rag_run_id"],
            ["rag_runs.tenant_id", "rag_runs.id"],
            name="fk_messages_rag_run_same_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_messages_tenant_id"),
    )
    op.create_index("ix_messages_tenant_id", "messages", ["tenant_id"], unique=False)
    op.create_index(
        "ix_messages_tenant_conversation",
        "messages",
        ["tenant_id", "conversation_id"],
        unique=False,
    )
    op.create_index(
        "uq_messages_rag_run",
        "messages",
        ["tenant_id", "rag_run_id"],
        unique=True,
        postgresql_where=sa.text("rag_run_id IS NOT NULL"),
    )

    op.create_table(
        "message_citations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("chunk_id", sa.UUID(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("section_path", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("chunk_content_snapshot", sa.Text(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("original_filename", sa.String(length=512), nullable=True),
        sa.Column(
            "display_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "document_version >= 1", name="ck_message_citations_document_version_positive"
        ),
        sa.CheckConstraint("ordinal >= 0", name="ck_message_citations_ordinal_nonnegative"),
        sa.CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="ck_message_citations_page_number_positive",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["messages.tenant_id", "messages.id"],
            name="fk_message_citations_message_same_tenant",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_message_citations_document_same_tenant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "chunk_id"],
            ["document_chunks.tenant_id", "document_chunks.id"],
            name="fk_message_citations_chunk_same_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_message_citations_tenant_id"),
        sa.UniqueConstraint(
            "tenant_id", "message_id", "evidence_id", name="uq_message_citations_message_evidence"
        ),
    )
    op.create_index(
        "ix_message_citations_tenant_id", "message_citations", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_message_citations_tenant_message",
        "message_citations",
        ["tenant_id", "message_id"],
        unique=False,
    )

    op.create_table(
        "message_feedback",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("rating", feedback_rating, nullable=False),
        sa.Column("reason", sa.String(length=2000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["messages.tenant_id", "messages.id"],
            name="fk_message_feedback_message_same_tenant",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_message_feedback_user_same_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "message_id", "user_id", name="uq_message_feedback_message_user"
        ),
    )
    op.create_index(
        "ix_message_feedback_tenant_id", "message_feedback", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_message_feedback_tenant_user",
        "message_feedback",
        ["tenant_id", "user_id"],
        unique=False,
    )

    # Keyword-search columns for the second-stage hybrid retrieval.  The worker
    # fills search_text during backfill; the tsvector is derived, never written.
    op.add_column(
        "document_chunks",
        sa.Column("search_text", sa.Text(), nullable=True),
    )
    op.add_column(
        "document_chunks",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple'::regconfig, search_text)", persisted=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_document_chunks_search_vector",
        "document_chunks",
        ["search_vector"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_search_vector", table_name="document_chunks")
    op.drop_column("document_chunks", "search_vector")
    op.drop_column("document_chunks", "search_text")
    # Referencing tables go first: message_citations depends on
    # uq_document_chunks_tenant_id, so the constraint can only be dropped after
    # the table is gone.
    op.drop_table("message_feedback")
    op.drop_table("message_citations")
    op.drop_table("messages")
    op.drop_table("rag_runs")
    op.drop_table("conversations")
    op.drop_constraint("uq_document_chunks_tenant_id", "document_chunks", type_="unique")

    bind = op.get_bind()
    for enum_type in (
        feedback_rating,
        result_type,
        message_status,
        message_role,
        conversation_status,
    ):
        enum_type.drop(bind, checkfirst=True)
