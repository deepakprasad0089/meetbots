
from datetime import datetime, timezone


class ParticipantTracker:
    def __init__(self, page, log):
        self.page = page
        self.log = log
        self.participants = set()
        self.events = []
        self.current_speaker: str | None = None
        self._last_caption_text: str | None = None
        self._last_caption_at: float = 0.0

    def poll_active_speaker(self):
        """Best-effort read of the active speaker name from visible Meet captions."""
        try:
            if self._last_caption_at:
                age = datetime.now().timestamp() - self._last_caption_at
                if age > 15:
                    self.current_speaker = None

            text = self.page.evaluate(
                """
                () => {
                    const candidates = Array.from(document.querySelectorAll(
                        '[aria-live="polite"], [role="region"], [data-captions], ' +
                        '[class*="caption" i], [class*="subtitle" i]'
                    ));
                    for (const candidate of candidates) {
                        const value = (candidate.innerText || '').trim();
                        if (value && value.length <= 3000) return value;
                    }
                    return '';
                }
                """
            )
            if not text:
                return

            lines = [line.strip() for line in str(text).splitlines() if line.strip()]
            if len(lines) < 2:
                return

            candidate = lines[-2]
            caption_text = lines[-1]
            candidate = candidate.replace(":", "").strip()
            if caption_text == self._last_caption_text:
                return
            self._last_caption_text = caption_text
            self._last_caption_at = datetime.now().timestamp()

            if len(candidate) <= 100 and candidate not in {
                "Captions",
                "Turn on captions",
                "Turn off captions",
            }:
                if self.participants:
                    exact = [name for name in self.participants if name == candidate]
                    contains = [
                        name for name in sorted(self.participants, key=len, reverse=True)
                        if name and name in candidate
                    ]
                    if exact:
                        self.current_speaker = exact[0]
                        self.log(f"Active Meet participant: {exact[0]}")
                    elif contains:
                        self.current_speaker = contains[0]
                        self.log(f"Active Meet participant: {contains[0]}")
                    else:
                        self.current_speaker = candidate
                        self.log(f"Active Meet participant: {candidate}")
                else:
                    self.current_speaker = candidate
                    self.log(f"Active Meet participant: {candidate}")
        except Exception as exc:
            self.log(f"Active-speaker tracking error: {exc}", "warn")

    def poll(self):
        """Read participant names and detect joins/leaves."""

        try:
            # We'll validate this selector against the actual Meet UI.
            locator = self.page.locator('[role="listitem"]')

            if locator.count() == 0:
                return

            names = locator.all_inner_texts()

            current = {
                name.strip()
                for name in names
                if name.strip()
            }

            # An empty result can mean the panel is closed or
            # the selector is incorrect. Don't mark everyone as left.
            if not current:
                return

            joined = current - self.participants
            left = self.participants - current

            for name in joined:
                self._record("joined", name)

            for name in left:
                self._record("left", name)

            self.participants = current

        except Exception as exc:
            self.log(
                f"Participant tracking error: {exc}",
                "warn"
            )

    def _record(self, event_type, name):
        event = {
            "type": event_type,
            "name": name,
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat()
        }

        self.events.append(event)

        self.log(
            f"Participant {event_type}: {name}"
        )

    def start(self):
        try:
            for name in ("Turn on captions", "CC", "Captions"):
                button = self.page.get_by_role("button", name=name)
                if button.count():
                    button.first.click(timeout=3000)
                    break
        except Exception as exc:
            self.log(f"Could not enable captions: {exc}", "warn")
        self.log("Participant tracker started")

    def stop(self):
        self.log("Participant tracker stopped")
