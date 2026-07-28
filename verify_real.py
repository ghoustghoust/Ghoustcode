"""Spec2 验收用真实链路验证：真实 provider 跑「读文件并总结」与「两步工具任务」。

用法：.venv/Scripts/python verify_real.py
输出关键事件序列，人工核对 AC7/AC8/AC9。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from ghoustcode.agent import Agent
from ghoustcode.agent.events import ToolExecEnd, ToolExecStart, ToolSkipped
from ghoustcode.config import load_config, resolve_provider
from ghoustcode.conversation.conversation import Conversation
from ghoustcode.llm import make_provider
from ghoustcode.llm.base import StreamDone, StreamError, TextDelta, ThinkingDelta, ToolCallEvent
from ghoustcode.prompt import SYSTEM_PROMPT
from ghoustcode.tool import new_default_registry
from ghoustcode.tool.base import AllowedPaths, ToolContext


async def run_turn(agent: Agent, conv: Conversation, user_text: str) -> None:
    conv.append("user", user_text)
    print(f"\n❯ {user_text}")
    async for event in agent.run(conv):
        if isinstance(event, ThinkingDelta):
            pass
        elif isinstance(event, TextDelta):
            print(event.text, end="", flush=True)
        elif isinstance(event, ToolCallEvent):
            print(f"\n[tool_call] {event.call.name} {event.call.arguments}")
        elif isinstance(event, ToolExecStart):
            print(f"[exec] {event.call.name} ...")
        elif isinstance(event, ToolExecEnd):
            head = event.result.content[:120].replace("\n", "\\n")
            print(f"[result] is_error={event.result.is_error} {head}")
        elif isinstance(event, ToolSkipped):
            print(f"[skipped] {event.name}（单轮上限）")
        elif isinstance(event, StreamDone):
            print("\n[done]")
        elif isinstance(event, StreamError):
            print(f"\n[error] {event.error.kind.value}: {event.error.message}")


async def main() -> None:
    cfg = load_config(Path("config.yaml"))
    provider_cfg = resolve_provider(cfg, None)
    provider = make_provider(provider_cfg)
    allowed = AllowedPaths([Path.cwd()])
    ctx = ToolContext(workspace=Path.cwd(), allowed=allowed)
    registry = new_default_registry()
    agent = Agent(provider, registry, SYSTEM_PROMPT, ctx)

    # 场景 A（AC7/AC8）：单工具闭环
    conv = Conversation()
    await run_turn(agent, conv, "用工具读一下 README.md 的前几行，然后用一句话总结这个项目")
    print("历史角色序列:", [m.role for m in conv.snapshot()])

    # 场景 B（AC9）：需要连续两步工具的任务，观察单轮边界
    conv2 = Conversation()
    Path("_verify_a.txt").write_text("第一步文件", encoding="utf-8")
    await run_turn(
        agent,
        conv2,
        "先读 _verify_a.txt，再把它的内容写入 _verify_b.txt。注意：这需要两个工具按顺序完成。",
    )
    print("历史角色序列:", [m.role for m in conv2.snapshot()])
    print("_verify_b.txt 存在:", Path("_verify_b.txt").exists())
    Path("_verify_a.txt").unlink(missing_ok=True)
    Path("_verify_b.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
