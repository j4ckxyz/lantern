"""``lantern display``: the conversation on a small screen.

It runs beside the service as a process of its own. On the device that is the screen's ``kiosk``
account, which cannot read the sign-in. It connects to ``lantern run`` the way the desk's touch
screen does, over the WebSocket on 127.0.0.1 with this boot's token, and draws what it hears.
From a shell it can use the service's Unix socket instead.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import math
import os
import signal
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, urlsplit

from .. import config
from ..errors import LanternError
from . import demo
from .model import Model
from .outputs import Framebuffer, Output, PngFile, framebuffers, is_main, pick
from .painter import THEMES, TEXT_SIZES, Painter

log = logging.getLogger("lantern.display")

DEFAULT_URL_FILE = "/run/lantern/start-url"
SOCKET_LIMIT = 8 * 1024 * 1024
BOOT_GRACE = 60.0  # seconds after boot that a small panel's driver has to turn up
FASTEST = 1 / 12  # at most twelve frames a second: plenty for text, and kind to an SPI bus


def screen_url(url_file: str) -> Optional[str]:
    """The screen's WebSocket address, from the start URL the service writes for this boot."""
    try:
        start = Path(url_file).read_text().strip().splitlines()[0]
    except (OSError, IndexError):
        return None
    parts = urlsplit(start)
    token = (parse_qs(parts.query).get("t") or [""])[0]
    if not token or not parts.netloc:
        return None
    return f"ws://{parts.netloc}/ws?t={quote(token)}"


class Display:
    def __init__(self, output: Output, rotate: int = 0, theme: str = "", text_size: str = "",
                 socket_path: Optional[str] = None, url_file: Optional[str] = None):
        self.output = output
        self.rotate = rotate % 360
        width, height = (output.height, output.width) if self.rotate in (90, 270) else (output.width, output.height)
        self.painter = Painter(width, height, output.fmt, theme, text_size)
        self.model = Model()
        self.socket_path = socket_path
        self.url_file = url_file
        self.wake = asyncio.Event()
        self._off = False

    # -- the service ----------------------------------------------------------------------------

    async def _messages(self) -> AsyncIterator[Dict[str, Any]]:
        url = None if self.socket_path else screen_url(self.url_file or DEFAULT_URL_FILE)
        if url:
            from websockets.asyncio.client import connect

            async with connect(url, max_size=None, open_timeout=10, ping_interval=20) as ws:
                async for raw in ws:
                    if isinstance(raw, str):  # binary frames are spoken audio: not for this screen
                        yield json.loads(raw)
            return
        path = self.socket_path or str(config.socket_path())
        reader, writer = await asyncio.open_unix_connection(path, limit=SOCKET_LIMIT)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    return
                with contextlib.suppress(ValueError):
                    yield json.loads(line)
        finally:
            writer.close()

    async def listen(self) -> None:
        """Follow the service for as long as this runs, reconnecting whenever it goes away."""
        while True:
            try:
                async for msg in self._messages():
                    if not self.model.service:
                        self.model.connected(True)
                        log.info("connected to the service")
                    if isinstance(msg, dict) and self.model.apply(msg):
                        self.wake.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # not running yet, restarting, a bad token: try again shortly
                log.debug("no service: %s", exc)
            if self.model.service:
                log.info("lost the service; trying again")
            self.model.connected(False)
            self.wake.set()
            await asyncio.sleep(2)

    # -- drawing --------------------------------------------------------------------------------

    def draw(self, now: Optional[float] = None, wall: Optional[float] = None) -> float:
        wait = self.painter.paint(self.model, now, wall)
        off = self.painter.mode == "off"
        if not off and self._off:
            self.output.sleep(False)
        self.output.show(self.painter.frame(self.rotate))
        if off and not self._off:
            self.output.sleep(True)
        self._off = off
        return wait

    async def run(self) -> None:
        listener = asyncio.ensure_future(self.listen())
        try:
            while True:
                wait = self.draw()
                self.wake.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), timeout=wait)
                await asyncio.sleep(FASTEST)  # let a burst of streamed text become one frame
        finally:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener

    async def once(self, timeout: float = 5) -> bool:
        """Draw what the service shows now, once. False when the service did not answer."""
        async def first() -> None:
            async for msg in self._messages():
                self.model.connected(True)
                self.model.apply(msg)
                return

        try:
            await asyncio.wait_for(first(), timeout)
        except Exception as exc:
            log.debug("no service: %s", exc)
            self.model.connected(False)
        self.draw()
        return self.model.service

    def blank(self) -> None:
        """Leave the panel black, so it never shows a conversation that is no longer live."""
        self.output.show(bytes(len(self.painter.frame(self.rotate))))


# -- the command ------------------------------------------------------------------------------------

def _setting(value: Optional[str], env: str, default: str = "") -> str:
    return value if value not in (None, "") else os.environ.get(env, default)


def _uptime() -> float:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return math.inf


def _panel(args: argparse.Namespace) -> Tuple[Optional[str], bool]:
    """The framebuffer to draw on, and whether it is surely the panel rather than a fallback.

    LANTERN_DISPLAY_FB can name a device (/dev/fb1) or, steadier, since the numbers can swap
    from one boot to the next, a driver (fb_ili9341, as ``--list`` shows it).
    """
    want = _setting(args.fb, "LANTERN_DISPLAY_FB")
    found = framebuffers()
    if want.startswith("/"):
        return (want if os.path.exists(want) else None), True
    if want:
        return next((fb["path"] for fb in found if fb["name"] == want), None), True
    path = pick(found)
    return path, bool(path) and not any(fb["path"] == path and is_main(fb) for fb in found)


def _choose(args: argparse.Namespace, forever: bool) -> Optional[str]:
    """The panel, waiting for it where that makes sense.

    An SPI panel's driver can arrive after this starts. Early in a boot, wait for it rather than
    settle for HDMI; and as the service, with no framebuffer at all, wait rather than fail over
    and over.
    """
    told = False
    while True:
        path, sure = _panel(args)
        if path and (sure or _uptime() >= BOOT_GRACE):
            return path
        if not path and not forever:
            return None
        if not told:
            log.warning("waiting for the panel's driver (docs/small-display.md)")
            told = True
        time.sleep(1)


def _output(args: argparse.Namespace, wait: bool = False) -> Output:
    if args.png:
        width, _, height = (args.size or "320x240").lower().partition("x")
        try:
            return PngFile(args.png, int(width), int(height))
        except ValueError:
            raise LanternError("--size takes a width and a height, like 320x240.") from None
    path = _choose(args, forever=True) if wait else _panel(args)[0]
    if not path:
        raise LanternError("No framebuffer here. Load the panel's driver (see docs/small-display.md), "
                           "or draw a picture instead: lantern display --png screen.png")
    return Framebuffer(path)


def main(args: argparse.Namespace) -> int:
    if args.list:
        found = framebuffers()
        if not found:
            print("No framebuffers. Load the panel's driver with a dtoverlay line (docs/small-display.md).")
            return 1
        chosen = pick(found)
        for fb in found:
            mark = "  <- the display draws here" if fb["path"] == chosen else ""
            print(f"{fb['path']}  {fb['name'] or '?'}  {fb['width']}x{fb['height']}  {fb['bits']}-bit{mark}")
        return 0
    if args.which:
        print(_choose(args, forever=False) or "")
        return 0

    rotate = int(_setting(None if args.rotate is None else str(args.rotate), "LANTERN_DISPLAY_ROTATE", "0") or 0)
    if rotate not in (0, 90, 180, 270):
        raise LanternError("LANTERN_DISPLAY_ROTATE takes 0, 90, 180 or 270.")
    theme = _setting(args.theme, "LANTERN_DISPLAY_THEME")
    if theme and theme not in THEMES:
        raise LanternError(f"LANTERN_DISPLAY_THEME takes {', '.join(THEMES)}.")
    text_size = _setting(args.text_size, "LANTERN_DISPLAY_TEXT_SIZE")
    if text_size and text_size not in TEXT_SIZES:
        raise LanternError(f"LANTERN_DISPLAY_TEXT_SIZE takes {', '.join(TEXT_SIZES)}.")

    output = _output(args, wait=not (args.demo or args.once))
    log.info("drawing on %s (%s, %dx%d, %s)%s", getattr(output, "path", args.png), output.name or "?",
             output.width, output.height, output.fmt.name, f", turned {rotate} degrees" if rotate else "")
    display = Display(output, rotate, theme, text_size, socket_path=args.socket,
                      url_file=os.environ.get("LANTERN_URL_FILE"))
    try:
        if args.demo:
            model, now, wall = demo.scene(args.demo)
            display.model = model
            display.draw(now, wall)
            print("\n".join(display.painter.shown))
            return 0
        if args.once:
            ok = asyncio.run(display.once())
            print("\n".join(display.painter.shown))
            return 0 if ok else 1
        asyncio.run(_forever(display))
        return 0
    finally:
        output.close()


async def _forever(display: Display) -> None:
    task = asyncio.ensure_future(display.run())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        with contextlib.suppress(Exception):
            display.blank()

