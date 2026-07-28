"""斜杠命令：解析与帮助文本。"""

from __future__ import annotations

COMMANDS = ("help", "clear", "sessions", "exit")

HELP_TEXT = """可用命令：
  /help      显示本帮助
  /clear     结束当前会话，开启新会话
  /sessions  浏览并恢复历史会话
  /exit      退出 ghoustCode（也可按 Ctrl+C）"""

UNKNOWN_COMMAND_HINT = "未知命令，输入 /help 查看可用命令"


def parse(text: str) -> str | None:
    """输入以 / 开头时返回命令名（小写），否则返回 None。"""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    parts = stripped[1:].split(maxsplit=1)
    return parts[0].lower() if parts else ""
