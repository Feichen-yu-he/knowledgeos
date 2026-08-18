from __future__ import annotations

import pytest

from api.schemas import AnswersStreamRequest
from core.config import Settings
from core.errors import ProviderErrorCategory
from retrieval.query_understanding import QueryUnderstandingService, _parse_llm_json
from retrieval.synonyms import expand_query_tokens
from tests.fakes import FakeChatProvider, make_answers_request


def service(provider: FakeChatProvider | None = None) -> QueryUnderstandingService:
    return QueryUnderstandingService(
        Settings(rag_internal_service_token="test"),
        provider_getter=lambda: provider or FakeChatProvider(),
    )


@pytest.mark.asyncio
async def test_sensitive_keyword_rule_classifies_risk() -> None:
    request = make_answers_request(query="这份合同的薪酬待遇是多少？")
    understanding = await service().understand(request)
    assert understanding.risk == "sensitive"


@pytest.mark.asyncio
async def test_multi_hop_connective_rule_classifies_complexity() -> None:
    request = make_answers_request(query="ST330-N 的耐湿热试验与静电放电试验分别遵循什么标准？")
    understanding = await service().understand(request)
    assert understanding.complexity == "multi-hop"


@pytest.mark.asyncio
async def test_short_query_needs_clarification() -> None:
    request = make_answers_request(query="保护测控？")
    understanding = await service().understand(request)
    assert understanding.needs_clarification is True


@pytest.mark.asyncio
async def test_no_coreference_or_history_skips_llm() -> None:
    provider = FakeChatProvider()
    request = make_answers_request(query="ST330-N 有哪些保护功能？")
    understanding = await service(provider).understand(request)
    assert understanding.rewritten_query == "ST330-N 有哪些保护功能？"
    assert provider.messages == []  # LLM was never invoked


@pytest.mark.asyncio
async def test_coreference_triggers_llm_rewrite() -> None:
    provider = FakeChatProvider(
        complete_result=(
            '{"rewritten_query": "ST330-N 的告警功能", "risk": "normal", '
            '"complexity": "simple", "needs_clarification": false}'
        )
    )
    request = make_answers_request(
        query="它有哪些告警功能？",
        history=[{"role": "user", "content": "ST330-N 有哪些功能？"}],
    )
    understanding = await service(provider).understand(request)
    assert understanding.rewritten_query == "ST330-N 的告警功能"
    assert provider.messages  # LLM was invoked


@pytest.mark.asyncio
async def test_history_alone_triggers_llm_rewrite() -> None:
    provider = FakeChatProvider(
        complete_result=(
            '{"rewritten_query": "ST330-N 的工作温度范围", "risk": "normal", '
            '"complexity": "simple", "needs_clarification": false}'
        )
    )
    request = make_answers_request(
        query="它的工作温度是多少？",
        history=[{"role": "user", "content": "ST330-N 的使用环境是什么？"}],
    )
    understanding = await service(provider).understand(request)
    assert understanding.rewritten_query == "ST330-N 的工作温度范围"


@pytest.mark.asyncio
async def test_llm_rewrite_failure_falls_back_to_original() -> None:
    provider = FakeChatProvider(error=ProviderErrorCategory.RATE_LIMIT)
    request = make_answers_request(
        query="它有哪些告警？",
        history=[{"role": "user", "content": "ST330-N 说明书"}],
    )
    understanding = await service(provider).understand(request)
    assert understanding.rewritten_query == "它有哪些告警？"
    assert understanding.risk == "normal"


@pytest.mark.asyncio
async def test_llm_malformed_json_falls_back_to_original() -> None:
    provider = FakeChatProvider(complete_result="这不是 JSON")
    request = make_answers_request(
        query="它有哪些告警？",
        history=[{"role": "user", "content": "ST330-N 说明书"}],
    )
    understanding = await service(provider).understand(request)
    assert understanding.rewritten_query == "它有哪些告警？"


@pytest.mark.asyncio
async def test_expansion_appends_synonym_aliases() -> None:
    request = make_answers_request(query="ST330-N 有哪些告警功能？")
    understanding = await service().understand(request)
    assert "st330n" in understanding.expanded_terms
    assert "报警" in understanding.expanded_terms


def test_expand_query_tokens_deduplicates_and_returns_aliases() -> None:
    extra = expand_query_tokens(["st330", "n", "告警"])
    assert "st330n" in extra
    assert "报警" in extra
    assert "预警" in extra
    assert "st330" not in extra  # original tokens never echoed back


def test_expand_query_tokens_returns_aliases_for_matches() -> None:
    extra = expand_query_tokens(["温度", "精度"])
    assert set(extra) == {"温升", "准确度"}


def test_expand_query_tokens_no_match_returns_empty() -> None:
    assert expand_query_tokens(["没有", "匹配"]) == []


def test_parse_llm_json_tolerates_surrounding_prose() -> None:
    parsed = _parse_llm_json(
        '结果是 {"rewritten_query": "x", "risk": "normal", "complexity": "simple", '
        '"needs_clarification": false}'
    )
    assert parsed == {
        "rewritten_query": "x",
        "risk": "normal",
        "complexity": "simple",
        "needs_clarification": False,
    }


def test_parse_llm_json_rejects_non_json() -> None:
    assert _parse_llm_json("这不是 JSON") is None
    assert _parse_llm_json("") is None


def test_request_accepts_security_level_default() -> None:
    request: AnswersStreamRequest = make_answers_request()
    assert request.actor.security_level == 1
