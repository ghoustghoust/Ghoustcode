"""T18/T23 联调冒烟：无头模式端到端验证全部关键行为链（含工具闭环）。"""

import asyncio
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from textual.widgets import OptionList

from ghoustcode.agent import Agent
from ghoustcode.config import ProviderConfig
from ghoustcode.conversation import ChatService, SessionStore
from ghoustcode.llm.base import (
    ErrorKind,
    ProviderError,
    StreamDone,
    StreamError,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallEvent,
)
from ghoustcode.tool import AllowedPaths, ToolContext, new_default_registry
from ghoustcode.tui.app import GhoustApp, SessionsScreen
from ghoustcode.tui.timer import ElapsedTimer
from ghoustcode.tui.widgets import ChatInput, ChatView

PASS = []


def ok(name: str) -> None:
    PASS.append(name)
    print(f"  ✓ {name}")


class ScriptedProvider:
    """按脚本逐轮产出事件的假 Provider。"""

    def __init__(self, rounds: list[list]):
        self._rounds = list(rounds)

    def stream(self, messages, *, system, tools=None):
        events = self._rounds.pop(0)

        async def gen():
            for event in events:
                yield event

        return gen()


class SlowProvider:
    """慢速流式（验证 streaming 状态与计时）。"""

    def stream(self, messages, *, system, tools=None):
        async def gen():
            yield TextDelta("慢")
            await asyncio.sleep(1.2)
            yield TextDelta("速")
            yield StreamDone()

        return gen()


def make_app(provider, tmp: str, workspace: Path | None = None) -> GhoustApp:
    workspace = workspace or Path(tmp)
    allowed = AllowedPaths([workspace])
    ctx = ToolContext(workspace=workspace, allowed=allowed)
    registry = new_default_registry()
    agent = Agent(provider, registry, "SYS", ctx)
    service = ChatService(
        provider=provider,
        store=SessionStore(Path(tmp) / "sessions"),
        agent=agent,
        system="SYS",
        provider_name="fake",
        model="fake-model",
    )
    cfg = ProviderConfig(name="fake", protocol="anthropic", model="fake-model", api_key="sk-secret-xyz")
    app = GhoustApp(service, cfg, allowed, registry)
    app._test_service = service  # 便于断言
    return app


async def submit(app, pilot, text: str) -> None:
    app.query_one(ChatInput).post_message(ChatInput.Submitted(text))
    for _ in range(50):
        await pilot.pause(0.1)
        if not app._streaming:
            return
    raise AssertionError(f"streaming 未结束: {text}")


# ---------- 1. thinking 分流展示与 Markdown 定型 ----------

async def scenario_thinking():
    print("[1] thinking 分流展示 + Markdown 定型")
    provider = ScriptedProvider([[
        ThinkingDelta("让我思考一下"),
        TextDelta("## 答案\n\n"),
        TextDelta("- 要点一\n- 要点二"),
        StreamDone(),
    ]])
    app = make_app(provider, tempfile.mkdtemp())
    async with app.run_test() as pilot:
        await pilot.pause()
        await submit(app, pilot, "问题一")
        chat_view = app.query_one(ChatView)
        classes = [child.classes for child in chat_view.children]
        assert any("thinking-msg" in c for c in classes), f"缺 thinking 块: {classes}"
        assert any("assistant-msg" in c for c in classes), f"缺正文块: {classes}"
        ok("thinking 块与正文块分离展示")
        history = app._test_service.conversation.snapshot()
        assert [m.role for m in history] == ["user", "assistant"]
        assert "让我思考" not in history[1].content, "thinking 混入历史正文"
        assert "要点一" in history[1].content
        ok("thinking 不入历史，正文完整")
        timer = app.query_one(ElapsedTimer)
        assert "Done in" in str(timer.render()), f"计时未定型: {timer.render()!r}"
        ok("计时定型显示总耗时")


# ---------- 2. 错误链路：展示、回滚、可继续 ----------

async def scenario_error():
    print("[2] 错误反馈 + 历史回滚 + 会话可继续")
    provider = ScriptedProvider([
        [StreamError(ProviderError(ErrorKind.AUTH, "AuthenticationError: invalid api key"))],
        [TextDelta("恢复成功"), StreamDone()],
    ])
    app = make_app(provider, tempfile.mkdtemp())
    async with app.run_test() as pilot:
        await pilot.pause()
        await submit(app, pilot, "会失败的请求")
        chat_view = app.query_one(ChatView)
        classes = [child.classes for child in chat_view.children]
        assert any("error-msg" in c for c in classes), f"缺错误块: {classes}"
        assert not any("assistant-msg" in c for c in classes), "空流式块未清理"
        ok("错误以可区分样式展示，空流式块已清理")
        assert len(app._test_service.conversation) == 0, "user 消息未回滚"
        ok("历史中 user 消息已回滚")
        # 会话继续
        await submit(app, pilot, "再试一次")
        history = app._test_service.conversation.snapshot()
        assert [m.content for m in history] == ["再试一次", "恢复成功"]
        ok("错误后可直接继续对话")
        # 密钥不泄漏到错误块文本
        error_text = "".join(
            str(child.render()) for child in chat_view.children if "error-msg" in child.classes
        )
        assert "sk-secret-xyz" not in error_text
        ok("错误展示不含 api_key")


# ---------- 3. 会话恢复 ----------

async def scenario_resume():
    print("[3] /sessions 恢复历史会话")
    provider = ScriptedProvider([
        [TextDelta("答案是 42"), StreamDone()],
    ])
    app = make_app(provider, tempfile.mkdtemp())
    async with app.run_test() as pilot:
        await pilot.pause()
        await submit(app, pilot, "记住数字 42")
        service = app._test_service
        session_id = service.session.meta.id
        # 新开一个会话，再恢复旧的
        service.new_session()
        await app.query_one(ChatView).clear_all()
        assert len(service.conversation) == 0
        service.resume(session_id)
        chat_view = app.query_one(ChatView)
        for message in service.conversation.snapshot():
            if message.role == "user":
                await chat_view.add_user(message.content)
            else:
                await chat_view.add_assistant_final(message.content)
        await pilot.pause(0.2)
        contents = [
            getattr(getattr(child, "_Static__content", child.render()), "markup",
                    str(child.render()))
            for child in chat_view.children
        ]
        assert any("记住数字 42" in c for c in contents), f"回显缺 user 消息: {contents}"
        assert any("答案是 42" in c for c in contents), "回显缺 assistant 消息"
        assert [m.content for m in service.conversation.snapshot()] == ["记住数字 42", "答案是 42"]
        ok("恢复后历史回显且上下文延续")


# ---------- 4. 斜杠命令 ----------

async def scenario_commands():
    print("[4] 斜杠命令")
    provider = ScriptedProvider([[TextDelta("hi"), StreamDone()]])
    app = make_app(provider, tempfile.mkdtemp())
    async with app.run_test() as pilot:
        await pilot.pause()
        chat_view = app.query_one(ChatView)
        await submit(app, pilot, "/help")
        assert any("sessions" in str(c.render()) for c in chat_view.children if "info-msg" in c.classes)
        ok("/help 显示命令说明")
        await submit(app, pilot, "/blah")
        assert any("未知命令" in str(c.render()) for c in chat_view.children if "info-msg" in c.classes)
        ok("未知命令有提示")
        # 命令不发给模型
        assert len(app._test_service.conversation) == 0
        ok("斜杠命令不进入对话历史")


# ---------- 5. streaming 状态与计时跳动 ----------

async def scenario_streaming_state():
    print("[5] streaming 状态禁用提交 + 计时跳动")
    app = make_app(SlowProvider(), tempfile.mkdtemp())
    async with app.run_test() as pilot:
        await pilot.pause()
        chat_input = app.query_one(ChatInput)
        chat_input.post_message(ChatInput.Submitted("慢请求"))
        await pilot.pause(0.3)
        assert app._streaming and chat_input.disabled, "streaming 状态未生效"
        ok("streaming 期间输入框禁用")
        timer_text = str(app.query_one(ElapsedTimer).render())
        assert "Imagining" in timer_text, f"计时未显示: {timer_text!r}"
        ok("等待期显示 Imagining… 计时")
        # streaming 期间提交被忽略
        chat_input.post_message(ChatInput.Submitted("不应生效"))
        await pilot.pause(0.2)
        assert app._test_service.conversation.__len__() <= 2, "streaming 期间产生了新提交"
        for _ in range(50):
            await pilot.pause(0.1)
            if not app._streaming:
                break
        assert not chat_input.disabled
        ok("本轮结束后输入框恢复")


# ---------- 6. 工具闭环：read_file → 回灌 → 最终答复（走通 ChatService 链路） ----------

async def scenario_tool_round():
    print("[6] 工具闭环（read_file → 回灌 → 最终答复）")
    tmp = tempfile.mkdtemp()
    workspace = Path(tmp)
    target = workspace / "notes.txt"
    target.write_text("hello ghoust", encoding="utf-8")
    call = ToolCall(id="c1", name="read_file", arguments={"path": str(target)})
    provider = ScriptedProvider([
        [TextDelta("先读文件"), ToolCallEvent(call), StreamDone()],
        [TextDelta("文件内容是 hello ghoust"), StreamDone()],
    ])
    app = make_app(provider, tmp, workspace)
    async with app.run_test() as pilot:
        await pilot.pause()
        await submit(app, pilot, "读 notes.txt 并总结")
        chat_view = app.query_one(ChatView)
        classes = [child.classes for child in chat_view.children]
        assert any("tool-line" in c for c in classes), f"缺工具行: {classes}"
        assert any("tool-result" in c for c in classes), f"缺结果行: {classes}"
        # 多块渲染：前置文本块 + 工具行 + 续答文本块
        assert sum("assistant-msg" in c for c in classes) == 2, f"块数不对: {classes}"
        ok("工具行 + ⎿结果行 + 双文本块渲染")
        tool_text = "".join(
            str(child.render()) for child in chat_view.children if "tool-line" in child.classes
        )
        assert "Read(" in tool_text and "notes.txt" in tool_text
        ok("工具行展示 display 与 key_arg")
        result_text = "".join(
            str(child.render()) for child in chat_view.children if "tool-result" in child.classes
        )
        assert "hello ghoust" in result_text
        ok("结果行含真实 read_file 内容")
        history = app._test_service.conversation.snapshot()
        assert [m.role for m in history] == ["user", "assistant", "tool", "assistant"]
        assert history[1].tool_calls == [call]
        assert history[2].tool_call_id == "c1" and "hello ghoust" in history[2].content
        assert history[3].content == "文件内容是 hello ghoust"
        ok("历史含工具回合，结果已回灌")
        # 请求#2 携带工具结果（回灌进上下文）
        all_text = "".join(str(child.render()) for child in chat_view.children)
        assert "sk-secret-xyz" not in all_text
        ok("工具链路渲染不含 api_key")


# ---------- 7. /allow 命令 ----------

async def scenario_allow():
    print("[7] /allow 命令")
    tmp = tempfile.mkdtemp()
    extra = Path(tmp) / "extra"
    extra.mkdir()
    provider = ScriptedProvider([[TextDelta("hi"), StreamDone()]])
    app = make_app(provider, tmp)
    async with app.run_test() as pilot:
        await pilot.pause()
        chat_view = app.query_one(ChatView)
        await submit(app, pilot, "/allow")
        assert any("用法" in str(c.render()) for c in chat_view.children if "info-msg" in c.classes)
        ok("/allow 无参数提示用法")
        await submit(app, pilot, f"/allow {extra}")
        assert any("已允许访问" in str(c.render()) for c in chat_view.children if "info-msg" in c.classes)
        assert extra.resolve() in app._allowed.roots()
        ok("/allow 已存在目录加入可访问范围")
        await submit(app, pilot, "/allow /nonexistent-xyz-123")
        assert any("路径不存在" in str(c.render()) for c in chat_view.children if "info-msg" in c.classes)
        ok("/allow 不存在路径给出错误提示")
        assert len(app._test_service.conversation) == 0
        ok("/allow 不进入对话历史")


# ---------- 8. markup 注入防护 ----------

async def scenario_markup_injection():
    print("[8] markup 注入防护（外部文本含 [/oops 不崩溃、原样显示）")
    tmp = tempfile.mkdtemp()
    workspace = Path(tmp)
    target = workspace / "notes.txt"
    target.write_text("hello [/oops not markup", encoding="utf-8")
    call = ToolCall(id="c1", name="read_file", arguments={"path": str(target)})
    provider = ScriptedProvider([
        [ToolCallEvent(call), StreamDone()],
        [TextDelta("读完 [/oops 结尾"), StreamDone()],
    ])
    app = make_app(provider, tmp, workspace)
    async with app.run_test() as pilot:
        await pilot.pause()
        await submit(app, pilot, "读取文件")
        chat_view = app.query_one(ChatView)
        result_text = "".join(
            str(child.render()) for child in chat_view.children if "tool-result" in child.classes
        )
        assert "[/oops" in result_text, f"结果行丢了原文: {result_text!r}"
        ok("工具结果含 markup 片段安全渲染")
        chat_view.add_info("信息 [/oops 注入")
        chat_view.add_error("test", "错误 [/oops 注入")
        await pilot.pause(0.2)
        ok("add_info/add_error 含 markup 片段不抛异常")


async def main():
    await scenario_thinking()
    await scenario_error()
    await scenario_resume()
    await scenario_commands()
    await scenario_streaming_state()
    await scenario_tool_round()
    await scenario_allow()
    await scenario_markup_injection()
    print(f"\nSMOKE PASS ({len(PASS)} 项)")


asyncio.run(main())
