from __future__ import annotations

import logging
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from answering.service import AnswersService, RunSummary
from api.schemas import AnswersStreamRequest, CompletedData, ErrorData, RefusalData
from core.config import Settings
from core.errors import ProviderErrorCategory
from retrieval.context import Evidence
from tests.fakes import (
    EventCollector,
    FakeChatProvider,
    FakeKeywordRetriever,
    FakeReranker,
    FakeVectorRetriever,
    make_answers_request,
    make_candidate,
    make_evidence_chunk,
)


def pipeline_settings(**overrides: object) -> Settings:
    return Settings(rag_internal_service_token="test", **overrides)  # type: ignore[arg-type]


class FakeEnrichment:
    """Fills parent_chunk_id/quality_score in enrich and parent_content in expand."""

    def __init__(
        self,
        *,
        parent_id: UUID | None = None,
        parent_content: str | None = None,
        quality: float | None = None,
    ) -> None:
        self.parent_id = parent_id
        self.parent_content = parent_content
        self.quality = quality

    async def enrich(self, candidates, *, tenant_id):
        return [
            replace(c, parent_chunk_id=self.parent_id, quality_score=self.quality)
            for c in candidates
        ]

    async def expand_parents(self, candidates, *, tenant_id):
        return [
            replace(c, parent_content=self.parent_content) if c.parent_chunk_id else c
            for c in candidates
        ]


class UnexpectedErrorReranker(FakeReranker):
    def rerank(self, query: str, passages: list[str]) -> list[float]:
        self.calls += 1
        self.last_passage_count = len(passages)
        raise RuntimeError("unexpected reranker failure")


def make_service(
    settings: Settings,
    *,
    vector_chunks=None,
    vector_retriever: FakeVectorRetriever | None = None,
    keyword_candidates=None,
    keyword_retriever: FakeKeywordRetriever | None = None,
    vector_error: bool = False,
    keyword_error: bool = False,
    keyword_disabled: bool = False,
    reranker: FakeReranker | None = None,
    provider: FakeChatProvider | None = None,
    history_evidence: list[Evidence] | None = None,
    enrichment: FakeEnrichment | None = None,
    conflict_detector=None,
) -> AnswersService:
    overrides = {}
    if conflict_detector is not None:
        overrides["conflict_detector"] = conflict_detector
    return AnswersService(
        settings,
        vector_retriever=vector_retriever or FakeVectorRetriever(vector_chunks, error=vector_error),
        keyword_retriever=keyword_retriever
        or FakeKeywordRetriever(
            keyword_candidates,
            error=keyword_error,
            disabled=keyword_disabled,
            history_evidence=history_evidence,
        ),
        reranker=reranker or FakeReranker(),
        provider=provider or FakeChatProvider(["结论成立 [E1]"]),
        enrichment=enrichment,
        **overrides,
    )


async def run(
    service: AnswersService, request: AnswersStreamRequest | None = None
) -> tuple[RunSummary, EventCollector, AnswersService]:
    collector = EventCollector()
    summary = await service.run(request or make_answers_request(), collector)
    return summary, collector, service


def terminal_event(collector: EventCollector) -> tuple[str, dict]:
    return collector.events[-1]


@pytest.mark.asyncio
async def test_happy_path_completes_with_citations_and_statistics() -> None:
    tenant_id = make_answers_request().actor.tenant_id
    kb_id = make_answers_request().knowledge_base_ids[0]
    vector_chunks = [
        make_evidence_chunk(
            knowledge_base_id=kb_id,
            score=0.9,
            title="ST330-N 说明书",
            section_path=["第二章"],
            page_number=12,
        ),
        make_evidence_chunk(knowledge_base_id=kb_id, score=0.6),
    ]
    keyword_candidates = [
        make_candidate(knowledge_base_id=kb_id),
        make_candidate(knowledge_base_id=kb_id),
    ]
    provider = FakeChatProvider(["结论成立 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=vector_chunks,
        keyword_candidates=keyword_candidates,
        provider=provider,
    )
    request = make_answers_request(
        actor={
            "user_id": "00000000-0000-0000-0000-000000000001",
            "tenant_id": str(tenant_id),
            "role_codes": [],
        },
        knowledge_base_ids=[str(kb_id)],
    )
    summary, collector, _ = await run(service, request)

    assert summary.result_type == "answered"
    assert summary.keyword_candidate_count == 2
    assert summary.vector_candidate_count == 2
    assert summary.context_evidence_count >= 1
    assert summary.degradation_reasons == ()

    name, data = terminal_event(collector)
    assert name == "completed"
    completed = CompletedData.model_validate(data)
    assert completed.result_type == "answered"
    assert completed.answer == "结论成立 [E1]。"
    assert completed.trace_id == "trace-answers-1"
    assert len(completed.citations) == 1
    citation = completed.citations[0]
    assert citation.evidence_id == "E1"
    assert citation.document_version >= 1
    assert completed.statistics.knowledge_base_count == 1
    assert completed.statistics.keyword_candidate_count == 2
    assert completed.statistics.vector_candidate_count == 2

    event_names = [name for name, _ in collector.events]
    assert event_names == ["status", "status", "status", "delta", "status", "completed"]
    # The provider saw the versioned system prompt, the query, and the evidence block.
    assert "证据" in provider.messages[0]["content"]
    assert "ST330-N 保护测控单元有哪些告警功能？" in provider.messages[-1]["content"]
    assert "【证据 E1】" in provider.messages[-1]["content"]


@pytest.mark.asyncio
async def test_empty_scope_refuses_without_touching_any_model() -> None:
    provider = FakeChatProvider()
    service = make_service(pipeline_settings(), provider=provider)
    summary, collector, _ = await run(
        service, make_answers_request(knowledge_base_ids=[], query="合同")
    )
    name, data = terminal_event(collector)
    assert name == "refusal"
    refusal = RefusalData.model_validate(data)
    assert refusal.result_type == "refused_no_scope"
    assert summary.result_type == "refused_no_scope"
    assert provider.messages == []
    assert summary.keyword_candidate_count == 0
    assert summary.vector_candidate_count == 0


@pytest.mark.asyncio
async def test_ambiguous_query_with_empty_channels_refuses_before_retrieval() -> None:
    vector = FakeVectorRetriever([])
    keyword = FakeKeywordRetriever([])
    reranker = FakeReranker()
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_retriever=vector,
        keyword_retriever=keyword,
        reranker=reranker,
        provider=provider,
    )

    summary, collector, _ = await run(service, make_answers_request(query="合同"))

    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert [event_name for event_name, _ in collector.events] == ["refusal"]
    assert vector.calls == 0
    assert keyword.retrieve_calls == 0
    assert reranker.calls == 0
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_ambiguous_query_with_failing_channels_refuses_before_retrieval() -> None:
    vector = FakeVectorRetriever(error=True)
    keyword = FakeKeywordRetriever(error=True)
    reranker = FakeReranker(error=True)
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_retriever=vector,
        keyword_retriever=keyword,
        reranker=reranker,
        provider=provider,
    )

    summary, collector, _ = await run(service, make_answers_request(query="合同"))

    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert [event_name for event_name, _ in collector.events] == ["refusal"]
    assert vector.calls == 0
    assert keyword.retrieve_calls == 0
    assert reranker.calls == 0
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_no_evidence_from_either_channel_refuses() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(), vector_chunks=[], keyword_candidates=[], provider=provider
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "refused_no_evidence"
    assert summary.result_type == "refused_no_evidence"
    assert provider.messages == []


@pytest.mark.asyncio
async def test_both_channels_failing_refuses_safely() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(),
        vector_error=True,
        keyword_error=True,
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    refusal = RefusalData.model_validate(data)
    assert refusal.result_type == "failed"
    assert summary.result_type == "failed"
    assert set(summary.degradation_reasons) == {
        "vector_channel_failed",
        "keyword_channel_failed",
    }
    assert provider.messages == []  # never fabricate without retrieval


@pytest.mark.asyncio
@pytest.mark.parametrize("vector_score", [0.01, 0.99])
async def test_reranker_retrieval_error_fails_closed_without_generation(
    vector_score: float,
) -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(score=vector_score)],
        reranker=FakeReranker(error=True),
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"
    assert summary.degradation_reasons == ("reranker_degraded",)
    degraded_statuses = [
        status
        for event_name, status in collector.events
        if event_name == "status" and status["stage"] == "degraded"
    ]
    assert len(degraded_statuses) == 1
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_reranker_unexpected_exception_fails_closed_without_generation() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(score=0.99)],
        reranker=UnexpectedErrorReranker(),
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"
    assert summary.degradation_reasons == ("reranker_degraded",)
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_disabled_reranker_fails_closed_without_generation() -> None:
    reranker = FakeReranker()
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(reranker_enabled=False),
        vector_chunks=[make_evidence_chunk(score=0.99)],
        reranker=reranker,
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"
    assert summary.degradation_reasons == ("reranker_degraded",)
    assert reranker.calls == 0
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_sensitive_query_with_unavailable_reranker_fails_closed() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(score=0.99)],
        reranker=FakeReranker(error=True),
        provider=provider,
    )
    summary, collector, _ = await run(service, make_answers_request(query="合同薪酬待遇规定"))
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_ambiguous_query_keeps_needs_clarification_when_reranker_fails() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(score=0.99)],
        reranker=FakeReranker(error=True),
        provider=provider,
    )
    summary, collector, _ = await run(service, make_answers_request(query="合同"))
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_vector_channel_failure_answers_degraded_from_keyword() -> None:
    provider = FakeChatProvider(["仅关键词通道的答案 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_error=True,
        keyword_candidates=[make_candidate()],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "completed"
    completed = CompletedData.model_validate(data)
    assert completed.result_type == "degraded"
    assert completed.degradation_reasons == ["vector_channel_failed"]
    assert summary.result_type == "degraded"
    assert completed.statistics.vector_candidate_count == 0
    assert completed.statistics.keyword_candidate_count == 1
    assert provider.stream_calls == 1


@pytest.mark.asyncio
async def test_single_keyword_channel_with_healthy_reranker_still_applies_low_score_gate() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_error=True,
        keyword_candidates=[make_candidate()],
        reranker=FakeReranker(scores=[0.05]),
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "refused_no_evidence"
    assert summary.result_type == "refused_no_evidence"
    assert summary.degradation_reasons == ("vector_channel_failed",)
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_keyword_channel_disabled_marks_degradation() -> None:
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        keyword_disabled=True,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "completed"
    assert CompletedData.model_validate(data).degradation_reasons == ["keyword_channel_disabled"]
    assert summary.result_type == "degraded"


@pytest.mark.asyncio
async def test_vector_failed_with_keyword_disabled_refuses_failed() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(),
        vector_error=True,
        keyword_disabled=True,
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    refusal = RefusalData.model_validate(data)
    assert refusal.result_type == "failed"
    assert set(summary.degradation_reasons) == {
        "vector_channel_failed",
        "keyword_channel_disabled",
    }
    assert provider.messages == []


@pytest.mark.asyncio
async def test_vector_failed_but_keyword_searched_empty_refuses_no_evidence() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(),
        vector_error=True,
        keyword_candidates=[],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    refusal = RefusalData.model_validate(data)
    assert refusal.result_type == "refused_no_evidence"
    assert summary.degradation_reasons == ("vector_channel_failed",)
    assert provider.messages == []


@pytest.mark.asyncio
async def test_mid_band_score_asks_for_clarification_without_generating() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        reranker=FakeReranker(scores=[0.2]),
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert provider.messages == []


@pytest.mark.asyncio
async def test_low_relevance_refuses_no_evidence() -> None:
    provider = FakeChatProvider()
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        reranker=FakeReranker(scores=[0.05]),
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "refused_no_evidence"
    assert provider.messages == []


@pytest.mark.asyncio
async def test_conflicting_evidence_clarifies_without_generation() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[
            make_evidence_chunk(content="ZX-900 高温告警阈值为 70°C。"),
            make_evidence_chunk(content="ZX-900 高温告警阈值为 60°C。"),
        ],
        reranker=FakeReranker(scores=[0.95, 0.94]),
        provider=provider,
    )

    summary, collector, _ = await run(
        service, make_answers_request(query="ZX-900 高温告警阈值是多少？")
    )

    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_different_threshold_attributes_still_generate() -> None:
    provider = FakeChatProvider(["两项温度分别如下 [E1] [E2]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[
            make_evidence_chunk(content="ZX-900 高温告警阈值为 70°C。"),
            make_evidence_chunk(content="ZX-900 恢复运行温度为 55°C。"),
        ],
        reranker=FakeReranker(scores=[0.95, 0.94]),
        provider=provider,
    )

    summary, collector, _ = await run(
        service, make_answers_request(query="ZX-900 告警和恢复温度是多少？")
    )

    name, data = terminal_event(collector)
    assert name == "completed"
    assert CompletedData.model_validate(data).result_type == "answered"
    assert summary.result_type == "answered"
    assert provider.stream_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["ZX-900 告警温度", "薪酬规定的展示范围"])
async def test_conflict_detector_failure_never_generates(
    query: str, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_detector(*args, **kwargs):
        raise RuntimeError("PRIVATE-EVIDENCE-MUST-NOT-LOG")

    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(content="PRIVATE-EVIDENCE-MUST-NOT-LOG")],
        reranker=FakeReranker(scores=[0.95]),
        provider=provider,
        conflict_detector=broken_detector,
    )

    with caplog.at_level(logging.WARNING):
        summary, collector, _ = await run(service, make_answers_request(query=query))

    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert provider.stream_calls == 0
    assert "PRIVATE-EVIDENCE-MUST-NOT-LOG" not in caplog.text


@pytest.mark.asyncio
async def test_empty_scope_short_circuits_conflict_detector() -> None:
    calls = 0

    def forbidden_detector(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("conflict detector must not run")

    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        provider=provider,
        conflict_detector=forbidden_detector,
    )

    summary, collector, _ = await run(service, make_answers_request(knowledge_base_ids=[]))

    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "refused_no_scope"
    assert summary.result_type == "refused_no_scope"
    assert calls == 0
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_ambiguous_query_needs_clarification_with_healthy_reranker() -> None:
    provider = FakeChatProvider(["不应生成 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(score=0.99)],
        reranker=FakeReranker(scores=[0.99]),
        provider=provider,
    )
    summary, collector, _ = await run(service, make_answers_request(query="合同"))
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"
    assert summary.result_type == "needs_clarification"
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_invalid_citation_aborts_generation() -> None:
    provider = FakeChatProvider(["答案 [E", "9] 伪造引用。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"
    assert [event_name for event_name, _ in collector.events].count("completed") == 0


@pytest.mark.asyncio
async def test_answer_without_any_citation_is_refused() -> None:
    provider = FakeChatProvider(["没有任何引用的回答。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "failed"
    assert summary.result_type == "failed"


@pytest.mark.asyncio
async def test_model_refusal_answer_maps_to_refused_no_evidence() -> None:
    provider = FakeChatProvider(["无法回答。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "refused_no_evidence"
    assert summary.result_type == "refused_no_evidence"


@pytest.mark.asyncio
async def test_provider_failure_refuses_with_safe_message() -> None:
    provider = FakeChatProvider(error=ProviderErrorCategory.RATE_LIMIT)
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        provider=provider,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "refusal"
    refusal = RefusalData.model_validate(data)
    assert refusal.result_type == "failed"
    assert "rate_limit" not in refusal.message
    assert summary.result_type == "failed"


@pytest.mark.asyncio
async def test_revalidated_history_evidence_enters_context_and_is_citable() -> None:
    kb_id = make_answers_request().knowledge_base_ids[0]
    history_candidate = make_candidate(knowledge_base_id=kb_id)
    history_evidence = [
        Evidence(
            evidence_id="",
            chunk_id=history_candidate.chunk_id,
            document_id=history_candidate.document_id,
            knowledge_base_id=kb_id,
            document_version=history_candidate.document_version,
            title="历史文档",
            section_path=(),
            page_number=None,
            content="历史证据内容：上次回答引用的条款。",
            score=1.0,
            source="history",
        )
    ]
    provider = FakeChatProvider(["结合历史证据的回答 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk(knowledge_base_id=kb_id)],
        provider=provider,
        history_evidence=history_evidence,
    )
    request = make_answers_request(
        knowledge_base_ids=[str(kb_id)],
        history=[
            {
                "role": "assistant",
                "content": "之前的回答",
                "evidence": [
                    {
                        "evidence_id": "E1",
                        "document_id": str(history_candidate.document_id),
                        "chunk_id": str(history_candidate.chunk_id),
                        "document_version": history_candidate.document_version,
                    }
                ],
            }
        ],
    )
    summary, collector, _ = await run(service, request)
    name, data = terminal_event(collector)
    assert name == "completed"
    completed = CompletedData.model_validate(data)
    assert completed.result_type == "answered"
    assert summary.context_evidence_count >= 2
    user_prompt = provider.messages[-1]["content"]
    assert "历史证据内容" in user_prompt
    assert completed.citations[0].evidence_id == "E1"
    assert completed.citations[0].document_version == history_candidate.document_version


def test_unsupported_prompt_version_cannot_be_configured() -> None:
    with pytest.raises(ValueError, match="PROMPT_VERSION"):
        pipeline_settings(prompt_version="v99")


def test_unsupported_provider_cannot_be_configured() -> None:
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        pipeline_settings(llm_provider="unknown-provider")


def test_error_data_schema_is_available_for_error_events() -> None:
    error = ErrorData(code="internal_error", message="safe", trace_id="t")
    assert error.model_dump() == {
        "code": "internal_error",
        "message": "safe",
        "trace_id": "t",
    }


@pytest.mark.asyncio
async def test_rerank_candidate_limit_trims_fused_candidates() -> None:
    reranker = FakeReranker()
    vector_chunks = [make_evidence_chunk() for _ in range(40)]
    service = make_service(pipeline_settings(), vector_chunks=vector_chunks, reranker=reranker)
    summary, _, _ = await run(service)
    # default rerank_candidate_limit=16 caps the cross-encoder input even though
    # 40 fused candidates survived fusion.
    assert summary.fused_candidate_count == 40
    assert reranker.last_passage_count == 16
    assert summary.reranked_candidate_count == 8


@pytest.mark.asyncio
async def test_rerank_candidate_limit_does_not_pad_small_sets() -> None:
    reranker = FakeReranker()
    vector_chunks = [make_evidence_chunk() for _ in range(5)]
    service = make_service(pipeline_settings(), vector_chunks=vector_chunks, reranker=reranker)
    summary, _, _ = await run(service)
    assert summary.fused_candidate_count == 5
    assert reranker.last_passage_count == 5
    assert summary.reranked_candidate_count == 5


@pytest.mark.asyncio
async def test_parent_content_reaches_context_through_graph() -> None:
    chunk = make_evidence_chunk()
    provider = FakeChatProvider(["结论成立 [E1]。"])
    enrichment = FakeEnrichment(
        parent_id=uuid4(), parent_content="父级完整章节：涵盖电压等级适用范围。"
    )
    service = make_service(
        pipeline_settings(),
        vector_chunks=[chunk],
        provider=provider,
        enrichment=enrichment,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "completed"
    assert CompletedData.model_validate(data).result_type == "answered"
    assert summary.result_type == "answered"
    user_prompt = provider.messages[-1]["content"]
    assert "父级完整章节" in user_prompt
    assert "父级上下文" in user_prompt


@pytest.mark.asyncio
async def test_parent_expansion_is_absent_without_parent_link() -> None:
    chunk = make_evidence_chunk()
    provider = FakeChatProvider(["结论成立 [E1]。"])
    enrichment = FakeEnrichment(parent_id=None, parent_content=None)
    service = make_service(
        pipeline_settings(),
        vector_chunks=[chunk],
        provider=provider,
        enrichment=enrichment,
    )
    summary, collector, _ = await run(service)
    name, data = terminal_event(collector)
    assert name == "completed"
    assert CompletedData.model_validate(data).result_type == "answered"
    user_prompt = provider.messages[-1]["content"]
    assert "父级上下文" not in user_prompt


@pytest.mark.asyncio
async def test_sensitive_query_raises_evidence_threshold() -> None:
    # score 0.4 is above the normal threshold (0.35) but below the sensitive
    # threshold (0.55), so a sensitive query must not generate.
    reranker = FakeReranker(scores=[0.4])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        reranker=reranker,
    )
    request = make_answers_request(query="这份合同的薪酬待遇是多少？")
    summary, collector, _ = await run(service, request)
    name, data = terminal_event(collector)
    assert name == "refusal"
    assert RefusalData.model_validate(data).result_type == "needs_clarification"


@pytest.mark.asyncio
async def test_normal_query_uses_lower_evidence_threshold() -> None:
    reranker = FakeReranker(scores=[0.4])
    provider = FakeChatProvider(["结论成立 [E1]。"])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        reranker=reranker,
        provider=provider,
    )
    request = make_answers_request(query="ST330-N 有哪些告警功能？")
    summary, collector, _ = await run(service, request)
    name, data = terminal_event(collector)
    assert name == "completed"
    assert CompletedData.model_validate(data).result_type == "answered"


@pytest.mark.asyncio
async def test_query_expansion_terms_reach_keyword_channel() -> None:
    keyword = FakeKeywordRetriever([make_candidate()])
    service = make_service(
        pipeline_settings(),
        vector_chunks=[make_evidence_chunk()],
        keyword_retriever=keyword,
        provider=FakeChatProvider(["结论成立 [E1]"]),
    )
    await run(service, make_answers_request(query="ST330-N 有哪些告警功能？"))
    assert keyword.last_extra_terms is not None
    assert "st330n" in keyword.last_extra_terms
    assert "报警" in keyword.last_extra_terms
