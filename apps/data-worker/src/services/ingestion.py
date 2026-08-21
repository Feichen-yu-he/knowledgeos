"""Safe ingestion orchestration: event validation, DB claim, parse, persist."""

from __future__ import annotations

import logging
from uuid import uuid4

from core.config import Settings
from core.errors import FinalizationError, ProcessingError
from embedding.bge_m3 import BgeM3Embedder
from indexing.qdrant_index import QdrantIndex
from parsers.document_parser import PARSER_VERSION, parse_document
from processing.chunking import CHUNKER_VERSION, clean_and_chunk
from processing.quality import score_quality
from processing.simhash import compute_simhash, encode_fingerprint
from repositories.database import (
    ChunkRecord,
    DocumentStatus,
    JobStatus,
    Repository,
    RunningRecoveryStatus,
)
from storage.object_storage import ObjectStorage
from stream_queue.events import IngestionEvent

logger = logging.getLogger(__name__)


class ProcessingDisposition:
    """Whether the Stream entry can be ACKed after processing returns."""

    ACK = "ack"
    PENDING = "pending"


class IngestionService:
    def __init__(
        self,
        *,
        repository: Repository,
        storage: ObjectStorage,
        embedder: BgeM3Embedder,
        index: QdrantIndex,
        settings: Settings,
    ) -> None:
        self.repository = repository
        self.storage = storage
        self.embedder = embedder
        self.index = index
        self.settings = settings

    async def process(self, event: IngestionEvent) -> str:
        """Return ACK only for durable terminal state or verified no-op; else preserve the PEL."""
        loaded = await self.repository.read_validated(
            job_id=event.job_id, tenant_id=event.tenant_id
        )
        if loaded is None:
            logger.error(
                "unsafe_event_db_mismatch job_id=%s trace_id=%s", event.job_id, event.trace_id
            )
            return ProcessingDisposition.ACK
        job, document = loaded
        if job.document_id != event.document_id or job.job_type != event.job_type:
            logger.error(
                "unsafe_event_payload_mismatch job_id=%s trace_id=%s", event.job_id, event.trace_id
            )
            return ProcessingDisposition.ACK
        if event.security_level is not None and event.security_level != document.security_level:
            logger.warning(
                "ingestion_event_security_level_mismatch "
                "job_id=%s document_id=%s event_security_level=%s "
                "document_security_level=%s trace_id=%s",
                event.job_id,
                document.id,
                event.security_level,
                document.security_level,
                event.trace_id,
            )
        if job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}:
            return ProcessingDisposition.ACK
        is_delete = event.job_type == "delete"
        if is_delete and document.status != DocumentStatus.DELETED:
            # The API soft-deletes before emitting a delete job.  Without that durable
            # precondition, retaining the delivery is safer than acknowledging work
            # that could remove vectors for a still-visible document.
            logger.error("delete_job_document_not_deleted job_id=%s", event.job_id)
            return ProcessingDisposition.PENDING
        if not is_delete and document.status in {DocumentStatus.READY, DocumentStatus.DELETED}:
            logger.info("duplicate_or_ineligible_event job_id=%s", event.job_id)
            return ProcessingDisposition.ACK
        if job.status == JobStatus.RUNNING:
            recovery = await self.repository.recover_stale_running(
                job_id=event.job_id,
                document_id=document.id,
                after_seconds=self.settings.worker_running_recovery_after_seconds,
                preserve_document_status=is_delete,
            )
            if recovery == RunningRecoveryStatus.ACTIVE:
                logger.info("active_running_job_not_acked job_id=%s", event.job_id)
                return ProcessingDisposition.PENDING
            if recovery == RunningRecoveryStatus.EXHAUSTED:
                return ProcessingDisposition.ACK
            loaded = await self.repository.read_validated(
                job_id=event.job_id, tenant_id=event.tenant_id
            )
            if loaded is None:
                return ProcessingDisposition.PENDING
            job, document = loaded
            if job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED}:
                return ProcessingDisposition.ACK
            if is_delete and document.status != DocumentStatus.DELETED:
                return ProcessingDisposition.PENDING
            if not is_delete and document.status in {DocumentStatus.READY, DocumentStatus.DELETED}:
                return ProcessingDisposition.ACK
        if not await self.repository.claim(event.job_id, preserve_document_status=is_delete):
            return ProcessingDisposition.PENDING
        if is_delete:
            return await self._process_delete(event)
        try:
            await self.repository.progress(event.job_id, "downloading", 10)
            content = await self.storage.download(document.object_key)
            await self.repository.progress(event.job_id, "parsing", 35)
            parsed = parse_document(
                content=content, mime_type=document.mime_type, filename=document.original_filename
            )
            await self.repository.progress(event.job_id, "deduplicating", 45)
            fingerprint = encode_fingerprint(
                compute_simhash("\n".join(segment.text for segment in parsed.segments))
            )
            duplicates = await self.repository.find_near_duplicates(
                tenant_id=document.tenant_id,
                knowledge_base_id=document.knowledge_base_id,
                exclude_document_id=document.id,
                exclude_document_family_id=document.document_family_id,
                fingerprint=fingerprint,
                threshold=self.settings.dedup_threshold,
            )
            if duplicates:
                logger.info(
                    "duplicate_document_detected job_id=%s duplicate_of=%s",
                    event.job_id,
                    duplicates[0],
                )
                await self.repository.fail(
                    job_id=event.job_id,
                    document_id=document.id,
                    code="duplicate_document",
                    message="Document is a near-duplicate of an existing document",
                )
                return ProcessingDisposition.ACK
            quality_score = score_quality(parsed)
            await self.repository.progress(event.job_id, "chunking", 65)
            chunks = clean_and_chunk(
                parsed,
                target_size=self.settings.chunk_target_size,
                overlap=self.settings.chunk_overlap,
            )
            id_by_ordinal = {chunk.ordinal: uuid4() for chunk in chunks}
            records = [
                ChunkRecord(
                    # SQLAlchemy column defaults run at INSERT time. Generate the ID now so the
                    # PostgreSQL primary key, Qdrant Point ID, and payload.chunk_id are identical.
                    id=id_by_ordinal[chunk.ordinal],
                    tenant_id=document.tenant_id,
                    document_id=document.id,
                    ordinal=chunk.ordinal,
                    content=chunk.content,
                    content_hash=chunk.content_hash,
                    search_text=chunk.search_text,
                    parent_chunk_id=(
                        id_by_ordinal[chunk.parent_ordinal]
                        if chunk.parent_ordinal is not None
                        else None
                    ),
                    title=chunk.title,
                    section_path=chunk.section_path or None,
                    page_number=chunk.page_number,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    metadata_json={
                        "parser_version": PARSER_VERSION,
                        "chunker_version": CHUNKER_VERSION,
                        "source_mime_type": document.mime_type,
                        "source_checksum": document.checksum,
                        "document_version": document.version,
                        "section_path": chunk.section_path,
                        "page_number": chunk.page_number,
                        "embedding_model": self.settings.embedding_model_name,
                        "embedding_model_version": self.settings.embedding_model_version,
                    },
                )
                for chunk in chunks
            ]
            # Parent chunks are context-expansion units stored in PostgreSQL only; the
            # precise retrieval units (children and self-contained chunks) are vector-indexed.
            retrieval_records = [
                record for record, chunk in zip(records, chunks, strict=True) if not chunk.is_parent
            ]
            await self.repository.progress(event.job_id, "embedding", 70)
            vectors = self.embedder.embed([record.content for record in retrieval_records])
            await self.repository.progress(event.job_id, "indexing", 85)
            point_ids = [record.id for record in retrieval_records]
            try:
                await self.index.replace_document(
                    document=document, chunks=retrieval_records, vectors=vectors
                )
            except ProcessingError:
                await self.index.delete_point_ids(point_ids)
                raise
            try:
                superseded_document_ids = await self.repository.succeed(
                    job_id=event.job_id,
                    document_id=document.id,
                    chunks=records,
                    fingerprint=fingerprint,
                    quality_score=quality_score,
                    security_level=document.security_level,
                )
            except Exception as error:
                # Qdrant has no distributed transaction with PostgreSQL. Compensate and leave
                # this Stream delivery pending so the durable task can be recovered safely.
                await self.index.delete_point_ids(point_ids)
                logger.exception("postgres_finalization_failed job_id=%s", event.job_id)
                raise FinalizationError(
                    "PostgreSQL finalization failed after vector indexing"
                ) from error
            for superseded_document_id in superseded_document_ids or []:
                try:
                    await self.index.delete_points_by_document(
                        document_id=superseded_document_id, tenant_id=document.tenant_id
                    )
                except ProcessingError:
                    # PostgreSQL has already made the new version the sole retrievable source.
                    # Leave stale vectors for a later idempotent cleanup rather than undoing a
                    # successful replacement and risking a mixed version read.
                    logger.exception(
                        "superseded_document_vector_cleanup_failed "
                        "document_id=%s replacement_id=%s",
                        superseded_document_id,
                        document.id,
                    )
        except ProcessingError as error:
            await self.repository.fail(
                job_id=event.job_id,
                document_id=document.id,
                code=error.code,
                message=error.safe_message,
            )
            return ProcessingDisposition.ACK
        except FinalizationError:
            # Keep the Redis entry pending: PostgreSQL did not establish the terminal truth.
            raise
        except Exception:
            logger.exception("unexpected_ingestion_error job_id=%s", event.job_id)
            try:
                await self.repository.fail(
                    job_id=event.job_id,
                    document_id=document.id,
                    code="persistence_failed",
                    message="Document processing could not be completed safely",
                )
            except Exception:
                # Preserve PEL delivery when the durable terminal transition itself fails.
                raise
            return ProcessingDisposition.ACK
        return ProcessingDisposition.ACK

    async def _process_delete(self, event: IngestionEvent) -> str:
        """Delete tenant-scoped vectors, then durably finalize without mutating the document."""
        try:
            await self.repository.progress(event.job_id, "indexing", 85)
            await self.index.delete_points_by_document(
                document_id=event.document_id, tenant_id=event.tenant_id
            )
            try:
                await self.repository.succeed_delete(job_id=event.job_id)
            except Exception as error:
                # The Qdrant operation is idempotent, but PostgreSQL is the source of
                # truth. Keep this Stream delivery pending until its terminal state is
                # persisted, then a retry can safely issue the deletion again.
                logger.exception("delete_postgres_finalization_failed job_id=%s", event.job_id)
                raise FinalizationError(
                    "PostgreSQL finalization failed after vector deletion"
                ) from error
        except ProcessingError as error:
            await self.repository.fail_delete(
                job_id=event.job_id, code=error.code, message=error.safe_message
            )
            return ProcessingDisposition.ACK
        except FinalizationError:
            raise
        except Exception:
            logger.exception("unexpected_delete_error job_id=%s", event.job_id)
            try:
                await self.repository.fail_delete(
                    job_id=event.job_id,
                    code="persistence_failed",
                    message="Document deletion could not be completed safely",
                )
            except Exception:
                # Do not ACK when the terminal DB transition itself is unavailable.
                raise
            return ProcessingDisposition.ACK
        return ProcessingDisposition.ACK
