"""入口：解析命令行参数、加载配置、启动 TUI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ghoustcode.config import ConfigError, load_config, resolve_provider
from ghoustcode.conversation import ChatService, SessionStore
from ghoustcode.llm import make_provider
from ghoustcode.prompt import SYSTEM_PROMPT
from ghoustcode.tui.app import GhoustApp

CONFIG_PATH = Path("config.yaml")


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
        app_config = load_config(CONFIG_PATH)
        provider_cfg = resolve_provider(app_config, args.provider)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 1

    provider = make_provider(provider_cfg)
    service = ChatService(
        provider=provider,
        store=SessionStore(),
        system=SYSTEM_PROMPT,
        provider_name=provider_cfg.name,
        model=provider_cfg.model,
    )
    GhoustApp(service, provider_cfg).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
