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


def test_allowed_dirs_valid(tmp_path):
    content = VALID + "allowed_dirs:\n  - D:/data\n  - E:/shared\n"
    cfg = load_config(_write(tmp_path, content))
    assert cfg.allowed_dirs == ["D:/data", "E:/shared"]


def test_allowed_dirs_invalid(tmp_path):
    with pytest.raises(ConfigError, match="allowed_dirs"):
        load_config(_write(tmp_path, VALID + "allowed_dirs: D:/data\n"))


def test_allowed_dirs_default_empty(tmp_path):
    cfg = load_config(_write(tmp_path, VALID))
    assert cfg.allowed_dirs == []


# ---------- api_key 环境变量引用 ----------

def test_api_key_env_var_expansion(tmp_path, monkeypatch):
    """api_key: ${VAR} 解析时展开为环境变量的值。"""
    monkeypatch.setenv("GHOUST_TEST_KEY", "sk-from-env")
    content = VALID.replace("api_key: sk-ant-demo", "api_key: ${GHOUST_TEST_KEY}")
    cfg = load_config(_write(tmp_path, content))
    assert cfg.providers[0].api_key == "sk-from-env"
    assert cfg.providers[1].api_key == "sk-demo"  # 未引用变量的原样保留


def test_api_key_env_var_missing_raises(tmp_path, monkeypatch):
    """引用了未设置的环境变量：ConfigError 指明 provider 与变量名。"""
    monkeypatch.delenv("GHOUST_NO_SUCH_KEY", raising=False)
    content = VALID.replace("api_key: sk-ant-demo", "api_key: ${GHOUST_NO_SUCH_KEY}")
    with pytest.raises(ConfigError) as exc_info:
        load_config(_write(tmp_path, content))
    message = str(exc_info.value)
    assert "claude" in message and "GHOUST_NO_SUCH_KEY" in message


# ---------- cli：配置查找顺序与 allowed_dirs ----------

def test_cli_config_path_falls_back_to_user_level(tmp_path, monkeypatch):
    """项目 config.yaml 不存在时回退用户级；两者都没有 → 返回项目路径（原错误）。"""
    from ghoustcode import cli

    project_path = tmp_path / "config.yaml"
    user_path = tmp_path / "user" / "config.yaml"
    monkeypatch.setattr(cli, "CONFIG_PATH", project_path)
    monkeypatch.setattr(cli, "USER_CONFIG_PATH", user_path)
    assert cli._resolve_config_path() == project_path  # 都没有 → 项目路径

    user_path.parent.mkdir()
    user_path.write_text("default: x\nproviders: []\n", encoding="utf-8")
    assert cli._resolve_config_path() == user_path  # 回退用户级

    project_path.write_text("default: x\nproviders: []\n", encoding="utf-8")
    assert cli._resolve_config_path() == project_path  # 项目优先


def test_cli_allowed_roots_skips_missing_with_warning(tmp_path, capsys):
    """allowed_dirs 中不存在的目录跳过并打印警告，存在的正常加入。"""
    from ghoustcode import cli

    existing = tmp_path / "data"
    existing.mkdir()
    roots = cli._allowed_roots(tmp_path, [str(existing), str(tmp_path / "nope")])
    assert roots == [tmp_path, existing]
    assert "警告" in capsys.readouterr().err
