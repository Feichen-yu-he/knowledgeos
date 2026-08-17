"""Token-budgeted evidence context assembly with run-local citation ids."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from uuid import UUID

from core.config import Settings
from retrieval.candidates import Candidate, ScoredCandidate

_CJK_CHAR_PATTERN = re.compile(r"[㐀-䶿一-鿿]")
_WORD_PATTERN = re.compile(r"[0-9a-z]+", re.IGNORECASE)

# One document may contribute at most this many evidence blocks to the context,
# so no single document can crowd out the rest of the authorized scope.
_MAX_EVIDENCE_PER_DOCUMENT = 2


def estimate_tokens(text: str) -> int:
    """Approximate token count: one per CJK character plus one per latin/number word.

    A heuristic, not a tokenizer: DeepSeek and BGE tokenizers both segment Chinese
    close to character granularity and latin text close to word granularity.
    """
    return len(_CJK_CHAR_PATTERN.findall(text)) + len(_WORD_PATTERN.findall(text))


@dataclass(frozen=True, slots=True)
class Evidence:
    """One citation-eligible context block with its run-local stable id (E1, E2, ...)."""

    evidence_id: str
    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    document_version: int
    title: str | None
    section_path: tuple[str, ...]
    page_number: int | None
    content: str
    score: float
    source: str  # "reranked" | "history"
    parent_content: str | None = None


@dataclass(frozen=True, slots=True)
class ContextSelection:
    evidence: tuple[Evidence, ...]
    context_text: str
    token_estimate: int


class ContextBuilder:
    """Selects a diverse, position-complete evidence set inside the token budget.

    Selection order: reranker score first, then version/position completeness as a
    tie-break, then document diversity (max two blocks per document). History
    evidence that survived re-validation is prepended and competes for the same
    budget. Evidence ids E1..En are assigned in final selection order and are only
    valid inside this run.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build(
        self,
        scored: list[ScoredCandidate],
        *,
        history_evidence: list[Evidence],
    ) -> ContextSelection:
        ordered = sorted(
            scored,
            key=lambda item: (
                item.score,
                _position_complete(item.candidate),
                item.rrf_score,
            ),
            reverse=True,
        )
        selected: list[Evidence] = []
        per_document_count: dict[UUID, int] = {}
        budget = self.settings.context_max_tokens
        token_estimate = 0

        def fits(block: str) -> bool:
            nonlocal token_estimate
            cost = estimate_tokens(block)
            if token_estimate + cost > budget:
                return False
            token_estimate += cost
            return True

        for evidence in history_evidence[: self.settings.context_history_max_evidence]:
            if len(selected) >= self.settings.context_max_evidence:
                break
            if per_document_count.get(evidence.document_id, 0) >= _MAX_EVIDENCE_PER_DOCUMENT:
                continue
            if not fits(
                _render_evidence_block(
                    evidence,
                    evidence_id="",
                    parent_max_tokens=self.settings.parent_context_max_tokens,
                )
            ):
                continue
            selected.append(evidence)
            per_document_count[evidence.document_id] = (
                per_document_count.get(evidence.document_id, 0) + 1
            )

        for item in ordered:
            if len(selected) >= self.settings.context_max_evidence:
                break
            document_id = item.candidate.document_id
            if per_document_count.get(document_id, 0) >= _MAX_EVIDENCE_PER_DOCUMENT:
                continue
            evidence = _evidence_from_scored(item)
            if not fits(
                _render_evidence_block(
                    evidence,
                    evidence_id="",
                    parent_max_tokens=self.settings.parent_context_max_tokens,
                )
            ):
                continue
            selected.append(evidence)
            per_document_count[document_id] = per_document_count.get(document_id, 0) + 1

        identified = [
            replace(evidence, evidence_id=f"E{index}")
            for index, evidence in enumerate(selected, start=1)
        ]
        context_text = "\n\n".join(
            _render_evidence_block(
                evidence,
                evidence_id=evidence.evidence_id,
                parent_max_tokens=self.settings.parent_context_max_tokens,
            )
            for evidence in identified
        )
        return ContextSelection(
            evidence=tuple(identified),
            context_text=context_text,
            token_estimate=sum(estimate_tokens(evidence.content) for evidence in identified),
        )


def _position_complete(candidate: Candidate) -> bool:
    return bool(candidate.title and candidate.section_path and candidate.page_number)


def _evidence_from_scored(item: ScoredCandidate) -> Evidence:
    candidate = item.candidate
    return Evidence(
        evidence_id="",
        chunk_id=candidate.chunk_id,
        document_id=candidate.document_id,
        knowledge_base_id=candidate.knowledge_base_id,
        document_version=candidate.document_version,
        title=candidate.title,
        section_path=candidate.section_path,
        page_number=candidate.page_number,
        content=candidate.content,
        score=item.score,
        source="reranked",
        parent_content=candidate.parent_content,
    )


def _render_evidence_block(evidence: Evidence, *, evidence_id: str, parent_max_tokens: int) -> str:
    header = f"【证据 {evidence_id}】" if evidence_id else "【证据】"
    title = evidence.title or "无"
    section = " / ".join(evidence.section_path) if evidence.section_path else "无"
    page = str(evidence.page_number) if evidence.page_number else "无"
    lines = [
        header,
        f"标题：{title}",
        f"章节：{section}",
        f"页码：{page}",
        f"文档版本：v{evidence.document_version}",
        f"内容：\n{evidence.content}",
    ]
    if evidence.parent_content:
        lines.append(
            f"父级上下文：\n{_truncate_parent_content(evidence.parent_content, parent_max_tokens)}"
        )
    return "\n".join(lines)


def _truncate_parent_content(parent_content: str, max_tokens: int) -> str:
    """Cut parent content to roughly ``max_tokens`` tokens (CJK char ≈ 1 token).

    A heuristic truncation, not a tokenizer: parent chunks are chapter-scale
    Chinese text, so one token per character is a close approximation.
    """
    if max_tokens <= 0:
        return ""
    if estimate_tokens(parent_content) <= max_tokens:
        return parent_content
    return parent_content[:max_tokens] + "…（父级内容已截断）"
