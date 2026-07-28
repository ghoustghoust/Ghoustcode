"""SessionStore：会话的本地持久化（每会话一个 JSON 文件）。"""

from __future__ import annotations

import json
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ghoustcode.llm.base import Message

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
            "messages": [asdict(m) for m in session.messages],
        }
        path = self._dir / f"{session.meta.id}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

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
        return Session(
            meta=SessionMeta(**payload["meta"]),
            provider_name=payload["provider_name"],
            model=payload["model"],
            messages=[Message(**m) for m in payload["messages"]],
        )
