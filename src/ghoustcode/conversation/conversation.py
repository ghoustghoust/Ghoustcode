"""Conversation：会话内的内存消息历史。"""

from __future__ import annotations

from typing import Literal

from ghoustcode.llm.base import Message


class Conversation:
    """维护多轮对话历史（user/assistant 交替追加）。

    只保存最终正文；thinking 内容不入历史。
    """

    def __init__(self, messages: list[Message] | None = None) -> None:
        self._messages: list[Message] = list(messages) if messages else []

    @classmethod
    def from_messages(cls, messages: list[Message]) -> Conversation:
        return cls(messages)

    def append(self, role: Literal["user", "assistant"], content: str) -> None:
        self._messages.append(Message(role=role, content=content))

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
