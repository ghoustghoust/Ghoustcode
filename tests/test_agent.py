"""Agent 编排测试：单轮闭环、ToolSkipped 边界、事件序列（FakeProvider + 真 Registry）。"""

from pathlib import Path

from ghoustcode.agent import Agent, ToolExecEnd, ToolExecStart, ToolSkipped
from ghoustcode.conversation.conversation import Conversation
from ghoustcode.llm.base import (
    ErrorKind,
    ProviderError,
    StreamDone,
    StreamError,
    TextDelta,
    ToolCall,
    ToolCallEvent,
)
from ghoustcode.tool import AllowedPaths, Registry, Result, ToolContext


class FakeProvider:
    """按预设事件序列组响应：每次 stream 弹出一组，记录每次请求。"""

    def __init__(self, rounds: list[list]):
        self._rounds = list(rounds)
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


class EchoTool:
    """把参数原样返回的假工具。"""

    name = "echo"
    display = "Echo"
    description = "echo args"
    parameters = {"type": "object", "properties": {}}

    def key_arg(self, args: dict) -> str:
        return str(args)

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        return Result(f"echo:{args}")


def _agent(tmp_path: Path, provider: FakeProvider, registry: Registry | None = None) -> Agent:
    if registry is None:
        registry = Registry()
        registry.register(EchoTool())
    ctx = ToolContext(workspace=tmp_path, allowed=AllowedPaths([tmp_path]))
    return Agent(provider, registry, "SYS", ctx)


def _conversation() -> Conversation:
    conversation = Conversation()
    conversation.append("user", "请处理")
    return conversation


async def _run(agent: Agent, conversation: Conversation) -> list:
    return [event async for event in agent.run(conversation)]


# ---------- 纯文本轮 ----------

async def test_plain_text_round(tmp_path):
    provider = FakeProvider([[TextDelta("你"), TextDelta("好"), StreamDone()]])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    assert events == [TextDelta("你"), TextDelta("好"), StreamDone()]
    history = conversation.snapshot()
    assert [(m.role, m.content) for m in history] == [("user", "请处理"), ("assistant", "你好")]
    # 请求携带 tools 定义
    assert [t.name for t in provider.requests[0]["tools"]] == ["echo"]


# ---------- 单轮闭环 ----------

async def test_tool_round_closed_loop(tmp_path):
    call1 = ToolCall(id="c1", name="echo", arguments={"a": 1})
    call2 = ToolCall(id="c2", name="echo", arguments={"b": 2})
    provider = FakeProvider([
        [TextDelta("先看一下"), ToolCallEvent(call1), ToolCallEvent(call2), StreamDone()],
        [TextDelta("总结"), StreamDone()],
    ])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    # 事件序列：文本 → 两个 ToolCallEvent → 两次执行 → 续答文本 → StreamDone（一轮一次）
    assert events == [
        TextDelta("先看一下"),
        ToolCallEvent(call1),
        ToolCallEvent(call2),
        ToolExecStart(call1),
        ToolExecEnd(call1, Result("echo:{'a': 1}")),
        ToolExecStart(call2),
        ToolExecEnd(call2, Result("echo:{'b': 2}")),
        TextDelta("总结"),
        StreamDone(),
    ]
    # 历史：user + assistant(tool_calls) + 2×role=tool + 最终 assistant
    history = conversation.snapshot()
    assert [m.role for m in history] == ["user", "assistant", "tool", "tool", "assistant"]
    assert history[1].tool_calls == [call1, call2]
    assert history[1].content == "先看一下"
    assert [(m.tool_call_id, m.content) for m in history[2:4]] == [
        ("c1", "echo:{'a': 1}"),
        ("c2", "echo:{'b': 2}"),
    ]
    assert history[4].content == "总结"
    # 请求#2 的 messages 含工具结果
    second = provider.requests[1]["messages"]
    assert [m.role for m in second] == ["user", "assistant", "tool", "tool"]


# ---------- ToolSkipped 单轮边界 ----------

async def test_second_round_tool_call_skipped(tmp_path):
    call1 = ToolCall(id="c1", name="echo", arguments={"a": 1})
    call2 = ToolCall(id="c2", name="echo", arguments={"b": 2})
    provider = FakeProvider([
        [ToolCallEvent(call1), StreamDone()],
        [TextDelta("还想再调"), ToolCallEvent(call2), StreamDone()],
    ])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    # 第二轮的 ToolCallEvent 改判 ToolSkipped（收集不执行），最终文本入历史
    assert ToolSkipped(name="echo") in events
    assert sum(isinstance(e, ToolExecStart) for e in events) == 1
    assert events[-1] == StreamDone()
    history = conversation.snapshot()
    assert [m.role for m in history] == ["user", "assistant", "tool", "assistant"]
    assert history[-1].content == "还想再调"
    assert history[-1].tool_calls is None  # 被跳过的调用不入历史


# ---------- 工具失败仍续答 ----------

async def test_tool_failure_still_continues(tmp_path):
    provider = FakeProvider([
        [ToolCallEvent(ToolCall(id="c1", name="no_such", arguments={})), StreamDone()],
        [TextDelta("工具失败，改用回答"), StreamDone()],
    ])
    agent = _agent(tmp_path, provider)  # 注册表只有 echo，no_such 未知
    conversation = _conversation()
    events = await _run(agent, conversation)

    end = next(e for e in events if isinstance(e, ToolExecEnd))
    assert end.result.is_error
    assert "未知工具" in end.result.content
    assert events[-1] == StreamDone()
    history = conversation.snapshot()
    assert history[2].role == "tool"
    assert history[2].is_error is True  # 错误以 is_error 字段标记，不再加 [错误] 前缀
    assert "未知工具" in history[2].content
    assert history[3].content == "工具失败，改用回答"


# ---------- StreamError ----------

async def test_stream_error_passthrough(tmp_path):
    error = StreamError(ProviderError(ErrorKind.NETWORK, "boom"))
    provider = FakeProvider([[TextDelta("半截"), error]])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    assert events == [TextDelta("半截"), error]
    # 历史中断点：半截正文不入历史，仅保留 user
    assert [(m.role, m.content) for m in conversation.snapshot()] == [("user", "请处理")]


async def test_stream_error_on_second_request_keeps_tool_turns(tmp_path):
    error = StreamError(ProviderError(ErrorKind.API, "boom"))
    provider = FakeProvider([
        [ToolCallEvent(ToolCall(id="c1", name="echo", arguments={})), StreamDone()],
        [error],
    ])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    assert events[-1] == error
    # 工具回合已入历史（回滚由调用方 ChatService 负责）
    assert [m.role for m in conversation.snapshot()] == ["user", "assistant", "tool"]


# ---------- 空 assistant 消息 ----------

async def test_empty_assistant_text_not_appended(tmp_path):
    """StreamDone 时正文为空且无工具调用：不写入空 assistant 消息。"""
    provider = FakeProvider([[StreamDone()]])
    agent = _agent(tmp_path, provider)
    conversation = _conversation()
    events = await _run(agent, conversation)

    assert events == [StreamDone()]
    assert [(m.role, m.content) for m in conversation.snapshot()] == [("user", "请处理")]
