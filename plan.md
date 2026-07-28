# ghoustCode 最小对话闭环 Plan

## 架构概览

**技术栈**：Python 3.11+ / Textual（全屏 TUI + Textual CSS）/ Rich（Markdown 与语法高亮）/ PyYAML / 官方 SDK `anthropic`（AsyncAnthropic）与 `openai`（AsyncOpenAI）。

**分层**（六层，单向依赖）：

```
┌────────────────────────────────────────────────────┐
│ 6. 终端层 ghoustcode.tui                            │
│    Textual App：banner、对话区、输入框、状态栏、      │
│    loading 计时、斜杠命令；async task 消费流式事件     │
├────────────────────────────────────────────────────┤
│ 5. 提示词/资源 ghoustcode.prompt                     │
│    内置 system prompt、像素猫 banner 资源            │
├────────────────────────────────────────────────────┤
│ 4. 会话层 ghoustcode.conversation                    │
│    多轮历史维护；会话持久化（保存/列出/加载/恢复）     │
├────────────────────────────────────────────────────┤
│ 3. LLM 协议层 ghoustcode.llm                         │
│    Provider Protocol + 统一消息/流式事件类型；        │
│    anthropic / openai 两个适配器，各封装官方 SDK      │
├────────────────────────────────────────────────────┤
│ 2. 配置层 ghoustcode.config                          │
│    读取并校验项目内 config.yaml → providers 列表      │
├────────────────────────────────────────────────────┤
│ 1. 入口层 ghoustcode.cli                             │
│    argparse（--provider）→ 加载配置 → 启动 Textual App│
└────────────────────────────────────────────────────┘
```

**数据流（一轮对话）**：用户输入 → TUI 提交 → conversation 追加 user 消息 → `Provider.stream(system, messages)` → `AsyncIterator[StreamEvent]` → TUI async task 逐个读取（正文增量纯文本上屏、思考增量暗色展示、计时同步跳动）→ 结束事件 → Rich Markdown 整段重渲染定型 + 定型总耗时 → conversation 追加 assistant → 持久化 → 回到空闲。错误事件 → 对话区可区分样式展示，会话不中断。

## 核心数据结构

### 配置层

```python
@dataclass(frozen=True)
class ProviderConfig:
    name: str                              # 可读标识名（必填，列表内唯一）
    protocol: Literal["anthropic", "openai"]  # 协议类型（必填）
    model: str                             # 模型名（必填）
    api_key: str                           # 密钥（必填，缺失即启动期错误）
    base_url: str | None = None            # 可选自定义端点
    thinking: bool = False                 # 是否启用扩展思考

@dataclass(frozen=True)
class AppConfig:
    providers: list[ProviderConfig]
    default: str                           # 默认 provider 的 name
```

### LLM 协议层

```python
@dataclass
class Message:
    role: Literal["user", "assistant"]
    content: str                           # 仅最终正文；thinking 不入历史

class ErrorKind(Enum):
    AUTH = "auth"                # 鉴权失败
    RATE_LIMIT = "rate_limit"    # 限流
    NETWORK = "network"          # 网络中断/超时
    NOT_FOUND = "not_found"      # 模型不存在等 404
    API = "api"                  # 其他 API 错误
    UNKNOWN = "unknown"

@dataclass(frozen=True)
class ProviderError:
    kind: ErrorKind
    message: str                 # 用户可读描述，保证不含 api_key

@dataclass(frozen=True)
class TextDelta:      text: str        # 正文增量
@dataclass(frozen=True)
class ThinkingDelta:  text: str        # 思考增量（仅 anthropic 产生）
@dataclass(frozen=True)
class StreamDone:     pass             # 本轮正常结束
@dataclass(frozen=True)
class StreamError:    error: ProviderError  # 本轮失败（终止性事件）

StreamEvent = TextDelta | ThinkingDelta | StreamDone | StreamError

class Provider(Protocol):
    """协议无关的统一对话接口。SDK 异常在适配器内部捕获并转为 StreamError。"""
    def stream(
        self, messages: list[Message], *, system: str
    ) -> AsyncIterator[StreamEvent]: ...
```

### 会话层

```python
@dataclass
class SessionMeta:
    id: str          # 会话 ID（时间戳 + 短随机后缀）
    title: str       # 首条 user 消息摘要（截断）
    created_at: str  # ISO 8601
    updated_at: str

@dataclass
class Session:
    meta: SessionMeta
    provider_name: str
    model: str
    messages: list[Message]   # 持久化格式 = 内存格式（JSON）
```

**两个关键约定**：
- Message 只存最终正文。thinking 内容仅用于流式期间实时展示，不进历史、不落盘。
- 错误即事件。适配器内部捕获 SDK 异常并产出 StreamError，TUI 消费循环是统一的 `async for`。

## 模块设计

### 入口层 `ghoustcode.cli`
**职责**：解析 `--provider <name>`；加载配置并解析活动 Provider；配置错误打印清晰说明、非零退出；启动 Textual App。
**对外接口**：`main() -> int`（pyproject 注册 `ghoustcode` 命令）
**依赖**：config、llm、tui

### 配置层 `ghoustcode.config`
**职责**：读取项目内 `config.yaml` → `AppConfig`；逐项校验（name 唯一、protocol 合法、api_key/model 非空、default 存在）。
**对外接口**：
```python
class ConfigError(Exception): ...
def load_config(path: Path) -> AppConfig
def resolve_provider(cfg: AppConfig, override: str | None) -> ProviderConfig
```
**依赖**：pyyaml

### LLM 协议层 `ghoustcode.llm`
**职责**：统一类型与 Provider Protocol；两个适配器封装官方 SDK，异构流式事件 → 统一 StreamEvent，SDK 异常 → StreamError。
**对外接口**：
```python
class AnthropicProvider:
    async def stream(self, messages, *, system) -> AsyncIterator[StreamEvent]
class OpenAIProvider:
    async def stream(self, messages, *, system) -> AsyncIterator[StreamEvent]
def make_provider(cfg: ProviderConfig) -> Provider
```
**异常映射**：`AuthenticationError→AUTH`、`RateLimitError→RATE_LIMIT`、`NotFoundError→NOT_FOUND`、`APIConnectionError/APITimeoutError→NETWORK`、其余→`API`/`UNKNOWN`。
**依赖**：anthropic、openai SDK；config 类型

### 会话层 `ghoustcode.conversation`
**职责**：内存历史维护；会话持久化；一次问答的编排。
**对外接口**：
```python
class Conversation:
    def append(role, content); def snapshot(); def clear()

class SessionStore:                      # ~/.ghoustcode/sessions/<id>.json
    def save(session: Session) -> None
    def list() -> list[SessionMeta]      # 按更新时间倒序
    def load(session_id: str) -> Session

class ChatService:
    async def send(user_text: str) -> AsyncIterator[StreamEvent]
    def new_session() -> None
    def resume(session_id: str) -> Session
```
**关键行为**：`send` 先追加 user 消息、透传 Provider 事件流；`StreamDone` → 追加 assistant 并落盘；`StreamError` → 回滚历史中该条 user 消息（对话区展示保留）。
**依赖**：llm

### 提示词/资源 `ghoustcode.prompt`
**职责**：内置常量资源。
**对外接口**：`SYSTEM_PROMPT`、`BANNER`、`READY_LINE`、`APP_NAME`、`__version__`
**依赖**：无

### 终端层 `ghoustcode.tui`
**职责**：全部界面与交互。状态机 `idle ⇄ streaming`；提交消息；`async for` 消费事件流并渲染；斜杠命令；计时指示；`/sessions` 列表（OptionList 模态）。
**组成**：
- `app.py` — `GhoustApp(App)`：布局、状态流转、流式消费 task、命令分发
- `widgets.py` — `Banner(Static)`、`ChatView(RichLog)`、`ChatInput(TextArea)`（Enter→提交、Alt+Enter→换行）、`StatusBar(Static)`
- `timer.py` — `ElapsedTimer`：1s 间隔刷新 `Imagining… (Ns)`，结束定型总耗时
- `commands.py` — `/help` `/clear` `/sessions` `/exit` 解析分发
**依赖**：textual、rich；conversation；prompt

**依赖方向**：`cli → {config, tui}`、`tui → conversation → llm`、各层可引用 `prompt`。无环。

## 模块交互

### ① 启动链路
```
cli.main()
  ├─ argparse 解析 --provider
  ├─ config.load_config(./config.yaml)          # ConfigError → 打印错误，exit 1
  ├─ config.resolve_provider(cfg, override)     # name 不存在 → 打印错误，exit 1
  ├─ llm.make_provider(provider_cfg)
  ├─ conversation.ChatService(provider, SessionStore(), prompt.SYSTEM_PROMPT)
  └─ tui.GhoustApp(chat_service, provider_cfg).run()
       └─ 渲染 Banner → READY_LINE → 输入框获得焦点，进入 idle
```

### ② 一轮对话链路（正常流式）
```
ChatInput Enter → GhoustApp.on_submit(text)
  ├─ 状态 idle → streaming；输入框清空并禁用提交
  ├─ ElapsedTimer.start() → 状态行每秒刷新 "Imagining… (Ns)"
  ├─ 对话区追加用户消息
  └─ worker task：async for event in chat_service.send(text)
        ├─ TextDelta     → ChatView 纯文本追加正文
        ├─ ThinkingDelta → ChatView 暗色弱化追加（不入历史）
        ├─ StreamDone    → chat_service 追加 assistant + 落盘；
        │                  计时定型总耗时；正文整段替换为 Rich Markdown；
        │                  状态 → idle，输入框恢复
        └─ StreamError   → 走链路 ③
```

### ③ 错误链路
```
SDK 异常 → StreamError(kind, message)
  ├─ chat_service：回滚历史中该条 user 消息，不落盘
  ├─ ElapsedTimer.stop()
  ├─ ChatView 以错误样式展示 kind + message（用户消息展示保留）
  └─ 状态 → idle；程序不退出，可直接重新发送
```

### ④ 斜杠命令链路
```
输入以 / 开头 → commands.parse(text)
  ├─ /help     → ChatView 展示四个命令说明
  ├─ /clear    → chat_service.new_session()；ChatView 清空，回到就绪
  ├─ /sessions → OptionList 模态（时间+摘要）→ 选定 → resume(id)：
  │              历史回显，后续对话携带恢复的上下文，落盘仍写该会话文件
  ├─ /exit     → App.exit()，Textual 恢复终端状态
  └─ 未知命令   → 提示「未知命令，输入 /help 查看」
```

**并发约束**：`streaming` 状态禁用提交（F10）；流式消费 worker 与计时器同在 Textual asyncio 事件循环内，UI 可滚动不冻结（N2）；Ctrl+C 走 Textual 正常退出路径（N7）。

## 文件组织

```
d:\ghoustcode agent\
├── pyproject.toml              — 项目元数据、依赖、[project.scripts] 注册 ghoustcode 命令
├── config.yaml                 — providers 配置（项目内）
├── spec.md / plan.md / task.md / checklist.md
├── src/ghoustcode/
│   ├── __init__.py             — __version__
│   ├── cli.py                  — 入口：argparse、加载配置、启动 App
│   ├── config.py               — ProviderConfig/AppConfig、load_config、resolve_provider、ConfigError
│   ├── prompt.py               — SYSTEM_PROMPT、BANNER、READY_LINE、APP_NAME
│   ├── llm/
│   │   ├── __init__.py         — make_provider 工厂
│   │   ├── base.py             — Message、StreamEvent、ProviderError/ErrorKind、Provider Protocol
│   │   ├── anthropic.py        — AnthropicProvider
│   │   └── openai.py           — OpenAIProvider
│   ├── conversation/
│   │   ├── __init__.py
│   │   ├── conversation.py     — Conversation
│   │   ├── storage.py          — SessionStore
│   │   └── service.py          — ChatService
│   └── tui/
│       ├── __init__.py
│       ├── app.py              — GhoustApp
│       ├── widgets.py          — Banner、ChatView、ChatInput、StatusBar
│       ├── timer.py            — ElapsedTimer
│       └── commands.py         — 斜杠命令
└── tests/
    ├── test_config.py
    ├── test_llm.py
    ├── test_conversation.py
    └── test_storage.py
```

**config.yaml 示例**：

```yaml
default: claude
providers:
  - name: claude
    protocol: anthropic
    model: <claude 模型名>
    api_key: sk-ant-...
    thinking: true
  - name: gpt
    protocol: openai
    model: <openai 模型名>
    base_url: https://api.openai.com/v1   # 可选，缺省用协议默认端点
    api_key: sk-...
    thinking: false
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| Python 版本 | 3.11+ | asyncio 成熟、现代类型标注 |
| 项目布局 | `src/` 布局 + pyproject.toml | 标准打包；`[project.scripts]` 产出 `ghoustcode` 命令 |
| LLM 通信 | 官方 SDK（anthropic / openai） | 用户最终决策（覆盖此前 httpx 方案） |
| 流式错误模型 | 错误即事件（`StreamError`） | TUI 消费循环统一 `async for`，无需 try/except 包裹流式 |
| 历史消息内容 | 只存最终正文，thinking 不入历史不落盘 | spec F5；避免 Anthropic thinking block 回传复杂性 |
| 请求失败处理 | 回滚历史中该条 user 消息（展示保留） | 防止连续 user 消息违反角色交替约束 |
| 会话持久化 | `~/.ghoustcode/sessions/<id>.json` | 用户级数据、与启动目录无关；JSON 可读可调试 |
| 输入框 | `ChatInput(TextArea)` 定制键绑定 | Input 单行不满足 F10；TextArea 可定制 |
| 响应计时 | Textual `set_interval(1s)` | 框架原生，同事件循环无线程问题 |
| thinking 请求参数 | `thinking={"type":"enabled","budget_tokens":4096}`，`max_tokens=8192` | API 要求 budget < max_tokens；OpenAI 忽略该字段 |
| 默认端点 | anthropic: `https://api.anthropic.com`；openai: `https://api.openai.com/v1` | base_url 缺省值（F3） |
| 会话 ID | 时间戳 + 短随机后缀 | 可读、基本唯一、按名排序即时间序 |
| Markdown 定型 | 结束后 Rich `Markdown` 整段替换纯文本 | spec F9；Textual 原生承载 |
