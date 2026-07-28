"""会话层测试：ChatService 编排（假 Provider）与失败回滚。"""

from pathlib import Path

from ghoustcode.conversation import ChatService, SessionStore
from ghoustcode.llm.base import (
    ErrorKind,
    ProviderError,
    StreamDone,
    StreamError,
    TextDelta,
)


class FakeProvider:
    """按预设事件序列响应的 Provider。"""

    def __init__(self, events):
        self._events = events
        self.requests: list[dict] = []

    def stream(self, messages, *, system):
        self.requests.append({"messages": list(messages), "system": system})

        async def gen():
            for event in self._events:
                yield event

        return gen()


def _service(tmp_path: Path, events) -> ChatService:
    return ChatService(
        provider=FakeProvider(events),
        store=SessionStore(tmp_path / "sessions"),
        system="SYS",
        provider_name="fake",
        model="fake-model",
    )


async def test_send_appends_user_and_assistant_and_persists(tmp_path):
    service = _service(tmp_path, [TextDelta("你"), TextDelta("好"), StreamDone()])
    events = [event async for event in service.send("打招呼")]
    assert events == [TextDelta("你"), TextDelta("好"), StreamDone()]

    history = service.conversation.snapshot()
    assert [(m.role, m.content) for m in history] == [
        ("user", "打招呼"),
        ("assistant", "你好"),
    ]
    # 请求携带 system 与当时历史（仅 user 消息）
    request = service._provider.requests[0]
    assert request["system"] == "SYS"
    assert [m.role for m in request["messages"]] == ["user"]
    # 已落盘
    saved = SessionStore(tmp_path / "sessions").load(service.session.meta.id)
    assert len(saved.messages) == 2
    assert saved.provider_name == "fake"


async def test_multi_turn_request_carries_full_history(tmp_path):
    service = _service(tmp_path, [TextDelta("42"), StreamDone()])
    async for _ in service.send("记住数字 42"):
        pass
    service._provider._events = [TextDelta("是 42"), StreamDone()]
    async for _ in service.send("数字是几？"):
        pass
    second_request = service._provider.requests[1]
    assert [(m.role, m.content) for m in second_request["messages"]] == [
        ("user", "记住数字 42"),
        ("assistant", "42"),
        ("user", "数字是几？"),
    ]


async def test_error_rolls_back_user_message(tmp_path):
    error = StreamError(ProviderError(ErrorKind.AUTH, "bad key"))
    service = _service(tmp_path, [error])
    events = [event async for event in service.send("你好")]
    assert events == [error]
    # 历史中 user 被回滚，不落盘
    assert len(service.conversation) == 0
    assert SessionStore(tmp_path / "sessions").list() == []


async def test_new_session_clears_conversation(tmp_path):
    service = _service(tmp_path, [TextDelta("hi"), StreamDone()])
    async for _ in service.send("你好"):
        pass
    old_id = service.session.meta.id
    service.new_session()
    assert len(service.conversation) == 0
    assert service.session.meta.id != old_id


async def test_resume_restores_conversation(tmp_path):
    service = _service(tmp_path, [TextDelta("你好"), StreamDone()])
    async for _ in service.send("打招呼"):
        pass
    session_id = service.session.meta.id

    resumed = service.new_session() or service.resume(session_id)
    assert [m.content for m in resumed.messages] == ["打招呼", "你好"]
    assert [m.content for m in service.conversation.snapshot()] == ["打招呼", "你好"]
