"""The small display's touch panel: a resistive XPT2046, which Linux drives as an ADS7846.

The kernel turns the panel into an input device (``/dev/input/eventN``); this reads its reports
with nothing but ``struct``. A resistive panel is noisy, so:

- a reading counts only with the pen down and, where the panel reports it, enough pressure;
- a touch begins after two readings in a row that agree (within a few per cent of the panel's
  range), at their median, and ends only after the pen has been up for a moment, so a flicker of
  contact is not a second tap;
- raw readings become pixels through a calibration (three taps on targets, saved in the
  settings), which also takes care of the panel being turned or mirrored.
"""

from __future__ import annotations

import fcntl
import os
import struct
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

# struct input_event: a timeval (two longs), then type, code and value.
EVENT = struct.Struct("llHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
BTN_TOUCH = 0x14A
ABS_X, ABS_Y, ABS_PRESSURE = 0x00, 0x01, 0x18
_ABSINFO = struct.Struct("6i")  # value, minimum, maximum, fuzz, flat, resolution


def _eviocgabs(code: int) -> int:
    return (2 << 30) | (_ABSINFO.size << 16) | (ord("E") << 8) | (0x40 + code)


RELEASE_S = 0.06  # the pen must stay up this long before a touch is over
PRESSURE_SHARE = 0.05  # readings below this share of the panel's pressure range are not a touch
STEADY_SHARE = 0.04  # two readings closer than this share of each axis's range are steady


class Sample(NamedTuple):
    x: int
    y: int
    pressure: int


# -- finding the panel ------------------------------------------------------------------------------

def _bits(text: str) -> int:
    value = 0
    for word in text.split():
        value = (value << 64) | int(word, 16)
    return value


def find(root: str = "/sys/class/input") -> Optional[Dict[str, str]]:
    """The touch panel's event device: a name like ADS7846 first, else any device that reports a
    touch with absolute X and Y (and is not a mouse or a keyboard)."""
    found = []
    for entry in sorted(Path(root).glob("event[0-9]*"), key=lambda p: int(p.name[5:])):
        device = entry / "device"
        try:
            name = (device / "name").read_text().strip()
            absolute = _bits((device / "capabilities" / "abs").read_text())
            keys = _bits((device / "capabilities" / "key").read_text())
        except (OSError, ValueError):
            continue
        if not (absolute >> ABS_X & 1 and absolute >> ABS_Y & 1 and keys >> BTN_TOUCH & 1):
            continue
        known = any(word in name.lower() for word in ("ads7846", "xpt2046", "touchscreen"))
        found.append((not known, {"path": f"/dev/input/{entry.name}", "name": name}))
    found.sort(key=lambda pair: pair[0])
    return found[0][1] if found else None


def absinfo(fd: int, code: int) -> Optional[Tuple[int, int]]:
    """The range an axis reports, from the driver."""
    try:
        data = fcntl.ioctl(fd, _eviocgabs(code), bytes(_ABSINFO.size))
    except OSError:
        return None
    _, low, high = _ABSINFO.unpack(data)[:3]
    return (low, high) if high > low else None


# -- calibration ----------------------------------------------------------------------------------

Matrix = List[float]


def solve(screen: Sequence[Tuple[float, float]], raw: Sequence[Tuple[float, float]]) -> Optional[Matrix]:
    """The affine map taking three raw readings to three screen points:
    x = a·rx + b·ry + c, y = d·rx + e·ry + f. None when the three readings are in a line."""
    def det3(m: Sequence[Sequence[float]]) -> float:
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
                - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))

    rows = [[float(rx), float(ry), 1.0] for rx, ry in raw]
    det = det3(rows)
    if abs(det) < 1e-9:
        return None
    matrix: Matrix = []
    for axis in (0, 1):  # Cramer's rule, once for x and once for y
        values = [float(point[axis]) for point in screen]
        for column in range(3):
            swapped = [row[:column] + [values[n]] + row[column + 1:] for n, row in enumerate(rows)]
            matrix.append(det3(swapped) / det)
    return matrix


def apply(matrix: Matrix, raw_x: float, raw_y: float) -> Tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * raw_x + b * raw_y + c, d * raw_x + e * raw_y + f


def stretch(x_range: Tuple[int, int], y_range: Tuple[int, int], width: int, height: int) -> Matrix:
    """Before any calibration: the panel's raw range stretched over the screen, unturned. Rarely
    right for a turned panel, which is why ``lantern display --calibrate`` exists."""
    (x0, x1), (y0, y1) = x_range, y_range
    return [width / (x1 - x0), 0.0, -x0 * width / (x1 - x0), 0.0, height / (y1 - y0), -y0 * height / (y1 - y0)]


def targets(width: int, height: int) -> List[Tuple[int, int]]:
    """Where the three calibration targets go: far apart, and not in a line."""
    return [(width * 15 // 100, height * 20 // 100), (width * 85 // 100, height * 50 // 100),
            (width * 35 // 100, height * 85 // 100)]


# -- reading ------------------------------------------------------------------------------------------

class Reader:
    """Raw reports in, steady touches out. ``feed`` takes bytes from the device and a clock
    reading, and returns what happened: ``("down", x, y)``, ``("move", x, y)`` and ``("up", x, y)``
    in raw units. ``tick`` ends a touch whose pen has stayed up long enough."""

    def __init__(self, pressure_range: Optional[Tuple[int, int]] = None,
                 x_range: Optional[Tuple[int, int]] = None, y_range: Optional[Tuple[int, int]] = None):
        self._buffer = b""
        self._x = self._y = 0
        self._pressure: Optional[int] = None
        self._contact = False
        low, high = pressure_range or (0, 0)
        self._min_pressure = low + (high - low) * PRESSURE_SHARE if high > low else 0
        # A resistive panel's first reading as the pen lands is often far off: a touch starts once
        # two readings in a row agree. The ADS7846 driver reports 12-bit values unless told otherwise.
        self._tolerance = tuple(max(4.0, (r[1] - r[0]) * STEADY_SHARE) for r in (x_range or (0, 4095), y_range or (0, 4095)))
        self._steady: List[Sample] = []
        self.touching = False
        self._last = Sample(0, 0, 0)
        self._up_since: Optional[float] = None

    def feed(self, data: bytes, now: float) -> List[Tuple[str, int, int]]:
        out: List[Tuple[str, int, int]] = []
        self._buffer += data
        size = EVENT.size
        while len(self._buffer) >= size:
            _, _, kind, code, value = EVENT.unpack(self._buffer[:size])
            self._buffer = self._buffer[size:]
            if kind == EV_ABS:
                if code == ABS_X:
                    self._x = value
                elif code == ABS_Y:
                    self._y = value
                elif code == ABS_PRESSURE:
                    self._pressure = value
            elif kind == EV_KEY and code == BTN_TOUCH:
                self._contact = bool(value)
            elif kind == EV_SYN and code == SYN_REPORT:
                out += self._report(now)
        return out

    def _report(self, now: float) -> List[Tuple[str, int, int]]:
        pressed = self._contact and (self._pressure is None or self._pressure >= self._min_pressure)
        if not pressed:
            self._steady.clear()
            if self.touching and self._up_since is None:
                self._up_since = now
            return []
        sample = Sample(self._x, self._y, self._pressure or 0)
        if self.touching:
            self._up_since = None  # a flicker: the same touch goes on
            self._last = sample
            return [("move", sample.x, sample.y)]
        if self._steady and not self._close(self._steady[-1], sample):
            self._steady.clear()  # it jumped: start again from this reading
        self._steady.append(sample)
        del self._steady[:-3]
        if len(self._steady) < 2:
            return []
        xs = sorted(s.x for s in self._steady)
        ys = sorted(s.y for s in self._steady)
        self._last = Sample(xs[len(xs) // 2], ys[len(ys) // 2], sample.pressure)
        self.touching = True
        self._up_since = None
        return [("down", self._last.x, self._last.y)]

    def _close(self, a: Sample, b: Sample) -> bool:
        return abs(a.x - b.x) <= self._tolerance[0] and abs(a.y - b.y) <= self._tolerance[1]

    def tick(self, now: float) -> List[Tuple[str, int, int]]:
        if self.touching and self._up_since is not None and now - self._up_since >= RELEASE_S:
            self.touching = False
            self._up_since = None
            self._steady.clear()
            return [("up", self._last.x, self._last.y)]
        return []

    def deadline(self) -> Optional[float]:
        """When ``tick`` next has something to do."""
        return self._up_since + RELEASE_S if self.touching and self._up_since is not None else None


def open_device(path: str) -> int:
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)


def event(kind: int, code: int, value: int, sec: int = 0, usec: int = 0) -> bytes:
    """One raw report, as the kernel writes it (for tests and the sample screens)."""
    return EVENT.pack(sec, usec, kind, code, value)


def press(x: int, y: int, pressure: Optional[int] = 200) -> bytes:
    data = event(EV_KEY, BTN_TOUCH, 1) + event(EV_ABS, ABS_X, x) + event(EV_ABS, ABS_Y, y)
    if pressure is not None:
        data += event(EV_ABS, ABS_PRESSURE, pressure)
    return data + event(EV_SYN, SYN_REPORT, 0)


def lift() -> bytes:
    return event(EV_KEY, BTN_TOUCH, 0) + event(EV_ABS, ABS_PRESSURE, 0) + event(EV_SYN, SYN_REPORT, 0)


# -- what a touch means -------------------------------------------------------------------------

HOLD_S = 0.25  # a touch held this long, without moving, records a voice message
SWIPE = 0.12  # moving this share of the width before then is a swipe (a page turn), not a hold
SLIDE_OFF = 0.4  # sliding this far while recording throws the recording away

Rect = Tuple[int, int, int, int]
Action = Tuple[str, ...]


class Screen(NamedTuple):
    """What is on the screen as a touch (or a key press) begins, as far as it is concerned."""
    mode: str  # the painter's: chat, rest, off, setup, signin or service
    buttons: Dict[str, Rect]
    armed_at: float  # nothing counts before this (just after the screen woke)
    buttons_armed_at: float  # and the buttons count only after this
    voice: str  # listening or transcribing, when a voice message is on screen
    can_talk: bool  # a hold here would record
    focus: str = "deny"  # the approval's choice shown, for keys
    page: int = 0  # the page on screen, counting from 0
    pages: int = 1
    prompt: str = ""  # the question on screen: an answer is only ever for the one shown as it began
    typing: bool = False  # a keyboard is plugged in and the screen takes words now
    draft: str = ""  # what has been typed and not sent
    choices: int = 0  # a question's numbered choices, which a digit picks
    turn: bool = False  # Hermes is answering (Esc stops it)
    tap_allows: bool = False  # the button_approval setting: a tap of the button allows once
    fresh: bool = False  # a fresh chat with nothing in it, and an earlier one a tap away
    chats: int = -1  # the list of chats is on screen, with this many rows (-1: it is not)


def _inside(rect: Rect, x: float, y: float) -> bool:
    left, top, width, height = rect
    return left <= x < left + width and top <= y < top + height


class Gestures:
    """Touches, in screen pixels, turned into what they mean:

    - ``("wake",)``: the screen was resting or off; that touch does nothing else;
    - ``("press", name)``: a button is held (``""`` when no longer), and ``("answer", name, prompt)``
      when it is let go of on the same button (``prompt``: the question shown as the touch began);
    - ``("pause",)``: someone touched the conversation, so its pages stop turning by themselves;
    - ``("page", 1)`` or ``("page", -1)``: a tap on the right or left half, or a swipe (beside an
      approval's buttons, a tap turns the question's pages and does nothing else);
    - ``("record",)`` as a finger lands where a hold could talk, then ``("hold",)`` once it has
      stayed for :data:`HOLD_S`, and ``("send",)`` when it lifts. A tap or a swipe ends in
      ``("drop",)``, and its audio never leaves the display;
    - ``("cancel",)``: a recording slid away from, or a tap while one is being transcribed;
    - ``("earlier",)``: a tap on a fresh chat, which goes back to the one before it.
    """

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self._touch: Optional[Dict[str, Any]] = None

    def down(self, x: float, y: float, now: float, screen: Screen) -> List[Action]:
        touch: Dict[str, Any] = {"x": x, "y": y, "at": now, "kind": "ignore", "button": "", "recording": False,
                                 "prompt": screen.prompt}
        self._touch = touch
        if now < screen.armed_at:
            return []
        if screen.mode in ("rest", "off"):
            return [("wake",)]
        if screen.voice in ("listening", "transcribing"):
            return [("cancel",)]
        for name, rect in screen.buttons.items():
            if _inside(rect, x, y):
                if now < screen.buttons_armed_at:
                    return []  # it appeared a moment ago: this touch was not meant for it
                touch.update(kind="button", button=name, rect=rect, on=True)
                return [("press", name)]
        if screen.mode != "chat":
            return []
        if screen.buttons:  # on an approval only the buttons answer; a tap elsewhere turns its pages
            touch["kind"] = "tap"
            return []
        touch["kind"] = "chat"
        touch["fresh"] = screen.fresh
        actions: List[Action] = [("pause",)]
        if screen.can_talk:
            touch["recording"] = True
            actions.append(("record",))
        return actions

    def move(self, x: float, y: float, now: float) -> List[Action]:
        touch = self._touch
        if touch is None:
            return []
        out: List[Action] = []
        touch["last_x"], touch["last_y"] = x, y
        far = max(abs(x - touch["x"]), abs(y - touch["y"]))
        if touch["kind"] == "button":
            on = _inside(touch["rect"], x, y)
            if on != touch["on"]:
                touch["on"] = on
                out.append(("press", touch["button"] if on else ""))
        elif touch["kind"] == "chat" and far > self.width * SWIPE:
            touch["kind"] = "swipe"
            if touch["recording"]:
                touch["recording"] = False
                out.append(("drop",))
        elif touch["kind"] == "voice" and far > self.width * SLIDE_OFF:
            touch.update(kind="ignore", recording=False)
            out.append(("cancel",))
        return out

    def up(self, x: float, y: float, now: float) -> List[Action]:
        touch, self._touch = self._touch, None
        if touch is None:
            return []
        kind = touch["kind"]
        if kind == "button":
            if _inside(touch["rect"], x, y):
                return [("press", ""), ("answer", touch["button"], touch["prompt"])]
            return [("press", "")]
        if kind == "voice":
            return [("send",)]
        out: List[Action] = [("drop",)] if touch["recording"] else []
        if kind == "chat":
            return out + ([("earlier",)] if touch.get("fresh") else [("page", 1 if x >= self.width / 2 else -1)])
        if kind == "swipe":
            return out + [("page", 1 if x < touch["x"] else -1)]
        if kind == "tap" and max(abs(x - touch["x"]), abs(y - touch["y"])) <= self.width * SWIPE:
            return [("page", 1 if x >= self.width / 2 else -1)]
        return out

    def tick(self, now: float) -> List[Action]:
        touch = self._touch
        if touch and touch["kind"] == "chat" and touch["recording"] and now - touch["at"] >= HOLD_S:
            touch["kind"] = "voice"
            return [("hold",)]
        return []

    def deadline(self) -> Optional[float]:
        touch = self._touch
        if touch and touch["kind"] == "chat" and touch["recording"]:
            return touch["at"] + HOLD_S
        return None

    @property
    def touching(self) -> bool:
        return self._touch is not None

    @property
    def slide(self) -> float:
        """While recording: how far the finger has slid towards cancelling, 0 to 1."""
        touch = self._touch
        if not touch or touch["kind"] != "voice":
            return 0.0
        far = max(abs(touch.get("last_x", touch["x"]) - touch["x"]), abs(touch.get("last_y", touch["y"]) - touch["y"]))
        return min(1.0, far / (self.width * SLIDE_OFF))
