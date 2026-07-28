# ghoustCode 工具系统 Plan（Spec2）

> 对应 spec2.md。架构：新增 `tool` 与 `agent` 两个包，扩展 llm / conversation / tui / prompt / cli。

## 架构概览

在 Spec1「llm → conversation → tui」三件套之上，新增两个包并扩展三处：

- **`ghoustcode.tool`（新建）**：统一工具抽象 `Tool`、执行结果 `Result`、注册中心 `Registry`、6 个核心工具、`AllowedPaths` 路径约束。不感知 LLM 协议（仅引用 llm 的协议无关类型）。
- **`ghoustcode.agent`（新建）**：承载「单轮闭环」编排——请求#1（带工具）→ 收集工具调用 → 注册中心执行 → 结果回灌进 `Conversation` → 请求#2（续答）→ 最终文本 → 停。对外吐出一条 `Event` async generator。只依赖 `llm`、`tool`、`conversation`，不 import anthropic/openai，保持协议无关。
- **`ghoustcode.llm`（扩展）**：`Message`/`StreamEvent` 增加工具字段；新增协议无关类型 `ToolCall`/`ToolResult`/`ToolDefinition` 与 `ROLE_TOOL` 常量；`Provider.stream` 增加 `tools` 参数；两个适配器注入工具定义、解析流式工具调用、回灌工具结果。
- **`ghoustcode.conversation`（扩展）**：新增「assistant 工具调用回合」与「工具结果回合」的追加方法；`ChatService` 持有 `Agent`，`send()` 委托编排并保留持久化/回滚职责。
- **`ghoustcode.prompt`（扩展）**：`SYSTEM_PROMPT` 增补 Agent 角色与工具使用约定。
- **`ghoustcode.tui`（扩展）**：事件消费处理工具事件；渲染 Claude Code 风格工具行与执行指示；新增 `/allow` 命令。
- **`cli.py`（扩展）**：构造 `tool.new_default_registry()` 与 `Agent`，注入 `ChatService` → `GhoustApp`。

**依赖方向（无环）：**
`tool → llm`；`conversation → llm`；`agent → {llm, tool, conversation}`；`tui → {agent, conversation, llm, prompt}`；`llm → {config, prompt}`。

**分工决策（开发者裁定）：** `Agent` 负责一轮对话的编排与**该轮全部历史变更**（assistant 文本、工具调用回合、工具结果回合），不碰持久化；`ChatService` 保留 Spec1 的会话生命周期职责（user 消息追加、落盘、恢复、新会话、失败回滚 `truncate(mark)`），持有并委托 `Agent`；TUI 仍只经 `ChatService` 进出。该分工与 Claude Code 同构：Agent ≈ 其 query loop，ChatService ≈ 其 transcript/会话管理。

## 核心数据结构

### llm/base.py（修改）

```python
ROLE_TOOL = "tool"

@dataclass(frozen=True)
class ToolCall:
    """一次完整的工具调用（流式组装完成后的形态）。"""
    id: str              # 协议分配的调用 id（Anthropic toolu_* / OpenAI call_*）
    name: str            # 工具名
    arguments: dict      # 解析后的参数对象

@dataclass(frozen=True)
class ToolResult:
    """回灌给模型的工具执行结果（协议无关）。"""
    tool_call_id: str
    content: str         # 成功内容或错误描述
    is_error: bool = False

@dataclass(frozen=True)
class ToolDefinition:
    """协议无关的工具定义，适配器翻译为各 API 格式。"""
    name: str
    description: str
    parameters: dict     # JSON Schema object

@dataclass
class Message:
    role: Literal["user", "assistant", "tool"]
    content: str                       # role=tool 时为结果文本
    tool_calls: list[ToolCall] | None = None   # assistant 发起工具调用时携带
    tool_call_id: str | None = None            # role=tool 时对应的调用 id
```

消息形态约定（扁平模型 + tool 角色）：
- 助手工具调用回合：`Message(role="assistant", content=<正文>, tool_calls=[ToolCall+])`
- 工具结果回合：每个结果一条 `Message(role="tool", content=<结果>, tool_call_id=<id>)`
- 普通对话与 Spec1 旧格式：`Message(role, content)`，两个可选字段为 None，零迁移兼容
- thinking 沿用现状：不入历史

事件：

```python
@dataclass(frozen=True)
class ToolCallEvent:     # Provider 产出：流式组装完成一个工具调用
    call: ToolCall

StreamEvent = Union[TextDelta, ThinkingDelta, ToolCallEvent, StreamDone, StreamError]
```

### Provider 接口（修改）

```python
class Provider(Protocol):
    def stream(
        self,
        messages: list[Message],
        *,
        system: str,
        tools: list[ToolDefinition] | None = None,
    ) -> AsyncIterator[StreamEvent]: ...
```

### tool/base.py（新建）

```python
@dataclass(frozen=True)
class Result:
    """工具执行结果（tool 包自有类型；agent 负责转为 llm.ToolResult）。"""
    content: str
    is_error: bool = False

class ToolError(Exception):
    """工具内部错误（路径越界、匹配数不对等），由 Registry 转为 Result(is_error=True)。"""

class AllowedPaths:
    """可访问路径集合（共享可变：config 初始化、/allow 追加、工具校验）。"""
    def __init__(self, roots: Iterable[Path]) -> None
    def add(self, path: Path) -> None                 # 运行时追加，当次会话生效
    def check(self, path: Path) -> Path               # 解析为绝对路径并校验，越界抛 ToolError
    def roots(self) -> list[Path]

@dataclass
class ToolContext:
    workspace: Path            # 启动工作目录（run_command 的 cwd、相对路径基准）
    allowed: AllowedPaths

class Tool(Protocol):
    name: str                  # API 名（snake_case，如 read_file）
    description: str           # 给模型看的用途说明
    parameters: dict           # JSON Schema
    display: str               # 展示名（如 Read，用于工具行 ● Read(path)）
    def key_arg(self, args: dict) -> str      # 工具行关键参数摘要（如路径/命令）
    async def execute(self, args: dict, ctx: ToolContext) -> Result: ...
```

限制常量：

| 常量 | 值 | 作用 |
|------|-----|------|
| `READ_MAX_LINES` | 2000 | 读文件行数上限 |
| `READ_MAX_BYTES` | 65536 | 读文件字节上限 |
| `OUTPUT_MAX_CHARS` | 10000 | 命令 stdout/stderr、结果摘要截断 |
| `GLOB_MAX_RESULTS` | 200 | glob 结果条数上限 |
| `GREP_MAX_RESULTS` | 100 | grep 命中条数上限 |
| `CMD_TIMEOUT_S` | 120 | 命令执行超时（秒） |

### tool/registry.py（新建）

```python
class Registry:
    def register(self, tool: Tool) -> None
    def get(self, name: str) -> Tool                       # 未注册抛 ToolError
    def names(self) -> list[str]
    def definitions(self) -> list[ToolDefinition]          # 导出协议无关工具定义
    async def execute(self, call: ToolCall, ctx: ToolContext) -> Result
        # 按名查找 + 执行；未知名称/参数非法/ToolError/未预期异常 → Result(is_error=True)
```

### agent/events.py + agent/agent.py（新建）

```python
# agent 产出给上层的统一事件
@dataclass(frozen=True)
class ToolExecStart:
    call: ToolCall

@dataclass(frozen=True)
class ToolExecEnd:
    call: ToolCall
    result: Result

@dataclass(frozen=True)
class ToolSkipped:
    """最终答复阶段模型又请求工具，按单轮边界跳过。"""
    name: str

Event = Union[StreamEvent, ToolExecStart, ToolExecEnd, ToolSkipped]

class Agent:
    """单轮闭环编排（无状态，不碰持久化）。"""

    def __init__(
        self,
        provider: Provider,
        registry: Registry,
        system: str,
        ctx: ToolContext,
    ) -> None

    async def run(self, conversation: Conversation) -> AsyncIterator[Event]:
        """编排一轮对话（不含 user 消息追加，由调用方完成）。

        一轮内的全部历史变更归 Agent 负责（调用方不碰消息内容）：
        1. provider.stream(history, system, tools=registry.definitions())
        2. 透传 TextDelta/ThinkingDelta 并累积本次请求的正文；
           收集 ToolCallEvent；StreamError 原样透传并终止
        3. StreamDone：assistant 消息入历史
           —— 无工具调用：content=正文文本，结束（纯文本轮或最终答复轮）
           —— 有工具调用且本轮未用过工具：append_tool_call_turn(正文, calls)，转 4
           —— 有工具调用但本轮已用过：content=正文文本入历史，
              每个 ToolCallEvent 改判为 yield ToolSkipped（不执行不入历史），结束
        4. 逐个 yield ToolExecStart/ToolExecEnd（Registry 顺序执行）
           → append_tool_results(results) → 回到 1（请求#2 续答）
        """
```

## 模块设计

### llm/anthropic.py（修改）

- 请求注入：`tools=[{"name","description","input_schema": parameters}]`
- 消息翻译：assistant 带 `tool_calls` → content blocks `[{"type":"text"}?, {"type":"tool_use","id","name","input"}+]`；连续 `role="tool"` 消息合并为一条 user 消息，content 为 `[{"type":"tool_result","tool_use_id","content","is_error"}+]`
- 流式解析：`content_block_start`(type=`tool_use`) 记录 id/name → `content_block_delta`(`input_json_delta`) 累积 `partial_json` → `content_block_stop` 时 `json.loads` 产出 `ToolCallEvent`；JSON 解析失败产出 `arguments={}`（错误由执行阶段结构化返回，解析层不崩溃）
- 文本/思考增量逻辑不变

### llm/openai.py（修改）

- 请求注入：`tools=[{"type":"function","function":{"name","description","parameters"}}]`
- 消息翻译：assistant 带 `tool_calls` → `tool_calls=[{"id","type":"function","function":{"name","arguments": json.dumps(arguments)}}]`；`role="tool"` → `{"role":"tool","tool_call_id","content"}`（天然对应，无需合并）
- 流式解析：`delta.tool_calls` 按 `index` 分桶累积 id/name/arguments 字符串碎片；流结束（或 `finish_reason=="tool_calls"`）逐桶 `json.loads` 产出 `ToolCallEvent`，再产出 `StreamDone`

### tool/files.py（新建）：ReadFile / WriteFile / EditFile

- Read：`ctx.allowed.check(path)` → 读文本（utf-8，errors=replace）→ 按 `READ_MAX_LINES`/`READ_MAX_BYTES` 截断（追加 `... (已截断，共 N 行)`）→ 带行号输出（`1\t内容`）
- Write：`check(path)` → 父目录 `mkdir(parents=True, exist_ok=True)` → 写入 → 返回确认（路径+字节数）
- Edit：`check(path)` → 读全文 → `str.count(old)`：0 → ToolError("未找到匹配")；>1 → ToolError("匹配到 N 处")；==1 → 替换写回 → 返回确认

### tool/shell.py（新建）：RunCommand（display=Bash）

- `asyncio.create_subprocess_shell(cmd, cwd=ctx.workspace, stdout/stderr=PIPE)`（Windows 走 COMSPEC/cmd.exe，POSIX 走 /bin/sh）
- `asyncio.wait_for(communicate(), CMD_TIMEOUT_S)`；超时 `kill()` → `Result("命令超时（120s）已终止", is_error=True)`
- 输出：stdout + stderr + exit code 汇总，各按 OUTPUT_MAX_CHARS 截断；非零退出码 `is_error=True`（内容仍含输出供模型诊断）

### tool/search.py（新建）：Glob / Grep

- 公共排除目录：`.git .venv node_modules __pycache__ .pytest_cache`
- Glob：base 路径经 `check` 校验，`pathlib` 递归匹配，结果排序后按 GLOB_MAX_RESULTS 截断
- Grep：stdlib `re` 编译（非法正则 → ToolError），遍历文本文件（跳过二进制与 >1MB 文件），返回 `文件:行号: 内容`，按 GREP_MAX_RESULTS 截断；base 路径经 `check` 校验

### conversation/conversation.py（修改）

```python
def append(self, role, content: str) -> None                    # 保留，兼容
def append_tool_call_turn(self, text: str, calls: list[ToolCall]) -> None   # 新增
def append_tool_results(self, results: list[ToolResult]) -> None            # 新增：每个结果一条 role=tool
def truncate(self, n: int) -> None                              # 新增：截断到前 n 条（失败回滚）
```

### conversation/service.py（修改）

- `__init__` 增加 `agent: Agent` 依赖
- `send()`：`append("user", text)` 后记录 `mark=len(conversation)`；`async for event in agent.run(conversation)` 原样透传（一轮内的历史变更全由 Agent 完成，service 不碰消息内容）；`StreamDone` → 落盘；`StreamError` → `truncate(mark)` 回滚本轮全部追加（含工具回合），不落盘

### conversation/storage.py（修改）

- 保存：`tool_calls`/`tool_call_id` 非 None 时一并序列化
- 加载：缺失字段按 None 处理——Spec1 旧格式零迁移加载

### tui/（修改）

- **widgets.py**：ChatView 新增 `add_tool_line(display, key_arg)`（`● Read(path)` 样式行，cyan）与 `add_tool_result_line(summary, is_error)`（缩进 `⎿ 结果摘要`，dim；错误红色；摘要截断 3 行）；恢复回显：assistant 带 tool_calls → 工具行，role=tool → 结果行
- **app.py**：事件循环处理 `ToolExecStart`/`ToolExecEnd`/`ToolSkipped`；`/allow <path>` → `AllowedPaths.add` + 回显确认；HELP_TEXT 更新
- **commands.py**：`parse` 返回值扩展为 `(命令名, 参数)` 以支持 `/allow <path>`

### config.py / prompt.py / cli.py（修改）

- config.py：`AppConfig` 增加 `allowed_dirs: list[str]`（可选，默认空）
- prompt.py：SYSTEM_PROMPT 改写为 Agent 角色：六个工具用途与参数形态、单轮边界（一轮工具后必须给出最终答复）、工作目录与可访问路径约束
- cli.py：装配 `AllowedPaths([cwd] + config.allowed_dirs)` → `ToolContext` → `tool.new_default_registry()` → `Agent` → `ChatService` → `GhoustApp`（app 持有 AllowedPaths 供 /allow）

## 模块交互

**一轮含工具的对话（主链路）：**

```
TUI: ChatService.send("读 X 文件并总结")
 └→ append user, mark=len-1
     └→ Agent.run(conversation):
         ├→ provider.stream(history, system, tools=registry.definitions())
         │    ← TextDelta×N(透传) → ToolCallEvent(read_file,{path})(收集+透传，不透出 StreamDone)
         ├→ conversation.append_tool_call_turn(text, calls)
         ├→ yield ToolExecStart → registry.execute(call, ctx)
         │    └→ ReadFile: allowed.check → 读文件 → Result(带行号内容)
         ├→ yield ToolExecEnd
         ├→ conversation.append_tool_results(results)
         └→ provider.stream(新history, ...)          # 请求#2（续答）
              ← TextDelta×N(透传) → StreamDone(透传)
              （若又有 ToolCallEvent → yield ToolSkipped，不执行不入历史）
     ← StreamDone（最终答复已入历史）: ChatService 落盘
TUI: 文本块 → 工具行+⎿结果摘要 → 新文本块（Markdown 定型）
```

**StreamDone 语义（开发期决策修正）：** 一轮对话只透出一个 StreamDone（最终答复时），中间请求的 StreamDone 不透传。理由：中间落盘会产生 tool_use 未配对 tool_result 的协议非法快照；且失败回滚时磁盘零残留，与 Spec1 语义一致。

**TUI 多块渲染：** TUI 按「块」处理：`ToolExecStart` 到达时定型当前流式块（前置文本）；`ToolExecEnd` 之后再到 TextDelta 时自动挂新的流式块（`ensure_stream_block()`）；最终 StreamDone 定型末尾块。一轮在 UI 上呈现为「文本块 → 工具行 → 文本块」的自然序列。

**失败路径：** 任一流产出 StreamError → 透传 → ChatService `truncate(mark)` 撤出本轮全部追加（user + 工具回合），TUI 展示错误，会话可继续。

## 文件组织

```
src/ghoustcode/
├── cli.py                 # 修改：装配 tool/agent
├── config.py              # 修改：allowed_dirs
├── prompt.py              # 修改：Agent 版 SYSTEM_PROMPT
├── llm/
│   ├── base.py            # 修改：ToolCall/ToolResult/ToolDefinition/ROLE_TOOL/Message/事件/签名
│   ├── anthropic.py       # 修改：tools 注入 + tool_use 解析 + 消息翻译
│   └── openai.py          # 修改：tools 注入 + tool_calls 聚合 + role=tool 翻译
├── tool/                  # 新建包
│   ├── __init__.py        # new_default_registry()
│   ├── base.py            # Tool/Result/ToolError/AllowedPaths/ToolContext/限制常量
│   ├── registry.py        # Registry
│   ├── files.py           # Read/Write/Edit
│   ├── shell.py           # RunCommand
│   └── search.py          # Glob/Grep
├── agent/                 # 新建包
│   ├── __init__.py
│   ├── events.py          # ToolExecStart/ToolExecEnd/ToolSkipped/Event
│   └── agent.py           # Agent
├── conversation/
│   ├── conversation.py    # 修改：工具回合追加 / truncate
│   ├── service.py         # 修改：持有 Agent、委托编排
│   └── storage.py         # 修改：工具字段序列化 + 旧格式兼容
└── tui/
    ├── app.py             # 修改：工具事件渲染、/allow、回显
    ├── commands.py        # 修改：/allow
    └── widgets.py         # 修改：工具行/结果行
tests/
├── test_tool.py           # 新建：六个工具 + AllowedPaths + Registry
├── test_agent.py          # 新建：单轮闭环、ToolSkipped 边界、事件序列
├── test_llm_tools.py      # 新建：双协议工具注入 + 流式解析 + 消息翻译
├── test_storage.py        # 修改：工具字段持久化 + 旧格式兼容
└──（既有测试随接口变化同步更新）
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 内部消息格式 | 扁平字段 + `ROLE_TOOL`（OpenAI 风格） | 与既有 `Message(role, content)` 演进最平滑，旧格式零迁移；Anthropic blocks 差异收敛在其适配器内 |
| 编排归属 | 独立 `agent` 包、Agent 无状态 | 协议无关、易测试；下一章 Agent Loop 在此演进 |
| 持久化归属 | ChatService 保留，持有 Agent 委托编排 | 不打断 Spec1 已验收的会话功能；TUI 单一入口 |
| 单轮边界 | Agent 内 `tool_used` 标志；第二轮 ToolCall → `ToolSkipped` 事件 | 边界清晰，TUI 可展示「已跳过」，历史不被污染 |
| 命令执行 | `asyncio.create_subprocess_shell` + `wait_for` 超时 kill | 跨平台（Windows cmd / POSIX sh），异步不冻结 UI |
| grep/glob | 标准库 `re`+`pathlib`，排除 .git/.venv/node_modules 等 | 零新依赖（N4） |
| 失败回滚 | `Conversation.truncate(mark)` 撤出本轮全部追加 | 残留的工具回合会污染后续请求（协议要求 tool_use 与 result 配对） |
| /allow 生效范围 | 当次会话有效，不落盘；持久化走 config.yaml allowed_dirs | 运行时授权是临时信任，落盘需用户显式编辑配置，权责清晰 |
| 参数 JSON 解析失败 | 产出 arguments={} 的 ToolCallEvent，执行阶段报参数错误回灌 | 解析层不崩溃，错误统一走结构化结果通道（F9） |
| TUI 工具行 | `● 工具名(关键参数)` + 缩进 `⎿ 结果摘要`，摘要截断 3 行 | Claude Code 风格（F8），窄屏安全 |
