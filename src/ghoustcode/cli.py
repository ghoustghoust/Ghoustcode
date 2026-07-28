"""入口：解析命令行参数、加载配置、启动 TUI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ghoustcode.agent import Agent
from ghoustcode.config import (
    USER_CONFIG_PATH,
    ConfigError,
    load_config,
    resolve_provider,
)
from ghoustcode.conversation import ChatService, SessionStore
from ghoustcode.llm import make_provider
from ghoustcode.prompt import SYSTEM_PROMPT
from ghoustcode.tool import AllowedPaths, ToolContext, new_default_registry
from ghoustcode.tui.app import GhoustApp

CONFIG_PATH = Path("config.yaml")


def _resolve_config_path() -> Path:
    """配置查找顺序：项目内 config.yaml 优先，其次用户级 ~/.ghoustcode/config.yaml。

    两者都不存在时返回项目路径，由 load_config 抛出原有「不存在」错误。
    """
    if CONFIG_PATH.exists():
        return CONFIG_PATH
    if USER_CONFIG_PATH.exists():
        return USER_CONFIG_PATH
    return CONFIG_PATH


def _allowed_roots(cwd: Path, allowed_dirs: list[str]) -> list[Path]:
    """组装可访问目录：expanduser 展开；不存在的目录跳过并警告。"""
    roots = [cwd]
    for d in allowed_dirs:
        path = Path(d).expanduser()
        if not path.is_dir():
            print(f"警告：allowed_dirs 中的目录不存在，已跳过：{d}", file=sys.stderr)
            continue
        roots.append(path)
    return roots


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="ghoustcode", description="ghoustCode — 命令行 AI 助手"
    )
    parser.add_argument(
        "--provider",
        metavar="NAME",
        help="使用指定名称的 provider（缺省用配置文件中的 default）",
    )
    args = parser.parse_args()

    try:
        app_config = load_config(_resolve_config_path())
        provider_cfg = resolve_provider(app_config, args.provider)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 1

    provider = make_provider(provider_cfg)
    cwd = Path.cwd()
    allowed = AllowedPaths(_allowed_roots(cwd, app_config.allowed_dirs))
    ctx = ToolContext(workspace=cwd, allowed=allowed)
    registry = new_default_registry()
    agent = Agent(provider, registry, SYSTEM_PROMPT, ctx)
    service = ChatService(
        provider=provider,
        store=SessionStore(),
        agent=agent,
        system=SYSTEM_PROMPT,
        provider_name=provider_cfg.name,
        model=provider_cfg.model,
    )
    GhoustApp(service, provider_cfg, allowed, registry).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
