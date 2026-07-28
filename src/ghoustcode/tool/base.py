"""工具抽象：Tool/Result/ToolError/AllowedPaths/ToolContext 与限制常量。

tool 包不感知 LLM 协议（仅引用 llm 的协议无关类型）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# ---- 限制常量 ----
READ_MAX_LINES = 2000      # 读文件行数上限
READ_MAX_BYTES = 65536     # 读文件字节上限
OUTPUT_MAX_CHARS = 10000   # 命令 stdout/stderr、结果摘要截断
GLOB_MAX_RESULTS = 200     # glob 结果条数上限
GREP_MAX_RESULTS = 100     # grep 命中条数上限
CMD_TIMEOUT_S = 120        # 命令执行超时（秒）


@dataclass(frozen=True)
class Result:
    """工具执行结果（tool 包自有类型；agent 负责转为 llm.ToolResult）。"""

    content: str
    is_error: bool = False


class ToolError(Exception):
    """工具内部错误（路径越界、匹配数不对等），由 Registry 转为 Result(is_error=True)。"""


class AllowedPaths:
    """可访问路径集合（共享可变：config 初始化、/allow 追加、工具校验）。"""

    def __init__(self, roots: Iterable[Path]) -> None:
        self._roots: list[Path] = [Path(r).resolve() for r in roots]

    def add(self, path: Path) -> None:
        """运行时追加，当次会话生效。"""
        resolved = Path(path).resolve()
        if resolved not in self._roots:
            self._roots.append(resolved)

    def check(self, path: Path) -> Path:
        """解析为绝对路径并校验，越界抛 ToolError。

        相对路径基于首个 root（通常为启动工作目录）解析。
        """
        path = Path(path)
        base = self._roots[0] if self._roots else Path.cwd()
        resolved = (base / path).resolve() if not path.is_absolute() else path.resolve()
        for root in self._roots:
            if resolved == root or root in resolved.parents:
                return resolved
        raise ToolError(f"路径越出可访问范围：{path}")

    def roots(self) -> list[Path]:
        return list(self._roots)


@dataclass
class ToolContext:
    workspace: Path            # 启动工作目录（run_command 的 cwd、相对路径基准）
    allowed: AllowedPaths


class Tool(Protocol):
    name: str                  # API 名（snake_case，如 read_file）
    description: str           # 给模型看的用途说明
    parameters: dict           # JSON Schema
    display: str               # 展示名（如 Read，用于工具行 ● Read(path)）

    def key_arg(self, args: dict) -> str:
        """工具行关键参数摘要（如路径/命令）。"""
        ...

    async def execute(self, args: dict, ctx: ToolContext) -> Result: ...
