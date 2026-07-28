"""命令执行工具：RunCommand（asyncio subprocess + 超时 kill）。"""

from __future__ import annotations

import asyncio
import locale
import subprocess
import sys

from ghoustcode.tool.base import (
    CMD_TIMEOUT_S,
    OUTPUT_MAX_CHARS,
    Result,
    ToolContext,
    ToolError,
)

_KILL_GRACE_S = 5  # kill 后等待进程回收的宽限


def _truncate(text: str) -> str:
    if len(text) > OUTPUT_MAX_CHARS:
        return text[:OUTPUT_MAX_CHARS] + "... (已截断)"
    return text


def _decode(data: bytes) -> str:
    """优先按系统区域编码解码（Windows cmd 输出多为 GBK），失败回退 UTF-8。"""
    encoding = locale.getpreferredencoding(False) or "utf-8"
    try:
        return data.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return data.decode("utf-8", errors="replace")


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """终止超时的命令进程。

    Windows 下 shell（cmd.exe）派生的孙进程持有管道句柄时，仅 kill shell
    会导致 proc.wait() 挂起，故用 taskkill /T 杀整棵进程树；POSIX 直接 kill。
    """
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
        )
    else:
        proc.kill()


class RunCommandTool:
    name = "run_command"
    display = "Bash"
    description = "在工作目录执行 shell 命令（Windows 走 cmd.exe，POSIX 走 /bin/sh），返回 stdout/stderr 与退出码。"
    parameters = {
        "type": "object",
        "properties": {"command": {"type": "string", "description": "要执行的命令"}},
        "required": ["command"],
    }

    def key_arg(self, args: dict) -> str:
        return str(args.get("command", ""))

    async def execute(self, args: dict, ctx: ToolContext) -> Result:
        command = args.get("command")
        if not command:
            raise ToolError("缺少必需参数：command")
        proc = await asyncio.create_subprocess_shell(
            str(command),
            cwd=ctx.workspace,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), CMD_TIMEOUT_S)
        except TimeoutError:
            _kill_process_tree(proc)
            try:  # 尽力回收，避免僵尸进程；回收失败不阻塞结果返回
                await asyncio.wait_for(asyncio.shield(proc.wait()), _KILL_GRACE_S)
            except Exception:
                pass
            return Result(f"命令超时（{CMD_TIMEOUT_S}s）已终止", is_error=True)
        parts: list[str] = []
        out = _decode(stdout).strip()
        err = _decode(stderr).strip()
        if out:
            parts.append(_truncate(out))
        if err:
            parts.append(f"[stderr]\n{_truncate(err)}")
        parts.append(f"exit code: {proc.returncode}")
        return Result("\n".join(parts), is_error=proc.returncode != 0)
