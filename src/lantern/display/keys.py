"""Keys and buttons for the small display, for a panel without touch (or beside one).

Anything Linux sees as keys works, read from ``/dev/input`` like the touch panel:

- **a push button** wired to the Pi's header, which the ``gpio-key`` overlay turns into a key
  (``docs/small-display.md``), or the one big button of a USB "macro pad" or a presenter remote;
- **a USB mouse**: its left button is the button, and the wheel turns pages;
- **a USB or Bluetooth keyboard**, or a numpad.

They are used in one of two ways:

- **One button.** A press turns the page (after the last, back to the first). A hold records a
  voice message, sent when you let go. On an approval a press moves between Deny and Allow once,
  and holding for a second answers with the one chosen.
- **A keyboard.** Space or Enter works like the button, and on an approval answers with the choice
  shown. The arrows, Page Up and Page Down turn pages; on an approval Left and Right choose, and Up
  and Down turn the question's pages. Esc cancels a recording.

Nothing here logs which keys were pressed, and keys it has no use for are dropped as they arrive.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .touch import BTN_TOUCH, EV_KEY, EVENT, Action, Screen, _bits

EV_REL = 0x02
REL_X, REL_WHEEL = 0x00, 0x08
BUS_CEC = 0x1E  # a television's remote, through HDMI: always there on a Pi, so never counted

KEY_ESC, KEY_BACKSPACE, KEY_TAB, KEY_ENTER, KEY_SPACE = 1, 14, 15, 28, 57
KEY_P, KEY_N = 25, 49
KEY_KP8, KEY_KP9, KEY_KPMINUS, KEY_KP4, KEY_KP5, KEY_KP6, KEY_KPPLUS = 72, 73, 74, 75, 76, 77, 78
KEY_KP2, KEY_KP3, KEY_KP0, KEY_KPENTER = 80, 81, 82, 96
KEY_UP, KEY_PAGEUP, KEY_LEFT, KEY_RIGHT, KEY_DOWN, KEY_PAGEDOWN, KEY_DELETE = 103, 104, 105, 106, 108, 109, 111
BTN_LEFT, BTN_RIGHT, BTN_TASK = 0x110, 0x111, 0x117
KEY_OK, KEY_SELECT, KEY_NEXT, KEY_PREVIOUS = 0x160, 0x161, 0x197, 0x19C
KEY_VOICECOMMAND = 0x246  # what the docs give the button on the header: no console or desktop uses it

# What each key is for, on a keyboard.
ROLES: Dict[int, str] = {
    KEY_SPACE: "select", KEY_ENTER: "select", KEY_KPENTER: "select", KEY_KP0: "select", KEY_KP5: "select",
    KEY_OK: "select", KEY_SELECT: "select",
    KEY_VOICECOMMAND: "button", BTN_LEFT: "button",
    KEY_RIGHT: "right", KEY_KP6: "right",
    KEY_LEFT: "left", KEY_KP4: "left",
    KEY_DOWN: "next", KEY_PAGEDOWN: "next", KEY_KP2: "next", KEY_KP3: "next", KEY_N: "next", KEY_NEXT: "next",
    KEY_KPPLUS: "next",
    KEY_UP: "back", KEY_PAGEUP: "back", KEY_KP8: "back", KEY_KP9: "back", KEY_P: "back", KEY_PREVIOUS: "back",
    KEY_KPMINUS: "back",
    KEY_TAB: "switch",
    KEY_ESC: "cancel", KEY_BACKSPACE: "cancel", KEY_DELETE: "cancel",
}
_PAGING = ("next", "back", "left", "right", "cancel")
FEW_KEYS = 8  # a device with this many keys or fewer, and no Space, is a button (or a few)

HOLD_S = 0.4  # a press held this long records (a quicker one turns the page)
CHOOSE_S = 1.0  # holding the one button this long answers an approval with the choice shown
BOUNCE_S = 0.03  # a release and a press closer together than this are a button's contacts bouncing
_EPS = 1e-6  # the loop wakes at these deadlines exactly: never a hair short of one


def role(code: int, kind: str) -> Optional[str]:
    """What a key does. On a keyboard, what :data:`ROLES` says. On a button, a remote or a mouse,
    a key that turns pages (or cancels) still does, the mouse's other buttons do nothing, and any
    other key is *the* button."""
    found = ROLES.get(code)
    if kind in ("keyboard", "extra"):
        return found
    if found in _PAGING:
        return found
    if BTN_LEFT < code <= BTN_TASK:
        return None
    return "button"


# -- finding them ---------------------------------------------------------------------------------

def find(root: str = "/sys/class/input") -> List[Dict[str, str]]:
    """Devices with keys this can use: ``{"path", "name", "kind"}``, where the kind is

    - ``keyboard``: it has a space bar;
    - ``button``: a handful of keys and no space bar (a button on the header, a presenter remote);
    - ``mouse``: a left button and movement;
    - ``extra``: keys this knows among many others (a keyboard's media keys): read, but it says
      nothing about what is plugged in.

    Never the touch panel, a power button, or HDMI's remote control.
    """
    found = []
    for entry in sorted(Path(root).glob("event[0-9]*"), key=lambda p: int(p.name[5:])):
        device = entry / "device"
        try:
            name = (device / "name").read_text().strip()
            keys = _bits((device / "capabilities" / "key").read_text())
            rel = _bits((device / "capabilities" / "rel").read_text())
        except (OSError, ValueError):
            continue
        try:
            bus = int((device / "id" / "bustype").read_text().strip(), 16)
        except (OSError, ValueError):
            bus = 0
        kind = classify(keys, rel, bus, name)
        if kind:
            found.append({"path": f"/dev/input/{entry.name}", "name": name, "kind": kind})
    return found


def classify(keys: int, rel: int, bus: int = 0, name: str = "") -> str:
    if bus == BUS_CEC or "hdmi" in name.lower() or keys >> BTN_TOUCH & 1:
        return ""
    if keys >> KEY_SPACE & 1:
        return "keyboard"
    if keys >> BTN_LEFT & 1 and rel >> REL_X & 1:
        return "mouse"
    known = any(keys >> code & 1 for code in ROLES)
    if known and bin(keys).count("1") <= FEW_KEYS:
        return "button"
    return "extra" if known else ""


def controls(kinds: List[str]) -> str:
    """What the screen's hints should name: ``button`` (a button on the header or a mouse) or
    ``keyboard``, or ``""`` with nothing that can talk or answer. A button wins over a keyboard
    plugged in for a moment, and a keyboard over a mouse."""
    if "button" in kinds:
        return "button"
    if "keyboard" in kinds:
        return "keyboard"
    return "button" if "mouse" in kinds else ""


def open_device(path: str) -> int:
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)


# -- reading --------------------------------------------------------------------------------------

class Reader:
    """Raw reports in, ``(role, 1)`` for a press and ``(role, 0)`` for a release out. Held keys
    repeating are dropped, and so is every key without a role. A wheel's click is a press."""

    def __init__(self, kind: str):
        self.kind = kind
        self._buffer = b""

    def feed(self, data: bytes) -> List[Tuple[str, int]]:
        out: List[Tuple[str, int]] = []
        self._buffer += data
        size = EVENT.size
        while len(self._buffer) >= size:
            _, _, kind, code, value = EVENT.unpack(self._buffer[:size])
            self._buffer = self._buffer[size:]
            if kind == EV_KEY and value in (0, 1):
                name = role(code, self.kind)
                if name:
                    out.append((name, value))
            elif kind == EV_REL and code == REL_WHEEL and value:
                out += [("next" if value < 0 else "back", 1)] * min(abs(value), 3)  # down is onwards
        return out


def key(code: int, value: int) -> bytes:
    """One key's report, as the kernel writes it (for tests and the sample screens)."""
    from .touch import EV_SYN, SYN_REPORT, event

    return event(EV_KEY, code, value) + event(EV_SYN, SYN_REPORT, 0)


# -- what a press means ---------------------------------------------------------------------------

def _other(choice: str) -> str:
    return "once" if choice == "deny" else "deny"


class Keys:
    """Presses turned into what they mean: the actions :class:`touch.Gestures` gives, and two
    more for approvals, ``("focus", choice)`` (the choice shown) and ``("choose", choice)`` (the
    one button held on it, ``""`` once let go). An answer names the question shown as its press
    began, so a hold can never answer a question that appeared under it."""

    def __init__(self) -> None:
        self._press: Optional[Dict[str, Any]] = None
        self._released: Optional[float] = None  # a release waiting out a bounce

    def feed(self, events: List[Tuple[str, int]], now: float, screen: Screen) -> List[Action]:
        out: List[Action] = []
        for name, value in events:
            out += self.tick(now)
            press = self._press
            if value == 0:
                if press is not None and press["role"] == name and self._released is None:
                    self._released = now
                continue
            if press is not None and press["role"] == name and self._released is not None:
                self._released = None  # it bounced: the same press goes on
                continue
            out += self._down(name, now, screen)
        return out

    def _down(self, name: str, now: float, screen: Screen) -> List[Action]:
        held = name in ("button", "select")
        press = self._press
        if press is not None:  # one held already: only cancelling a recording counts
            if name == "cancel" and press["kind"] in ("talk", "voice"):
                press["kind"] = "ignore"
                return [("cancel",)]
            return []
        if held:
            self._press = {"role": name, "at": now, "kind": "ignore", "focus": screen.focus,
                           "page": screen.page, "pages": screen.pages, "prompt": screen.prompt}
        if now < screen.armed_at:
            return []
        if screen.mode in ("rest", "off"):
            return [("wake",)]
        if screen.voice == "transcribing":
            return [("cancel",)] if name in ("button", "select", "cancel") else []
        if screen.voice == "listening":
            return [("cancel",)] if name == "cancel" else []
        if screen.mode != "chat":
            return []
        if screen.buttons:  # an approval
            if name in ("left", "right", "switch"):
                choice = {"left": "deny", "right": "once"}.get(name) or _other(screen.focus)
                return [("focus", choice)] if choice != screen.focus else []
            if name in ("next", "back"):
                return [("page", 1 if name == "next" else -1)]
            if not held or now < screen.buttons_armed_at:
                return []
            assert self._press is not None
            if name == "button":
                self._press["kind"] = "choose"
                return [("choose", screen.focus)]
            self._press["kind"] = "select"
            return [("press", screen.focus)]
        if name in ("next", "right"):
            return [("page", 1)]
        if name in ("back", "left"):
            return [("page", -1)]
        if held:
            assert self._press is not None
            self._press["kind"] = "talk" if screen.can_talk else "tap"
            return [("record",)] if screen.can_talk else []
        return []

    def _up(self, now: float) -> List[Action]:
        press, self._press, self._released = self._press, None, None
        if press is None:
            return []
        kind, held = press["kind"], now - press["at"]
        if kind == "talk":
            return [("drop",)] + self._onwards(press)
        if kind == "voice":
            return [("send",)]
        if kind == "tap":
            return self._onwards(press) if held < HOLD_S - _EPS else []
        if kind == "choose":
            return [("choose", "")] + ([("focus", _other(press["focus"]))] if held < HOLD_S - _EPS else [])
        if kind == "select":
            return [("press", ""), ("answer", press["focus"], press["prompt"])]
        return []

    @staticmethod
    def _onwards(press: Dict[str, Any]) -> List[Action]:
        """A press of the button: the next page, or after the last, the first again."""
        page, pages = press["page"], press["pages"]
        if pages <= 1:
            return []
        return [("page", 1 if page < pages - 1 else -page)]

    def tick(self, now: float) -> List[Action]:
        if self._released is not None and now - self._released >= BOUNCE_S - _EPS:
            return self._up(self._released)
        press = self._press
        if press is None or self._released is not None:
            return []
        if press["kind"] == "talk" and now - press["at"] >= HOLD_S - _EPS:
            press["kind"] = "voice"
            return [("hold",)]
        if press["kind"] == "choose" and now - press["at"] >= CHOOSE_S - _EPS:
            press["kind"] = "ignore"
            return [("choose", ""), ("answer", press["focus"], press["prompt"])]
        return []

    def deadline(self) -> Optional[float]:
        """When :meth:`tick` next has something to do."""
        if self._released is not None:
            return self._released + BOUNCE_S
        press = self._press
        if press is not None and press["kind"] == "talk":
            return press["at"] + HOLD_S
        if press is not None and press["kind"] == "choose":
            return press["at"] + CHOOSE_S
        return None

    @property
    def held(self) -> bool:
        return self._press is not None
