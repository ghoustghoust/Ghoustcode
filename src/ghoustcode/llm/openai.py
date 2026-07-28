"""OpenAI 适配器：封装 AsyncOpenAI，输出统一 StreamEvent。"""

from __future__ import annotations

from collections.abc import AsyncIterator

import openai

from ghoustcode.config import ProviderConfig
from ghoustcode.llm.base import (
    ErrorKind,
    Message,
    ProviderError,
    StreamDone,
    StreamError,
    StreamEvent,
    TextDelta,
)


def map_exception(exc: Exception) -> ProviderError:
    """把 SDK 异常映射为统一 ProviderError（message 不含 api_key）。"""
    if isinstance(exc, openai.AuthenticationError):
        kind = ErrorKind.AUTH
    elif isinstance(exc, openai.RateLimitError):
        kind = ErrorKind.RATE_LIMIT
    elif isinstance(exc, openai.NotFoundError):
        kind = ErrorKind.NOT_FOUND
    elif isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError)):
        kind = ErrorKind.NETWORK
    elif isinstance(exc, openai.APIError):
        kind = ErrorKind.API
    else:
        kind = ErrorKind.UNKNOWN
    return ProviderError(kind=kind, message=f"{type(exc).__name__}: {exc}")


class OpenAIProvider:
    """OpenAI Chat Completions 适配器。thinking 字段对本协议不生效（忽略）。"""

    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._client = openai.AsyncOpenAI(
            api_key=config.api_key,
            base_url=config.base_url or None,
        )

    async def stream(
        self, messages: list[Message], *, system: str
    ) -> AsyncIterator[StreamEvent]:
        request_messages = [{"role": "system", "content": system}] + [
            {"role": m.role, "content": m.content} for m in messages
        ]
        try:
            stream = await self._client.chat.completions.create(
                model=self._config.model,
                messages=request_messages,
                stream=True,
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    yield TextDelta(text=delta.content)
            yield StreamDone()
        except Exception as exc:  # SDK 异常统一转为 StreamError
            yield StreamError(error=map_exception(exc))
