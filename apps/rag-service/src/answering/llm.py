"""OpenAI-compatible chat provider abstraction with categorized failures."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal, Protocol, TypedDict

import httpx

from core.config import Settings
from core.errors import ProviderError, ProviderErrorCategory, RetrievalError

ChatRole = Literal["system", "user", "assistant"]


class ChatMessage(TypedDict):
    role: ChatRole
    content: str


class ChatProvider(Protocol):
    """Chat abstraction isolating model, endpoint, key, and error taxonomy."""

    @property
    def model(self) -> str: ...

    def supports_structured_output(self) -> bool: ...

    def stream_chat(
        self,
        *,
        messages: list[ChatMessage],
        max_output_tokens: int,
        temperature: float,
    ) -> AsyncIterator[str]: ...

    async def complete(
        self,
        *,
        messages: list[ChatMessage],
        max_output_tokens: int,
        temperature: float,
    ) -> str: ...


def _classify_http_status(status_code: int) -> ProviderErrorCategory:
    if status_code in (401, 403):
        return ProviderErrorCategory.AUTH
    if status_code == 429:
        return ProviderErrorCategory.RATE_LIMIT
    if status_code in (408, 504):
        return ProviderErrorCategory.TIMEOUT
    if 500 <= status_code < 600:
        return ProviderErrorCategory.UPSTREAM_5XX
    return ProviderErrorCategory.CONTRACT


class DeepSeekChatProvider:
    """OpenAI-compatible streaming chat client for the default DeepSeek provider.

    Never logs the API key, the full prompt, or the upstream response body; only
    the categorized failure surfaces through :class:`ProviderError`.
    """

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self.settings = settings
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key.get_secret_value()
        self.timeout_seconds = settings.llm_timeout_seconds
        self._client_factory = client_factory

    @property
    def model(self) -> str:
        return self.settings.llm_model

    def supports_structured_output(self) -> bool:
        # This pipeline uses constrained inline citation markers ([E1]) plus
        # server-side validation instead of provider structured outputs.
        return False

    async def complete(
        self,
        *,
        messages: list[ChatMessage],
        max_output_tokens: int,
        temperature: float,
    ) -> str:
        """One non-streaming completion; returns the full assistant text."""
        client = self._make_client()
        try:
            response = await client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": max_output_tokens,
                    "temperature": temperature,
                    "stream": False,
                },
            )
            if response.status_code != 200:
                raise ProviderError(
                    _classify_http_status(response.status_code),
                    f"chat completions returned status {response.status_code}",
                )
            try:
                payload = response.json()
            except ValueError as error:
                raise ProviderError(
                    ProviderErrorCategory.CONTRACT, "malformed completion payload"
                ) from error
            return _extract_message_content(payload)
        except ProviderError:
            raise
        except httpx.TimeoutException as error:
            raise ProviderError(
                ProviderErrorCategory.TIMEOUT, "upstream request timed out"
            ) from error
        except httpx.HTTPError as error:
            raise ProviderError(
                ProviderErrorCategory.UPSTREAM_5XX, "upstream transport failure"
            ) from error

    async def stream_chat(
        self,
        *,
        messages: list[ChatMessage],
        max_output_tokens: int,
        temperature: float,
    ) -> AsyncIterator[str]:
        client = self._make_client()
        try:
            async with client.stream(
                "POST",
                "/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": max_output_tokens,
                    "temperature": temperature,
                    "stream": True,
                },
            ) as response:
                if response.status_code != 200:
                    raise ProviderError(
                        _classify_http_status(response.status_code),
                        f"chat completions returned status {response.status_code}",
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[len("data:") :].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        event = json.loads(payload)
                    except ValueError as error:
                        raise ProviderError(
                            ProviderErrorCategory.CONTRACT, "malformed stream payload"
                        ) from error
                    delta_text = _extract_delta_text(event)
                    if delta_text:
                        yield delta_text
        except ProviderError:
            raise
        except httpx.TimeoutException as error:
            raise ProviderError(
                ProviderErrorCategory.TIMEOUT, "upstream request timed out"
            ) from error
        except httpx.HTTPError as error:
            raise ProviderError(
                ProviderErrorCategory.UPSTREAM_5XX, "upstream transport failure"
            ) from error

    def _make_client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout_seconds)


def _extract_delta_text(event: Any) -> str | None:
    if not isinstance(event, dict):
        return None
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else None
    if not isinstance(delta, dict):
        return None
    content = delta.get("content")
    return content if isinstance(content, str) else None


def _extract_message_content(event: Any) -> str:
    """Extract the assistant text from a non-streaming completion response."""
    if not isinstance(event, dict):
        raise ProviderError(ProviderErrorCategory.CONTRACT, "malformed completion payload")
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderError(ProviderErrorCategory.CONTRACT, "completion has no choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ProviderError(ProviderErrorCategory.CONTRACT, "completion has no message content")
    return content


def build_chat_provider(
    settings: Settings,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> ChatProvider:
    """Resolve the configured provider, failing fast on missing credentials."""
    if settings.llm_provider == "deepseek":
        if not settings.llm_api_key.get_secret_value():
            raise RetrievalError("configuration_invalid", "LLM_API_KEY must be configured")
        return DeepSeekChatProvider(settings, client_factory=client_factory)
    raise RetrievalError(
        "configuration_invalid", f"Unsupported LLM_PROVIDER {settings.llm_provider!r}"
    )
