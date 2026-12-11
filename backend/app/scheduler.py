"""Claims due meetings and runs each one in a short-lived execution session (thread)."""
from __future__ import annotations

import os
import threading
import time
from datetime import timedelta

from sqlalchemy import update

from .browser import bot_profile_dir
from .db import Agent, Meeting, SessionLocal, utcnow
from .joiner import FAILED_REASONS, run_session
from .store import Session, store

HEADLESS = os.environ.get("MR_HEADLESS", "0") == "1"
_stop = threading.Event()


def _finalize(meeting_id: int, s: Session) -> None:
    with SessionLocal() as db:
        m = db.get(Meeting, meeting_id)
        if not m:
            return
        m.status = "failed" if s.exit_reason in FAILED_REASONS or s.status == "failed" else "completed"
        m.exit_reason = s.exit_reason
        m.log = s.logs
        if s.transcript or m.report is None:
            m.report = s.build_report()
        db.commit()


def _runner(meeting_id: int, s: Session) -> None:
    try:
        run_session(s)
    finally:
        _finalize(meeting_id, s)


def _start(m: Meeting, agent: Agent, remaining_s: int) -> None:
    s = Session(
        meeting_url=m.meeting_url,
        display_name=f"{agent.name} - AI Representative"[:60],
        lobby_timeout_s=min(600, max(30, remaining_s)),
        max_duration_s=remaining_s,
        headless=HEADLESS,
        profile_dir=str(bot_profile_dir(m.user_id)),
        meeting_id=m.id,
        deadline=time.time() + remaining_s,
    )
    s.log(f'Starting "{m.title}" with agent {agent.name}')
    store.add(s)
    with SessionLocal() as db:
        db.execute(update(Meeting).where(Meeting.id == m.id).values(session_id=s.id))
        db.commit()
    threading.Thread(target=_runner, args=(m.id, s), daemon=True, name=f"meeting-{m.id}").start()


def tick() -> None:
    now = utcnow()
    with SessionLocal() as db:
        due = db.query(Meeting).filter(Meeting.status == "scheduled", Meeting.start_at <= now).all()
        for m in due:
            end = m.start_at + timedelta(minutes=m.duration_minutes)
            if end <= now:
                m.status = "missed"
                m.exit_reason = "missed"
                db.commit()
                continue
            # Atomic claim: only one worker can flip scheduled -> running.
            res = db.execute(
                update(Meeting).where(Meeting.id == m.id, Meeting.status == "scheduled").values(status="running")
            )
            db.commit()
            if res.rowcount != 1:
                continue
            agent = db.get(Agent, m.agent_id)
            _start(m, agent, int((end - now).total_seconds()))


def _loop() -> None:
    while not _stop.is_set():
        try:
            tick()
        except Exception as e:  # never let the scheduler thread die
            print("scheduler error:", e)
        _stop.wait(5)


def start() -> None:
    with SessionLocal() as db:  # meetings left "running" by a crashed process
        for m in db.query(Meeting).filter(Meeting.status == "running").all():
            m.status, m.exit_reason = "failed", "server_restart"
        db.commit()
    threading.Thread(target=_loop, daemon=True, name="scheduler").start()


def stop() -> None:
    _stop.set()
    for s in store.all():
        s.stop.set()
