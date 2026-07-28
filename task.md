# ghoustCode 最小对话闭环 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `pyproject.toml` | 项目元数据、依赖、命令入口 |
| 新建 | `config.yaml` | providers 占位示例配置 |
| 新建 | `src/ghoustcode/__init__.py` | `__version__` |
| 新建 | `src/ghoustcode/prompt.py` | SYSTEM_PROMPT、BANNER、READY_LINE、APP_NAME |
| 新建 | `src/ghoustcode/config.py` | 配置模型、加载校验、Provider 解析 |
| 新建 | `src/ghoustcode/llm/base.py` | Message、StreamEvent、ProviderError、Provider Protocol |
| 新建 | `src/ghoustcode/llm/anthropic.py` | AnthropicProvider |
| 新建 | `src/ghoustcode/llm/openai.py` | OpenAIProvider |
| 新建 | `src/ghoustcode/llm/__init__.py` | make_provider 工厂 |
| 新建 | `src/ghoustcode/conversation/conversation.py` | Conversation 内存历史 |
| 新建 | `src/ghoustcode/conversation/storage.py` | SessionStore 持久化 |
| 新建 | `src/ghoustcode/conversation/service.py` | ChatService 编排 |
| 新建 | `src/ghoustcode/conversation/__init__.py` | 包导出 |
| 新建 | `src/ghoustcode/tui/widgets.py` | Banner、ChatView、ChatInput、StatusBar |
| 新建 | `src/ghoustcode/tui/timer.py` | ElapsedTimer |
| 新建 | `src/ghoustcode/tui/commands.py` | 斜杠命令解析分发 |
| 新建 | `src/ghoustcode/tui/app.py` | GhoustApp 主应用 |
| 新建 | `src/ghoustcode/tui/__init__.py` | 包导出 |
| 新建 | `src/ghoustcode/cli.py` | 入口 main |
| 新建 | `tests/test_config.py` | 配置测试 |
| 新建 | `tests/test_llm.py` | 适配器事件/异常映射测试（mock SDK） |
| 新建 | `tests/test_conversation.py` | 历史与失败回滚测试 |
| 新建 | `tests/test_storage.py` | 持久化测试 |

> 实现涉及 Textual / anthropic / openai SDK 的具体 API 用法时，用 Context7 查当前文档确认，不凭记忆写。

## T1: 项目骨架与依赖

**文件：** `pyproject.toml`、各包 `__init__.py`
**依赖：** 无
**步骤：**
1. 写 `pyproject.toml`：`[project]` name=ghoustcode、version=0.1.0、requires-python=">=3.11"、dependencies=[textual, pyyaml, anthropic, openai]；`[project.optional-dependencies] dev=[pytest, pytest-asyncio]`；`[project.scripts] ghoustcode="ghoustcode.cli:main"`；setuptools + src 布局包发现
2. 创建 `src/ghoustcode/` 及 `llm/`、`conversation/`、`tui/` 子包，各放空 `__init__.py`
3. `python -m venv .venv`，激活后 `pip install -e .[dev]`

**验证：** `pip install -e .[dev]` 成功；`python -c "import ghoustcode"` 无报错

## T2: 内置资源

**文件：** `src/ghoustcode/prompt.py`、`src/ghoustcode/__init__.py`
**依赖：** T1
**步骤：**
1. `__init__.py` 定义 `__version__ = "0.1.0"`
2. `prompt.py`：`APP_NAME = "ghoustCode"`；`SYSTEM_PROMPT`（简洁的中文编码助手系统提示词）；`BANNER`（像素猫 ASCII 多行字符串）；`READY_LINE = "Ready. Type your message, /help for commands."`

**验证：** `python -c "from ghoustcode import prompt; print(prompt.BANNER); print(prompt.READY_LINE)"` 正常输出

## T3: 配置层实现

**文件：** `src/ghoustcode/config.py`
**依赖：** T1
**步骤：**
1. 定义 `ProviderConfig`、`AppConfig`（frozen dataclass，字段同 plan）
2. 定义 `ConfigError(Exception)`
3. `load_config(path)`：文件不存在 → ConfigError；YAML 解析失败 → ConfigError；`providers` 缺失或非列表 → ConfigError；逐项校验（name/api_key/model 非空、protocol ∈ {anthropic, openai}、name 不重复）；`default` 缺失或不在列表中 → ConfigError；错误信息指明哪个 provider 缺哪个字段
4. `resolve_provider(cfg, override)`：override 为 None 用 default；name 不存在 → ConfigError

**验证：** `python -m py_compile src/ghoustcode/config.py` 通过；用临时合法 YAML 手动调用 `load_config` 打印结果正确

## T4: 配置层测试

**文件：** `tests/test_config.py`
**依赖：** T3
**步骤：**
1. 合法多 provider 配置 → 解析成功、字段完整
2. 缺 `api_key` → ConfigError 且消息含 provider name 与字段名
3. protocol 非法 / default 不存在 / name 重复 / 文件不存在 → 各 ConfigError
4. `resolve_provider`：override 命中、override 未命中报错、None 走 default

**验证：** `pytest tests/test_config.py` 全部通过

## T5: LLM 层统一类型

**文件：** `src/ghoustcode/llm/base.py`
**依赖：** T1
**步骤：**
1. `Message` dataclass（role/content）
2. `ErrorKind` 枚举（AUTH/RATE_LIMIT/NETWORK/NOT_FOUND/API/UNKNOWN）
3. `ProviderError`（kind/message）
4. `TextDelta`/`ThinkingDelta`/`StreamDone`/`StreamError` 四个 frozen dataclass + `StreamEvent` Union
5. `Provider` Protocol：`stream(messages, *, system) -> AsyncIterator[StreamEvent]`

**验证：** `python -c "from ghoustcode.llm.base import Provider, TextDelta, StreamDone"` 正常

## T6: Anthropic 适配器

**文件：** `src/ghoustcode/llm/anthropic.py`
**依赖：** T5
**步骤：**
1. 用 Context7 查 anthropic SDK 当前 async 流式与 extended thinking 用法
2. `AnthropicProvider(cfg)`：构造 `AsyncAnthropic(api_key=..., base_url=cfg.base_url or None)`
3. `stream()`：`thinking=True` 时请求带 `thinking={"type":"enabled","budget_tokens":4096}`、`max_tokens=8192`；否则普通流式
4. 事件映射：thinking delta → `ThinkingDelta`；text delta → `TextDelta`；流结束 → `StreamDone`
5. 异常映射：AuthenticationError→AUTH、RateLimitError→RATE_LIMIT、NotFoundError→NOT_FOUND、APIConnectionError/APITimeoutError→NETWORK、其余→API/UNKNOWN，产出 `StreamError`

**验证：** `python -m py_compile` 通过；`python -c "from ghoustcode.llm.anthropic import AnthropicProvider"` 正常

## T7: OpenAI 适配器 + 工厂

**文件：** `src/ghoustcode/llm/openai.py`、`src/ghoustcode/llm/__init__.py`
**依赖：** T5
**步骤：**
1. 用 Context7 查 openai SDK 当前 async 流式用法
2. `OpenAIProvider(cfg)`：`AsyncOpenAI(api_key=..., base_url=cfg.base_url or None)`；`chat.completions.create(stream=True)`；`delta.content` → `TextDelta`；结束 → `StreamDone`；`thinking` 字段忽略
3. 异常映射同 T6 的映射表（openai 同构异常）
4. `llm/__init__.py`：`make_provider(cfg)` 按 `cfg.protocol` 返回对应适配器；导出 base 类型

**验证：** `python -m py_compile` 通过；`python -c "from ghoustcode.llm import make_provider"` 正常

## T8: LLM 层测试

**文件：** `tests/test_llm.py`
**依赖：** T6、T7
**步骤：**
1. mock 两个 SDK 的流式响应（构造假增量事件序列），断言映射出的 `StreamEvent` 序列正确（含 thinking 分支）
2. 注入各类 SDK 异常，断言 `StreamError.error.kind` 映射正确
3. 断言 `StreamError` 的 message 不含 api_key

**验证：** `pytest tests/test_llm.py` 全部通过

## T9: Conversation 内存历史

**文件：** `src/ghoustcode/conversation/conversation.py`
**依赖：** T5
**步骤：**
1. `Conversation`：`append(role, content)`、`snapshot()` 返回副本、`clear()`
2. `from_messages(messages)` 类方法（供恢复会话用）
3. 追加 user 时记录索引以支持回滚：`rollback_last_user()`

**验证：** `python -m py_compile` 通过

## T10: SessionStore 持久化

**文件：** `src/ghoustcode/conversation/storage.py`
**依赖：** T9
**步骤：**
1. `SessionMeta`/`Session` dataclass（字段同 plan）
2. `SessionStore(dir=~/.ghoustcode/sessions)`：目录不存在自动创建
3. `save(session)`：写 JSON（meta + provider_name + model + messages）；更新 `updated_at`；`title` 取首条 user 消息前 40 字符
4. `list()`：扫描目录读 meta，按 `updated_at` 倒序
5. `load(session_id)`：读 JSON → Session；不存在 → KeyError
6. 新会话 ID：时间戳 + 短随机后缀

**验证：** `python -m py_compile` 通过

## T11: ChatService 编排

**文件：** `src/ghoustcode/conversation/service.py`、`conversation/__init__.py`
**依赖：** T9、T10、T5
**步骤：**
1. `ChatService(provider, store, system)`：持有 Conversation、当前 Session
2. `send(user_text)` 异步生成器：Conversation 追加 user → `async for` 透传 provider 事件并累积正文 → `StreamDone`：append assistant + `store.save` → `StreamError`：`rollback_last_user()` 后透传
3. `new_session()`：Conversation 清空、开新 Session
4. `resume(session_id)`：`store.load` → `Conversation.from_messages` → 设为当前 Session，返回 Session（供 TUI 回显）
5. `conversation/__init__.py` 导出三类

**验证：** `python -m py_compile` 通过

## T12: 会话层测试

**文件：** `tests/test_conversation.py`、`tests/test_storage.py`
**依赖：** T11
**步骤：**
1. 假 Provider（yield 预设事件序列）：`send` 后历史含 user+assistant；`StreamError` 分支：历史中 user 被回滚
2. storage 用 `tmp_path`：save → list 元信息正确（title/倒序）→ load 还原 messages
3. `new_session`/`resume` 行为

**验证：** `pytest tests/test_conversation.py tests/test_storage.py` 全部通过

## T13: TUI 组件

**文件：** `src/ghoustcode/tui/widgets.py`
**依赖：** T1、T2
**步骤：**
1. 用 Context7 查 Textual 当前 widget 子类化、BINDINGS、RichLog、TextArea、消息（Message）用法
2. `Banner(Static)`：渲染像素猫 + 应用名版本 + 当前工作目录
3. `StatusBar(Static)`：左 provider 名、右模型名
4. `ChatInput(TextArea)`：BINDINGS Enter→提交（发 `Submitted` 消息）、Alt+Enter→换行；占位文字 "Send a message..."；带边框
5. `ChatView(RichLog)`：`add_user(text)`、`start_assistant()`、`append_stream_text(delta)`、`append_thinking(delta)`（暗色样式）、`finalize_markdown(full_text)`（Rich Markdown 整段替换）、`add_error(kind, message)`（可区分样式）、`add_info(text)`

**验证：** `python -m py_compile` 通过；`python -c "from ghoustcode.tui.widgets import ChatView, ChatInput"` 正常

## T14: 响应计时器

**文件：** `src/ghoustcode/tui/timer.py`
**依赖：** T1
**步骤：**
1. `ElapsedTimer(Static)`：`start()` 记 0 秒并 `set_interval(1s)` 刷新显示 `Imagining… (Ns)`；`stop(finalize=True)` 停止并定型显示 `Done in Ns`；`reset()` 清空
2. 秒数 = 单调时钟差值取整

**验证：** `python -m py_compile` 通过

## T15: 斜杠命令

**文件：** `src/ghoustcode/tui/commands.py`
**依赖：** T11
**步骤：**
1. `parse(text) -> str | None`：以 `/` 开头返回命令名，否则 None
2. `HELP_TEXT`：四个命令及说明
3. 未知命令 → 返回特定标识，由 App 提示「未知命令，输入 /help 查看」

**验证：** `python -m py_compile` 通过；简单断言 `parse("/clear") == "clear"`、`parse("hi") is None`

## T16: TUI 主应用

**文件：** `src/ghoustcode/tui/app.py`
**依赖：** T13、T14、T15、T11、T2
**步骤：**
1. 用 Context7 查 Textual App 布局、CSS、worker、模态屏（Screen）当前用法
2. `GhoustApp(chat_service, provider_cfg)`：CSS 纵向布局 Banner → READY_LINE → ChatView → ElapsedTimer → ChatInput → StatusBar
3. 状态机 `idle ⇄ streaming`：streaming 时忽略提交
4. `on ChatInput.Submitted`：`/` 开头 → 命令分发；否则启动 worker `async for` 消费 `chat_service.send(text)`：TextDelta→append_stream_text、ThinkingDelta→append_thinking、StreamDone→finalize_markdown+计时定型+状态回 idle、StreamError→add_error+计时停+状态回 idle
5. 命令实现：/help→HELP_TEXT；/clear→new_session+清空 ChatView；/sessions→OptionList 模态（SessionStore.list），选定→resume+回显历史；/exit→App.exit()
6. Ctrl+C 走 Textual 默认退出（验证终端恢复）

**验证：** `python -m py_compile` 通过；`python -c "from ghoustcode.tui.app import GhoustApp"` 正常

## T17: 入口与示例配置

**文件：** `src/ghoustcode/cli.py`、`config.yaml`
**依赖：** T3、T7、T11、T16
**步骤：**
1. `cli.main()`：argparse `--provider`；`load_config(Path("config.yaml"))` + `resolve_provider`（ConfigError → 打印到 stderr，exit 1）；`make_provider`；构造 `SessionStore`、`ChatService`、`GhoustApp` 并 `run()`
2. `config.yaml`：按 plan 示例写两个 provider 占位（api_key 用占位符）

**验证：** `ghoustcode --help` 正常输出；删掉 config.yaml 运行 → 清晰错误、exit 1；放一个缺 api_key 的配置 → 错误指明 provider 与字段、exit 1

## T18: 联调与冒烟

**文件：** 无新增（按需修补）
**依赖：** T17
**步骤：**
1. 填入真实 api_key（或本地兼容端点），启动 `ghoustcode`
2. 观察：布局完整（横幅/就绪行/对话区/输入框/状态栏）、一轮流式对话、thinking 展示（若开启）、Markdown 定型、计时定型、多轮上下文、`/sessions` 恢复、错误分支（错误 key）、退出整洁
3. 发现问题就地修复

**验证：** 上述观察项逐项可见（详细逐项检查留给阶段六 checklist）

## 执行顺序

```
T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8
                        ↘ T9 → T10 → T11 → T12 ↙
              T13 → T14 → T15 → T16 → T17 → T18
（T9–T12 会话层与 T6–T8 LLM 层可并行；T13–T15 组件之间基本独立）
```
