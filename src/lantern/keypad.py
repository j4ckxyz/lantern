"""``lantern keypad``: gives a small USB pad (three keys and a knob, a CH57x, USB 1189:8890) keys of
its own.

These pads are sold with every control sending the same letter, or a, b and c, and keep what they
are told to send. Telling them takes a few 64-byte messages to the pad's own interface: per control,
a start, the key, and an end. The layout of those messages is as worked out by the open source
ch57x-keyboard-tool (MIT). Nothing can be read back, so what a pad sent before is not known here.

The keys are F13 to F18, which never type anything on any computer, and which the screen takes a pad
to send unless ``keypad`` says otherwise.

Its lights have three modes of their own (``LIGHTS``), run by the pad and kept by it: there is no
setting a colour, or one key's light, from here. Each change is written to the pad's flash, which wears,
so it is for choosing a mode and not for signalling with.
"""

from __future__ import annotations

import ctypes
import fcntl
import os
import time
from pathlib import Path
from typing import List, Optional

from .errors import LanternError

VENDOR, PRODUCT = "1189", "8890"
INTERFACE, ENDPOINT = 1, 0x02
# The pad's number for each control, and the key it gets: left, middle, right, then the knob turned
# anticlockwise, turned clockwise and pressed. USB's number for F13 is 0x68, and they run on.
CONTROLS = ((1, 0x68), (2, 0x69), (3, 0x6A), (13, 0x6B), (15, 0x6C), (14, 0x6D))

# off; dark until a key is pressed, which lights up in a new colour each time; colours running across
# (how these pads are sold). Any other number only freezes whatever is lit.
LIGHTS = {"off": 0, "press": 1, "rainbow": 2}

_CLAIM, _RELEASE, _BULK = 0x8004550F, 0x80045510, 0xC0185502


class _Transfer(ctypes.Structure):
    """The kernel's ``struct usbdevfs_bulktransfer``."""

    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint), ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


def messages() -> List[bytes]:
    """Everything to send, in order, for the pad's first layer (the only one a pad this size has)."""
    out = []
    for control, key in CONTROLS:
        out += [bytes((3, 0xFE, 1, 1, 1)),               # begin
                bytes((3, control, 0x11, 1, 0, 0, 0)),   # one key follows
                bytes((3, control, 0x11, 1, 1, 0, key)),  # the key, with nothing held
                bytes((3, 0xAA, 0xAA))]                  # end
    return [m.ljust(64, b"\0") for m in out]


def light_messages(lights: str) -> List[bytes]:
    """What sets the pad's lights to one of ``LIGHTS``: the layer, the mode, and keep it."""
    return [m.ljust(64, b"\0") for m in (bytes((3, 0xA1, 1)), bytes((3, 0xB0, 0x18, LIGHTS[lights])),
                                         bytes((3, 0xAA, 0xA1)))]


def find(root: Path = Path("/sys/bus/usb/devices")) -> Optional[str]:
    """The pad's device file, or None when none is plugged in."""
    def read(path: Path) -> str:
        try:
            return path.read_text(encoding="ascii").strip()
        except OSError:
            return ""

    for dev in sorted(root.glob("*")):
        if read(dev / "idVendor") == VENDOR and read(dev / "idProduct") == PRODUCT:
            return f"/dev/bus/usb/{int(read(dev / 'busnum')):03d}/{int(read(dev / 'devnum')):03d}"
    return None


def program(path: str, what: List[bytes]) -> None:
    """Writes ``what`` (``messages()``, ``light_messages()``) into the pad at ``path``."""
    try:
        fd = os.open(path, os.O_RDWR)
    except PermissionError:
        raise LanternError("Changing the pad needs root: sudo lantern keypad") from None
    except OSError as exc:
        raise LanternError(f"The pad can't be opened: {exc.strerror}.") from None
    try:
        # The kernel's numbers for these carry the size of a pointer, so a 64-bit system.
        fcntl.ioctl(fd, _CLAIM, ctypes.c_uint(INTERFACE))
        try:
            for message in what:
                data = ctypes.create_string_buffer(message, 64)
                sent = fcntl.ioctl(fd, _BULK, _Transfer(ENDPOINT, 64, 1000, ctypes.addressof(data)))
                if sent != 64:
                    raise LanternError("The pad stopped listening part way. Unplug it, plug it in and try again.")
                time.sleep(0.01)
        finally:
            fcntl.ioctl(fd, _RELEASE, ctypes.c_uint(INTERFACE))
    except OSError as exc:
        raise LanternError(f"The pad did not take that: {exc.strerror}. Unplug it, plug it in and "
                           "try again.") from None
    finally:
        os.close(fd)
