from __future__ import annotations

from uuid import uuid4

import pytest

from retrieval.candidates import Candidate, fuse_candidates
from tests.fakes import make_candidate


def test_rrf_combines_rank_contributions() -> None:
    first = make_candidate()
    second = make_candidate()
    fused = fuse_candidates([first, second], [second, first], rrf_k=60, limit=10)
    assert len(fused) == 2
    assert fused[0].rrf_score == pytest.approx(fused[1].rrf_score)


def test_chunk_seen_by_both_channels_outranks_single_channel_chunks() -> None:
    shared = make_candidate()
    only_keyword = make_candidate()
    only_vector = make_candidate()
    fused = fuse_candidates([shared, only_keyword], [shared, only_vector], rrf_k=60, limit=10)
    assert fused[0].candidate.chunk_id == shared.chunk_id


def test_fusion_deduplicates_by_chunk_id() -> None:
    shared = make_candidate()
    fused = fuse_candidates([shared], [shared], rrf_k=60, limit=10)
    assert len(fused) == 1


def test_same_document_adjacent_chunks_are_thinned() -> None:
    document_id = uuid4()
    first = make_candidate(document_id=document_id, ordinal=0)
    adjacent = make_candidate(document_id=document_id, ordinal=1)
    third = make_candidate(document_id=document_id, ordinal=2)
    other_document = make_candidate(ordinal=0)
    fused = fuse_candidates([first, adjacent, third, other_document], [], rrf_k=60, limit=10)
    kept_ordinals = {
        item.candidate.ordinal for item in fused if item.candidate.document_id == document_id
    }
    assert kept_ordinals == {0, 2}
    assert any(item.candidate.document_id != document_id for item in fused)


def test_density_reduction_does_not_drop_non_adjacent_chunks() -> None:
    document_id = uuid4()
    chunks = [make_candidate(document_id=document_id, ordinal=ordinal) for ordinal in (0, 2, 4, 6)]
    fused = fuse_candidates(chunks, [], rrf_k=60, limit=10)
    assert len(fused) == len(chunks)


def test_fused_list_is_capped_at_limit() -> None:
    candidates = [make_candidate() for _ in range(10)]
    fused = fuse_candidates(candidates, [], rrf_k=60, limit=3)
    assert len(fused) == 3


def test_empty_channels_yield_empty_fusion() -> None:
    assert fuse_candidates([], [], rrf_k=60, limit=10) == []


def test_fusion_prefers_the_vector_carrying_instance_for_ties() -> None:
    keyword_instance = make_candidate()
    vector_instance = make_candidate(chunk_id=keyword_instance.chunk_id, vector_score=0.9)
    fused = fuse_candidates([keyword_instance], [vector_instance], rrf_k=60, limit=10)
    assert len(fused) == 1
    assert fused[0].candidate.vector_score == 0.9


def test_candidate_rank_fields_survive_fusion() -> None:
    candidate = make_candidate()
    fused = fuse_candidates([candidate], [candidate], rrf_k=60, limit=10)
    assert len(fused) == 1
    assert fused[0].candidate.chunk_id == candidate.chunk_id
    assert isinstance(fused[0].candidate, Candidate)


def test_low_quality_candidate_sinks_below_high_quality() -> None:
    low_quality = make_candidate(quality_score=0.1)
    high_quality = make_candidate(quality_score=0.9)
    fused = fuse_candidates([], [low_quality, high_quality], rrf_k=60, limit=10)
    assert fused[0].candidate.chunk_id == high_quality.chunk_id
    assert fused[1].candidate.chunk_id == low_quality.chunk_id


def test_missing_quality_score_is_neutral_in_fusion() -> None:
    no_quality = make_candidate()  # quality_score None → factor 1.0
    low_quality = make_candidate(quality_score=0.1)  # factor 0.6
    fused = fuse_candidates([], [no_quality, low_quality], rrf_k=60, limit=10)
    assert fused[0].candidate.chunk_id == no_quality.chunk_id
