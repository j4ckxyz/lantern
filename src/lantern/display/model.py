"""What the small display knows, kept up to date from the service's events (``docs/local-api.md``).

The display is one more client of ``lantern run``, like the desk's touch screen: it reads the
same ``hello`` snapshot and events, and never talks to Hermes itself.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from .. import config


class Model:
    def __init__(self) -> None:
        self.service = False  # connected to `lantern run`
        self.service_since = time.monotonic()  # when that last changed
        self.state = "connecting"
        self.error = ""
        self.retry_at = 0.0
        self.agent = "Hermes"
        self._profile = "default"
        self._rows: List[Dict[str, Any]] = []
        self.messages: List[Dict[str, Any]] = []
        self.session_id = ""  # the open chat's
        # A fresh chat after a quiet spell (made by the first message), and the one before it.
        self.fresh = False
        self.earlier: Optional[Dict[str, Any]] = None
        # The list of chats (Ctrl+O) while it is on screen: None when it is not, [] while it loads.
        self.chats: Optional[List[Dict[str, Any]]] = None
        self.chats_loading = False
        self.chat_at = 0  # the row chosen in it
        self.turn: Optional[Dict[str, Any]] = None
        self.prompt: Optional[Dict[str, Any]] = None
        self.notice: Optional[Tuple[str, str, float]] = None  # text, level, until (monotonic)
        self.pairing: Optional[Dict[str, Any]] = None
        self.settings: Dict[str, Any] = dict(config.SETTINGS_DEFAULTS)
        self.theme: Dict[str, Any] = {}  # the desk's look (settings.toml's colours, or Hermes's): its accent
        self.widgets: List[Dict[str, Any]] = []  # the lock screen's, from Hermes (src/lantern/widgets.py)
        # Hermes locked the screen (its lock_screen tool): resting until a person touches it or
        # presses a key, whatever else arrives meanwhile. ``locked_off``: dark rather than resting.
        self.locked = False
        self.locked_off = False
        self.activity_at = time.monotonic()  # the last thing worth waking the screen for
        self.prompt_at = 0.0  # when the prompt on screen arrived: its buttons wait a moment first
        # Voice messages: whether the service can take them, and where the current one is.
        self.voice_available = False
        self.voice_error = ""
        self.voice: Dict[str, Any] = {}  # {"id", "state", "since", "level", "error", "until"}
        self.touch = False  # the screen has a working touch panel (the display sets this)
        self.keys = ""  # "button" or "keyboard": what else there is to press (keys.controls)
        self.keyboard = False  # a keyboard is plugged in: the screen takes typing
        self.draft = ""  # what has been typed and not sent yet
        self.mic = False  # and a microphone

    @property
    def controls(self) -> str:
        """How someone answers the screen: ``touch``, ``button``, ``keyboard``, or ``""`` when
        nothing is plugged in to (the screen only shows the conversation)."""
        return "touch" if self.touch else self.keys

    # -- events -------------------------------------------------------------------------------

    def connected(self, up: bool) -> None:
        if up != self.service:
            self.service, self.service_since = up, time.monotonic()
        if not up:
            self.turn = None
            self.prompt = None
            # A voice message on screen belonged to that connection: the service cancels it for a
            # screen that went away, or sends its transcript to every screen once it is done.
            self.voice = {}

    def apply(self, msg: Dict[str, Any]) -> bool:
        """Take one event in. True when the screen may need drawing again."""
        kind = msg.get("type")
        now = time.monotonic()
        if kind == "hello":
            self.state = str(msg.get("state") or "connecting")
            self.error = str(msg.get("error") or "")
            self.retry_at = 0.0
            self._profiles(msg.get("profiles"), (msg.get("view") or {}).get("profile"))
            self._view(msg.get("view") or {})
            self.turn = dict(msg["turn"]) if msg.get("turn") else None
            self.prompt = msg.get("prompt") or None
            self.prompt_at = now if self.prompt else 0.0
            self.settings.update(msg.get("settings") or {})
            self.theme = dict(msg.get("theme") or {})
            self.widgets = _widgets(msg.get("widgets"))
            self.pairing = msg.get("pairing") or None
            voice = msg.get("voice") or {}
            self.voice_available = bool(voice.get("available"))
            self.voice_error = str(voice.get("error") or "")
            self.activity_at = now
        elif kind == "link":
            changed = msg.get("state") != self.state
            self.state = str(msg.get("state") or self.state)
            self.error = str(msg.get("error") or "")
            self.retry_at = now + float(msg["retry_in"]) if msg.get("retry_in") else 0.0
            if changed:
                self.activity_at = now
        elif kind == "profiles":
            self._profiles(msg.get("profiles"), self._profile)
        elif kind == "view":
            view = msg.get("view") or {}
            self._profiles(None, view.get("profile"))
            self._view(view)
            self.chats = None  # a chat was opened: the list has done its job
            if not view.get("fresh"):  # a quiet spell's fresh chat is no reason to light the desk up
                self.activity_at = now
        elif kind == "message":
            message = msg.get("message") or {}
            for n, old in enumerate(self.messages):
                if old.get("id") == message.get("id"):
                    self.messages[n] = message
                    break
            else:
                self.messages.append(message)
                del self.messages[:-200]  # the screen shows the last exchange; keep a little more
            self.activity_at = now
        elif kind == "turn.start":
            self.turn = dict(msg.get("turn") or {})
            self.activity_at = now
        elif kind == "turn.delta":
            self.turn = self.turn or {"id": "", "status": "", "tools": []}
            self.turn["text"] = str(msg.get("text") or "")
            self.activity_at = now
        elif kind == "turn.activity":
            self.turn = self.turn or {"id": "", "text": ""}
            self.turn["status"] = str(msg.get("status") or "")
            self.turn["tools"] = list(msg.get("tools") or [])
            self.activity_at = now
        elif kind == "turn.end":
            self.turn = None
            if msg.get("outcome") == "failure" and msg.get("error"):
                self.notice = (str(msg["error"]), "error", now + 15)
            self.activity_at = now
        elif kind == "prompt":
            self.prompt = msg.get("prompt") or None
            self.chats = None  # a question comes first
            self.prompt_at = now
            self.activity_at = now
        elif kind == "prompt.close":
            if self.prompt and self.prompt.get("id") == msg.get("id"):
                self.prompt = None
                self.activity_at = now
        elif kind == "notice":
            ttl = float(msg.get("ttl_s") or 6)
            self.notice = (str(msg.get("text") or ""), str(msg.get("level") or "info"), now + ttl)
            self.activity_at = now
        elif kind == "attention":
            if quiet_hours(self.settings, time.time()):
                return False  # a routine at night does not light the desk up
            preview = str(msg.get("preview") or "").strip()
            if preview:
                self.notice = (f"New in {msg.get('profile') or 'another chat'}: {preview}", "info", now + 20)
            self.activity_at = now
        elif kind == "settings":
            self.settings.update(msg.get("settings") or {})
        elif kind == "theme":
            self.theme = dict(msg.get("theme") or {})
        elif kind == "lock":
            self.locked, self.locked_off = True, bool(msg.get("off"))
            self.chats = None
        elif kind == "widgets":
            self.widgets = _widgets(msg.get("widgets"))  # shown while resting; no reason to wake
        elif kind == "pair":
            pairing = msg.get("pairing") or {}
            self.pairing = pairing if pairing.get("state") in ("waiting", "working") else None
            self.activity_at = now
        elif kind == "voice":
            self.voice_event(msg, now)
        else:
            return False  # speech, titles, results: nothing to draw
        return True

    def _view(self, view: Dict[str, Any]) -> None:
        self.messages = list(view.get("messages") or [])
        self.session_id = str(view.get("session_id") or "")
        self.fresh = bool(view.get("fresh"))
        earlier = view.get("earlier")
        self.earlier = dict(earlier) if self.fresh and isinstance(earlier, dict) and earlier.get("session_id") else None

    @property
    def profile(self) -> str:
        return self._profile

    @property
    def going_back(self) -> bool:
        """A fresh chat with nothing in it yet, and an earlier one to go back to."""
        return self.fresh and self.earlier is not None and not self.messages and self.turn is None

    def voice_event(self, msg: Dict[str, Any], now: float) -> None:
        state = str(msg.get("state") or "")
        voice_id = str(msg.get("id") or "")
        mine = self.voice.get("id") in ("", voice_id) if self.voice else True
        if state in ("listening", "transcribing"):
            if mine and self.voice.get("state") not in ("listening", "transcribing"):
                self.voice = {"id": voice_id, "state": state, "since": now, "level": 0.0}
            elif mine:
                self.voice.update(id=voice_id, state=state)
        elif state == "error" and mine:
            self.voice = {"id": voice_id, "state": "error", "since": now,
                          "error": str(msg.get("error") or "That didn't work."), "until": now + 8}
        elif state in ("transcript", "cancelled") and mine:
            self.voice = {}
            if state == "transcript":
                self.voice_available = True
        self.activity_at = now

    def voice_now(self, now: float) -> Dict[str, Any]:
        """The voice message to show, if any (an error shows for a few seconds)."""
        if self.voice.get("state") == "error" and self.voice.get("until", 0) <= now:
            self.voice = {}
        return self.voice

    def _profiles(self, rows: Any, open_profile: Any) -> None:
        if isinstance(rows, list):
            self._rows = rows
        if open_profile:
            self._profile = str(open_profile)
        for row in self._rows:
            if isinstance(row, dict) and row.get("name") == self._profile:
                self.agent = str(row.get("display_name") or row.get("name") or "Hermes")

    # -- what to show -------------------------------------------------------------------------

    def exchange(self) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """The last thing said to Hermes and everything Hermes said since. A command's output (no
        message of yours before it) stands on its own."""
        replies: List[Dict[str, Any]] = []
        for message in reversed(self.messages):
            if message.get("role") == "user":
                return message, list(reversed(replies))
            replies.append(message)
            if message.get("command"):
                break
        return None, list(reversed(replies))

    def notice_now(self, now: float) -> Optional[Tuple[str, str]]:
        if self.notice and self.notice[2] > now and self.notice[0]:
            return self.notice[0], self.notice[1]
        return None


def _widgets(rows: Any) -> List[Dict[str, Any]]:
    return [dict(w) for w in rows if isinstance(w, dict)] if isinstance(rows, list) else []


def quiet_hours(settings: Dict[str, Any], wall: float) -> bool:
    """Whether ``wall`` (a Unix time) falls in the quiet hours, which may run past midnight."""
    try:
        start = [int(n) for n in str(settings.get("quiet_start") or "").split(":")]
        end = [int(n) for n in str(settings.get("quiet_end") or "").split(":")]
    except ValueError:
        return False
    if len(start) != 2 or len(end) != 2:
        return False
    local = time.localtime(wall)
    minute, begin, finish = local.tm_hour * 60 + local.tm_min, start[0] * 60 + start[1], end[0] * 60 + end[1]
    if begin == finish:
        return False
    return begin <= minute < finish if begin < finish else minute >= begin or minute < finish
