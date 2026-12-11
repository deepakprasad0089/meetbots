"""One-time sign-in for the dedicated bot Google account.

    python -m app.bot_login            # opens real Chrome; sign in by hand (password + MFA)
    python -m app.bot_login --check    # verifies the saved session without a window

Use a separate Google account for the bot, not your personal one. The password is
typed into Google's own page; this app never reads or stores it. The browser profile
holds the session cookies, so keep it on a private local disk (see MR_BOT_PROFILE_DIR).
Stop the backend first: Chrome allows only one process per profile.
"""
from __future__ import annotations

import sys
import time
import argparse
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

from .browser import bot_profile_dir, open_context

MEET_HOME = "https://meet.google.com/"


def _has_google_session(ctx) -> bool:
    """Detect the authenticated Google profile cookies without reading their values."""
    try:
        cookies = ctx.cookies()
    except Exception:
        return False
    session_names = {
        "SID", "HSID", "SSID", "APISID", "SAPISID", "LSID",
        "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID", "__Secure-3PAPISID",
    }
    return any(
        cookie.get("name") in session_names and "google.com" in cookie.get("domain", "")
        for cookie in cookies
    )


def _waiting_for_google_challenge(page) -> bool:
    """Do not navigate away while Google is still asking for a password or MFA."""
    try:
        password = page.locator('input[type="password"]')
        if password.count() and password.first.is_visible():
            return True
        body = page.locator("body").inner_text(timeout=1000).lower()
    except Exception:
        return True
    return any(phrase in body for phrase in (
        "2-step verification", "verify it's you", "enter the code", "confirm it's you",
        "choose an account", "couldn't sign you in",
    ))


def _signed_in(ctx, page) -> bool:
    parsed = urlparse(page.url)
    host = (parsed.hostname or "").lower()
    has_session = _has_google_session(ctx)
    if host == "meet.google.com" and has_session:
        return True
    if host != "meet.google.com" and has_session and not _waiting_for_google_challenge(page):
        try:
            page.goto(MEET_HOME, wait_until="domcontentloaded", timeout=20_000)
            host = (urlparse(page.url).hostname or "").lower()
        except Exception:
            return False
    if host != "meet.google.com":
        return False
    try:
        if page.get_by_role("link", name="Sign in").count() or page.get_by_role("button", name="Sign in").count():
            return False
    except Exception:
        return False
    return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Sign in to Google for the meeting bot")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--profile-dir", type=str)
    args = parser.parse_args(argv)
    check = args.check
    profile = Path(args.profile_dir).expanduser() if args.profile_dir else bot_profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    log = lambda msg, level="info": print(f"[{level}] {msg}")
    with sync_playwright() as p:
        ctx = open_context(p, str(profile), headless=check, log=log)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(MEET_HOME, wait_until="domcontentloaded", timeout=45_000)
            time.sleep(2)
            if _signed_in(ctx, page):
                print("Google session verified; closing the sign-in browser and saving the profile.", flush=True)
                return 0
            if check:
                print("Not signed in. Run `python -m app.bot_login` and sign in.")
                return 1
            print("Click 'Sign in' in the browser and finish Google's sign-in (password, MFA).")
            deadline = time.time() + 15 * 60
            while time.time() < deadline:
                for pg in ctx.pages:
                    if _signed_in(ctx, pg):
                        print("Google session verified; closing the sign-in browser and saving the profile.", flush=True)
                        return 0
                time.sleep(1)
            print("Sign-in was not completed within 15 minutes.")
            return 1
        finally:
            ctx.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
