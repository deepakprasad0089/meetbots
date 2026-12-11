"""Chrome launch helpers for the Meet joiner.

Why: Playwright's bundled Chromium starts with ``--enable-automation`` and
exposes ``navigator.webdriver``. Google then shows "You can't join this video
call" or refuses sign-in. Attendee (attendee-labs/attendee) avoids this by using
real Chrome on a real (virtual) display with the automation switches removed.
We do the same. None of this bypasses the lobby or host admission.
"""
from __future__ import annotations

import contextlib
import os
import errno
import re
import socket
import tempfile
import threading
from pathlib import Path
from typing import Callable

from playwright.sync_api import BrowserContext, Playwright

Log = Callable[..., None]
_PROFILE_AUTH_LOCK = threading.Lock()
_PROFILE_AUTH_USERS: set[int] = set()


def set_profile_auth_in_progress(user_id: int, active: bool) -> None:
    with _PROFILE_AUTH_LOCK:
        if active:
            _PROFILE_AUTH_USERS.add(user_id)
        else:
            _PROFILE_AUTH_USERS.discard(user_id)


def profile_auth_in_progress(user_id: int) -> bool:
    with _PROFILE_AUTH_LOCK:
        return user_id in _PROFILE_AUTH_USERS


def bot_profiles_dir() -> Path:
    """Root containing isolated Chrome profiles."""
    override = os.environ.get("MR_BOT_PROFILES_DIR") or os.environ.get("MR_BOT_PROFILE_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return root / "MeetingRepresentative" / "BotProfiles"
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return root / "meeting-representative" / "bot-profiles"


def bot_profile_dir(user_id: int | str | None = None) -> Path:
    """Persistent Chrome profile for one dashboard user, or the legacy default."""
    if user_id is None:
        override = os.environ.get("MR_BOT_PROFILE_DIR")
        if override:
            return Path(override).expanduser()
        return bot_profiles_dir() / "default"
    return bot_profiles_dir() / f"user-{int(user_id)}"


def bot_profile_ready(user_id: int | str | None = None) -> bool:
    """True once ``python -m app.bot_login`` has created the selected profile."""
    d = bot_profile_dir(user_id)
    return (d / "Default").is_dir() or (d / "Local State").is_file()


def new_guest_profile_dir() -> str:
    return tempfile.mkdtemp(prefix="mr-guest-")


def _clear_stale_chrome_lock(user_data_dir: str, log: Log) -> None:
    """Remove Chrome's singleton files only when their recorded owner is gone."""
    if os.name == "nt":
        return

    profile = Path(user_data_dir)
    lock = profile / "SingletonLock"
    if not lock.is_symlink():
        return

    try:
        target = os.readlink(lock)
    except OSError:
        return
    match = re.match(r"^(?P<host>.+)-(?P<pid>\d+)$", Path(target).name)
    if not match:
        return

    owner_host = match.group("host")
    owner_pid = int(match.group("pid"))
    stale = owner_host != socket.gethostname()
    if not stale:
        try:
            os.kill(owner_pid, 0)
            return
        except OSError as exc:
            if exc.errno == errno.ESRCH:
                stale = True
            else:
                return

    if stale:
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            with contextlib.suppress(FileNotFoundError, OSError):
                (profile / name).unlink()
        log("Removed stale Chrome profile lock from a stopped container", "warn")


def launch_args() -> list[str]:
    args = [
        "--disable-blink-features=AutomationControlled",
        "--use-fake-ui-for-media-stream",      # no permission popup
        "--autoplay-policy=no-user-gesture-required",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--password-store=basic",
    ]
    if os.name != "nt":
        args.append("--no-sandbox")
    return args


def open_context(playwright: Playwright, user_data_dir: str, headless: bool, log: Log) -> BrowserContext:
    """Launch real Chrome when installed, else bundled Chromium."""
    _clear_stale_chrome_lock(user_data_dir, log)
    kwargs = dict(
        user_data_dir=user_data_dir,
        headless=headless,
        args=launch_args(),
        ignore_default_args=["--enable-automation"],
        viewport={"width": 1280, "height": 800},
        locale="en-US",
        permissions=["microphone", "camera"],
        accept_downloads=False,
    )
    exe = os.environ.get("MR_BROWSER_EXECUTABLE", "").strip()
    if exe:  # explicit path to a Chrome/Chromium binary
        ctx = playwright.chromium.launch_persistent_context(executable_path=exe, **kwargs)
        log(f"Started browser from MR_BROWSER_EXECUTABLE")
        return ctx
    channel = os.environ.get("MR_BROWSER_CHANNEL", "chrome").strip()
    if channel and channel != "chromium":
        try:
            ctx = playwright.chromium.launch_persistent_context(channel=channel, **kwargs)
            log(f"Started installed browser ({channel})")
            return ctx
        except Exception as exc:
            log(f"Installed '{channel}' not available ({type(exc).__name__}); using bundled Chromium", "warn")
    ctx = playwright.chromium.launch_persistent_context(**kwargs)
    log("Started bundled Chromium (install Chrome for better results: playwright install chrome)", "warn")
    return ctx
