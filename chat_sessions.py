"""
Multi-Conversation Session Manager for AI Desktop Companion.

Manages multiple named chat threads stored as JSON files under `chat_sessions/`,
with automatic migration from legacy single-file `chat_history.json`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import uuid


@dataclass
class ChatSessionMeta:
    """Metadata describing a saved chat session."""

    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0
    preview: str = ""

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Optional["ChatSessionMeta"]:
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("id") or "").strip()
        if not sid:
            return None
        now_iso = datetime.now().isoformat(timespec="seconds")
        return cls(
            id=sid,
            title=str(raw.get("title") or "New Chat").strip() or "New Chat",
            created_at=str(raw.get("created_at") or now_iso),
            updated_at=str(raw.get("updated_at") or now_iso),
            message_count=max(0, int(raw.get("message_count") or 0)),
            preview=str(raw.get("preview") or ""),
        )


def _derive_title_from_messages(messages: List[Dict[str, Any]]) -> str:
    """Generate a concise title from the first non-empty user message."""
    for m in messages:
        if str(m.get("role", "")).strip() == "user":
            txt = " ".join(str(m.get("content", "")).split())
            if txt:
                # Strip screenshot prefix if present
                txt = re.sub(r"^📸\s*\[Captured Screen Snip\]\s*", "", txt).strip()
                if not txt:
                    return "Screen Snip Chat"
                return (txt[:38] + "...") if len(txt) > 38 else txt
    return "New Chat"


def _derive_preview_from_messages(messages: List[Dict[str, Any]]) -> str:
    """Extract a short snippet from the latest message."""
    for m in reversed(messages):
        txt = " ".join(str(m.get("content", "")).split())
        if txt:
            return (txt[:70] + "...") if len(txt) > 70 else txt
    return ""


class ChatSessionManager:
    """Persists and switches between multiple saved chat conversations."""

    def __init__(self, sessions_dir: Path, legacy_history_file: Optional[Path] = None) -> None:
        self._dir = Path(sessions_dir)
        self._index_path = self._dir / "index.json"
        self._legacy_file = Path(legacy_history_file) if legacy_history_file else None
        self._sessions: Dict[str, ChatSessionMeta] = {}
        self._active_id: str = ""
        self._load_or_init()

    def _session_file(self, session_id: str) -> Path:
        safe_id = re.sub(r"[^a-zA-Z0-9_\-]", "", session_id) or "default"
        return self._dir / f"{safe_id}.json"

    def _save_index(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "active_session_id": self._active_id,
            "sessions": [asdict(s) for s in self._sessions.values()],
        }
        self._index_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def _load_or_init(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        if self._index_path.is_file():
            try:
                raw = json.loads(self._index_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for item in raw.get("sessions", []):
                        meta = ChatSessionMeta.from_dict(item)
                        if meta:
                            self._sessions[meta.id] = meta
                    self._active_id = str(raw.get("active_session_id") or "").strip()
            except Exception:
                self._sessions = {}

        # Migrate legacy single-file chat_history.json if no sessions exist yet
        if not self._sessions and self._legacy_file and self._legacy_file.is_file():
            try:
                legacy_msgs = json.loads(self._legacy_file.read_text(encoding="utf-8"))
                if isinstance(legacy_msgs, list) and legacy_msgs:
                    meta = self.create_session(title=_derive_title_from_messages(legacy_msgs))
                    self.save_messages(meta.id, legacy_msgs, auto_title=False)
                    self._active_id = meta.id
                    self._save_index()
                    return
            except Exception:
                pass

        if not self._sessions:
            meta = self.create_session(title="New Chat")
            self._active_id = meta.id
            self._save_index()
        elif self._active_id not in self._sessions:
            self._active_id = self.list_sessions()[0].id
            self._save_index()

    def get_active_session_id(self) -> str:
        if self._active_id not in self._sessions:
            sessions = self.list_sessions()
            if sessions:
                self._active_id = sessions[0].id
            else:
                self._active_id = self.create_session().id
        return self._active_id

    def set_active_session_id(self, session_id: str) -> None:
        if session_id in self._sessions:
            self._active_id = session_id
            self._save_index()

    def get_session(self, session_id: str) -> Optional[ChatSessionMeta]:
        return self._sessions.get(session_id)

    def list_sessions(self, query: str = "") -> List[ChatSessionMeta]:
        q = (query or "").strip().lower()
        items = list(self._sessions.values())
        items.sort(key=lambda s: s.updated_at, reverse=True)
        if not q:
            return items
        return [
            s for s in items
            if q in s.title.lower() or q in s.preview.lower()
        ]

    def create_session(self, title: str = "New Chat") -> ChatSessionMeta:
        now_iso = datetime.now().isoformat(timespec="seconds")
        sid = f"chat_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        meta = ChatSessionMeta(
            id=sid,
            title=(title or "New Chat").strip() or "New Chat",
            created_at=now_iso,
            updated_at=now_iso,
            message_count=0,
            preview="",
        )
        self._sessions[sid] = meta
        self._active_id = sid
        self._session_file(sid).write_text("[]", encoding="utf-8")
        self._save_index()
        return meta

    def load_messages(self, session_id: str) -> List[Dict[str, str]]:
        path = self._session_file(session_id)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            out: List[Dict[str, str]] = []
            for item in raw:
                if not isinstance(item, dict):
                    continue
                content = str(item.get("content", "")).strip()
                if not content:
                    continue
                out.append({
                    "role": str(item.get("role", "user")).strip() or "user",
                    "content": content,
                    "thoughts": str(item.get("thoughts", "")).strip(),
                })
            return out
        except Exception:
            return []

    def save_messages(
        self,
        session_id: str,
        messages: List[Dict[str, Any]],
        auto_title: bool = True,
    ) -> Optional[ChatSessionMeta]:
        meta = self._sessions.get(session_id)
        if meta is None:
            meta = self.create_session()
            session_id = meta.id

        clean_records: List[Dict[str, str]] = []
        for m in messages:
            if not isinstance(m, dict):
                continue
            content = str(m.get("content", "")).strip()
            if not content:
                continue
            clean_records.append({
                "role": str(m.get("role", "user")).strip() or "user",
                "content": content,
                "thoughts": str(m.get("thoughts", "")).strip(),
            })

        self._dir.mkdir(parents=True, exist_ok=True)
        self._session_file(session_id).write_text(
            json.dumps(clean_records, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        meta.message_count = len(clean_records)
        meta.preview = _derive_preview_from_messages(clean_records)
        meta.updated_at = datetime.now().isoformat(timespec="seconds")
        if auto_title and meta.title in ("New Chat", "Previous Chat") and clean_records:
            meta.title = _derive_title_from_messages(clean_records)
        self._save_index()
        return meta

    def rename_session(self, session_id: str, new_title: str) -> bool:
        meta = self._sessions.get(session_id)
        clean = (new_title or "").strip()
        if not meta or not clean:
            return False
        meta.title = clean[:60]
        meta.updated_at = datetime.now().isoformat(timespec="seconds")
        self._save_index()
        return True

    def delete_session(self, session_id: str) -> str:
        if session_id in self._sessions:
            self._sessions.pop(session_id, None)
            fpath = self._session_file(session_id)
            if fpath.is_file():
                try:
                    fpath.unlink()
                except Exception:
                    pass
        if not self._sessions:
            meta = self.create_session("New Chat")
            return meta.id
        if self._active_id == session_id or self._active_id not in self._sessions:
            self._active_id = self.list_sessions()[0].id
        self._save_index()
        return self._active_id
