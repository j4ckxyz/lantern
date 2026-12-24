"""What of a reply is read aloud, and when.

A reply is read out while Hermes is still writing it, a sentence at a time, so the first words are
heard without waiting for the last. The text on screen is never changed: only what is sent to be
spoken leaves out what sounds bad (code, addresses, brackets, Markdown).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import List, Optional

LONGEST = 4000  # characters read out of one reply

_CODE_BLOCK = re.compile(r"```.*?(```|$)", re.DOTALL)
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_BRACKETS = re.compile(r"[ \t]*[(\[]([^()\[\]\n]*)[)\]]([ \t]*)(?=(\w)?)")
# Where a reply can be cut: after a sentence (and what closes it), or at the end of a line.
_BREAK = re.compile(r"[.!?…]+[\"'”’)\]*_]*\s+|\n+")
_LIST_NUMBER = re.compile(r"(?:^|\n)[ \t]*\d+[.)]\s*$")


def _aside(m: "re.Match[str]") -> str:
    """An aside in brackets, between commas: voices stop dead at a bracket."""
    inside = m.group(1).strip()
    if not inside:
        return m.group(2)
    return f", {inside}" + (", " if m.group(3) else m.group(2))


def speakable(markdown: str) -> str:
    """A reply as something worth hearing: no code, no URLs, no brackets, no Markdown punctuation."""
    text = _CODE_BLOCK.sub(" The code is on the screen. ", markdown)
    text = _MD_LINK.sub(lambda m: m.group(1), text)
    text = _URL.sub("the link on the screen", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^[ \t]*[-|: \t]*---[-|: \t]*$", "", text, flags=re.MULTILINE)  # a table's rule, or a line across
    text = re.sub(r"(?<=\w)_(?=\w)", " ", text)  # a name like this_week
    text = re.sub(r"(\*\*|__|\*|_|~~)", "", text)
    text = re.sub(r"\|", " ", text)
    text = _BRACKETS.sub(_aside, text)
    text = re.sub(r"[ \t]+,", ",", re.sub(r"^[ \t]*,[ \t]*", "", text, flags=re.MULTILINE))
    return re.sub(r"\s+\n", "\n", re.sub(r"[ \t]+", " ", text)).strip()[:LONGEST]


def _cut(text: str, start: int) -> int:
    """How far ``text`` can be read out already: whole sentences, and never part of a code block,
    a link or an aside. ``start`` when nothing more can."""
    best = start
    for m in _BREAK.finditer(text, start):
        piece = text[start:m.end()]
        if piece.count("```") % 2:
            continue
        if "\n" not in m.group() and (piece.count("(") > piece.count(")") or piece.count("[") > piece.count("]")
                                      or _LIST_NUMBER.search(piece)):
            continue
        best = m.end()
    return best


class Reading:
    """One reply being read out: what has been written goes in, what to say next comes out of
    ``parts`` (None after the last)."""

    def __init__(self, message_id: str):
        self.id = uuid.uuid4().hex[:10]
        self.message_id = message_id
        self.stop = asyncio.Event()
        self.over = asyncio.Event()  # nothing more will be added
        self.parts: "asyncio.Queue[Optional[str]]" = asyncio.Queue()
        self.said: List[str] = []
        self._length = 0
        self._text = ""  # of the part of the reply now being written, and how much of it is read
        self._read = 0

    def write(self, text: str, whole: bool = False) -> None:
        """The part being written reads ``text`` so far; ``whole`` when it is finished. A reply has
        several parts when Hermes says something, uses a tool and goes on."""
        text = text.lstrip()
        if text[:self._read] != self._text[:self._read]:
            # Hermes put other words in place of ones already said. Saying them again would only confuse.
            if whole:
                self._text, self._read = "", 0
            return
        end = len(text) if whole else _cut(text, self._read)
        piece = text[self._read:end]
        self._text, self._read = ("", 0) if whole else (text, end)
        self.say(speakable(piece), "\n" if whole or "\n" in piece[len(piece.rstrip()):] else " ")

    def say(self, words: str, gap: str = "\n") -> None:
        if words and not self.over.is_set() and self._length < LONGEST:
            self._length += len(words)
            self.said.append(words + gap)
            self.parts.put_nowait(words + gap)

    def finish(self) -> None:
        if not self.over.is_set():
            self.over.set()
            self.parts.put_nowait(None)
