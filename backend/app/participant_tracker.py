"""Google Meet participant + active-speaker tracking (best effort, DOM based).

Speaker detection works by reading Meet's live captions: whoever owns the newest
caption block is the person currently talking. Every observation is stored with a
timestamp so a transcript segment can be attributed to whoever spoke *while it was
being said* (see ``speaker_for``), not whoever happens to be on screen when the
transcript arrives.

Meet labels the local participant (the bot's own tab) as "You". That is mapped to
``bot_label`` ("Bot" by default).

Threading: ``poll*`` methods use Playwright and must be called from the thread that
owns ``page``. ``speaker_for`` / ``current_speaker`` are safe to call from any thread.
"""
import re
import threading
import time
from collections import Counter, deque
from datetime import datetime, timezone

BOT_LABEL = "Bot"

# Material-icon ligatures leak into innerText as words like "mic_off" / "more_vert".
_ICON_RE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)+$")
_SELF_SUFFIX_RE = re.compile(r"\s*\(\s*you\s*\)\s*$", re.I)
_NOT_NAMES = {
    "captions", "turn on captions", "turn off captions", "jump to bottom",
    "meeting host", "host", "co-host", "presenter", "meeting organizer",
    "contributor", "(you)", "pinned", "mute", "unmute",
}

_CAPTION_JS = """
() => {
  const region = document.querySelector('[role="region"][aria-label="Captions"]')
              || document.querySelector('[role="region"][aria-label*="aption" i]');
  if (!region) return { found: false, items: [], blocks: [], html: '' };
  const txt = el => (el.textContent || '').replace(/\\s+/g, ' ').trim();

  // 1) Structural (preferred): each caption row has an avatar <img>; the speaker is a
  //    <span> and the caption text is the last non-image <div> of that row.
  const items = [], seen = new Set();
  for (const img of region.querySelectorAll('img')) {
    let el = img.parentElement, item = null;
    while (el && el !== region) {
      const hasText = Array.from(el.querySelectorAll('div'))
        .some(d => !d.querySelector('img') && txt(d));
      if (hasText && el.querySelector('span')) { item = el; break; }
      el = el.parentElement;
    }
    if (!item || seen.has(item) || item.querySelectorAll('img').length > 1) continue;
    seen.add(item);
    const spans = Array.from(item.querySelectorAll('span')).map(txt).filter(Boolean).slice(0, 3);
    const divs = Array.from(item.querySelectorAll('div')).filter(d => !d.querySelector('img') && txt(d));
    const text = divs.length ? txt(divs[divs.length - 1]) : '';
    if (spans.length && text && text !== spans[0]) items.push({ spans, text });
  }

  // 2) Fallback: innermost elements that hold >= 2 text lines (name, then text).
  const linesOf = el => (el.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
  const blocks = [];
  if (!items.length) {
    for (const el of region.querySelectorAll('div')) {
      const lines = linesOf(el);
      if (lines.length < 2) continue;
      let deeper = false;
      for (const child of el.children) {
        if (linesOf(child).length >= 2) { deeper = true; break; }
      }
      if (!deeper) blocks.push(lines);
    }
  }
  return {
    found: true,
    items: items.slice(-3),
    blocks: blocks.slice(-4),
    html: region.outerHTML.slice(0, 1800),
  };
}
"""

_PARTICIPANTS_JS = """
() => {
  const scoped = document.querySelectorAll(
    '[role="list"][aria-label*="articipant" i] [role="listitem"]'
  );
  const items = scoped.length ? scoped : document.querySelectorAll('[role="listitem"]');
  return Array.from(items).map(el => el.innerText || '').filter(Boolean);
}
"""


_DIAG_JS = """
() => {
  const attr = (el, a) => (el.getAttribute(a) || '').slice(0, 60);
  const regions = Array.from(document.querySelectorAll('[role="region"]'))
    .map(el => attr(el, 'aria-label')).slice(0, 12);
  const captionish = Array.from(document.querySelectorAll('[aria-label]'))
    .filter(el => /caption|subtitle/i.test(el.getAttribute('aria-label')))
    .map(el => el.tagName.toLowerCase() + '[' + (el.getAttribute('role') || '') + ']: ' + attr(el, 'aria-label'))
    .slice(0, 12);
  const live = document.querySelectorAll('[aria-live]').length;
  const avatars = document.querySelectorAll('img[src*="googleusercontent"]').length;
  return {
    url: location.pathname.slice(0, 40),
    regions, captionish, ariaLive: live, avatarImgs: avatars,
    buttons: document.querySelectorAll('button').length,
  };
}
"""


def _is_noise(line: str) -> bool:
    low = line.strip().lower()
    return not low or low in _NOT_NAMES or bool(_ICON_RE.match(low))


class ParticipantTracker:
    def __init__(self, page, log, *, bot_label: str = BOT_LABEL, bot_names=None):
        self.page = page
        self.log = log
        self.bot_label = bot_label
        # Names the bot may appear under (its own display name). "You" is always the bot.
        self.bot_names = {n.strip().lower() for n in (bot_names or []) if n and n.strip()}

        self.participants = set()
        self.events = []

        self._lock = threading.Lock()
        self._observations: deque[tuple[float, str]] = deque(maxlen=600)
        self._last_block_key: tuple[str, str] | None = None
        self._last_name: str | None = None

        self._captions_missing = 0
        self._empty_blocks = 0
        self._dumped_debug = False
        self._logged_region = False
        self._last_enable_attempt = 0.0
        self._enable_attempts = 0
        self._captions_on_confirmed = False

    # ------------------------------------------------------------------ names
    def normalize_name(self, raw: str) -> str | None:
        """Clean a raw Meet label. Returns None if it is not a name, bot_label if it is the bot."""
        lines = [ln.strip() for ln in str(raw or "").splitlines() if ln.strip()]
        is_self = any(ln.lower() in ("you", "(you)") for ln in lines)

        name = next((ln for ln in lines if not _is_noise(ln) and ln.lower() != "you"), None)
        if name is None:
            return self.bot_label if is_self else None

        if _SELF_SUFFIX_RE.search(name):
            is_self = True
            name = _SELF_SUFFIX_RE.sub("", name).strip()
        if name.lower() == "you" or name.lower() in self.bot_names:
            is_self = True

        if is_self:
            return self.bot_label
        return name[:100] or None

    # --------------------------------------------------------------- captions
    @property
    def current_speaker(self) -> str | None:
        """Most recent speaker seen within the last few seconds (any thread)."""
        with self._lock:
            if self._observations and time.time() - self._observations[-1][0] <= 5:
                return self._observations[-1][1]
        return None

    def speaker_for(self, start: float | None, end: float | None = None) -> str | None:
        """Who was speaking between ``start`` and ``end`` (epoch seconds)?

        Picks the name seen most often in the window (ties -> most recent). If nothing
        was observed there, falls back to the latest speaker seen in the last 6 s.
        """
        end = end or time.time()
        start = start if start is not None else end - 3
        with self._lock:
            obs = list(self._observations)
        # Captions and interim transcripts lag the audio by a similar amount, so only a
        # tiny look-back is needed; a large one lets the previous speaker bleed into a
        # short reply at a hand-off.
        window = [name for ts, name in obs if start - 0.25 <= ts <= end]
        if window:
            counts = Counter(window)
            best = max(counts.values())
            for name in reversed(window):
                if counts[name] == best:
                    return name
        if obs and end - obs[-1][0] <= 6:
            return obs[-1][1]
        return None

    def poll_active_speaker(self):
        """Read the newest caption block and record who owns it. Call every ~0.5 s."""
        try:
            data = self.page.evaluate(_CAPTION_JS)
        except Exception as exc:
            self.log(f"Active-speaker tracking error: {exc}", "warn")
            return

        if not data or not data.get("found"):
            self._captions_missing += 1
            # Captions may be off (or never got turned on): retry roughly every 10 s.
            if time.time() - self._last_enable_attempt > 10:
                self._enable_captions()
            # Meet may not render the panel until someone speaks, so wait before alarming.
            if self._captions_missing in (40, 200):
                self.log(
                    "Captions panel not found yet; speaker names unavailable "
                    "(captions off, or nobody has spoken?)",
                    "warn",
                )
                self._log_diagnostics()
            return
        self._captions_missing = 0

        name = text = None
        for item in reversed(data.get("items") or []):
            for span in item.get("spans") or []:
                candidate = self.normalize_name(span)
                if candidate:
                    name, text = candidate, item.get("text") or ""
                    break
            if name:
                break
        if name is None:
            for block in reversed(data.get("blocks") or []):
                lines = [ln for ln in block if not _ICON_RE.match(ln.strip().lower())]
                if len(lines) < 2:
                    continue
                candidate = self.normalize_name(lines[0])
                if candidate:
                    name, text = candidate, " ".join(lines[1:])
                    break

        if not self._logged_region:
            self._logged_region = True
            self.log("Meet captions region found")

        if name is None:
            self._empty_blocks += 1
            if self._empty_blocks == 30 and not self._dumped_debug:
                self._dumped_debug = True
                self.log(
                    "Captions found but no speaker parsed. Region HTML: "
                    f"{str(data.get('html'))!r}",
                    "warn",
                )
            return
        self._empty_blocks = 0

        # Only count it as "speaking now" when the caption text actually changed.
        # Meet leaves the last caption on screen for a few seconds after someone stops.
        key = (name, text)
        if key == self._last_block_key:
            return
        self._last_block_key = key

        with self._lock:
            self._observations.append((time.time(), name))
        if name != self._last_name:
            self._last_name = name
            self.log(f"Active Meet participant: {name}")

    # ------------------------------------------------------------ participants
    def poll(self):
        """Read participant names and detect joins/leaves (needs People panel contents in DOM)."""
        try:
            raw_items = self.page.evaluate(_PARTICIPANTS_JS)
            current = set()
            for raw in raw_items or []:
                name = self.normalize_name(raw)
                if name:
                    current.add(name)

            # Empty can mean the panel is closed or the selector missed: don't mark everyone as left.
            if not current:
                return

            for name in sorted(current - self.participants):
                self._record("joined", name)
            for name in sorted(self.participants - current):
                self._record("left", name)
            self.participants = current
        except Exception as exc:
            self.log(f"Participant tracking error: {exc}", "warn")

    def _record(self, event_type, name):
        event = {
            "type": event_type,
            "name": name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self.events.append(event)
        self.log(f"Participant {event_type}: {name}")

    # --------------------------------------------------------------- lifecycle
    def _log_diagnostics(self):
        """Log what the page actually exposes, so selectors can be fixed from real data."""
        try:
            self.log(f"Meet page diagnostics: {self.page.evaluate(_DIAG_JS)}", "warn")
        except Exception as exc:
            self.log(f"Diagnostics failed: {exc}", "warn")

    def _enable_captions(self) -> bool:
        """Make sure Meet captions are on. Never toggles them off: it only clicks a control
        whose label says 'Turn on'. (A plain name='Captions' match would also hit
        'Turn off captions'.) Returns True if captions are on or were just turned on."""
        self._last_enable_attempt = time.time()
        self._enable_attempts += 1
        verbose = self._enable_attempts <= 3
        try:
            buttons = self.page.locator('button[aria-label*="aptions" i]')
            n = buttons.count()
            for i in range(n):
                label = (buttons.nth(i).get_attribute("aria-label") or "").lower()
                if verbose:
                    self.log(f"Captions control found: {label!r}")
                if "turn off" in label:
                    self._captions_on_confirmed = True
                    return True  # already on
                if "turn on" in label:
                    buttons.nth(i).click(timeout=3000)
                    self._captions_on_confirmed = True
                    self.log("Turned on Meet captions")
                    return True
            if verbose and n == 0:
                self.log("No captions button in the call toolbar; trying the More options menu")

            # Narrow windows hide it under "More options".
            if n == 0:
                more = self.page.get_by_role("button", name="More options")
                if more.count():
                    more.first.click(timeout=3000)
                    time.sleep(0.4)
                    items = self.page.get_by_role("menuitem", name=re.compile("captions", re.I))
                    if items.count():
                        label = (items.first.inner_text() or "").lower()
                        if "turn off" in label:
                            self.page.keyboard.press("Escape")
                            self._captions_on_confirmed = True
                            return True
                        items.first.click(timeout=3000)
                        self._captions_on_confirmed = True
                        self.log("Turned on Meet captions (via More options)")
                        return True
                    self.page.keyboard.press("Escape")
        except Exception as exc:
            self.log(f"Could not enable captions: {exc}", "warn")
        return False

    def start(self):
        self._enable_captions()
        self.log("Participant tracker started")

    def stop(self):
        self.log("Participant tracker stopped")