"""Bitmap fonts for the small display.

Linux console fonts (PSF 1 and 2) are crisp at low resolution, a few kilobytes each, and need no
font engine to draw. Lantern bundles Terminus Font in five sizes (``src/lantern/fonts``, SIL Open
Font License 1.1), so the display looks the same on the Pi as in a preview on a laptop, and
nothing more is installed for it.

The ``display_font`` setting names a folder of other PSF fonts to draw with instead
(``use_folder``): each one whose glyphs are one of the bundled sizes stands in for it, so the
layout, and the check that no text is cut off, stay as they are. A letter such a font lacks is
drawn in Terminus of the same size, so a smaller font loses no bullets, quotes or arrows.
"""

from __future__ import annotations

import gzip
import struct
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from ..errors import LanternError

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"

# The bundled sizes, smallest first: (cell width, cell height, regular, bold or None).
LADDER: List[Tuple[int, int, str, Optional[str]]] = [
    (6, 12, "Uni2-Terminus12x6.psf.gz", None),
    (8, 16, "Uni2-Terminus16.psf.gz", "Uni2-TerminusBold16.psf.gz"),
    (10, 20, "Uni2-Terminus20x10.psf.gz", "Uni2-TerminusBold20x10.psf.gz"),
    (12, 24, "Uni2-Terminus24x12.psf.gz", "Uni2-TerminusBold24x12.psf.gz"),
    (16, 32, "Uni2-Terminus32x16.psf.gz", "Uni2-TerminusBold32x16.psf.gz"),
]

_PSF1 = b"\x36\x04"
_PSF2 = b"\x72\xb5\x4a\x86"


class Font:
    """One fixed-width bitmap font: every character is ``width`` by ``height`` pixels."""

    def __init__(self, data: bytes, name: str = ""):
        self.name = name
        if data[:4] == _PSF2:
            _, _, header, flags, count, size, height, width = struct.unpack_from("<4sIIIIIII", data)
            self.width, self.height = width, height
            glyphs = data[header:header + count * size]
            table = data[header + count * size:] if flags & 1 else b""
            self._map = _psf2_table(table, count) if table else {}
        elif data[:2] == _PSF1:
            mode, size = data[2], data[3]
            count = 512 if mode & 1 else 256
            self.width, self.height = 8, size
            glyphs = data[4:4 + count * size]
            table = data[4 + count * size:] if mode & 6 else b""
            self._map = _psf1_table(table, count) if table else {}
        else:
            raise LanternError(f"{name or 'That file'} is not a console font (PSF).")
        if not self._map:  # no Unicode table: the glyphs are in Latin-1 order
            self._map = {chr(i): i for i in range(min(count, 256))}
        self._size = size
        self._glyphs = glyphs
        self._row_bytes = (self.width + 7) // 8
        self._rows: Dict[str, Tuple[int, ...]] = {}
        self.fallback: Optional["Font"] = None  # a font of the same size for letters this one lacks

    def __contains__(self, ch: str) -> bool:
        return ch in self._map or (self.fallback is not None and ch in self.fallback)

    def rows(self, ch: str) -> Tuple[int, ...]:
        """The glyph as one integer per pixel row; the highest of ``width`` bits is the left pixel."""
        found = self._rows.get(ch)
        if found is not None:
            return found
        if ch not in self._map and self.fallback is not None and ch in self.fallback:
            return self.fallback.rows(ch)
        index = self._map.get(ch, self._map.get("?", 0))
        start = index * self._size
        raw = self._glyphs[start:start + self._size]
        spare = self._row_bytes * 8 - self.width
        rows = tuple(int.from_bytes(raw[r * self._row_bytes:(r + 1) * self._row_bytes], "big") >> spare
                     for r in range(self.height))
        self._rows[ch] = rows
        return rows


def _psf2_table(table: bytes, count: int) -> Dict[str, int]:
    found: Dict[str, int] = {}
    glyph, pos = 0, 0
    while glyph < count and pos < len(table):
        end = table.find(b"\xff", pos)
        if end < 0:
            break
        singles = table[pos:end].split(b"\xfe", 1)[0]  # after 0xFE come sequences: not needed here
        for ch in singles.decode("utf-8", "ignore"):
            found.setdefault(ch, glyph)
        glyph, pos = glyph + 1, end + 1
    return found


def _psf1_table(table: bytes, count: int) -> Dict[str, int]:
    found: Dict[str, int] = {}
    glyph, in_sequence = 0, False
    for (value,) in struct.iter_unpack("<H", table[:len(table) & ~1]):
        if glyph >= count:
            break
        if value == 0xFFFF:
            glyph, in_sequence = glyph + 1, False
        elif value == 0xFFFE:
            in_sequence = True
        elif not in_sequence:
            found.setdefault(chr(value), glyph)
    return found


def load(path: Union[str, Path]) -> Font:
    """A PSF font from a file, gzipped or not (``/usr/share/consolefonts`` has many)."""
    path = Path(path)
    try:
        data = path.read_bytes()
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    except OSError as exc:
        raise LanternError(f"Could not read the font {path}: {exc.strerror or exc}") from None
    return Font(data, path.name)


_CHOSEN: Dict[Tuple[int, bool], Path] = {}  # (place in LADDER, bold): a font from display_font's folder


def use_folder(folder: Optional[Union[str, Path]]) -> List[str]:
    """Draw with the PSF fonts in ``folder`` (``.psf`` or ``.psf.gz``) wherever one is a size in
    ``LADDER`` (6x12, 8x16, 10x20, 12x24 or 16x32); Terminus draws the sizes it lacks. A file with
    "bold" in its name is a bold one. None goes back to Terminus. Returns what is used, in words."""
    _CHOSEN.clear()
    bundled.cache_clear()
    if folder is None or str(folder) == "":
        return []
    sizes = {(w, h): n for n, (w, h, _, _) in enumerate(LADDER)}
    try:
        files = sorted(p for p in Path(folder).iterdir() if p.name.endswith((".psf", ".psf.gz")) and p.is_file())
    except OSError as exc:
        raise LanternError(f"Could not read the font folder {folder}: {exc.strerror or exc}") from None
    used = []
    for path in files:
        try:
            font = load(path)
        except LanternError:
            continue
        step = sizes.get((font.width, font.height))
        bold = "bold" in path.name.lower()
        if step is not None and (step, bold) not in _CHOSEN:
            _CHOSEN[(step, bold)] = path
            used.append(f"{path.name} ({font.width}x{font.height}{', bold' if bold else ''})")
    return used


@lru_cache(maxsize=None)
def bundled(step: int, bold: bool = False) -> Font:
    """The font for a size, by its place in ``LADDER``: from display_font's folder if it has
    one, else Terminus. Bold falls back to the same folder's regular, then to Terminus."""
    step = max(0, min(step, len(LADDER) - 1))
    chosen = _CHOSEN.get((step, bold)) or (_CHOSEN.get((step, False)) if bold else None)
    _, _, regular, heavy = LADDER[step]
    terminus = load(FONT_DIR / (heavy if bold and heavy else regular))
    if chosen is None:
        return terminus
    font = load(chosen)
    font.fallback = terminus
    return font
