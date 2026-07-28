"""Registry：工具注册中心，按名查找并执行，错误统一转为 Result(is_error=True)。"""

from __future__ import annotations

import asyncio

from ghoustcode.llm.base import ToolCall, ToolDefinition
from ghoustcode.tool.base import Result, Tool, ToolContext, ToolError

TOOL_TIMEOUT_S = 60  # 单工具执行超时（秒）；挂死/病态正则由它兜底


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        """按名取工具，未注册抛 ToolError。"""
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(f"未知工具：{name}") from None

    def names(self) -> list[str]:
        return list(self._tools)

    def definitions(self) -> list[ToolDefinition]:
        """导出协议无关工具定义，供 Provider 注入。"""
        return [
            ToolDefinition(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters,
            )
            for tool in self._tools.values()
        ]

    async def execute(self, call: ToolCall, ctx: ToolContext) -> Result:
        """按名查找 + 执行；任何失败都转为 Result(is_error=True)，不抛出。"""
        try:
            tool = self.get(call.name)
        except ToolError as exc:
            return Result(str(exc), is_error=True)
        try:
            return await asyncio.wait_for(
                tool.execute(call.arguments, ctx), TOOL_TIMEOUT_S
            )
        except TimeoutError:
            return Result(f"工具执行超时（{TOOL_TIMEOUT_S}s）", is_error=True)
        except ToolError as exc:
            return Result(str(exc), is_error=True)
        except Exception as exc:  # 未预期异常不崩溃，结构化回灌给模型
            return Result(f"{type(exc).__name__}: {exc}", is_error=True)
