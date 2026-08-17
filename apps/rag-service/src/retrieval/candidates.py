"""Hybrid candidate fusion: RRF, chunk-id deduplication, and same-document density control."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Candidate:
    """One authorization-safe chunk from either retrieval channel with per-channel ranks.

    Ranks are 1-based positions inside each channel's ordered result list and feed
    Reciprocal Rank Fusion; the heterogeneous raw scores are never added together.
    """

    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    content: str
    title: str | None
    section_path: tuple[str, ...]
    page_number: int | None
    ordinal: int
    document_version: int
    source_type: str
    mime_type: str
    content_hash: str
    vector_rank: int | None = None
    vector_score: float | None = None
    keyword_rank: int | None = None
    parent_chunk_id: UUID | None = None
    quality_score: float | None = None
    parent_content: str | None = None


@dataclass(frozen=True, slots=True)
class FusedCandidate:
    """A deduplicated candidate with its quality-weighted RRF score."""

    candidate: Candidate
    rrf_score: float


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    """A fused candidate after reranking (or RRF fallback when the reranker degrades)."""

    candidate: Candidate
    score: float
    rrf_score: float = 0.0


def fuse_candidates(
    keyword_candidates: list[Candidate],
    vector_candidates: list[Candidate],
    *,
    rrf_k: int,
    limit: int,
    quality_neutral: float = 0.5,
) -> list[FusedCandidate]:
    """Reciprocal Rank Fusion with chunk-id dedup and same-document density reduction.

    Channel inputs are already rank-ordered. A chunk seen by both channels
    accumulates both contributions. Each candidate's fused score is scaled by a
    quality factor ``0.5 + quality_score`` so low-quality chunks sink and
    high-quality chunks rise; a missing score falls back to ``quality_neutral``
    (factor 1.0). Immediately adjacent ordinals of the same document are thinned
    after fusion so one long document cannot crowd out candidates from other
    documents.
    """
    contributions: dict[UUID, list[float]] = {}
    candidates_by_chunk: dict[UUID, Candidate] = {}
    for rank, candidate in enumerate(keyword_candidates, start=1):
        contributions.setdefault(candidate.chunk_id, []).append(1.0 / (rrf_k + rank))
        _store_candidate(candidates_by_chunk, candidate)
    for rank, candidate in enumerate(vector_candidates, start=1):
        contributions.setdefault(candidate.chunk_id, []).append(1.0 / (rrf_k + rank))
        _store_candidate(candidates_by_chunk, candidate)
    fused = sorted(
        (
            FusedCandidate(
                candidate=candidates_by_chunk[chunk_id],
                rrf_score=_quality_adjusted_rrf(
                    sum(scores), candidates_by_chunk[chunk_id], quality_neutral
                ),
            )
            for chunk_id, scores in contributions.items()
        ),
        key=lambda item: (
            item.rrf_score,
            item.candidate.vector_score if item.candidate.vector_score is not None else 0.0,
            str(item.candidate.chunk_id),
        ),
        reverse=True,
    )
    return _reduce_same_document_density(fused)[:limit]


def _quality_adjusted_rrf(rrf_score: float, candidate: Candidate, neutral: float) -> float:
    """Scale the RRF score by ``0.5 + quality_score`` so quality stays interpretable."""
    quality = neutral if candidate.quality_score is None else candidate.quality_score
    return rrf_score * (0.5 + quality)


def _store_candidate(candidates_by_chunk: dict[UUID, Candidate], candidate: Candidate) -> None:
    """Keep the instance that carries the most channel data for later tie-breaks."""
    existing = candidates_by_chunk.get(candidate.chunk_id)
    if existing is None or (existing.vector_score is None and candidate.vector_score is not None):
        candidates_by_chunk[candidate.chunk_id] = candidate


def _reduce_same_document_density(fused: list[FusedCandidate]) -> list[FusedCandidate]:
    """Drop a chunk whose same-document ordinal neighbor was already kept above it."""
    kept: list[FusedCandidate] = []
    kept_ordinals_by_document: dict[UUID, list[int]] = {}
    for item in fused:
        kept_ordinals = kept_ordinals_by_document.setdefault(item.candidate.document_id, [])
        if any(abs(item.candidate.ordinal - ordinal) <= 1 for ordinal in kept_ordinals):
            continue
        kept.append(item)
        kept_ordinals.append(item.candidate.ordinal)
    return kept
