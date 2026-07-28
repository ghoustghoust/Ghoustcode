"""Anthropic 适配器：封装 AsyncAnthropic，输出统一 StreamEvent。"""

from __future__ import annotations

from collections.abc import AsyncIterator

import anthropic

from ghoustcode.config import ProviderConfig
from ghoustcode.llm.base import (
    ErrorKind,
    Message,
    ProviderError,
    StreamDone,
    StreamError,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
)

THINKING_BUDGET_TOKENS = 4096
MAX_TOKENS = 8192  # 必须大于 thinking budget


def map_exception(exc: Exception) -> ProviderError:
    """把 SDK 异常映射为统一 ProviderError（message 不含 api_key）。"""
    if isinstance(exc, anthropic.AuthenticationError):
        kind = ErrorKind.AUTH
    elif isinstance(exc, anthropic.RateLimitError):
        kind = ErrorKind.RATE_LIMIT
    elif isinstance(exc, anthropic.NotFoundError):
        kind = ErrorKind.NOT_FOUND
    elif isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        kind = ErrorKind.NETWORK
    elif isinstance(exc, anthropic.APIError):
        kind = ErrorKind.API
    else:
        kind = ErrorKind.UNKNOWN
    return ProviderError(kind=kind, message=f"{type(exc).__name__}: {exc}")


class AnthropicProvider:
    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._client = anthropic.AsyncAnthropic(
            api_key=config.api_key,
            base_url=config.base_url or None,
        )

    async def stream(
        self, messages: list[Message], *, system: str
    ) -> AsyncIterator[StreamEvent]:
        kwargs: dict = {
            "model": self._config.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
        }
        if self._config.thinking:
            kwargs["thinking"] = {
                "type": "enabled",
                "budget_tokens": THINKING_BUDGET_TOKENS,
            }
        try:
            raw = await self._client.messages.create(**kwargs)
            async for event in raw:
                if event.type == "content_block_delta":
                    delta = event.delta
                    if delta.type == "text_delta":
                        yield TextDelta(text=delta.text)
                    elif delta.type == "thinking_delta":
                        yield ThinkingDelta(text=delta.thinking)
                elif event.type == "message_stop":
                    yield StreamDone()
        except Exception as exc:  # SDK 异常统一转为 StreamError
            yield StreamError(error=map_exception(exc))
