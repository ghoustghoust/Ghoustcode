"""持久化测试：SessionStore 保存 / 列出 / 加载。"""

import time

from ghoustcode.conversation.storage import (
    Session,
    SessionMeta,
    SessionStore,
    make_title,
    new_session_id,
)
from ghoustcode.llm.base import Message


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
