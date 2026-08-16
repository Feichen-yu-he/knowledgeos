from __future__ import annotations

import pytest

from answering.citations import (
    CitationStreamValidator,
    extract_cited_evidence_ids,
    looks_like_model_refusal,
)
from core.errors import CitationValidationError


def test_valid_citations_pass_and_keep_first_seen_order() -> None:
    validator = CitationStreamValidator(frozenset({"E1", "E2"}))
    validator.validate("结论 [E1]")
    validator.validate(" 以及 [E2]。")
    assert validator.cited_ids == ["E1", "E2"]


def test_citation_split_across_stream_chunks() -> None:
    validator = CitationStreamValidator(frozenset({"E1"}))
    validator.validate("参见 [E")
    validator.validate("1]。")
    assert validator.cited_ids == ["E1"]


def test_unknown_citation_aborts_generation_immediately() -> None:
    validator = CitationStreamValidator(frozenset({"E1"}))
    with pytest.raises(CitationValidationError):
        validator.validate("伪造引用 [E9]")


def test_out_of_run_citation_aborts() -> None:
    validator = CitationStreamValidator(frozenset({"E1", "E2"}))
    with pytest.raises(CitationValidationError):
        validator.validate("越界编号 [E12]")


def test_duplicate_citation_is_recorded_once() -> None:
    validator = CitationStreamValidator(frozenset({"E1"}))
    validator.validate("[E1] 和 [E1]")
    assert validator.cited_ids == ["E1"]


def test_literal_brackets_are_not_citations() -> None:
    validator = CitationStreamValidator(frozenset({"E1"}))
    validator.validate("使用方括号 [例如] 演示语法")
    assert validator.cited_ids == []


def test_unclosed_bracket_at_stream_end_is_not_a_citation() -> None:
    validator = CitationStreamValidator(frozenset({"E1"}))
    validator.validate("结尾的 [E1")
    assert validator.cited_ids == []


def test_extract_cited_evidence_ids_is_ordered_and_deduplicated() -> None:
    assert extract_cited_evidence_ids("先说 [E2]，再说 [E1]，重复 [E2]") == ["E2", "E1"]
    assert extract_cited_evidence_ids("无引用答案") == []


def test_model_refusal_detection() -> None:
    assert looks_like_model_refusal("无法回答。")
    assert looks_like_model_refusal("无法依据现有证据回答")
    assert looks_like_model_refusal("")
    assert not looks_like_model_refusal("根据证据 [E1]，答案是……")
