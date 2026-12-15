"""Where the small display's frames go: a Linux framebuffer, a PNG file, or memory (for tests).

A small SPI panel such as an ILI9341 module appears as a framebuffer (``/dev/fb1``, say) once its
driver is loaded by a ``dtoverlay`` line in ``config.txt``; so do HDMI and DSI screens. The
framebuffer says its own size and pixel layout. Only the rows that changed since the last frame
are written, which matters on SPI, where a whole frame is a visible fraction of a second.
"""

from __future__ import annotations

import fcntl
import logging
import os
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..errors import LanternError
from .canvas import RGB24, PixelFormat, png

log = logging.getLogger("lantern.display")

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
FBIOBLANK = 0x4611
FB_BLANK_UNBLANK, FB_BLANK_POWERDOWN = 0, 4
_FIX = struct.Struct("@16sLIIIIHHHI")  # fb_fix_screeninfo, up to line_length; native sizes and alignment

# Framebuffers of the Pi's own display outputs (HDMI and DSI through the GPU), as opposed to a
# small panel's own driver: passed over when choosing which screen to draw on.
_MAIN_OUTPUTS = ("vc4", "bcm2708", "simple", "efi", "offb")


class Output:
    width: int
    height: int
    fmt: PixelFormat
    name = ""

    def show(self, frame: bytes) -> int:
        """Put a frame up. Returns how many rows changed."""
        raise NotImplementedError

    def sleep(self, off: bool) -> bool:
        """Switch the panel off or on, where it can be. True when it could."""
        return False

    def close(self) -> None:
        pass


class Framebuffer(Output):
    def __init__(self, path: str, size: Optional[tuple] = None, fmt: Optional[PixelFormat] = None):
        """``size`` and ``fmt`` describe a plain file standing in for a framebuffer (tests)."""
        self.path = path
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            hint = " Is your account in the video group?" if exc.errno in (1, 13) else ""
            raise LanternError(f"Can't open the framebuffer {path}: {exc.strerror or exc}.{hint}") from None
        self._last: Optional[bytes] = None
        self._asleep = False
        if size and fmt:
            self.width, self.height, self.fmt = int(size[0]), int(size[1]), fmt
            self.line, self.offset, self.name = self.width * fmt.bytes, 0, "file"
            return
        try:
            self._probe()
        except OSError as exc:
            os.close(self._fd)
            raise LanternError(f"{path} does not behave like a framebuffer ({exc.strerror or exc}).") from None
        except LanternError:
            os.close(self._fd)
            raise

    def _probe(self) -> None:
        var = bytearray(160)
        fcntl.ioctl(self._fd, FBIOGET_VSCREENINFO, var)
        v = struct.unpack_from("=40I", var)
        xres, yres, _, _, xoffset, yoffset, bits, grey = v[:8]
        fix = bytearray(128)
        fcntl.ioctl(self._fd, FBIOGET_FSCREENINFO, fix)
        fields = _FIX.unpack_from(fix)
        self.name = fields[0].split(b"\0", 1)[0].decode("ascii", "replace")
        if grey or bits not in (16, 24, 32):
            raise LanternError(f"{self.path} ({self.name}) uses {bits} bits a pixel"
                               + (" in grey" if grey else "") + "; the small display needs 16, 24 or 32.")
        self.fmt = PixelFormat(bits, (v[8], v[9]), (v[11], v[12]), (v[14], v[15]))
        self.width, self.height = xres, yres
        self.line = fields[-1] or xres * self.fmt.bytes
        self.offset = yoffset * self.line + xoffset * self.fmt.bytes

    def show(self, frame: bytes) -> int:
        row = self.width * self.fmt.bytes
        if len(frame) != row * self.height:
            raise LanternError("That frame is the wrong size for this framebuffer.")
        new, old = memoryview(frame), memoryview(self._last) if self._last is not None else None
        changed, y = 0, 0
        while y < self.height:
            if old is not None and new[y * row:(y + 1) * row] == old[y * row:(y + 1) * row]:
                y += 1
                continue
            end = y + 1
            while end < self.height and (old is None or new[end * row:(end + 1) * row] != old[end * row:(end + 1) * row]):
                end += 1
            if self.line == row:  # rows sit back to back: one write for the run
                os.pwrite(self._fd, new[y * row:end * row], self.offset + y * self.line)
            else:
                for n in range(y, end):
                    os.pwrite(self._fd, new[n * row:(n + 1) * row], self.offset + n * self.line)
            changed += end - y
            y = end
        self._last = bytes(frame)
        return changed

    def sleep(self, off: bool) -> bool:
        if off == self._asleep:
            return True
        try:
            fcntl.ioctl(self._fd, FBIOBLANK, FB_BLANK_POWERDOWN if off else FB_BLANK_UNBLANK)
        except OSError:
            return False  # many SPI drivers cannot; the frame is black anyway
        self._asleep = off
        if not off:
            self._last = None  # some panels forget what they showed: draw everything again
        return True

    def close(self) -> None:
        try:
            os.close(self._fd)
        except OSError:
            pass


class PngFile(Output):
    """A picture of the screen, replaced in one step whenever it changes (previews and the docs)."""

    def __init__(self, path: str, width: int, height: int):
        self.path = Path(path)
        self.width, self.height, self.fmt = width, height, RGB24
        self.name = "picture"
        self._last: Optional[bytes] = None

    def show(self, frame: bytes) -> int:
        if frame == self._last:
            return 0
        self._last = bytes(frame)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(png(frame, self.width, self.height))
        os.replace(tmp, self.path)
        return self.height


class Memory(Output):
    def __init__(self, width: int, height: int, fmt: PixelFormat = RGB24):
        self.width, self.height, self.fmt = width, height, fmt
        self.name = "memory"
        self.frame: Optional[bytes] = None
        self.frames = 0
        self.asleep = False

    def show(self, frame: bytes) -> int:
        changed = frame != self.frame
        self.frame = bytes(frame)
        self.frames += 1
        return self.height if changed else 0

    def sleep(self, off: bool) -> bool:
        self.asleep = off
        return True


def framebuffers(root: str = "/sys/class/graphics") -> List[Dict[str, Any]]:
    """Every framebuffer this machine has, from sysfs (readable without the video group)."""
    found = []
    for entry in sorted(Path(root).glob("fb[0-9]*"), key=lambda p: int(p.name[2:]) if p.name[2:].isdigit() else 0):
        def read(name: str) -> str:
            try:
                return (entry / name).read_text().strip()
            except OSError:
                return ""
        size = read("virtual_size").split(",")
        found.append({
            "path": f"/dev/{entry.name}", "name": read("name"),
            "width": int(size[0]) if size[0].isdigit() else 0,
            "height": int(size[1]) if len(size) > 1 and size[1].isdigit() else 0,
            "bits": int(read("bits_per_pixel") or 0),
        })
    return found


def is_main(fb: Dict[str, Any]) -> bool:
    """The Pi's own HDMI or DSI output (or a firmware one), rather than a small panel's driver."""
    return fb["name"].lower().startswith(_MAIN_OUTPUTS)


def pick(found: List[Dict[str, Any]]) -> Optional[str]:
    """The framebuffer to draw on: a small panel's own before the Pi's HDMI or DSI output."""
    for fb in found:
        if not is_main(fb):
            return fb["path"]
    return found[0]["path"] if found else None
