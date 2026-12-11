"""Join a Google Meet call, then watch until it ends.

Reliability design (modelled on how Attendee handles Meet):
  * real Chrome on a real/virtual display, automation switches removed (app/browser.py)
  * every failure is a typed reason, split into RETRYABLE and terminal
  * a retry always starts a brand-new browser (fresh profile)
  * "You can't join this video call" is treated as Google blocking an unsigned
    browser: reload once, retry fresh, then escalate to the signed-in bot
    profile (python -m app.bot_login) when one exists
  * host denial / lobby timeout are final: the host decides, we never retry those
  * every attempt leaves debug/<session>-aN.png and .txt for diagnosis

Playwright's sync API runs in a worker thread (one per session).
"""
from __future__ import annotations

import contextlib
import asyncio
import os
import queue
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from .audio_recorder import PulseAudioRecorder, WindowsAudioRecorder
from .agent.graph import create_reply, is_invoked, is_invocation_prefix
from .agent.voice import GeminiTTSSpeaker
from .transcription.gemini_live import GeminiLiveTranscriber
from .participant_tracker import ParticipantTracker

from playwright.sync_api import Page, sync_playwright

from .browser import bot_profile_dir, bot_profile_ready, new_guest_profile_dir, open_context
from .store import Session, _now
from .participant_tracker import ParticipantTracker

DEBUG_DIR = Path(__file__).resolve().parent.parent / "debug"
JOIN_MODE = os.environ["MR_JOIN_MODE"].lower()  # auto | guest | account

RE_JOIN = re.compile(r"^(ask to join|ask to join anyway|join now|join anyway|join the call now)", re.I)
RE_CONTINUE_GUEST = re.compile(r"^continue as guest", re.I)
RE_MUTE = re.compile(r"turn off (microphone|camera)", re.I)
RE_MIC_ON = re.compile(r"turn on microphone", re.I)
RE_NO_MEDIA = re.compile(r"continue without (microphone|camera)", re.I)
RE_DISMISS = re.compile(r"^(got it|dismiss)$", re.I)
RE_LEAVE = re.compile(r"leave call", re.I)

RE_BLOCKED = re.compile(r"can.t join this (video )?(call|meeting)|there is a problem connecting to this video call", re.I)
RE_HOST_DENIED = re.compile(r"(someone|one) (in|on) the call (has )?denied your request|denied your request to join", re.I)
RE_NO_RESPONSE = re.compile(r"no one (has )?responded", re.I)
RE_REMOVED = re.compile(r"removed from the (call|meeting)|you.ve been removed", re.I)
RE_ENDED = re.compile(r"you left the meeting|the meeting has ended|return to home screen|you.ve been removed", re.I)
RE_NOT_FOUND = re.compile(
    r"check your meeting code|invalid video call name|meeting code has expired|meeting code (that )?you entered doesn.t work",
    re.I,
)
RE_LOBBY = re.compile(r"asking to be let in|waiting for someone to let you in|waiting for the host", re.I)
RE_SIGN_IN_PAGE = re.compile(r"^\s*sign in", re.I)

NAME_INPUT = (
    'input[aria-label="Your name"], input[placeholder="Your name"], '
    'input[aria-label="Enter your name"], input[type="text"][aria-label*="name" i]'
)

# Failures where a brand-new browser might succeed.
RETRYABLE = {"blocked_by_google", "prejoin_not_found", "navigation_failed", "join_click_failed", "login_required", "error"}
FAILED_REASONS = RETRYABLE | {
    "not_admitted",
    "lobby_timeout",
    "meeting_not_found",
    "browser_start_failed",
    "profile_busy",
}

_PROFILE_LOCKS: dict[str, threading.Lock] = {}
_PROFILE_LOCKS_LOCK = threading.Lock()


def _profile_lock(profile_dir: str) -> threading.Lock:
    with _PROFILE_LOCKS_LOCK:
        return _PROFILE_LOCKS.setdefault(profile_dir, threading.Lock())


class JoinError(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class Stopped(Exception):
    pass


# --------------------------------------------------------------------------- helpers
def _body(page: Page) -> str:
    try:
        return page.locator("body").inner_text(timeout=2000)
    except Exception:
        return ""


def _has_button(page: Page, name: re.Pattern) -> bool:
    try:
        return page.get_by_role("button", name=name).count() > 0
    except Exception:
        return False


def _click_if_present(page: Page, name: re.Pattern) -> bool:
    loc = page.get_by_role("button", name=name)
    try:
        if loc.count() > 0:
            loc.first.click(timeout=2000)
            return True
    except Exception:
        pass
    return False


def _snapshot(page: Page | None, s: Session) -> None:
    if page is None:
        return
    try:
        s.screenshot = page.screenshot(type="jpeg", quality=60)
    except Exception:
        pass


def _check_stop(s: Session) -> None:
    if s.stop.is_set():
        raise Stopped()


def _on_google_sign_in(page: Page, body: str) -> bool:
    try:
        host = (urlparse(page.url).hostname or "").lower()
    except Exception:
        host = ""
    if host == "accounts.google.com" or host.endswith(".accounts.google.com"):
        return True
    try:
        has_h1 = page.locator("h1").filter(has_text=RE_SIGN_IN_PAGE).count() > 0
    except Exception:
        has_h1 = False
    return bool(has_h1 and "your google account" in body.lower())


def _visible(locator) -> bool:
    try:
        return bool(locator.count()) and bool(locator.is_visible())
    except Exception:
        return False


def _sleep(s: Session, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        _check_stop(s)
        time.sleep(min(0.5, max(0.0, end - time.time())))


# --------------------------------------------------------------------------- prejoin
def _navigate(page: Page, s: Session) -> None:
    last = None
    for attempt in (1, 2):
        _check_stop(s)
        try:
            page.goto(s.meeting_url, wait_until="domcontentloaded", timeout=30_000)
            return
        except Exception as exc:
            last = exc
            s.log(f"Meeting page did not load (try {attempt}/2)", "warn")
            time.sleep(2)
    raise JoinError("navigation_failed", f"Could not open the meeting page: {last}")


def _prejoin(page: Page, s: Session, mode: str = "guest") -> None:
    s.set_status("launching")
    s.log("Opening the meeting link")
    _navigate(page, s)

    deadline = time.time() + 45
    guest_prompt_clicked = False
    name_filled = False
    reloaded = False
    while time.time() < deadline:
        _check_stop(s)
        body = _body(page)

        if RE_NOT_FOUND.search(body):
            raise JoinError("meeting_not_found", "Meet says this meeting code is invalid or expired")
        if _on_google_sign_in(page, body):
            if mode == "account":
                raise JoinError(
                    "login_required",
                    "The saved bot Google session expired. Run `python -m app.bot_login` to sign in again.",
                )
            raise JoinError("login_required", "This meeting requires a signed-in Google account")
        if RE_BLOCKED.search(body):
            if not reloaded:
                reloaded = True
                s.log("Meet showed \"can't join\"; reloading the page once", "warn")
                _sleep(s, 2)
                _navigate(page, s)
                continue
            raise JoinError("blocked_by_google", "Google Meet blocked this browser (\"You can't join this video call\")")

        _click_if_present(page, RE_NO_MEDIA)
        _click_if_present(page, RE_DISMISS)
        if not guest_prompt_clicked and _click_if_present(page, RE_CONTINUE_GUEST):
            guest_prompt_clicked = True
            s.log("Continuing as a guest")

        name_input = page.locator(NAME_INPUT).first
        name_visible = _visible(name_input)
        if name_visible and not name_filled:
            s.set_status("joining")
            s.log(f'Entering display name "{s.display_name}"')
            name_input.fill(s.display_name)
            name_filled = True
            continue

        # Signed-in accounts have no name box, so a join button alone is enough.
        if (name_filled or not name_visible) and _visible(page.get_by_role("button", name=RE_JOIN).first):
            break
        time.sleep(0.7)
    else:
        raise JoinError("prejoin_not_found", "Could not find the Meet join screen")

    s.set_status("joining")
    muted = 0
    mic_enabled = s.behavior == "active"
    if mic_enabled:
        _click_if_present(page, RE_MIC_ON)
    for btn in page.get_by_role("button", name=RE_MUTE).all():
        try:
            label = (btn.get_attribute("aria-label") or btn.inner_text() or "").lower()
            if "microphone" in label and mic_enabled:
                continue
            btn.click(timeout=2000)
            muted += 1
        except Exception:
            pass
    if mic_enabled:
        s.log("Microphone is enabled for invoked replies; camera is off" if muted else "Microphone is enabled for invoked replies")
    else:
        s.log("Microphone and camera are off" if muted else "No mic/camera controls shown, so none are active")

    _snapshot(page, s)
    join_btn = page.get_by_role("button", name=RE_JOIN).first
    try:
        join_btn.wait_for(state="visible", timeout=15_000)
        label = (join_btn.inner_text() or "").strip().lower()
        join_btn.click(timeout=8000)
    except Exception as exc:
        raise JoinError("join_click_failed", f"Could not click the join button: {exc}")
    s.set_status("lobby")
    s.log("Requested to join, waiting for the host to admit us" if "ask" in label else "Joining the call")


# --------------------------------------------------------------------------- watch
def _leave(page: Page, s: Session) -> None:
    if _click_if_present(page, RE_LEAVE):
        s.log("Left the call")




def _watch(page: Page, s: Session) -> str:
    lobby_deadline = time.time() + s.lobby_timeout_s
    call_started: float | None = None
    missing = 0
    last_shot = 0.0
    lobby_logged = False
    rejoin_clicks = 0
    last_rejoin = 0.0

    participant_tracker = ParticipantTracker(
        page=page,
        log=s.log,
        bot_label="Bot",
        bot_names=[s.display_name],
    )
    last_participant_check = 0.0
    last_speaker_check = 0.0
    utterance_start: float | None = None

    transcriber = None
    recorder = None
    speaker_service = None
    reply_queue: queue.Queue[dict | None] = queue.Queue(maxsize=32)
    reply_busy = threading.Event()
    reply_shutdown = threading.Event()
    reply_thread = None
    pending_wake: tuple[str, str, float] | None = None
    interview_state = {"active": False, "turn": 0}
    interview_lock = threading.Lock()
    speech_timer_lock = threading.Lock()
    speech_timer: threading.Timer | None = None
    speech_timer_generation = 0
    audio_started = False
    capture_errors = 0

    def speech_finished():
        nonlocal speech_timer, speech_timer_generation
        with speech_timer_lock:
            speech_timer_generation += 1
            timer = speech_timer
            speech_timer = None
            if timer:
                timer.cancel()
            was_busy = reply_busy.is_set()
            reply_busy.clear()
        if was_busy:
            s.log("Gemini TTS speech finished")
        s.agent_state = "listening"

    def speech_timed_out(generation: int):
        nonlocal speech_timer
        with speech_timer_lock:
            if generation != speech_timer_generation:
                return
            speech_timer = None
            reply_busy.clear()
        s.log("Gemini TTS completion timed out; interviewer is ready for the next turn", "warn")

    def arm_speech_timeout(answer: str):
        nonlocal speech_timer, speech_timer_generation
        delay = min(45.0, max(12.0, len(answer.split()) * 0.5 + 5.0))
        with speech_timer_lock:
            if speech_timer:
                speech_timer.cancel()
            speech_timer_generation += 1
            generation = speech_timer_generation
            speech_timer = threading.Timer(delay, speech_timed_out, args=(generation,))
            speech_timer.daemon = True
            speech_timer.start()

    def cancel_speech_timeout():
        nonlocal speech_timer, speech_timer_generation
        with speech_timer_lock:
            speech_timer_generation += 1
            if speech_timer:
                speech_timer.cancel()
                speech_timer = None

    def on_transcript(event):
        nonlocal utterance_start, pending_wake
        event_type = event.get("type")
        message = event.get("text", "")
        timestamp = event.get("timestamp")

        # Attribute the text to whoever was speaking while it was said: from the first
        # interim of this utterance until now (not just "who is on screen right now").
        now = time.time()
        if event_type in ("interim", "final") and utterance_start is None:
            utterance_start = now
        speaker = (
            participant_tracker.speaker_for(utterance_start, now)
            or participant_tracker.current_speaker
            or "Unknown participant"
        )
        if event_type == "final":
            utterance_start = None

        if event_type == "interim" and message:
            s.add_transcript(
                message,
                speaker=speaker,
                timestamp=timestamp,
                is_final=False,
            )
        elif event_type == "final" and message:
            if s.add_transcript(
                message,
                speaker=speaker,
                timestamp=timestamp,
                is_final=True,
            ):
                s.log(f"Transcript: {message}")
                question = message
                invoked = is_invoked(question, s.agent_name)
                if not invoked and is_invocation_prefix(message, s.agent_name):
                    pending_wake = (speaker, message, now)
                    return
                if pending_wake:
                    wake_speaker, wake_text, wake_time = pending_wake
                    pending_wake = None
                    if speaker == wake_speaker and now - wake_time <= 5:
                        question = f"{wake_text}, {message}"
                        invoked = is_invoked(question, s.agent_name)
                if (
                    speaker in {s.agent_name, "Bot", "Agent"}
                    or s.behavior != "active"
                ):
                    return

                if s.agent_mode == "interviewer":
                    interview_start = False
                    greeting = re.match(
                        r"^\s*(?:hi|hello|hey|good morning|good afternoon|good evening)\b",
                        message,
                        re.I,
                    )
                    with interview_lock:
                        if not interview_state["active"] and greeting:
                            interview_state["active"] = True
                            interview_state["turn"] = 0
                            interview_start = True
                        interview_active = interview_state["active"]
                        interview_turn = interview_state["turn"]
                    if interview_active:
                        if reply_busy.is_set():
                            s.log("Agent is responding; it will continue after this answer", "warn")
                            return
                        item = {
                            "question": message,
                            "speaker": speaker,
                            "interview": True,
                            "interview_turn": interview_turn,
                            "interview_start": interview_start,
                        }
                        try:
                            reply_queue.put_nowait(item)
                            if interview_start:
                                s.log("Interviewer mode started from the participant greeting")
                        except queue.Full:
                            s.log("Interviewer is catching up; this transcript segment was skipped", "warn")
                    return

                if invoked:
                    if reply_busy.is_set():
                        s.log("Agent is responding; wait for its reply before asking another question", "warn")
                        return
                    reply_busy.set()
                    try:
                        reply_queue.put_nowait({"question": question, "speaker": speaker})
                        s.log(f"Agent invoked by {speaker}")
                    except queue.Full:
                        reply_busy.clear()
                        s.log("Agent is busy; skipping this utterance", "warn")
        elif event_type == "assistant" and message:
            if s.add_transcript(
                message,
                speaker=event.get("speaker") or "Agent",
                timestamp=timestamp,
                is_final=True,
            ):
                s.log(f"Agent: {message}")
        elif event_type == "status" and message:
            s.log(message)
        elif event_type == "error" and message:
            s.log(f"Gemini error: {message}", "warn")
        elif event_type == "warning" and message:
            s.log(message, "warn")

    def on_audio(audio_bytes, error):
        nonlocal capture_errors
        if error:
            capture_errors += 1
            s.log(f"Audio capture error: {error}", "warn")
            if transcriber:
                transcriber.handle_interruption()
            return

        capture_errors = 0
        if audio_bytes and transcriber:
            transcriber.submit_audio(audio_bytes)

    try:
        while True:
            t = time.time()
            in_call = _has_button(page, RE_LEAVE)

            if s.stop.is_set():
                if in_call:
                    _leave(page, s)
                return "left_by_user"

            if t - last_shot > 3:
                _snapshot(page, s)
                last_shot = t

            if call_started is None:
                if in_call:
                    call_started = t
                    s.set_status("in_call")
                    s.agent_state = "listening"
                    s.log("Admitted. The agent is in the call")

                    participant_tracker.start()

                    if s.behavior == "active":
                        def speech_error(message: str):
                            s.log(f"Gemini TTS: {message}", "warn")
                            speech_finished()

                        def speech_audio(size: int, rate: int):
                            s.agent_state = "speaking"
                            s.log(f"Gemini TTS audio played ({size} bytes at {rate} Hz)")

                        speaker_service = GeminiTTSSpeaker(
                            on_error=speech_error,
                            on_done=speech_finished,
                            on_audio=speech_audio,
                        )

                        def answer_worker():
                            try:
                                speaker_service.start()
                                s.log("Gemini TTS speech output ready")
                            except Exception as exc:
                                s.log(f"Gemini TTS startup failed: {exc}", "warn")

                            while not s.stop.is_set() and not reply_shutdown.is_set():
                                try:
                                    item = reply_queue.get(timeout=0.5)
                                except queue.Empty:
                                    continue
                                if item is None:
                                    break
                                if item.get("interview"):
                                    # Gemini Live STT can split one answer into several finals.
                                    # Wait briefly for the utterance to settle, then ask once.
                                    last_piece = time.monotonic()
                                    while not reply_shutdown.is_set():
                                        remaining = 1.0 - (time.monotonic() - last_piece)
                                        if remaining <= 0:
                                            break
                                        try:
                                            piece = reply_queue.get(timeout=remaining)
                                        except queue.Empty:
                                            break
                                        if piece is None:
                                            reply_shutdown.set()
                                            break
                                        if piece.get("interview") and piece.get("speaker") == item.get("speaker"):
                                            item["question"] = f"{item['question']} {piece['question']}"
                                            last_piece = time.monotonic()
                                    if reply_shutdown.is_set():
                                        break
                                    if reply_busy.is_set():
                                        continue
                                    reply_busy.set()
                                context = "\n".join(
                                    f"{entry['speaker']}: {entry['text']}"
                                    for entry in s.transcript[-12:]
                                )
                                try:
                                    answer = asyncio.run(create_reply({
                                        "user_id": s.user_id,
                                        "agent_id": s.agent_id,
                                        "has_pdf": s.agent_has_pdf,
                                        "doc_name": s.agent_doc_name,
                                        "agent_name": s.agent_name,
                                        "role": s.agent_role,
                                        "mode": s.agent_mode,
                                        "instructions": s.agent_instructions,
                                        "meeting_instructions": s.meeting_instructions,
                                        "question": item["question"],
                                        "transcript": context,
                                        "interview_active": item.get("interview", False),
                                        "interview_turn": item.get("interview_turn", 0),
                                    }))
                                    if reply_shutdown.is_set():
                                        reply_busy.clear()
                                        break
                                    if not answer:
                                        reply_busy.clear()
                                        continue
                                    if not speaker_service._running:
                                        speaker_service.start()
                                    s.add_transcript(answer, speaker=s.agent_name)
                                    s.log(f"{s.agent_name}: {answer}")
                                    if item.get("interview"):
                                        with interview_lock:
                                            interview_state["turn"] += 1
                                    arm_speech_timeout(answer)
                                    if not speaker_service.speak(answer):
                                        speech_finished()
                                        s.log("Gemini TTS speech was not queued", "warn")
                                except Exception as exc:
                                    reply_busy.clear()
                                    s.log(f"Agent response failed: {exc}", "warn")

                        reply_thread = threading.Thread(
                            target=answer_worker,
                            daemon=True,
                            name=f"agent-replies-{s.meeting_id}",
                        )
                        reply_thread.start()

                    try:
                        transcriber = GeminiLiveTranscriber(
                            on_transcript=on_transcript,
                            meeting_id=s.meeting_id if s.meeting_id is not None else s.id,
                            sample_rate=16000,
                        )
                        transcriber.start()

                        recorder_type = WindowsAudioRecorder if os.name == "nt" else PulseAudioRecorder
                        recorder = recorder_type(
                            on_audio=on_audio,
                            sample_rate=16000,
                            chunk_duration=0.2,
                            log=s.log,
                        )
                        recorder.start()

                        audio_started = True
                        s.log("Live audio transcription started")

                    except Exception as exc:
                        if recorder:
                            with contextlib.suppress(Exception):
                                recorder.stop()
                            recorder = None
                        if transcriber:
                            with contextlib.suppress(Exception):
                                transcriber.stop()
                            transcriber = None
                        s.log(
                            f"Could not start audio transcription: {exc}",
                            "warn"
                        )

                else:
                    body = _body(page)

                    if RE_HOST_DENIED.search(body) or RE_REMOVED.search(body):
                        return "not_admitted"

                    if RE_NO_RESPONSE.search(body):
                        return "lobby_timeout"

                    if RE_BLOCKED.search(body):
                        return "blocked_by_google"

                    if _on_google_sign_in(page, body):
                        return "login_required"

                    if not lobby_logged and RE_LOBBY.search(body):
                        s.log("Waiting room: the host has to let the agent in")
                        lobby_logged = True

                    if (
                        rejoin_clicks < 3
                        and t - last_rejoin > 3
                        and _click_if_present(page, RE_JOIN)
                    ):
                        rejoin_clicks += 1
                        last_rejoin = t
                        s.log("Confirmed a pre-join notice")

                    if t > lobby_deadline or (s.deadline and t > s.deadline):
                        s.log(
                            f"Nobody admitted the agent within "
                            f"{s.lobby_timeout_s // 60} min",
                            "warn"
                        )
                        return "lobby_timeout"

            else:
                if in_call:
                    missing = 0
                else:
                    missing += 1
                    if missing >= 3 or RE_ENDED.search(_body(page)):
                        return "call_ended"

                if t - last_speaker_check >= 0.4:
                    participant_tracker.poll_active_speaker()
                    last_speaker_check = t

                if t - last_participant_check >= 3:
                    participant_tracker.poll()
                    last_participant_check = t

                if (
                    t - call_started > s.max_duration_s
                    or (s.deadline and t > s.deadline)
                ):
                    s.log("Maximum duration reached, leaving", "warn")
                    _leave(page, s)
                    return "max_duration"

            time.sleep(0.4 if call_started is not None else 1)

    finally:
        s.log("Stopping meeting audio components")

        if recorder:
            with contextlib.suppress(Exception):
                recorder.stop()

        if transcriber:
            with contextlib.suppress(Exception):
                transcriber.stop()

        reply_shutdown.set()
        cancel_speech_timeout()
        reply_busy.clear()
        if reply_thread and reply_thread.is_alive():
            with contextlib.suppress(queue.Full):
                reply_queue.put_nowait(None)
            reply_thread.join(timeout=2)
        if speaker_service:
            with contextlib.suppress(Exception):
                speaker_service.stop()

        with contextlib.suppress(Exception):
            participant_tracker.stop()

        if audio_started:
            s.log("Live audio transcription stopped")




# --------------------------------------------------------------------------- attempts
def _capture(page: Page | None, s: Session, reason: str) -> None:
    """Keep a screenshot and page text for every failed attempt."""
    if page is None or reason not in FAILED_REASONS:
        return
    stem = DEBUG_DIR / f"{s.id}-a{s.attempt}"
    try:
        DEBUG_DIR.mkdir(exist_ok=True)
        page.screenshot(path=f"{stem}.png")
        with open(f"{stem}.txt", "w", encoding="utf-8") as fh:
            fh.write(f"reason={reason} mode={s.join_mode} url={page.url}\n\n{_body(page)[:3000]}")
    except Exception:
        pass


def _attempt(s: Session, mode: str) -> str:
    """One full browser lifecycle. Returns an exit reason."""
    if mode == "account":
        profile_dir = s.profile_dir or str(bot_profile_dir())
        lock = _profile_lock(profile_dir)
        if not lock.acquire(timeout=60):
            s.log("The bot Google profile is busy with another meeting", "error")
            return "profile_busy"
        temp = False
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
    else:
        profile_dir, temp = new_guest_profile_dir(), True

    page = ctx = None
    reason = "error"
    try:
        try:
            with sync_playwright() as p:
                try:
                    ctx = open_context(p, profile_dir, s.headless, s.log)
                except Exception as exc:
                    s.log(f"Could not start the browser: {exc}", "error")
                    return "browser_start_failed"
                try:
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    page.set_default_timeout(8_000)
                    try:
                        s.log(f"navigator.webdriver = {page.evaluate('navigator.webdriver')}")
                    except Exception:
                        pass
                    _prejoin(page, s, mode)
                    reason = _watch(page, s)
                except Stopped:
                    reason = "left_by_user"
                except JoinError as exc:
                    reason = exc.reason
                    s.log(str(exc), "error")
                except Exception as exc:  # selector drift, browser crash
                    reason = "error"
                    s.log(f"Unexpected error: {type(exc).__name__}: {exc}", "error")
                finally:
                    _capture(page, s, reason)
                    _snapshot(page, s)
                    with contextlib.suppress(Exception):
                        ctx.close()
        except Exception as exc:
            s.log(f"Browser runtime error: {exc}", "error")
            reason = "browser_start_failed" if ctx is None else "error"
    finally:
        if mode == "account":
            lock.release()
        if temp:
            shutil.rmtree(profile_dir, ignore_errors=True)
    return reason


def _plan(mode: str, have_profile: bool) -> list[str]:
    """Browser kinds to try, in order. Each entry is a fresh browser."""
    if mode == "guest":
        return ["guest", "guest", "guest"]
    if mode == "account":
        return ["account", "account"]
    return ["account", "guest"] if have_profile else ["guest", "guest", "guest"]


def run_session(s: Session) -> None:
    """Thread target. Always ends with the session finished and browsers closed."""
    s.started_at = _now()
    profile_ready = bot_profile_ready()
    if s.profile_dir:
        profile_ready = (
            (Path(s.profile_dir) / "Default").is_dir()
            or (Path(s.profile_dir) / "Local State").is_file()
        )
    plan = _plan(JOIN_MODE, profile_ready)
    s.log(f"Join mode: {JOIN_MODE} ({len(plan)} attempts max)")
    reason = "error"
    i = 0
    while i < len(plan):
        if s.stop.is_set():
            reason = "left_by_user"
            break
        if i > 0 and s.deadline and time.time() >= s.deadline:
            s.log("Scheduled time is over; not retrying", "warn")
            break
        mode = plan[i]
        s.attempt, s.join_mode = i + 1, mode
        s.log(f"Join attempt {i + 1}/{len(plan)} with a fresh {mode} browser")
        reason = _attempt(s, mode)
        if reason not in RETRYABLE:
            break
        if reason == "login_required":  # only a signed-in profile can fix this
            nxt = next((j for j in range(i + 1, len(plan)) if plan[j] == "account"), None)
            if nxt is None:
                if mode != "account" and not profile_ready:
                    s.log("Meeting needs a Google account. Run `python -m app.bot_login` once to enable it", "warn")
                break
            i = nxt
        else:
            i += 1
        if i < len(plan):
            s.log(f"Attempt failed ({reason}); retrying with a fresh browser", "warn")
            try:
                _sleep(s, 3 * i)
            except Stopped:
                reason = "left_by_user"
                break

    s.finish("failed" if reason in FAILED_REASONS else "ended", reason)
    s.log(f"Session finished ({reason})")
