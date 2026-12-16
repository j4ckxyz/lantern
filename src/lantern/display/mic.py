"""The microphone, for voice messages: found in ALSA, recorded with ``arecord``.

Recording starts the moment a finger touches the screen, so the first word is never clipped,
and stops as soon as it lifts. A tap shorter than a hold never leaves the display: its audio is
thrown away. Nothing is recorded otherwise. The audio is signed 16-bit little-endian mono at
16 kHz, the format the service sends on (``docs/local-api.md``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from pathlib import Path
from typing import AsyncIterator, Dict, List, Optional

log = logging.getLogger("lantern.display.mic")

RATE = 16_000
CHUNK = RATE * 2 // 10  # 100 ms of audio


class MicError(Exception):
    """The microphone could not be used. The message is a sentence for the screen."""


def cards(root: str = "/proc/asound") -> List[Dict[str, str]]:
    """Sound cards that can record: ``{"card", "id", "driver", "name", "device"}``."""
    base = Path(root)
    try:
        listing = (base / "cards").read_text()
        pcm = (base / "pcm").read_text()
    except OSError:
        return []
    capture = {}
    for line in pcm.splitlines():  # "01-00: USB Audio : USB Audio : playback 1 : capture 1"
        m = re.match(r"^(\d+)-(\d+):", line)
        if m and "capture" in line:
            capture.setdefault(int(m.group(1)), int(m.group(2)))
    found = []
    for line in listing.splitlines():  # " 1 [Device         ]: USB-Audio - USB PnP Sound Device"
        m = re.match(r"^\s*(\d+)\s+\[([^\]]+)\]:\s*(\S+)\s+-\s+(.*)$", line)
        if m and int(m.group(1)) in capture:
            number = int(m.group(1))
            found.append({"card": str(number), "id": m.group(2).strip(), "driver": m.group(3),
                          "name": m.group(4).strip(), "device": str(capture[number])})
    return found


def find(setting: str = "", root: str = "/proc/asound") -> Optional[str]:
    """The ALSA device to record from: the setting when there is one, else the first USB
    microphone (by its card's name, which stays put when cards are numbered differently)."""
    if setting:
        return setting
    found = cards(root)
    found.sort(key=lambda c: c["driver"] != "USB-Audio")
    if not found:
        return None
    card = found[0]
    return f"plughw:CARD={card['id']},DEV={card['device']}"


class Recorder:
    """One recording: ``arecord`` writing raw audio to a pipe that this reads."""

    command = "arecord"

    def __init__(self, device: str):
        self.device = device
        self._proc: Optional[asyncio.subprocess.Process] = None
        self.started = 0.0
        self.first_audio_after: Optional[float] = None  # how long arecord took to start, for the log

    async def start(self) -> None:
        self.started = time.monotonic()
        try:
            self._proc = await asyncio.create_subprocess_exec(
                self.command, "-q", "-D", self.device, "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw",
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except FileNotFoundError:
            raise MicError("Recording needs arecord: sudo apt install alsa-utils") from None

    async def chunks(self) -> AsyncIterator[bytes]:
        """The audio as it comes, about 100 ms at a time, until the recording stops."""
        assert self._proc is not None and self._proc.stdout is not None
        while True:
            try:
                data = await self._proc.stdout.read(CHUNK)
            except (OSError, ValueError):
                data = b""
            if not data:
                break
            if self.first_audio_after is None:
                self.first_audio_after = time.monotonic() - self.started
            yield data
        code = await self._proc.wait()
        if code not in (0, -15, 143) and self.first_audio_after is None:
            error = b""
            if self._proc.stderr is not None:
                with contextlib.suppress(Exception):
                    error = await asyncio.wait_for(self._proc.stderr.read(400), 1)
            log.info("arecord failed (%s): %s", code, error.decode("utf-8", "replace").strip())
            raise MicError("Can't open the microphone. Is it plugged in?")

    async def stop(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.terminate()
