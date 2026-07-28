"""工具层测试：六个内置工具 + AllowedPaths + Registry。"""

import os
import sys
from pathlib import Path

import pytest

from ghoustcode.llm.base import ToolCall
from ghoustcode.tool import (
    AllowedPaths,
    Registry,
    Result,
    ToolContext,
    ToolError,
    new_default_registry,
)
from ghoustcode.tool import registry as registry_module
from ghoustcode.tool import shell as shell_module
from ghoustcode.tool.base import READ_MAX_BYTES, READ_MAX_LINES
from ghoustcode.tool.files import EditFileTool, ReadFileTool, WriteFileTool
from ghoustcode.tool.search import GlobTool, GrepTool
from ghoustcode.tool.shell import RunCommandTool


def _ctx(root: Path) -> ToolContext:
    return ToolContext(workspace=root, allowed=AllowedPaths([root]))


# ---------- AllowedPaths ----------

def test_allowed_paths_check_inside(tmp_path):
    allowed = AllowedPaths([tmp_path])
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    assert allowed.check(Path("a.txt")) == target.resolve()
    assert allowed.check(target) == target.resolve()


def test_allowed_paths_check_outside_raises(tmp_path):
    allowed = AllowedPaths([tmp_path])
    with pytest.raises(ToolError):
        allowed.check(Path(".."))
    with pytest.raises(ToolError):
        allowed.check(Path("/"))


def test_allowed_paths_add_then_pass(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    allowed = AllowedPaths([tmp_path / "inner"])
    with pytest.raises(ToolError):
        allowed.check(other)
    allowed.add(other)
    assert allowed.check(other / "f.txt") == (other / "f.txt").resolve()
    assert other.resolve() in allowed.roots()


# ---------- ReadFile ----------

async def test_read_file_with_line_numbers(tmp_path):
    (tmp_path / "a.txt").write_text("第一行\n第二行", encoding="utf-8")
    result = await ReadFileTool().execute({"path": "a.txt"}, _ctx(tmp_path))
    assert not result.is_error
    assert result.content == "1\t第一行\n2\t第二行"


async def test_read_file_missing_raises(tmp_path):
    registry = Registry()
    registry.register(ReadFileTool())
    result = await registry.execute(
        ToolCall(id="1", name="read_file", arguments={"path": "nope.txt"}), _ctx(tmp_path)
    )
    assert result.is_error
    assert "不存在" in result.content


async def test_read_file_truncation_marker(tmp_path):
    lines = [f"line {i}" for i in range(READ_MAX_LINES + 50)]
    (tmp_path / "big.txt").write_text("\n".join(lines), encoding="utf-8")
    result = await ReadFileTool().execute({"path": "big.txt"}, _ctx(tmp_path))
    assert "已截断" in result.content
    assert f"仅显示前 {READ_MAX_LINES} 行" in result.content


async def test_read_file_byte_truncation_note(tmp_path):
    """超长单行触发字节截断：文案如实标注前 64KB，不谎称总行数。"""
    (tmp_path / "huge.txt").write_text("x" * (READ_MAX_BYTES + 1024), encoding="utf-8")
    result = await ReadFileTool().execute({"path": "huge.txt"}, _ctx(tmp_path))
    assert "已截断" in result.content
    assert f"仅显示前 {READ_MAX_BYTES // 1024}KB" in result.content
    assert "共" not in result.content


async def test_read_file_outside_allowed_is_error(tmp_path):
    registry = Registry()
    registry.register(ReadFileTool())
    result = await registry.execute(
        ToolCall(id="1", name="read_file", arguments={"path": "../secret.txt"}),
        _ctx(tmp_path),
    )
    assert result.is_error
    assert "越出可访问范围" in result.content


# ---------- WriteFile ----------

async def test_write_file_creates_nested_parents(tmp_path):
    result = await WriteFileTool().execute(
        {"path": "sub/deep/a.txt", "content": "你好"}, _ctx(tmp_path)
    )
    assert not result.is_error
    assert (tmp_path / "sub" / "deep" / "a.txt").read_text(encoding="utf-8") == "你好"
    assert "已写入" in result.content


async def test_write_file_overwrites(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("old", encoding="utf-8")
    await WriteFileTool().execute({"path": "a.txt", "content": "new"}, _ctx(tmp_path))
    assert target.read_text(encoding="utf-8") == "new"


# ---------- EditFile ----------

async def test_edit_file_unique_match(tmp_path):
    (tmp_path / "a.txt").write_text("hello world", encoding="utf-8")
    result = await EditFileTool().execute(
        {"path": "a.txt", "old": "world", "new": "ghoust"}, _ctx(tmp_path)
    )
    assert not result.is_error
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hello ghoust"


async def test_edit_file_zero_and_multi_match_distinguishable(tmp_path):
    (tmp_path / "a.txt").write_text("foo foo bar", encoding="utf-8")
    with pytest.raises(ToolError, match="未找到匹配"):
        await EditFileTool().execute(
            {"path": "a.txt", "old": "zzz", "new": "x"}, _ctx(tmp_path)
        )
    with pytest.raises(ToolError, match="匹配到 2 处"):
        await EditFileTool().execute(
            {"path": "a.txt", "old": "foo", "new": "x"}, _ctx(tmp_path)
        )


async def test_edit_file_empty_old_rejected(tmp_path):
    """old 为空串显式拒绝（否则 replace 会损坏整个文件）。"""
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    with pytest.raises(ToolError, match="不能为空串"):
        await EditFileTool().execute(
            {"path": "a.txt", "old": "", "new": "x"}, _ctx(tmp_path)
        )
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hello"


async def test_edit_file_non_utf8_rejected_bytes_unchanged(tmp_path):
    """GBK 文件：返回结构化错误且文件字节不变（strict decode，不用 replacement 字符污染）。"""
    target = tmp_path / "gbk.txt"
    original = "中文内容\n第二行".encode("gbk")
    target.write_bytes(original)
    registry = Registry()
    registry.register(EditFileTool())
    result = await registry.execute(
        ToolCall(
            id="1",
            name="edit_file",
            arguments={"path": "gbk.txt", "old": "中文", "new": "替换"},
        ),
        _ctx(tmp_path),
    )
    assert result.is_error
    assert "非 UTF-8" in result.content
    assert target.read_bytes() == original


async def test_edit_file_preserves_lf_line_endings(tmp_path):
    """LF 文件编辑后仍是 LF（字节写回，不做行尾转换）。"""
    target = tmp_path / "lf.txt"
    target.write_bytes(b"line one\nline two\n")
    result = await EditFileTool().execute(
        {"path": "lf.txt", "old": "one", "new": "1"}, _ctx(tmp_path)
    )
    assert not result.is_error
    assert target.read_bytes() == b"line 1\nline two\n"


# ---------- RunCommand ----------

async def test_run_command_echo_success(tmp_path):
    result = await RunCommandTool().execute({"command": "echo hello"}, _ctx(tmp_path))
    assert not result.is_error
    assert "hello" in result.content
    assert "exit code: 0" in result.content


async def test_run_command_nonzero_exit_is_error(tmp_path):
    result = await RunCommandTool().execute({"command": "exit 3"}, _ctx(tmp_path))
    assert result.is_error
    assert "exit code: 3" in result.content


async def test_run_command_timeout_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(shell_module, "CMD_TIMEOUT_S", 2)
    cmd = f'"{sys.executable}" -c "import time;time.sleep(200)"'
    result = await RunCommandTool().execute({"command": cmd}, _ctx(tmp_path))
    assert result.is_error
    assert "已终止" in result.content


@pytest.mark.skipif(sys.platform != "win32", reason="GBK 输出为 Windows cmd 特有")
async def test_run_command_gbk_output_no_replacement_chars(tmp_path):
    """Windows cmd 输出为 GBK：按区域编码解码，中文不出现 U+FFFD 乱码。"""
    result = await RunCommandTool().execute({"command": "echo 中文"}, _ctx(tmp_path))
    assert "中文" in result.content
    assert "�" not in result.content


# ---------- Glob / Grep ----------

@pytest.fixture()
def search_root(tmp_path):
    (tmp_path / "a.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.py").write_text("hello world\nbye\n", encoding="utf-8")
    (sub / "c.txt").write_text("nothing\n", encoding="utf-8")
    return tmp_path


async def test_glob_matches(search_root):
    result = await GlobTool().execute({"pattern": "**/*.py"}, _ctx(search_root))
    assert not result.is_error
    assert "a.py" in result.content
    assert "b.py" in result.content
    assert "c.txt" not in result.content


async def test_glob_no_match(search_root):
    result = await GlobTool().execute({"pattern": "**/*.rs"}, _ctx(search_root))
    assert result.content == "无匹配文件"


async def test_grep_hits_with_positions(search_root):
    result = await GrepTool().execute({"pattern": "hello"}, _ctx(search_root))
    assert not result.is_error
    lines = result.content.splitlines()
    assert "a.py:1: def hello():" in lines
    assert str(Path("sub") / "b.py") + ":1: hello world" in lines


async def test_grep_no_match(search_root):
    result = await GrepTool().execute({"pattern": "zzz"}, _ctx(search_root))
    assert result.content == "无匹配内容"


async def test_grep_invalid_regex(search_root):
    with pytest.raises(ToolError, match="非法正则"):
        await GrepTool().execute({"pattern": "[bad"}, _ctx(search_root))


async def test_glob_rejects_dotdot_pattern(search_root):
    """pattern 含 .. 段直接拒绝，防目录逃逸。"""
    with pytest.raises(ToolError, match=r"\.\."):
        await GlobTool().execute({"pattern": "../**/*.py"}, _ctx(search_root))
    with pytest.raises(ToolError, match=r"\.\."):
        await GlobTool().execute({"pattern": "sub/../../x.py"}, _ctx(search_root))


async def test_glob_absolute_pattern_is_error(search_root):
    """绝对 pattern（Path.glob 不支持）转为结构化 ToolError 而非崩溃。"""
    registry = Registry()
    registry.register(GlobTool())
    result = await registry.execute(
        ToolCall(
            id="1",
            name="glob_files",
            arguments={"pattern": str(search_root / "**" / "*.py")},
        ),
        _ctx(search_root),
    )
    assert result.is_error
    assert "非法 glob 模式" in result.content


async def test_glob_returns_only_files(search_root):
    """匹配到目录时不计入结果。"""
    (search_root / "dir.py").mkdir()
    result = await GlobTool().execute({"pattern": "*.py"}, _ctx(search_root))
    assert "a.py" in result.content
    assert "dir.py" not in result.content


@pytest.mark.skipif(sys.platform != "win32", reason="junction 仅 Windows")
async def test_junction_escape_blocked(tmp_path):
    """工作区内 junction 指向外部目录：glob/grep 均不得返回外部内容。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret token", encoding="utf-8")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "ok.txt").write_text("hello", encoding="utf-8")
    link = workspace / "link"
    rc = os.system(f'mklink /J "{link}" "{outside}" >NUL 2>&1')
    if rc != 0 or not link.exists():
        pytest.skip("无法创建 junction（需要足够权限）")

    ctx = _ctx(workspace)
    glob_result = await GlobTool().execute({"pattern": "**/*.txt"}, ctx)
    assert "ok.txt" in glob_result.content
    assert "secret" not in glob_result.content
    assert "link" not in glob_result.content

    grep_result = await GrepTool().execute({"pattern": "secret"}, ctx)
    assert grep_result.content == "无匹配内容"


async def test_grep_pathological_regex_times_out(tmp_path, monkeypatch):
    """病态正则 (a+)+$ 对长串：Registry 超时内返回 is_error，不挂死事件循环。"""
    monkeypatch.setattr(registry_module, "TOOL_TIMEOUT_S", 1)
    (tmp_path / "evil.txt").write_text("a" * 26 + "b", encoding="utf-8")
    registry = Registry()
    registry.register(GrepTool())
    result = await registry.execute(
        ToolCall(id="1", name="grep_content", arguments={"pattern": "(a+)+$"}),
        _ctx(tmp_path),
    )
    assert result.is_error
    assert "超时" in result.content


# ---------- Registry ----------

def test_default_registry_has_six_tools():
    registry = new_default_registry()
    assert sorted(registry.names()) == sorted(
        ["read_file", "write_file", "edit_file", "run_command", "glob_files", "grep_content"]
    )
    definitions = registry.definitions()
    assert len(definitions) == 6
    assert all(d.name and d.description and d.parameters for d in definitions)


async def test_registry_unknown_tool_is_error(tmp_path):
    registry = new_default_registry()
    result = await registry.execute(
        ToolCall(id="1", name="no_such_tool", arguments={}), _ctx(tmp_path)
    )
    assert result.is_error
    assert "未知工具" in result.content


async def test_registry_unexpected_exception_is_error(tmp_path):
    class BoomTool:
        name = "boom"
        display = "Boom"
        description = "x"
        parameters = {}

        def key_arg(self, args):
            return ""

        async def execute(self, args, ctx):
            raise RuntimeError("unexpected")

    registry = Registry()
    registry.register(BoomTool())
    result = await registry.execute(
        ToolCall(id="1", name="boom", arguments={}), _ctx(tmp_path)
    )
    assert result.is_error
    assert "RuntimeError" in result.content


async def test_registry_slow_tool_times_out(tmp_path, monkeypatch):
    """挂死的工具在 TOOL_TIMEOUT_S 内返回 is_error，不阻塞调用方。"""
    import asyncio

    class SlowTool:
        name = "slow"
        display = "Slow"
        description = "x"
        parameters = {}

        def key_arg(self, args):
            return ""

        async def execute(self, args, ctx):
            await asyncio.sleep(60)
            return Result("done")

    monkeypatch.setattr(registry_module, "TOOL_TIMEOUT_S", 0.5)
    registry = Registry()
    registry.register(SlowTool())
    result = await registry.execute(
        ToolCall(id="1", name="slow", arguments={}), _ctx(tmp_path)
    )
    assert result.is_error
    assert "超时" in result.content
