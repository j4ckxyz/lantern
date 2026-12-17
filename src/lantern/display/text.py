"""Replies as lines for a small screen: Markdown made plain, then wrapped to a number of columns.

The fonts are fixed-width, so a line is a list of characters, each with a style. Markdown becomes
what a low-resolution panel can show well: headings in colour, lists with hanging indents, code
on a band of its own, links as their words (or a short address), tables row by row. A character
the font lacks is swapped for a close one (a tick for a square root, an accent dropped) or left
out (emoji), so nothing turns into boxes.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

Cell = Tuple[str, str]  # one character and its style
Has = Callable[[str], bool]

# Styles: "" body text, "bold", "head" (headings), "code", "dim", "link", "quote", "error", "user",
# "mark" (a list's bullet or number).


class Line:
    """One row on the screen. ``kind`` tells the painter how to draw it: "text", "user" (your own
    message, in its bubble), "code" (a band behind it), "quote" (a bar beside it), "rule", "gap"
    (half a row of space) or "big" (twice the size, for a pairing code)."""

    __slots__ = ("runs", "kind")

    def __init__(self, runs: Sequence[Tuple[str, str]] = (), kind: str = "text"):
        self.runs = list(runs)
        self.kind = kind

    @property
    def text(self) -> str:
        return "".join(text for text, _ in self.runs)

    def __repr__(self) -> str:
        return f"Line({self.kind}: {self.text!r})"


GAP = "gap"

_SUBSTITUTES = {
    "✓": "√v", "✔": "√v", "☑": "√v", "✅": "√v",  # ticks
    "✗": "×x", "✘": "×x", "❌": "×x", "☒": "×x",  # crosses
    "★": "*", "☆": "*", "⭐": "*",
    "►": "▸>", "▶": "▸>", "➜": "→>", "➡": "→>", "⇒": "→>",
    "•": "•*", "−": "-",
}
_SPACES = "       　"
_INVISIBLE = "​‌‍⁠﻿︎️"


def clean_char(ch: str, has: Has) -> str:
    """``ch`` as the font can draw it: itself, a stand-in, nothing (emoji), or ``?``."""
    if has(ch):
        return ch
    if ch in _SPACES:
        return " "
    if ch in _INVISIBLE:
        return ""
    for option in _SUBSTITUTES.get(ch, ""):
        if has(option):
            return option
    category = unicodedata.category(ch)
    if category[0] in "CM" or category == "Sk":  # controls, marks, format characters
        return ""
    base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
    if base and base != ch and all(has(c) for c in base):
        return base
    if category[0] == "S" or ord(ch) >= 0x1F000:  # pictures and symbols: emoji and the like
        return ""
    return "?" if has("?") else ""


def clean(text: str, has: Has) -> str:
    return "".join(clean_char(ch, has) for ch in unicodedata.normalize("NFC", text))


# -- inline Markdown ------------------------------------------------------------------------------

_INLINE = re.compile(
    r"(?P<tick>`+)(?P<code>.+?)(?P=tick)"
    r"|!\[(?P<alt>[^\]]*)\]\([^)]*\)"
    r"|\[(?P<label>[^\]]+)\]\((?P<href>[^)\s]*)[^)]*\)"
    r"|<(?P<auto>https?://[^>\s]+)>"
    r"|(?P<url>https?://[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'\"*_])"
    r"|\*\*(?P<b1>.+?)\*\*|__(?P<b2>.+?)__"
    r"|~~(?P<strike>.+?)~~"
    r"|(?<![\w*])\*(?P<i1>[^\s*](?:[^*]*?[^\s*])?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<i2>[^\s_](?:[^_]*?[^\s_])?)_(?![\w_])"
)


def short_url(url: str, limit: int = 28) -> str:
    """``https://www.example.com/a/long/path?x=1`` becomes ``example.com/a/long/path?x=1``, and
    past ``limit`` characters just the site and an ellipsis."""
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url, flags=re.IGNORECASE)
    text = re.sub(r"^www\.", "", text).rstrip("/")
    if len(text) > limit:
        host = text.split("/", 1)[0]
        text = host[:limit - 2] + "/…" if "/" in text else host[:limit - 1] + "…"
    return text


def inline(text: str, base: str = "") -> List[Cell]:
    """The characters of one paragraph of Markdown, each with its style."""
    cells: List[Cell] = []
    pos = 0
    for m in _INLINE.finditer(text):
        cells.extend((ch, base) for ch in text[pos:m.start()])
        pos = m.end()
        g = m.groupdict()
        if g["code"] is not None:
            cells.extend((ch, "code") for ch in g["code"].strip())
        elif g["alt"] is not None:
            cells.extend((ch, "dim") for ch in f"[Picture: {g['alt'].strip() or 'image'}]")
        elif g["label"] is not None:
            label = g["label"].strip()
            shown = short_url(label) if re.match(r"^(https?://|www\.)", label) else label
            cells.extend(inline(shown, "link") if shown == label else [(ch, "link") for ch in shown])
        elif g["auto"] is not None or g["url"] is not None:
            cells.extend((ch, "link") for ch in short_url(g["auto"] or g["url"]))
        elif g["b1"] is not None or g["b2"] is not None:
            cells.extend(inline(g["b1"] or g["b2"] or "", "head" if base == "head" else "bold"))
        elif g["strike"] is not None:
            cells.extend(inline(g["strike"], "dim"))
        else:  # emphasis: the fonts have no italic, so it reads as the text around it
            cells.extend(inline(g["i1"] or g["i2"] or "", base))
    cells.extend((ch, base) for ch in text[pos:])
    return cells


# -- wrapping -------------------------------------------------------------------------------------

def _runs(cells: Iterable[Cell]) -> List[Tuple[str, str]]:
    runs: List[Tuple[str, str]] = []
    for ch, style in cells:
        if runs and runs[-1][1] == style:
            runs[-1] = (runs[-1][0] + ch, style)
        else:
            runs.append((ch, style))
    return runs


def _cleaned(cells: Iterable[Cell], has: Has) -> List[Cell]:
    out: List[Cell] = []
    for ch, style in cells:
        for c in clean_char(ch, has) if ch not in "\n" else " ":
            out.append((c, style))
    return out


def wrap(cells: Sequence[Cell], cols: int, first: Sequence[Cell] = (), rest: Sequence[Cell] = (),
         kind: str = "text") -> List[Line]:
    """Greedy word wrap into lines of at most ``cols`` characters. ``first`` starts the first line
    (a bullet), ``rest`` every other (the hanging indent). A word longer than a line is broken."""
    words: List[List[Cell]] = []
    current: List[Cell] = []
    for cell in cells:
        if cell[0] == " ":
            if current:
                words.append(current)
                current = []
        else:
            current.append(cell)
    if current:
        words.append(current)

    lines: List[List[Cell]] = []
    line: List[Cell] = list(first)
    used, has_word = len(line), False
    for word in words:
        need = len(word) + (1 if has_word else 0)
        if used + need <= cols:
            if has_word:
                line.append((" ", word[0][1] if line[-1][1] == word[0][1] else ""))
            line.extend(word)
            used += need
            has_word = True
            continue
        if has_word:
            lines.append(line)
            line = list(rest)
            used, has_word = len(line), False
        while len(word) > cols - used:
            take = max(1, cols - used)
            line.extend(word[:take])
            lines.append(line)
            line = list(rest)
            used = len(line)
            word = word[take:]
        line.extend(word)
        used += len(word)
        has_word = bool(word)
    if has_word or not lines:
        lines.append(line)
    return [Line(_runs(cells), kind) for cells in lines]


def plain(text: str, cols: int, has: Has, style: str = "", kind: str = "text",
          first: str = "", rest: str = "", most: Optional[int] = None) -> List[Line]:
    """Text without Markdown (your own message, an error), wrapped. With ``most``, at most that
    many lines, the last ending in an ellipsis when something was cut."""
    lines: List[Line] = []
    for paragraph in text.replace("\r\n", "\n").split("\n"):
        if paragraph.strip():
            cells = _cleaned(((ch, style) for ch in paragraph.strip()), has)
            lines.extend(wrap(cells, cols, [(c, style) for c in first], [(c, style) for c in rest], kind))
    if most is not None and len(lines) > most:
        lines = lines[:most]
        last = lines[-1]
        cut = last.text[:max(0, cols - 1)].rstrip()
        lines[-1] = Line([(cut + ("…" if has("…") else "..."), style)], kind)
    return lines


def shorten(text: str, cols: int, has: Has) -> str:
    """One line of at most ``cols`` characters, with an ellipsis when it had to be cut."""
    text = " ".join(clean(text, has).split())
    if len(text) <= cols:
        return text
    dots = "…" if has("…") else "..."
    return text[:max(0, cols - len(dots))].rstrip() + dots


# -- block Markdown -------------------------------------------------------------------------------

_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def markdown(text: str, cols: int, has: Has) -> List[Line]:
    """A reply's Markdown as screen lines, with half-row gaps between blocks."""
    out: List[Line] = []
    previous = ""

    def block(lines: List[Line], kind: str) -> None:
        nonlocal previous
        if not lines:
            return
        if out and not (kind == previous and kind in ("item", "row")):
            out.append(Line(kind=GAP))
        out.extend(lines)
        previous = kind

    bullet = "•" if has("•") else "*"
    rows = text.replace("\r\n", "\n").expandtabs(4).split("\n")
    paragraph: List[str] = []

    def flush() -> None:
        if paragraph:
            block(wrap(_cleaned(inline(" ".join(paragraph)), has), cols), "para")
            paragraph.clear()

    i = 0
    while i < len(rows):
        row = rows[i]
        fence = _FENCE.match(row)
        if fence:
            flush()
            marker, code = fence.group(1), []
            i += 1
            while i < len(rows) and not rows[i].strip().startswith(marker):
                code.append(rows[i])
                i += 1
            i += 1  # the closing fence (or the end of a reply still being written)
            lines: List[Line] = []
            for source in code or [""]:
                cells = _cleaned(((ch, "code") for ch in source.rstrip()), has)
                chunks = [cells[n:n + cols] for n in range(0, len(cells), cols)] or [[]]
                lines.extend(Line(_runs(chunk), "code") for chunk in chunks)
            block(lines, "code")
            continue
        if not row.strip():
            flush()
            previous = "" if previous not in ("item", "row") else previous + "-end"
            i += 1
            continue
        heading = _HEADING.match(row)
        if heading:
            flush()
            block(wrap(_cleaned(inline(heading.group(1), "head"), has), cols), "head")
            i += 1
            continue
        if _RULE.match(row):
            flush()
            block([Line(kind="rule")], "rule")
            i += 1
            continue
        if row.strip().startswith("|") and row.strip().count("|") >= 2:
            flush()
            table = []
            while i < len(rows) and rows[i].strip().startswith("|"):
                table.append(rows[i])
                i += 1
            sep = " │ " if has("│") else " | "
            header = len(table) > 1 and _TABLE_SEPARATOR.match(table[1]) is not None
            for n, line in enumerate(r for r in table if not _TABLE_SEPARATOR.match(r)):
                cells_text = [c.strip() for c in line.strip().strip("|").split("|")]
                cells: List[Cell] = []
                for k, cell in enumerate(cells_text):
                    if k:
                        cells.extend((ch, "dim") for ch in sep)
                    cells.extend(inline(cell, "bold" if header and n == 0 else ""))
                block(wrap(_cleaned(cells, has), cols, rest=[(" ", ""), (" ", "")]), "row")
            continue
        quote = _QUOTE.match(row)
        if quote:
            flush()
            said = []
            while i < len(rows) and _QUOTE.match(rows[i]) and rows[i].strip() != ">":
                said.append(_QUOTE.match(rows[i]).group(1))  # type: ignore[union-attr]
                i += 1
            if i < len(rows) and rows[i].strip() == ">":
                i += 1
            indent = [(" ", "quote"), (" ", "quote")]  # the painter draws the bar in this space
            block(wrap(_cleaned(inline(" ".join(said), "quote"), has), cols, indent, indent, kind="quote"), "quote")
            continue
        item = _ITEM.match(row)
        if item:
            flush()
            indent, marker, body = item.groups()
            i += 1
            while i < len(rows) and rows[i].strip() and not _ITEM.match(rows[i]) and not _FENCE.match(rows[i]) \
                    and not _HEADING.match(rows[i]) and not rows[i].strip().startswith("|"):
                body += " " + rows[i].strip()  # a wrapped item, or a lazy continuation
                i += 1
            level = min(len(indent) // 2, 3)
            mark = bullet if marker in "-*+" else marker
            lead = "  " * level + mark + " "
            first = [(c, "mark") for c in lead]
            rest = [(" ", "")] * len(lead)
            block(wrap(_cleaned(inline(body), has), cols, first, rest), "item")
            continue
        paragraph.append(row.strip())
        i += 1
    flush()
    return out
