"""Response DTOs for the tenant-scoped quality dashboard.

The dashboard is a read-only, admin-only operational view over the tenant's own
data-engineering facts. It never crosses the tenant boundary.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class DataScaleMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_count: int
    chunk_count: int
    source_type_counts: dict[str, int]


class QualityBucket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    lower_bound: float
    upper_bound: float
    count: int


class QualityMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scored_document_count: int
    mean_score: float | None
    buckets: list[QualityBucket]
    low_quality_document_count: int


class ProcessingMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed_document_count: int
    duplicate_document_count: int


class QualityDashboardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_scale: DataScaleMetrics
    quality: QualityMetrics
    processing: ProcessingMetrics
