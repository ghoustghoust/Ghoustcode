"""Agent 产出给上层的统一事件（含透传的 StreamEvent 与工具执行事件）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from ghoustcode.llm.base import StreamEvent, ToolCall
from ghoustcode.tool.base import Result


@dataclass(frozen=True)
class ToolExecStart:
    """开始执行一次工具调用。"""

    call: ToolCall


@dataclass(frozen=True)
class ToolExecEnd:
    """一次工具调用执行完成（is_error 时 content 为错误描述）。"""

    call: ToolCall
    result: Result


@dataclass(frozen=True)
class ToolSkipped:
    """最终答复阶段模型又请求工具，按单轮边界跳过。"""

    name: str


Event = Union[StreamEvent, ToolExecStart, ToolExecEnd, ToolSkipped]
