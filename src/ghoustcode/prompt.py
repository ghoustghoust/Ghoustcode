"""ghoustCode 内置资源：系统提示词、启动横幅、就绪提示。"""

from ghoustcode import __version__

APP_NAME = "ghoustCode"
VERSION = __version__

SYSTEM_PROMPT = (
    "你是 ghoustCode，一个运行在终端里的 AI 编码助手。"
    "当前阶段你专注于对话：清晰、准确地回答用户的问题，"
    "回答可以使用 Markdown 格式（代码块、列表、强调等）。"
    "保持回答简洁直接，使用与用户相同的语言。"
)

# 像素猫启动横幅
BANNER = r"""
  /\_/\
 ( o.o )   ghoustCode v{version}
  > ^ <    {cwd}
""".strip("\n")

READY_LINE = "Ready. Type your message, /help for commands."
