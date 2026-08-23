"""AnswersService: runs the one-way LangGraph pipeline and reports a safe summary."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from answering.graph import AnswersState, ConflictDetector, EventEmitter, build_answers_graph
from answering.llm import ChatProvider, build_chat_provider
from api.schemas import AnswersStreamRequest, HistoryMessage
from clients.postgres_keyword import KeywordDatabaseClient
from core.config import Settings
from core.errors import RetrievalError
from retrieval.conflicts import detect_evidence_conflicts
from retrieval.context import ContextBuilder, Evidence
from retrieval.enrichment import ChunkEnrichmentService
from retrieval.keyword import KeywordRetrievalService
from retrieval.query_understanding import QueryUnderstandingService
from retrieval.reranker import Reranker
from retrieval.service import VectorRetrievalService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Non-sensitive pipeline statistics for the RAG Run record and logs."""

    result_type: str
    knowledge_base_count: int
    keyword_candidate_count: int
    vector_candidate_count: int
    fused_candidate_count: int
    reranked_candidate_count: int
    context_evidence_count: int
    degradation_reasons: tuple[str, ...]
    retrieval_ms: float
    fusion_ms: float
    rerank_ms: float
    generation_ms: float
    total_ms: float


class AnswersService:
    """Owns the compiled pipeline graph and its lazy provider, reranker, and database clients."""

    def __init__(
        self,
        settings: Settings,
        *,
        vector_retriever: VectorRetrievalService,
        keyword_retriever: KeywordRetrievalService,
        reranker: Reranker,
        provider: ChatProvider | None = None,
        keyword_db_client: KeywordDatabaseClient | None = None,
        enrichment: ChunkEnrichmentService | None = None,
        query_understanding: QueryUnderstandingService | None = None,
        conflict_detector: ConflictDetector = detect_evidence_conflicts,
    ) -> None:
        self.settings = settings
        self.reranker = reranker
        self._vector_retriever = vector_retriever
        self._keyword_retriever = keyword_retriever
        self._keyword_db_client = keyword_db_client
        self._provider = provider
        self._graph = build_answers_graph(
            settings,
            vector_retriever=vector_retriever,
            keyword_retriever=keyword_retriever,
            reranker=reranker,
            context_builder=ContextBuilder(settings),
            provider_getter=self._get_provider,
            history_revalidator=self._revalidate_history,
            enrichment=enrichment or ChunkEnrichmentService(settings, db_client=keyword_db_client),
            query_understanding=query_understanding
            or QueryUnderstandingService(settings, self._get_provider),
            conflict_detector=conflict_detector,
        )

    def _get_provider(self) -> ChatProvider:
        if self._provider is None:
            self._provider = build_chat_provider(self.settings)
        return self._provider

    async def warmup(self) -> None:
        """Warm the reranker; degrade instead of failing startup when it's unavailable."""
        if self.settings.reranker_enabled:
            try:
                await asyncio.to_thread(self.reranker.warmup)
            except RetrievalError as error:
                logger.warning("reranker_warmup_failed_degraded category=%s", error.category)

    async def _revalidate_history(self, request: AnswersStreamRequest) -> list[Evidence]:
        references = _collect_history_references(request.history)[
            : self.settings.context_history_max_evidence
        ]
        if not references:
            return []
        return await self._keyword_retriever.revalidate_history_evidence(
            tenant_id=request.actor.tenant_id,
            knowledge_base_ids=request.knowledge_base_ids,
            references=references,
            security_level=request.actor.security_level,
        )

    async def run(self, request: AnswersStreamRequest, emit: EventEmitter) -> RunSummary:
        """Run one full pipeline pass and return the non-sensitive run summary."""
        total_started = perf_counter()
        state: AnswersState = await self._graph.ainvoke(
            {"request": request}, config={"configurable": {"emitter": emit}}
        )
        total_ms = (perf_counter() - total_started) * 1000
        summary = _summary_from_state(state, total_ms=total_ms)
        logger.info(
            "answers_stream_finished trace_id=%s tenant_id=%s knowledge_base_count=%d "
            "keyword_candidates=%d vector_candidates=%d fused_candidates=%d "
            "reranked_candidates=%d context_evidence=%d result_type=%s degradation=%s "
            "retrieval_ms=%.2f fusion_ms=%.2f rerank_ms=%.2f generation_ms=%.2f total_ms=%.2f",
            request.trace_id,
            request.actor.tenant_id,
            summary.knowledge_base_count,
            summary.keyword_candidate_count,
            summary.vector_candidate_count,
            summary.fused_candidate_count,
            summary.reranked_candidate_count,
            summary.context_evidence_count,
            summary.result_type,
            ",".join(summary.degradation_reasons) or "none",
            summary.retrieval_ms,
            summary.fusion_ms,
            summary.rerank_ms,
            summary.generation_ms,
            total_ms,
        )
        return summary


def _collect_history_references(history: list[HistoryMessage]) -> list[tuple[UUID, UUID, int]]:
    """Most-recent-first, deduplicated historical evidence references (untrusted)."""
    references: list[tuple[UUID, UUID, int]] = []
    seen_chunks: set[UUID] = set()
    for message in reversed(history):
        for reference in message.evidence:
            if reference.chunk_id in seen_chunks:
                continue
            seen_chunks.add(reference.chunk_id)
            references.append(
                (reference.document_id, reference.chunk_id, reference.document_version)
            )
    return references


def _summary_from_state(state: AnswersState, *, total_ms: float) -> RunSummary:
    if state.get("decision") == "completed":
        result_type = state.get("result_type", "answered")
    else:
        result_type = state.get("refusal_type", "failed")
    request: AnswersStreamRequest | None = state.get("request")
    return RunSummary(
        result_type=result_type,
        knowledge_base_count=len(request.knowledge_base_ids) if request else 0,
        keyword_candidate_count=state.get("keyword_candidate_count", 0),
        vector_candidate_count=state.get("vector_candidate_count", 0),
        fused_candidate_count=state.get("fused_candidate_count", 0),
        reranked_candidate_count=state.get("reranked_candidate_count", 0),
        context_evidence_count=state.get("context_evidence_count", 0),
        degradation_reasons=tuple(state.get("degradation_reasons", [])),
        retrieval_ms=state.get("retrieval_ms", 0.0),
        fusion_ms=state.get("fusion_ms", 0.0),
        rerank_ms=state.get("rerank_ms", 0.0),
        generation_ms=state.get("generation_ms", 0.0),
        total_ms=total_ms,
    )
