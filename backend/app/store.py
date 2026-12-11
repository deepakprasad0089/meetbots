"""In-memory session store. Phase 3 replaces this with a database."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging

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
    profile_dir: str | None = None
    meeting_id: int | None = None
    user_id: int | None = None
    agent_id: int | None = None
    agent_has_pdf: bool = False
    agent_doc_name: str = ""
    agent_name: str = "Agent"
    agent_role: str = ""
    agent_mode: str = "interviewer"
    agent_instructions: str = ""
    meeting_instructions: str = ""
    behavior: str = "listen_only"
    agent_state: str = "idle"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"
    stage: int = 0
    exit_reason: str | None = None
    created_at: str = field(default_factory=_now)
    started_at: str | None = None
    ended_at: str | None = None
    logs: list[dict] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    interim_transcript: dict | None = None
    screenshot: bytes | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    deadline: float | None = None  # epoch seconds; never stay past the scheduled end
    attempt: int = 0
    join_mode: str | None = None  # guest | account
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    def log(self, msg: str, level: str = "info") -> None:
        with self._lock:
            self.logs.append({
                "t": _now(),
                "msg": msg,
                "level": level
            })
            if len(self.logs) > 2000:
                self.logs = self.logs[-2000:]

        logger = logging.getLogger("uvicorn.error")

        if level == "error":
            logger.error(msg)
        elif level == "warn":
            logger.warning(msg)
        else:
            logger.info(msg)

    def add_transcript(
        self,
        text: str,
        *,
        speaker: str = "Participant",
        timestamp: str | None = None,
        is_final: bool = True,
        max_segments: int = 5000,
    ) -> bool:
        """Record an interim or finalized transcript segment with meeting_id and timestamp."""
        clean_text = (text or "").strip()
        if not clean_text:
            return False

        entry = {
            "meeting_id": self.meeting_id if self.meeting_id is not None else self.id,
            "t": timestamp or _now(),
            "speaker": speaker,
            "text": clean_text,
            "is_final": is_final,
        }
        with self._lock:
            if not is_final:
                self.interim_transcript = entry
                return True

            if self.transcript:
                last = self.transcript[-1]
                if last["speaker"] == speaker and last["text"] == clean_text:
                    return False

            self.transcript.append(entry)
            if len(self.transcript) > max_segments:
                self.transcript = self.transcript[-max_segments:]
            self.interim_transcript = None
            return True

    def build_report(self) -> dict:
        """Build a Meeting.report payload compatible with the frontend Report interface."""
        with self._lock:
            segments = [
                {"t": seg["t"], "speaker": seg["speaker"], "text": seg["text"]}
                for seg in self.transcript
            ]
        return {
            "transcript": segments,
            "summary": None,
            "decisions": [],
            "action_items": [],
            "feedback": None,
            "summary_status": "pending" if segments else "empty",
        }

    def set_status(self, status: str) -> None:
        self.status = status
        self.stage = max(self.stage, STAGES.get(status, self.stage))

    def finish(self, status: str, reason: str) -> None:
        self.set_status(status)
        self.exit_reason = reason
        self.ended_at = _now()

    def to_dict(self) -> dict:
        with self._lock:
            logs = list(self.logs)
            transcript = list(self.transcript)
            interim = dict(self.interim_transcript) if self.interim_transcript else None
        return {
            "id": self.id,
            "meeting_id": self.meeting_id,
            "agent_has_pdf": self.agent_has_pdf,
            "agent_doc_name": self.agent_doc_name,
            "meeting_url": self.meeting_url,
            "display_name": self.display_name,
            "status": self.status,
            "stage": self.stage,
            "exit_reason": self.exit_reason,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "logs": logs,
            "transcript": transcript,
            "interim_transcript": interim,
            "attempt": self.attempt,
            "join_mode": self.join_mode,
            "agent_state": self.agent_state,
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
