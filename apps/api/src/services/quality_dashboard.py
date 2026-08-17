"""Tenant-scoped quality-dashboard aggregation over authoritative PostgreSQL facts."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas.quality_dashboard import (
    DataScaleMetrics,
    ProcessingMetrics,
    QualityBucket,
    QualityDashboardResponse,
    QualityMetrics,
)
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document, DocumentStatus
from modules.ingestion.models import IngestionJob

# Fixed quality-score histogram boundaries over [0, 1]; the last bucket is
# inclusive of 1.0. A document is "low quality" when its score is below the
# midpoint threshold.
_QUALITY_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("0.00-0.25", 0.0, 0.25),
    ("0.25-0.50", 0.25, 0.5),
    ("0.50-0.75", 0.5, 0.75),
    ("0.75-1.00", 0.75, 1.0),
)
LOW_QUALITY_THRESHOLD = 0.5
# The worker's dedup rejection is recorded on the failed ingestion job under
# this stable error code (see apps/data-worker/src/services/ingestion.py).
DUPLICATE_ERROR_CODE = "duplicate_document"


async def get_quality_dashboard(
    session: AsyncSession, *, tenant_id: UUID
) -> QualityDashboardResponse:
    """Return the tenant's data-scale, quality, and processing metrics."""
    return QualityDashboardResponse(
        data_scale=await _data_scale(session, tenant_id=tenant_id),
        quality=await _quality(session, tenant_id=tenant_id),
        processing=await _processing(session, tenant_id=tenant_id),
    )


async def _data_scale(session: AsyncSession, *, tenant_id: UUID) -> DataScaleMetrics:
    document_count = int(
        await session.scalar(
            select(func.count(Document.id)).where(
                Document.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
            )
        )
        or 0
    )
    chunk_count = int(
        await session.scalar(
            select(func.count(DocumentChunk.id))
            .join(
                Document,
                and_(
                    Document.id == DocumentChunk.document_id,
                    Document.tenant_id == DocumentChunk.tenant_id,
                ),
            )
            .where(
                DocumentChunk.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
            )
        )
        or 0
    )
    source_type_rows = (
        await session.execute(
            select(Document.source_type, func.count(Document.id))
            .where(
                Document.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
            )
            .group_by(Document.source_type)
        )
    ).all()
    source_type_counts = {
        str(source_type.value): int(count) for source_type, count in source_type_rows
    }
    return DataScaleMetrics(
        document_count=document_count,
        chunk_count=chunk_count,
        source_type_counts=source_type_counts,
    )


async def _quality(session: AsyncSession, *, tenant_id: UUID) -> QualityMetrics:
    scored_count, mean = (
        await session.execute(
            select(func.count(Document.id), func.avg(Document.quality_score)).where(
                Document.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
                Document.quality_score.is_not(None),
            )
        )
    ).one()
    bucket_index = case(
        (Document.quality_score < 0.25, 0),
        (Document.quality_score < 0.5, 1),
        (Document.quality_score < 0.75, 2),
        else_=3,
    )
    bucket_rows = (
        await session.execute(
            select(bucket_index, func.count(Document.id))
            .where(
                Document.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
                Document.quality_score.is_not(None),
            )
            .group_by(bucket_index)
        )
    ).all()
    bucket_counts = {index: 0 for index in range(len(_QUALITY_BUCKETS))}
    bucket_counts.update({int(index): int(count) for index, count in bucket_rows})

    low_quality_count = int(
        await session.scalar(
            select(func.count(Document.id)).where(
                Document.tenant_id == tenant_id,
                Document.status != DocumentStatus.DELETED,
                Document.quality_score.is_not(None),
                Document.quality_score < LOW_QUALITY_THRESHOLD,
            )
        )
        or 0
    )

    return QualityMetrics(
        scored_document_count=int(scored_count),
        mean_score=float(mean) if mean is not None else None,
        buckets=[
            QualityBucket(
                label=label,
                lower_bound=lower,
                upper_bound=upper,
                count=bucket_counts[index],
            )
            for index, (label, lower, upper) in enumerate(_QUALITY_BUCKETS)
        ],
        low_quality_document_count=low_quality_count,
    )


async def _processing(session: AsyncSession, *, tenant_id: UUID) -> ProcessingMetrics:
    failed_document_count = int(
        await session.scalar(
            select(func.count(Document.id)).where(
                Document.tenant_id == tenant_id,
                Document.status == DocumentStatus.FAILED,
            )
        )
        or 0
    )
    duplicate_document_count = int(
        await session.scalar(
            select(func.count(func.distinct(IngestionJob.document_id))).where(
                IngestionJob.tenant_id == tenant_id,
                IngestionJob.error_code == DUPLICATE_ERROR_CODE,
            )
        )
        or 0
    )
    return ProcessingMetrics(
        failed_document_count=failed_document_count,
        duplicate_document_count=duplicate_document_count,
    )
