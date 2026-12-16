"""Speech to text through OpenRouter, for voice messages from the desk.

The service calls OpenRouter's ``POST /api/v1/audio/transcriptions`` itself (Hermes has no
documented endpoint for it), with a key that only the service account can read. To keep the wait
after you let go short:

- silence is trimmed from both ends before anything is sent;
- one HTTPS connection is kept alive and opened (TLS and all) as soon as a recording starts, so it
  is ready when the recording ends;
- the language is given rather than detected, and the fastest providers are asked for first.

Nothing here logs the key, the request or response bodies, the audio or the words. Audio lives in
memory only, for as long as the request takes.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import logging
import os
import socket
import ssl
import threading
import time
import wave
from array import array
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .errors import LanternError

log = logging.getLogger("lantern.stt")

DEFAULT_URL = "https://openrouter.ai/api/v1"
RATE = 16_000  # samples a second: signed 16-bit little-endian mono
BYTES_PER_SECOND = RATE * 2
MAX_SECONDS = 60
TIMEOUT_S = 15.0


class SttError(LanternError):
    """A voice message could not be turned into text. The message is a sentence for the screen."""


def base_url() -> str:
    """OpenRouter's API, or a stand-in for tests (``LANTERN_OPENROUTER_URL``). Only the service's own
    environment can change it: never a setting, so no client can send the key elsewhere."""
    return os.environ.get("LANTERN_OPENROUTER_URL") or DEFAULT_URL


# -- the audio ----------------------------------------------------------------------------------

def trim_silence(pcm: bytes, rate: int = RATE, frame_ms: int = 20, pad_ms: int = 250,
                 floor: int = 500) -> bytes:
    """``pcm`` without the quiet before the first word and after the last, keeping ``pad_ms`` either
    side. Empty when there was nothing but silence. A frame counts as sound when its peak is well
    above the room's own noise (the quieter frames) and above ``floor`` (about -36 dBFS)."""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if samples.itemsize != 2 or not samples:
        return b""
    step = max(1, rate * frame_ms // 1000)
    peaks = []
    for start in range(0, len(samples), step):
        frame = samples[start:start + step]
        peaks.append(max(max(frame), -min(frame)))
    noise = sorted(peaks)[len(peaks) // 5]  # the quietest fifth: the room, not the voice
    threshold = max(floor, noise * 3)
    loud = [n for n, peak in enumerate(peaks) if peak >= threshold]
    if not loud:
        return b""
    pad = max(0, pad_ms // frame_ms)
    first = max(0, loud[0] - pad) * step
    last = min(len(samples), (loud[-1] + 1 + pad) * step)
    return samples[first:last].tobytes()


def to_wav(pcm: bytes, rate: int = RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def level(pcm: bytes) -> float:
    """How loud a stretch of audio is, 0 to 1 (its peak), for a level meter."""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if not samples:
        return 0.0
    return min(1.0, max(max(samples), -min(samples)) / 32768)


# -- OpenRouter -----------------------------------------------------------------------------------

class OpenRouter:
    """One keep-alive connection to OpenRouter, used from a worker thread."""

    def __init__(self, key_source, model: str, providers: List[str], language: str = "en",
                 url: Optional[str] = None, timeout: float = TIMEOUT_S):
        self._key_source = key_source  # a callable, so a key saved later is picked up without a restart
        self.model, self.providers, self.language = model, list(providers), language
        parts = urlsplit(url or base_url())
        self._https = parts.scheme == "https"
        self._host = parts.hostname or "openrouter.ai"
        self._port = parts.port
        self._path = parts.path.rstrip("/") + "/audio/transcriptions"
        self.timeout = timeout
        self._conn: Optional[http.client.HTTPConnection] = None
        self._lock = threading.Lock()

    def _connection(self) -> http.client.HTTPConnection:
        if self._conn is None:
            if self._https:
                self._conn = http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout,
                                                         context=ssl.create_default_context())
            else:
                self._conn = http.client.HTTPConnection(self._host, self._port, timeout=self.timeout)
        return self._conn

    def _drop(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def warm(self) -> float:
        """Open the connection now (DNS, TCP and TLS), so it is ready when the recording ends.
        Returns the seconds it took; 0 when it was open already."""
        with self._lock:
            conn = self._connection()
            if conn.sock is not None:
                return 0.0
            started = time.monotonic()
            try:
                conn.connect()
            except OSError as exc:
                self._drop()
                log.info("could not open a connection to OpenRouter yet: %s", type(exc).__name__)
                return 0.0
            return time.monotonic() - started

    def close(self) -> None:
        with self._lock:
            self._drop()

    def body(self, wav: bytes) -> bytes:
        request: Dict[str, Any] = {
            "model": self.model,
            "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"},
            "provider": {"allow_fallbacks": True, "data_collection": "deny"},
        }
        if self.language:
            request["language"] = self.language
        if self.providers:
            request["provider"]["order"] = self.providers
        return json.dumps(request, separators=(",", ":")).encode()

    def transcribe(self, wav: bytes) -> Tuple[str, Dict[str, Any]]:
        """The words in ``wav``, and a few facts for the log (never the words). Blocking: run it in a
        thread. Raises :class:`SttError` with a sentence for the screen."""
        key = self._key_source()
        if not key:
            raise SttError("Voice needs an OpenRouter key. Over SSH, run: lantern stt-key")
        body = self.body(wav)
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                   "Content-Length": str(len(body)), "User-Agent": "lantern", "Connection": "keep-alive"}
        del key
        with self._lock:
            for attempt in (1, 2):
                reused = self._conn is not None and self._conn.sock is not None
                conn = self._connection()
                started = time.monotonic()
                try:
                    conn.request("POST", self._path, body=body, headers=headers)
                    response = conn.getresponse()
                    status = response.status
                    raw = response.read(1_000_000)
                except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError) as exc:
                    self._drop()
                    if attempt == 1 and reused:  # the kept-alive connection had gone stale: once more
                        continue
                    raise SttError("Can't reach OpenRouter right now.") from exc
                except socket.timeout as exc:
                    self._drop()
                    raise SttError("Turning that into text took too long. Try again.") from exc
                except (OSError, http.client.HTTPException) as exc:
                    self._drop()
                    raise SttError("Can't reach OpenRouter right now.") from exc
                if response.getheader("connection", "").lower() == "close":
                    self._drop()
                break
        headers.clear()
        facts = {"status": status, "seconds": round(time.monotonic() - started, 3), "reused": reused,
                 "generation": response.getheader("x-generation-id", "")}
        if status != 200:
            raise SttError(_explain(status))
        try:
            data = json.loads(raw)
        except ValueError:
            raise SttError("OpenRouter's answer could not be read.") from None
        text = str(data.get("text") or "").strip() if isinstance(data, dict) else ""
        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict) and isinstance(usage.get("cost"), (int, float)):
            facts["cost"] = usage["cost"]
        return text, facts


def _explain(status: int) -> str:
    if status in (401, 403):
        return "OpenRouter refused the key. Set it again over SSH: lantern stt-key"
    if status == 402:
        return "OpenRouter says the account is out of credit."
    if status == 404:
        return "OpenRouter doesn't know that speech model. Check: lantern stt-model"
    if status == 408 or status == 504:
        return "Turning that into text took too long. Try again."
    if status == 413:
        return "That recording was too long to send."
    if status == 429:
        return "OpenRouter is busy. Try again in a moment."
    if status == 400:
        return "OpenRouter couldn't use that recording."
    return f"OpenRouter couldn't turn that into text (error {status})."
