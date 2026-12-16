"""Laying out and drawing the small display.

One slim bar along the top says what is happening (on the left) and the time (on the right); the
rest of the screen is the conversation: your last message, then Hermes's reply. A reply being
written follows its newest line, and a finished reply too long for the screen turns its own pages
at a reading pace, breaking between paragraphs, list items or at least sentences where it can. A
tap on the right or left half turns the page by hand. Holding the screen records a voice message.
When Hermes asks to run something, two large buttons answer it. Left alone, the screen rests on a
clock, then switches off.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .canvas import Canvas, Colour, PixelFormat, blend
from .fonts import LADDER, Font, bundled
from .model import Model, quiet_hours
from .text import GAP, Line, markdown, plain, shorten

Rgb = Colour
Rect = Tuple[int, int, int, int]


class Theme(NamedTuple):
    bg: Rgb
    text: Rgb
    text2: Rgb
    text3: Rgb
    accent: Rgb
    accent_dim: Rgb
    on_accent: Rgb
    warning: Rgb
    danger: Rgb
    line: Rgb
    code: Rgb
    code_bg: Rgb
    button: Rgb


# Neutral greys, so the one colour on screen is the accent. Warning (coral) and danger (red) stay
# well apart from the amber accent.
THEMES: Dict[str, Theme] = {
    "dark": Theme(bg=(0, 0, 0), text=(238, 238, 238), text2=(190, 190, 190), text3=(138, 138, 138),
                  accent=(255, 176, 46), accent_dim=(115, 79, 21), on_accent=(0, 0, 0),
                  warning=(255, 128, 96), danger=(255, 92, 92), line=(52, 52, 52), code=(224, 224, 224),
                  code_bg=(30, 30, 30), button=(44, 44, 44)),
    "light": Theme(bg=(250, 250, 250), text=(18, 18, 18), text2=(64, 64, 64), text3=(104, 104, 104),
                   accent=(168, 100, 0), accent_dim=(236, 204, 156), on_accent=(255, 255, 255),
                   warning=(196, 70, 30), danger=(186, 28, 28), line=(218, 218, 218), code=(24, 24, 24),
                   code_bg=(234, 234, 234), button=(228, 228, 228)),
    # A one-colour OLED: everything lit is white. Shape and weight carry what colour would.
    "mono": Theme(bg=(0, 0, 0), text=(255, 255, 255), text2=(255, 255, 255), text3=(255, 255, 255),
                  accent=(255, 255, 255), accent_dim=(255, 255, 255), on_accent=(0, 0, 0),
                  warning=(255, 255, 255), danger=(255, 255, 255), line=(255, 255, 255), code=(255, 255, 255),
                  code_bg=(0, 0, 0), button=(0, 0, 0)),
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


def theme_name(setting: str, wall: float) -> str:
    """``auto`` follows the time of day, as the desk does: light from 07:00 to 19:00."""
    if setting in THEMES:
        return setting
    hour = time.localtime(wall).tm_hour
    return "light" if setting == "auto" and 7 <= hour < 19 else "dark"


def themed(name: str, accent: str) -> Theme:
    theme = THEMES[name]
    if name == "mono" or accent not in ACCENTS:
        return theme
    colour = ACCENTS[accent][1 if name == "light" else 0]
    luminance = 0.2126 * colour[0] + 0.7152 * colour[1] + 0.0722 * colour[2]
    return theme._replace(accent=colour, accent_dim=blend(theme.bg, colour, 0.45),
                          on_accent=(0, 0, 0) if luminance > 140 else (255, 255, 255))


class Layout:
    """Sizes for one screen: the fonts, the margins, and how much text fits."""

    def __init__(self, width: int, height: int, text_size: str = "comfortable"):
        self.width, self.height = width, height
        base = self._base_step(width, height)
        step = base + {"compact": -1, "large": 1}.get(text_size, 0)
        step = max(0, min(step, len(LADDER) - 1))
        while step > 0 and not self._fits(step, 14, 3):
            step -= 1
        self.step = step
        self.cols, self.rows, self.bar, self.pad, self.gutter = self._measure(width, height, step)
        self.font, self.bold = bundled(step), bundled(step, bold=True)
        self.small, self.small_bold = bundled(_chrome(step)), bundled(_chrome(step), bold=True)
        self.tiny = bundled(0)
        self.body_top = self.bar + self.pad
        self.body_bottom = height - self.pad

    @staticmethod
    def _measure(width: int, height: int, step: int) -> Tuple[int, int, int, int, int]:
        fw, fh = LADDER[step][:2]
        ch = LADDER[_chrome(step)][1]
        gutter = max(2, width // 40)
        pad = max(1, ch // 8)
        bar = ch + pad * 2
        cols = (width - 2 * gutter) // fw
        rows = (height - bar - 2 * pad) // fh
        return cols, rows, bar, pad, gutter

    def _fits(self, step: int, cols: int, rows: int) -> bool:
        c, r = self._measure(self.width, self.height, step)[:2]
        return c >= cols and r >= rows

    def _base_step(self, width: int, height: int) -> int:
        """The largest size with room for a comfortable line (28 characters) and nine rows."""
        for step in reversed(range(len(LADDER))):
            cols, rows = self._measure(width, height, step)[:2]
            if cols >= 28 and rows >= 9:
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
        return self.font, 1

    def line_height(self, line: Line) -> int:
        if line.kind in (GAP, "rule"):
            return self.font.height // 2
        font, scale = self.line_font(line)
        return font.height * scale


class Painter:
    def __init__(self, width: int, height: int, fmt: PixelFormat, theme: str = "", text_size: str = ""):
        self.canvas = Canvas(width, height, fmt)
        self.width, self.height = width, height
        self.theme_override, self.size_override = theme, text_size
        self._layouts: Dict[str, Layout] = {}
        self.mode = ""
        self.shown: List[str] = []  # the text drawn in the last frame, for tests and `--once`
        self.buttons: Dict[str, Rect] = {}  # what can be pressed in the last frame, and where
        self.pressed = ""  # the button a finger is on now
        self.armed_at = 0.0  # touches count from this moment (the display sets it on waking)
        self.buttons_armed_at = 0.0  # and the buttons from this one: never as they appear
        self._page_key: Any = None
        self._page = 0
        self._page_at = 0.0
        self._paused = False  # a touch on this page stopped it turning by itself
        self._turned_at = 0.0  # when a page last turned by itself: that counts as activity
        self._pages = 1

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
        self.t = themed(name, str(settings.get("accent") or "amber"))
        size = self.size_override or str(settings.get("text_size") or "comfortable")
        self.lay = self.layout(size if size in TEXT_SIZES else "comfortable")
        self.shown, self.buttons = [], {}
        self.mode = self._mode(model, now, wall)
        self.canvas.clear(self.t.bg if self.mode != "off" else (0, 0, 0))
        waits = [60 - wall % 60 + 0.05]  # the clock
        if self.mode == "off":
            waits.append(self._until_wake(model, now))
            return max(0.05, min(waits))
        if self.mode == "rest":
            self._rest(model, wall)
            waits.append(self._until_wake(model, now))
            return max(0.05, min(waits))
        voice = model.voice_now(now)
        if self.mode == "service":
            self._lines(self._service_lines(model, now), centre=True)
            waits.append(1.0)
        elif self.mode in ("setup", "signin"):
            self._lines(self._setup_lines(model), centre=True)
        elif voice.get("state") in ("listening", "transcribing"):
            waits.append(self._voice(voice, now))
        else:
            waits.append(self._chat(model, now))
        waits.append(self._bar(model, now, wall))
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
        if model.turn is not None or model.prompt is not None or model.pairing or model.voice:
            return "chat"
        idle = self._idle_for(model, now)
        dim, off = float(model.settings.get("dim_after_s") or 0), float(model.settings.get("off_after_s") or 0)
        if off and idle >= off:
            return "off"
        if dim and idle >= dim:
            return "off" if quiet_hours(model.settings, wall) else "rest"
        return "chat"

    def _until_wake(self, model: Model, now: float) -> float:
        """Seconds until the screen should rest or switch off by itself."""
        idle = self._idle_for(model, now)
        later = [float(model.settings.get(k) or 0) - idle for k in ("dim_after_s", "off_after_s")]
        later = [s for s in later if s > 0]
        return min(later) + 0.05 if later else math.inf

    # -- the bar along the top ----------------------------------------------------------------------

    def _bar(self, model: Model, now: float, wall: float) -> float:
        """What is happening, and the time. Returns how soon it changes by itself."""
        lay, t, c = self.lay, self.t, self.canvas
        y = lay.pad
        clock = time.strftime("%H:%M", time.localtime(wall))
        x_clock = self.width - lay.gutter - len(clock) * lay.small.width
        c.text(x_clock, y, clock, lay.small, t.text3, t.bg)
        text, colour, moving = self._status(model, now)
        wait = math.inf
        x = lay.gutter
        if moving:
            x = self._dots(x, y, now)
            wait = 0.2
        elif text:
            x = self._dot(x, y, self._light(model, now))
        if model.state == "offline" and model.retry_at > now:
            wait = min(wait, 1.0)  # the countdown
        room = max(0, (x_clock - lay.small.width - x) // lay.small.width)
        c.text(x, y, shorten(text, room, lambda ch: ch in lay.small), lay.small, colour, t.bg)
        notice = model.notice
        if notice and notice[2] > now:
            wait = min(wait, notice[2] - now)
        if model.voice.get("until"):
            wait = min(wait, max(0.05, model.voice["until"] - now))
        return wait

    def _light(self, model: Model, now: float) -> Rgb:
        """The dot before the status: the accent when connected, coral when not."""
        t = self.t
        if model.voice.get("state") == "error":
            return t.danger
        if model.state == "offline" or not model.service:
            return t.warning
        if model.state != "ready":
            return t.text3
        return t.accent

    def _dot(self, x: int, y: int, colour: Rgb) -> int:
        lay = self.lay
        size = max(4, lay.small.height * 3 // 8)
        top = y + (lay.small.height - size) // 2
        for row in range(size):  # a round dot, a row at a time
            edge = size / 2 - 0.5
            half = math.sqrt(max(0.0, (size / 2) ** 2 - (row - edge) ** 2))
            left = int(round(size / 2 - half))
            self.canvas.rect(x + left, top + row, max(1, size - 2 * left), 1, colour)
        return x + size + lay.small.width // 2 + 1

    def _status(self, model: Model, now: float) -> Tuple[str, Rgb, bool]:
        t = self.t
        if not model.service:
            return "", t.text3, False
        voice = model.voice_now(now)
        if voice.get("state") == "listening":
            return "Voice message", t.text2, False
        if voice.get("state") == "transcribing":
            return "Voice message", t.text2, True
        if voice.get("state") == "error":
            return "Voice message not sent", t.danger, False
        if model.state == "setup":
            return "Waiting for an address", t.text2, False
        if model.state == "signin":
            return "Waiting to sign in", t.text2, False
        if model.prompt:
            if self.buttons:
                return "Hermes is asking", t.text2, False
            return "Answer this on another device", t.warning, False
        notice = model.notice_now(now)
        if notice:
            return notice[0], {"error": t.danger, "warning": t.warning}.get(notice[1], t.text2), False
        if model.state == "connecting":
            return "Connecting to Hermes", t.text2, True
        if model.state == "offline":
            left = max(0, math.ceil(model.retry_at - now))
            return (f"Offline. Trying again in {left} s" if left else "Offline. Trying again"), t.warning, False
        if model.turn is not None:
            return self._doing(model.turn), t.text2, True
        if model.touch and model.mic and model.voice_available:
            return "Hold to talk", t.text3, False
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

    def _dots(self, x: int, y: int, now: float) -> int:
        """Three lights in a slow wave, like the desk's thinking animation."""
        lay, t = self.lay, self.t
        size = max(2, lay.small.height // 4)
        top = y + (lay.small.height - size) // 2
        lit = int(now * 5) % 3
        for n in range(3):
            self.canvas.rect(x + n * size * 2, top, size, size, t.accent if n == lit else t.accent_dim)
        return x + size * 6 + lay.small.width // 2

    # -- the conversation -------------------------------------------------------------------------

    def _chat(self, model: Model, now: float) -> float:
        lay = self.lay
        bottom = lay.body_bottom
        wait = math.inf
        if model.prompt is not None and model.prompt.get("kind") == "approval" and model.touch:
            bottom, wait = self._buttons(now, model.prompt_at)
        lines = self._chat_lines(model)
        room = bottom - lay.body_top
        if model.turn is not None or model.prompt is not None:
            self._page_key, self._pages = None, 1
            shown = _first(lines, room, lay) if model.prompt is not None else _tail(lines, room, lay)
            self._lines(shown, bottom=bottom)
            return wait
        pages = _paginate(lines, room, lay)
        last = model.messages[-1] if model.messages else {}
        key = (last.get("id"), len(str(last.get("text") or "")), lay.cols, len(pages))
        if key != self._page_key:
            self._page_key, self._page, self._page_at, self._paused = key, 0, now, False
        self._pages = len(pages)
        self._page = min(self._page, len(pages) - 1)
        if self._page < len(pages) - 1 and not self._paused:
            due = self._page_at + _dwell(pages[self._page])
            if now >= due:
                self._page, self._page_at = self._page + 1, now
                self._turned_at = now
                due = now + _dwell(pages[self._page])
            if self._page < len(pages) - 1:
                wait = due - now
        self._lines(pages[self._page])
        if len(pages) > 1:
            self._thumb(self._page, len(pages))
        return wait

    def _thumb(self, page: int, pages: int) -> None:
        """A quiet mark at the right edge: how far through the reply this page is."""
        lay, t = self.lay, self.t
        top, height = lay.body_top, lay.body_bottom - lay.body_top
        size = max(lay.font.height, height // pages)
        y = top + (height - size) * page // max(1, pages - 1)
        width = max(2, self.width // 160)
        self.canvas.rect(self.width - width - 1, top, width, height, t.line)
        self.canvas.rect(self.width - width - 1, y, width, size, t.text3)

    def _buttons(self, now: float, shown_at: float) -> Tuple[int, float]:
        """"Deny" and "Allow once" across the bottom. Returns where the text above must stop, and
        how soon the buttons arm."""
        lay, t, c = self.lay, self.t, self.canvas
        height = max(BUTTON_MIN_HEIGHT, lay.font.height * 2 + 16)
        gap = lay.gutter
        top = self.height - lay.pad - height
        half = (self.width - 2 * lay.gutter - gap) // 2
        armed_at = self.buttons_armed_at = max(self.armed_at, shown_at + ARM_S)
        armed = now >= armed_at
        for name, label, x in (("deny", "Deny", lay.gutter), ("once", "Allow once", lay.gutter + half + gap)):
            pressed = armed and self.pressed == name
            if name == "once":
                fill = blend(t.accent, t.text, 0.3) if pressed else t.accent  # lighter on dark, darker on light
                ink = t.on_accent
            else:
                fill = blend(t.button, t.text, 0.3) if pressed else t.button
                ink = t.text
            if not armed:
                fill, ink = t.button, t.text3
            c.rect(x, top, half, height, fill)
            if pressed:  # an outline while held, so a stylus press shows
                for edge in ((x, top, half, 2), (x, top + height - 2, half, 2), (x, top, 2, height),
                             (x + half - 2, top, 2, height)):
                    c.rect(*edge, t.text)
            font = lay.bold if len(label) * lay.bold.width <= half - 8 else lay.small_bold
            c.text(x + (half - len(label) * font.width) // 2, top + (height - font.height) // 2, label, font, ink, fill)
            self.buttons[name] = (x, top, half, height)
            self.shown.append(f"[{label}]")
        return top - lay.pad, (armed_at - now if not armed else math.inf)

    def _chat_lines(self, model: Model) -> List[Line]:
        lay = self.lay
        cols, has = lay.cols, lay.has
        if model.prompt:
            return self._prompt_lines(model.prompt)
        lines: List[Line] = []
        if model.voice.get("state") == "error":
            lines += plain(str(model.voice.get("error") or ""), cols, has, style="error")
        if model.state == "offline" and model.error:
            lines += plain(model.error, cols, has, style="error")
        user, replies = model.exchange()
        if user is not None:
            if lines:
                lines.append(Line(kind=GAP))
            lines += plain(str(user.get("text") or ""), cols - 1, has, style="user", kind="user", most=2)
            if user.get("error"):
                lines += plain(str(user["error"]), cols, has, style="error")
        for reply in replies:
            if lines:
                lines.append(Line(kind=GAP))
            if reply.get("command") and user is None:
                lines += plain(str(reply["command"]), cols - 1, has, style="user", kind="user", most=2)
                lines.append(Line(kind=GAP))
            lines += markdown(str(reply.get("text") or ""), cols, has)
            if reply.get("media") and reply.get("text"):
                lines.append(Line(kind=GAP))
            for item in reply.get("media") or []:
                label = KIND_LABEL.get(str(item.get("kind")), "File")
                lines += plain(f"{label}: {item.get('name') or 'untitled'}", cols, has, style="dim",
                               first="▪ " if has("▪") else "- ", rest="  ")
            if reply.get("error"):
                lines += plain(str(reply["error"]), cols, has, style="error")
        if model.turn is not None and model.turn.get("text"):
            if lines:
                lines.append(Line(kind=GAP))
            lines += markdown(str(model.turn["text"]), cols, has)
        if not lines:
            lines = [Line([("Nothing here yet.", "head")]), Line(kind=GAP)]
            if model.touch and model.mic and model.voice_available:
                lines += plain("Hold the screen, say something, and let go.", cols, has, style="quote")
            else:
                lines += plain("Send Hermes a message with lantern chat over SSH, and the reply shows here.",
                               cols, has, style="quote")
                if model.touch and model.mic and model.voice_error:
                    lines += [Line(kind=GAP)] + plain(model.voice_error, cols, has, style="dim")
            if model.touch and model.settings.get("touch_calibration") is None:
                lines += [Line(kind=GAP)] + plain("Touch isn't calibrated yet: lantern display --calibrate",
                                                  cols, has, style="dim")
        if model.pairing:
            lines = self._pairing_lines(model.pairing) + [Line(kind=GAP)] + lines
        return lines

    def _prompt_lines(self, prompt: Dict[str, Any]) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        lines = plain(str(prompt.get("title") or "Hermes is asking"), cols, has, style="head")
        if prompt.get("text") and prompt.get("text") != prompt.get("title"):
            lines += plain(str(prompt["text"]), cols, has, style="quote")
        if prompt.get("command"):
            lines.append(Line(kind=GAP))
            lines += markdown("```\n" + str(prompt["command"]) + "\n```", cols, has)
        for choice in prompt.get("choices") or []:
            if prompt.get("kind") == "clarify":
                lines += plain(str(choice.get("label") or ""), cols, has, first="• ", rest="  ")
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
            big = len(code) * lay.bold.width * 2 <= self.width - 2 * lay.gutter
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
            lines += plain("Over SSH, give it your Hermes address:", cols, has)
            command = "lantern setup <address>"
        else:
            lines += plain("Over SSH, run:", cols, has)
            command = "lantern signin"
        lines.append(_chip(command, self.lay))
        lines.append(Line(kind=GAP))
        lines += plain("Or set it up from your phone:", cols, has)
        lines.append(_chip("lantern pair", self.lay))
        return lines

    def _service_lines(self, model: Model, now: float) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        if now - model.service_since < 30:
            return plain("Starting Lantern", cols, has, style="head")
        lines = plain("Lantern isn't running", cols, has, style="head")
        lines.append(Line(kind=GAP))
        lines += plain("Check it over SSH:", cols, has)
        lines.append(_chip("systemctl status lantern", self.lay))
        return lines

    # -- a voice message ------------------------------------------------------------------------

    def _voice(self, voice: Dict[str, Any], now: float) -> float:
        """Listening: a level meter and the seconds so far. Transcribing: a moment's wait."""
        lay, t, c = self.lay, self.t, self.canvas
        listening = voice.get("state") == "listening"
        title = "Listening" if listening else "Transcribing"
        meter_h = lay.font.height
        block = lay.bold.height + lay.font.height // 2 + meter_h + lay.font.height // 2 + lay.font.height * 3
        y = lay.body_top + max(0, (lay.body_bottom - lay.body_top - block) // 2)
        c.text((self.width - len(title) * lay.bold.width) // 2, y, title, lay.bold,
               t.accent if listening else t.text, t.bg)
        self.shown.append(title)
        y += lay.bold.height + lay.font.height // 2
        width = self.width * 2 // 3
        bars = 16
        step = width // bars
        left = (self.width - step * bars) // 2
        level = max(0.0, min(1.0, float(voice.get("level") or 0.0)))
        lit = int(round(math.sqrt(level) * bars))  # a square root: quiet speech still moves it
        for n in range(bars):
            if listening:
                colour, h = (t.accent if n < lit else t.line), meter_h
            else:  # a slow wave while the words come back
                phase = (now * 1.5 - n / bars) % 1.0
                colour = blend(t.line, t.text3, 0.5 + 0.5 * math.cos(phase * 2 * math.pi))
                h = meter_h // 2
            c.rect(left + n * step, y + (meter_h - h) // 2, max(1, step - 2), h, colour)
        y += meter_h + lay.font.height // 2
        if listening:
            seconds = max(0, int(now - float(voice.get("since") or now)))
            hints = [f"{seconds} s", "Let go to send.", "Slide away to cancel."]
        else:
            hints = ["", "Tap to cancel."]
        for n, hint in enumerate(hints):
            if hint:
                hint = shorten(hint, lay.cols, lay.has)
                c.text((self.width - len(hint) * lay.font.width) // 2, y, hint, lay.font,
                       t.text if n == 0 else t.text3, t.bg)
                self.shown.append(hint)
            y += lay.font.height
        return 0.1 if listening else 0.2

    # -- touch calibration ------------------------------------------------------------------------

    def calibration(self, target: Optional[Tuple[int, int]], title: str, hint: str,
                    marks: Optional[List[Tuple[int, int]]] = None) -> None:
        """A crosshair to tap, or the taps so far on a check screen."""
        self.t = themed("dark", "amber")
        self.lay = self.layout("comfortable")
        lay, t, c = self.lay, self.t, self.canvas
        c.clear(t.bg)
        self.shown = [title, hint]
        y = self.height - lay.pad - lay.font.height * 3 if target and target[1] < self.height // 2 else lay.body_top
        for n, (text, font, colour) in enumerate(((title, lay.bold, t.text), (hint, lay.font, t.text3))):
            text = shorten(text, (self.width - 2 * lay.gutter) // font.width, lambda ch: ch in font)
            c.text((self.width - len(text) * font.width) // 2, y + n * lay.font.height * 3 // 2, text, font, colour, t.bg)
        if target:
            x, y = target
            arm = max(10, self.width // 24)
            c.rect(x - arm, y, arm * 2 + 1, 1, t.accent)
            c.rect(x, y - arm, 1, arm * 2 + 1, t.accent)
            c.rect(x - 2, y - 2, 5, 5, t.accent)
        for x, y in marks or []:
            c.rect(x - 3, y - 3, 7, 7, t.accent)

    # -- resting --------------------------------------------------------------------------------

    def _rest(self, model: Model, wall: float) -> None:
        """A calm clock while nothing is happening."""
        lay, t, c = self.lay, self.t, self.canvas
        local = time.localtime(wall)
        clock = time.strftime("%H:%M", local)
        big = bundled(len(LADDER) - 1)
        scale = max(1, min(int(self.width * 0.6) // (len(clock) * big.width), int(self.height * 0.4) // big.height))
        while scale > 1 and big.height * scale + lay.font.height * 2 > self.height:
            scale -= 1
        width = len(clock) * big.width * scale
        top = max(0, (self.height - big.height * scale - lay.font.height * 2) // 2)
        c.text((self.width - width) // 2, top, clock, big, t.text2, t.bg, scale)
        date = time.strftime("%A %d %B", local).replace(" 0", " ")
        date = shorten(date, lay.cols, lay.has)
        c.text((self.width - len(date) * lay.font.width) // 2, top + big.height * scale + lay.font.height // 2,
               date, lay.font, t.text3, t.bg)
        self.shown = [clock, date]

    # -- drawing lines ----------------------------------------------------------------------------

    def _lines(self, lines: List[Line], centre: bool = False, bottom: Optional[int] = None) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        fh = lay.font.height
        bottom = lay.body_bottom if bottom is None else bottom
        y = lay.body_top
        if centre:
            y += max(0, (bottom - lay.body_top - _height(lines, lay)) // 2)
        for line in lines:
            if line.kind in (GAP, "rule"):  # rules become space: the screen has no lines on it
                y += fh // 2
                continue
            font, scale = lay.line_font(line)
            height = font.height * scale
            if y + height > bottom:
                break
            x, bg = lay.gutter, t.bg
            if line.kind == "code":
                bg = t.code_bg
                c.rect(lay.gutter // 2, y, self.width - lay.gutter, fh, bg)
            elif line.kind == "chip":
                bg = t.code_bg
                c.rect(lay.gutter, y, (len(line.text) + 1) * font.width, height, bg)
                x += font.width // 2
            elif line.kind == "user":
                c.rect(lay.gutter, y + 2, max(2, font.width // 5), height - 4, t.accent)
                x += font.width
            for text, style in line.runs:
                face = font
                if style in ("bold", "head") and line.kind not in ("small", "tiny"):
                    face = lay.bold
                x = c.text(x, y, text, face, self._colour(style, line.kind), bg, scale)
            self.shown.append(line.text)
            y += height

    def _colour(self, style: str, kind: str) -> Rgb:
        t = self.t
        if kind in ("code", "chip") or style == "code":
            return t.code
        return {"head": t.accent, "dim": t.text3, "link": t.accent, "quote": t.text2, "error": t.danger,
                "user": t.text2}.get(style, t.text)


def _chrome(step: int) -> int:
    """The size for the bar along the top: a step below the text, but never below 8x16 where the
    text is that size or more (6x12 is for the tiniest screens only)."""
    return step - 1 if step >= 2 else step


def _chip(command: str, lay: Layout) -> Line:
    """A command to type, on a band of its own."""
    return Line([(shorten(command, lay.cols - 1, lay.has), "code")], "chip")


def _one_line(text: str, lay: Layout, style: str = "") -> Line:
    """``text`` on one line however long: in the text's size, else smaller, else without its
    scheme, else cut."""
    room = lay.width - 2 * lay.gutter
    for kind, font in (("text", lay.font), ("small", lay.small), ("tiny", lay.tiny)):
        if len(text) * font.width <= room:
            return Line([(text, style)], kind)
    bare = re.sub(r"^[a-z]+://", "", text)
    if len(bare) * lay.tiny.width <= room:
        return Line([(bare, style)], "tiny")
    return Line([(shorten(bare, room // lay.tiny.width, lambda ch: ch in lay.tiny), style)], "tiny")


def _height(lines: List[Line], lay: Layout) -> int:
    return sum(lay.line_height(line) for line in lines)


def _tail(lines: List[Line], room: int, lay: Layout) -> List[Line]:
    """As many of the last lines as fit: a reply being written shows its newest words."""
    out: List[Line] = []
    used = 0
    for line in reversed(lines):
        h = lay.line_height(line)
        if used + h > room:
            break
        out.append(line)
        used += h
    out.reverse()
    while out and out[0].kind == GAP:
        out.pop(0)
    return out


def _first(lines: List[Line], room: int, lay: Layout) -> List[Line]:
    """As many of the first lines as fit (a question from Hermes reads from its start)."""
    out: List[Line] = []
    used = 0
    for line in lines:
        h = lay.line_height(line)
        if used + h > room:
            break
        out.append(line)
        used += h
    return out


_ITEM = re.compile(r"^\s*(•|\*|-|\d{1,3}[.)])\s")
_SENTENCE_END = re.compile(r"[.!?:;…)\"”']$")


def _break_before(lines: List[Line], n: int) -> int:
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


def _paginate(lines: List[Line], room: int, lay: Layout) -> List[List[Line]]:
    """Pages that each fit ``room``. A page ends early, by up to a third of its height, to break
    between paragraphs or list items, or failing that after a sentence. A heading never ends one."""
    pages: List[List[Line]] = []
    start = 0
    while start < len(lines):
        while start < len(lines) and lines[start].kind in (GAP, "rule"):
            start += 1
        if start >= len(lines):
            break
        used, end = 0, start
        while end < len(lines):
            h = lay.line_height(lines[end])
            if used + h > room:
                break
            used += h
            end += 1
        if end == start:  # a line taller than the page: it goes on a page of its own
            end = start + 1
        elif end < len(lines):
            best, best_score, height = end, _break_before(lines, end), used
            heights = [lay.line_height(line) for line in lines[start:end]]
            for n in range(end - 1, start, -1):
                height -= heights[n - start]
                if height < room * 2 // 3:
                    break
                score = _break_before(lines, n)
                if score > best_score:
                    best, best_score = n, score
            end = best
            while end - 1 > start and _is_heading(lines[end - 1]):  # keep a heading with its text
                end -= 1
        page = lines[start:end]
        while page and page[-1].kind in (GAP, "rule"):
            page.pop()
        if page:
            pages.append(page)
        start = end
    return pages or [[]]


def _is_heading(line: Line) -> bool:
    return line.kind == "text" and bool(line.runs) and all(style == "head" for _, style in line.runs)


def _dwell(page: List[Line]) -> float:
    """How long a page stays: time to read its words at a relaxed pace, within limits."""
    words = sum(len(line.text.split()) for line in page)
    return max(6.0, min(45.0, 3.0 + words / 3.0))
