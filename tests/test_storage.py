"""持久化测试：SessionStore 保存 / 列出 / 加载。"""

import json
import time

from ghoustcode.conversation.storage import (
    Session,
    SessionMeta,
    SessionStore,
    make_title,
    new_session_id,
)
from ghoustcode.llm.base import Message, ToolCall


def _session(title: str = "", messages=None) -> Session:
    now = "2026-07-16T12:00:00+00:00"
    return Session(
        meta=SessionMeta(id=new_session_id(), title=title, created_at=now, updated_at=now),
        provider_name="fake",
        model="fake-model",
        messages=messages or [],
    )


def test_save_and_load_roundtrip(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session = _session(messages=[
        Message(role="user", content="你好"),
        Message(role="assistant", content="你好！有什么可以帮你？"),
    ])
    store.save(session)

    loaded = store.load(session.meta.id)
    assert loaded.meta.id == session.meta.id
    assert loaded.provider_name == "fake"
    assert [(m.role, m.content) for m in loaded.messages] == [
        ("user", "你好"),
        ("assistant", "你好！有什么可以帮你？"),
    ]


def test_title_from_first_user_message(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session = _session(messages=[Message(role="user", content="  多\n 行  文本 摘要  ")])
    store.save(session)
    assert store.load(session.meta.id).meta.title == "多 行 文本 摘要"


def test_title_truncated_to_40_chars():
    assert len(make_title([Message(role="user", content="x" * 100)])) == 40


def test_list_sorted_by_updated_at_desc(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    first, second = _session(), _session()
    store.save(first)
    time.sleep(0.01)
    store.save(second)
    metas = store.list()
    assert [m.id for m in metas] == [second.meta.id, first.meta.id]
    assert metas[0].updated_at >= metas[1].updated_at


def test_list_skips_corrupted_files(tmp_path):
    directory = tmp_path / "sessions"
    store = SessionStore(directory)
    store.save(_session())
    (directory / "broken.json").write_text("{not json", encoding="utf-8")
    assert len(store.list()) == 1


def test_load_missing_raises_key_error(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    try:
        store.load("no-such-id")
    except KeyError:
        return
    raise AssertionError("应抛出 KeyError")


def test_tool_fields_roundtrip(tmp_path):
    """带工具字段的消息保存/加载后完整还原；普通消息不写入工具字段。"""
    store = SessionStore(tmp_path / "sessions")
    session = _session(messages=[
        Message(role="user", content="读文件"),
        Message(
            role="assistant",
            content="好的",
            tool_calls=[ToolCall(id="c1", name="read_file", arguments={"path": "a"})],
        ),
        Message(role="tool", content="内容A", tool_call_id="c1"),
        Message(role="assistant", content="总结"),
    ])
    store.save(session)

    loaded = store.load(session.meta.id)
    assert loaded.messages[0].tool_calls is None
    assert loaded.messages[0].tool_call_id is None
    assert loaded.messages[1].tool_calls == [
        ToolCall(id="c1", name="read_file", arguments={"path": "a"})
    ]
    assert loaded.messages[2].role == "tool"
    assert loaded.messages[2].tool_call_id == "c1"
    # 落盘 JSON：普通消息不含工具字段键
    raw = json.loads(
        (tmp_path / "sessions" / f"{session.meta.id}.json").read_text(encoding="utf-8")
    )
    assert set(raw["messages"][0]) == {"role", "content"}
    assert set(raw["messages"][2]) == {"role", "content", "tool_call_id"}


def test_load_legacy_format_without_tool_fields(tmp_path):
    """Spec1 旧格式（仅 role+content）零迁移加载。"""
    directory = tmp_path / "sessions"
    store = SessionStore(directory)
    session_id = new_session_id()
    payload = {
        "meta": {
            "id": session_id,
            "title": "旧会话",
            "created_at": "2026-07-16T12:00:00+00:00",
            "updated_at": "2026-07-16T12:00:00+00:00",
        },
        "provider_name": "fake",
        "model": "fake-model",
        "messages": [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "你好！"},
        ],
    }
    (directory / f"{session_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    loaded = store.load(session_id)
    assert [(m.role, m.content) for m in loaded.messages] == [
        ("user", "你好"),
        ("assistant", "你好！"),
    ]
    assert all(m.tool_calls is None and m.tool_call_id is None for m in loaded.messages)


def test_title_ignores_tool_messages():
    """make_title 只取 user 消息，role=tool 不影响。"""
    messages = [
        Message(role="tool", content="结果", tool_call_id="c1"),
        Message(role="user", content="真正的问题"),
    ]
    assert make_title(messages) == "真正的问题"


def test_is_error_roundtrip(tmp_path):
    """is_error 字段序列化/还原；False（None）不写入，旧格式兼容。"""
    store = SessionStore(tmp_path / "sessions")
    session = _session(messages=[
        Message(role="user", content="跑一下"),
        Message(role="tool", content="正常", tool_call_id="c1"),
        Message(role="tool", content="越界", tool_call_id="c2", is_error=True),
    ])
    store.save(session)

    loaded = store.load(session.meta.id)
    assert loaded.messages[1].is_error is None
    assert loaded.messages[2].is_error is True
    raw = json.loads(
        (tmp_path / "sessions" / f"{session.meta.id}.json").read_text(encoding="utf-8")
    )
    assert "is_error" not in raw["messages"][1]
    assert raw["messages"][2]["is_error"] is True


def test_load_skips_corrupt_message_entries(tmp_path):
    """坏消息条目（缺字段/ToolCall 构造失败/非 dict）逐条跳过，会话其余部分可读。"""
    directory = tmp_path / "sessions"
    store = SessionStore(directory)
    session_id = new_session_id()
    payload = {
        "meta": {
            "id": session_id,
            "title": "部分损坏",
            "created_at": "2026-07-16T12:00:00+00:00",
            "updated_at": "2026-07-16T12:00:00+00:00",
        },
        "provider_name": "fake",
        "model": "fake-model",
        "messages": [
            {"role": "user", "content": "你好"},
            {"role": "assistant"},  # 缺 content
            {"role": "assistant", "content": "x",
             "tool_calls": [{"bad": "call"}]},  # ToolCall 构造 TypeError
            "not-a-dict",
            {"role": "assistant", "content": "幸存"},
        ],
    }
    (directory / f"{session_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )

    loaded = store.load(session_id)
    assert [(m.role, m.content) for m in loaded.messages] == [
        ("user", "你好"),
        ("assistant", "幸存"),
    ]


def test_save_is_atomic_no_tmp_left(tmp_path):
    """原子写：临时文件替换后目录里不残留 .tmp。"""
    directory = tmp_path / "sessions"
    store = SessionStore(directory)
    session = _session(messages=[Message(role="user", content="你好")])
    store.save(session)
    names = [p.name for p in directory.iterdir()]
    assert names == [f"{session.meta.id}.json"]
    assert store.load(session.meta.id).messages[0].content == "你好"
