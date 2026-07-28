"""文件工具：ReadFile / WriteFile / EditFile。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from ghoustcode.tool.base import (
    READ_MAX_BYTES,
    READ_MAX_LINES,
    Result,
    ToolContext,
    ToolError,
)

_PATH_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string", "description": "文件路径"}},
    "required": ["path"],
}


def _check_path(args: dict, ctx: ToolContext):
    path = args.get("path")
    if not path:
        raise ToolError("缺少必需参数：path")
    return ctx.allowed.check(path)


def _read_limited(path: Path) -> bytes:
    """流式限量读取：最多 READ_MAX_BYTES + 1 字节（+1 用于判定截断），不把整文件读入内存。"""
    with path.open("rb") as fh:
        return fh.read(READ_MAX_BYTES + 1)


class ReadFileTool:
    name = "read_file"
    display = "Read"
    description = "读取文本文件内容，输出带行号。超长内容按行数/字节数截断。"
    parameters = _PATH_SCHEMA

    def key_arg(self, args: dict) -> str:
        return str(args.get("path", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        path = _check_path(args, ctx)
        if not path.is_file():
            raise ToolError(f"文件不存在：{path}")
        try:
            raw = await asyncio.to_thread(_read_limited, path)
        except OSError as exc:
            raise ToolError(f"文件不可读：{path}（{exc}）") from exc
        byte_truncated = len(raw) > READ_MAX_BYTES
        if byte_truncated:
            raw = raw[:READ_MAX_BYTES]
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        line_truncated = len(lines) > READ_MAX_LINES
        if line_truncated:
            lines = lines[:READ_MAX_LINES]
        numbered = "\n".join(f"{i}\t{line}" for i, line in enumerate(lines, 1))
        notes: list[str] = []
        if line_truncated:
            notes.append(f"仅显示前 {READ_MAX_LINES} 行")
        if byte_truncated:
            notes.append(f"仅显示前 {READ_MAX_BYTES // 1024}KB")
        if notes:
            numbered += f"\n... (已截断：{' / '.join(notes)})"
        return Result(numbered)


class WriteFileTool:
    name = "write_file"
    display = "Write"
    description = "写入文本文件（覆盖已有内容），父目录不存在时自动创建。"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "content": {"type": "string", "description": "要写入的完整内容"},
        },
        "required": ["path", "content"],
    }

    def key_arg(self, args: dict) -> str:
        return str(args.get("path", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        path = _check_path(args, ctx)
        content = args.get("content")
        if content is None:
            raise ToolError("缺少必需参数：content")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(content), encoding="utf-8")
        size = path.stat().st_size
        return Result(f"已写入 {path}（{size} 字节）")


class EditFileTool:
    name = "edit_file"
    display = "Edit"
    description = "精确替换文件中的唯一文本片段（old 必须恰好匹配一处）。"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "old": {"type": "string", "description": "要被替换的原文（须唯一匹配）"},
            "new": {"type": "string", "description": "替换后的新文本"},
        },
        "required": ["path", "old", "new"],
    }

    def key_arg(self, args: dict) -> str:
        return str(args.get("path", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        path = _check_path(args, ctx)
        old = args.get("old")
        new = args.get("new")
        if old is None or new is None:
            raise ToolError("缺少必需参数：old/new")
        old, new = str(old), str(new)
        if not old:
            raise ToolError("old 不能为空串")
        if not path.is_file():
            raise ToolError(f"文件不存在：{path}")
        try:
            text = path.read_bytes().decode("utf-8")  # strict：非 UTF-8 拒绝编辑
        except UnicodeDecodeError as exc:
            raise ToolError("非 UTF-8 文件，暂不支持编辑") from exc
        except OSError as exc:
            raise ToolError(f"文件不可读：{path}（{exc}）") from exc
        count = text.count(old)
        if count == 0:
            raise ToolError("未找到匹配")
        if count > 1:
            raise ToolError(f"匹配到 {count} 处")
        # 字节写回：不做行尾转换（text 模式写会把 \n 转成 os.linesep）
        path.write_bytes(text.replace(old, new, 1).encode("utf-8"))
        return Result(f"已修改 {path}（替换 1 处）")
