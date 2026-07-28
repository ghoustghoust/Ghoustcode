"""Agent：单轮闭环编排（无状态，不碰持久化）。

协议无关：只依赖 llm（Provider/事件）、tool（Registry）、conversation（Conversation）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from ghoustcode.agent.events import Event, ToolExecEnd, ToolExecStart, ToolSkipped
from ghoustcode.llm.base import (
    Provider,
    StreamDone,
    StreamError,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
)
from ghoustcode.tool.registry import Registry
from ghoustcode.tool.base import ToolContext

if TYPE_CHECKING:  # 仅类型注解，避免 agent ↔ conversation 运行时循环导入
    from ghoustcode.conversation.conversation import Conversation


class Agent:
    """单轮闭环编排：请求 → 收集工具调用 → 执行 → 结果回灌 → 续答 → 停。"""

    def __init__(
        self,
        provider: Provider,
        registry: Registry,
        system: str,
        ctx: ToolContext,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._system = system
        self._ctx = ctx

    async def run(self, conversation: Conversation) -> AsyncIterator[Event]:
        """编排一轮对话（不含 user 消息追加，由调用方完成）。

        一轮内的全部历史变更归 Agent 负责（调用方不碰消息内容）：
        1. provider.stream(history, system, tools=registry.definitions())
        2. 透传 TextDelta/ThinkingDelta 并累积本次请求的正文；
           收集 ToolCallEvent；StreamError 原样透传并终止
        3. StreamDone：assistant 消息入历史（正文为空且无工具调用时不写入空消息）
           —— 无工具调用：content=正文文本，结束（纯文本轮或最终答复轮）
           —— 有工具调用且本轮未用过工具：append_tool_call_turn(正文, calls)，转 4
           —— 有工具调用但本轮已用过：content=正文文本入历史，
              每个 ToolCallEvent 改判为 yield ToolSkipped（不执行不入历史），结束
        4. 逐个 yield ToolExecStart/ToolExecEnd（Registry 顺序执行）
           → append_tool_results(results) → 回到 1（请求#2 续答）
        """
        tool_used = False
        while True:
            text_parts: list[str] = []
            calls: list[ToolCall] = []
            stream = self._provider.stream(
                conversation.snapshot(),
                system=self._system,
                tools=self._registry.definitions(),
            )
            async for event in stream:
                if isinstance(event, TextDelta):
                    text_parts.append(event.text)
                    yield event
                elif isinstance(event, ThinkingDelta):
                    yield event  # thinking 仅透传展示，不入历史
                elif isinstance(event, ToolCallEvent):
                    calls.append(event.call)
                    yield event
                elif isinstance(event, StreamError):
                    yield event  # 终止性事件，原样透传（历史中断点保持现状）
                    return
                elif isinstance(event, StreamDone):
                    break

            text = "".join(text_parts)
            if not calls:
                if text:  # 空正文且无工具调用：不写入空 assistant 消息
                    conversation.append("assistant", text)
                yield StreamDone()
                return
            if tool_used:
                # 单轮边界：最终答复阶段又请求工具 → 跳过，不执行不入历史
                if text:  # 空正文不写空 assistant 消息（Anthropic 拒绝空 content）
                    conversation.append("assistant", text)
                for call in calls:
                    yield ToolSkipped(name=call.name)
                yield StreamDone()
                return

            conversation.append_tool_call_turn(text, calls)
            results: list[ToolResult] = []
            for call in calls:
                yield ToolExecStart(call=call)
                result = await self._registry.execute(call, self._ctx)
                yield ToolExecEnd(call=call, result=result)
                results.append(
                    ToolResult(
                        tool_call_id=call.id,
                        content=result.content,
                        is_error=result.is_error,
                    )
                )
            conversation.append_tool_results(results)
            tool_used = True