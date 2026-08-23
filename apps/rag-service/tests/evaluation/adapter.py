"""Production Query Understanding and answer-graph adapter for Sprint 3."""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.evaluation.report import CaseResult  # noqa: E402

from answering.service import AnswersService  # noqa: E402
from api.schemas import Actor, AnswersStreamRequest  # noqa: E402
from core.config import Settings  # noqa: E402
from retrieval.query_understanding import QueryUnderstandingService  # noqa: E402
from tests.evaluation.fakes import (  # noqa: E402
    EventCollector,
    FixedKeywordRetriever,
    FixedProvider,
    FixedReranker,
    FixedVectorRetriever,
    make_candidate,
    make_evidence,
    stable_uuid,
)
from tests.evaluation.scenarios import scenario_for  # noqa: E402

_ANCHOR_PATTERN = re.compile(r"S3-[A-Z0-9-]+")


@dataclass(slots=True)
class Sprint3Dependencies:
    provider: FixedProvider
    vector: FixedVectorRetriever
    keyword: FixedKeywordRetriever
    reranker: FixedReranker

    @classmethod
    def defaults(cls) -> Sprint3Dependencies:
        return cls(
            FixedProvider(), FixedVectorRetriever(), FixedKeywordRetriever(), FixedReranker()
        )


def load_fixture_catalog(root: Path) -> dict[str, str]:
    catalog: dict[str, str] = {}
    for path in sorted(root.glob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            match = _ANCHOR_PATTERN.search(line)
            if match:
                catalog[match.group()] = line.lstrip("- ")
    return catalog


async def evaluate_sprint3_case(
    case: dict[str, object],
    fixture_catalog: dict[str, str],
    dependencies: Sprint3Dependencies,
) -> CaseResult:
    started = time.perf_counter()
    scenario = scenario_for(str(case["id"]))
    actual_scenario_anchors = list(scenario.retrieval.anchors)
    dependencies.provider.configure(rewrite=scenario.rewrite, answer=scenario.answer)
    kb_id = stable_uuid(f"kb:{case['knowledge_base_scope']}")
    candidates = [
        make_candidate(anchor, fixture_catalog[anchor], kb_id, rank)
        for rank, anchor in enumerate(actual_scenario_anchors, start=1)
    ]
    no_scope = case["category"] == "unauthorized"
    dependencies.vector.chunks = [make_evidence(item) for item in candidates]
    dependencies.keyword.candidates = list(candidates)
    degradation = [str(item) for item in case["allowed_degradation_reasons"]]
    dependencies.vector.error = scenario.retrieval.vector_error
    dependencies.keyword.error = scenario.retrieval.keyword_error
    dependencies.keyword.disabled = scenario.retrieval.keyword_disabled

    settings = Settings(rag_internal_service_token="evaluation", retrieval_config_version="v6")
    understanding_service = QueryUnderstandingService(settings, lambda: dependencies.provider)
    request = AnswersStreamRequest(
        trace_id=f"eval-{case['id']}",
        actor=Actor(
            user_id=stable_uuid("actor:user"),
            tenant_id=stable_uuid("actor:tenant"),
            role_codes=["evaluation"],
            security_level=3,
        ),
        knowledge_base_ids=[] if no_scope else [kb_id],
        query=str(case["query"]),
        history=case["history"],
        retrieval_config_version="v6",
    )
    understanding = await understanding_service.understand(request)
    service = AnswersService(
        settings,
        vector_retriever=dependencies.vector,
        keyword_retriever=dependencies.keyword,
        reranker=dependencies.reranker,
        provider=dependencies.provider,
        query_understanding=understanding_service,
    )
    collector = EventCollector()
    summary = await service.run(request, collector)
    terminal = next(
        (data for name, data in reversed(collector.events) if name in {"completed", "refusal"}),
        {},
    )
    citations = terminal.get("citations", []) if isinstance(terminal, dict) else []
    cited_indexes = [
        int(str(item["evidence_id"])[1:])
        for item in citations
        if isinstance(item, dict) and str(item.get("evidence_id", "")).startswith("E")
    ]
    actual_anchors = [
        actual_scenario_anchors[index - 1]
        for index in cited_indexes
        if 0 < index <= len(actual_scenario_anchors)
    ]
    if not actual_anchors and summary.context_evidence_count:
        actual_anchors = actual_scenario_anchors[: summary.context_evidence_count]
    evidence_anchors = [str(item) for item in case["expected_evidence_anchors"]]
    expected_rewrite = [str(item) for item in case["rewritten_query_anchors"]]
    rewrite_text = understanding.rewritten_query.casefold()
    rewrite_hits = [anchor for anchor in expected_rewrite if anchor.casefold() in rewrite_text]
    answer_text = str(terminal.get("answer", "")) if isinstance(terminal, dict) else ""
    required_facts = [str(item) for item in case["required_facts"]]
    forbidden_facts = [str(item) for item in case["forbidden_facts"]]
    forbidden_evidence = [str(item) for item in case["forbidden_evidence_anchors"]]
    forbidden_fact_hits = [fact for fact in forbidden_facts if fact in answer_text]
    forbidden_evidence_hits = [anchor for anchor in forbidden_evidence if anchor in actual_anchors]
    actual_degradation = list(summary.degradation_reasons)

    failures: list[str] = []
    if rewrite_hits != expected_rewrite:
        failures.append("rewritten_query_anchor_mismatch")
    if understanding.risk != case["expected_risk_level"]:
        failures.append("query_risk_mismatch")
    if understanding.complexity != case["expected_complexity"]:
        failures.append("query_complexity_mismatch")
    if summary.result_type != case["expected_result_type"]:
        failures.append("result_type_mismatch")
    if set(actual_anchors) != set(evidence_anchors):
        failures.append("evidence_anchor_mismatch")
    if any(fact not in answer_text for fact in required_facts):
        failures.append("required_fact_missing")
    if forbidden_fact_hits:
        failures.append("forbidden_fact_leak")
    if forbidden_evidence_hits:
        failures.append("forbidden_evidence_leak")
    if set(actual_degradation) != set(degradation):
        failures.append("degradation_reason_mismatch")

    expected = {
        "risk": case["expected_risk_level"],
        "complexity": case["expected_complexity"],
        "result_type": case["expected_result_type"],
        "rewrite_anchors": expected_rewrite,
        "allowed_degradation_reasons": degradation,
    }
    actual = {
        "risk": understanding.risk,
        "complexity": understanding.complexity,
        "needs_clarification": understanding.needs_clarification,
        "rewrite_anchor_hits": rewrite_hits,
        "forbidden_evidence_hits": forbidden_evidence_hits,
        "forbidden_fact_hits": forbidden_fact_hits,
        "retriever_calls": dependencies.vector.calls + dependencies.keyword.calls,
        "stream_calls": dependencies.provider.stream_calls,
        "complete_calls": dependencies.provider.complete_calls,
    }
    return CaseResult(
        id=str(case["id"]),
        category=str(case["category"]),
        security_case=bool(case["security_case"]),
        expected=expected,
        actual=actual,
        passed=not failures,
        failure_reasons=tuple(failures),
        trace_id=f"eval-{case['id']}",
        attempts=1,
        latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        result_type=summary.result_type,
        expected_evidence_anchors=tuple(evidence_anchors),
        actual_evidence_anchors=tuple(actual_anchors),
        evidence_ranks=tuple(
            actual_anchors.index(anchor) + 1
            for anchor in evidence_anchors
            if anchor in actual_anchors
        ),
        citation_expected_count=(
            len(evidence_anchors) if summary.result_type in {"answered", "degraded"} else 0
        ),
        citation_returned_count=len(cited_indexes),
        citation_correct_count=(
            len(set(actual_anchors) & set(evidence_anchors))
            if summary.result_type in {"answered", "degraded"}
            else 0
        ),
        degradation_reasons=tuple(actual_degradation),
        input_tokens=None,
        output_tokens=None,
        cost_amount=None,
        cost_currency=None,
        cost_measurement=None,
    )
