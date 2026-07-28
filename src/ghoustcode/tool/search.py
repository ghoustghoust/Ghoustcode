"""查找与搜索工具：Glob / Grep（标准库实现，零新依赖）。

安全约束：
- pattern 不允许含 `..` 段；绝对模式拒绝（转 ToolError）。
- 遍历结果逐个 resolve + allowed.check，junction/symlink 越界条目剔除。
- 磁盘 IO 与正则执行放 asyncio.to_thread，避免冻结事件循环（ReDoS 由 Registry 超时兜底）。
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path, PurePath
from typing import Iterator

from ghoustcode.tool.base import (
    GLOB_MAX_RESULTS,
    GREP_MAX_RESULTS,
    Result,
    ToolContext,
    ToolError,
)

EXCLUDE_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
_MAX_FILE_BYTES = 1024 * 1024  # grep 跳过 >1MB 的文件


def _within_allowed(path: Path, ctx: ToolContext) -> bool:
    """resolve 后过 allowed 校验；越界（含 junction 逃逸）返回 False。"""
    try:
        ctx.allowed.check(path)
    except (ToolError, OSError):
        return False
    return True


def _is_link(path: Path) -> bool:
    """符号链接判定（junction 在 resolve+check 阶段兜底）。"""
    try:
        return os.path.islink(path) or path.is_symlink()
    except OSError:
        return True


def _walk_files(base: Path, ctx: ToolContext) -> Iterator[Path]:
    """递归遍历文本候选文件：跳过排除目录、符号链接、越界、>1MB 与二进制文件。"""
    for path in sorted(base.rglob("*")):
        if any(part in EXCLUDE_DIRS for part in path.parts):
            continue
        if _is_link(path):  # 链接目录/文件一律跳过，防逃逸
            continue
        if not _within_allowed(path, ctx):
            continue
        try:
            if not path.is_file():
                continue
            if path.stat().st_size > _MAX_FILE_BYTES:
                continue
            with path.open("rb") as fh:
                if b"\0" in fh.read(8192):
                    continue  # 二进制文件
        except OSError:
            continue
        yield path


def _base_path(args: dict, ctx: ToolContext) -> Path:
    """base 参数（可选，默认 workspace）经 allowed 校验。"""
    base = args.get("path") or str(ctx.workspace)
    resolved = ctx.allowed.check(Path(base))
    if not resolved.is_dir():
        raise ToolError(f"目录不存在：{resolved}")
    return resolved


def _glob_sync(pattern: str, base: Path, ctx: ToolContext) -> list[Path]:
    """同步执行 glob（在线程中调用），仅返回通过校验的普通文件。"""
    try:
        candidates = sorted(base.glob(pattern))
    except NotImplementedError as exc:
        raise ToolError(f"非法 glob 模式：{pattern}（仅支持相对模式）") from exc
    except (ValueError, re.error) as exc:
        raise ToolError(f"非法 glob 模式：{pattern}（{exc}）") from exc
    results: list[Path] = []
    for p in candidates:
        if any(part in EXCLUDE_DIRS for part in p.parts):
            continue
        if _is_link(p):
            continue
        try:
            if not p.is_file():  # 只返回文件，目录不算匹配结果
                continue
        except OSError:
            continue
        if not _within_allowed(p, ctx):
            continue
        results.append(p)
    return results


def _grep_sync(regex: re.Pattern, base: Path, ctx: ToolContext) -> list[str]:
    """同步执行 grep（在线程中调用）；病态正则由 Registry 超时兜底。"""
    hits: list[str] = []
    for path in _walk_files(base, ctx):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if regex.search(line):
                hits.append(f"{path.relative_to(base)}:{lineno}: {line}")
                if len(hits) >= GREP_MAX_RESULTS:
                    hits.append(f"... (已截断，仅显示前 {GREP_MAX_RESULTS} 条)")
                    return hits
    return hits


class GlobTool:
    name = "glob_files"
    display = "Glob"
    description = "按 glob 模式（如 **/*.py）在工作区匹配文件路径列表。"
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "glob 模式，如 **/*.py"},
            "path": {"type": "string", "description": "起始目录（可选，默认工作目录）"},
        },
        "required": ["pattern"],
    }

    def key_arg(self, args: dict) -> str:
        return str(args.get("pattern", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        pattern = args.get("pattern")
        if not pattern:
            raise ToolError("缺少必需参数：pattern")
        pattern = str(pattern)
        if ".." in PurePath(pattern).parts:
            raise ToolError(f"非法 glob 模式：{pattern}（不允许包含 .. 段）")
        base = _base_path(args, ctx)
        matches = await asyncio.to_thread(_glob_sync, pattern, base, ctx)
        if not matches:
            return Result("无匹配文件")
        total = len(matches)
        lines = [str(p) for p in matches[:GLOB_MAX_RESULTS]]
        if total > GLOB_MAX_RESULTS:
            lines.append(f"... (已截断，共 {total} 个)")
        return Result("\n".join(lines))


class GrepTool:
    name = "grep_content"
    display = "Grep"
    description = "在工作区文本文件中搜索正则匹配行，输出 文件:行号: 内容。"
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "正则表达式"},
            "path": {"type": "string", "description": "起始目录（可选，默认工作目录）"},
        },
        "required": ["pattern"],
    }

    def key_arg(self, args: dict) -> str:
        return str(args.get("pattern", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        pattern = args.get("pattern")
        if not pattern:
            raise ToolError("缺少必需参数：pattern")
        try:
            regex = re.compile(str(pattern))
        except re.error as exc:
            raise ToolError(f"非法正则表达式：{pattern}（{exc}）") from exc
        base = _base_path(args, ctx)
        hits = await asyncio.to_thread(_grep_sync, regex, base, ctx)
        if not hits:
            return Result("无匹配内容")
        return Result("\n".join(hits))
