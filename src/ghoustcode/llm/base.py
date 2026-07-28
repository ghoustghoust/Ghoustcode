"""LLM 协议层：协议无关的统一类型与 Provider 接口。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol, Union

ROLE_TOOL = "tool"


@dataclass(frozen=True)
class ToolCall:
    """一次完整的工具调用（流式组装完成后的形态）。"""

    id: str              # 协议分配的调用 id（Anthropic toolu_* / OpenAI call_*）
    name: str            # 工具名
    arguments: dict      # 解析后的参数对象（JSON 解析失败时为 {}）


@dataclass(frozen=True)
class ToolResult:
    """回灌给模型的工具执行结果（协议无关）。"""

    tool_call_id: str
    content: str         # 成功内容或错误描述
    is_error: bool = False


@dataclass(frozen=True)
class ToolDefinition:
    """协议无关的工具定义，适配器翻译为各 API 格式。"""

    name: str
    description: str
    parameters: dict     # JSON Schema object


@dataclass
class Message:
    """对话消息。content 仅保存最终正文；thinking 内容不入历史。

    消息形态（扁平模型 + tool 角色）：
    - 普通对话：Message(role, content)
    - 助手工具调用回合：Message(role="assistant", content=<正文>, tool_calls=[...])
    - 工具结果回合：每个结果一条 Message(role="tool", content=<结果>, tool_call_id=<id>)
    """

    role: Literal["user", "assistant", "tool"]
    content: str                            # role=tool 时为结果文本
    tool_calls: list[ToolCall] | None = None    # assistant 发起工具调用时携带
    tool_call_id: str | None = None             # role=tool 时对应的调用 id
    is_error: bool | None = None                # 仅 role=tool 用：结果是否为错误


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
class ToolCallEvent:
    """Provider 产出：流式组装完成一个工具调用。"""

    call: ToolCall


@dataclass(frozen=True)
class StreamDone:
    """本轮正常结束。"""


@dataclass(frozen=True)
class StreamError:
    """本轮失败（终止性事件）。"""

    error: ProviderError


StreamEvent = Union[TextDelta, ThinkingDelta, ToolCallEvent, StreamDone, StreamError]


class Provider(Protocol):
    """协议无关的统一对话接口。

    实现方在内部捕获 SDK 异常并转换为 StreamError 产出，
    调用方只需用 async for 消费事件流，无需 try/except。
    tools 非空时注入工具定义并解析流式工具调用。
    """

    def stream(
        self,
        messages: list[Message],
        *,
        system: str,
        tools: list[ToolDefinition] | None = None,
    ) -> AsyncIterator[StreamEvent]: ...
