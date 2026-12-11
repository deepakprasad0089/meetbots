"""Claims due meetings and runs each one in a short-lived execution session (thread)."""
from __future__ import annotations

import os
import threading
import time
from datetime import timedelta

from sqlalchemy import update

from .browser import bot_profile_dir, profile_auth_in_progress
from .db import Agent, Meeting, SessionLocal, utcnow
from .joiner import FAILED_REASONS, run_session
from .meeting_summarizer import summarize_transcript
from .store import Session, store

HEADLESS = os.environ["MR_HEADLESS"] == "1"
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
        should_summarize = bool(s.transcript)
        report = dict(m.report) if m.report else None

    if should_summarize and report:
        threading.Thread(
            target=_summary_worker,
            args=(meeting_id, report),
            daemon=True,
            name=f"meeting-summary-{meeting_id}",
        ).start()


def _summary_worker(meeting_id: int, report: dict) -> None:
    """Generate notes separately from meeting finalization."""
    try:
        print(
            f"Meeting {meeting_id}: creating summary for "
            f"{len(report.get('transcript', []))} transcript segments",
            flush=True,
        )
        notes = summarize_transcript(report["transcript"])
        updated_report = dict(report)
        updated_report["summary"] = notes["summary"]
        updated_report["decisions"] = notes["decisions"]
        updated_report["action_items"] = notes["action_items"]

        with SessionLocal() as db:
            meeting = db.get(Meeting, meeting_id)
            if meeting:
                existing = dict(meeting.report) if meeting.report else {}
                existing.update(
                    summary=updated_report["summary"],
                    decisions=updated_report["decisions"],
                    action_items=updated_report["action_items"],
                    summary_status="ready",
                )
                meeting.report = existing
                db.commit()
    except Exception as exc:
        with SessionLocal() as db:
            meeting = db.get(Meeting, meeting_id)
            if meeting:
                existing = dict(meeting.report) if meeting.report else {}
                existing["summary_status"] = "failed"
                existing["summary_error"] = str(exc)
                meeting.report = existing
                db.commit()
        print(f"Meeting {meeting_id} summary failed: {exc}", flush=True)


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
        user_id=m.user_id,
        agent_id=agent.id,
        agent_has_pdf=bool(agent.doc_text),
        agent_doc_name=agent.doc_name or "",
        agent_name=agent.name,
        agent_role=agent.role,
        agent_mode=agent.mode,
        agent_instructions=agent.instructions,
        meeting_instructions=m.specific_instructions,
        behavior=m.behavior,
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
            if profile_auth_in_progress(m.user_id):
                continue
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
