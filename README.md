# ghoustCode

> 一个运行在终端里的 AI 编码助手，第一阶段目标是打通「人 ↔ LLM」的最小对话闭环：全屏 TUI、流式输出、多轮上下文、双协议 Provider。

## 功能

- **全屏 TUI**：像素猫启动横幅 + 状态栏 + 对话区 + 输入框，启动即进入沉浸式终端界面
- **双协议支持**：Anthropic（Messages API，含 extended thinking）与 OpenAI Chat Completions，通过 YAML 配置切换
- **统一 Provider 抽象**：新增兼容服务只需加一份配置，不改上层代码
- **流式输出**：回复逐字/逐块实时上屏，结束后以 Markdown 定型渲染
- **多轮对话**：会话内历史自动维护，每轮请求携带完整上下文
- **会话持久化**：对话自动落盘，支持 `/sessions` 浏览并恢复历史会话
- **斜杠命令**：`/help`、`/clear`、`/sessions`、`/exit`
- **可恢复错误**：API 失败在对话区提示，程序不退出

## 快速开始

### 1. 安装

需要 Python 3.11+。

```bash
python -m venv .venv
# Windows
.venv\Scripts\pip install -e ".[dev]"
```

### 2. 配置

在项目根目录创建 `config.yaml`（示例见 [config.example.yaml](config.example.yaml)）：

```yaml
default: deepseek

providers:
  - name: deepseek
    protocol: anthropic
    model: deepseek-v4-flash
    base_url: https://api.deepseek.com/anthropic
    api_key: sk-xxxxxxxxxxxxxxxx
    thinking: false
```

`protocol` 支持 `anthropic` 或 `openai`；`base_url` 用于接入各类兼容服务。

### 3. 启动

```bash
# 使用默认 provider
.venv\Scripts\ghoustcode

# 临时切换 provider
.venv\Scripts\ghoustcode --provider <name>
```

启动时若配置缺失/非法，会在终端给出明确错误并退出，不会崩溃。

## 界面与操作

### 终端截图

```text
  /\_/\
 ( o.o )   ghoustCode v0.1.0
  > ^ <    D:\ghoustcode agent

Ready. Type your message, /help for commands.

❯ 用一句话介绍 ghoustCode

Imagining… (2s)

ghoustCode 是一个运行在终端里的 AI 编码助手，支持多轮对话、流式
输出与双协议 LLM 后端，第一阶段聚焦「人 ↔ LLM」的最小闭环。

Done in 4s

[ deepseek ]                          [ deepseek-v4-flash ]
❯ Send a message...
```

### 快捷键

| 按键 | 作用 |
|------|------|
| `Enter` | 发送消息 |
| `Alt+Enter` / `Ctrl+J` | 在输入框内插入换行 |
| `Ctrl+C` | 安全退出应用 |

> 注意：Windows Terminal 默认把 `Alt+Enter` 占为「切换全屏」，若换行无效请用 `Ctrl+J`。

### 命令

在输入框输入 `/` 开头的内容执行命令，不会发给模型：

| 命令 | 说明 |
|------|------|
| `/help` | 显示命令帮助 |
| `/clear` | 结束当前会话，开启新会话 |
| `/sessions` | 浏览并恢复历史会话 |
| `/exit` | 退出 ghoustCode |

## 开发

项目使用 Spec 驱动开发流程，四份递进文档均在项目根目录：

- [spec.md](spec.md) — 做什么
- [plan.md](plan.md) — 怎么做
- [task.md](task.md) — 按什么顺序做
- [checklist.md](checklist.md) — 做对了没

### 运行测试

```bash
.venv\Scripts\pytest
```

当前测试覆盖配置校验、LLM 适配器事件/异常映射、会话编排与持久化。

## 架构

```
ghoustcode/
├── cli.py            # 入口：argparse → 配置 → 启动 TUI
├── config.py         # YAML 配置加载与校验
├── prompt.py         # 系统提示词、启动横幅
├── llm/              # Provider 层：统一接口 + Anthropic/OpenAI 适配器
├── conversation/     # 会话层：历史维护、持久化、ChatService 编排
└── tui/              # 终端层：Textual App、组件、命令、计时器
```

层间单向依赖：界面层 → 会话层 → Provider 层；配置层独立校验。

## 安全提示

`config.yaml` 包含真实 API 密钥，**请勿提交到 Git 或分享给他人**。项目默认 `.gitignore` 应包含：

```gitignore
config.yaml
.venv/
__pycache__/
*.pyc
```

## 后续方向

按 spec「不做的事」清单，后续可依次加入：

- 工具调用 / Function Calling
- 文件操作与代码编辑（Agent 能力）
- MCP 集成
- 权限确认机制
- 长时记忆 / RAG
- 上下文压缩
- 流式中断（取消正在进行的回复）

## License

MIT
