"""``lantern talk``: a voice message from a shell, to try the microphone and OpenRouter over SSH.

It records from the desk's microphone until Enter (or for ``--seconds``), or sends a WAV file,
through the same operations as the desk's screen (``docs/local-api.md``, "Voice messages"), then
prints what was heard, how long each step took, and Hermes's answer. The OpenRouter key never
passes through here: only the service can read it.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import os
import select
import sys
import time
import wave
from typing import Any, Dict, Optional

from .errors import LanternError
from .stt import BYTES_PER_SECOND, MAX_SECONDS, RATE, TIMEOUT_S
from . import config, mic
from .link import Link

PART = BYTES_PER_SECOND // 10  # 100 ms a message, as the screen sends it


def read_wav(path: str) -> bytes:
    """The samples of a 16 kHz mono 16-bit WAV file."""
    try:
        with wave.open(path, "rb") as f:
            if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
                raise LanternError("The file must be 16 kHz mono 16-bit WAV. To convert one: "
                                   "sox in.wav -r 16000 -c 1 -b 16 out.wav")
            return f.readframes(f.getnframes())
    except (OSError, wave.Error, EOFError) as exc:
        raise LanternError(f"Can't read {path}: {exc}") from None


def mic_setting() -> str:
    """The desk's mic setting, from the desk's own settings.toml whichever account runs this."""
    values, _ = config.read_settings_file(config.settings_path(config.screen_base()))
    return str(values.get("mic") or "")


def say(text: str = "") -> None:
    print(text, flush=True)


async def talk(args: argparse.Namespace) -> int:
    pcm = read_wav(args.file) if args.file else None
    device = None
    if pcm is None:
        device = mic.find(args.mic or mic_setting())
        if not device:
            raise LanternError("No microphone found. Plug in a USB microphone, or name one with --mic "
                               "(arecord -l lists them).")
    events: "asyncio.Queue[Dict[str, Any]]" = asyncio.Queue()
    async with Link(args.socket, os.environ.get("LANTERN_URL_FILE")) as link:
        async def pump() -> None:
            async for msg in link.events():
                events.put_nowait(msg)

        reading = asyncio.ensure_future(pump())
        try:
            hello = await _next(events, "hello", 10)
            if hello.get("state") != "ready":
                raise LanternError(f"Not connected to Hermes ({hello.get('state')}).")
            voice = hello.get("voice") or {}
            if not voice.get("available"):
                raise LanternError(str(voice.get("error") or "Voice isn't available."))
            if pcm is not None:
                voice_id = str((await link.request("voice.start", timeout=10))["id"])
                for at in range(0, len(pcm), PART):
                    await link.send("voice.audio", id=voice_id, pcm=base64.b64encode(pcm[at:at + PART]).decode())
                say(f"Sent {len(pcm) / BYTES_PER_SECOND:.1f} s from {args.file}.")
            else:
                assert device is not None
                voice_id = await _record(link, device, args.seconds)
            ended = time.monotonic()
            try:
                answer = await link.request("voice.end", id=voice_id, timeout=TIMEOUT_S + 15)
            except asyncio.CancelledError:
                raise
            except BaseException:
                with contextlib.suppress(Exception):
                    await link.send("voice.cancel", id=voice_id)
                raise
            heard = time.monotonic()
            say(f"You said: {answer.get('text')}")
            say(f"  transcript {heard - ended:.2f} s after the recording ended")
            reply, first = "", None
            while True:
                msg = await _next(events, None, args.timeout)
                kind = msg.get("type")
                if kind == "turn.delta" and first is None:
                    first = time.monotonic()
                    say(f"  Hermes's first words {first - heard:.2f} s after that")
                elif kind == "message" and (msg.get("message") or {}).get("role") == "assistant" \
                        and not (msg.get("message") or {}).get("interim"):
                    reply = str((msg.get("message") or {}).get("text") or "")
                elif kind == "turn.end":
                    if msg.get("outcome") == "failure" and not reply:
                        raise LanternError(str(msg.get("error") or "Hermes could not answer."))
                    break
            say()
            say(reply)
            return 0
        finally:
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reading


async def _next(events: "asyncio.Queue[Dict[str, Any]]", kind: Optional[str], timeout: float) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        try:
            msg = await asyncio.wait_for(events.get(), max(0.01, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            raise LanternError("Lantern didn't answer in time.") from None
        if kind is None or msg.get("type") == kind:
            return msg


async def _record(link: Link, device: str, seconds: Optional[float]) -> str:
    """Record and stream until Enter, ``seconds`` or a minute. Returns the voice message's id."""
    recorder = mic.Recorder(device)
    await recorder.start()  # first, so the first word is not lost while the service answers
    try:
        voice_id = str((await link.request("voice.start", timeout=10))["id"])
    except BaseException:
        await recorder.stop()
        raise
    say(f"Recording from {device}. " + (f"Stopping after {seconds:g} s." if seconds else "Press Enter to send."))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    watching = False
    if seconds:
        loop.call_later(seconds, stop.set)
    elif sys.stdin.isatty():
        loop.add_reader(sys.stdin.fileno(), stop.set)
        watching = True
    else:
        loop.call_later(5, stop.set)

    async def stream() -> None:
        sent, limit = 0, MAX_SECONDS * BYTES_PER_SECOND - BYTES_PER_SECOND // 2
        async for chunk in recorder.chunks():
            await link.send("voice.audio", id=voice_id, pcm=base64.b64encode(chunk).decode())
            sent += len(chunk)
            if sent >= limit:
                stop.set()

    streaming = asyncio.ensure_future(stream())
    try:
        waiting = asyncio.ensure_future(stop.wait())
        await asyncio.wait({waiting, streaming}, return_when=asyncio.FIRST_COMPLETED)
        waiting.cancel()
        await recorder.stop()
        await streaming
        if recorder.first_audio_after is not None:
            say(f"  the microphone took {recorder.first_audio_after * 1000:.0f} ms to start")
    except BaseException:
        streaming.cancel()
        with contextlib.suppress(Exception):
            await link.send("voice.cancel", id=voice_id)
        raise
    finally:
        await recorder.stop()
        if watching:
            loop.remove_reader(sys.stdin.fileno())
            if select.select([sys.stdin], [], [], 0)[0]:
                sys.stdin.readline()  # the Enter that stopped it
    return voice_id


def main(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(talk(args))
    except mic.MicError as exc:
        raise LanternError(str(exc)) from None
