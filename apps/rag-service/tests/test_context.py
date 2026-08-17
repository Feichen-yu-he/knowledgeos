from __future__ import annotations

from uuid import uuid4

from core.config import Settings
from retrieval.candidates import ScoredCandidate
from retrieval.context import ContextBuilder, Evidence, estimate_tokens
from tests.fakes import make_candidate


def settings(**overrides: object) -> Settings:
    return Settings(rag_internal_service_token="test", **overrides)  # type: ignore[arg-type]


def test_estimate_tokens_counts_cjk_and_words() -> None:
    assert estimate_tokens("设备告警") == 4
    assert estimate_tokens("abc def") == 2


def test_token_budget_drops_oversized_blocks() -> None:
    builder = ContextBuilder(settings(context_max_tokens=50, context_max_evidence=5))
    scored = [ScoredCandidate(candidate=make_candidate(content="告警功能说明。" * 30), score=0.9)]
    assert builder.build(scored, history_evidence=[]).evidence == ()


def test_diversity_caps_evidence_per_document() -> None:
    document_id = uuid4()
    scored = [
        ScoredCandidate(
            candidate=make_candidate(document_id=document_id, ordinal=index),
            score=0.9 - index * 0.01,
        )
        for index in range(5)
    ]
    selection = ContextBuilder(settings(context_max_evidence=5)).build(scored, history_evidence=[])
    assert len(selection.evidence) == 2  # all five share one document


def test_evidence_ids_follow_selection_order() -> None:
    scored = [
        ScoredCandidate(candidate=make_candidate(), score=0.9),
        ScoredCandidate(candidate=make_candidate(), score=0.8),
    ]
    selection = ContextBuilder(settings()).build(scored, history_evidence=[])
    assert [evidence.evidence_id for evidence in selection.evidence] == ["E1", "E2"]


def test_position_completeness_breaks_score_ties() -> None:
    incomplete = make_candidate(title=None, section_path=(), page_number=None)
    complete = make_candidate()
    scored = [
        ScoredCandidate(candidate=incomplete, score=0.7),
        ScoredCandidate(candidate=complete, score=0.7),
    ]
    selection = ContextBuilder(settings(context_max_evidence=1)).build(scored, history_evidence=[])
    assert selection.evidence[0].title is not None
    assert selection.evidence[0].page_number is not None


def test_history_evidence_is_prepended_and_identified() -> None:
    history = [
        Evidence(
            evidence_id="",
            chunk_id=uuid4(),
            document_id=uuid4(),
            knowledge_base_id=uuid4(),
            document_version=1,
            title=None,
            section_path=(),
            page_number=None,
            content="历史证据内容",
            score=1.0,
            source="history",
        )
    ]
    scored = [ScoredCandidate(candidate=make_candidate(), score=0.9)]
    selection = ContextBuilder(settings(context_history_max_evidence=1)).build(
        scored, history_evidence=history
    )
    assert selection.evidence[0].source == "history"
    assert [evidence.evidence_id for evidence in selection.evidence] == ["E1", "E2"]


def test_history_evidence_respects_cap() -> None:
    history = [
        Evidence(
            evidence_id="",
            chunk_id=uuid4(),
            document_id=uuid4(),
            knowledge_base_id=uuid4(),
            document_version=1,
            title=None,
            section_path=(),
            page_number=None,
            content=f"历史证据{index}",
            score=1.0,
            source="history",
        )
        for index in range(5)
    ]
    selection = ContextBuilder(settings(context_history_max_evidence=2)).build(
        [], history_evidence=history
    )
    assert len(selection.evidence) == 2


def test_context_text_contains_ids_version_and_location() -> None:
    scored = [ScoredCandidate(candidate=make_candidate(content="越限告警功能说明"), score=0.9)]
    selection = ContextBuilder(settings(context_max_evidence=1)).build(scored, history_evidence=[])
    assert "【证据 E1】" in selection.context_text
    assert "越限告警功能说明" in selection.context_text
    assert "文档版本：v2" in selection.context_text
    assert "章节：第二章 / 告警配置" in selection.context_text
    assert "页码：12" in selection.context_text


def test_parent_content_is_included_in_context() -> None:
    parent = "父级完整章节内容：涵盖电压等级适用范围说明。"
    scored = [ScoredCandidate(candidate=make_candidate(parent_content=parent), score=0.9)]
    selection = ContextBuilder(settings(context_max_evidence=1)).build(scored, history_evidence=[])
    assert "父级上下文" in selection.context_text
    assert "父级完整章节内容" in selection.context_text
    assert "电压等级" in selection.context_text


def test_parent_content_is_truncated_to_budget() -> None:
    parent = "父级内容" * 400  # well over any small budget
    scored = [ScoredCandidate(candidate=make_candidate(parent_content=parent), score=0.9)]
    selection = ContextBuilder(
        settings(context_max_evidence=1, parent_context_max_tokens=50)
    ).build(scored, history_evidence=[])
    assert "父级内容已截断" in selection.context_text
    assert len(selection.context_text) < len(parent)
