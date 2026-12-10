"""Chrome launch helpers for the Meet joiner.

Why: Playwright's bundled Chromium starts with ``--enable-automation`` and
exposes ``navigator.webdriver``. Google then shows "You can't join this video
call" or refuses sign-in. Attendee (attendee-labs/attendee) avoids this by using
real Chrome on a real (virtual) display with the automation switches removed.
We do the same. None of this bypasses the lobby or host admission.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Callable

from playwright.sync_api import BrowserContext, Playwright

Log = Callable[..., None]


def bot_profile_dir() -> Path:
    """Persistent Chrome profile for the dedicated bot Google account."""
    override = os.environ.get("MR_BOT_PROFILE_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return root / "MeetingRepresentative" / "BotProfile"
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return root / "meeting-representative" / "bot-profile"


def bot_profile_ready() -> bool:
    """True once ``python -m app.bot_login`` has created the profile."""
    d = bot_profile_dir()
    return (d / "Default").is_dir() or (d / "Local State").is_file()


def new_guest_profile_dir() -> str:
    return tempfile.mkdtemp(prefix="mr-guest-")


def launch_args() -> list[str]:
    args = [
        "--disable-blink-features=AutomationControlled",
        "--use-fake-device-for-media-stream",  # a mic/camera exists, so Meet shows normal controls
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
