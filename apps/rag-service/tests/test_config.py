from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.config import Settings


def test_reranker_max_length_defaults_to_512() -> None:
    assert Settings(rag_internal_service_token="t").reranker_max_length == 512


def test_reranker_max_length_can_be_tuned() -> None:
    assert (
        Settings(rag_internal_service_token="t", reranker_max_length=768).reranker_max_length == 768
    )


@pytest.mark.parametrize("value", [63, 4097, 0, -1])
def test_reranker_max_length_bounds_are_enforced(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(rag_internal_service_token="t", reranker_max_length=value)


def test_retrieval_config_version_defaults_to_v4() -> None:
    assert Settings(rag_internal_service_token="t").retrieval_config_version == "v4"


def test_rerank_candidate_limit_defaults_to_16() -> None:
    assert Settings(rag_internal_service_token="t").rerank_candidate_limit == 16


@pytest.mark.parametrize("value", [3, 51, 0, -1])
def test_rerank_candidate_limit_bounds_are_enforced(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(rag_internal_service_token="t", rerank_candidate_limit=value)
