"""Laying out and drawing the small display.

The screen has three parts: a header (the agent's name, a state light and the time), the
conversation (your last message and Hermes's reply), and a status line (what Hermes is doing,
or why it cannot be reached). With nothing to type on and nothing to scroll with, a reply being
written follows its newest line, and a finished reply too long for the screen turns its own pages
at a reading pace. Left alone, the screen rests on a clock, then switches off.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .canvas import Canvas, Colour, PixelFormat, blend
from .fonts import LADDER, bundled
from .model import Model, quiet_hours
from .text import GAP, Line, markdown, plain, shorten

Rgb = Colour


class Theme(NamedTuple):
    bg: Rgb
    text: Rgb
    text2: Rgb
    text3: Rgb
    accent: Rgb
    accent_dim: Rgb
    warning: Rgb
    danger: Rgb
    line: Rgb
    code: Rgb
    code_bg: Rgb


# The desk's own colours (ui/src/styles/tokens.css), a little brighter where a cheap TFT loses them.
THEMES: Dict[str, Theme] = {
    "dark": Theme(bg=(0, 0, 0), text=(242, 243, 251), text2=(170, 176, 214), text3=(133, 139, 182),
                  accent=(111, 147, 255), accent_dim=(48, 64, 170), warning=(245, 189, 100),
                  danger=(255, 138, 138), line=(40, 44, 92), code=(159, 224, 184), code_bg=(18, 21, 56)),
    "light": Theme(bg=(244, 245, 251), text=(12, 14, 46), text2=(70, 76, 118), text3=(91, 97, 141),
                   accent=(42, 82, 204), accent_dim=(150, 168, 230), warning=(154, 99, 0),
                   danger=(194, 44, 44), line=(210, 214, 235), code=(20, 110, 70), code_bg=(228, 232, 246)),
    # A one-colour OLED: everything lit is white. Shape and weight carry what colour would.
    "mono": Theme(bg=(0, 0, 0), text=(255, 255, 255), text2=(255, 255, 255), text3=(255, 255, 255),
                  accent=(255, 255, 255), accent_dim=(255, 255, 255), warning=(255, 255, 255),
                  danger=(255, 255, 255), line=(255, 255, 255), code=(255, 255, 255), code_bg=(0, 0, 0)),
}

TEXT_SIZES = ("compact", "comfortable", "large")
KIND_LABEL = {"image": "Picture", "audio": "Audio", "file": "File"}


def theme_name(setting: str, wall: float) -> str:
    """``auto`` follows the time of day, as the desk does: light from 07:00 to 19:00."""
    if setting in THEMES:
        return setting
    hour = time.localtime(wall).tm_hour
    return "light" if setting == "auto" and 7 <= hour < 19 else "dark"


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
        self.header = _has_header(height)  # a screen as small as a 128x64 OLED gives its top row to the text
        self.body_top = self.bar + self.pad * 2 if self.header else self.pad
        self.body_bottom = height - self.bar - self.pad * 2

    @staticmethod
    def _measure(width: int, height: int, step: int) -> Tuple[int, int, int, int, int]:
        fw, fh = LADDER[step][:2]
        ch = LADDER[_chrome(step)][1]
        gutter = max(2, width // 40)
        pad = max(1, ch // 8)
        bar = ch + pad * 2
        cols = (width - 2 * gutter) // fw
        rows = (height - (2 if _has_header(height) else 1) * (bar + 2 * pad)) // fh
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


class Painter:
    def __init__(self, width: int, height: int, fmt: PixelFormat, theme: str = "", text_size: str = ""):
        self.canvas = Canvas(width, height, fmt)
        self.width, self.height = width, height
        self.theme_override, self.size_override = theme, text_size
        self._layouts: Dict[str, Layout] = {}
        self.mode = ""
        self.shown: List[str] = []  # the text drawn in the last frame, for tests and `--once`
        self._page_key: Any = None
        self._page = 0
        self._page_at = 0.0
        self._turned_at = 0.0  # when a page last turned by itself: that counts as activity
        self._pages = 1

    def layout(self, text_size: str) -> Layout:
        if text_size not in self._layouts:
            self._layouts[text_size] = Layout(self.width, self.height, text_size)
        return self._layouts[text_size]

    # -- one frame -------------------------------------------------------------------------------

    def paint(self, model: Model, now: Optional[float] = None, wall: Optional[float] = None) -> float:
        """Draw the screen for this moment. Returns how many seconds it can stay as it is."""
        now = time.monotonic() if now is None else now
        wall = time.time() if wall is None else wall
        settings = model.settings
        self.t = THEMES[theme_name(self.theme_override or str(settings.get("theme") or "dark"), wall)]
        size = self.size_override or str(settings.get("text_size") or "comfortable")
        self.lay = self.layout(size if size in TEXT_SIZES else "comfortable")
        self.shown = []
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
        self._header(model, now, wall)
        if self.mode == "service":
            self._lines(self._service_lines(model, now), centre=True)
            waits.append(1.0)
        elif self.mode in ("setup", "signin"):
            self._lines(self._setup_lines(model), centre=True)
        else:
            waits.append(self._chat(model, now))
        waits.append(self._footer(model, now))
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
        if model.turn is not None or model.prompt is not None or model.pairing:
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

    # -- the parts ------------------------------------------------------------------------------

    def _header(self, model: Model, now: float, wall: float) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        if not lay.header:
            return
        clock = time.strftime("%H:%M", time.localtime(wall))
        x_clock = self.width - lay.gutter - len(clock) * lay.small.width
        c.text(x_clock, lay.pad, clock, lay.small, t.text2, t.bg)
        size = max(4, lay.small.height // 2)
        x_light = x_clock - size - lay.small.width
        c.rect(x_light, lay.pad + (lay.small.height - size) // 2, size, size, self._light(model, now))
        room = max(1, (x_light - lay.gutter) // lay.small.width - 1)
        name = shorten(model.agent if model.service else "Lantern", room, lambda ch: ch in lay.small)
        c.text(lay.gutter, lay.pad, name, lay.small_bold, t.text, t.bg)
        c.rect(0, lay.bar, self.width, 1, t.line)

    def _light(self, model: Model, now: float) -> Rgb:
        t = self.t
        if not model.service or model.state != "ready":
            return t.text3
        if model.prompt:
            return t.warning
        if model.turn is not None:
            return blend(t.accent_dim, t.accent, 0.5 + 0.5 * math.sin(now * math.pi))  # breathing
        return t.accent_dim

    def _footer(self, model: Model, now: float) -> float:
        """The status line. Returns how soon it changes by itself."""
        lay, t, c = self.lay, self.t, self.canvas
        top = self.height - lay.bar
        c.rect(0, top - 1, self.width, 1, t.line)
        y = top + lay.pad
        x = lay.gutter
        wait = math.inf
        right = ""
        if self.mode == "chat" and self._pages > 1:
            right = f"{self._page + 1}/{self._pages}"
        text, colour, moving = self._status(model, now)
        if moving:
            x = self._dots(x, y, now)
            wait = 0.2
        if model.state == "offline" and model.retry_at > now:
            wait = min(wait, 1.0)  # the countdown
        room = (self.width - lay.gutter - x) // lay.small.width - (len(right) + 1 if right else 0)
        c.text(x, y, shorten(text, max(0, room), lambda ch: ch in lay.small), lay.small, colour, t.bg)
        if right:
            c.text(self.width - lay.gutter - len(right) * lay.small.width, y, right, lay.small, t.text3, t.bg)
        notice = model.notice
        if notice and notice[2] > now:
            wait = min(wait, notice[2] - now)
        return wait

    def _status(self, model: Model, now: float) -> Tuple[str, Rgb, bool]:
        t = self.t
        if not model.service:
            return "", t.text3, False
        if model.state == "setup":
            return "Waiting for a Hermes address", t.text3, False
        if model.state == "signin":
            return "Waiting to sign in", t.text3, False
        if model.prompt:
            return "Can't answer from this display yet", t.warning, False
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
        if self.mode == "chat" and self._pages > 1:
            return "", t.text3, False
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
        lines = self._chat_lines(model)
        room = lay.body_bottom - lay.body_top
        if model.turn is not None or model.prompt is not None:
            self._page_key, self._pages = None, 1
            self._lines(_tail(lines, room, lay.font.height))
            return math.inf
        pages = _paginate(lines, room, lay.font.height)
        last = model.messages[-1] if model.messages else {}
        key = (last.get("id"), len(str(last.get("text") or "")), lay.cols, len(pages))
        if key != self._page_key:
            self._page_key, self._page, self._page_at = key, 0, now
        self._pages = len(pages)
        wait = math.inf
        if self._page < len(pages) - 1:
            due = self._page_at + _dwell(pages[self._page])
            if now >= due:
                self._page, self._page_at = self._page + 1, now
                self._turned_at = now
                due = now + _dwell(pages[self._page])
            if self._page < len(pages) - 1:
                wait = due - now
        self._lines(pages[min(self._page, len(pages) - 1)])
        return wait

    def _chat_lines(self, model: Model) -> List[Line]:
        lay = self.lay
        cols, has = lay.cols, lay.has
        if model.prompt:
            return self._prompt_lines(model.prompt)
        lines: List[Line] = []
        if model.state == "offline" and model.error:
            lines += plain(model.error, cols, has, style="error")
        user, replies = model.exchange()
        if user is not None:
            if lines:
                lines.append(Line(kind=GAP))
            lines += plain(str(user.get("text") or ""), cols - 1, has, style="user", kind="user", most=3)
            if user.get("error"):
                lines += plain(str(user["error"]), cols, has, style="error")
        for reply in replies:
            if lines:
                lines.append(Line(kind=GAP))
            if reply.get("command") and user is None:
                lines += plain(str(reply["command"]), cols - 1, has, style="user", kind="user")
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
            lines = [Line([("Nothing here yet.", "quote")]), Line(kind=GAP)]
            lines += plain("Send Hermes a message with lantern chat over SSH, and the reply shows here.",
                           cols, has, style="dim")
        if model.pairing:
            lines = self._pairing_lines(model.pairing) + [Line(kind=GAP)] + lines
        return lines

    def _prompt_lines(self, prompt: Dict[str, Any]) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        lines = plain("Hermes is asking", cols, has, style="head")
        lines += plain(str(prompt.get("title") or ""), cols, has, style="bold")
        if prompt.get("text") and prompt.get("text") != prompt.get("title"):
            lines += plain(str(prompt["text"]), cols, has)
        if prompt.get("command"):
            lines.append(Line(kind=GAP))
            lines += markdown("```\n" + str(prompt["command"]) + "\n```", cols, has)
        for choice in prompt.get("choices") or []:
            if prompt.get("kind") == "clarify":
                lines += plain(str(choice.get("label") or ""), cols, has, first="• ", rest="  ")
        return lines

    def _pairing_lines(self, pairing: Dict[str, Any]) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        addresses = [a for a in pairing.get("addresses") or [] if a]
        lines = plain("On your phone, open", cols, has, style="quote")
        lines += plain(addresses[-1] if addresses else str(pairing.get("url") or ""), cols, has, style="link")
        lines += plain("and enter the code", cols, has, style="quote")
        code = str(pairing.get("code") or "")
        if code:
            big = len(code) * 2 <= cols
            lines.append(Line([(code, "head")], "big" if big else "text"))
        return lines

    def _setup_lines(self, model: Model) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        if model.state == "setup":
            lines = plain("Set up Lantern", cols, has, style="head")
        else:
            lines = plain("Sign in to Hermes", cols, has, style="head")
            if model.error:
                lines += plain(model.error, cols, has, style="error")
        lines.append(Line(kind=GAP))
        if model.pairing:  # setting up from a phone: its address and code are all that matter now
            return lines + self._pairing_lines(model.pairing)
        if model.state == "setup":
            lines += plain("Over SSH, give it your Hermes address:", cols, has, style="quote")
            command = "lantern setup <address>"
        else:
            lines += plain("Over SSH, run:", cols, has, style="quote")
            command = "lantern signin"
        lines += plain(command, cols, has, style="code", kind="code")
        lines.append(Line(kind=GAP))
        lines += plain("Or do it from your phone: lantern pair", cols, has, style="dim")
        return lines

    def _service_lines(self, model: Model, now: float) -> List[Line]:
        cols, has = self.lay.cols, self.lay.has
        if now - model.service_since < 30:
            return plain("Starting Lantern", cols, has, style="head")
        lines = plain("Lantern isn't running", cols, has, style="head")
        lines += plain("Check it over SSH:", cols, has, style="quote")
        lines.append(Line(kind=GAP))
        lines += plain("systemctl status lantern", cols, has, style="code", kind="code")
        return lines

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

    def _lines(self, lines: List[Line], centre: bool = False) -> None:
        lay, t, c = self.lay, self.t, self.canvas
        fh, fw = lay.font.height, lay.font.width
        y = lay.body_top
        if centre:
            y += max(0, (lay.body_bottom - lay.body_top - _height(lines, fh)) // 2)
        for line in lines:
            if line.kind == GAP:
                y += fh // 2
                continue
            scale = 2 if line.kind == "big" else 1
            if y + fh * scale > lay.body_bottom:
                break
            if line.kind == "rule":
                c.rect(lay.gutter, y + fh // 2, self.width - 2 * lay.gutter, 1, t.line)
                y += fh
                continue
            x, bg = lay.gutter, t.bg
            if line.kind == "code":
                bg = t.code_bg
                c.rect(lay.gutter // 2, y, self.width - lay.gutter, fh, bg)
            elif line.kind == "user":
                c.rect(lay.gutter, y + 1, max(2, fw // 4), fh - 2, t.accent_dim)
                x += fw
            for text, style in line.runs:
                font = lay.bold if style in ("bold", "head") else lay.font
                x = c.text(x, y, text, font, self._colour(style, line.kind), bg, scale)
            self.shown.append(line.text)
            y += fh * scale

    def _colour(self, style: str, kind: str) -> Rgb:
        t = self.t
        if kind == "code" or style == "code":
            return t.code
        return {"head": t.accent, "dim": t.text3, "link": t.accent, "quote": t.text2, "error": t.danger,
                "user": t.text2}.get(style, t.text)


def _has_header(height: int) -> bool:
    return height >= 120


def _chrome(step: int) -> int:
    """The size for the header and status line: a step below the text, but never below 8x16 where
    the text is that size or more (6x12 is for the tiniest screens only)."""
    return step - 1 if step >= 2 else step


def _line_height(line: Line, fh: int) -> int:
    return fh // 2 if line.kind == GAP else fh * (2 if line.kind == "big" else 1)


def _height(lines: List[Line], fh: int) -> int:
    return sum(_line_height(line, fh) for line in lines)


def _tail(lines: List[Line], room: int, fh: int) -> List[Line]:
    """As many of the last lines as fit: a reply being written shows its newest words."""
    out: List[Line] = []
    used = 0
    for line in reversed(lines):
        h = _line_height(line, fh)
        if used + h > room:
            break
        out.append(line)
        used += h
    out.reverse()
    while out and out[0].kind == GAP:
        out.pop(0)
    return out


def _paginate(lines: List[Line], room: int, fh: int) -> List[List[Line]]:
    pages: List[List[Line]] = []
    page: List[Line] = []
    used = 0
    for n, line in enumerate(lines):
        h = _line_height(line, fh)
        if page and _is_heading(line):  # a heading starts a page rather than end one
            after = next((x for x in lines[n + 1:] if x.kind != GAP), None)
            h += _line_height(after, fh) if after is not None else 0
        if page and used + h > room:
            pages.append(page)
            page, used = [], 0
        if not page and line.kind == GAP:
            continue
        page.append(line)
        used += _line_height(line, fh)
    if page:
        pages.append(page)
    for page in pages:
        while page and page[-1].kind == GAP:
            page.pop()
    return pages or [[]]


def _is_heading(line: Line) -> bool:
    return line.kind == "text" and bool(line.runs) and all(style == "head" for _, style in line.runs)


def _dwell(page: List[Line]) -> float:
    """How long a page stays: time to read its words at a relaxed pace, within limits."""
    words = sum(len(line.text.split()) for line in page)
    return max(6.0, min(45.0, 3.0 + words / 3.0))
