"""In-memory session store. Phase 3 replaces this with a database."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

# How far through the join flow each status is (drives the stepper in the UI).
STAGES = {"queued": 0, "launching": 0, "joining": 1, "lobby": 2, "in_call": 3, "ended": 4}
ACTIVE = {"queued", "launching", "joining", "lobby", "in_call"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Session:
    meeting_url: str
    display_name: str
    lobby_timeout_s: int
    max_duration_s: int
    headless: bool
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"
    stage: int = 0
    exit_reason: str | None = None
    created_at: str = field(default_factory=_now)
    started_at: str | None = None
    ended_at: str | None = None
    logs: list[dict] = field(default_factory=list)
    screenshot: bytes | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    deadline: float | None = None  # epoch seconds; never stay past the scheduled end
    attempt: int = 0
    join_mode: str | None = None  # guest | account

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    def log(self, msg: str, level: str = "info") -> None:
        self.logs.append({"t": _now(), "msg": msg, "level": level})

    def set_status(self, status: str) -> None:
        self.status = status
        self.stage = max(self.stage, STAGES.get(status, self.stage))

    def finish(self, status: str, reason: str) -> None:
        self.set_status(status)
        self.exit_reason = reason
        self.ended_at = _now()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "meeting_url": self.meeting_url,
            "display_name": self.display_name,
            "status": self.status,
            "stage": self.stage,
            "exit_reason": self.exit_reason,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "logs": self.logs,
            "attempt": self.attempt,
            "join_mode": self.join_mode,
            "has_screenshot": self.screenshot is not None,
        }


class Store:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def add(self, s: Session) -> None:
        with self._lock:
            self._sessions[s.id] = s

    def get(self, sid: str) -> Session | None:
        return self._sessions.get(sid)

    def all(self) -> list[Session]:
        return sorted(self._sessions.values(), key=lambda s: s.created_at, reverse=True)

    def active_count(self) -> int:
        return sum(1 for s in self._sessions.values() if s.active)


store = Store()
