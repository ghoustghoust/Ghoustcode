"""ChatService：会话生命周期管理（持久化/回滚/恢复），编排委托给 Agent。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from ghoustcode.agent.events import Event
from ghoustcode.llm.base import Provider, StreamDone, StreamError

from ghoustcode.conversation.conversation import Conversation
from ghoustcode.conversation.storage import (
    Session,
    SessionMeta,
    SessionStore,
    new_session_id,
    _now_iso,
)

if TYPE_CHECKING:  # 仅类型注解，避免 agent ↔ conversation 运行时循环导入
    from ghoustcode.agent.agent import Agent


class ChatService:
    def __init__(
        self,
        provider: Provider,
        store: SessionStore,
        agent: Agent,
        system: str,
        provider_name: str,
        model: str,
    ) -> None:
        self._provider = provider
        self._store = store
        self._agent = agent
        self._system = system
        self._provider_name = provider_name
        self._model = model
        self.conversation = Conversation()
        self._session = self._fresh_session()

    def _fresh_session(self) -> Session:
        now = _now_iso()
        return Session(
            meta=SessionMeta(id=new_session_id(), title="", created_at=now, updated_at=now),
            provider_name=self._provider_name,
            model=self._model,
            messages=[],
        )

    @property
    def session(self) -> Session:
        return self._session

    async def send(self, user_text: str) -> AsyncIterator[Event]:
        """发起一轮对话：透传 Agent 事件流，由 Agent 完成本轮全部历史变更。

        - StreamDone：整段会话落盘（assistant/工具回合已由 Agent 入历史）
        - StreamError：truncate(mark) 回滚本轮全部追加（含工具回合），不落盘
        """
        self.conversation.append("user", user_text)
        mark = len(self.conversation) - 1  # 指向 user 之前：回滚时含 user 一并撤出
        async for event in self._agent.run(self.conversation):
            if isinstance(event, StreamDone):
                self._session.messages = self.conversation.snapshot()
                self._store.save(self._session)
            elif isinstance(event, StreamError):
                self.conversation.truncate(mark)
            yield event

    def new_session(self) -> None:
        """结束当前会话，开启新会话（/clear）。"""
        self.conversation.clear()
        self._session = self._fresh_session()

    def list_sessions(self) -> list[SessionMeta]:
        """列出全部历史会话元信息（/sessions）。"""
        return self._store.list()

    def resume(self, session_id: str) -> Session:
        """恢复历史会话（/sessions 选定后），返回 Session 供 TUI 回显。"""
        session = self._store.load(session_id)
        self.conversation = Conversation.from_messages(session.messages)
        self._session = session
        return session
