"""双协议工具流程测试：tools 注入、流式工具调用解析、消息翻译（mock SDK）。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from ghoustcode.config import ProviderConfig
from ghoustcode.llm.anthropic import AnthropicProvider
from ghoustcode.llm.base import (
    Message,
    StreamDone,
    TextDelta,
    ToolCall,
    ToolCallEvent,
)
from ghoustcode.llm.openai import OpenAIProvider
from ghoustcode.tool import new_default_registry

SECRET = "sk-secret-12345"
TOOLS = new_default_registry().definitions()


def _anthropic_cfg() -> ProviderConfig:
    return ProviderConfig(
        name="c", protocol="anthropic", model="claude-test", api_key=SECRET
    )


def _openai_cfg() -> ProviderConfig:
    return ProviderConfig(name="g", protocol="openai", model="gpt-test", api_key=SECRET)


async def _agen(items):
    for item in items:
        yield item


def _patch_create(provider, *, events=None):
    create = AsyncMock(return_value=_agen(events or []))
    if isinstance(provider, AnthropicProvider):
        provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    else:
        provider._client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
    return create


# ---------- Anthropic mock 事件 ----------

def _text_delta(text: str):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="text_delta", text=text),
    )


def _tool_use_start(call_id: str, name: str):
    return SimpleNamespace(
        type="content_block_start",
        content_block=SimpleNamespace(type="tool_use", id=call_id, name=name),
    )


def _input_json_delta(partial: str):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="input_json_delta", partial_json=partial),
    )


def _block_stop():
    return SimpleNamespace(type="content_block_stop")


def _message_stop():
    return SimpleNamespace(type="message_stop")


# ---------- OpenAI mock 事件 ----------

def _tc_chunk(index: int, call_id=None, name=None, arguments=None):
    function = SimpleNamespace(name=name, arguments=arguments)
    tool_call = SimpleNamespace(index=index, id=call_id, function=function)
    delta = SimpleNamespace(content=None, tool_calls=[tool_call])
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


# ---------- Anthropic：tools 注入 ----------

async def test_anthropic_request_injects_tools():
    provider = AnthropicProvider(_anthropic_cfg())
    create = _patch_create(provider, events=[_message_stop()])
    events = [
        e
        async for e in provider.stream(
            [Message(role="user", content="你好")], system="SYS", tools=TOOLS
        )
    ]
    assert events == [StreamDone()]
    api_tools = create.call_args.kwargs["tools"]
    assert len(api_tools) == 6
    first = api_tools[0]
    assert set(first) == {"name", "description", "input_schema"}
    assert first["name"] == "read_file"
    assert first["input_schema"]["type"] == "object"


async def test_anthropic_no_tools_param_when_absent():
    provider = AnthropicProvider(_anthropic_cfg())
    create = _patch_create(provider, events=[_message_stop()])
    async for _ in provider.stream([Message(role="user", content="你好")], system="SYS"):
        pass
    assert "tools" not in create.call_args.kwargs


# ---------- Anthropic：流式 tool_use 解析 ----------

async def test_anthropic_tool_use_stream_assembles_tool_call():
    provider = AnthropicProvider(_anthropic_cfg())
    _patch_create(provider, events=[
        _text_delta("先读文件"),
        _tool_use_start("toolu_1", "read_file"),
        _input_json_delta('{"pa'),
        _input_json_delta('th": "a.txt"}'),
        _block_stop(),
        _message_stop(),
    ])
    events = [
        e
        async for e in provider.stream(
            [Message(role="user", content="读文件")], system="SYS", tools=TOOLS
        )
    ]
    assert events == [
        TextDelta("先读文件"),
        ToolCallEvent(ToolCall(id="toolu_1", name="read_file",
                               arguments={"path": "a.txt"})),
        StreamDone(),
    ]


async def test_anthropic_tool_use_bad_json_yields_empty_arguments():
    provider = AnthropicProvider(_anthropic_cfg())
    _patch_create(provider, events=[
        _tool_use_start("toolu_1", "read_file"),
        _input_json_delta("{broken"),
        _block_stop(),
        _message_stop(),
    ])
    events = [
        e async for e in provider.stream(
            [Message(role="user", content="x")], system="SYS", tools=TOOLS
        )
    ]
    assert events[0] == ToolCallEvent(
        ToolCall(id="toolu_1", name="read_file", arguments={})
    )
    assert events[-1] == StreamDone()


# ---------- Anthropic：消息翻译 ----------

async def test_anthropic_message_translation_tool_turns():
    provider = AnthropicProvider(_anthropic_cfg())
    create = _patch_create(provider, events=[_message_stop()])
    messages = [
        Message(role="user", content="读两个文件"),
        Message(
            role="assistant",
            content="好的",
            tool_calls=[
                ToolCall(id="toolu_1", name="read_file", arguments={"path": "a"}),
                ToolCall(id="toolu_2", name="read_file", arguments={"path": "b"}),
            ],
        ),
        Message(role="tool", content="内容A", tool_call_id="toolu_1"),
        Message(role="tool", content="越界", tool_call_id="toolu_2", is_error=True),
        Message(role="user", content="继续"),
    ]
    async for _ in provider.stream(messages, system="SYS", tools=TOOLS):
        pass
    api_messages = create.call_args.kwargs["messages"]
    assert api_messages[0] == {"role": "user", "content": "读两个文件"}
    # assistant 工具调用回合 → text + tool_use blocks
    assert api_messages[1]["role"] == "assistant"
    assert api_messages[1]["content"] == [
        {"type": "text", "text": "好的"},
        {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a"}},
        {"type": "tool_use", "id": "toolu_2", "name": "read_file", "input": {"path": "b"}},
    ]
    # 连续 role=tool 合并为一条 user 消息（tool_result blocks）
    assert api_messages[2] == {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1",
             "content": "内容A", "is_error": False},
            {"type": "tool_result", "tool_use_id": "toolu_2",
             "content": "越界", "is_error": True},
        ],
    }
    assert api_messages[3] == {"role": "user", "content": "继续"}


async def test_anthropic_tool_use_non_dict_arguments_yields_empty():
    """模型偶发把 arguments 生成成数组/标量：降级为 {} 不崩溃。"""
    provider = AnthropicProvider(_anthropic_cfg())
    _patch_create(provider, events=[
        _tool_use_start("toolu_1", "read_file"),
        _input_json_delta('["not", "an", "object"]'),
        _block_stop(),
        _message_stop(),
    ])
    events = [
        e async for e in provider.stream(
            [Message(role="user", content="x")], system="SYS", tools=TOOLS
        )
    ]
    assert events[0] == ToolCallEvent(
        ToolCall(id="toolu_1", name="read_file", arguments={})
    )
    assert events[-1] == StreamDone()


# ---------- Anthropic：thinking 与 tools 互斥 ----------

def _thinking_cfg() -> ProviderConfig:
    return ProviderConfig(
        name="c", protocol="anthropic", model="claude-test", api_key=SECRET,
        thinking=True,
    )


async def test_anthropic_thinking_injected_without_tools():
    provider = AnthropicProvider(_thinking_cfg())
    create = _patch_create(provider, events=[_message_stop()])
    async for _ in provider.stream([Message(role="user", content="你好")], system="SYS"):
        pass
    assert create.call_args.kwargs["thinking"]["type"] == "enabled"


async def test_anthropic_thinking_skipped_when_tools_present():
    """注入工具定义时关闭 thinking（Anthropic 要求回传 thinking blocks，本章不做持久化）。"""
    provider = AnthropicProvider(_thinking_cfg())
    create = _patch_create(provider, events=[_message_stop()])
    async for _ in provider.stream(
        [Message(role="user", content="你好")], system="SYS", tools=TOOLS
    ):
        pass
    assert "thinking" not in create.call_args.kwargs
    assert "tools" in create.call_args.kwargs


# ---------- OpenAI：tools 注入 ----------

async def test_openai_request_injects_tools():
    provider = OpenAIProvider(_openai_cfg())
    create = _patch_create(provider, events=[])
    async for _ in provider.stream(
        [Message(role="user", content="你好")], system="SYS", tools=TOOLS
    ):
        pass
    api_tools = create.call_args.kwargs["tools"]
    assert len(api_tools) == 6
    first = api_tools[0]
    assert first["type"] == "function"
    assert first["function"]["name"] == "read_file"
    assert first["function"]["parameters"]["type"] == "object"


# ---------- OpenAI：流式 tool_calls 聚合 ----------

async def test_openai_tool_calls_shards_aggregate():
    """id/name 首碎片首次赋值（重复碎片不累加），arguments 碎片累加。"""
    provider = OpenAIProvider(_openai_cfg())
    _patch_create(provider, events=[
        _tc_chunk(0, call_id="call_1", name="read_file", arguments='{"pa'),
        _tc_chunk(1, call_id="call_2", name="glob_files", arguments='{"pat'),
        # 后续碎片重复携带 id/name（部分网关的行为）：不得串名
        _tc_chunk(0, call_id="call_1", name="read_file", arguments='th": "a.txt"}'),
        _tc_chunk(1, arguments='tern": "**/*.py"}'),
    ])
    events = [
        e async for e in provider.stream(
            [Message(role="user", content="x")], system="SYS", tools=TOOLS
        )
    ]
    assert events == [
        ToolCallEvent(ToolCall(id="call_1", name="read_file",
                               arguments={"path": "a.txt"})),
        ToolCallEvent(ToolCall(id="call_2", name="glob_files",
                               arguments={"pattern": "**/*.py"})),
        StreamDone(),
    ]


async def test_openai_tool_calls_bad_json_yields_empty_arguments():
    provider = OpenAIProvider(_openai_cfg())
    _patch_create(provider, events=[
        _tc_chunk(0, call_id="call_1", name="read_file", arguments="{broken"),
    ])
    events = [
        e async for e in provider.stream(
            [Message(role="user", content="x")], system="SYS", tools=TOOLS
        )
    ]
    assert events[0] == ToolCallEvent(
        ToolCall(id="call_1", name="read_file", arguments={})
    )
    assert events[-1] == StreamDone()


async def test_openai_tool_calls_non_dict_arguments_yields_empty():
    """arguments 拼出合法 JSON 但不是对象：降级为 {} 不崩溃。"""
    provider = OpenAIProvider(_openai_cfg())
    _patch_create(provider, events=[
        _tc_chunk(0, call_id="call_1", name="read_file", arguments='[1, 2]'),
    ])
    events = [
        e async for e in provider.stream(
            [Message(role="user", content="x")], system="SYS", tools=TOOLS
        )
    ]
    assert events[0] == ToolCallEvent(
        ToolCall(id="call_1", name="read_file", arguments={})
    )
    assert events[-1] == StreamDone()


# ---------- OpenAI：消息翻译 ----------

async def test_openai_message_translation_tool_turns():
    provider = OpenAIProvider(_openai_cfg())
    create = _patch_create(provider, events=[])
    messages = [
        Message(role="user", content="读文件"),
        Message(
            role="assistant",
            content="好的",
            tool_calls=[ToolCall(id="call_1", name="read_file", arguments={"path": "a"})],
        ),
        Message(role="tool", content="内容A", tool_call_id="call_1"),
    ]
    async for _ in provider.stream(messages, system="SYS", tools=TOOLS):
        pass
    api_messages = create.call_args.kwargs["messages"]
    assert api_messages[0] == {"role": "system", "content": "SYS"}
    assert api_messages[1] == {"role": "user", "content": "读文件"}
    assert api_messages[2] == {
        "role": "assistant",
        "content": "好的",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "read_file",
                    "arguments": json.dumps({"path": "a"}, ensure_ascii=False),
                },
            }
        ],
    }
    assert api_messages[3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": "内容A",
    }
