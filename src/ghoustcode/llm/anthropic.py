"""Anthropic 适配器：封装 AsyncAnthropic，输出统一 StreamEvent。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import anthropic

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
    ThinkingDelta,
    ToolCall,
    ToolCallEvent,
    ToolDefinition,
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


def _to_api_content(message: Message) -> str | list[dict]:
    """单条消息 → API content（assistant 工具调用回合展开为 content blocks）。"""
    if message.role == "assistant" and message.tool_calls:
        blocks: list[dict] = []
        if message.content:
            blocks.append({"type": "text", "text": message.content})
        blocks.extend(
            {
                "type": "tool_use",
                "id": call.id,
                "name": call.name,
                "input": call.arguments,
            }
            for call in message.tool_calls
        )
        return blocks
    return message.content


def _to_api_messages(messages: list[Message]) -> list[dict]:
    """历史 → API messages：连续 role=tool 合并为一条 user 消息（tool_result blocks）。"""
    api_messages: list[dict] = []
    tool_results: list[dict] = []

    def flush_tool_results() -> None:
        if tool_results:
            api_messages.append({"role": "user", "content": list(tool_results)})
            tool_results.clear()

    for message in messages:
        if message.role == ROLE_TOOL:
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.content,
                    "is_error": bool(message.is_error),
                }
            )
            continue
        flush_tool_results()
        api_messages.append(
            {"role": message.role, "content": _to_api_content(message)}
        )
    flush_tool_results()
    return api_messages


class AnthropicProvider:
    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._client = anthropic.AsyncAnthropic(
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
        kwargs: dict = {
            "model": self._config.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": _to_api_messages(messages),
            "stream": True,
        }
        if tools:
            kwargs["tools"] = [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.parameters,
                }
                for tool in tools
            ]
        # 注入工具定义时关闭 thinking：Anthropic 要求后续请求原样回传 thinking
        # blocks，而本章不做 thinking 持久化，回传会 400。
        if self._config.thinking and not tools:
            kwargs["thinking"] = {
                "type": "enabled",
                "budget_tokens": THINKING_BUDGET_TOKENS,
            }
        try:
            raw = await self._client.messages.create(**kwargs)
            tool_use: dict | None = None      # 当前组装中的 tool_use 块
            partial_json: list[str] = []
            async for event in raw:
                if event.type == "content_block_start":
                    block = event.content_block
                    if block.type == "tool_use":
                        tool_use = {"id": block.id, "name": block.name}
                        partial_json = []
                elif event.type == "content_block_delta":
                    delta = event.delta
                    if delta.type == "text_delta":
                        yield TextDelta(text=delta.text)
                    elif delta.type == "thinking_delta":
                        yield ThinkingDelta(text=delta.thinking)
                    elif delta.type == "input_json_delta" and tool_use is not None:
                        partial_json.append(delta.partial_json)
                elif event.type == "content_block_stop":
                    if tool_use is not None:
                        try:
                            arguments = json.loads("".join(partial_json) or "{}")
                        except json.JSONDecodeError:
                            arguments = {}  # 解析层不崩溃，错误由执行阶段结构化返回
                        if not isinstance(arguments, dict):
                            arguments = {}  # 模型偶发返回数组/标量，参数必须是对象
                        yield ToolCallEvent(
                            call=ToolCall(
                                id=tool_use["id"],
                                name=tool_use["name"],
                                arguments=arguments,
                            )
                        )
                        tool_use = None
                        partial_json = []
                elif event.type == "message_stop":
                    yield StreamDone()
        except Exception as exc:  # SDK 异常统一转为 StreamError
            yield StreamError(error=map_exception(exc))
