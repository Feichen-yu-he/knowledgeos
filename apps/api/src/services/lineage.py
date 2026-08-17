"""Admin-only document-lineage trace over authoritative PostgreSQL facts.

The lineage stitches an assistant answer back to its cited evidence: each
``message_citations`` row links to the chunk (and its parent, when present) plus
the source document, including the processing versions stamped at ingestion time
and the original object-storage key.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas.lineage import (
    LineageChunk,
    LineageCitation,
    LineageDocument,
    LineageProcessingVersions,
    MessageLineageResponse,
)
from modules.conversation.models import Message, MessageCitation
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document


class MessageLineageNotFoundError(LookupError):
    """Raised for absent or cross-tenant messages."""


async def get_message_lineage(
    session: AsyncSession, *, tenant_id: UUID, message_id: UUID
) -> MessageLineageResponse:
    """Return the trace chain for one assistant answer message."""
    message = await session.scalar(
        select(Message).where(Message.id == message_id, Message.tenant_id == tenant_id)
    )
    if message is None:
        raise MessageLineageNotFoundError

    citations = list(
        (
            await session.scalars(
                select(MessageCitation)
                .where(
                    MessageCitation.tenant_id == tenant_id,
                    MessageCitation.message_id == message_id,
                )
                .order_by(MessageCitation.ordinal.asc())
            )
        ).all()
    )

    chunk_ids = {citation.chunk_id for citation in citations}
    document_ids = {citation.document_id for citation in citations}
    chunks = {
        chunk.id: chunk
        for chunk in (
            await session.scalars(
                select(DocumentChunk).where(
                    DocumentChunk.tenant_id == tenant_id, DocumentChunk.id.in_(chunk_ids)
                )
            )
        ).all()
    }
    documents = {
        document.id: document
        for document in (
            await session.scalars(
                select(Document).where(
                    Document.tenant_id == tenant_id, Document.id.in_(document_ids)
                )
            )
        ).all()
    }
    parent_chunk_ids = {
        chunk.parent_chunk_id for chunk in chunks.values() if chunk.parent_chunk_id is not None
    }
    parent_chunks = {
        chunk.id: chunk
        for chunk in (
            await session.scalars(
                select(DocumentChunk).where(
                    DocumentChunk.tenant_id == tenant_id,
                    DocumentChunk.id.in_(parent_chunk_ids),
                )
            )
        ).all()
    }

    return MessageLineageResponse(
        message_id=message.id,
        conversation_id=message.conversation_id,
        role=message.role,
        status=message.status,
        result_type=message.result_type,
        trace_id=message.trace_id,
        answer=message.content,
        citations=[
            _build_lineage_citation(
                citation,
                chunk=chunks.get(citation.chunk_id),
                document=documents.get(citation.document_id),
                parent_chunks=parent_chunks,
            )
            for citation in citations
        ],
    )


def _build_lineage_citation(
    citation: MessageCitation,
    *,
    chunk: DocumentChunk | None,
    document: Document | None,
    parent_chunks: dict[UUID, DocumentChunk],
) -> LineageCitation:
    if chunk is None:
        chunk_dto = LineageChunk(
            chunk_id=citation.chunk_id,
            content=citation.chunk_content_snapshot,
            parent_chunk_id=None,
            processing=LineageProcessingVersions(
                parser_version=None, chunker_version=None, embedding_model_version=None
            ),
            chunk_available=False,
        )
        parent_chunk = None
    else:
        chunk_dto = _to_lineage_chunk(chunk)
        parent_chunk = None
        if chunk.parent_chunk_id is not None:
            parent = parent_chunks.get(chunk.parent_chunk_id)
            if parent is not None:
                parent_chunk = _to_lineage_chunk(parent)

    return LineageCitation(
        evidence_id=citation.evidence_id,
        document_version=citation.document_version,
        section_path=citation.section_path,
        page_number=citation.page_number,
        document=_to_lineage_document(document) if document is not None else None,
        chunk=chunk_dto,
        parent_chunk=parent_chunk,
    )


def _to_lineage_chunk(chunk: DocumentChunk) -> LineageChunk:
    metadata = chunk.metadata_json or {}
    return LineageChunk(
        chunk_id=chunk.id,
        content=chunk.content,
        parent_chunk_id=chunk.parent_chunk_id,
        processing=LineageProcessingVersions(
            parser_version=_as_str(metadata.get("parser_version")),
            chunker_version=_as_str(metadata.get("chunker_version")),
            embedding_model_version=_as_str(metadata.get("embedding_model_version")),
        ),
    )


def _to_lineage_document(document: Document) -> LineageDocument:
    return LineageDocument(
        document_id=document.id,
        original_filename=document.original_filename,
        version=document.version,
        source_type=document.source_type,
        checksum=document.checksum,
        object_key=document.object_key,
    )


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None
