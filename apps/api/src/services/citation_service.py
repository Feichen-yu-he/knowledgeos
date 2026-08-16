"""PostgreSQL-backed re-verification of RAG-supplied answer citations.

The RAG service returns evidence ids plus document/chunk ids; before an answer is
persisted or exposed to the browser the API re-checks every citation against the
current facts: same tenant, an authorized knowledge base, a ``ready`` document that
is still ``is_current``, and the referenced chunk. Display metadata (filename,
version, section, page, and the frozen chunk text) always comes from PostgreSQL,
never from the model or the RAG payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clients.rag_service import InternalAnswerEvidence
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document, DocumentStatus


class CitationVerificationError(ValueError):
    """Raised when any cited evidence fails the current-facts re-verification."""


@dataclass(frozen=True, slots=True)
class VerifiedCitation:
    evidence_id: str
    document_id: UUID
    chunk_id: UUID
    document_version: int
    section_path: list[str] | None
    page_number: int | None
    title: str | None
    original_filename: str
    chunk_content_snapshot: str
    ordinal: int


async def verify_citations(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    allowed_knowledge_base_ids: list[UUID],
    citations: list[InternalAnswerEvidence],
) -> list[VerifiedCitation]:
    """Return browser-safe citation snapshots, failing closed on any invalid entry.

    An empty citation list is returned unchanged; the caller decides whether a
    completed answer without citations is a refusal. Any duplicate or unknown
    evidence id, or any citation whose document is not ``ready`` and ``is_current``
    within the authorized scope, raises :class:`CitationVerificationError`.
    """
    if not citations:
        return []

    evidence_ids = [citation.evidence_id for citation in citations]
    if len(set(evidence_ids)) != len(evidence_ids):
        raise CitationVerificationError("duplicate evidence ids in answer")

    verified: list[VerifiedCitation] = []
    for ordinal, citation in enumerate(citations):
        row = (
            await session.execute(
                select(DocumentChunk, Document)
                .join(
                    Document,
                    and_(
                        Document.id == DocumentChunk.document_id,
                        Document.tenant_id == DocumentChunk.tenant_id,
                    ),
                )
                .where(
                    DocumentChunk.tenant_id == tenant_id,
                    DocumentChunk.id == citation.chunk_id,
                    Document.id == citation.document_id,
                    Document.status == DocumentStatus.READY,
                    Document.is_current.is_(True),
                    Document.knowledge_base_id.in_(allowed_knowledge_base_ids),
                )
            )
        ).first()
        if row is None:
            raise CitationVerificationError("citation references unavailable evidence")
        chunk, document = row
        verified.append(
            VerifiedCitation(
                evidence_id=citation.evidence_id,
                document_id=document.id,
                chunk_id=chunk.id,
                document_version=document.version,
                section_path=chunk.section_path,
                page_number=chunk.page_number,
                title=chunk.title,
                original_filename=document.original_filename,
                chunk_content_snapshot=chunk.content,
                ordinal=ordinal,
            )
        )
    return verified
