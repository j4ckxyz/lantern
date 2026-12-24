"""Laying out and drawing the small display.

The screen is laid out like an app, in three parts:

- a slim bar along the top: a dot that says whether the desk is connected, who you are talking
  to, a short word for what is happening, and the time;
- the conversation, on quiet cards on true black: your last message in a tinted bubble on the
  right, Hermes's reply in a full-width card below it, Markdown laid out for a character grid;
- a dock along the bottom that says what a touch (or a key) does now: hold to talk (lit while
  held), what Hermes is doing while it works, how to send or cancel a recording, or why voice is
  off.

A reply being written follows its newest line. A finished reply too long for the screen turns its
own pages at a reading pace, breaking between paragraphs, list items or at least sentences where
it can; a tap on the right or left half (or a key) turns them by hand, an arrow at the edge says
there is more, and dots in the dock say where you are. When Hermes asks to run something, two
large buttons take the dock's place. Without touch they are slimmer: the choice a key would give
is filled and the other outlined, and the dock says which keys answer. With nothing to press at
all, the question's pages go round by themselves and the dock says to answer elsewhere. Left
alone, the screen rests on its lock screen (a clock, and Hermes's widgets below it if it has set
some), then switches off.

Drawing stays cheap: rectangles, rounded corners a row at a time, bitmap text. Motion (a page
sliding in, a new message rising, the working dots, a pulsing dot while connecting) lasts only
while something moves; otherwise :meth:`Painter.paint` says how long the screen can stay as it is,
and nothing is drawn until then.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

from . import icons
from .keys import button_code, button_label
from .canvas import Canvas, Colour, Icon, PixelFormat, blend
from .fonts import LADDER, Font, bundled
from ..theme import ThemeError, contrast, rgb
from .model import Model, quiet_hours
from .text import GAP, Line, markdown, plain, shorten

Rgb = Colour

# A widget image is a tiny pixel grid Hermes pushes (image widget data): cols, rows, a palette of
# colours and one hex digit per pixel. It never names a file or an address, and the screen only
# fills cells from the palette, so nothing Hermes sends can make the screen fetch or decode.
IMAGE_MAX_CELLS = 1024


def widget_image(data: Dict[str, Any], inner: int, lay: Any) -> Optional[Dict[str, Any]]:
    """Checked bitmap for an image widget, with the pixel scale that fits its card."""
    cols, rows = data.get("cols"), data.get("rows")
    colours, cells = data.get("colours"), data.get("cells")
    if not (isinstance(cols, int) and isinstance(rows, int) and 1 <= cols <= 64 and 1 <= rows <= 64
            and cols * rows <= IMAGE_MAX_CELLS and isinstance(cells, str) and len(cells) == cols * rows
            and isinstance(colours, list) and 1 <= len(colours) <= 16):
        return None
    palette: List[Rgb] = []
    for colour in colours:
        if not isinstance(colour, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
            return None
        palette.append((int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)))
    if not re.fullmatch(r"[0-9a-f]+", cells) or any(int(ch, 16) >= len(palette) for ch in cells):
        return None
    if cols > inner:
        return None
    # Two lines of text at most for the art itself, and never more than three pixels a cell.
    scale = max(1, min(3, (2 * lay.font.height) // rows, inner // cols))
    return {"cols": cols, "rows": rows, "scale": scale, "height": rows * scale,
            "colours": palette, "cells": cells}
Rect = Tuple[int, int, int, int]
Entry = Tuple[str, Line]  # the box a line sits in ("card", "user", "warning", "danger" or ""), and the line
_UNSET = object()


class Theme(NamedTuple):
    bg: Rgb  # the screen
    surface: Rgb  # cards
    raised: Rgb  # buttons, chips, the dock's pill
    inset: Rgb  # code inside a card
    edge: Rgb  # tracks, quiet meters, dividers; every outline on a one-colour panel
    text: Rgb
    text2: Rgb
    text3: Rgb
    accent: Rgb
    accent_dim: Rgb
    accent_soft: Rgb  # your own message's bubble
    on_accent: Rgb
    warning: Rgb
    danger: Rgb
    code: Rgb
    mono: bool = False  # one colour: shapes are outlined rather than filled


# Neutral greys, so the one colour on screen is the accent. Warning (coral) and danger (red) stay
# well apart from the amber accent. Cards on true black step up gently, so the panel's black glass
# stays black around them.
THEMES: Dict[str, Theme] = {
    "dark": Theme(bg=(0, 0, 0), surface=(24, 24, 24), raised=(46, 46, 46), inset=(8, 8, 8), edge=(60, 60, 60),
                  text=(240, 240, 240), text2=(192, 192, 192), text3=(138, 138, 138),
                  accent=(255, 176, 46), accent_dim=(115, 79, 21), accent_soft=(70, 54, 30), on_accent=(0, 0, 0),
                  warning=(255, 128, 96), danger=(255, 92, 92), code=(226, 226, 226)),
    "light": Theme(bg=(226, 226, 226), surface=(255, 255, 255), raised=(206, 206, 206), inset=(238, 238, 238),
                   edge=(190, 190, 190), text=(16, 16, 16), text2=(60, 60, 60), text3=(100, 100, 100),
                   accent=(168, 100, 0), accent_dim=(200, 161, 103), accent_soft=(244, 232, 214),
                   on_accent=(255, 255, 255), warning=(196, 70, 30), danger=(186, 28, 28), code=(24, 24, 24)),
    # A one-colour OLED: everything lit is white. Outlines, weight and filled buttons carry what
    # colour would.
    "mono": Theme(bg=(0, 0, 0), surface=(0, 0, 0), raised=(0, 0, 0), inset=(0, 0, 0), edge=(255, 255, 255),
                  text=(255, 255, 255), text2=(255, 255, 255), text3=(255, 255, 255),
                  accent=(255, 255, 255), accent_dim=(255, 255, 255), accent_soft=(0, 0, 0), on_accent=(0, 0, 0),
                  warning=(255, 255, 255), danger=(255, 255, 255), code=(255, 255, 255), mono=True),
}

# The ``accent`` setting: (on a dark screen, on a light one).
ACCENTS: Dict[str, Tuple[Rgb, Rgb]] = {
    "amber": ((255, 176, 46), (168, 100, 0)),
    "green": ((112, 208, 136), (22, 122, 58)),
    "blue": ((120, 160, 255), (38, 84, 200)),
    "white": ((255, 255, 255), (18, 18, 18)),
}

TEXT_SIZES = ("compact", "comfortable", "large")
KIND_LABEL = {"image": "Picture", "audio": "Audio", "file": "File"}
BUTTON_MIN_HEIGHT = 56
ARM_S = 0.3  # buttons answer nothing for this long after they appear or the screen wakes
CHOOSE_S = 1.0  # the one button, held this long on a choice, answers with it (keys.CHOOSE_S)
MOTION_S = 0.24  # a page sliding in, or a new message rising: three frames at twelve a second
FRAME_S = 1 / 12  # while something moves, the next frame is due this soon
WIDGET_PAGE_S = 8  # more widgets than fit: the lock screen shows the next few after this long


def theme_name(setting: str, wall: float) -> str:
    """``auto`` follows the time of day, as the desk does: light from 07:00 to 19:00."""
    if setting in THEMES:
        return setting
    hour = time.localtime(wall).tm_hour
    return "light" if setting == "auto" and 7 <= hour < 19 else "dark"


def accent_colour(setting: str, look: str = "", light: bool = False) -> Rgb:
    """The highlight colour: the look's accent if it has one, else the accent setting (one of
    ``ACCENTS``, or a colour like #3fb6ff). Both are chosen to read on black; on the light theme a
    colour is darkened until it reads there too."""
    code = look or (setting if setting.startswith("#") else "")
    try:
        colour = tuple(rgb(code)) if code else None
    except ThemeError:
        colour = None
    if colour is None:
        return ACCENTS.get(setting, ACCENTS["amber"])[1 if light else 0]
    if light:
        for _ in range(20):
            if contrast(colour, THEMES["light"].surface) >= 4.5:
                break
            colour = blend(colour, (0, 0, 0), 0.12)
    return colour  # type: ignore[return-value]


def themed(name: str, accent: str, look: str = "") -> Theme:
    theme = THEMES[name]
    if name == "mono":
        return theme
    colour = accent_colour(accent, look, name == "light")
    luminance = 0.2126 * colour[0] + 0.7152 * colour[1] + 0.0722 * colour[2]
    return theme._replace(accent=colour, accent_dim=blend(theme.bg, colour, 0.45),
                          accent_soft=blend(theme.surface, colour, 0.14 if name == "light" else 0.2),
                          on_accent=(0, 0, 0) if luminance > 140 else (255, 255, 255))


class Layout:
    """Sizes for one screen: the fonts, the bars, the cards, and how much text fits."""

    def __init__(self, width: int, height: int, text_size: str = "comfortable"):
        self.width, self.height = width, height
        base = self._base_step(width, height)
        step = base + {"compact": -1, "large": 1}.get(text_size, 0)
        step = max(0, min(step, len(LADDER) - 1))
        while step > 0 and not self._fits(step, 14, 3):
            step -= 1
        self.step = step
        (self.cols, self.rows, self.top, self.dock, self.gutter, self.pad, self.gap,
         self.radius) = self._measure(width, height, step)
        self.font, self.bold = bundled(step), bundled(step, bold=True)
        self.small, self.small_bold = bundled(_chrome(step)), bundled(_chrome(step), bold=True)
        self.tiny = bundled(0)
        # Your own message is the context, not the content: a step smaller where there is one.
        self.user = self.small if self.small.height < self.font.height else self.font
        self.body_top = self.top + self.gap // 2
        self.body_bottom = height - self.dock - self.gap // 2 if self.dock else height - self.gutter
        self.left, self.right = self.gutter, width - self.gutter  # a card's edges
        self.bubble_x, self.bubble_y = self.pad + 2, max(2, self.pad - 1)  # a bubble's padding

    @staticmethod
    def _measure(width: int, height: int, step: int) -> Tuple[int, int, int, int, int, int, int, int]:
        fw, fh = LADDER[step][:2]
        ch = LADDER[_chrome(step)][1]
        gutter = max(2, width // 80)
        pad = gap = max(3, ch // 4)
        top = ch + 4
        dock = ch + 6 if height >= 160 else 0  # the tiniest screens have no room for one
        bottom = height - dock - gap // 2 if dock else height - gutter
        cols = (width - 2 * gutter - 2 * pad) // fw
        rows = (bottom - top - gap // 2 - 2 * pad) // fh
        return cols, rows, top, dock, gutter, pad, gap, max(3, ch // 3)

    def _fits(self, step: int, cols: int, rows: int) -> bool:
        c, r = self._measure(self.width, self.height, step)[:2]
        return c >= cols and r >= rows

    def _base_step(self, width: int, height: int) -> int:
        """The largest size with room for a comfortable line (28 characters) and eight rows."""
        for step in reversed(range(len(LADDER))):
            cols, rows = self._measure(width, height, step)[:2]
            if cols >= 28 and rows >= 8:
                return step
        return 0

    def has(self, ch: str) -> bool:
        return ch in self.font

    def line_font(self, line: Line) -> Tuple[Font, int]:
        """The font a line is drawn in, and how much it is scaled."""
        if line.kind == "big":
            return self.bold, 2
        if line.kind == "small":
            return self.small, 1
        if line.kind == "tiny":
            return self.tiny, 1
        if line.kind == "user":
            return self.user, 1
        return self.font, 1

    def line_height(self, line: Line) -> int:
        if line.kind in (GAP, "rule"):
            return self.font.height // 2
        if line.kind == "typing":
            return self.small.height
        if line.kind == "chip":
            return self.font.height + 4
        font, scale = self.line_font(line)
        return font.height * scale


class Painter:
    def __init__(self, width: int, height: int, fmt: PixelFormat, theme: str = "", text_size: str = ""):
        self.canvas = Canvas(width, height, fmt)
        self.width, self.height = width, height
        self.theme_override, self.size_override = theme, text_size
        self.accent_override = ""  # lantern display --accent: to see a colour before choosing it
        self._layouts: Dict[str, Layout] = {}
        self.mode = ""
        self.shown: List[str] = []  # the text drawn in the last frame, for tests and `--once`
        self.overflow: List[str] = []  # text in the last frame that did not fit where it went
        self.status = ""  # the top bar's word in the last frame
        self.hint = ""  # and the dock's
        self.buttons: Dict[str, Rect] = {}  # what can be pressed in the last frame, and where
        self.pressed = ""  # what a finger is on now: a button's name, or "talk" while a hold begins
        self.focus = "deny"  # with keys: the approval's choice a press would give (Deny to begin with)
        self.choosing: Optional[Tuple[str, float]] = None  # the one button held on a choice, since when
        self._focus_prompt: Any = None
        self.armed_at = 0.0  # touches count from this moment (the display sets it on waking)
        self.buttons_armed_at = 0.0  # and the buttons from this one: never as they appear
        self._page_key: Any = None
        self._page = 0
        self._page_at = 0.0
        self._paused = False  # a touch on this page stopped it turning by itself
        # When a page last turned by itself, which counts as activity: never yet. Not 0.0, which on
        # the monotonic clock is when the machine started, only minutes ago just after a boot.
        self._turned_at = -math.inf
        self._pages = 1
        self._slide: Optional[Tuple[int, float]] = None  # a page sliding in: which way, and since when
        self._rise_at = -math.inf  # a new exchange rising into place: since when
        self._exchange: Any = _UNSET  # the exchange on screen, to notice a new one
        self._moving = False
        self._now = 0.0

    def fonts_changed(self) -> None:
        """The lettering changed (fonts.use_folder): lay every size out again with it."""
        self._layouts.clear()

    def layout(self, text_size: str) -> Layout:
        if text_size not in self._layouts:
            self._layouts[text_size] = Layout(self.width, self.height, text_size)
        return self._layouts[text_size]

    @property
    def page(self) -> Tuple[int, int]:
        """This page and how many there are, counting from 0."""
        return self._page, self._pages

    # -- turning pages by hand -------------------------------------------------------------------

    def turn_page(self, step: int, now: float) -> bool:
        """Turn a page back or on. False when there is no page that way."""
        page = self._page + step
        if self.mode != "chat" or not 0 <= page < self._pages:
            return False
        self._page, self._page_at, self._paused = page, now, False
        self._slide = (1 if step > 0 else -1, now)
        return True

    def pause_paging(self) -> None:
        """Someone touched the screen: this page stays until they turn it."""
        self._paused = True

    # -- one frame -------------------------------------------------------------------------------

    def paint(self, model: Model, now: Optional[float] = None, wall: Optional[float] = None) -> float:
        """Draw the screen for this moment. Returns how many seconds it can stay as it is."""
        now = time.monotonic() if now is None else now
        wall = time.time() if wall is None else wall
        settings = model.settings
        name = theme_name(self.theme_override or str(settings.get("theme") or "dark"), wall)
        accent = self.accent_override or str(settings.get("accent") or "amber")
        look = "" if self.accent_override else str(model.theme.get("accent") or "")
        self.t = themed(name, accent, look)
        size = self.size_override or str(settings.get("text_size") or "comfortable")
        self.lay = self.layout(size if size in TEXT_SIZES else "comfortable")
        self.shown, self.buttons, self.overflow = [], {}, []
        self.status = self.hint = ""
        self._now, self._wall = now, wall
        self.mode = self._mode(model, now, wall)
        self.canvas.clear(self.t.bg if self.mode != "off" else (0, 0, 0))
        waits = [60 - wall % 60 + 0.05]  # the clock
        if self.mode == "off":
            waits.append(self._until_wake(model, now))
            return max(0.05, min(waits))
        if self.mode == "rest":
            waits.append(self._rest(model, wall))
            waits.append(self._until_wake(model, now))
            return max(0.05, min(waits))
        voice = model.voice_now(now)
        self._moving = False
        if self.mode == "service":
            waits.append(self._service(model, now))
        elif self.mode in ("setup", "signin"):
            self._setup(model)
        elif voice.get("state") in ("listening", "transcribing"):
            waits.append(self._voice(voice, now))
        else:
            waits.append(self._chat(model, now))
        waits.append(self._top(model, now, wall))
        waits.append(self._dock(model, now, wall))
        waits.append(self._until_wake(model, now))
        return max(0.05, min(waits))

    def frame(self, rotate: int = 0) -> bytes:
        return self.canvas.frame(rotate)

    # -- which screen ---------------------------------------------------------------------------

    def _idle_for(self, model: Model, now: float) -> float:
        return now - max(model.activity_at, self._turned_at)

    def _mode(self, model: Model, now: float, wall: float) -> str:
        if not model.service:
            return "service"
        if model.state in ("setup", "signin"):
            return model.state
        idle = self._idle_for(model, now)
        rest, off = rest_after(model.settings), float(model.settings.get("off_after_s") or 0)
        if model.locked and model.prompt is None and not model.pairing:
            # Locked by Hermes: only a person wakes it (a question for them still shows).
            dark = model.locked_off or (off and idle >= off) or quiet_hours(model.settings, wall)
            return "off" if dark else "rest"
        if model.turn is not None or model.prompt is not None or model.pairing or model.voice:
            return "chat"
        if off and idle >= off:
            return "off"
        if rest and idle >= rest:
            return "off" if quiet_hours(model.settings, wall) else "rest"
        return "chat"

    def _until_wake(self, model: Model, now: float) -> float:
        """Seconds until the screen should rest or switch off by itself."""
        idle = self._idle_for(model, now)
        later = [rest_after(model.settings) - idle, float(model.settings.get("off_after_s") or 0) - idle]
        later = [s for s in later if s > 0]
        return min(later) + 0.05 if later else math.inf

    @staticmethod
    def can_talk(model: Model) -> bool:
        """Whether holding the screen (or the button, or Space) would record, as far as what is
        on it goes."""
        return (bool(model.controls) and model.mic and model.voice_available and model.state == "ready"
                and model.turn is None and model.prompt is None and not model.pairing)

    # -- the bar along the top ----------------------------------------------------------------------

    def _top(self, model: Model, now: float, wall: float) -> float:
        """The connection dot, who you are talking to, what is happening, and the time."""
        lay, t, c = self.lay, self.t, self.canvas
        font, bold = lay.small, lay.small_bold
        c.rect(0, 0, self.width, lay.top, t.bg)
        y = (lay.top - font.height) // 2
        clock = time.strftime("%H:%M", time.localtime(wall))
        x_clock = self.width - lay.gutter - len(clock) * font.width
        self._text(x_clock, y, clock, font, t.text2, t.bg)
        word, colour, _ = self._status(model, now)
        self.status = word
        wait = math.inf
        light, pulse = self._light(model, now)
        if pulse:  # connecting: the dot breathes
            light = blend(t.accent_dim, light, 0.5 + 0.5 * math.sin(now * math.tau * 0.8))
            wait = 0.2
        size = max(4, font.height * 3 // 8)
        x = lay.gutter + 1
        c.disc(x, y + (font.height - size) // 2, size, light, t.bg)
        x += size + font.width // 2 + 1
        x_word = x_clock - (len(word) + 2) * font.width
        room = (x_word - x) // font.width - 1
        if room >= 2:  # on the tiniest screens the word for what is happening comes first
            name = shorten(model.agent if model.service else "Lantern", room, lambda ch: ch in font)
            self._text(x, y, name, bold, t.text, t.bg, right=x_word)
        self._text(x_word, y, word, font, colour, t.bg, right=x_clock)
        if model.state == "offline" and model.retry_at > now:
            wait = min(wait, 1.0)  # the countdown in the dock
        notice = model.notice
        if notice and notice[2] > now:
            wait = min(wait, notice[2] - now)
        if model.voice.get("until"):
            wait = min(wait, max(0.05, model.voice["until"] - now))
        return wait

    def _light(self, model: Model, now: float) -> Tuple[Rgb, bool]:
        """The dot: the accent when connected (breathing while connecting), coral when not."""
        t = self.t
        if model.voice.get("state") == "error":
            return t.danger, False
        if not model.service:
            return (t.text3 if now - model.service_since < 30 else t.warning), False
        if model.state == "offline":
            return t.warning, False
        if model.state == "connecting":
            return t.accent, True
        if model.state != "ready":
            return t.text3, False
        return t.accent, False

    def _status(self, model: Model, now: float) -> Tuple[str, Rgb, bool]:
        """A short word for what is happening, its colour, and whether it is ongoing."""
        t = self.t
        if not model.service:
            return ("Starting" if now - model.service_since < 30 else "Not running"), t.text3, False
        state = model.voice_now(now).get("state")
        if state == "listening":
            return "Listening", t.accent, False
        if state == "transcribing":
            return "Transcribing", t.text2, True
        if state == "error":
            return "Not sent", t.danger, False
        if model.state == "setup":
            return "Set up", t.text3, False
        if model.state == "signin":
            return "Sign in", t.text3, False
        if model.prompt:
            return "Asking", t.warning, False
        if model.state == "connecting":
            return "Connecting", t.text3, True
        if model.state == "offline":
            return "Offline", t.warning, False
        if model.turn is not None:
            running = [tool for tool in model.turn.get("tools") or [] if tool.get("state") == "running"]
            return ("Working" if running else "Writing" if model.turn.get("text") else "Thinking"), t.accent, True
        return "Ready", t.text3, False

    @staticmethod
    def _doing(turn: Dict[str, Any]) -> str:
        running = [tool for tool in turn.get("tools") or [] if tool.get("state") == "running"]
        if running:
            return str(running[-1].get("label") or running[-1].get("name") or "Working")
        status = str(turn.get("status") or "").strip()
        if status:
            return status
        return "Writing" if turn.get("text") else "Thinking"

    # -- the dock along the bottom ----------------------------------------------------------------

    def _dock(self, model: Model, now: float, wall: float) -> float:
        """What a touch does now, or what is going on. Returns how soon it changes by itself."""
        lay, t, c = self.lay, self.t, self.canvas
        if not lay.dock or ("once" in self.buttons and model.touch):
            return math.inf  # no room, or the approval's buttons stand in its place
        top = self.height - lay.dock
        c.rect(0, top, self.width, lay.dock, t.bg)  # a page sliding in passes under it
        font = lay.small
        y = top + (lay.dock - font.height) // 2
        voice = model.voice_now(now)
        state = voice.get("state")
        controls = model.controls
        if self.mode in ("service", "setup", "signin"):
            return math.inf
        if "once" in self.buttons:  # keys: which ones answer
            if controls == "keyboard" or model.keyboard:
                hints = ["← → to choose, Enter to answer", "← → choose, Enter answers"]
                if tap_allows(model):  # a key of its own as well: say what a tap of it does
                    label = button_label(model.settings.get("button"))
                    hints = [f"← → and Enter, or tap {label} to allow", f"Enter answers, {label} allows"] + hints
            elif tap_allows(model):
                hints = ["Tap to allow once, hold to deny", "Tap: allow once. Hold: deny", "Tap: allow. Hold: deny"]
            else:
                hints = ["Press to switch, hold to answer", "Press: switch. Hold: answer"]
            self._dock_text(self._fitting(hints, font), t.text2, y, centre=True)
            return math.inf
        if state == "listening":
            return self._dock_listening(voice, top, controls)
        if state == "transcribing":
            hint = {"touch": "Tap to cancel", "keyboard": "Esc to cancel", "button": "Press to cancel"}.get(controls)
            if hint:
                self._dock_text(hint, t.text2, y, centre=True)
            return math.inf
        right = self._page_dots(top) if model.prompt is None else self.width - lay.gutter
        notice = model.notice_now(now)
        if model.chats is not None and self.mode == "chat" and not notice:
            hints = ["↑ ↓ to choose, Enter opens, Esc closes", "↑ ↓, Enter opens, Esc closes", "↑ ↓ and Enter"]
            self._dock_text(self._fitting(hints, font), t.text2, y, centre=True)
            return math.inf
        if self.composing(model) and not notice:
            self._dock_compose(model, top, right)
            return math.inf
        if model.prompt is not None:
            self._dock_text("Answer this on another device", t.warning, y, right=right)
        elif notice:
            colour = {"error": t.danger, "warning": t.warning}.get(notice[1], t.text2)
            self._dock_text(notice[0], colour, y, right=right)
        elif model.state == "offline":
            left = max(0, math.ceil(model.retry_at - now))
            self._dock_text(f"Trying again in {left} s" if left else "Trying again", t.warning, y, right=right)
            return 1.0 if left else math.inf
        elif model.state == "connecting":
            self._dock_text("Connecting to Hermes", t.text3, y, right=right)
        elif model.turn is not None:
            return self._dock_working(model.turn, y, now, wall, right)
        elif self.can_talk(model):
            self._dock_talk(model, top, right)
        elif controls and model.state == "ready" and model.prompt is None:
            if not model.mic:
                self._dock_text("No microphone: plug one in", t.text3, y, right=right, picture=icons.MIC_OFF)
            elif not model.voice_available:
                self._dock_text("Voice needs a key: lantern stt-key", t.text3, y, right=right,
                                picture=icons.MIC_OFF)
        return math.inf

    def _fitting(self, options: Sequence[str], font: Font, room: Optional[int] = None) -> str:
        """The first of ``options`` that fits ``room`` pixels (the dock, by default), else the last."""
        room = self.width - 2 * self.lay.gutter - 4 if room is None else room
        return next((text for text in options if len(text) * font.width <= room), options[-1])

    def _dock_text(self, text: str, colour: Rgb, y: int, centre: bool = False, right: Optional[int] = None,
                   picture: Optional[Icon] = None) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        font = lay.small
        right = self.width - lay.gutter if right is None else right
        x = lay.gutter + 2
        if picture is not None:
            k = _icon_scale(font)
            c.icon(x, y + (font.height - picture.height * k) // 2, picture, colour, k)
            x += picture.width * k + font.width // 2 + 1
        room = max(0, (right - x - 2) // font.width)
        text = shorten(text, room, lambda ch: ch in font)
        if centre:
            x = (self.width - len(text) * font.width) // 2
        self._text(x, y, text, font, colour, t.bg, right=right)
        self.hint = text

    def _dock_talk(self, model: Model, top: int, right: int) -> None:
        """"Hold to talk" on a pill in the middle, lit while a finger (or a key) is down. With keys
        it names the one to hold, where there is room."""
        lay, t, c = self.lay, self.t, self.canvas
        font = lay.small
        held = self.pressed == "talk"
        k = _icon_scale(font)
        h = min(lay.dock - 2, font.height + 4)
        extra = icons.MIC.width * k + font.width + 2 * (font.width + 4)  # the pill around the words
        labels = {"button": ["Hold the button to talk"], "keyboard": ["Hold Space to talk"]}.get(model.controls, [])
        label = self._fitting(labels + ["Hold to talk"], font, right - 4 - lay.gutter - extra)
        w = extra + len(label) * font.width
        x = (self.width - w) // 2
        if x + w > right - 4:  # page dots on a narrow screen: move over
            x = max(lay.gutter, right - 4 - w)
        y = top + (lay.dock - h) // 2
        fill, ink = (t.accent, t.on_accent) if held else (t.raised, t.text2)
        if t.mono and not held:
            c.outline(x, y, w, h, h / 2, t.edge, t.bg)
            fill = t.bg
        else:
            c.round_rect(x, y, w, h, h / 2, fill, t.bg)
        ix = x + font.width + 4
        c.icon(ix, y + (h - icons.MIC.height * k) // 2, icons.MIC, t.accent if not held and not t.mono else ink, k)
        self._text(ix + icons.MIC.width * k + font.width, y + (h - font.height) // 2, label, font, ink, fill, right=x + w)
        self.hint = label

    def composing(self, model: Model) -> bool:
        """Whether the dock is the message box: a keyboard is plugged in, Hermes can be written to,
        and there is something typed or nothing else to show (what Hermes is doing, say)."""
        prompt = model.prompt
        return (model.keyboard and self.mode == "chat" and model.state == "ready" and model.service
                and not model.voice_now(time.monotonic()).get("state")
                and (prompt is None or prompt.get("kind") == "clarify")
                and (bool(model.draft) or model.turn is None or prompt is not None))

    def _dock_compose(self, model: Model, top: int, right: int) -> None:
        """The message box, as on the desk's screen: "Message Hermes" until something is typed,
        then the end of what has been typed and a cursor. One line: what scrolled away to the left
        is shown by an ellipsis."""
        lay, t, c = self.lay, self.t, self.canvas
        font = lay.small
        h = min(lay.dock - 2, font.height + 6)
        x, w = lay.gutter, right - 4 - lay.gutter
        y = top + (lay.dock - h) // 2
        fill = t.bg if t.mono else t.surface
        c.round_rect(x, y, w, h, h / 2, t.edge, t.bg)  # an edge, as the desk's message box has
        c.round_rect(x + 1, y + 1, w - 2, h - 2, (h - 2) / 2, fill, t.edge)
        pad = max(font.width, h // 2)
        room = max(1, (w - 2 * pad) // font.width)
        ty = y + (h - font.height) // 2
        draft = model.draft.replace("\n", " ")
        if not draft:
            prompt = model.prompt
            if prompt is not None:
                options = (["Type an answer, or its number", "An answer, or its number", "Type an answer"]
                           if prompt.get("choices") else ["Type an answer, then Enter", "Type an answer"])
            elif self.can_talk(model):
                key = "Space" if model.controls == "keyboard" else button_label(model.settings.get("button"))
                options = [f"Message {model.agent}, or hold {key} to talk", f"Type, or hold {key} to talk",
                           f"Message {model.agent}"]
            else:
                options = [f"Message {model.agent}", "Message"]
            label = self._fitting(options, font, w - 2 * pad)
            self._text(x + pad, ty, shorten(label, room, lambda ch: ch in font), font, t.text3, fill, right=x + w - pad)
            self.hint = label
            return
        shown = draft if len(draft) < room else "…" + draft[-(room - 2):]
        shown = "".join(ch if ch in font else "?" for ch in shown)
        self._text(x + pad, ty, shown, font, t.text, fill, right=x + w - pad)
        cx = x + pad + len(shown) * font.width
        c.rect(cx, ty, max(2, font.width // 2), font.height, t.accent)
        self.hint = draft

    def _dock_working(self, turn: Dict[str, Any], y: int, now: float, wall: float, right: int) -> float:
        """Three lights in a slow wave, what Hermes is doing, and for how long."""
        lay, t, c = self.lay, self.t, self.canvas
        font = lay.small
        size = max(3, font.height // 4 + 1)
        top = y + (font.height - size) // 2
        lit = int(now * 5) % 3
        x = lay.gutter + 2
        if turn.get("text"):  # before the reply starts, its bubble of dots is the one that moves
            for n in range(3):
                c.disc(x + n * (size + 3), top, size, t.accent if n == lit else t.accent_dim, t.bg)
            x += 3 * (size + 3) + font.width // 2
        started = turn.get("started")
        seconds = ""
        if isinstance(started, (int, float)) and started > 0 and wall - started >= 2:
            seconds = f"{int(wall - started)} s"
            self._text(right - len(seconds) * font.width, y, seconds, font, t.text3, t.bg, right=right)
        room = max(0, (right - x) // font.width - (len(seconds) + 1 if seconds else 0))
        doing = shorten(self._doing(turn), room, lambda ch: ch in font)
        self._text(x, y, doing, font, t.text2, t.bg, right=right)
        self.hint = doing
        return 0.2

    def _dock_listening(self, voice: Dict[str, Any], top: int, controls: str) -> float:
        """Let go to send; slide away to cancel, with a track that fills as the finger slides (or
        with a keyboard, Esc to cancel)."""
        lay, t, c = self.lay, self.t, self.canvas
        font = lay.small
        y = top + (lay.dock - font.height) // 2
        slide = max(0.0, min(1.0, float(voice.get("slide") or 0.0)))
        if slide < 0.08:
            hints = {"touch": ["Let go to send. Slide away to cancel"],  # narrow: sliding shows the rest
                     "keyboard": ["Let go to send. Esc to cancel"]}.get(controls, [])
            if controls:
                self._dock_text(self._fitting(hints + ["Let go to send"], font), t.text2, y, centre=True)
            return math.inf
        x0, x1 = lay.gutter, self.width - lay.gutter
        h = min(lay.dock - 2, font.height + 4)
        ty = top + (lay.dock - h) // 2
        track, tint = (t.bg, t.edge) if t.mono else (t.raised, blend(t.raised, t.warning, 0.45))
        if t.mono:
            c.outline(x0, ty, x1 - x0, h, h / 2, t.edge, t.bg)
        else:
            c.round_rect(x0, ty, x1 - x0, h, h / 2, track, t.bg)
        fill = max(int(h), int((x1 - x0) * slide))
        c.round_rect(x0, ty, fill, h, h / 2, tint, track)
        text = shorten("Keep sliding to cancel", (x1 - x0) // font.width - 2, lambda ch: ch in font)
        x = (self.width - len(text) * font.width) // 2
        for n, ch in enumerate(text):  # each letter on what is under it: the filled track or not
            cx = x + n * font.width
            under = tint if cx + font.width // 2 < x0 + fill else track
            ink = (t.bg if under == tint else t.text) if t.mono else t.text
            self._text(cx, y, ch, font, ink, under, right=x1)
        self.hint = text
        return math.inf

    def _page_dots(self, top: int) -> int:
        """Where you are in a reply of several pages, at the dock's right. Returns where they start."""
        lay, t, c = self.lay, self.t, self.canvas
        right = self.width - lay.gutter - 2
        if self.mode != "chat" or self._pages <= 1:
            return right + 2
        font = lay.small
        if self._pages > 6:
            label = f"{self._page + 1}/{self._pages}"
            x = right - len(label) * font.width
            self._text(x, top + (lay.dock - font.height) // 2, label, font, t.text3, t.bg)
            return x - font.width
        size, step = 5, 9
        x = right - (self._pages - 1) * step - size
        y = top + (lay.dock - size) // 2
        for n in range(self._pages):
            current = n == self._page
            c.disc(x + n * step, y, size, t.accent if current else t.edge, t.bg)
        return x - font.width

    # -- the conversation -------------------------------------------------------------------------

    def _motion(self, now: float) -> Tuple[int, int]:
        """How far the conversation is from where it settles: a page sliding in from the side it
        came from, or a new exchange rising a little. Eased, and over in a quarter of a second."""
        dx = dy = 0
        if self._slide is not None:
            direction, since = self._slide
            p = (now - since) / MOTION_S
            if 0 <= p < 1:
                dx = int(round(direction * (self.width // 10) * (1 - p) ** 2))
            else:
                self._slide = None
        p = (now - self._rise_at) / MOTION_S
        if 0 <= p < 1:
            dy = int(round(self.lay.font.height * 0.6 * (1 - p) ** 2))
        self._moving = bool(dx or dy)
        return dx, dy

    def _chat(self, model: Model, now: float) -> float:
        lay = self.lay
        top, bottom = lay.body_top, lay.body_bottom
        wait = math.inf
        prompt = model.prompt
        if prompt is not None and prompt.get("kind") == "approval" and model.controls:
            if prompt.get("id") != self._focus_prompt:  # a new question: Deny is the choice to begin with
                self._focus_prompt, self.focus, self.choosing = prompt.get("id"), "deny", None
            bottom, wait = self._buttons(now, model)
        user, _ = model.exchange()
        exchange = (user or {}).get("id")
        if self._exchange is not _UNSET and exchange != self._exchange and model.prompt is None:
            self._rise_at = now
        self._exchange = exchange
        notes, entries = self._entries(model)
        if not entries:
            self._page_key, self._pages = None, 1
            return min(wait, self._empty(model, notes, top, bottom))
        entries = notes + entries
        room = bottom - top
        dx, dy = self._motion(now)
        if self._moving:
            wait = FRAME_S
        if model.turn is not None and model.prompt is None:
            self._page_key, self._pages = None, 1
            self._draw(_tail(entries, room, lay), top, bottom, dx, dy)
            return wait
        pages = _paginate(entries, room, lay)
        if model.prompt is not None:
            key: Any = ("prompt", model.prompt.get("id"), lay.cols, len(pages))
        else:
            last = model.messages[-1] if model.messages else {}
            key = (last.get("id"), len(str(last.get("text") or "")), lay.cols, len(pages))
        if key != self._page_key:
            self._page_key, self._page, self._page_at, self._paused = key, 0, now, False
            self._slide = None
        self._pages = len(pages)
        self._page = min(self._page, len(pages) - 1)
        # A question nobody here can page through (no touch, no keyboard) goes round by itself.
        cycle = model.prompt is not None and model.controls in ("", "button")
        if len(pages) > 1 and not self._paused and (model.prompt is None or cycle):
            due = self._page_at + _dwell(pages[self._page])
            if now >= due and (cycle or self._page < len(pages) - 1):
                self._page, self._page_at = (self._page + 1) % len(pages), now
                self._turned_at = now
                self._slide = (1 if self._page else -1, now)
                dx, dy = self._motion(now)
                wait = FRAME_S
                due = now + _dwell(pages[self._page])
            if cycle or self._page < len(pages) - 1:
                wait = min(wait, due - now)
        card_top, card_bottom = self._draw(pages[self._page], top, bottom, dx, dy)
        self._edges(card_top - dy, card_bottom - dy)
        return wait

    def _edges(self, top: int, bottom: int) -> None:
        """An arrow at the edge where there is another page that way."""
        if self._pages <= 1:
            return
        t, c = self.t, self.canvas
        y = top + (bottom - top - icons.CHEVRON_LEFT.height) // 2
        if self._page > 0:
            c.icon(0, y, icons.CHEVRON_LEFT, t.text3)
        if self._page < self._pages - 1:
            c.icon(self.width - icons.CHEVRON_RIGHT.width, y, icons.CHEVRON_RIGHT, t.accent)

    def _buttons(self, now: float, model: Model) -> Tuple[int, float]:
        """"Deny" and "Allow once". With touch they are big, in place of the dock. With keys they
        are slimmer, above a dock that says which keys answer: the choice a press would give is
        filled and the other outlined, and holding the one button fills it from the left until it
        answers. Returns where the card above must stop, and how soon they change by themselves."""
        lay, t, c = self.lay, self.t, self.canvas
        keyed = bool(model.keys)
        # The choice a press gives is solid: the focus, or with the button alone, what a tap gives.
        shown = "once" if tap_allows(model) and not model.keyboard else self.focus
        if model.touch:
            height = min(max(BUTTON_MIN_HEIGHT, lay.font.height * 2 + 16), self.height * 2 // 5)  # (tiny screens)
            top = self.height - lay.gutter - height
        else:
            height = min(lay.font.height + 14, self.height // 4)
            top = self.height - (lay.dock or lay.gutter) - height
        gap = lay.gutter
        half = (self.width - 2 * lay.gutter - gap) // 2
        armed_at = self.buttons_armed_at = max(self.armed_at, model.prompt_at + ARM_S)
        armed = now >= armed_at
        wait = armed_at - now if not armed else math.inf
        radius = lay.radius + 3
        for name, label, picture, x in (("deny", "Deny", icons.CROSS, lay.gutter),
                                         ("once", "Allow once", icons.CHECK, lay.gutter + half + gap)):
            pressed = armed and self.pressed == name
            primary = name == "once"
            if keyed:  # the choice shown is solid, the other an outline
                solid = (t.accent, t.on_accent) if primary and not t.mono else (t.text, t.bg)
                fill, ink = solid if name == shown else (t.bg, t.text2)
            else:
                fill, ink = (t.accent, t.on_accent) if primary else (t.raised, t.text)
                solid = (fill, ink)
            if not armed:  # appearing: not yet answerable, and it looks it
                if keyed:
                    fill, ink = (blend(t.bg, fill, 0.45) if fill != t.bg else t.bg), t.text3
                else:
                    fill, ink = (blend(t.raised, t.accent, 0.3) if primary else t.raised), t.text3
            elif pressed:
                fill = blend(fill, t.bg if keyed else t.text, 0.3)  # lighter on dark, darker on light
            split = x + half  # the fill reaches this far (all the way, unless being held)
            choosing = self.choosing if armed and self.choosing and self.choosing[0] == name else None
            if choosing:  # held: an outline that fills, left to right, until it answers
                done = max(0.0, min(1.0, (now - choosing[1]) / CHOOSE_S))
                split = x + max(int(height), int(half * done))
                fill, ink = t.bg, t.text
                wait = FRAME_S
            if t.mono and not keyed:
                solid_now = primary != pressed  # one colour: the primary is filled, and a press swaps
                fill, ink = (t.text, t.bg) if solid_now and armed else (t.bg, t.text)
                solid = (t.text, t.bg)
            if fill == t.bg:
                c.outline(x, top, half, height, radius, t.edge if not choosing else solid[0], t.bg,
                          2 if pressed or choosing else 1)
            else:
                c.round_rect(x, top, half, height, radius, fill, t.bg)
                if pressed and not t.mono:  # an edge while held, so a stylus press shows
                    c.outline(x, top, half, height, radius, t.text, fill, 2)
            if choosing:
                c.round_rect(x, top, split - x, height, radius, solid[0], t.bg)
            self._label(x, top, half, height, label, picture, split, solid if choosing else (fill, ink), (fill, ink))
            self.buttons[name] = (x, top, half, height)
            self.shown.append(f"[{label}]")
        return top - lay.gap, wait

    def _label(self, x: int, top: int, w: int, h: int, label: str, picture: Icon, split: int,
               left: Tuple[Rgb, Rgb], right: Tuple[Rgb, Rgb]) -> None:
        """A button's picture and words, centred, each part on what is under it: ``left`` (fill,
        ink) before ``split`` and ``right`` after."""
        lay, c = self.lay, self.canvas
        room = w - 12
        font = lay.bold if len(label) * lay.bold.width + picture.width + 8 <= room else lay.small_bold
        k = _icon_scale(font)
        mark = picture.width * k + font.width // 2 + 2
        if mark + len(label) * font.width > room:  # a tiny screen: the words matter more
            mark = 0
        text = shorten(label, room // font.width, lambda ch: ch in font)
        lx = x + (w - mark - len(text) * font.width) // 2
        if mark:
            under = left if lx + picture.width * k // 2 < split else right
            c.icon(lx, top + (h - picture.height * k) // 2, picture, under[1], k)
        ty = top + (h - font.height) // 2
        if split >= lx + mark + len(text) * font.width:
            self._text(lx + mark, ty, text, font, left[1], left[0], right=x + w)
            return
        for n, ch in enumerate(text):
            cx = lx + mark + n * font.width
            fill, ink = left if cx + font.width // 2 < split else right
            self._text(cx, ty, ch, font, ink, fill, right=x + w)

    # -- what goes on the cards -----------------------------------------------------------------

    def _entries(self, model: Model) -> Tuple[List[Entry], List[Entry]]:
        """The notes above the conversation (what is wrong), and the conversation itself."""
        lay = self.lay
        cols, has = lay.cols, lay.has
        notes: List[Entry] = []
        if model.prompt:
            return notes, [("card", line) for line in self._prompt_lines(model.prompt, numbered=model.keyboard)]
        if model.chats is not None:
            return notes, self._chat_list(model, notes)
        if model.voice.get("state") == "error":
            notes += _boxed("danger", plain(str(model.voice.get("error") or ""), cols, has, style="error"))
        if model.state == "offline" and model.error:
            notes += _boxed("warning", plain(model.error, cols, has, style="warn"))
        if model.touch and model.settings.get("touch_calibration") is None:
            if notes and notes[-1][0] == "warning":
                notes.append(("warning", Line(kind=GAP)))
            notes += _boxed("warning", plain("Touch isn't calibrated yet. Over SSH, run:", cols, has, style="warn")
                            + [_chip("lantern display --calibrate", lay)])
        out: List[Entry] = []
        if model.pairing:
            out += _boxed("card", self._pairing_lines(model.pairing))
        user, replies = model.exchange()
        if user is not None:
            out += _boxed("user", self._bubble(str(user.get("text") or "")))
            if user.get("error"):
                out += _boxed("danger", plain(str(user["error"]), cols, has, style="error"))
        card: List[Line] = []
        for reply in replies:
            if card:
                card.append(Line(kind=GAP))
            if reply.get("command") and user is None:
                out += _boxed("user", self._bubble(str(reply["command"])))
            card += markdown(str(reply.get("text") or ""), cols, has)
            if reply.get("media") and reply.get("text"):
                card.append(Line(kind=GAP))
            for item in reply.get("media") or []:
                kind = str(item.get("kind"))
                kind = kind if kind in KIND_LABEL else "file"
                lines = plain(f"{KIND_LABEL[kind]}: {item.get('name') or 'untitled'}", cols - 2, has, style="dim",
                              kind="media")
                lines[0].kind = f"media:{kind}"  # its picture goes before the first line
                card += lines
            if reply.get("error"):
                card += plain(str(reply["error"]), cols, has, style="error")
        if model.turn is not None and model.turn.get("text"):
            if card:
                card.append(Line(kind=GAP))
            card += markdown(str(model.turn["text"]), cols, has)
        elif model.turn is not None and not card:  # thinking: a bubble of three dots, as in any chat
            card = [Line(kind="typing")]
        out += _boxed("card", card)
        if not (user or replies or card) and not model.pairing:
            return notes, self._fresh(model) if model.going_back else []
        return notes, out

    def _fresh(self, model: Model) -> List[Entry]:
        """A new chat after a quiet spell: what starts it, and the earlier one a key or tap away."""
        lay = self.lay
        cols, has = lay.cols, lay.has
        talk = model.mic and model.voice_available
        hint = {
            "keyboard": "Type to start it. ← goes back to the earlier chat, and Ctrl+O lists them all.",
            "button": "Tap the button for the earlier chat" + (", or hold it to talk." if talk else "."),
            "touch": "Tap for the earlier chat" + (", or hold to talk." if talk else "."),
        }.get(model.controls, "The next message starts it.")
        earlier = model.earlier or {}
        when = _ago(earlier.get("last_active"), self._wall)
        card = plain("Earlier chat" + (f", {when}" if when else ""), cols, has, style="dim")
        preview = str(earlier.get("preview") or earlier.get("title") or "")
        if preview:
            card += plain(preview, cols, has, most=2)
        return (_boxed("", plain("New chat", cols, has, style="head") + plain(hint, cols, has, style="dim"))
                + _boxed("card", card))

    def _chat_list(self, model: Model, notes: Sequence[Entry]) -> List[Entry]:
        """The chats to go back to (Ctrl+O): each on a card, the chosen one marked, as many as fit
        around it."""
        lay = self.lay
        cols, has = lay.cols, lay.has
        rows = model.chats or []
        head = _boxed("", plain("Earlier chats", cols, has, style="head"))
        if not rows:
            return head + _boxed("", plain("Looking…" if model.chats_loading else "No earlier chats yet.",
                                           cols, has, style="dim"))
        cards: List[List[Entry]] = []
        for n, row in enumerate(rows):
            chosen = n == model.chat_at
            ts = row.get("last_active")
            title = _when(ts, self._wall) if ts else "Not used yet"
            if row.get("id") == model.session_id:
                title += " (open)"
            lines = plain(title, cols, has, style="head" if chosen else "", first="› " if chosen else "  ", rest="  ")
            lines += plain(str(row.get("preview") or "Nothing said yet"), cols, has, style="dim", first="  ",
                           rest="  ", most=1)
            cards.append(_boxed(f"pick{n}" if chosen else f"row{n}", lines))
        room = lay.body_bottom - lay.body_top - (_cost(list(notes), lay) + lay.gap if notes else 0)

        def fits(a: int, b: int) -> bool:
            return _cost(head + [e for c in cards[a:b] for e in c], lay) <= room

        # From the top while the chosen row still fits; then as many after it as there is room for.
        start, end = 0, model.chat_at + 1
        while start < model.chat_at and not fits(start, end):
            start += 1
        while end < len(cards) and fits(start, end + 1):
            end += 1
        return head + [e for c in cards[start:end] for e in c]

    def _bubble(self, text: str) -> List[Line]:
        """Your own message, two lines at most (three where the screen is tall)."""
        lay = self.lay
        width = lay.right - lay.left - 3 * lay.font.width - 2 * lay.bubble_x
        most = 3 if lay.rows >= 12 else 2
        return plain(text, max(8, width // lay.user.width), lambda ch: ch in lay.user, style="user", kind="user",
                     most=most)

    def _prompt_lines(self, prompt: Dict[str, Any], numbered: bool = False) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        lines = plain(str(prompt.get("title") or "Hermes is asking"), cols, has, style="head")
        if prompt.get("text") and prompt.get("text") != prompt.get("title"):
            lines += plain(str(prompt["text"]), cols, has, style="quote")
        if prompt.get("command"):
            lines.append(Line(kind=GAP))
            lines += markdown("```\n" + str(prompt["command"]) + "\n```", cols, has)
        if prompt.get("kind") == "clarify":
            choices = [str(choice.get("label") or "") for choice in prompt.get("choices") or []]
            if choices:
                lines.append(Line(kind=GAP))
            for n, label in enumerate(choices, 1):
                mark = f"{n} " if numbered and n < 10 else "• "
                lines += plain(label, cols, has, first=mark, rest="  ")
        return lines

    def _pairing_lines(self, pairing: Dict[str, Any]) -> List[Line]:
        lay = self.lay
        cols, has = lay.cols, lay.has
        address = str(pairing.get("url") or "").split("?", 1)[0]
        if not address:
            address = next((a for a in pairing.get("addresses") or [] if a), "")
        lines = plain("On your phone, open", cols, has, style="quote")
        lines.append(_one_line(address, lay, style="link"))  # an address must never break in two
        lines += plain("and enter the code", cols, has, style="quote")
        code = str(pairing.get("code") or "")
        if code:
            big = len(code) * lay.bold.width * 2 <= lay.right - lay.left - 2 * lay.pad
            lines.append(Line([(code, "head")], "big" if big else "text"))
        return lines

    def _setup_lines(self, model: Model) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        if model.state == "setup":
            lines = plain("Set up Lantern", cols, has, style="head")
        else:
            lines = plain("Sign in to Hermes", cols, has, style="head")
            if model.error and not model.pairing and model.error.rstrip(".") != "Signed out":
                lines += plain(model.error, cols, has, style="quote")
        lines.append(Line(kind=GAP))
        if model.pairing:  # setting up from a phone: its address and code are all that matter now
            return lines + self._pairing_lines(model.pairing)
        if model.state == "setup":
            lines += plain("Over SSH, give it your Hermes address:", cols, has, style="quote")
            command = "lantern setup <address>"
        else:
            lines += plain("Over SSH, run:", cols, has, style="quote")
            command = "lantern signin"
        lines.append(_chip(command, self.lay))
        lines.append(Line(kind=GAP))
        lines += plain("Or set it up from your phone:", cols, has, style="quote")
        lines.append(_chip("lantern pair", self.lay))
        return lines

    # -- screens of their own ---------------------------------------------------------------------

    def _setup(self, model: Model) -> None:
        """Setting up or signing in: one card, in the middle."""
        lay = self.lay
        entries = _boxed("card", self._setup_lines(model))
        room = lay.body_bottom - lay.body_top
        page = _paginate(entries, room, lay)[0]
        top = lay.body_top + max(0, (room - _cost(page, lay)) // 2)
        self._draw(page, top, lay.body_bottom)

    def _service(self, model: Model, now: float) -> float:
        """The service is starting (a moment's wait), or is not running (what to check)."""
        lay, t, c = self.lay, self.t, self.canvas
        cols, has = lay.cols, lay.has
        room = lay.body_bottom - lay.body_top
        if now - model.service_since < 30:
            title = shorten("Starting Lantern", cols, has)
            size, ring = 5, max(10, lay.font.height // 2 + 2)
            block = ring * 2 + size + lay.gap * 2 + lay.bold.height
            y = lay.body_top + max(0, (room - block) // 2)
            cx, cy = self.width // 2, y + ring
            lit = int(now * 8) % 8
            for n in range(8):  # eight lights in a circle, one bright, going round
                angle = n * math.tau / 8 - math.tau / 4
                colour = t.accent if n == lit else blend(t.edge, t.accent_dim, 0.5 if (lit - n) % 8 == 1 else 0)
                c.disc(int(cx + ring * math.cos(angle)) - size // 2, int(cy + ring * math.sin(angle)) - size // 2,
                       size, colour, t.bg)
            y += ring * 2 + size + lay.gap * 2
            self._text((self.width - len(title) * lay.bold.width) // 2, y, title, lay.bold, t.text, t.bg)
            self.shown.append(title)
            return 0.125
        lines = plain("Lantern isn't running", cols, has, style="head") + [Line(kind=GAP)]
        lines += plain("Check it over SSH:", cols, has, style="quote") + [_chip("systemctl status lantern", lay)]
        entries = _boxed("card", lines)
        top = lay.body_top + max(0, (room - _cost(entries, lay)) // 2)
        self._draw(entries, top, lay.body_bottom)
        return math.inf

    def _empty(self, model: Model, notes: List[Entry], top: int, bottom: int) -> float:
        """Nothing said yet: what to do first, around a picture of what it is."""
        lay, t, c = self.lay, self.t, self.canvas
        if notes:
            notes = _tail(notes, bottom - top, lay)  # (they are short)
            self._draw(notes, top, bottom)
            top += _cost(notes, lay) + lay.gap
            if bottom - top < lay.bold.height:
                return math.inf  # a tiny screen: the notes are what matters
        small = lay.small
        controls = model.controls
        hold = {"touch": "Hold anywhere on the screen", "button": "Hold the button",
                "keyboard": "Hold Space"}.get(controls, "")
        if model.keyboard and model.mic and model.voice_available:
            title, sub, picture = (f"Talk to {model.agent}",
                                   f"Type below and press Enter, or {hold[:1].lower() + hold[1:]} and speak.", "mic")
        elif model.keyboard:
            title, sub, picture = (f"Message {model.agent}",
                                   "Type below and press Enter. Start with / for one of Hermes's commands.", "")
        elif hold and model.mic and model.voice_available:
            title, sub, picture = f"Talk to {model.agent}", f"{hold} and speak. Let go to send.", "mic"
        elif hold and model.mic:
            title, sub, picture = "Voice is off", model.voice_error or "Voice needs an OpenRouter key.", "off"
        elif model.mic and model.voice_available:  # nothing to press: what would make talking possible
            title, sub, picture = "Nothing here yet", ("Plug in a keyboard or a button to talk, or use "
                                                      "lantern chat over SSH."), ""
        else:
            title, sub, picture = "Nothing here yet", ("Send Hermes a message with lantern chat over SSH, "
                                                      "and the reply shows here."), ""
        cols = (lay.right - lay.left - 2 * lay.pad) // small.width
        subs = plain(sub, cols, lambda ch: ch in small, style="dim")[:3]
        subs = subs[:max(0, (bottom - top - lay.bold.height - lay.gap) // small.height)]
        title = shorten(title, lay.cols, lay.has)
        disc = min(lay.font.height * 2 + 8, (bottom - top) // 3) if picture else 0
        block = (disc + lay.gap * 2 if disc >= 24 else 0) + lay.bold.height + lay.gap + small.height * len(subs)
        if block > bottom - top:
            disc, block = 0, lay.bold.height + lay.gap + small.height * len(subs)
        y = top + max(0, (bottom - top - block) // 2)
        if disc >= 24:
            x = (self.width - disc) // 2
            if t.mono:
                c.outline(x, y, disc, disc, disc / 2, t.edge, t.bg)
            else:
                c.disc(x, y, disc, t.surface, t.bg)
            if picture == "mic":
                self._big_mic(self.width // 2, y + disc // 2, disc * 0.56, t.accent, t.surface if not t.mono else t.bg)
            else:
                ix, iy = self.width // 2 - icons.MIC_OFF.width, y + disc // 2 - icons.MIC_OFF.height
                c.icon(ix, iy, icons.MIC_OFF, t.text3, 2)
            y += disc + lay.gap * 2
        self._text((self.width - len(title) * lay.bold.width) // 2, y, title, lay.bold, t.text, t.bg)
        self.shown.append(title)
        y += lay.bold.height + lay.gap
        for line in subs:
            self._text((self.width - len(line.text) * small.width) // 2, y, line.text, small, t.text3, t.bg)
            self.shown.append(line.text)
            y += small.height
        return math.inf

    # -- a voice message ------------------------------------------------------------------------

    def _voice(self, voice: Dict[str, Any], now: float) -> float:
        """Listening: a microphone that swells with your voice, the seconds so far and the sound
        as it comes. Transcribing: the same sound, with a light passing over it."""
        lay, t, c = self.lay, self.t, self.canvas
        listening = voice.get("state") == "listening"
        slide = max(0.0, min(1.0, float(voice.get("slide") or 0.0)))
        level = max(0.0, min(1.0, float(voice.get("level") or 0.0)))
        levels = [max(0.0, min(1.0, float(v))) for v in voice.get("levels") or []]
        top, bottom = lay.body_top, lay.body_bottom
        room = bottom - top
        disc = max(28, min(64, room * 3 // 10)) & ~1
        halo = disc // 3
        wave_h = max(12, disc // 2)
        block = disc + halo + lay.gap + lay.bold.height + lay.gap + wave_h
        if block > room:  # a small screen: no waveform
            wave_h, block = 0, disc + halo + lay.gap + lay.bold.height
        if block > room:  # a tiny one: the words alone
            disc = halo = 0
            block = lay.bold.height
        y = top + max(0, (room - block) // 2)
        cx, cy = self.width // 2, y + (disc + halo) // 2
        colour = blend(t.accent, t.warning, slide) if listening else t.raised
        if not disc:
            pass
        elif listening:
            grow = int(halo * min(1.0, math.sqrt(level) * 1.4))
            if grow >= 2 and not t.mono:
                size = disc + grow
                c.disc(cx - size // 2, cy - size // 2, size, blend(t.bg, colour, 0.3), t.bg)
            under = blend(t.bg, colour, 0.3) if grow >= 2 and not t.mono else t.bg
            c.disc(cx - disc // 2, cy - disc // 2, disc, colour, under)
            self._big_mic(cx, cy, disc * 0.55, t.on_accent, colour)
        else:
            if t.mono:
                c.outline(cx - disc // 2, cy - disc // 2, disc, disc, disc / 2, t.edge, t.bg)
            else:
                c.disc(cx - disc // 2, cy - disc // 2, disc, t.raised, t.bg)
            self._big_mic(cx, cy, disc * 0.55, t.text2, t.raised if not t.mono else t.bg)
        y += disc + halo + (lay.gap if disc else 0)
        if listening:
            seconds = max(0, int(now - float(voice.get("since") or now)))
            title, clock = "Listening", f"{seconds // 60}:{seconds % 60:02d}"
            w = (len(title) + 2) * lay.bold.width + len(clock) * lay.font.width
            x = (self.width - w) // 2
            x = self._text(x, y, title, lay.bold, blend(t.accent, t.warning, slide), t.bg)
            self._text(x + 2 * lay.bold.width, y, clock, lay.font, t.text2, t.bg)
            self.shown += [title, clock]
        else:
            title = shorten("Transcribing", lay.cols, lay.has)
            self._text((self.width - len(title) * lay.bold.width) // 2, y, title, lay.bold, t.text, t.bg)
            self.shown.append(title)
        y += lay.bold.height + lay.gap
        if wave_h and disc:
            self._wave(levels or [level], y, wave_h, now, listening, slide)
        return 0.1 if listening else 0.15

    def _wave(self, levels: Sequence[float], y: int, height: int, now: float, listening: bool, slide: float) -> None:
        """The sound so far, newest on the right: one thin bar each tenth of a second."""
        t, c = self.t, self.canvas
        step = 4
        count = min(40, (self.width * 2 // 3) // step)
        shown = list(levels[-count:])
        shown = [0.0] * (count - len(shown)) + shown
        left = (self.width - count * step) // 2
        middle = y + height // 2
        for n, value in enumerate(shown):
            h = max(2, int(round(math.sqrt(value) * height)) & ~1)
            if listening:
                colour = blend(t.accent, t.warning, slide) if n >= count - 3 else blend(t.accent_dim, t.accent, value)
                if value <= 0.0:
                    colour = t.edge
            else:  # a light passing over the sound while the words come back
                phase = (now * 1.2 - n / count) % 1.0
                colour = blend(t.edge, t.text2, max(0.0, math.cos(phase * math.tau)) ** 2)
            c.rect(left + n * step, middle - h // 2, step - 2, h, colour)

    def _big_mic(self, cx: int, cy: int, size: float, colour: Rgb, under: Rgb) -> None:
        """A microphone drawn from shapes, ``size`` pixels tall, centred on ``cx, cy``."""
        c = self.canvas
        s = max(12, int(size))
        stroke = max(2, s // 11)
        head_w = max(6, int(s * 0.4)) & ~1
        head_h = int(s * 0.58)
        top = cy - s // 2
        ring = head_w + 2 * stroke + 2 * max(2, s // 12)
        ring_cy = top + int(head_h * 0.58)
        # The cradle: the lower half of a ring, with short arms up the sides.
        c.disc(cx - ring // 2, ring_cy - ring // 2, ring, colour, under)
        inner = ring - 2 * stroke
        c.disc(cx - inner // 2, ring_cy - inner // 2, inner, under, colour)
        c.rect(cx - ring // 2 - 1, ring_cy - ring // 2 - 1, ring + 2, ring // 2 + 1, under)
        arm = max(2, s // 9)
        c.rect(cx - ring // 2, ring_cy - arm, stroke, arm + 1, colour)
        c.rect(cx + ring // 2 - stroke, ring_cy - arm, stroke, arm + 1, colour)
        # The head, a capsule, over the cradle.
        c.round_rect(cx - head_w // 2, top, head_w, head_h, head_w / 2, colour, under)
        # The stem and the foot.
        stem_top = ring_cy + ring // 2 - 1
        foot_y = top + s - stroke
        if foot_y > stem_top:
            c.rect(cx - stroke // 2, stem_top, stroke, foot_y - stem_top, colour)
        foot = max(head_w, int(ring * 0.7)) & ~1
        c.round_rect(cx - foot // 2, foot_y, foot, stroke, stroke / 2, colour, under)

    # -- touch calibration ------------------------------------------------------------------------

    def calibration(self, target: Optional[Tuple[int, int]], title: str, hint: str,
                    marks: Optional[List[Tuple[int, int]]] = None, progress: Optional[Tuple[int, int]] = None) -> None:
        """A target to press, or the presses so far on a check screen."""
        self.t = themed("dark", "amber")
        self.lay = self.layout("comfortable")
        lay, t, c = self.lay, self.t, self.canvas
        c.clear(t.bg)
        self.shown = [title, hint]
        self.overflow = []
        block = lay.bold.height + lay.gap + lay.small.height + (lay.gap + 6 if progress else 0)
        low = target is not None and target[1] < self.height // 2
        y = self.height - lay.gutter * 2 - block if low else lay.body_top + lay.gap
        if target is None:
            y = lay.body_top + lay.gap
        for text, font, colour in ((title, lay.bold, t.text), (hint, lay.small, t.text3)):
            text = shorten(text, (self.width - 2 * lay.gutter) // font.width, lambda ch: ch in font)
            self._text((self.width - len(text) * font.width) // 2, y, text, font, colour, t.bg)
            y += font.height + lay.gap
        if progress:
            done, count = progress
            size, step = 6, 12
            x = (self.width - (count - 1) * step - size) // 2
            for n in range(count):
                fill = t.accent if n < done else (t.text if n == done else t.edge)
                c.disc(x + n * step, y, size, fill, t.bg)
        if target:
            x, y = target
            outer, gap, arm = 30, 5, 16
            c.disc(x - outer // 2, y - outer // 2, outer, t.edge, t.bg)
            c.disc(x - outer // 2 + 2, y - outer // 2 + 2, outer - 4, t.bg, t.edge)
            for dx0, dy0, w, h in ((-arm, 0, arm - gap, 1), (gap + 1, 0, arm - gap, 1),
                                   (0, -arm, 1, arm - gap), (0, gap + 1, 1, arm - gap)):
                c.rect(x + dx0, y + dy0, w, h, t.accent)
            c.disc(x - 2, y - 2, 5, t.accent, t.bg)
        for x, y in marks or []:
            c.disc(x - 6, y - 6, 12, blend(t.bg, t.accent, 0.35), t.bg)
            c.disc(x - 3, y - 3, 6, t.accent, blend(t.bg, t.accent, 0.35))

    # -- resting --------------------------------------------------------------------------------

    def _rest(self, model: Model, wall: float) -> float:
        """A calm clock while nothing is happening: the lock screen. With Hermes's widgets, a
        smaller clock above them. Returns how long it can stay as it is (widgets take turns)."""
        if model.widgets:
            return self._lock(model, wall)
        lay, t, c = self.lay, self.t, self.canvas
        local = time.localtime(wall)
        clock = time.strftime("%H:%M", local)
        big = bundled(len(LADDER) - 1)
        scale = max(1, min(int(self.width * 0.6) // (len(clock) * big.width), int(self.height * 0.4) // big.height))
        while scale > 1 and big.height * scale + lay.font.height * 2 > self.height:
            scale -= 1
        width = len(clock) * big.width * scale
        top = max(0, (self.height - big.height * scale - lay.font.height * 2) // 2)
        self._text((self.width - width) // 2, top, clock, big, t.text2, t.bg, scale)
        date = time.strftime("%A %d %B", local).replace(" 0", " ")
        date = shorten(date, lay.cols, lay.has)
        y = top + big.height * scale + lay.font.height // 2
        self._text((self.width - len(date) * lay.font.width) // 2, y, date, lay.font, t.text3, t.bg)
        self.shown = [clock, date]
        if model.state == "offline":  # the one thing worth knowing at a glance
            word = "Offline"
            size = max(4, lay.small.height * 3 // 8)
            w = size + lay.small.width + len(word) * lay.small.width
            x, y = (self.width - w) // 2, y + lay.font.height + lay.gap
            c.disc(x, y + (lay.small.height - size) // 2, size, t.warning, t.bg)
            self._text(x + size + lay.small.width, y, word, lay.small, t.warning, t.bg)
            self.shown.append(word)
        return math.inf

    def _lock(self, model: Model, wall: float) -> float:
        """The clock in a band along the top, and Hermes's widgets on cards below it: two small
        ones side by side, a wide one across. More than fit take turns, a few at a time."""
        lay, t = self.lay, self.t
        local = time.localtime(wall)
        margin = max(4, lay.gutter * 2)
        clock = time.strftime("%H:%M", local)
        # The largest lettering that leaves the widgets most of the screen, and never smaller than
        # the text's own.
        step = len(LADDER) - 1
        while step > lay.step and (LADDER[step][1] * 8 > self.height
                                   or len(clock) * LADDER[step][0] > (self.width - 2 * margin) // 2):
            step -= 1
        big = bundled(step, bold=True)
        self._text(margin, margin, clock, big, t.text2, t.bg)
        self.shown = [clock]
        # Beside it: the date, and Offline if the desk cannot reach Hermes.
        side = margin + len(clock) * big.width + lay.small.width * 2
        room = max(0, (self.width - margin - side) // lay.small.width)
        long, short = (time.strftime(f, local).replace(" 0", " ") for f in ("%A %d %B", "%a %d %b"))
        notes: List[Tuple[str, Rgb]] = [(long if len(long) <= room else shorten(short, room, lay.has), t.text3)]
        if model.state == "offline":
            notes.append(("Offline", t.warning))
        notes = [(text, colour) for text, colour in notes[:max(1, big.height // lay.small.height)] if text]
        band = max(big.height, len(notes) * lay.small.height)
        y = margin + (band - len(notes) * lay.small.height) // 2
        for text, colour in notes:
            if len(text) <= room:
                self._text(side, y, text, lay.small, colour, t.bg)
                self.shown.append(text)
            y += lay.small.height
        top, bottom = margin + band + lay.gap, self.height - margin
        pages = self._widget_pages(model.widgets, wall, self.width - 2 * margin, bottom - top)
        if not pages:
            return math.inf
        turn = int(wall // WIDGET_PAGE_S) % len(pages)
        y = top
        for row_h, row in pages[turn]:
            for x, w, card, fill in row:
                self._widget(margin + x, y, w, row_h, card, fill)
            y += row_h + lay.gap
        return WIDGET_PAGE_S - wall % WIDGET_PAGE_S + 0.05 if len(pages) > 1 else math.inf

    def _widget_pages(self, widgets: Sequence[Dict[str, Any]], wall: float, width: int,
                      height: int) -> List[List[Tuple[int, List[Tuple[int, int, List[Tuple[str, Any, Font, Rgb]], Rgb]]]]]:
        """The widgets in rows (two small ones side by side, a wide one across), and the rows in
        pages that fit ``height``. A card too tall for a page loses its last lines."""
        lay = self.lay
        half = (width - lay.gap) // 2
        two_up = half - 2 * lay.pad >= 10 * lay.small.width
        rows: List[List[Tuple[int, int, Dict[str, Any]]]] = []
        for w in widgets[:8]:
            last = rows[-1] if rows else None
            small = two_up and w.get("size") != "wide"
            if small and last and len(last) == 1 and last[0][1] == half:
                last.append((half + lay.gap, half, w))
            else:
                rows.append([(0, half if small else width, w)])
        pages: List[List[Tuple[int, List[Tuple[int, int, List[Tuple[str, Any, Font, Rgb]], Rgb]]]]] = [[]]
        used = 0
        for row in rows:
            cards = []
            for x, w_px, w in row:
                fill = self._widget_fill(w)
                cards.append((x, w_px, self._widget_lines(w, w_px - 2 * lay.pad, fill, wall), fill))
            fit = height - 2 * lay.pad
            for card in cards:
                while len(card[2]) > 1 and self._lines_height(card[2]) > fit:
                    card[2].pop()
            row_h = max(self._lines_height(card[2]) for card in cards) + 2 * lay.pad
            if row_h > height:
                continue  # not even a title fits: a screen this small shows the clock alone
            if pages[-1] and used + lay.gap + row_h > height:
                pages.append([])
                used = 0
            used += (lay.gap if pages[-1] else 0) + row_h
            pages[-1].append((row_h, cards))
        return [page for page in pages if page]

    def _lines_height(self, lines: Sequence[Tuple[str, Any, Font, Rgb]]) -> int:
        gap = max(1, self.lay.gap // 2)
        heights = []
        for kind, value, font, _ in lines:
            if kind == "bar":
                heights.append(max(4, font.height // 3))
            elif kind == "image":
                heights.append(int(value["height"]))
            else:
                heights.append(font.height)
        return sum(heights) + gap * max(0, len(lines) - 1)

    def _widget_fill(self, w: Dict[str, Any]) -> Rgb:
        """A card's colour: the widget's own background where its words still read on it."""
        t = self.t
        own = _colour((w.get("style") or {}).get("background"))
        if own is not None and not t.mono and contrast(t.text, own) >= 4.5 and contrast(t.text3, own) >= 3:
            return own
        return self._fill("card")

    def _widget_lines(self, w: Dict[str, Any], inner: int, fill: Rgb, wall: float) -> List[Tuple[str, Any, Font, Rgb]]:
        """What one widget says, line by line: ("text", words, font, colour) or ("bar", 0 to 1, font, colour)."""
        lay, t = self.lay, self.t
        has = lay.has
        dim = bool(w.get("error") or w.get("stale"))
        own = None if t.mono else _colour((w.get("style") or {}).get("accent"))
        # Its accent fills a bar where it shows against the card, and colours the big value where
        # it reads as well as words do.
        accent = own if own is not None and contrast(own, fill) >= 3 else (t.text if t.mono else t.accent)
        big_fg = t.text2 if dim else own if own is not None and contrast(own, fill) >= 4.5 else t.text
        cols = inner // lay.font.width
        out: List[Tuple[str, Any, Font, Rgb]] = []

        def line(text: str, font: Font, colour: Rgb) -> None:
            text = shorten(text, inner // font.width, has)
            if text:
                out.append(("text", text, font, colour))

        data = w.get("data") if isinstance(w.get("data"), dict) else {}
        kind, wide = w.get("type"), w.get("size") == "wide"
        if w.get("title"):
            line(str(w["title"]), lay.small, t.text3)
        if kind == "clock":
            when, note = _time_in(str(w.get("zone") or ""), wall)
            line(when, lay.bold, big_fg)
            line(note, lay.small, t.text3)
        elif kind == "weather":
            if isinstance(data.get("temperature"), (int, float)):
                line(f"{data['temperature']:.0f}°{w.get('units') or 'C'}", lay.bold, big_fg)
                notes = [str(data.get("summary") or "")]
                if isinstance(data.get("high"), (int, float)) and isinstance(data.get("low"), (int, float)):
                    notes.append(f"{data['high']:.0f}° / {data['low']:.0f}°")
                both = " · ".join(n for n in notes if n)
                line(both if len(both) <= inner // lay.small.width else notes[0] or both, lay.small, t.text3)
            elif not w.get("error"):
                line("Fetching the weather", lay.small, t.text3)
        elif kind == "stat":
            value = data.get("value")
            text = _number(value) if value is not None else "–"
            if data.get("unit"):
                text += f" {data['unit']}"
            arrow = {"up": ("↑", "+"), "down": ("↓", "-"), "flat": ("→", "=")}.get(str(data.get("trend") or ""))
            if arrow:
                text += " " + (arrow[0] if has(arrow[0]) else arrow[1])
            line(text, lay.bold, big_fg)
            if data.get("caption"):
                line(str(data["caption"]), lay.small, t.text3)
        elif kind == "text":
            for row in plain(str(data.get("text") or ""), cols, has, most=3 if wide else 2):
                out.append(("text", row.text, lay.font, t.text2 if dim else t.text))
        elif kind == "list":
            items = [i for i in data.get("items") or [] if isinstance(i, dict)]
            for item in items[:3 if wide else 2]:
                text = str(item.get("text") or "")
                if item.get("detail") and len(text) + 3 < cols:
                    text += " · " + str(item["detail"])
                line(text, lay.font, t.text2 if dim else t.text)
            if len(items) > (3 if wide else 2):
                line(f"and {len(items) - (3 if wide else 2)} more", lay.small, t.text3)
            if not items:
                line("Nothing here", lay.small, t.text3)
        elif kind == "progress":
            value = data.get("value")
            out.append(("bar", max(0.0, min(1.0, float(value))) if isinstance(value, (int, float)) else 0.0,
                        lay.font, t.text3 if dim else accent))
            if data.get("caption"):
                line(str(data["caption"]), lay.small, t.text3)
        elif kind == "system":
            parts = []
            for key, label in (("cpu", "CPU"), ("memory", "RAM"), ("storage", "Disk")):
                if isinstance(data.get(key), (int, float)) and not isinstance(data.get(key), bool):
                    parts.append(f"{label} {round(data[key])}%")
            line(" · ".join(parts) if parts else "Reading this machine", lay.font, t.text2 if dim else t.text)
            notes = []
            if isinstance(data.get("memory_used_mb"), (int, float)) and isinstance(data.get("memory_total_mb"), (int, float)):
                notes.append(f"RAM {data['memory_used_mb'] / 1024:.1f}/{data['memory_total_mb'] / 1024:.1f} GB")
            if isinstance(data.get("storage_used_gb"), (int, float)) and isinstance(data.get("storage_total_gb"), (int, float)):
                notes.append(f"Disk {data['storage_used_gb']}/{data['storage_total_gb']} GB")
            if notes:
                line(" · ".join(notes), lay.small, t.text3)
        elif kind == "image":
            image = widget_image(data, inner, lay)
            if image is not None:
                out.append(("image", image, lay.small, t.text3))
            caption = str(data.get("caption") or "")
            if caption:
                for row in plain(caption, cols, has, most=2):
                    out.append(("text", row.text, lay.small, t.text2 if dim else t.text))
        if w.get("error") or w.get("stale"):
            line("Could not update" if w.get("error") else "Out of date", lay.small, t.text3)
        if not out:
            line(str(w.get("title") or kind or "Widget"), lay.small, t.text3)
        return out

    def _widget(self, x: int, y: int, w: int, h: int, lines: Sequence[Tuple[str, Any, Font, Rgb]], fill: Rgb) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        if fill == self._fill("card"):
            self._box(x, y, w, h, fill, lay.radius)
        else:
            c.round_rect(x, y, w, h, lay.radius, fill, t.bg)
        inner = w - 2 * lay.pad
        cy = y + lay.pad
        for kind, value, font, colour in lines:
            if kind == "image":
                self._draw_widget_image(x + lay.pad, cy, value)
                cy += int(value["height"])
            elif kind == "bar":
                bar = max(4, font.height // 3)
                if t.mono:  # one colour: an outlined track, so the filled part shows
                    c.outline(x + lay.pad, cy, inner, bar, bar / 2, t.edge, fill)
                else:
                    c.round_rect(x + lay.pad, cy, inner, bar, bar / 2, t.edge, fill)
                if value > 0:
                    c.round_rect(x + lay.pad, cy, max(bar, int(inner * value)), bar, bar / 2, colour, fill)
                cy += bar
            else:
                self._text(x + lay.pad, cy, value, font, colour, fill, right=x + w - lay.pad)
                self.shown.append(value)
                cy += font.height
            cy += max(1, lay.gap // 2)

    def _draw_widget_image(self, x: int, y: int, image: Dict[str, Any]) -> None:
        """Fill the cells of a widget image as runs of one colour per row."""
        scale, cols, rows = int(image["scale"]), int(image["cols"]), int(image["rows"])
        cells, palette, c = str(image["cells"]), image["colours"], self.canvas
        for r in range(rows):
            col = 0
            base = r * cols
            while col < cols:
                colour = palette[int(cells[base + col], 16)]
                end = col + 1
                while end < cols and cells[base + end] == cells[base + col]:
                    end += 1
                c.rect(x + col * scale, y + r * scale, (end - col) * scale, scale, colour)
                col = end

    # -- drawing cards and lines ---------------------------------------------------------------------

    def _text(self, x: int, y: int, text: str, font: Font, fg: Rgb, bg: Rgb, scale: int = 1,
              right: Optional[int] = None) -> int:
        """Text, noting anything that would not fit before ``right`` (or the screen's edge)."""
        edge = self.width if right is None else right
        if not self._moving and (x < 0 or x + len(text) * font.width * scale > edge
                                 or y < 0 or y + font.height * scale > self.height):
            self.overflow.append(text)
        return self.canvas.text(x, y, text, font, fg, bg, scale)

    def _box(self, x: int, y: int, w: int, h: int, fill: Rgb, radius: float) -> None:
        t, c = self.t, self.canvas
        if t.mono:
            c.outline(x, y, w, h, radius, t.edge, t.bg)
        else:
            c.round_rect(x, y, w, h, radius, fill, t.bg)

    def _fill(self, box: str) -> Rgb:
        t = self.t
        if t.mono:
            return t.bg
        if box == "user" or box.startswith("pick"):  # your own message, or the row chosen
            return t.accent_soft
        if box in ("warning", "danger"):
            return blend(t.bg, t.warning if box == "warning" else t.danger, 0.16 if t.bg == (0, 0, 0) else 0.12)
        return t.surface

    def _draw(self, page: Sequence[Entry], top: int, bottom: int, dx: int = 0, dy: int = 0) -> Tuple[int, int]:
        """A page of the conversation: each run of lines on its own card or bubble. Returns the
        top and bottom of the last card, which the paging arrows sit beside."""
        lay = self.lay
        y = top + dy
        last = (top, bottom)
        for box, lines in _groups(page):
            height = min(_group_height(box, lines, lay), max(0, bottom - y))
            if height <= 0:
                break
            fill = self._fill(box)
            if box == "user":
                font = lay.user
                w = max(len(line.text) for line in lines) * font.width + 2 * lay.bubble_x
                x = lay.right - w + dx
                self._box(x, y, w, height, fill, lay.radius + 2)
                self._lines(lines, x + lay.bubble_x, y + lay.bubble_y, x + w - lay.bubble_x, fill, bottom)
            elif box:
                x, w = lay.left + dx, lay.right - lay.left
                if all(line.kind == "typing" for line in lines):
                    size = max(4, lay.small.height // 3)
                    w = 3 * (size + size // 2 + 1) + 2 * lay.pad + 2
                self._box(x, y, w, height, fill, lay.radius)
                self._lines(lines, x + lay.pad, y + _vpad(box, lay), x + w - lay.pad, fill, bottom)
            else:
                self._lines(lines, lay.left + lay.pad + dx, y, lay.right - lay.pad + dx, self.t.bg, bottom)
            if box != "user":
                last = (y, min(bottom, y + height))
            y += height + lay.gap
        return last

    def _lines(self, lines: Sequence[Line], x: int, y: int, right: int, bg: Rgb, bottom: int) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        fh = lay.font.height
        n = 0
        while n < len(lines):
            line = lines[n]
            if line.kind in (GAP, "rule"):
                if line.kind == "rule":
                    c.rect(x, y + fh // 4, right - x, 1, t.edge)
                y += fh // 2
                n += 1
                continue
            if line.kind == "code":  # a run of code on one inset band
                end = n
                while end < len(lines) and lines[end].kind == "code":
                    end += 1
                band = min(end - n, max(0, (bottom - y) // fh))
                if band and not t.mono:
                    c.round_rect(x - 2, y, right - x + 4, band * fh, 3, t.inset, bg)
                elif band:
                    c.rect(x - 2, y, 1, band * fh, t.edge)
            font, scale = lay.line_font(line)
            height = lay.line_height(line)
            if y + height > bottom:
                break
            tx, line_bg = x, bg
            if line.kind == "code":
                line_bg = t.inset if not t.mono else bg
            elif line.kind == "chip":
                width = (len(line.text) + 1) * font.width
                line_bg = t.raised if not t.mono else bg
                if t.mono:
                    c.outline(x, y + 1, width, height - 2, 3, t.edge, bg)
                else:
                    c.round_rect(x, y + 1, width, height - 2, 3, line_bg, bg)
                tx += font.width // 2
            elif line.kind == "quote":
                c.rect(x + font.width // 2 - 1, y, 2, height, t.text3 if not t.mono else t.edge)
            elif line.kind.startswith("media"):
                picture = icons.MEDIA.get(line.kind[6:])
                if picture is not None:
                    k = _icon_scale(font)
                    c.icon(x, y + (height - picture.height * k) // 2, picture, t.text3, k)
                tx += 2 * font.width
            elif line.kind == "typing":
                self._typing(x, y, height, bg)
                self.shown.append("...")
                y += height
                n += 1
                continue
            ty = y + (height - font.height * scale) // 2
            for text, style in line.runs:
                face = font
                if style in ("bold", "head") and line.kind not in ("small", "tiny", "user"):
                    face = lay.bold if font is lay.font else font
                run_bg = line_bg
                if style == "code" and line.kind not in ("code", "chip") and not t.mono:
                    run_bg = t.inset
                tx = self._text(tx, ty, text, face, self._colour(style, line.kind), run_bg, scale, right)
            self.shown.append(line.text)
            y += height
            n += 1

    def _typing(self, x: int, y: int, height: int, bg: Rgb) -> None:
        """Three dots in a slow wave: Hermes is thinking."""
        t = self.t
        size = max(4, height // 3)
        lit = int(self._now * 5) % 3
        for n in range(3):
            colour = t.text2 if n == lit else t.edge
            self.canvas.disc(x + n * (size + size // 2 + 1), y + (height - size) // 2, size, colour, bg)

    def _colour(self, style: str, kind: str) -> Rgb:
        t = self.t
        if kind in ("code", "chip") or style == "code":
            return t.code
        return {"head": t.accent, "dim": t.text3, "link": t.accent, "quote": t.text2, "error": t.danger,
                "warn": t.warning, "user": t.text, "mark": t.accent}.get(style, t.text)


def rest_after(settings: Dict[str, Any]) -> float:
    """Seconds without use before the screen rests on its lock screen: the sooner of lock_after_s
    and dim_after_s (0 for never)."""
    times = [float(settings.get(k) or 0) for k in ("lock_after_s", "dim_after_s")]
    times = [s for s in times if s > 0]
    return min(times) if times else 0.0


def _colour(value: Any) -> Optional[Rgb]:
    """A widget's ``#rrggbb``, or None. The service checked it; the screen checks again."""
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return None
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _number(value: Any) -> str:
    """A stat's value as a person reads it: 1,234 or 12.5."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _time_in(zone: str, wall: float) -> Tuple[str, str]:
    """A clock widget: the time in ``zone``, and how it differs from here ("Tomorrow, +9 h")."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        there = datetime.fromtimestamp(wall, ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return "--:--", ""
    here = datetime.fromtimestamp(wall).astimezone()
    diff = ((there.utcoffset() or timedelta(0)) - (here.utcoffset() or timedelta(0))).total_seconds()
    hours = diff / 3600
    offset = "Same time" if diff == 0 else f"{'+' if hours > 0 else ''}{hours:g} h"
    day = there.date() - here.date()
    word = "Tomorrow" if day.days > 0 else "Yesterday" if day.days < 0 else ""
    return there.strftime("%H:%M"), f"{word}, {offset}" if word else offset


def tap_allows(model: Model) -> bool:
    """Whether the one button answers an approval with a tap for Allow once and a hold for Deny
    (the ``button_approval`` setting's ``tap``): the button alone, with no touch, or a key the
    ``button`` setting names. Otherwise a press of it moves between the two."""
    if model.settings.get("button_approval", "hold") != "tap":
        return False
    return model.controls == "button" or button_code(model.settings.get("button")) is not None


def _when(ts: float, wall: float) -> str:
    """A chat by when it was last used: "Today, 09:12", "Yesterday, 21:40", "Monday, 18:05",
    "Mon 30 Nov, 18:05"."""
    day = time.localtime(ts)
    days = (time.mktime(time.localtime(wall)[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(day[:3] + (0, 0, 0, 0, 0, -1)))
    days = round(days / 86400)
    clock = time.strftime("%H:%M", day)
    if days == 0:
        return f"Today, {clock}"
    if days == 1:
        return f"Yesterday, {clock}"
    if 1 < days < 7:
        return f"{time.strftime('%A', day)}, {clock}"
    return f"{time.strftime('%a', day)} {day.tm_mday} {time.strftime('%b', day)}, {clock}"


def _ago(ts: Any, wall: float) -> str:
    """How long ago, in words: "5 minutes ago", "4 hours ago", "yesterday", "3 days ago"."""
    if not isinstance(ts, (int, float)) or not ts:
        return ""
    seconds = max(0.0, wall - float(ts))
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60)} minutes ago"
    if seconds < 1.5 * 3600:
        return "an hour ago"
    if seconds < 86400:
        return f"{round(seconds / 3600)} hours ago"
    days = round(seconds / 86400)
    return "yesterday" if days <= 1 else f"{days} days ago"


def _icon_scale(font: Font) -> int:
    """Pixel pictures are drawn for a 16-pixel line: twice the size beside 24 pixels or more."""
    return max(1, (font.height + 8) // 16)


def _chrome(step: int) -> int:
    """The size for the bars: a step below the text, but never below 8x16 where the text is that
    size or more (6x12 is for the tiniest screens only)."""
    return step - 1 if step >= 2 else step


def _chip(command: str, lay: Layout) -> Line:
    """A command to type, on a band of its own."""
    return Line([(shorten(command, lay.cols - 1, lay.has), "code")], "chip")


def _one_line(text: str, lay: Layout, style: str = "") -> Line:
    """``text`` on one line however long: in the text's size, else smaller, else without its
    scheme, else cut."""
    room = lay.right - lay.left - 2 * lay.pad
    for kind, font in (("text", lay.font), ("small", lay.small), ("tiny", lay.tiny)):
        if len(text) * font.width <= room:
            return Line([(text, style)], kind)
    bare = re.sub(r"^[a-z]+://", "", text)
    if len(bare) * lay.tiny.width <= room:
        return Line([(bare, style)], "tiny")
    return Line([(shorten(bare, room // lay.tiny.width, lambda ch: ch in lay.tiny), style)], "tiny")


def _boxed(box: str, lines: Sequence[Line]) -> List[Entry]:
    return [(box, line) for line in lines]


def _vpad(box: str, lay: Layout) -> int:
    """Space above and below a box's lines."""
    if not box:
        return 0
    if box == "user":
        return lay.bubble_y
    return lay.pad


def _groups(page: Sequence[Entry]) -> List[Tuple[str, List[Line]]]:
    """A page's lines, run by run of the same box, without space at either end of a run."""
    groups: List[Tuple[str, List[Line]]] = []
    for box, line in page:
        if groups and groups[-1][0] == box:
            groups[-1][1].append(line)
        else:
            groups.append((box, [line]))
    out = []
    for box, lines in groups:
        while lines and lines[0].kind in (GAP, "rule"):
            lines.pop(0)
        while lines and lines[-1].kind in (GAP, "rule"):
            lines.pop()
        if lines:
            out.append((box, lines))
    return out


def _group_height(box: str, lines: Sequence[Line], lay: Layout) -> int:
    return sum(lay.line_height(line) for line in lines) + 2 * _vpad(box, lay)


def _cost(entries: Sequence[Entry], lay: Layout) -> int:
    """How tall ``entries`` are once drawn, boxes and the space between them included."""
    groups = _groups(entries)
    return sum(_group_height(box, lines, lay) for box, lines in groups) + lay.gap * max(0, len(groups) - 1)


def _fit(entries: Sequence[Entry], order: Sequence[int], room: int, lay: Layout) -> List[int]:
    """Walk ``entries`` in ``order`` while they fit ``room``, counting what :func:`_cost` would.
    Returns the height used after each step (unchanged by space that would be left out)."""
    used, box, started, pending, groups = 0, None, False, 0, 0
    heights: List[int] = []
    for k in order:
        kind_box, line = entries[k]
        h = lay.line_height(line)
        if kind_box != box:
            box, started, pending = kind_box, False, 0
        if line.kind in (GAP, "rule"):
            pending += h if started else 0
            heights.append(used)
            continue
        add = h + pending
        if not started:
            add += 2 * _vpad(kind_box, lay) + (lay.gap if groups else 0)
            started, groups = True, groups + 1
        pending = 0
        if used + add > room:
            break
        used += add
        heights.append(used)
    return heights


def _tail(entries: Sequence[Entry], room: int, lay: Layout) -> List[Entry]:
    """As many of the last entries as fit: a reply being written shows its newest words."""
    fitted = _fit(entries, range(len(entries) - 1, -1, -1), room, lay)
    out = list(entries[len(entries) - len(fitted):])
    while out and out[0][1].kind in (GAP, "rule"):
        out.pop(0)
    return out


_ITEM = re.compile(r"^\s*(•|\*|-|\d{1,3}[.)])\s")
_SENTENCE_END = re.compile(r"[.!?:;…)\"”']$")


def _break_before(lines: Sequence[Line], n: int) -> int:
    """How good a place it is to end a page just before ``lines[n]``: 2 between blocks or list
    items, 1 after a sentence, 0 in the middle of one."""
    before, line = lines[n - 1], lines[n]
    if before.kind in (GAP, "rule") or line.kind in (GAP, "rule") or _is_heading(line):
        return 2
    if _ITEM.match(line.text) or ("│" in line.text and not line.text.startswith(" ")):
        return 2
    if line.kind == "code" and before.kind == "code":
        return 1
    return 1 if _SENTENCE_END.search(before.text.rstrip()) else 0


def _paginate(items: Union[Sequence[Line], Sequence[Entry]], room: int, lay: Layout) -> List[Any]:
    """Pages that each fit ``room``. A page ends early, by up to a third of its height, to break
    between boxes, paragraphs or list items, or failing that after a sentence. A heading never
    ends one. Takes and gives lines, or (box, line) entries."""
    bare = bool(items) and isinstance(items[0], Line)
    entries: List[Entry] = [("", line) for line in items] if bare else list(items)  # type: ignore[misc]
    lines = [line for _, line in entries]
    pages: List[List[Entry]] = []
    start = 0
    while start < len(entries):
        while start < len(entries) and lines[start].kind in (GAP, "rule"):
            start += 1
        if start >= len(entries):
            break
        used = _fit(entries, range(start, len(entries)), room, lay)  # used[i]: entries[start:start + i + 1]
        end = start + len(used)
        if end == start:  # a line taller than the page: it goes on a page of its own
            end = start + 1
        elif end < len(entries):
            def score(n: int) -> int:
                return 3 if entries[n][0] != entries[n - 1][0] else _break_before(lines, n)

            best, best_score = end, score(end)
            for n in range(end - 1, start, -1):
                if used[n - start - 1] < room * 2 // 3:
                    break
                if score(n) > best_score:
                    best, best_score = n, score(n)
            fullest, end = end, best
            while True:  # keep a heading with its text, past the space that follows it
                k = end
                while k - 1 > start and lines[k - 1].kind in (GAP, "rule"):
                    k -= 1
                if not (k - 1 > start and _is_heading(lines[k - 1])):
                    break
                end = k - 1
            if end < best and used[end - start - 1] < room * 2 // 3:
                # That would leave the page a third empty: rather, end it a little way into the
                # heading's text (two lines at least), after a sentence if one ends there.
                heading = end
                after = [n for n in range(heading + 1, fullest) if lines[n].kind not in (GAP, "rule")]
                if len(after) >= 2:
                    end = fullest
                    for n in range(fullest - 1, after[1], -1):
                        if _break_before(lines, n) >= 1:
                            end = n
                            break
        page = entries[start:end]
        while page and page[-1][1].kind in (GAP, "rule"):
            page.pop()
        if page:
            pages.append(page)
        start = end
    if bare:
        return [[line for _, line in page] for page in pages] or [[]]
    return pages or [[]]


def _is_heading(line: Line) -> bool:
    return line.kind == "text" and bool(line.runs) and all(style == "head" for _, style in line.runs)


def _dwell(page: Sequence[Any]) -> float:
    """How long a page stays: time to read its words at a relaxed pace, within limits."""
    words = sum(len((item[1] if isinstance(item, tuple) else item).text.split()) for item in page)
    return max(6.0, min(45.0, 3.0 + words / 3.0))
