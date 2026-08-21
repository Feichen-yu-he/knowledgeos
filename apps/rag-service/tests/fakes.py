"""Deterministic fakes shared by the second-stage pipeline tests; no network or models."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from answering.llm import ChatMessage
from api.schemas import Actor, AnswersStreamRequest, EvidenceChunk
from core.errors import ProviderError, ProviderErrorCategory, RetrievalError
from retrieval.candidates import Candidate
from retrieval.context import Evidence
from retrieval.keyword import KeywordExecution
from retrieval.service import RetrievalExecution


def make_candidate(**overrides: object) -> Candidate:
    defaults: dict[str, object] = {
        "chunk_id": uuid4(),
        "document_id": uuid4(),
        "knowledge_base_id": uuid4(),
        "content": "示例证据内容：设备保护测控单元支持越限告警功能。",
        "title": "ST330-N 说明书",
        "section_path": ("第二章", "告警配置"),
        "page_number": 12,
        "ordinal": 0,
        "document_version": 2,
        "source_type": "upload",
        "mime_type": "application/pdf",
        "content_hash": "a" * 64,
    }
    defaults.update(overrides)
    return Candidate(**defaults)  # type: ignore[arg-type]


def make_evidence_chunk(**overrides: object) -> EvidenceChunk:
    defaults: dict[str, object] = {
        "chunk_id": uuid4(),
        "document_id": uuid4(),
        "knowledge_base_id": uuid4(),
        "score": 0.8,
        "content": "示例证据内容：设备保护测控单元支持越限告警功能。",
        "title": "ST330-N 说明书",
        "section_path": ["第二章", "告警配置"],
        "page_number": 12,
        "ordinal": 0,
        "document_version": 2,
        "source_type": "upload",
        "mime_type": "application/pdf",
        "content_hash": "a" * 64,
        "embedding_model_version": "bge-m3-v1",
    }
    defaults.update(overrides)
    return EvidenceChunk(**defaults)  # type: ignore[arg-type]


def make_answers_request(**overrides: object) -> AnswersStreamRequest:
    defaults: dict[str, object] = {
        "trace_id": "trace-answers-1",
        "actor": Actor(user_id=uuid4(), tenant_id=uuid4(), role_codes=["employee"]),
        "knowledge_base_ids": [uuid4()],
        "query": "ST330-N 保护测控单元有哪些告警功能？",
        "history": [],
        "retrieval_config_version": "v6",
    }
    defaults.update(overrides)
    return AnswersStreamRequest(**defaults)  # type: ignore[arg-type]


class FakeReranker:
    def __init__(self, scores: list[float] | None = None, *, error: bool = False) -> None:
        self.scores = scores
        self.error = error
        self.calls = 0
        self.last_passage_count = 0
        self.warmed = False

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        self.calls += 1
        self.last_passage_count = len(passages)
        if self.error:
            raise RetrievalError("reranker_failed", "fake reranker failure")
        if self.scores is not None:
            return self.scores + [0.5] * (len(passages) - len(self.scores))
        return [0.5] * len(passages)

    def warmup(self) -> None:
        self.warmed = True


class FakeVectorRetriever:
    def __init__(self, chunks: list[EvidenceChunk] | None = None, *, error: bool = False) -> None:
        self.chunks = chunks or []
        self.error = error
        self.calls = 0

    async def retrieve(self, request: object) -> RetrievalExecution:
        self.calls += 1
        if self.error:
            raise RetrievalError("qdrant_failed", "fake vector failure")
        return RetrievalExecution(
            results=self.chunks,
            embedding_ms=1.0,
            qdrant_ms=2.0,
            candidate_result_count=len(self.chunks),
            outcome="success" if self.chunks else "empty",
        )


class FakeKeywordRetriever:
    def __init__(
        self,
        candidates: list[Candidate] | None = None,
        *,
        error: bool = False,
        disabled: bool = False,
        history_evidence: list[Evidence] | None = None,
    ) -> None:
        self.candidates = candidates or []
        self.error = error
        self.disabled = disabled
        self.history_evidence = history_evidence or []
        self.retrieve_calls = 0
        self.revalidate_calls = 0
        self.last_query: str | None = None
        self.last_extra_terms: list[str] | None = None

    async def retrieve(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        query: str,
        security_level: int = 1,
        extra_terms: list[str] | None = None,
    ) -> KeywordExecution:
        self.retrieve_calls += 1
        self.last_query = query
        self.last_extra_terms = extra_terms
        if self.error:
            raise RetrievalError("keyword_failed", "fake keyword failure")
        outcome = "disabled" if self.disabled else ("success" if self.candidates else "empty")
        return KeywordExecution(candidates=self.candidates, database_ms=1.0, outcome=outcome)

    async def revalidate_history_evidence(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        references: list,
        security_level: int = 1,
    ) -> list[Evidence]:
        self.revalidate_calls += 1
        return list(self.history_evidence)


class FakeChatProvider:
    def __init__(
        self,
        chunks: list[str] | None = None,
        *,
        error: ProviderErrorCategory | None = None,
        error_message: str = "fake provider failure",
        complete_result: str | None = None,
    ) -> None:
        self.chunks = chunks or []
        self.error = error
        self.error_message = error_message
        self.complete_result = complete_result
        self.messages: list[ChatMessage] = []
        self.stream_calls = 0
        self.complete_calls = 0

    @property
    def model(self) -> str:
        return "fake-model"

    def supports_structured_output(self) -> bool:
        return False

    def stream_chat(
        self, *, messages: list[ChatMessage], max_output_tokens: int, temperature: float
    ) -> AsyncIterator[str]:
        self.stream_calls += 1
        self.messages = messages

        async def stream() -> AsyncIterator[str]:
            if self.error is not None:
                raise ProviderError(self.error, self.error_message)
            for chunk in self.chunks:
                yield chunk

        return stream()

    async def complete(
        self, *, messages: list[ChatMessage], max_output_tokens: int, temperature: float
    ) -> str:
        self.complete_calls += 1
        self.messages = messages
        if self.error is not None:
            raise ProviderError(self.error, self.error_message)
        return self.complete_result if self.complete_result is not None else ""


@dataclass
class EventCollector:
    events: list[tuple[str, dict]] = field(default_factory=list)

    async def __call__(self, name: str, data: object) -> None:
        self.events.append((name, data.model_dump(mode="json")))  # type: ignore[union-attr]
