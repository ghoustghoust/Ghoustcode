"""会话层测试：ChatService 编排（FakeProvider + 真 Agent）与失败回滚。"""

from pathlib import Path

from ghoustcode.agent import Agent, ToolExecEnd, ToolExecStart
from ghoustcode.conversation import ChatService, SessionStore
from ghoustcode.conversation.conversation import Conversation
from ghoustcode.llm.base import (
    ErrorKind,
    ProviderError,
    StreamDone,
    StreamError,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
)
from ghoustcode.tool import AllowedPaths, Registry, Result, ToolContext


class FakeProvider:
    """按预设事件序列组响应的 Provider：每次 stream 弹出一组。"""

    def __init__(self, rounds):
        self._rounds = [list(r) for r in rounds]
        self.requests: list[dict] = []

    def stream(self, messages, *, system, tools=None):
        self.requests.append(
            {"messages": list(messages), "system": system, "tools": tools}
        )
        events = self._rounds.pop(0)

        async def gen():
            for event in events:
                yield event

        return gen()

    def set_next(self, events):
        self._rounds.append(list(events))


class EchoTool:
    name = "echo"
    display = "Echo"
    description = "echo args"
    parameters = {"type": "object", "properties": {}}

    def key_arg(self, args: dict) -> str:
        return str(args)

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        return Result(f"echo:{args}")


def _service(tmp_path: Path, rounds) -> ChatService:
    registry = Registry()
    registry.register(EchoTool())
    provider = FakeProvider(rounds)
    ctx = ToolContext(workspace=tmp_path, allowed=AllowedPaths([tmp_path]))
    agent = Agent(provider, registry, "SYS", ctx)
    return ChatService(
        provider=provider,
        store=SessionStore(tmp_path / "sessions"),
        agent=agent,
        system="SYS",
        provider_name="fake",
        model="fake-model",
    )


async def test_send_appends_user_and_assistant_and_persists(tmp_path):
    service = _service(tmp_path, [[TextDelta("你"), TextDelta("好"), StreamDone()]])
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
    service = _service(tmp_path, [[TextDelta("42"), StreamDone()]])
    async for _ in service.send("记住数字 42"):
        pass
    service._provider.set_next([TextDelta("是 42"), StreamDone()])
    async for _ in service.send("数字是几？"):
        pass
    second_request = service._provider.requests[1]
    assert [(m.role, m.content) for m in second_request["messages"]] == [
        ("user", "记住数字 42"),
        ("assistant", "42"),
        ("user", "数字是几？"),
    ]


async def test_tool_round_persists_full_history(tmp_path):
    """含工具的一轮：落盘的 messages 含 assistant(tool_calls)/tool/assistant 回合。"""
    call = ToolCall(id="c1", name="echo", arguments={"a": 1})
    service = _service(tmp_path, [
        [TextDelta("先调用"), ToolCallEvent(call), StreamDone()],
        [TextDelta("总结"), StreamDone()],
    ])
    events = [event async for event in service.send("用工具")]
    assert any(isinstance(e, ToolExecStart) for e in events)
    assert any(isinstance(e, ToolExecEnd) for e in events)

    saved = SessionStore(tmp_path / "sessions").load(service.session.meta.id)
    assert [m.role for m in saved.messages] == [
        "user", "assistant", "tool", "assistant",
    ]
    assert saved.messages[1].tool_calls == [call]
    assert saved.messages[2].tool_call_id == "c1"
    assert saved.messages[3].content == "总结"


async def test_error_rolls_back_user_message(tmp_path):
    error = StreamError(ProviderError(ErrorKind.AUTH, "bad key"))
    service = _service(tmp_path, [[error]])
    events = [event async for event in service.send("你好")]
    assert events == [error]
    # 历史中 user 被回滚，不落盘
    assert len(service.conversation) == 0
    assert SessionStore(tmp_path / "sessions").list() == []


async def test_error_on_second_request_rolls_back_whole_turn(tmp_path):
    """工具回合完成后续答失败：truncate(mark) 撤出本轮全部追加，不落盘。

    Agent 只在最终答复时产出 StreamDone（一轮一次），故失败时无任何中间落盘，
    与 Spec1 错误回滚语义一致。
    """
    call = ToolCall(id="c1", name="echo", arguments={})
    error = StreamError(ProviderError(ErrorKind.NETWORK, "boom"))
    service = _service(tmp_path, [
        [TextDelta("先调用"), ToolCallEvent(call), StreamDone()],
        [error],
    ])
    events = [event async for event in service.send("用工具")]
    assert events[-1] == error
    # 内存历史全部撤出（含 user 与工具回合），不落盘
    assert len(service.conversation) == 0
    assert SessionStore(tmp_path / "sessions").list() == []


async def test_new_session_clears_conversation(tmp_path):
    service = _service(tmp_path, [[TextDelta("hi"), StreamDone()]])
    async for _ in service.send("你好"):
        pass
    old_id = service.session.meta.id
    service.new_session()
    assert len(service.conversation) == 0
    assert service.session.meta.id != old_id


async def test_resume_restores_conversation(tmp_path):
    service = _service(tmp_path, [[TextDelta("你好"), StreamDone()]])
    async for _ in service.send("打招呼"):
        pass
    session_id = service.session.meta.id

    resumed = service.new_session() or service.resume(session_id)
    assert [m.content for m in resumed.messages] == ["打招呼", "你好"]
    assert [m.content for m in service.conversation.snapshot()] == ["打招呼", "你好"]


def test_append_tool_results_marks_is_error_without_prefix():
    """工具错误结果以 is_error 字段入历史，content 保持原文（无 [错误] 前缀）。"""
    conversation = Conversation()
    conversation.append_tool_results([
        ToolResult(tool_call_id="c1", content="正常结果", is_error=False),
        ToolResult(tool_call_id="c2", content="路径越界", is_error=True),
    ])
    messages = conversation.snapshot()
    assert (messages[0].role, messages[0].content, messages[0].is_error) == (
        "tool", "正常结果", None,
    )
    assert (messages[1].role, messages[1].content, messages[1].is_error) == (
        "tool", "路径越界", True,
    )
