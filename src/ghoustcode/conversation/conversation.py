"""Conversation：会话内的内存消息历史。"""

from __future__ import annotations

from typing import Literal

from ghoustcode.llm.base import ROLE_TOOL, Message, ToolCall, ToolResult


class Conversation:
    """维护多轮对话历史（user/assistant/tool 按序追加）。

    只保存最终正文；thinking 内容不入历史。
    """

    def __init__(self, messages: list[Message] | None = None) -> None:
        self._messages: list[Message] = list(messages) if messages else []

    @classmethod
    def from_messages(cls, messages: list[Message]) -> Conversation:
        return cls(messages)

    def append(self, role: Literal["user", "assistant"], content: str) -> None:
        self._messages.append(Message(role=role, content=content))

    def append_tool_call_turn(self, text: str, calls: list[ToolCall]) -> None:
        """追加助手工具调用回合（正文 + 一组 ToolCall）。"""
        self._messages.append(
            Message(role="assistant", content=text, tool_calls=list(calls))
        )

    def append_tool_results(self, results: list[ToolResult]) -> None:
        """追加工具结果回合：每个结果一条 role=tool 消息，错误以 is_error 字段标记。"""
        for r in results:
            self._messages.append(
                Message(
                    role=ROLE_TOOL,
                    content=r.content,
                    tool_call_id=r.tool_call_id,
                    is_error=r.is_error or None,  # False 不落字段，保持旧格式形态
                )
            )

    def truncate(self, n: int) -> None:
        """截断到前 n 条（失败回滚本轮全部追加）。"""
        self._messages = self._messages[:n]

    def snapshot(self) -> list[Message]:
        """返回历史副本，供构造请求使用。"""
        return list(self._messages)

    def clear(self) -> None:
        self._messages.clear()

    def rollback_last_user(self) -> None:
        """回滚末尾的 user 消息（请求失败时调用，避免历史中出现连续 user）。"""
        if self._messages and self._messages[-1].role == "user":
            self._messages.pop()

    def __len__(self) -> int:
        return len(self._messages)
