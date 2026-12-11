import io
import contextlib
import os
import re
import signal
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field, field_validator
from pypdf import PdfReader
from sqlalchemy.orm import Session as DB
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)

from . import scheduler
from .browser import bot_profile_dir, bot_profile_ready, set_profile_auth_in_progress
from .db import Agent, Meeting, PdfChunk, User, init_db, utcnow
from .agent.retrieval import index_pdf
from sqlalchemy import delete
from .security import browser_ticket_user_id, current_user, get_db, hash_password, make_browser_ticket, make_token, verify_password
from .store import store


MEET_URL = re.compile(r"^https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(\?.*)?$")
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_DOC_CHARS = 60_000
Mode = Literal["interviewer", "business"]


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="MeetBots", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


_google_auth_lock = threading.Lock()
_google_auth_processes: dict[int, subprocess.Popen] = {}
_google_auth_states: dict[int, str] = {}
_google_auth_messages: dict[int, str] = {}
_google_auth_started_at: dict[int, float] = {}
_google_auth_owner: int | None = None
GOOGLE_AUTH_TIMEOUT_S = 15 * 60
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _watch_google_auth_process(user_id: int, process: subprocess.Popen) -> None:
    global _google_auth_owner
    exit_code = process.wait()
    with _google_auth_lock:
        # A stale process watcher must not clear a newer sign-in for the same user.
        if _google_auth_processes.get(user_id) is not process:
            return
        if exit_code == 0:
            _google_auth_states[user_id] = "connected"
            _google_auth_messages[user_id] = "Google account is connected."
        else:
            _google_auth_states[user_id] = "needs_login"
            _google_auth_messages[user_id] = "Google sign-in was not completed. Try connecting again."
        if _google_auth_processes.get(user_id) is process:
            _google_auth_processes.pop(user_id, None)
            _google_auth_started_at.pop(user_id, None)
            if _google_auth_owner == user_id:
                _google_auth_owner = None
            set_profile_auth_in_progress(user_id, False)


def _clear_stale_google_auth_owner() -> None:
    """Release the shared browser slot if its owning process has already exited."""
    global _google_auth_owner
    timed_out = False
    with _google_auth_lock:
        owner = _google_auth_owner
        if owner is None:
            return
        process = _google_auth_processes.get(owner)
        if process is not None and process.poll() is None:
            started_at = _google_auth_started_at.get(owner, time.monotonic())
            if time.monotonic() - started_at < GOOGLE_AUTH_TIMEOUT_S:
                return
            timed_out = True
    if timed_out and process is not None:
        try:
            if os.name == "nt":
                process.terminate()
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            if os.name == "nt":
                with contextlib.suppress(OSError):
                    process.kill()
            else:
                with contextlib.suppress(OSError):
                    os.killpg(process.pid, signal.SIGKILL)
        _watch_google_auth_process(owner, process)
        with _google_auth_lock:
            if _google_auth_states.get(owner) != "connected":
                _google_auth_states[owner] = "needs_login"
                _google_auth_messages[owner] = "The sign-in window timed out and was closed. Try connecting again."
        return
    if process is not None:
        _watch_google_auth_process(owner, process)
        return
    with _google_auth_lock:
        if _google_auth_owner != owner or _google_auth_processes.get(owner) is not None:
            return
        _google_auth_processes.pop(owner, None)
        _google_auth_started_at.pop(owner, None)
        _google_auth_owner = None
        set_profile_auth_in_progress(owner, False)
        if _google_auth_states.get(owner) in ("starting", "authenticating"):
            _google_auth_states[owner] = "needs_login"
            _google_auth_messages[owner] = "The previous sign-in browser closed before sign-in finished. Try connecting again."


def _refresh_google_auth_process(user_id: int) -> None:
    with _google_auth_lock:
        process = _google_auth_processes.get(user_id)
    if process is not None and process.poll() is not None:
        _watch_google_auth_process(user_id, process)


# ---------- auth ----------
class SignUp(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    account_type: Literal["person", "organisation"] = "person"
    org_name: str | None = Field(None, max_length=120)


class Login(BaseModel):
    email: EmailStr
    password: str


def user_out(u: User) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "account_type": u.account_type, "org_name": u.org_name}


@app.post("/api/auth/signup", status_code=201)
def signup(body: SignUp, db: DB = Depends(get_db)):
    email = body.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email already exists. Log in instead")
    if body.account_type == "organisation" and not (body.org_name or "").strip():
        raise HTTPException(422, "Enter your organisation's name")
    u = User(
        email=email, name=body.name.strip(), account_type=body.account_type,
        org_name=(body.org_name or "").strip() or None, password_hash=hash_password(body.password),
    )
    db.add(u)
    db.commit()
    return {"token": make_token(u.id), "user": user_out(u)}


@app.post("/api/auth/login")
def login(body: Login, db: DB = Depends(get_db)):
    u = db.query(User).filter(User.email == body.email.lower()).first()
    if not u or not verify_password(body.password, u.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    return {"token": make_token(u.id), "user": user_out(u)}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return user_out(user)


# ---------- Google Meet account ----------
@app.get("/api/google-meet-auth/status")
def google_meet_auth_status(user: User = Depends(current_user)):
    _clear_stale_google_auth_owner()
    _refresh_google_auth_process(user.id)
    with _google_auth_lock:
        state = _google_auth_states.get(user.id, "unknown")
        message = _google_auth_messages.get(user.id, "Connect or verify the Google account used for this user's meetings.")
        process = _google_auth_processes.get(user.id)

    if process is not None or state in ("starting", "authenticating"):
        return {"status": "authenticating", "message": "Sign-in in progress. Complete the prompts in the Chrome window."}
    if state == "error":
        return {"status": "error", "message": message}
    if state == "needs_login":
        return {"status": "needs_login", "message": message}
    if bot_profile_ready(user.id):
        return {"status": "connected", "message": "Google account is connected."}
    return {"status": "needs_login", "message": "Sign in to Google to connect the meeting account."}


@app.post("/api/google-meet-auth/login")
def start_google_meet_auth(response: Response, user: User = Depends(current_user), db: DB = Depends(get_db)):
    global _google_auth_owner
    _clear_stale_google_auth_owner()
    _refresh_google_auth_process(user.id)
    active_meeting = db.query(Meeting).filter(Meeting.user_id == user.id, Meeting.status == "running").first()
    if active_meeting:
        return {
            "status": "busy",
            "message": "A meeting is using this Google session. Reconnect after the meeting ends.",
        }
    with _google_auth_lock:
        if _google_auth_owner is not None and _google_auth_owner != user.id:
            return {
                "status": "busy",
                "message": "Another user is completing Google sign-in. Try again in a few minutes.",
            }
        existing = _google_auth_processes.get(user.id)
        if existing is not None and existing.poll() is None:
            _set_browser_ticket(response, user.id)
            return {
                "status": "authenticating",
                "message": "Sign-in is already in progress in the Chrome window.",
            }

        _google_auth_owner = user.id
        set_profile_auth_in_progress(user.id, True)
        _google_auth_states[user.id] = "starting"
        _google_auth_messages[user.id] = "Opening Chrome for Google sign-in."
        profile_dir = bot_profile_dir(user.id)
        profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            process_options = {"start_new_session": True} if os.name != "nt" else {}
            process = subprocess.Popen(
                [sys.executable, "-m", "app.bot_login", "--profile-dir", str(profile_dir)],
                cwd=BACKEND_DIR,
                **process_options,
            )
            _google_auth_processes[user.id] = process
            _google_auth_started_at[user.id] = time.monotonic()
            _google_auth_states[user.id] = "authenticating"
            _google_auth_messages[user.id] = "Sign-in in progress. Complete the prompts in the Chrome window."
            _set_browser_ticket(response, user.id)
        except OSError as exc:
            _google_auth_owner = None
            set_profile_auth_in_progress(user.id, False)
            _google_auth_processes.pop(user.id, None)
            _google_auth_started_at.pop(user.id, None)
            _google_auth_states[user.id] = "error"
            _google_auth_messages[user.id] = f"Could not open Google sign-in: {exc}"
            return {"status": "error", "message": _google_auth_messages[user.id]}

    threading.Thread(
        target=_watch_google_auth_process,
        args=(user.id, process),
        daemon=True,
        name="google-meet-auth",
    ).start()
    return {
        "status": "authenticating",
        "message": "Sign-in in progress. Complete the prompts in the Chrome window.",
    }


def _set_browser_ticket(response: Response, user_id: int) -> None:
    response.set_cookie(
        key="mr_browser_ticket",
        value=make_browser_ticket(user_id),
        max_age=20 * 60,
        httponly=True,
        secure=os.environ["MR_COOKIE_SECURE"] == "1",
        samesite="strict",
        path="/api/google-meet-auth/desktop",
    )


@app.get("/api/google-meet-auth/desktop-authorize")
def authorize_browser_view(request: Request):
    """Nginx auth_request endpoint; only the active sign-in owner gets the noVNC view."""
    ticket = request.cookies.get("mr_browser_ticket", "")
    user_id = browser_ticket_user_id(ticket)
    if user_id is None:
        raise HTTPException(401, "Browser sign-in access expired")
    _refresh_google_auth_process(user_id)
    with _google_auth_lock:
        process = _google_auth_processes.get(user_id)
        allowed = (
            _google_auth_owner == user_id
            and _google_auth_states.get(user_id) == "authenticating"
            and process is not None
            and process.poll() is None
        )
    if not allowed:
        raise HTTPException(403, "This browser sign-in is no longer active")
    return Response(status_code=204)


@app.post("/api/auth/logout")
def logout(response: Response, request: Request):
    """Revoke the temporary browser view and close any unfinished sign-in process."""
    global _google_auth_owner
    user_id = browser_ticket_user_id(request.cookies.get("mr_browser_ticket", ""))
    if user_id is not None:
        with _google_auth_lock:
            process = _google_auth_processes.get(user_id)
            if _google_auth_owner == user_id and process is not None and process.poll() is None:
                if os.name == "nt":
                    process.terminate()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
    response.delete_cookie(
        key="mr_browser_ticket",
        path="/api/google-meet-auth/desktop",
        secure=os.environ["MR_COOKIE_SECURE"] == "1",
        httponly=True,
        samesite="strict",
    )
    return {"ok": True}


# ---------- agents ----------
class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    mode: Mode
    role: str = Field(min_length=1, max_length=200)
    instructions: str = Field("", max_length=8000)


def agent_out(a: Agent, db: DB) -> dict:
    return {
        "id": a.id, "name": a.name, "mode": a.mode, "role": a.role,
        "instructions": a.instructions, "doc_name": a.doc_name,
        "doc_chars": len(a.doc_text or ""), "created_at": iso(a.created_at),
        "doc_indexed": db.query(PdfChunk.id).filter(
            PdfChunk.user_id == a.user_id, PdfChunk.agent_id == a.id
        ).first() is not None,
    }


def own_agent(db: DB, user: User, agent_id: int) -> Agent:
    a = db.get(Agent, agent_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404, "Agent not found")
    return a


@app.get("/api/agents")
def list_agents(user: User = Depends(current_user), db: DB = Depends(get_db)):
    rows = db.query(Agent).filter(Agent.user_id == user.id).order_by(Agent.created_at.desc()).all()
    return [agent_out(a, db) for a in rows]


@app.post("/api/agents", status_code=201)
def create_agent(body: AgentIn, user: User = Depends(current_user), db: DB = Depends(get_db)):
    a = Agent(user_id=user.id, **body.model_dump())
    db.add(a)
    db.commit()
    return agent_out(a, db)


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    return agent_out(own_agent(db, user, agent_id), db)


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: int, body: AgentIn, user: User = Depends(current_user), db: DB = Depends(get_db)):
    a = own_agent(db, user, agent_id)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    db.commit()
    return agent_out(a, db)


@app.delete("/api/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    a = own_agent(db, user, agent_id)
    busy = db.query(Meeting).filter(Meeting.agent_id == a.id, Meeting.status.in_(["scheduled", "running"])).count()
    if busy:
        raise HTTPException(409, f"This agent has {busy} upcoming meeting(s). Cancel them first")
    db.query(Meeting).filter(Meeting.agent_id == a.id).delete()
    db.execute(delete(PdfChunk).where(PdfChunk.user_id == user.id, PdfChunk.agent_id == a.id))
    db.delete(a)
    db.commit()


@app.post("/api/agents/{agent_id}/document")
async def upload_document(
    agent_id: int, file: UploadFile = File(...), user: User = Depends(current_user), db: DB = Depends(get_db)
):
    a = own_agent(db, user, agent_id)
    data = await file.read()
    if not (file.filename or "").lower().endswith(".pdf") or data[:4] != b"%PDF":
        raise HTTPException(422, "Upload a PDF file")
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "The PDF is larger than 10 MB")
    try:
        pages = [(page.extract_text() or "").strip() for page in PdfReader(io.BytesIO(data)).pages]
        text = "\n".join(pages).strip()
    except Exception:
        raise HTTPException(422, "Couldn't read this PDF")
    if not text:
        raise HTTPException(422, "No readable text in this PDF. Scanned documents aren't supported yet")
    # Keep the same bounded text that is stored and indexed.
    remaining = MAX_DOC_CHARS
    bounded_pages = []
    for page in pages:
        bounded_pages.append(page[:remaining])
        remaining -= len(bounded_pages[-1])
        if remaining <= 0:
            break
    # End the document read transaction before waiting on the embedding API.
    db.commit()
    a.doc_name, a.doc_text = file.filename, "\n".join(bounded_pages)
    try:
        await index_pdf(db, user.id, a.id, bounded_pages)
    except Exception as exc:
        db.rollback()
        raise HTTPException(503, f"Could not index this PDF for semantic search: {exc}")
    db.commit()
    return agent_out(a, db)


@app.delete("/api/agents/{agent_id}/document")
def remove_document(agent_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    a = own_agent(db, user, agent_id)
    a.doc_name = a.doc_text = None
    db.execute(delete(PdfChunk).where(PdfChunk.user_id == user.id, PdfChunk.agent_id == agent_id))
    db.commit()
    return agent_out(a, db)


# ---------- meetings ----------
class MeetingIn(BaseModel):
    title: str = Field("", max_length=120)
    meeting_url: str
    start_at: datetime  # must carry a timezone offset (the UI sends UTC "Z")
    duration_minutes: int = Field(ge=5, le=240)
    specific_instructions: str = Field("", max_length=4000)
    behavior: Literal["active", "listen_only"] = "active"

    @field_validator("meeting_url")
    @classmethod
    def check_url(cls, v: str) -> str:
        v = v.strip()
        if not MEET_URL.match(v):
            raise ValueError("Enter a Google Meet link like https://meet.google.com/abc-defg-hij")
        return v


class ScheduleIn(BaseModel):
    agent_id: int
    items: list[MeetingIn] = Field(min_length=1, max_length=20)


def meeting_out(m: Meeting, agent: Agent | None) -> dict:
    live = None
    if m.status == "running" and m.session_id and (s := store.get(m.session_id)):
        live = s.to_dict()
    report = dict(m.report) if m.report else None
    if report and report.get("transcript") and not report.get("summary") and not report.get("summary_status"):
        report["summary_status"] = "pending"
    return {
        "id": m.id, "agent_id": m.agent_id, "agent_name": agent.name if agent else "Deleted agent",
        "agent_mode": agent.mode if agent else "general", "title": m.title, "meeting_url": m.meeting_url,
        "start_at": iso(m.start_at), "end_at": iso(m.start_at + timedelta(minutes=m.duration_minutes)),
        "duration_minutes": m.duration_minutes, "specific_instructions": m.specific_instructions,
        "behavior": m.behavior, "status": m.status, "exit_reason": m.exit_reason,
        "log": m.log or [], "live": live, "report": report,
    }


def _end(start: datetime, minutes: int) -> datetime:
    return start + timedelta(minutes=minutes)


def own_meeting(db: DB, user: User, meeting_id: int) -> Meeting:
    m = db.get(Meeting, meeting_id)
    if not m or m.user_id != user.id:
        raise HTTPException(404, "Meeting not found")
    return m


@app.get("/api/meetings")
def list_meetings(user: User = Depends(current_user), db: DB = Depends(get_db)):
    agents = {a.id: a for a in db.query(Agent).filter(Agent.user_id == user.id).all()}
    rows = db.query(Meeting).filter(Meeting.user_id == user.id).order_by(Meeting.start_at).all()
    return [meeting_out(m, agents.get(m.agent_id)) for m in rows]


@app.post("/api/meetings", status_code=201)
def schedule_meetings(body: ScheduleIn, user: User = Depends(current_user), db: DB = Depends(get_db)):
    agent = own_agent(db, user, body.agent_id)
    if agent.mode not in ("interviewer", "business"):
        raise HTTPException(409, "Expert mode is coming soon")
    if agent.mode == "business" and not agent.doc_text:
        raise HTTPException(409, "Add a business PDF before scheduling this agent")
    now = utcnow()
    spans: list[tuple[datetime, datetime]] = []
    for i, it in enumerate(body.items):
        if it.start_at.tzinfo is None:
            raise HTTPException(422, detail={"index": i, "message": "Start time needs a timezone"})
        start = it.start_at.astimezone(timezone.utc).replace(tzinfo=None)
        end = _end(start, it.duration_minutes)
        if end <= now:
            raise HTTPException(422, detail={"index": i, "message": "This meeting is already over. Pick a future time"})
        for j, (s2, e2) in enumerate(spans):
            if start < e2 and s2 < end:
                raise HTTPException(409, detail={"index": i, "message": f"Overlaps with meeting {j + 1} in this batch"})
        clash = (
            db.query(Meeting)
            .filter(Meeting.user_id == user.id, Meeting.status.in_(["scheduled", "running"]))
            .all()
        )
        for m in clash:
            if start < _end(m.start_at, m.duration_minutes) and m.start_at < end:
                raise HTTPException(
                    409,
                    detail={"index": i, "message": f'Overlaps with "{m.title}" ({m.start_at:%d %b %H:%M} UTC)'},
                )
        spans.append((start, end))

    created = []
    for it, (start, _) in zip(body.items, spans):
        behavior = it.behavior
        m = Meeting(
            user_id=user.id, agent_id=agent.id, title=it.title.strip() or f"{agent.name} meeting",
            meeting_url=it.meeting_url, start_at=start, duration_minutes=it.duration_minutes,
            specific_instructions=it.specific_instructions, behavior=behavior,
        )
        db.add(m)
        created.append(m)
    db.commit()
    return [meeting_out(m, agent) for m in created]


@app.get("/api/meetings/{meeting_id}")
def get_meeting(meeting_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    m = own_meeting(db, user, meeting_id)
    return meeting_out(m, db.get(Agent, m.agent_id))


@app.post("/api/meetings/{meeting_id}/cancel")
def cancel_meeting(meeting_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    m = own_meeting(db, user, meeting_id)
    if m.status == "scheduled":
        m.status = "cancelled"
        db.commit()
    elif m.status == "running" and m.session_id and (s := store.get(m.session_id)):
        s.log("Leave requested")
        s.stop.set()  # the runner finalises the meeting once the browser has closed
    else:
        raise HTTPException(409, "This meeting has already finished")
    return meeting_out(m, db.get(Agent, m.agent_id))


@app.get("/api/meetings/{meeting_id}/screenshot")
def screenshot(meeting_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    m = own_meeting(db, user, meeting_id)
    s = store.get(m.session_id) if m.session_id else None
    if not s or not s.screenshot:
        raise HTTPException(404, "No screenshot yet")
    return Response(s.screenshot, media_type="image/jpeg", headers={"Cache-Control": "no-store"})



