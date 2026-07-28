# ghoustCode 工具系统 Tasks（Spec2）

> 对应 spec2.md + plan2.md。环境：`.venv\Scripts\python`、`.venv\Scripts\pytest`。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `src/ghoustcode/llm/base.py` | ToolCall/ToolResult/ToolDefinition/ROLE_TOOL/Message 扩展/新事件/Provider 签名 |
| 新建 | `src/ghoustcode/tool/__init__.py` | `new_default_registry()` |
| 新建 | `src/ghoustcode/tool/base.py` | Tool/Result/ToolError/AllowedPaths/ToolContext/限制常量 |
| 新建 | `src/ghoustcode/tool/files.py` | Read/Write/Edit 三工具 |
| 新建 | `src/ghoustcode/tool/shell.py` | RunCommand 工具 |
| 新建 | `src/ghoustcode/tool/search.py` | Glob/Grep 两工具 |
| 新建 | `src/ghoustcode/tool/registry.py` | Registry |
| 新建 | `src/ghoustcode/agent/__init__.py` | 导出 Agent/Event |
| 新建 | `src/ghoustcode/agent/events.py` | ToolExecStart/ToolExecEnd/ToolSkipped/Event |
| 新建 | `src/ghoustcode/agent/agent.py` | Agent 单轮闭环编排 |
| 修改 | `src/ghoustcode/conversation/conversation.py` | 工具回合追加/truncate |
| 修改 | `src/ghoustcode/conversation/storage.py` | 工具字段序列化 + 旧格式兼容 |
| 修改 | `src/ghoustcode/conversation/service.py` | 持有 Agent、委托编排 |
| 修改 | `src/ghoustcode/llm/anthropic.py` | tools 注入 + tool_use 解析 + 消息翻译 |
| 修改 | `src/ghoustcode/llm/openai.py` | tools 注入 + tool_calls 聚合 + role=tool 翻译 |
| 修改 | `src/ghoustcode/config.py` | allowed_dirs |
| 修改 | `src/ghoustcode/prompt.py` | Agent 版 SYSTEM_PROMPT |
| 修改 | `src/ghoustcode/cli.py` | 装配 tool/agent |
| 修改 | `src/ghoustcode/tui/commands.py` | /allow 命令 |
| 修改 | `src/ghoustcode/tui/widgets.py` | 工具行/结果行组件 |
| 修改 | `src/ghoustcode/tui/app.py` | 工具事件渲染、/allow、多块渲染、回显 |
| 新建 | `tests/test_tool.py` | 工具 + AllowedPaths + Registry 测试 |
| 新建 | `tests/test_agent.py` | Agent 编排测试 |
| 新建 | `tests/test_llm_tools.py` | 双协议工具流程测试 |
| 修改 | `tests/test_storage.py` | 工具字段持久化 + 旧格式兼容 |
| 修改 | `tests/test_llm.py` | 适配 Message/签名变化 |
| 修改 | `tests/test_conversation.py` | 适配 service 接入 Agent |

---

## T1: llm/base.py 协议无关类型扩展

**文件：** `src/ghoustcode/llm/base.py`
**依赖：** 无
**步骤：**
1. 新增 `ROLE_TOOL = "tool"` 常量
2. 新增 `ToolCall(id, name, arguments: dict)`、`ToolResult(tool_call_id, content, is_error=False)`、`ToolDefinition(name, description, parameters: dict)` 三个 frozen dataclass
3. `Message` 扩展：`role: Literal["user","assistant","tool"]`，新增 `tool_calls: list[ToolCall] | None = None`、`tool_call_id: str | None = None`
4. 新增 `ToolCallEvent(call: ToolCall)`；`StreamEvent` 加入 `ToolCallEvent`
5. `Provider.stream` 签名增加 `tools: list[ToolDefinition] | None = None`

**验证：** `python -c "from ghoustcode.llm.base import ToolCall, ToolResult, ToolDefinition, ToolCallEvent, ROLE_TOOL, Message; Message(role='tool', content='x', tool_call_id='1')"` 无异常

## T2: tool/base.py 工具抽象与路径约束

**文件：** `src/ghoustcode/tool/base.py`
**依赖：** T1
**步骤：**
1. `Result(content, is_error=False)` frozen dataclass
2. `ToolError(Exception)`
3. `AllowedPaths`：`__init__(roots)`（解析为绝对路径集合）、`add(path)`、`check(path)`（相对路径基于首个 root 解析，resolve 后不在任一 root 内抛 ToolError）、`roots()`
4. `ToolContext(workspace, allowed)` dataclass
5. `Tool` Protocol：`name/description/parameters/display` + `key_arg(args) -> str` + `async execute(args, ctx) -> Result`
6. 限制常量：READ_MAX_LINES=2000、READ_MAX_BYTES=65536、OUTPUT_MAX_CHARS=10000、GLOB_MAX_RESULTS=200、GREP_MAX_RESULTS=100、CMD_TIMEOUT_S=120

**验证：** `python -c` 构造 `AllowedPaths([Path.cwd()])`，`check` 工作目录内文件通过、`..` 越界抛 ToolError

## T3: tool/files.py 读写改三工具

**文件：** `src/ghoustcode/tool/files.py`
**依赖：** T2
**步骤：**
1. `ReadFileTool`（name=`read_file`，display=`Read`）：check 路径 → utf-8/errors=replace 读取 → 按 READ_MAX_LINES/READ_MAX_BYTES 截断（追加 `... (已截断，共 N 行)`）→ 带行号 `1\t内容` 输出；不存在/不可读 → ToolError
2. `WriteFileTool`（`write_file`/`Write`）：check 路径 → 父目录 mkdir(parents=True) → 写入 → 返回 `已写入 <path>（N 字节）`
3. `EditFileTool`（`edit_file`/`Edit`）：check 路径 → 读全文 → `count(old)`：0 → ToolError("未找到匹配")；>1 → ToolError(f"匹配到 {n} 处")；==1 → 替换写回 → 返回确认
4. 三者各自定义 JSON Schema `parameters` 与 `key_arg`（均取 `path`）

**验证：** `python -c` 异步调用：写临时文件 → 读出带行号 → 唯一替换成功 → 0 匹配与多匹配分别报错

## T4: tool/shell.py 命令执行工具

**文件：** `src/ghoustcode/tool/shell.py`
**依赖：** T2
**步骤：**
1. `RunCommandTool`（name=`run_command`，display=`Bash`，key_arg 取 `command`）
2. `asyncio.create_subprocess_shell(cmd, cwd=ctx.workspace, stdout=PIPE, stderr=PIPE)`
3. `asyncio.wait_for(communicate(), CMD_TIMEOUT_S)`；超时 `proc.kill()` + 等待回收 → `Result("命令超时（120s）已终止", is_error=True)`
4. 输出格式：`stdout` + `stderr`（如有）+ `exit code: N`，各段按 OUTPUT_MAX_CHARS 截断（追加 `... (已截断)`）；非零退出码 is_error=True

**验证：** `python -c` 异步调用：`echo hello` 返回 hello 与 exit code 0；`exit 3` 为 is_error；`ping 127.0.0.1 -n 5` 类长命令超时被 kill（可用 python -c "import time;time.sleep(200)" 验证）

## T5: tool/search.py 查找与搜索工具

**文件：** `src/ghoustcode/tool/search.py`
**依赖：** T2
**步骤：**
1. 公共常量 `EXCLUDE_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}`；遍历辅助函数跳过这些目录与 >1MB/二进制文件
2. `GlobTool`（`glob_files`/`Glob`，key_arg 取 `pattern`）：base 路径（可选参数，默认 workspace）经 check → `pathlib.Path.glob(pattern)` → 排序 → 按 GLOB_MAX_RESULTS 截断（追加 `... (已截断，共 N 个)`）；无匹配返回 `无匹配文件`
3. `GrepTool`（`grep_content`/`Grep`，key_arg 取 `pattern`）：`re.compile`（失败 → ToolError）→ 遍历文本文件 → 命中行输出 `相对路径:行号: 内容` → 按 GREP_MAX_RESULTS 截断；无命中返回 `无匹配内容`

**验证：** `python -c`：在临时目录用 `**/*.py` 列出文件；用关键字 grep 返回 `文件:行号: 内容`

## T6: tool/registry.py + __init__.py 注册中心

**文件：** `src/ghoustcode/tool/registry.py`、`src/ghoustcode/tool/__init__.py`
**依赖：** T3、T4、T5
**步骤：**
1. `Registry`：`register/get/names`；`definitions()` 导出 `list[ToolDefinition]`（import 自 llm.base）
2. `execute(call, ctx)`：未知工具名 → `Result(f"未知工具：{name}", is_error=True)`；`tool.execute` 抛 ToolError → `Result(str(e), is_error=True)`；其他异常 → `Result(f"{type(e).__name__}: {e}", is_error=True)`
3. `__init__.py`：`new_default_registry()` 注册全部六个工具并返回

**验证：** `python -c`：`new_default_registry().names()` 为 6 个；`definitions()` 长度 6；执行未知工具名返回 is_error

## T7: conversation.py 工具回合与回滚

**文件：** `src/ghoustcode/conversation/conversation.py`
**依赖：** T1
**步骤：**
1. `append_tool_call_turn(text, calls)` → `Message(role="assistant", content=text, tool_calls=calls)`
2. `append_tool_results(results)` → 每个 ToolResult 一条 `Message(role="tool", content=r.content, tool_call_id=r.tool_call_id)`（is_error 时不单独标注，内容中已含错误描述；在 content 前加 `[错误] ` 前缀便于模型识别）
3. `truncate(n)` → `self._messages = self._messages[:n]`

**验证：** `python -c`：追加两类回合后 snapshot 结构正确；truncate 后长度正确

## T8: storage.py 工具字段持久化

**文件：** `src/ghoustcode/conversation/storage.py`
**依赖：** T7
**步骤：**
1. 保存：`Message` 序列化时 `tool_calls`（asdict 每个 ToolCall）与 `tool_call_id` 非 None 才写入
2. 加载：`tool_calls` 存在则重建 `ToolCall` 列表，缺失字段按 None——旧格式（仅 role+content）零迁移
3. `make_title` 保持只取 user 消息（role=tool 不影响）

**验证：** `pytest tests/test_storage.py` 通过（含新增：带工具字段 roundtrip + 手写旧格式 JSON 加载）

## T9: anthropic.py 工具支持

**文件：** `src/ghoustcode/llm/anthropic.py`
**依赖：** T1
**步骤：**
1. 请求：`tools` 非空时注入 `[{"name","description","input_schema": parameters}]`
2. 消息翻译 helper `_to_api(m: Message)`：assistant+tool_calls → content blocks（text 非空则 `{"type":"text"}` + `{"type":"tool_use","id","name","input"}`）；连续 role=tool 合并为一条 user 消息（`{"type":"tool_result","tool_use_id","content","is_error"}`）——在 stream 内对 messages 做一趟分组转换
3. 流式解析：`content_block_start`（type==`tool_use`）记录 id/name → `content_block_delta`（`input_json_delta`）累积 partial_json → `content_block_stop` 时 `json.loads`（失败用 {}）产出 `ToolCallEvent`
4. 文本/思考增量逻辑不变

**验证：** `pytest tests/test_llm.py`（既有用例适配后）+ `pytest tests/test_llm_tools.py -k anthropic` 通过

## T10: openai.py 工具支持

**文件：** `src/ghoustcode/llm/openai.py`
**依赖：** T1
**步骤：**
1. 请求：`tools` 非空时注入 `[{"type":"function","function":{"name","description","parameters"}}]`
2. 消息翻译：assistant+tool_calls → `{"role":"assistant","content","tool_calls":[{"id","type":"function","function":{"name","arguments": json.dumps(arguments)}}]}`；role=tool → `{"role":"tool","tool_call_id","content"}`
3. 流式解析：`delta.tool_calls` 按 index 分桶累积 id/name/arguments 碎片；流结束后逐桶 `json.loads`（失败用 {}）产出 `ToolCallEvent`，最后产出 `StreamDone`

**验证：** `pytest tests/test_llm_tools.py -k openai` 通过

## T11: agent 包事件与编排

**文件：** `src/ghoustcode/agent/events.py`、`src/ghoustcode/agent/agent.py`、`src/ghoustcode/agent/__init__.py`
**依赖：** T6、T7
**步骤：**
1. `events.py`：`ToolExecStart(call)`、`ToolExecEnd(call, result)`、`ToolSkipped(name)`、`Event` union
2. `Agent.__init__(provider, registry, system, ctx)`
3. `Agent.run(conversation)` 按 plan 契约实现：
   - 循环内 `provider.stream(snapshot, system, tools=registry.definitions())`
   - 透传 TextDelta/ThinkingDelta 并累积正文；收集 ToolCallEvent；StreamError 透传后 return
   - StreamDone：无调用 → `conversation.append("assistant", text)` 结束；有调用且未用过工具 → `append_tool_call_turn` → 逐个 `yield ToolExecStart` → `registry.execute` → `yield ToolExecEnd` → `append_tool_results` → 继续循环（tool_used=True）；有调用且已用过 → `append("assistant", text)` + 每个调用 `yield ToolSkipped` → 结束
4. `__init__.py` 导出 Agent 与事件类型

**验证：** `pytest tests/test_agent.py` 通过（FakeProvider 预设两轮事件序列：单轮闭环/纯文本轮/ToolSkipped/工具失败仍续答）

## T12: service.py 接入 Agent

**文件：** `src/ghoustcode/conversation/service.py`
**依赖：** T11、T8
**步骤：**
1. `__init__` 增加 `agent: Agent` 参数
2. `send()`：`append("user", text)` → `mark = len(conversation)` → `async for event in agent.run(conversation): yield event`；`StreamDone` → 落盘（assistant 文本已由 Agent 入历史）；`StreamError` → `truncate(mark)` 不落盘
3. `new_session/list_sessions/resume` 不变

**验证：** `pytest tests/test_conversation.py`（适配后）通过：含工具的一轮会话落盘的 messages 含 assistant/tool 回合；StreamError 回滚到 mark

## T13: config.py allowed_dirs

**文件：** `src/ghoustcode/config.py`
**依赖：** 无
**步骤：**
1. `AppConfig` 增加 `allowed_dirs: list[str] = field(default_factory=list)`
2. `load_config`：解析可选 `allowed_dirs`（须为字符串列表，否则 ConfigError）

**验证：** `pytest tests/test_config.py` 通过（新增：含 allowed_dirs 合法/非法两例）

## T14: prompt.py Agent 系统提示词

**文件：** `src/ghoustcode/prompt.py`
**依赖：** 无
**步骤：**
1. SYSTEM_PROMPT 改写：Agent 角色、六个工具用途与参数形态、单轮边界（拿到一轮工具结果后必须直接给出最终答复）、工作目录与可访问路径约束、失败时根据结构化错误调整
2. BANNER/READY_LINE 不变

**验证：** `python -c "from ghoustcode.prompt import SYSTEM_PROMPT; print(SYSTEM_PROMPT)"` 包含六工具名与单轮约定

## T15: cli.py 装配

**文件：** `src/ghoustcode/cli.py`
**依赖：** T12、T13、T14、T6
**步骤：**
1. `AllowedPaths([Path.cwd(), *config.allowed_dirs])` → `ToolContext` → `new_default_registry()` → `Agent(provider, registry, SYSTEM_PROMPT, ctx)` → `ChatService(provider, store, agent, ...)` → `GhoustApp(service, provider_cfg, allowed)`
2. 启动错误路径不变

**验证：** `ghoustcode --help` 正常；用错误配置启动仍清晰报错非零退出

## T16: tui/commands.py /allow

**文件：** `src/ghoustcode/tui/commands.py`
**依赖：** 无
**步骤：**
1. `parse` 返回 `(name, arg)` 二元组（原四命令 arg 为 None；`/allow <path>` → `("allow", path)`；`/allow` 无参数 → `("allow", None)` 由 app 提示用法）
2. HELP_TEXT 增加 `/allow <path>` 说明

**验证：** `python -c`：`parse("/allow src") == ("allow", "src")`；`parse("/help") == ("help", None)`

## T17: tui/widgets.py 工具行组件

**文件：** `src/ghoustcode/tui/widgets.py`
**依赖：** T1
**步骤：**
1. `ChatView.add_tool_line(display, key_arg)`：挂载 `● display(key_arg)`（cyan，classes="tool-line"）
2. `ChatView.add_tool_result_line(summary, is_error)`：缩进 `⎿ ` + 摘要（截断 3 行，超出追加 `…`）；is_error 用 error 样式
3. 流式块管理：新增 `ensure_stream_block()`（`_stream_widget is None` 时自动挂载新块，供工具执行后的续答文本使用）
4. 恢复回显辅助：`add_tool_replay(display, key_arg)` 与结果行复用上述方法

**验证：** `python -c` 实例化方法存在；应用内跑一次工具任务目视确认（留给端到端）

## T18: tui/app.py 工具事件与多块渲染

**文件：** `src/ghoustcode/tui/app.py`
**依赖：** T12、T16、T17
**步骤：**
1. `_consume_stream` 事件处理：`ToolExecStart` → `add_tool_line`（display/key_arg 由 service 侧？不——事件带 call，app 用 registry 查 display？简化：事件带 call，app 从 `self._registry` 取 tool.display/key_arg）；`ToolExecEnd` → `add_tool_result_line`；`ToolSkipped` → `add_info(f"已跳过工具调用 {name}（单轮上限）")`
2. `TextDelta` 到达时先 `ensure_stream_block()`（支持工具后续答自动开新块）
3. `/allow` 命令处理：无参数提示用法；有参数 `allowed.add(Path(arg))`（不存在的路径给出警告仍添加？——仅当目录存在才添加并确认，否则错误提示）+ `add_info` 回显
4. `_replay_session`：assistant 带 tool_calls → 正文 + 工具行；role=tool → 结果行（跳过挂载 user 形态）
5. `__init__` 增加 `allowed: AllowedPaths`、`registry: Registry` 参数

**验证：** 端到端冒烟（smoke_headless.py 扩展或手动）：`/allow` 回显正确；工具行与结果摘要展示正确

## T19: tests/test_tool.py 工具测试

**文件：** `tests/test_tool.py`
**依赖：** T6
**步骤：**
1. AllowedPaths：目录内通过、`..` 越界抛错、add 后放行
2. Read：存在文件带行号、不存在 is_error、截断标注
3. Write：新建/覆盖/嵌套父目录自动创建
4. Edit：唯一匹配成功、0 匹配/多匹配错误可区分
5. RunCommand：echo 成功、非零退出 is_error、超时 is_error（用 python -c sleep）
6. Glob/Grep：匹配列表、命中位置、无结果、非法正则
7. Registry：未知工具名 is_error

**验证：** `pytest tests/test_tool.py` 全部通过

## T20: tests/test_agent.py 编排测试

**文件：** `tests/test_agent.py`
**依赖：** T11
**步骤：**
1. FakeProvider：按预设事件序列列表 yield（每次 stream 弹一组），记录每次请求的 messages/tools
2. 纯文本轮：无工具调用，事件透传，assistant 入历史
3. 单轮闭环：第一轮 2 个 ToolCallEvent → 全部执行 → 结果回灌 → 第二轮文本 → 历史含 assistant(tool_calls)+2×role=tool+最终 assistant；请求#2 的 messages 含工具结果
4. ToolSkipped：第二轮仍带 ToolCallEvent → 跳过事件产出、不执行、最终文本入历史
5. 工具失败：Registry 返回 is_error → 结果仍回灌，流继续
6. StreamError：透传且历史中断点正确

**验证：** `pytest tests/test_agent.py` 全部通过

## T21: tests/test_llm_tools.py 双协议工具测试

**文件：** `tests/test_llm_tools.py`
**依赖：** T9、T10
**步骤：**
1. 复用既有 `_patch_create`/`SimpleNamespace` mock 模式
2. Anthropic：请求体含 6 个 tools（name/description/input_schema）；tool_use 分片（start + 多个 input_json_delta + stop）组装出完整 ToolCallEvent；assistant tool_calls + role=tool 消息翻译为 API blocks 正确
3. OpenAI：请求体含 tools（function 形态）；`delta.tool_calls` 多 index 分片聚合为多个 ToolCallEvent；role=tool 消息翻译正确
4. JSON 碎片解析失败 → arguments={} 不崩溃

**验证：** `pytest tests/test_llm_tools.py` 全部通过

## T22: 既有测试适配

**文件：** `tests/test_llm.py`、`tests/test_conversation.py`
**依赖：** T9、T10、T12
**步骤：**
1. test_llm.py：适配 Provider.stream 新签名（不传 tools 行为不变）
2. test_conversation.py：ChatService 构造注入 FakeAgent 或真实 Agent(FakeProvider+空 Registry)；既有行为断言不变；新增：含工具一轮的落盘与回滚断言

**验证：** `pytest` 全量通过

## T23: 全量回归 + 冒烟

**文件：** `smoke_headless.py`（可选扩展）
**依赖：** 全部
**步骤：**
1. `pytest` 全量绿
2. 真实配置启动，跑 AC7/AC8/AC9 场景（读文件总结、需两步工具的任务观察单轮截断）
3. `/allow` 与越界路径场景手动验证

**验证：** 测试全绿 + 冒烟观察记录，供 checklist 验收引用

---

## 执行顺序

```
T1 → T2 → T3/T4/T5（可并行）→ T6 → T7 → T8
T1 → T9 / T10（可并行）
T6+T7 → T11 → T12
T13 / T14（独立，任意时机）
T12+T13+T14 → T15
T16 / T17（可并行）→ T18（依赖 T12）
T6 → T19；T11 → T20；T9+T10 → T21；T12 → T22 → T23
```
