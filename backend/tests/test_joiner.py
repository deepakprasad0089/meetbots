import threading
import unittest
from unittest.mock import Mock, patch

from app import joiner, main
from app.participant_tracker import ParticipantTracker
from app.store import Session


def make_session(**kw):
    base = dict(
        meeting_url="https://meet.google.com/abc-defg-hij",
        display_name="Test Agent",
        lobby_timeout_s=60,
        max_duration_s=60,
        headless=True,
    )
    base.update(kw)
    return Session(**base)


class PrejoinTests(unittest.TestCase):
    def test_continues_as_guest_before_filling_display_name(self):
        state = {"guest_clicked": False}
        name_input = Mock()
        name_input.first = name_input
        name_input.count.side_effect = lambda: int(state["guest_clicked"])
        name_input.is_visible.return_value = True

        guest_button = Mock()
        guest_button.first = guest_button
        guest_button.count.return_value = 1
        guest_button.click.side_effect = lambda *a, **k: state.update(guest_clicked=True)

        join_button = Mock()
        join_button.first = join_button
        join_button.inner_text.return_value = "Join now"
        join_button.is_visible.return_value = True

        def get_by_role(role, name):
            if name.search("Continue as guest →"):
                return guest_button
            if name.search("Join now"):
                return join_button
            if name is joiner.RE_MUTE:
                controls = Mock()
                controls.all.return_value = []
                return controls
            absent = Mock()
            absent.count.return_value = 0
            return absent

        body = Mock()
        body.inner_text.return_value = ""
        page = Mock()
        page.url = "https://meet.google.com/abc-defg-hij"
        page.locator.side_effect = lambda sel: name_input if sel == joiner.NAME_INPUT else body
        page.get_by_role.side_effect = get_by_role

        s = make_session()
        joiner._prejoin(page, s)

        guest_button.click.assert_called_once_with(timeout=2000)
        name_input.fill.assert_called_once_with("Test Agent")
        join_button.click.assert_called_once_with(timeout=8000)
        self.assertEqual(s.status, "lobby")


class ClassificationTests(unittest.TestCase):
    def test_blocked_is_not_host_denial(self):
        blocked = "You can't join this video call\nReturn to home screen"
        denied = "Someone in the call denied your request to join"
        self.assertTrue(joiner.RE_BLOCKED.search(blocked))
        self.assertFalse(joiner.RE_HOST_DENIED.search(blocked))
        self.assertTrue(joiner.RE_HOST_DENIED.search(denied))
        self.assertFalse(joiner.RE_BLOCKED.search(denied))
        self.assertTrue(joiner.RE_BLOCKED.search("You can’t join this video call"))  # curly apostrophe

    def test_retryable_vs_final(self):
        for r in ("blocked_by_google", "prejoin_not_found", "navigation_failed"):
            self.assertIn(r, joiner.RETRYABLE)
        for r in ("not_admitted", "lobby_timeout", "meeting_not_found"):
            self.assertNotIn(r, joiner.RETRYABLE)
            self.assertIn(r, joiner.FAILED_REASONS)

    def test_plans(self):
        self.assertEqual(joiner._plan("auto", False), ["guest", "guest", "guest"])
        self.assertEqual(joiner._plan("auto", True), ["guest", "guest", "account"])
        self.assertEqual(joiner._plan("account", True), ["account", "account"])
        self.assertEqual(joiner._plan("guest", True)[0], "guest")


class GoogleMeetAuthTests(unittest.TestCase):
    def setUp(self):
        main._google_auth_processes.clear()
        main._google_auth_states.clear()
        main._google_auth_messages.clear()

    def test_status_needs_login_without_profile(self):
        with patch("app.main.bot_profile_ready", return_value=False):
            status = main.google_meet_auth_status(Mock(id=42))
        self.assertEqual(status["status"], "needs_login")

    def test_status_connected_with_profile(self):
        with patch("app.main.bot_profile_ready", return_value=True):
            status = main.google_meet_auth_status(Mock(id=42))
        self.assertEqual(status["status"], "connected")

    def test_login_launches_bot_login_process(self):
        process = Mock()
        process.poll.return_value = None
        thread = Mock()

        with patch("app.main.subprocess.Popen", return_value=process) as popen, \
             patch("app.main.threading.Thread", return_value=thread):
            status = main.start_google_meet_auth(Mock(id=42))

        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertIn("app.bot_login", args[0])
        self.assertIn("--profile-dir", args[0])
        self.assertEqual(kwargs["cwd"], main.BACKEND_DIR)
        thread.start.assert_called_once()
        self.assertEqual(status["status"], "authenticating")


@patch("app.joiner._sleep", lambda *a, **k: None)
class RetryTests(unittest.TestCase):
    def run_with(self, reasons, have_profile=False, mode="auto"):
        s = make_session()
        calls = []

        def fake_attempt(sess, m):
            calls.append(m)
            return reasons[len(calls) - 1]

        with patch("app.joiner._attempt", side_effect=fake_attempt), \
             patch("app.joiner.bot_profile_ready", return_value=have_profile), \
             patch("app.joiner.JOIN_MODE", mode):
            joiner.run_session(s)
        return s, calls

    def test_blocked_then_success_retries_with_fresh_browser(self):
        s, calls = self.run_with(["blocked_by_google", "call_ended"])
        self.assertEqual(calls, ["guest", "guest"])
        self.assertEqual(s.exit_reason, "call_ended")
        self.assertEqual(s.status, "ended")

    def test_blocked_twice_escalates_to_bot_account(self):
        s, calls = self.run_with(["blocked_by_google", "blocked_by_google", "call_ended"], have_profile=True)
        self.assertEqual(calls, ["guest", "guest", "account"])
        self.assertEqual(s.exit_reason, "call_ended")

    def test_host_denial_is_never_retried(self):
        s, calls = self.run_with(["not_admitted"], have_profile=True)
        self.assertEqual(calls, ["guest"])
        self.assertEqual(s.status, "failed")

    def test_login_required_jumps_to_account_when_available(self):
        s, calls = self.run_with(["login_required", "call_ended"], have_profile=True)
        self.assertEqual(calls, ["guest", "account"])

    def test_login_required_without_profile_stops(self):
        s, calls = self.run_with(["login_required"], have_profile=False)
        self.assertEqual(calls, ["guest"])
        self.assertEqual(s.exit_reason, "login_required")
        self.assertEqual(s.status, "failed")

    def test_exhausted_retries_report_last_reason(self):
        s, calls = self.run_with(["blocked_by_google"] * 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(s.exit_reason, "blocked_by_google")

    def test_stop_before_start(self):
        s = make_session()
        s.stop.set()
        with patch("app.joiner._attempt") as att:
            joiner.run_session(s)
        att.assert_not_called()
        self.assertEqual(s.exit_reason, "left_by_user")


if __name__ == "__main__":
    unittest.main()
