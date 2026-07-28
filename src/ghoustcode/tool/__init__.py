"""工具层：抽象、内置工具与注册中心导出。"""

from ghoustcode.tool.base import (
    CMD_TIMEOUT_S,
    GLOB_MAX_RESULTS,
    GREP_MAX_RESULTS,
    OUTPUT_MAX_CHARS,
    READ_MAX_BYTES,
    READ_MAX_LINES,
    AllowedPaths,
    Result,
    Tool,
    ToolContext,
    ToolError,
)
from ghoustcode.tool.registry import Registry

__all__ = [
    "AllowedPaths",
    "CMD_TIMEOUT_S",
    "GLOB_MAX_RESULTS",
    "GREP_MAX_RESULTS",
    "OUTPUT_MAX_CHARS",
    "READ_MAX_BYTES",
    "READ_MAX_LINES",
    "Registry",
    "Result",
    "Tool",
    "ToolContext",
    "ToolError",
    "new_default_registry",
]


def new_default_registry() -> Registry:
    """注册全部六个内置工具并返回。"""
    from ghoustcode.tool.files import EditFileTool, ReadFileTool, WriteFileTool
    from ghoustcode.tool.search import GlobTool, GrepTool
    from ghoustcode.tool.shell import RunCommandTool

    registry = Registry()
    registry.register(ReadFileTool())
    registry.register(WriteFileTool())
    registry.register(EditFileTool())
    registry.register(RunCommandTool())
    registry.register(GlobTool())
    registry.register(GrepTool())
    return registry
