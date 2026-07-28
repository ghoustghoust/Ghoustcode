"""配置层：读取并校验项目内 config.yaml，解析活动 Provider。

api_key 支持 ``${VAR}`` 引用环境变量，避免把真实密钥写进项目目录
（项目目录内容可被工具读到）。项目配置缺失时回退用户级配置
（见 USER_CONFIG_PATH，由 cli 决定查找顺序）。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

Protocol_ = Literal["anthropic", "openai"]
VALID_PROTOCOLS = ("anthropic", "openai")

USER_CONFIG_PATH = Path.home() / ".ghoustcode" / "config.yaml"

_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(Exception):
    """配置错误，携带用户可读的中文错误说明。"""


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    protocol: Protocol_
    model: str
    api_key: str
    base_url: str | None = None
    thinking: bool = False


@dataclass(frozen=True)
class AppConfig:
    providers: list[ProviderConfig]
    default: str
    allowed_dirs: list[str] = field(default_factory=list)


def _expand_api_key(raw: str, label: str) -> str:
    """展开 api_key 中的 ${VAR} 环境变量引用；引用了未设置变量或展开后为空 → ConfigError。"""
    missing: list[str] = []

    def _replace(match: re.Match) -> str:
        var = match.group(1)
        value = os.environ.get(var)
        if value is None:
            missing.append(var)
            return ""
        return value

    expanded = _ENV_VAR_PATTERN.sub(_replace, raw)
    if missing:
        raise ConfigError(
            f"provider「{label}」的 api_key 引用了未设置的环境变量："
            f"{', '.join(missing)}（请先设置该环境变量，或直接填写密钥）"
        )
    if not expanded.strip():
        raise ConfigError(f"provider「{label}」的 api_key 展开后为空")
    return expanded


def _parse_provider(item: object, index: int) -> ProviderConfig:
    if not isinstance(item, dict):
        raise ConfigError(f"providers 第 {index} 项不是有效的配置块")
    name = item.get("name")
    label = name if name else f"第 {index} 项"

    def _required(field: str) -> str:
        value = item.get(field)
        if not value or not str(value).strip():
            raise ConfigError(f"provider「{label}」缺少必要字段：{field}")
        return str(value).strip()

    protocol = _required("protocol")
    if protocol not in VALID_PROTOCOLS:
        raise ConfigError(
            f"provider「{label}」的 protocol 非法：{protocol!r}，"
            f"仅支持 {' / '.join(VALID_PROTOCOLS)}"
        )
    base_url = item.get("base_url")
    label_name = _required("name")
    return ProviderConfig(
        name=label_name,
        protocol=protocol,  # type: ignore[arg-type]
        model=_required("model"),
        api_key=_expand_api_key(_required("api_key"), label_name),
        base_url=str(base_url).strip() if base_url else None,
        thinking=bool(item.get("thinking", False)),
    )


def load_config(path: Path) -> AppConfig:
    """加载并校验配置文件；任何非法情况抛出 ConfigError。"""
    if not path.exists():
        raise ConfigError(f"配置文件不存在：{path}（请在项目目录下创建 config.yaml）")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"配置文件 YAML 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("配置文件内容必须是 YAML 字典（包含 providers 与 default）")

    raw_providers = data.get("providers")
    if not isinstance(raw_providers, list) or not raw_providers:
        raise ConfigError("配置文件缺少 providers 列表，或列表为空")

    providers = [_parse_provider(item, i + 1) for i, item in enumerate(raw_providers)]
    names = [p.name for p in providers]
    if len(set(names)) != len(names):
        raise ConfigError("providers 中存在重复的 name")

    default = data.get("default")
    if not default:
        raise ConfigError("配置文件缺少 default（默认 provider 的 name）")
    if str(default) not in names:
        raise ConfigError(f"default 指定的 provider「{default}」不在 providers 列表中")

    allowed_dirs = data.get("allowed_dirs", [])
    if not isinstance(allowed_dirs, list) or not all(
        isinstance(d, str) for d in allowed_dirs
    ):
        raise ConfigError("allowed_dirs 必须是字符串列表（可访问的额外目录）")

    return AppConfig(
        providers=providers, default=str(default), allowed_dirs=list(allowed_dirs)
    )


def resolve_provider(cfg: AppConfig, override: str | None) -> ProviderConfig:
    """解析活动 Provider：--provider 覆盖优先，否则用默认项。"""
    target = override if override else cfg.default
    for provider in cfg.providers:
        if provider.name == target:
            return provider
    raise ConfigError(
        f"找不到名为「{target}」的 provider（可选：{', '.join(p.name for p in cfg.providers)}）"
    )
