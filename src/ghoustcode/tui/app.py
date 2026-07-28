"""TUI 主应用：GhoustApp 与历史会话选择模态屏。"""

from __future__ import annotations

import os
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from ghoustcode.agent.events import ToolExecEnd, ToolExecStart, ToolSkipped
from ghoustcode.config import ProviderConfig
from ghoustcode.conversation import ChatService
from ghoustcode.conversation.storage import SessionMeta
from ghoustcode.llm.base import StreamDone, StreamError, TextDelta, ThinkingDelta
from ghoustcode.prompt import READY_LINE
from ghoustcode.tool import AllowedPaths, Registry
from ghoustcode.tui import commands
from ghoustcode.tui.timer import ElapsedTimer
from ghoustcode.tui.widgets import Banner, ChatInput, ChatView, StatusBar


class SessionsScreen(Screen[str | None]):
    """历史会话选择模态屏：方向键选择，Enter 确认，Esc 取消。"""

    BINDINGS = [Binding("escape", "cancel", "取消", show=False)]

    def __init__(self, metas: list[SessionMeta]) -> None:
        super().__init__()
        self._metas = metas

    def compose(self) -> ComposeResult:
        options = [
            Option(f"{meta.updated_at[:19]}  {meta.title}", id=meta.id)
            for meta in self._metas
        ]
        yield OptionList(*options, id="sessions-list")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.id))

    def action_cancel(self) -> None:
        self.dismiss(None)


class GhoustApp(App):
    """ghoustCode 全屏 TUI。"""

    CSS = """
    .banner { height: auto; color: cyan; padding: 1 2 0 2; }
    .ready-line { height: 1; color: $text-muted; padding: 0 2; }
    ChatView { height: 1fr; padding: 0 2; }
    .user-msg { margin-top: 1; }
    .assistant-msg { margin-bottom: 1; }
    .thinking-msg { color: $text-muted; text-style: italic; }
    .error-msg { color: $error; border: round $error; padding: 0 1; }
    .info-msg { color: $text-muted; }
    .tool-line { margin-top: 1; }
    .tool-result { color: $text-muted; }
    .tool-error { color: $error; }
    ElapsedTimer { height: 1; color: $text-muted; padding: 0 2; }
    ChatInput { height: 5; border: round $primary; }
    StatusBar { height: 1; background: $surface; color: $text-muted; }
    SessionsScreen { align: center middle; }
    #sessions-list { width: 72; height: 16; border: round $primary; background: $surface; }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit_app", "退出", show=False, priority=True),
    ]

    def __init__(
        self,
        chat_service: ChatService,
        provider_cfg: ProviderConfig,
        allowed: AllowedPaths,
        registry: Registry,
    ) -> None:
        super().__init__()
        self._service = chat_service
        self._provider_cfg = provider_cfg
        self._allowed = allowed
        self._tool_registry = registry  # 避免与 textual App 内部 _registry 冲突
        self._streaming = False

    def compose(self) -> ComposeResult:
        yield Banner(cwd=os.getcwd())
        yield Static(READY_LINE, classes="ready-line")
        yield ChatView()
        yield ElapsedTimer()
        yield ChatInput()
        yield StatusBar(self._provider_cfg.name, self._provider_cfg.model)

    def on_mount(self) -> None:
        self.query_one(ChatInput).focus()

    def action_quit_app(self) -> None:
        self.exit()

    # ---------- 提交分发 ----------

    async def on_chat_input_submitted(self, event: ChatInput.Submitted) -> None:
        if self._streaming:
            return
        self.query_one(ChatInput).text = ""
        text = event.text
        command = commands.parse(text)
        if command is not None:
            await self._handle_command(command)
            return
        await self._begin_round(text)

    # ---------- 一轮对话 ----------

    async def _begin_round(self, text: str) -> None:
        self._streaming = True
        chat_input = self.query_one(ChatInput)
        chat_input.disabled = True
        chat_view = self.query_one(ChatView)
        await chat_view.add_user(text)
        await chat_view.start_assistant()
        self.query_one(ElapsedTimer).start()
        self._consume_stream(text)

    @work(exclusive=True)
    async def _consume_stream(self, text: str) -> None:
        chat_view = self.query_one(ChatView)
        timer = self.query_one(ElapsedTimer)
        parts: list[str] = []
        try:
            async for event in self._service.send(text):
                if isinstance(event, TextDelta):
                    parts.append(event.text)
                    await chat_view.ensure_stream_block()
                    chat_view.append_stream_text(event.text)
                elif isinstance(event, ThinkingDelta):
                    chat_view.append_thinking(event.text)
                elif isinstance(event, ToolExecStart):
                    # 定型当前流式块（若有正文），再挂工具行
                    if parts:
                        chat_view.finalize_markdown("".join(parts))
                        parts = []
                    else:
                        await chat_view.drop_empty_stream()
                    display, key_arg = self._tool_display(event.call)
                    await chat_view.add_tool_line(display, key_arg)
                elif isinstance(event, ToolExecEnd):
                    await chat_view.add_tool_result_line(
                        event.result.content, event.result.is_error
                    )
                elif isinstance(event, ToolSkipped):
                    chat_view.add_info(f"已跳过工具调用 {event.name}（单轮上限）")
                elif isinstance(event, StreamDone):
                    timer.stop(finalize=True)
                    await chat_view.ensure_stream_block()
                    chat_view.finalize_markdown("".join(parts))
                elif isinstance(event, StreamError):
                    timer.reset()
                    if parts:
                        chat_view.finalize_markdown("".join(parts))
                    else:
                        await chat_view.discard_stream()
                    chat_view.add_error(event.error.kind.value, event.error.message)
        finally:
            self._streaming = False
            chat_input = self.query_one(ChatInput)
            chat_input.disabled = False
            chat_input.focus()

    def _tool_display(self, call) -> tuple[str, str]:
        """工具行的展示名与关键参数摘要；任何异常都回退为调用名。"""
        try:
            tool = self._tool_registry.get(call.name)
            return tool.display, tool.key_arg(call.arguments)
        except Exception:
            return call.name, ""

    # ---------- 斜杠命令 ----------

    async def _handle_command(self, command: tuple[str, str | None]) -> None:
        chat_view = self.query_one(ChatView)
        name, arg = command
        if name == "help":
            chat_view.add_info(commands.HELP_TEXT)
        elif name == "clear":
            self._service.new_session()
            await chat_view.clear_all()
            chat_view.add_info("已开启新会话")
        elif name == "sessions":
            metas = self._service.list_sessions()
            if not metas:
                chat_view.add_info("暂无历史会话")
            else:
                self.push_screen(SessionsScreen(metas), self._on_session_picked)
        elif name == "allow":
            await self._handle_allow(arg)
        elif name == "exit":
            self.exit()
        else:
            chat_view.add_info(commands.UNKNOWN_COMMAND_HINT)

    async def _handle_allow(self, arg: str | None) -> None:
        """/allow <路径>：将已存在的目录加入本会话可访问范围。"""
        chat_view = self.query_one(ChatView)
        if not arg:
            chat_view.add_info("用法：/allow <路径>（仅当次会话有效）")
            return
        path = Path(arg).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.exists():
            chat_view.add_info(f"路径不存在：{arg}")
            return
        self._allowed.add(path)
        chat_view.add_info(f"已允许访问：{path.resolve()}（本会话有效）")

    def _on_session_picked(self, session_id: str | None) -> None:
        if session_id:
            self._replay_session(session_id)

    @work(exclusive=True)
    async def _replay_session(self, session_id: str) -> None:
        chat_view = self.query_one(ChatView)
        try:
            session = self._service.resume(session_id)
        except Exception as exc:  # 会话文件损坏/不可读：提示而不崩溃
            chat_view.add_error("session", f"会话文件损坏或不可读：{exc}")
            return
        await chat_view.clear_all()
        for message in session.messages:
            if message.role == "user":
                await chat_view.add_user(message.content)
            elif message.role == "assistant":
                if message.content:
                    await chat_view.add_assistant_final(message.content)
                for call in message.tool_calls or []:
                    display, key_arg = self._tool_display(call)
                    await chat_view.add_tool_line(display, key_arg)
            elif message.role == "tool":
                await chat_view.add_tool_result_line(
                    message.content, bool(message.is_error)
                )
        chat_view.add_info(f"已恢复会话：{session.meta.title}")
