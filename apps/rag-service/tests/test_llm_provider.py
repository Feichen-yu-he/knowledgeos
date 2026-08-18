from __future__ import annotations

import json

import httpx
import pytest

from answering.llm import (
    DeepSeekChatProvider,
    _classify_http_status,
    build_chat_provider,
)
from core.config import Settings
from core.errors import ProviderError, ProviderErrorCategory, RetrievalError


def provider_settings() -> Settings:
    return Settings(rag_internal_service_token="test", llm_api_key="secret-key")


def sse_body(*chunks: str) -> str:
    lines = [
        f"data: {json.dumps({'choices': [{'delta': {'content': chunk}}]})}" for chunk in chunks
    ]
    lines.append("data: [DONE]")
    return "\n".join(lines) + "\n\n"


def make_provider(
    *, status_code: int = 200, body: str = "", transport_error: Exception | None = None
) -> DeepSeekChatProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        if transport_error is not None:
            raise transport_error
        return httpx.Response(status_code, text=body, request=request)

    return DeepSeekChatProvider(
        provider_settings(),
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://api.deepseek.com",
        ),
    )


async def collect(provider: DeepSeekChatProvider) -> list[str]:
    chunks: list[str] = []
    async for chunk in provider.stream_chat(
        messages=[{"role": "user", "content": "问题"}],
        max_output_tokens=1024,
        temperature=0.0,
    ):
        chunks.append(chunk)
    return chunks


@pytest.mark.asyncio
async def test_stream_yields_delta_chunks() -> None:
    provider = make_provider(body=sse_body("你好", "，世界"))
    assert await collect(provider) == ["你好", "，世界"]


@pytest.mark.asyncio
async def test_stream_stops_at_done_sentinel() -> None:
    body = sse_body("片段") + 'data: {"choices": []}\n\n'
    provider = make_provider(body=body)
    assert await collect(provider) == ["片段"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "category"),
    [
        (401, ProviderErrorCategory.AUTH),
        (403, ProviderErrorCategory.AUTH),
        (429, ProviderErrorCategory.RATE_LIMIT),
        (504, ProviderErrorCategory.TIMEOUT),
        (500, ProviderErrorCategory.UPSTREAM_5XX),
        (503, ProviderErrorCategory.UPSTREAM_5XX),
        (400, ProviderErrorCategory.CONTRACT),
        (404, ProviderErrorCategory.CONTRACT),
    ],
)
async def test_http_status_errors_are_classified(
    status_code: int, category: ProviderErrorCategory
) -> None:
    provider = make_provider(status_code=status_code, body="error")
    with pytest.raises(ProviderError) as error:
        await collect(provider)
    assert error.value.category == category


@pytest.mark.asyncio
async def test_transport_timeout_is_classified_as_timeout() -> None:
    provider = make_provider(transport_error=httpx.TimeoutException("timed out"))
    with pytest.raises(ProviderError) as error:
        await collect(provider)
    assert error.value.category == ProviderErrorCategory.TIMEOUT


@pytest.mark.asyncio
async def test_connection_failure_is_classified_as_upstream() -> None:
    provider = make_provider(transport_error=httpx.ConnectError("refused"))
    with pytest.raises(ProviderError) as error:
        await collect(provider)
    assert error.value.category == ProviderErrorCategory.UPSTREAM_5XX


@pytest.mark.asyncio
async def test_malformed_stream_payload_is_a_contract_error() -> None:
    provider = make_provider(body="data: not-json\n\ndata: [DONE]\n\n")
    with pytest.raises(ProviderError) as error:
        await collect(provider)
    assert error.value.category == ProviderErrorCategory.CONTRACT


def test_status_classification_table() -> None:
    assert _classify_http_status(401) == ProviderErrorCategory.AUTH
    assert _classify_http_status(429) == ProviderErrorCategory.RATE_LIMIT
    assert _classify_http_status(408) == ProviderErrorCategory.TIMEOUT
    assert _classify_http_status(503) == ProviderErrorCategory.UPSTREAM_5XX
    assert _classify_http_status(404) == ProviderErrorCategory.CONTRACT


def test_provider_build_fails_fast_without_api_key() -> None:
    with pytest.raises(RetrievalError, match="LLM_API_KEY"):
        build_chat_provider(Settings(rag_internal_service_token="test"))


def complete_body(content: str) -> str:
    return json.dumps({"choices": [{"message": {"content": content}}]})


async def complete(provider: DeepSeekChatProvider) -> str:
    return await provider.complete(
        messages=[{"role": "user", "content": "问题"}],
        max_output_tokens=256,
        temperature=0.0,
    )


@pytest.mark.asyncio
async def test_complete_returns_full_message_content() -> None:
    provider = make_provider(body=complete_body("标准化查询"))
    assert await complete(provider) == "标准化查询"


@pytest.mark.asyncio
async def test_complete_non_200_is_classified() -> None:
    provider = make_provider(status_code=401, body="unauthorized")
    with pytest.raises(ProviderError) as error:
        await complete(provider)
    assert error.value.category == ProviderErrorCategory.AUTH


@pytest.mark.asyncio
async def test_complete_malformed_payload_is_contract_error() -> None:
    provider = make_provider(body="not-json")
    with pytest.raises(ProviderError) as error:
        await complete(provider)
    assert error.value.category == ProviderErrorCategory.CONTRACT


@pytest.mark.asyncio
async def test_complete_missing_content_is_contract_error() -> None:
    provider = make_provider(body=json.dumps({"choices": [{"message": {}}]}))
    with pytest.raises(ProviderError) as error:
        await complete(provider)
    assert error.value.category == ProviderErrorCategory.CONTRACT
