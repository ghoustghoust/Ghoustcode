"""ChatService：一轮问答的编排，是 TUI 与对话能力之间的唯一入口。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from ghoustcode.llm.base import (
    Provider,
    StreamDone,
    StreamError,
    StreamEvent,
    TextDelta,
)

from ghoustcode.conversation.conversation import Conversation
from ghoustcode.conversation.storage import (
    Session,
    SessionMeta,
    SessionStore,
    new_session_id,
    _now_iso,
)


class ChatService:
    def __init__(
        self,
        provider: Provider,
        store: SessionStore,
        system: str,
        provider_name: str,
        model: str,
    ) -> None:
        self._provider = provider
        self._store = store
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

    async def send(self, user_text: str) -> AsyncIterator[StreamEvent]:
        """发起一轮对话：透传 Provider 事件流，结束时维护历史并落盘。

        - StreamDone：assistant 正文入历史，整段会话落盘
        - StreamError：回滚历史中的该条 user 消息（展示由 TUI 保留），不落盘
        """
        self.conversation.append("user", user_text)
        collected: list[str] = []
        async for event in self._provider.stream(
            self.conversation.snapshot(), system=self._system
        ):
            if isinstance(event, TextDelta):
                collected.append(event.text)
            elif isinstance(event, StreamDone):
                self.conversation.append("assistant", "".join(collected))
                self._session.messages = self.conversation.snapshot()
                self._store.save(self._session)
            elif isinstance(event, StreamError):
                self.conversation.rollback_last_user()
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
