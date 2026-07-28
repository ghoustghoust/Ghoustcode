"""LLM 层测试：事件映射、异常映射、请求构造（mock 两个 SDK，不发真实请求）。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx
import openai
import pytest

from ghoustcode.config import ProviderConfig
from ghoustcode.llm import make_provider
from ghoustcode.llm.anthropic import AnthropicProvider
from ghoustcode.llm.base import (
    ErrorKind,
    Message,
    StreamDone,
    StreamError,
    TextDelta,
    ThinkingDelta,
)
from ghoustcode.llm.openai import OpenAIProvider

SECRET = "sk-secret-12345"
MSGS = [Message(role="user", content="你好")]


def _anthropic_cfg(thinking: bool = False) -> ProviderConfig:
    return ProviderConfig(
        name="c", protocol="anthropic", model="claude-test", api_key=SECRET,
        thinking=thinking,
    )


def _openai_cfg() -> ProviderConfig:
    return ProviderConfig(name="g", protocol="openai", model="gpt-test", api_key=SECRET)


async def _agen(items):
    for item in items:
        yield item


def _text_delta(text: str):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="text_delta", text=text),
    )


def _thinking_delta(text: str):
    return SimpleNamespace(
        type="content_block_delta",
        delta=SimpleNamespace(type="thinking_delta", thinking=text),
    )


def _chunk(content: str | None):
    delta = SimpleNamespace(content=content, tool_calls=None)
    if content is None:
        return SimpleNamespace(choices=[])
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _patch_create(provider, *, events=None, side_effect=None):
    """替换 provider 内部 client 的 messages/chat.completions.create。"""
    create = AsyncMock(return_value=_agen(events or []), side_effect=side_effect)
    if isinstance(provider, AnthropicProvider):
        provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    else:
        provider._client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
    return create


async def _collect(provider, system="SYS"):
    return [event async for event in provider.stream(MSGS, system=system)]


# ---------- Anthropic 事件映射 ----------

async def test_anthropic_text_stream_maps_events():
    provider = AnthropicProvider(_anthropic_cfg())
    _patch_create(provider, events=[_text_delta("你好"), _text_delta("世界"),
                                    SimpleNamespace(type="message_stop")])
    events = await _collect(provider)
    assert events == [TextDelta("你好"), TextDelta("世界"), StreamDone()]


async def test_anthropic_thinking_stream_separates_thinking_and_text():
    provider = AnthropicProvider(_anthropic_cfg(thinking=True))
    create = _patch_create(provider, events=[
        _thinking_delta("让我想想"), _text_delta("答案"),
        SimpleNamespace(type="message_stop"),
    ])
    events = await _collect(provider)
    assert events == [ThinkingDelta("让我想想"), TextDelta("答案"), StreamDone()]
    # thinking=True 时请求带扩展思考参数
    kwargs = create.call_args.kwargs
    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 4096}
    assert kwargs["max_tokens"] > 4096


async def test_anthropic_no_thinking_param_when_disabled():
    provider = AnthropicProvider(_anthropic_cfg(thinking=False))
    create = _patch_create(provider, events=[SimpleNamespace(type="message_stop")])
    await _collect(provider)
    assert "thinking" not in create.call_args.kwargs


async def test_anthropic_request_contains_system_and_history():
    provider = AnthropicProvider(_anthropic_cfg())
    create = _patch_create(provider, events=[SimpleNamespace(type="message_stop")])
    await _collect(provider, system="内置提示词")
    kwargs = create.call_args.kwargs
    assert kwargs["system"] == "内置提示词"
    assert kwargs["messages"] == [{"role": "user", "content": "你好"}]


# ---------- OpenAI 事件映射 ----------

async def test_openai_stream_maps_events_and_skips_empty():
    provider = OpenAIProvider(_openai_cfg())
    _patch_create(provider, events=[_chunk("你"), _chunk(None), _chunk("好")])
    events = await _collect(provider)
    assert events == [TextDelta("你"), TextDelta("好"), StreamDone()]


async def test_openai_request_prepends_system_message():
    provider = OpenAIProvider(_openai_cfg())
    create = _patch_create(provider, events=[])
    await _collect(provider, system="内置提示词")
    messages = create.call_args.kwargs["messages"]
    assert messages[0] == {"role": "system", "content": "内置提示词"}
    assert messages[1] == {"role": "user", "content": "你好"}


# ---------- 异常映射 ----------

def _http(status: int) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://api.example.com"))


@pytest.mark.parametrize(
    "exc_factory, kind",
    [
        (lambda: anthropic.AuthenticationError(message="invalid key", response=_http(401), body=None), ErrorKind.AUTH),
        (lambda: anthropic.RateLimitError(message="slow down", response=_http(429), body=None), ErrorKind.RATE_LIMIT),
        (lambda: anthropic.NotFoundError(message="no model", response=_http(404), body=None), ErrorKind.NOT_FOUND),
        (lambda: anthropic.APIConnectionError(request=httpx.Request("POST", "https://x.com")), ErrorKind.NETWORK),
        (lambda: RuntimeError("boom"), ErrorKind.UNKNOWN),
    ],
)
async def test_anthropic_exception_mapping(exc_factory, kind):
    provider = AnthropicProvider(_anthropic_cfg())
    _patch_create(provider, side_effect=exc_factory())
    events = await _collect(provider)
    assert len(events) == 1 and isinstance(events[0], StreamError)
    assert events[0].error.kind == kind
    assert SECRET not in events[0].error.message


@pytest.mark.parametrize(
    "exc_factory, kind",
    [
        (lambda: openai.AuthenticationError(message="invalid key", response=_http(401), body=None), ErrorKind.AUTH),
        (lambda: openai.RateLimitError(message="slow down", response=_http(429), body=None), ErrorKind.RATE_LIMIT),
        (lambda: openai.NotFoundError(message="no model", response=_http(404), body=None), ErrorKind.NOT_FOUND),
        (lambda: openai.APIConnectionError(request=httpx.Request("POST", "https://x.com")), ErrorKind.NETWORK),
    ],
)
async def test_openai_exception_mapping(exc_factory, kind):
    provider = OpenAIProvider(_openai_cfg())
    _patch_create(provider, side_effect=exc_factory())
    events = await _collect(provider)
    assert len(events) == 1 and isinstance(events[0], StreamError)
    assert events[0].error.kind == kind
    assert SECRET not in events[0].error.message


# ---------- 工厂 ----------

def test_make_provider_dispatch():
    assert isinstance(make_provider(_anthropic_cfg()), AnthropicProvider)
    assert isinstance(make_provider(_openai_cfg()), OpenAIProvider)
