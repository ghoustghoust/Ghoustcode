"""斜杠命令：解析与帮助文本。"""

from __future__ import annotations

COMMANDS = ("help", "clear", "sessions", "allow", "exit")

HELP_TEXT = """可用命令：
  /help         显示本帮助
  /clear        结束当前会话，开启新会话
  /sessions     浏览并恢复历史会话
  /allow <路径> 将目录加入本会话可访问范围（仅当次会话有效）
  /exit         退出 ghoustCode（也可按 Ctrl+C）"""

UNKNOWN_COMMAND_HINT = "未知命令，输入 /help 查看可用命令"


def parse(text: str) -> tuple[str, str | None] | None:
    """输入以 / 开头时返回 (命令名, 参数)，否则返回 None。

    无参数的命令 arg 为 None；/allow <path> 返回 ("allow", path)。
    """
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    parts = stripped[1:].split(maxsplit=1)
    if not parts:
        return ("", None)
    name = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else None
    return (name, arg or None)
