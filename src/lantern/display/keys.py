"""Keys and buttons for the small display, for a panel without touch (or beside one).

Anything Linux sees as keys works, read from ``/dev/input`` like the touch panel:

- **a push button** wired to the Pi's header, which the ``gpio-key`` overlay turns into a key
  (``docs/small-display.md``), or the one big button of a USB "macro pad" or a presenter remote;
- **a USB mouse**: its left button is the button, and the wheel turns pages;
- **a USB or Bluetooth keyboard**, or a numpad.

They are used in one of two ways:

- **One button.** A press turns the page (after the last, back to the first). A hold records a
  voice message, sent when you let go. On an approval a tap allows once, and a hold fills Deny
  and answers with it when full (or, with ``button_approval`` ``hold``, a press moves between
  Deny and Allow once and holding for a second answers with the one shown).
- **A keyboard.** Typing writes a message along the bottom of the screen: Enter sends it, Backspace
  erases, Esc clears it (or, with nothing typed, stops Hermes), and a message that starts with ``/``
  runs one of Hermes's commands. Hermes's questions take a typed answer, or a choice's number. With
  nothing typed, Space works like the button (a tap turns the page, a hold talks), and on an
  approval Space or Enter answers with the choice shown, which starts on Deny. The arrows, Page Up
  and Page Down turn pages; on an approval Left and Right choose, and Up and Down turn the
  question's pages. Esc cancels a recording. Keys become letters through the keyboard's layout,
  British or American (:func:`layout_name`).

The ``button`` setting makes any other key the button, on any device: a key on a keyboard that is
never used for typing (F13, Pause, Scroll Lock), or a one-key USB pad. The ``button_approval``
setting says what the button does on an approval: ``tap`` (a tap allows once and a hold denies) or
``hold`` (a tap moves between Deny and Allow once, and a hold answers with the one shown).

A keyboard is taken for the display alone while it is read (``EVIOCGRAB``), so what is typed never
reaches the text console underneath. Nothing here logs which keys were pressed or what was typed,
and keys it has no use for are dropped as they arrive.
"""

from __future__ import annotations

import fcntl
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
KEY_U = 22
KEY_O = 24
KEY_L = 38
KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_RIGHTSHIFT, KEY_LEFTALT, KEY_CAPSLOCK = 29, 42, 54, 56, 58
KEY_RIGHTCTRL, KEY_RIGHTALT, KEY_LEFTMETA, KEY_RIGHTMETA = 97, 100, 125, 126
_SHIFTS = (KEY_LEFTSHIFT, KEY_RIGHTSHIFT)
_CTRLS = (KEY_LEFTCTRL, KEY_RIGHTCTRL)
_MODIFIERS = _SHIFTS + _CTRLS + (KEY_LEFTALT, KEY_RIGHTALT, KEY_LEFTMETA, KEY_RIGHTMETA, KEY_CAPSLOCK)
EVIOCGRAB = (1 << 30) | (4 << 16) | (ord("E") << 8) | 0x90  # _IOW('E', 0x90, int)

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

# -- typing -----------------------------------------------------------------------------------------

DRAFT_LIMIT = 4000  # characters: more than anyone types on a desk, and well under what Hermes takes

_LETTERS = "qwertyuiop" + "asdfghjkl" + "zxcvbnm"
_LETTER_CODES = list(range(16, 26)) + list(range(30, 39)) + list(range(44, 51))
# Each key: what it types, then with Shift. The number pad is left to its roles.
_US: Dict[int, str] = {
    2: "1!", 3: "2@", 4: "3#", 5: "4$", 6: "5%", 7: "6^", 8: "7&", 9: "8*", 10: "9(", 11: "0)", 12: "-_",
    13: "=+", 26: "[{", 27: "]}", 39: ";:", 40: "'\"", 41: "`~", 43: "\\|", 51: ",<", 52: ".>", 53: "/?",
    86: "\\|", KEY_SPACE: "  ",
    **{code: ch + ch.upper() for code, ch in zip(_LETTER_CODES, _LETTERS)},
}
LAYOUTS: Dict[str, Dict[int, str]] = {
    "us": _US,
    "gb": {**_US, 3: "2\"", 4: "3£", 40: "'@", 41: "`¬", 43: "#~", 86: "\\|"},
}
_ALT_GR: Dict[str, Dict[int, str]] = {"gb": {5: "€", 18: "é", 30: "á", 22: "ú", 23: "í", 24: "ó"}}
# What a letter does where nothing is being typed (an approval on screen, say).
_CHAR_ROLES = {" ": "select", "n": "next", "p": "back"}


def layout_name(setting: str = "", keyboard_file: str = "/etc/default/keyboard") -> str:
    """The layout to type with: ``setting`` (LANTERN_DISPLAY_KEYMAP) if given, else the system's
    first XKBLAYOUT (which Raspberry Pi Imager fills in), as long as it is one of :data:`LAYOUTS`;
    otherwise American."""
    wanted = setting.strip().lower()
    if not wanted:
        try:
            for line in Path(keyboard_file).read_text().splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "XKBLAYOUT":
                    wanted = value.strip().strip("\"'").split(",")[0].strip().lower()
        except OSError:
            pass
    wanted = {"uk": "gb"}.get(wanted, wanted)
    return wanted if wanted in LAYOUTS else "us"


# -- the button setting -----------------------------------------------------------------------------

# Names the ``button`` setting takes, besides a key's number. None of them types anything.
KEY_NAMES: Dict[str, int] = {
    "voice": KEY_VOICECOMMAND, "ok": KEY_OK, "select": KEY_SELECT, "pause": 119, "scrolllock": 70,
    "insert": 110, "menu": 139, "playpause": 164, "nextsong": 163, "previoussong": 165, "mute": 113,
    "home": 102, "end": 107, "printscreen": 99, "compose": 127,
    **{f"f{n}": code for n, code in zip(range(1, 11), range(59, 69))}, "f11": 87, "f12": 88,
    **{f"f{n}": code for n, code in zip(range(13, 25), range(183, 195))},
}


def button_code(setting: object) -> Optional[int]:
    """The key the ``button`` setting names, or None for ``""`` (the usual buttons: the one on the
    header, a mouse's left button, any key of a small pad) and for anything it cannot be."""
    name = str(setting or "").strip().lower()
    if name.isdigit():
        code = int(name)
    else:
        code = KEY_NAMES.get(name, 0)
    return code if 0 < code < 0x300 and not types(code) else None


def types(code: int) -> bool:
    """Whether a key is used for typing (so it can never be the button)."""
    return code in _US or code in (KEY_ENTER, KEY_KPENTER, KEY_BACKSPACE, KEY_ESC, KEY_TAB) or code in _MODIFIERS


def button_label(setting: object) -> str:
    """The button as the screen names it: "the button", or the key the setting names ("F13")."""
    name = str(setting or "").strip().lower()
    if button_code(name) is None or name == "voice":
        return "the button"
    if name in ("ok",) or (name[:1] == "f" and name[1:].isdigit()):
        return name.upper()
    return {"scrolllock": "Scroll Lock", "playpause": "Play", "printscreen": "Print Screen"}.get(
        name, name.capitalize() if not name.isdigit() else "the button")


HOLD_S = 0.4  # a press held this long records (a quicker one turns the page)
CHOOSE_S = 1.0  # holding the one button this long answers an approval with the choice shown
BOUNCE_S = 0.03  # a release and a press closer together than this are a button's contacts bouncing
_EPS = 1e-6  # the loop wakes at these deadlines exactly: never a hair short of one


def role(code: int, kind: str, button: Optional[int] = None) -> Optional[str]:
    """What a key does. The key the ``button`` setting names is the button wherever it is. On a
    keyboard, what :data:`ROLES` says. On a button, a remote or a mouse, a key that turns pages (or
    cancels) still does, the mouse's other buttons do nothing, and any other key is *the* button."""
    if code == button:
        return "button"
    found = ROLES.get(code)
    if kind in ("keyboard", "extra"):
        return found
    if found in _PAGING:
        return found
    if BTN_LEFT < code <= BTN_TASK:
        return None
    return "button"


# -- finding them ---------------------------------------------------------------------------------

def find(root: str = "/sys/class/input", button: Optional[int] = None) -> List[Dict[str, str]]:
    """Devices with keys this can use: ``{"path", "name", "kind"}``, where the kind is

    - ``keyboard``: it has a space bar;
    - ``button``: a handful of keys and no space bar (a button on the header, a presenter remote);
    - ``mouse``: a left button and movement;
    - ``extra``: keys this knows among many others (a keyboard's media keys): read, but it says
      nothing about what is plugged in.

    Never the touch panel, a power button, or HDMI's remote control. A device with the key the
    ``button`` setting names counts as well.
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
        kind = classify(keys, rel, bus, name, button)
        if kind:
            found.append({"path": f"/dev/input/{entry.name}", "name": name, "kind": kind})
    return found


def classify(keys: int, rel: int, bus: int = 0, name: str = "", button: Optional[int] = None) -> str:
    if bus == BUS_CEC or "hdmi" in name.lower() or keys >> BTN_TOUCH & 1:
        return ""
    if keys >> KEY_SPACE & 1:
        return "keyboard"
    if keys >> BTN_LEFT & 1 and rel >> REL_X & 1:
        return "mouse"
    known = any(keys >> code & 1 for code in ROLES) or (button is not None and bool(keys >> button & 1))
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


def open_device(path: str, grab: bool = False) -> int:
    """Open a device to read, and with ``grab`` take it for the display alone: a keyboard's typing
    then never reaches the text console (or its login prompt) underneath. Closing lets it go."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    if grab:
        try:
            fcntl.ioctl(fd, EVIOCGRAB, 1)
        except OSError:
            pass  # someone else has it: still readable, and the console is off the panel anyway
    return fd


# -- reading --------------------------------------------------------------------------------------

class Reader:
    """Raw reports in, ``(role, 1)`` for a press and ``(role, 0)`` for a release out. Held keys
    repeating are dropped, and so is every key without a role. A wheel's click is a press.

    A keyboard's keys come out as what they type as well: ``("text", ord(character))`` for a key
    that types (Space included, whose release is ``("select", 0)``), ``("enter", 1)``, ``("esc", 1)``,
    ``("backspace", 1)`` (and ``2`` as it repeats), ``("clear", 1)`` for Ctrl+U, ``("chats", 1)``
    and ``("new", 1)`` for Ctrl+O and Ctrl+N, and ``("more", 1)`` for Ctrl+L. :class:`Keys` decides whether they type or do what
    their role says."""

    def __init__(self, kind: str, layout: str = "us", button: Optional[int] = None):
        self.kind = kind
        self.layout = layout if layout in LAYOUTS else "us"
        self.button = button  # the ``button`` setting's key
        self._buffer = b""
        self._held: set = set()  # modifiers down
        self._caps = False

    def feed(self, data: bytes) -> List[Tuple[str, int]]:
        out: List[Tuple[str, int]] = []
        self._buffer += data
        size = EVENT.size
        while len(self._buffer) >= size:
            _, _, kind, code, value = EVENT.unpack(self._buffer[:size])
            self._buffer = self._buffer[size:]
            if kind == EV_KEY and self.kind == "keyboard" and code != self.button:
                out += self._typed(code, value)
            elif kind == EV_KEY and value in (0, 1):
                name = role(code, self.kind, self.button)
                if name:
                    out.append((name, value))
            elif kind == EV_REL and code == REL_WHEEL and value:
                out += [("next" if value < 0 else "back", 1)] * min(abs(value), 3)  # down is onwards
        return out


    def _typed(self, code: int, value: int) -> List[Tuple[str, int]]:
        if code in _MODIFIERS:
            if code == KEY_CAPSLOCK:
                self._caps ^= value == 1
            elif value:
                self._held.add(code)
            else:
                self._held.discard(code)
            return []
        if code in (KEY_ENTER, KEY_KPENTER):
            return [("enter", value)] if value != 2 else []
        if code == KEY_BACKSPACE:
            return [("backspace", value)]
        if code == KEY_ESC:
            return [("esc", value)] if value != 2 else []
        if self._held & set(_CTRLS):  # nothing with Ctrl types; Ctrl+U clears the line, as in a shell
            if value != 1:
                return []
            return {KEY_U: [("clear", 1)], KEY_O: [("chats", 1)], KEY_N: [("new", 1)],
                    KEY_L: [("more", 1)]}.get(code, [])
        ch = self.character(code)
        if ch is None:
            found = ROLES.get(code)
            return [(found, value)] if found and value != 2 else []
        if value == 0:
            found = _CHAR_ROLES.get(ch.lower())
            return [(found, 0)] if found else []
        return [("text", ord(ch))] if value == 1 else []

    def character(self, code: int) -> Optional[str]:
        """What ``code`` types with the modifiers held now, or None."""
        if KEY_RIGHTALT in self._held:
            return _ALT_GR.get(self.layout, {}).get(code)
        if KEY_LEFTALT in self._held or self._held & {KEY_LEFTMETA, KEY_RIGHTMETA}:
            return None
        pair = LAYOUTS[self.layout].get(code)
        if pair is None:
            return None
        shift = bool(self._held & set(_SHIFTS))
        if pair[0].isalpha() and self._caps:
            shift = not shift
        return pair[1] if shift else pair[0]

    def release_all(self) -> None:
        self._held.clear()


def key(code: int, value: int) -> bytes:
    """One key's report, as the kernel writes it (for tests and the sample screens)."""
    from .touch import EV_SYN, SYN_REPORT, event

    return event(EV_KEY, code, value) + event(EV_SYN, SYN_REPORT, 0)


def typing(text: str, layout: str = "us") -> bytes:
    """The reports a keyboard sends to type ``text`` ("\\n" for Enter), for tests and samples."""
    table = LAYOUTS[layout]
    data = b""
    for ch in text:
        if ch == "\n":
            data += key(KEY_ENTER, 1) + key(KEY_ENTER, 0)
            continue
        code, shifted = next((c, pair.index(ch) == 1 and pair[0] != pair[1]) for c, pair in table.items() if ch in pair)
        if shifted:
            data += key(KEY_LEFTSHIFT, 1)
        data += key(code, 1) + key(code, 0)
        if shifted:
            data += key(KEY_LEFTSHIFT, 0)
    return data


# -- what a press means ---------------------------------------------------------------------------

def _other(choice: str) -> str:
    return "once" if choice == "deny" else "deny"


class Keys:
    """Presses turned into what they mean: the actions :class:`touch.Gestures` gives, and two
    more for approvals, ``("focus", choice)`` (the choice shown) and ``("choose", choice)`` (the
    one button held on it, ``""`` once let go). An answer names the question shown as its press
    began, so a hold can never answer a question that appeared under it.

    A keyboard's typing adds ``("type", text)``, ``("erase",)``, ``("clear",)``, ``("submit",)``,
    ``("pick", number)`` (a question's choice) and ``("stop",)`` (Esc while Hermes answers, with
    nothing typed). Chats add ``("chats",)`` (Ctrl+O: the list), ``("chats.move", step)``,
    ``("chats.open",)`` and ``("chats.close",)`` in it, ``("new",)`` (Ctrl+N) and ``("earlier",)``
    (on a fresh chat: back to the one before, with Left, or a tap of the one button). Typing happens only where the screen takes words (:attr:`Screen.typing`), and a
    key that types never answers an approval by itself unless nothing has been typed: then Space
    and Enter answer with the choice shown, as they always have, and that starts on Deny."""

    def __init__(self) -> None:
        self._press: Optional[Dict[str, Any]] = None
        self._released: Optional[float] = None  # a release waiting out a bounce

    def feed(self, events: List[Tuple[str, int]], now: float, screen: Screen) -> List[Action]:
        out: List[Action] = []
        for name, value in events:
            out += self.tick(now)
            if name in ("chats", "new", "more"):
                out += self._chats(name, now, screen)
                continue
            if name in ("text", "enter", "backspace", "esc", "clear"):
                name, value, typed = self._typing(name, value, now, screen)
                out += typed
                if not name:
                    continue
            press = self._press
            if value == 2:
                continue
            if value == 0:
                if press is not None and press["role"] == name and self._released is None:
                    self._released = now
                continue
            if press is not None and press["role"] == name and self._released is not None:
                self._released = None  # it bounced: the same press goes on
                continue
            out += self._down(name, now, screen)
        return out

    def _typing(self, name: str, value: int, now: float, screen: Screen) -> Tuple[str, int, List[Action]]:
        """A keyboard's key: what it types, or else the role it has (``""`` for none)."""
        typing = screen.typing and self._press is None and now >= screen.armed_at
        draft = screen.draft
        if name == "text":
            ch = chr(value)
            if typing and (ch != " " or draft):
                if screen.choices and not draft and ch.isdigit() and 1 <= int(ch) <= screen.choices:
                    return "", 0, [("pick", int(ch))]
                return "", 0, [("type", ch)] if len(draft) < DRAFT_LIMIT else []
            return _CHAR_ROLES.get(ch.lower(), ""), 1, []
        if name == "enter":
            if typing and draft and value == 1:
                return "", 0, [("submit",)]
            if value == 0 and self._press is None:
                return "", 0, []
            return "select", value, []
        if name == "backspace":
            if typing and draft and value:
                return "", 0, [("erase",)]
            return ("cancel", value, []) if self._press is not None or screen.voice else ("", 0, [])
        if name == "esc":
            if typing and value == 1 and (draft or screen.turn) and not screen.buttons:
                return "", 0, [("clear",) if draft else ("stop",)]
            return "cancel", value, []
        if typing and draft:  # Ctrl+U
            return "", 0, [("clear",)]
        return "", 0, []

    @staticmethod
    def _chats(name: str, now: float, screen: Screen) -> List[Action]:
        """Ctrl+O (the list of chats), Ctrl+N (a new chat) and Ctrl+L (the longer answer, to the
        newest reply), wherever the conversation is shown."""
        if now < screen.armed_at or screen.voice:
            return []
        if screen.mode in ("rest", "off"):
            return [("wake",)]
        if screen.mode != "chat" or screen.buttons:
            return []
        if name == "new":
            return [("chats.close",), ("new",)] if screen.chats >= 0 else [("new",)]
        if name == "more":
            return [] if screen.chats >= 0 else [("more",)]
        return [("chats.close",)] if screen.chats >= 0 else [("chats",)]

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
        if screen.chats >= 0:  # the list of chats: up and down, Enter opens, Esc closes
            if name in ("next", "back"):
                return [("chats.move", 1 if name == "next" else -1)]
            if name in ("cancel", "left"):
                return [("chats.close",)]
            return [("chats.open",)] if held and screen.chats else []
        if screen.buttons:  # an approval
            if name in ("left", "right", "switch"):
                choice = {"left": "deny", "right": "once"}.get(name) or _other(screen.focus)
                return [("focus", choice)] if choice != screen.focus else []
            if name in ("next", "back"):
                return [("page", 1 if name == "next" else -1)]
            if not held or now < screen.buttons_armed_at:
                return []
            assert self._press is not None
            if name == "button" and screen.tap_allows:  # a tap allows once; a hold denies
                self._press["kind"] = "allow"
                return []
            if name == "button":
                self._press["kind"] = "choose"
                return [("choose", screen.focus)]
            self._press["kind"] = "select"
            return [("press", screen.focus)]
        if name == "left" and screen.fresh:
            return [("earlier",)]
        if name in ("next", "right"):
            return [("page", 1)]
        if name in ("back", "left"):
            return [("page", -1)]
        if held:
            assert self._press is not None
            self._press["kind"] = "talk" if screen.can_talk else "tap"
            # On a fresh chat a tap of the one button goes back to the earlier one (a keyboard's
            # Space or Enter there are for typing, so only Left does).
            self._press["fresh"] = screen.fresh and (name == "button" or not screen.typing)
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
        if kind == "allow":
            return [("answer", "once", press["prompt"])] if held < HOLD_S - _EPS else []
        if kind == "deny":  # let go before the hold answered
            return [("choose", "")]
        if kind == "select":
            return [("press", ""), ("answer", press["focus"], press["prompt"])]
        return []

    @staticmethod
    def _onwards(press: Dict[str, Any]) -> List[Action]:
        """A press of the button: the next page, or after the last, the first again. On a fresh
        chat: back to the earlier one."""
        if press.get("fresh"):
            return [("earlier",)]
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
        if press["kind"] == "allow" and now - press["at"] >= HOLD_S - _EPS:
            press["kind"], press["at"] = "deny", now  # past a tap: Deny fills as it is held
            return [("choose", "deny")]
        if press["kind"] == "deny" and now - press["at"] >= CHOOSE_S - _EPS:
            press["kind"] = "ignore"
            return [("choose", ""), ("answer", "deny", press["prompt"])]
        return []

    def deadline(self) -> Optional[float]:
        """When :meth:`tick` next has something to do."""
        if self._released is not None:
            return self._released + BOUNCE_S
        press = self._press
        if press is not None and press["kind"] == "talk":
            return press["at"] + HOLD_S
        if press is not None and press["kind"] in ("choose", "deny"):
            return press["at"] + CHOOSE_S
        if press is not None and press["kind"] == "allow":
            return press["at"] + HOLD_S
        return None

    @property
    def held(self) -> bool:
        return self._press is not None
