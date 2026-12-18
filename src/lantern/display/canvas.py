"""Drawing for the small display: rectangles and bitmap text into a buffer the panel understands.

Everything is drawn straight into the framebuffer's own pixel format (usually 16-bit RGB565 on an
SPI panel), one row slice at a time, so a whole 320x240 frame takes a few milliseconds of pure
Python on a Raspberry Pi 4. Each glyph is turned into ready-made pixel rows once per colour pair
and reused. Turning the picture is array slicing, not a loop over pixels.
"""

from __future__ import annotations

import math
import struct
import zlib
from array import array
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

from ..errors import LanternError
from .fonts import Font

Colour = Tuple[int, int, int]


class PixelFormat:
    """Where red, green and blue sit in one little-endian pixel: ``(offset, length)`` each."""

    def __init__(self, bits: int, red: Tuple[int, int], green: Tuple[int, int], blue: Tuple[int, int],
                 name: str = ""):
        if bits not in (16, 24, 32):
            raise LanternError(f"The small display draws 16, 24 or 32 bits a pixel, not {bits}.")
        self.bits, self.bytes = bits, bits // 8
        self.red, self.green, self.blue = red, green, blue
        self.name = name or f"{bits}-bit"
        self._packed: Dict[Colour, bytes] = {}

    def pack(self, colour: Colour) -> bytes:
        found = self._packed.get(colour)
        if found is None:
            value = 0
            for level, (offset, length) in zip(colour, (self.red, self.green, self.blue)):
                value |= (level >> (8 - length)) << offset
            found = self._packed[colour] = value.to_bytes(self.bytes, "little")
        return found

    def unpack(self, data: bytes) -> Colour:
        value = int.from_bytes(data[:self.bytes], "little")
        out = []
        for offset, length in (self.red, self.green, self.blue):
            level = (value >> offset) & ((1 << length) - 1)
            out.append(level * 255 // ((1 << length) - 1))
        return out[0], out[1], out[2]

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PixelFormat) and (self.bits, self.red, self.green, self.blue) == \
            (other.bits, other.red, other.green, other.blue)

    def __hash__(self) -> int:
        return hash((self.bits, self.red, self.green, self.blue))

    def __repr__(self) -> str:
        return f"PixelFormat({self.name})"


RGB565 = PixelFormat(16, (11, 5), (5, 6), (0, 5), "RGB565")
XRGB8888 = PixelFormat(32, (16, 8), (8, 8), (0, 8), "XRGB8888")
RGB24 = PixelFormat(24, (0, 8), (8, 8), (16, 8), "RGB")  # bytes in R, G, B order: what PNG wants


class Canvas:
    def __init__(self, width: int, height: int, fmt: PixelFormat):
        self.width, self.height, self.fmt = width, height, fmt
        self.stride = width * fmt.bytes
        self.buf = bytearray(self.stride * height)
        self._glyphs: Dict[Tuple[int, str, Colour, Colour, int], List[bytes]] = {}

    def clear(self, colour: Colour) -> None:
        self.buf[:] = self.fmt.pack(colour) * (self.width * self.height)

    def rect(self, x: int, y: int, w: int, h: int, colour: Colour) -> None:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = self.fmt.pack(colour) * (x1 - x0)
        b = self.fmt.bytes
        for yy in range(y0, y1):
            start = yy * self.stride + x0 * b
            self.buf[start:start + len(row)] = row

    def round_rect(self, x: int, y: int, w: int, h: int, r: float, colour: Colour,
                   under: Optional[Colour] = None) -> None:
        """A filled rectangle with rounded corners of radius ``r``. With ``under`` (the colour beneath),
        the pixel where each corner's edge falls is blended into it, so curves look smooth rather than
        stepped. A row at a time: two slices for each row of the corners, one rectangle between."""
        r = max(0.0, min(float(r), w / 2, h / 2))
        band = math.ceil(r)
        if band == 0 or w <= 0 or h <= 0:
            self.rect(x, y, w, h, colour)
            return
        middle = h - 2 * band
        if middle > 0:
            self.rect(x, y + band, w, middle, colour)
        for i, (full, cover) in enumerate(_corner(r)):
            rows = (y + i,) if h - 1 - i == i else (y + i, y + h - 1 - i)
            if i >= h - i:
                break
            for row in rows:
                self.rect(x + full, row, w - 2 * full, 1, colour)
                if under is not None and full > 0 and cover > 0.04:
                    edge = blend(under, colour, cover)
                    self.rect(x + full - 1, row, 1, 1, edge)
                    self.rect(x + w - full, row, 1, 1, edge)

    def disc(self, x: int, y: int, size: int, colour: Colour, under: Optional[Colour] = None) -> None:
        """A filled circle in the ``size`` x ``size`` square at ``x, y``."""
        self.round_rect(x, y, size, size, size / 2, colour, under)

    def outline(self, x: int, y: int, w: int, h: int, r: float, colour: Colour, inside: Colour,
                width: int = 1) -> None:
        """A rounded rectangle's edge only (``inside`` fills the middle): for one-colour panels."""
        self.round_rect(x, y, w, h, r, colour)
        self.round_rect(x + width, y + width, w - 2 * width, h - 2 * width, max(0.0, r - width), inside, colour)

    def icon(self, x: int, y: int, pixels: "Icon", colour: Colour, scale: int = 1) -> None:
        """A small pixel-art picture (see :mod:`icons`) in one colour; what is not lit is left alone."""
        for row, start, end in pixels.runs:
            self.rect(x + start * scale, y + row * scale, (end - start) * scale, scale, colour)

    def text(self, x: int, y: int, text: str, font: Font, fg: Colour, bg: Colour, scale: int = 1) -> int:
        """Draw ``text`` with its top-left corner at ``x, y``. Characters that would not fit whole
        are left out. Returns the x after the last one drawn."""
        b, step = self.fmt.bytes, font.width * scale
        first, last = max(0, -y), min(font.height * scale, self.height - y)
        for ch in text:
            if x + step > self.width:
                break
            if x >= 0:
                rows = self._glyph(font, ch, fg, bg, scale)
                start = (y + first) * self.stride + x * b
                for row in rows[first:last]:
                    self.buf[start:start + len(row)] = row
                    start += self.stride
            x += step
        return x

    def _glyph(self, font: Font, ch: str, fg: Colour, bg: Colour, scale: int) -> List[bytes]:
        key = (id(font), ch, fg, bg, scale)
        found = self._glyphs.get(key)
        if found is not None:
            return found
        on, off = self.fmt.pack(fg) * scale, self.fmt.pack(bg) * scale
        top = 1 << (font.width - 1)
        rows: List[bytes] = []
        for bits in font.rows(ch):
            row = b"".join(on if bits & (top >> i) else off for i in range(font.width))
            rows.extend([row] * scale)
        if len(self._glyphs) > 4096:  # a colour change for every character would grow this forever
            self._glyphs.clear()
        self._glyphs[key] = rows
        return rows

    def pixel(self, x: int, y: int) -> Colour:
        start = y * self.stride + x * self.fmt.bytes
        return self.fmt.unpack(bytes(self.buf[start:start + self.fmt.bytes]))

    def frame(self, rotate: int = 0) -> bytes:
        """The picture as the panel takes it, turned ``rotate`` degrees clockwise."""
        return turn(bytes(self.buf), self.width, self.height, self.fmt.bytes, rotate)


def turn(data: bytes, width: int, height: int, size: int, rotate: int) -> bytes:
    """Turn a picture of ``width`` x ``height`` pixels of ``size`` bytes by 0, 90, 180 or 270 degrees
    clockwise. A turned picture is ``height`` pixels wide."""
    rotate %= 360
    if rotate == 0:
        return data
    code = {2: "H", 4: "I" if array("I").itemsize == 4 else "L"}.get(size)
    if code is None:
        raise LanternError("Turning the picture needs a 16 or 32-bit framebuffer; set the turn in the "
                           "panel's driver instead.")
    pixels = array(code)
    pixels.frombytes(data)
    if rotate == 180:
        pixels.reverse()
        return pixels.tobytes()
    out = array(code)
    for row in range(width):
        if rotate == 90:  # a new row is an old column, read from the bottom up
            column = pixels[row::width]
            column.reverse()
        elif rotate == 270:  # a new row is an old column, right to left, read from the top down
            column = pixels[width - 1 - row::width]
        else:
            raise LanternError(f"The picture turns by 0, 90, 180 or 270 degrees, not {rotate}.")
        out.extend(column)
    return out.tobytes()


def png(data: bytes, width: int, height: int, fmt: PixelFormat = RGB24) -> bytes:
    """A PNG of a picture in ``fmt``, for previews and the docs. No imaging library needed."""
    if fmt != RGB24:
        size = fmt.bytes
        data = b"".join(bytes(fmt.unpack(data[i:i + size])) for i in range(0, len(data), size))
    stride = width * 3
    raw = b"".join(b"\x00" + data[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


class Icon:
    """A picture drawn with ``#`` for a lit pixel, one string a row, kept as runs of lit pixels."""

    def __init__(self, rows: Sequence[str]):
        self.width = max(len(row) for row in rows)
        self.height = len(rows)
        self.runs: List[Tuple[int, int, int]] = []
        for n, row in enumerate(rows):
            x = 0
            while x < len(row):
                if row[x] == "#":
                    end = x
                    while end < len(row) and row[end] == "#":
                        end += 1
                    self.runs.append((n, x, end))
                    x = end
                else:
                    x += 1


@lru_cache(maxsize=64)
def _corner(r: float) -> Tuple[Tuple[int, float], ...]:
    """For each row of a corner of radius ``r``, from the outside in: how many pixels in from the
    side the shape is solid, and how much of the pixel just outside that it covers."""
    out = []
    for i in range(math.ceil(r)):
        dy = r - i - 0.5
        inset = r - math.sqrt(max(0.0, r * r - dy * dy))
        full = math.ceil(inset - 1e-9)
        out.append((full, full - inset))
    return tuple(out)


def blend(a: Colour, b: Colour, amount: float) -> Colour:
    """``a`` moved ``amount`` (0 to 1) of the way to ``b``."""
    return (round(a[0] + (b[0] - a[0]) * amount), round(a[1] + (b[1] - a[1]) * amount),
            round(a[2] + (b[2] - a[2]) * amount))


def scale_for(text: str, font: Font, width: int, wanted: int) -> int:
    """The largest whole scale (1 to ``wanted``) at which ``text`` fits in ``width`` pixels."""
    for scale in range(max(1, wanted), 1, -1):
        if len(text) * font.width * scale <= width:
            return scale
    return 1
