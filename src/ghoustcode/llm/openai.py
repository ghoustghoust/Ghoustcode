"""OpenAI 适配器：封装 AsyncOpenAI，输出统一 StreamEvent。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import openai

from ghoustcode.config import ProviderConfig
from ghoustcode.llm.base import (
    ROLE_TOOL,
    ErrorKind,
    Message,
    ProviderError,
    StreamDone,
    StreamError,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolDefinition,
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


def _to_api(message: Message) -> dict:
    """单条消息 → API 格式（assistant 工具调用与 role=tool 均有天然对应）。"""
    if message.role == ROLE_TOOL:
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": message.content,
        }
    if message.role == "assistant" and message.tool_calls:
        return {
            "role": "assistant",
            "content": message.content or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in message.tool_calls
            ],
        }
    return {"role": message.role, "content": message.content}


class OpenAIProvider:
    """OpenAI Chat Completions 适配器。thinking 字段对本协议不生效（忽略）。"""

    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._client = openai.AsyncOpenAI(
            api_key=config.api_key,
            base_url=config.base_url or None,
        )

    async def stream(
        self,
        messages: list[Message],
        *,
        system: str,
        tools: list[ToolDefinition] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        request_messages = [{"role": "system", "content": system}] + [
            _to_api(m) for m in messages
        ]
        kwargs: dict = {
            "model": self._config.model,
            "messages": request_messages,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            buckets: dict[int, dict] = {}  # index → 组装中的 tool_call 碎片
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if not delta:
                    continue
                if delta.content:
                    yield TextDelta(text=delta.content)
                for tc in delta.tool_calls or []:
                    bucket = buckets.setdefault(
                        tc.index, {"id": "", "name": "", "arguments": []}
                    )
                    # id/name 只在首个碎片出现，首次赋值；重复碎片不累加防串名
                    if tc.id and not bucket["id"]:
                        bucket["id"] = tc.id
                    function = tc.function
                    if function:
                        if function.name and not bucket["name"]:
                            bucket["name"] = function.name
                        if function.arguments:
                            bucket["arguments"].append(function.arguments)
            for index in sorted(buckets):
                bucket = buckets[index]
                try:
                    arguments = json.loads("".join(bucket["arguments"]) or "{}")
                except json.JSONDecodeError:
                    arguments = {}  # 解析层不崩溃，错误由执行阶段结构化返回
                if not isinstance(arguments, dict):
                    arguments = {}  # 模型偶发返回数组/标量，参数必须是对象
                yield ToolCallEvent(
                    call=ToolCall(
                        id=bucket["id"], name=bucket["name"], arguments=arguments
                    )
                )
            yield StreamDone()
        except Exception as exc:  # SDK 异常统一转为 StreamError
            yield StreamError(error=map_exception(exc))
