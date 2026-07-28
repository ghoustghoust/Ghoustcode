"""SessionStore：会话的本地持久化（每会话一个 JSON 文件）。"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ghoustcode.llm.base import Message, ToolCall

DEFAULT_DIR = Path.home() / ".ghoustcode" / "sessions"
TITLE_MAX_LEN = 40


@dataclass
class SessionMeta:
    id: str
    title: str        # 首条 user 消息摘要（截断）
    created_at: str   # ISO 8601
    updated_at: str


@dataclass
class Session:
    meta: SessionMeta
    provider_name: str
    model: str
    messages: list[Message] = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_session_id() -> str:
    """时间戳 + 短随机后缀：可读、基本唯一、按名排序即时间序。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(3)}"


def make_title(messages: list[Message]) -> str:
    for message in messages:
        if message.role == "user" and message.content.strip():
            text = " ".join(message.content.split())
            return text[:TITLE_MAX_LEN]
    return "(空会话)"


def _dump_message(message: Message) -> dict:
    """序列化消息：tool_calls/tool_call_id/is_error 仅非 None 时写入（旧格式零迁移）。"""
    payload: dict = {"role": message.role, "content": message.content}
    if message.tool_calls is not None:
        payload["tool_calls"] = [asdict(c) for c in message.tool_calls]
    if message.tool_call_id is not None:
        payload["tool_call_id"] = message.tool_call_id
    if message.is_error is not None:
        payload["is_error"] = message.is_error
    return payload


def _load_message(payload: dict) -> Message:
    """反序列化消息：缺失工具字段按 None——Spec1 旧格式（仅 role+content）直接兼容。"""
    tool_calls = payload.get("tool_calls")
    return Message(
        role=payload["role"],
        content=payload["content"],
        tool_calls=[ToolCall(**c) for c in tool_calls] if tool_calls else None,
        tool_call_id=payload.get("tool_call_id"),
        is_error=payload.get("is_error"),
    )


class SessionStore:
    def __init__(self, directory: Path = DEFAULT_DIR) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    def save(self, session: Session) -> None:
        session.meta.updated_at = _now_iso()
        if not session.meta.title or session.meta.title == "(空会话)":
            session.meta.title = make_title(session.messages)
        payload = {
            "meta": asdict(session.meta),
            "provider_name": session.provider_name,
            "model": session.model,
            "messages": [_dump_message(m) for m in session.messages],
        }
        path = self._dir / f"{session.meta.id}.json"
        # 原子写：先写临时文件再 os.replace，避免中途崩溃留下半个 JSON
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp_path, path)

    def list(self) -> list[SessionMeta]:
        """按 updated_at 倒序返回全部会话元信息。"""
        metas: list[SessionMeta] = []
        for path in self._dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                metas.append(SessionMeta(**payload["meta"]))
            except (json.JSONDecodeError, KeyError, TypeError):
                continue  # 跳过损坏文件
        metas.sort(key=lambda m: m.updated_at, reverse=True)
        return metas

    def load(self, session_id: str) -> Session:
        path = self._dir / f"{session_id}.json"
        if not path.exists():
            raise KeyError(f"会话不存在：{session_id}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        messages: list[Message] = []
        for raw in payload["messages"]:
            if not isinstance(raw, dict):
                continue
            try:
                messages.append(_load_message(raw))
            except (KeyError, TypeError):
                continue  # 坏消息条目逐条跳过，不让整个会话打不开
        return Session(
            meta=SessionMeta(**payload["meta"]),
            provider_name=payload["provider_name"],
            model=payload["model"],
            messages=messages,
        )
