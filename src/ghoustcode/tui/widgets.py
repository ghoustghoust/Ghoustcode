"""TUI 组件：Banner、StatusBar、ChatInput、ChatView。"""

from __future__ import annotations

from rich.markdown import Markdown
from rich.table import Table
from rich.text import Text
from textual import events
from textual.containers import VerticalScroll
from textual.message import Message as TextualMessage
from textual.widgets import Static, TextArea

from ghoustcode.prompt import BANNER, VERSION


class Banner(Static):
    """启动横幅：像素猫 + 应用名与版本 + 当前工作目录。"""

    def __init__(self, cwd: str) -> None:
        super().__init__(
            BANNER.format(version=VERSION, cwd=cwd), classes="banner", markup=False
        )


class StatusBar(Static):
    """底部状态栏：左侧活动 provider 名，右侧模型名。"""

    def __init__(self, provider_name: str, model: str) -> None:
        super().__init__("")
        self.update_status(provider_name, model)

    def update_status(self, provider_name: str, model: str) -> None:
        grid = Table.grid(expand=True)
        grid.add_column(justify="left")
        grid.add_column(justify="right")
        grid.add_row(f" {provider_name}", f"{model} ")
        self.update(grid)


class ChatInput(TextArea):
    """底部输入框：Enter 提交、Alt+Enter（或 Ctrl+J）换行。"""

    class Submitted(TextualMessage):
        """用户按 Enter 提交消息。"""

        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self) -> None:
        super().__init__(placeholder="Send a message...", show_line_numbers=False)
        self.border_title = "❯"

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            text = self.text.strip()
            if text:
                self.post_message(self.Submitted(text))
            return
        if event.key in ("alt+enter", "ctrl+j"):
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        await super()._on_key(event)


class ChatView(VerticalScroll):
    """对话区：消息块按时间顺序挂载；流式块结束后整段替换为 Markdown。"""

    def __init__(self) -> None:
        super().__init__()
        self._stream_widget: Static | None = None
        self._stream_parts: list[str] = []
        self._thinking_widget: Static | None = None
        self._thinking_parts: list[str] = []

    # ---------- 用户 / 系统消息 ----------

    async def add_user(self, text: str) -> None:
        await self.mount(Static(Text(f"❯ {text}", style="bold cyan"), classes="user-msg"))

    def add_info(self, text: str) -> None:
        # markup=False：外部文本（模型输出/文件内容/路径）可能含 [] 序列，防注入
        self.mount(Static(text, classes="info-msg", markup=False))
        self.scroll_end(animate=False)

    def add_error(self, kind: str, message: str) -> None:
        self.mount(Static(f"✗ [{kind}] {message}", classes="error-msg", markup=False))
        self.scroll_end(animate=False)

    # ---------- 助手流式消息 ----------

    async def start_assistant(self) -> None:
        """开始一轮助手回复：重置流式状态并挂载正文块。"""
        self._stream_parts = []
        self._thinking_parts = []
        self._thinking_widget = None
        self._stream_widget = Static("", classes="assistant-msg", markup=False)
        await self.mount(self._stream_widget)
        self.anchor()

    def append_thinking(self, delta: str) -> None:
        """思考增量：暗色弱化样式，挂载在正文块之前，不入正文。"""
        if self._thinking_widget is None:
            self._thinking_widget = Static("", classes="thinking-msg", markup=False)
            if self._stream_widget is not None:
                self.mount(self._thinking_widget, before=self._stream_widget)
            else:
                self.mount(self._thinking_widget)
        self._thinking_parts.append(delta)
        self._thinking_widget.update("".join(self._thinking_parts))
        self.scroll_end(animate=False)

    def append_stream_text(self, delta: str) -> None:
        """正文增量：流式期间以纯文本逐字追加。"""
        if self._stream_widget is None:
            return
        self._stream_parts.append(delta)
        self._stream_widget.update("".join(self._stream_parts))
        self.scroll_end(animate=False)

    def finalize_markdown(self, full_text: str) -> None:
        """本轮结束：正文块整段替换为 Markdown 渲染定型。"""
        if self._stream_widget is not None:
            self._stream_widget.update(Markdown(full_text))
            self._stream_widget = None
        self._thinking_widget = None
        self.scroll_end(animate=False)

    async def add_assistant_final(self, text: str) -> None:
        """直接挂载一条完整的助手消息（用于会话恢复回显）。"""
        await self.mount(Static(Markdown(text), classes="assistant-msg"))

    async def discard_stream(self) -> None:
        """丢弃本轮未完成的流式块（请求失败且无任何内容时调用）。"""
        if self._stream_widget is not None:
            await self._stream_widget.remove()
            self._stream_widget = None
        if self._thinking_widget is not None:
            await self._thinking_widget.remove()
            self._thinking_widget = None

    # ---------- 工具行 ----------

    async def ensure_stream_block(self) -> None:
        """_stream_widget 为 None 时自动挂新块（工具执行后续答文本的新块）。"""
        if self._stream_widget is None:
            self._stream_parts = []
            self._thinking_parts = []
            self._thinking_widget = None
            self._stream_widget = Static("", classes="assistant-msg", markup=False)
            await self.mount(self._stream_widget)
            self.anchor()

    async def drop_empty_stream(self) -> None:
        """工具行前清理：流式块无正文时移除空块（thinking 块保留）。"""
        if self._stream_widget is not None and not self._stream_parts:
            await self._stream_widget.remove()
            self._stream_widget = None

    async def add_tool_line(self, display: str, key_arg: str) -> None:
        """工具调用行：● Read(path)（cyan）。也用于恢复回显。"""
        await self.mount(
            Static(Text(f"● {display}({key_arg})", style="cyan"), classes="tool-line")
        )
        self.scroll_end(animate=False)

    async def add_tool_result_line(self, summary: str, is_error: bool = False) -> None:
        """工具结果摘要行：缩进 ⎿ + 摘要（截断 3 行），错误用红色。"""
        lines = summary.splitlines() or [""]
        shown = lines[:3]
        if len(lines) > 3:
            shown.append("…")
        classes = "tool-result tool-error" if is_error else "tool-result"
        await self.mount(
            Static("  ⎿ " + "\n    ".join(shown), classes=classes, markup=False)
        )
        self.scroll_end(animate=False)

    # ---------- 清空 ----------

    async def clear_all(self) -> None:
        self._stream_widget = None
        self._thinking_widget = None
        await self.remove_children()
