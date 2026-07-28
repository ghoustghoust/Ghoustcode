"""LLM 协议层：协议无关的统一类型与 Provider 接口。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol, Union


@dataclass
class Message:
    """对话消息。content 仅保存最终正文；thinking 内容不入历史。"""

    role: Literal["user", "assistant"]
    content: str


class ErrorKind(Enum):
    AUTH = "auth"                # 鉴权失败
    RATE_LIMIT = "rate_limit"    # 限流
    NETWORK = "network"          # 网络中断/超时
    NOT_FOUND = "not_found"      # 模型不存在等 404
    API = "api"                  # 其他 API 错误
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProviderError:
    """用户可读的错误描述，保证不含 api_key。"""

    kind: ErrorKind
    message: str


@dataclass(frozen=True)
class TextDelta:
    """正文增量。"""

    text: str


@dataclass(frozen=True)
class ThinkingDelta:
    """思考增量（仅 anthropic 产生，仅用于展示，不入历史）。"""

    text: str


@dataclass(frozen=True)
class StreamDone:
    """本轮正常结束。"""


@dataclass(frozen=True)
class StreamError:
    """本轮失败（终止性事件）。"""

    error: ProviderError


StreamEvent = Union[TextDelta, ThinkingDelta, StreamDone, StreamError]


class Provider(Protocol):
    """协议无关的统一对话接口。

    实现方在内部捕获 SDK 异常并转换为 StreamError 产出，
    调用方只需用 async for 消费事件流，无需 try/except。
    """

    def stream(
        self, messages: list[Message], *, system: str
    ) -> AsyncIterator[StreamEvent]: ...
