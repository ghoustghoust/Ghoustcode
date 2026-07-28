"""配置层测试：合法解析与各错误分支。"""

from pathlib import Path

import pytest

from ghoustcode.config import ConfigError, load_config, resolve_provider

VALID = """
default: claude
providers:
  - name: claude
    protocol: anthropic
    model: claude-test
    api_key: sk-ant-demo
    thinking: true
  - name: gpt
    protocol: openai
    model: gpt-test
    base_url: https://api.openai.com/v1
    api_key: sk-demo
"""


def _write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    return path


def test_valid_multi_providers(tmp_path):
    cfg = load_config(_write(tmp_path, VALID))
    assert cfg.default == "claude"
    assert len(cfg.providers) == 2
    claude, gpt = cfg.providers
    assert (claude.name, claude.protocol, claude.thinking) == ("claude", "anthropic", True)
    assert claude.base_url is None
    assert (gpt.name, gpt.protocol, gpt.base_url) == ("gpt", "openai", "https://api.openai.com/v1")
    assert gpt.thinking is False


def test_missing_api_key_error_names_provider_and_field(tmp_path):
    content = VALID.replace("    api_key: sk-ant-demo\n", "")
    with pytest.raises(ConfigError) as exc_info:
        load_config(_write(tmp_path, content))
    message = str(exc_info.value)
    assert "claude" in message and "api_key" in message


def test_invalid_protocol(tmp_path):
    content = VALID.replace("protocol: anthropic", "protocol: gemini")
    with pytest.raises(ConfigError, match="protocol"):
        load_config(_write(tmp_path, content))


def test_default_not_in_providers(tmp_path):
    content = VALID.replace("default: claude", "default: nope")
    with pytest.raises(ConfigError, match="default"):
        load_config(_write(tmp_path, content))


def test_duplicate_name(tmp_path):
    content = VALID.replace("name: gpt", "name: claude")
    with pytest.raises(ConfigError, match="重复"):
        load_config(_write(tmp_path, content))


def test_file_not_found(tmp_path):
    with pytest.raises(ConfigError, match="不存在"):
        load_config(tmp_path / "missing.yaml")


def test_empty_providers(tmp_path):
    with pytest.raises(ConfigError, match="providers"):
        load_config(_write(tmp_path, "default: x\nproviders: []\n"))


def test_resolve_provider_override_hit(tmp_path):
    cfg = load_config(_write(tmp_path, VALID))
    assert resolve_provider(cfg, "gpt").name == "gpt"


def test_resolve_provider_override_miss(tmp_path):
    cfg = load_config(_write(tmp_path, VALID))
    with pytest.raises(ConfigError, match="nope"):
        resolve_provider(cfg, "nope")


def test_resolve_provider_default(tmp_path):
    cfg = load_config(_write(tmp_path, VALID))
    assert resolve_provider(cfg, None).name == "claude"
