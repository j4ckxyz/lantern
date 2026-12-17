"""``lantern display``: the conversation on a small screen, with its touch panel and microphone.

It runs beside the service as a process of its own. On the device that is the screen's ``kiosk``
account, which cannot read the sign-in or the OpenRouter key. It connects to ``lantern run`` the
way the desk's touch screen does, over the WebSocket on 127.0.0.1 with this boot's token, and
draws what it hears. From a shell it can use the service's Unix socket instead.

With a touch panel, a tap turns the page, the two buttons answer an approval, and a hold records
a voice message: the microphone is opened as the finger lands and closed as it lifts, and the
audio goes to the service as it is recorded (``docs/local-api.md``, "Voice messages"). Without
one, a button on the Pi's header, a mouse or a keyboard does the same (``keys.py``); with nothing
at all, the screen shows the conversation, turning long replies' pages by itself. A keyboard also
types: a message, one of Hermes's commands, or an answer to Hermes's question, sent with the same
operations as the touch screen's (``send``, ``command``, ``answer``).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import logging
import math
import os
import signal
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..errors import LanternError
from ..stt import MAX_SECONDS, BYTES_PER_SECOND, TIMEOUT_S, level
from . import demo, fonts, keys, mic, touch
from .canvas import png
from .link import DEFAULT_URL_FILE, Link, screen_url
from .model import Model
from .outputs import Framebuffer, Output, PngFile, framebuffers, is_main, pick
from .painter import ARM_S, THEMES, TEXT_SIZES, Painter, tap_allows

log = logging.getLogger("lantern.display")

__all__ = ["DEFAULT_URL_FILE", "Display", "main", "screen_url"]

BOOT_GRACE = 60.0  # seconds after boot that a small panel's driver has to turn up
FASTEST = 1 / 12  # at most twelve frames a second: plenty for text, and kind to an SPI bus
PART = BYTES_PER_SECOND  # audio goes to the service a second at a time at most (well under 64 KB)
MIC_CHECK_S = 5.0  # how often to look for a microphone that was plugged in or out
KEYS_CHECK_S = 2.0  # and for a keyboard, a mouse or a button


class Capture:
    """One voice message from the display's side: recording from touch-down, sent once held."""

    def __init__(self, device: str):
        self.recorder = mic.Recorder(device)
        self.state = "waiting"  # waiting for hold or tap; holding; released; dropped; cancelled; sent
        self.buffer = bytearray()  # recorded and not sent yet
        self.recorded = 0
        self.id = ""
        self.changed = asyncio.Event()

    def set(self, state: str) -> None:
        if self.state in ("waiting", "holding") or (state == "cancelled" and self.state != "dropped"):
            self.state = state
        self.changed.set()


class Display:
    def __init__(self, output: Output, rotate: int = 0, theme: str = "", text_size: str = "",
                 socket_path: Optional[str] = None, url_file: Optional[str] = None, mic_device: str = "",
                 keymap: str = "", font: Optional[str] = None):
        self.output = output
        # The lettering: a folder given with --font stays; otherwise the display_font setting, as it
        # changes (None until the service has said which, so nothing flickers at start).
        self.font_fixed = bool(font)
        self._font_name: Optional[str] = None
        self.rotate = rotate % 360
        width, height = (output.height, output.width) if self.rotate in (90, 270) else (output.width, output.height)
        self.width, self.height = width, height
        self.painter = Painter(width, height, output.fmt, theme, text_size)
        self.model = Model()
        self.socket_path = socket_path
        self.url_file = url_file
        self.mic_device = mic_device  # LANTERN_DISPLAY_MIC: overrides the setting
        self.link: Optional[Link] = None
        self._told_page: Optional[Tuple[int, int]] = None  # the size of a page last told to this link
        self._told_view = ""  # "lock" or "chat", last told to this link
        self.wake = asyncio.Event()
        self._off = False
        # Touch: the panel's file, its reader, and how raw readings become pixels.
        self._touch_fd: Optional[int] = None
        self._reader: Optional[touch.Reader] = None
        self._stretch: Optional[touch.Matrix] = None
        self.gestures = touch.Gestures(width, height)
        # Keys: each device's file and reader, by path, and what their presses mean.
        self.keys = keys.Keys()
        self._keyboards: Dict[str, Tuple[int, keys.Reader, str]] = {}
        self.layout = keys.layout_name(keymap)  # LANTERN_DISPLAY_KEYMAP, else the system's
        self.button: Optional[int] = None  # the key the ``button`` setting names
        self._unreadable: set = set()  # devices that could not be opened, said once
        self.capture: Optional[Capture] = None
        self._mic_checked = -math.inf
        self._tasks: List["asyncio.Future[Any]"] = []

    # -- the service ----------------------------------------------------------------------------

    async def listen(self) -> None:
        """Follow the service for as long as this runs, reconnecting whenever it goes away."""
        while True:
            try:
                async with Link(self.socket_path, self.url_file) as link:
                    self.link, self._told_page, self._told_view = link, None, ""
                    await link.send("capture.able")  # Hermes may ask to see the screen, if allowed
                    async for msg in link.events():
                        if not self.model.service:
                            self.model.connected(True)
                            log.info("connected to the service")
                        if msg.get("type") == "capture":
                            self._spawn(self._picture(link, str(msg.get("id") or "")))
                            continue
                        if self.model.apply(msg):
                            self.wake.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # not running yet, restarting, a bad token: try again shortly
                log.debug("no service: %s", exc)
            finally:
                self.link = None
            if self.model.service:
                log.info("lost the service; trying again")
            self.model.connected(False)
            if self.capture is not None:
                self.capture.set("cancelled")
            self.wake.set()
            await asyncio.sleep(2)

    def refusal(self) -> str:
        """Why Hermes may not see the screen as it is now, or "". The service has checked its own
        side (the setting, the lock screen, setup); this is what only the display knows."""
        model, mode = self.model, self.painter.mode
        if mode in ("rest", "off"):
            return "The screen is resting, so it shows nothing to Hermes."
        if mode != "chat" or model.state != "ready" or model.pairing:
            return "The desk is being set up, so it shows nothing to Hermes."
        if model.draft:
            return "Someone is typing on the desk."
        if model.voice or self.capture is not None:
            return "Someone is talking to the desk."
        return ""

    async def _picture(self, link: Link, picture_id: str) -> None:
        """Answer the service's ``capture``: a PNG of the frame on the panel, or why not."""
        self.draw()  # the screen as it is at this moment, resting or dark if it should be
        why = self.refusal()
        if why:
            await link.send("capture.done", id=picture_id, error=why)
            return
        painter = self.painter
        data = png(painter.frame(0), painter.width, painter.height, painter.canvas.fmt)
        await link.send("capture.done", id=picture_id, png=base64.b64encode(data).decode("ascii"))

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.append(task)
        task.add_done_callback(self._done)

    def _done(self, task: "asyncio.Future[Any]") -> None:
        with contextlib.suppress(ValueError):
            self._tasks.remove(task)
        if not task.cancelled() and task.exception() is not None:
            log.debug("a request to the service failed: %s", task.exception())

    # -- drawing --------------------------------------------------------------------------------

    def draw(self, now: Optional[float] = None, wall: Optional[float] = None) -> float:
        now = time.monotonic() if now is None else now
        self._look_for_mic(now)
        button = keys.button_code(self.model.settings.get("button"))
        if button != self.button:  # the setting changed: every reader learns the new key
            self.button = button
            for _, reader, _ in self._keyboards.values():
                reader.button = button
        self._follow_font()
        wait = self.painter.paint(self.model, now, wall)
        self._tell_page()
        self._tell_view()
        off = self.painter.mode == "off"
        if not off and self._off:
            self.output.sleep(False)
        self.output.show(self.painter.frame(self.rotate))
        if off and not self._off:
            self.output.sleep(True)
        self._off = off
        return wait

    def _tell_page(self) -> None:
        """Tell the service how much of a reply fits on a page here, so short answers fit it: when
        connected, and again whenever the text size changes it."""
        lay, link = self.painter.lay, self.link
        page = (lay.cols, lay.rows)
        if link is None or page == self._told_page:
            return
        self._told_page = page
        self._spawn(link.send("screen.size", cols=page[0], rows=page[1]))

    def _follow_font(self) -> None:
        """Draw with the display_font setting's folder as soon as it changes (Hermes may change it)."""
        if self.font_fixed or not self.model.service:
            return
        name = str(self.model.settings.get("display_font") or "")
        if name == self._font_name:
            return
        first, self._font_name = self._font_name is None, name
        if first and name == os.path.basename(os.environ.get("LANTERN_DISPLAY_FONT", "").rstrip("/")):
            return  # already drawing with it, from start-up
        from .. import config

        try:
            used = fonts.use_folder(config.fonts_dir(config.screen_base()) / name if name else None)
        except LanternError as exc:  # Terminus, rather than nothing
            log.warning("%s", exc)
            used = fonts.use_folder(None)
        log.info("lettering now %s: %s", name or "Terminus", ", ".join(used) if used else "Terminus")
        self.painter.fonts_changed()

    def _tell_view(self) -> None:
        """Tell the service when the screen rests on its lock screen (or is off) and when it is
        back, so Hermes's desk_status says which, and it never sees the lock screen."""
        view = "lock" if self.painter.mode in ("rest", "off") else "chat"
        if self.link is None or view == self._told_view:
            return
        self._told_view = view
        self._spawn(self.link.send("screen", view=view))

    def _look_for_mic(self, now: float) -> None:
        if now - self._mic_checked < MIC_CHECK_S:
            return
        self._mic_checked = now
        self.model.mic = self._mic() is not None

    def _mic(self) -> Optional[str]:
        return mic.find(self.mic_device or str(self.model.settings.get("mic") or ""))

    async def run(self) -> None:
        listener = asyncio.ensure_future(self.listen())
        try:
            while True:
                wait = self.draw()
                self.wake.clear()
                due = self._touch_due()
                if due is not None:
                    wait = min(wait, max(0.0, due - time.monotonic()))
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), timeout=wait)
                self._tick(time.monotonic())
                if not self.gestures.touching:
                    await asyncio.sleep(FASTEST)  # let a burst of streamed text become one frame
        finally:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener
            if self.capture is not None:
                self.capture.set("cancelled")
            for task in list(self._tasks):
                task.cancel()
            self.detach_touch()
            for path in list(self._keyboards):
                self.detach_keys(path)

    async def once(self, timeout: float = 5) -> bool:
        """Draw what the service shows now, once. False when the service did not answer."""
        async def first() -> None:
            async with Link(self.socket_path, self.url_file) as link:
                async for msg in link.events():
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

    # -- touch ----------------------------------------------------------------------------------

    def attach_touch(self, fd: int, pressure: Optional[Tuple[int, int]] = None,
                     x_range: Optional[Tuple[int, int]] = None, y_range: Optional[Tuple[int, int]] = None) -> None:
        """Read touches from ``fd`` (the panel's event device, opened non-blocking)."""
        self._touch_fd = fd
        self._reader = touch.Reader(pressure, x_range, y_range)
        self._stretch = touch.stretch(x_range or (0, 4095), y_range or (0, 4095), self.width, self.height)
        self.model.touch = True
        self._mic_checked = -math.inf
        asyncio.get_running_loop().add_reader(fd, self._readable)

    def detach_touch(self) -> None:
        fd, self._touch_fd = self._touch_fd, None
        if fd is None:
            return
        with contextlib.suppress(Exception):
            asyncio.get_running_loop().remove_reader(fd)
        with contextlib.suppress(OSError):
            os.close(fd)
        self.model.touch = False

    def _readable(self) -> None:
        assert self._touch_fd is not None and self._reader is not None
        try:
            data = os.read(self._touch_fd, 64 * touch.EVENT.size)
        except BlockingIOError:
            return
        except OSError as exc:  # unplugged, or the driver went away
            log.warning("the touch panel stopped answering: %s", exc)
            self.detach_touch()
            self.wake.set()
            return
        now = time.monotonic()
        self.feed(self._reader.feed(data, now), now)
        if self._reader.deadline() is not None:
            self.wake.set()  # the pen lifted: the touch ends in a moment, and the loop must be awake for it

    def _touch_due(self) -> Optional[float]:
        times = [t for t in (self._reader.deadline() if self._reader else None, self.gestures.deadline(),
                             self.keys.deadline()) if t is not None]
        return min(times) if times else None

    def _tick(self, now: float) -> None:
        if self._reader is not None:
            self.feed(self._reader.tick(now), now)
        self.act(self.gestures.tick(now), now)
        self.act(self.keys.tick(now), now)

    def matrix(self) -> touch.Matrix:
        saved = self.model.settings.get("touch_calibration")
        if isinstance(saved, list) and len(saved) == 6:
            return [float(v) for v in saved]
        return self._stretch or touch.stretch((0, 4095), (0, 4095), self.width, self.height)

    def feed(self, events: List[Tuple[str, int, int]], now: float) -> None:
        """Raw touches in, turned into pixels and then into what they mean."""
        if not events:
            return
        matrix = self.matrix()
        for kind, raw_x, raw_y in events:
            x, y = touch.apply(matrix, raw_x, raw_y)
            if kind == "down":  # against the frame last drawn: what the finger sees is what it touches
                self.act(self.gestures.down(x, y, now, self._screen(now)), now)
            elif kind == "move":
                self.act(self.gestures.move(x, y, now), now)
            else:
                self.act(self.gestures.up(x, y, now), now)
        voice = self.model.voice
        if voice.get("state") == "listening":  # how far a finger has slid towards cancelling
            slide = round(self.gestures.slide, 2)
            if slide != voice.get("slide", 0.0):
                voice["slide"] = slide
                self.wake.set()

    def _screen(self, now: float) -> touch.Screen:
        model, painter = self.model, self.painter
        voice = str(model.voice_now(now).get("state") or "")
        can_talk = ((model.touch or bool(model.keys)) and model.voice_available and model.state == "ready"
                    and model.turn is None and model.prompt is None and not model.pairing and self.link is not None
                    and self.capture is None and painter.mode == "chat" and self._mic() is not None)
        page, pages = painter.page
        asked = model.prompt or {}
        prompt = str(asked.get("id") or "")
        question = asked.get("kind") == "clarify"
        typing = (model.keyboard and painter.mode == "chat" and not voice and self.link is not None
                  and model.state == "ready" and (not asked or question) and model.chats is None)
        choices = len(asked.get("choices") or []) if question else 0
        listing = len(model.chats) if model.chats is not None and painter.mode == "chat" else -1
        fresh = model.going_back and not asked and model.state == "ready" and self.link is not None
        return touch.Screen(painter.mode, dict(painter.buttons), painter.armed_at, painter.buttons_armed_at,
                            voice, can_talk, painter.focus, page, pages, prompt, typing, model.draft, choices,
                            model.turn is not None, tap_allows(model), fresh, listing)

    def act(self, actions: List[touch.Action], now: float) -> None:
        for action in actions:
            name = action[0]
            if name in ("hold", "drop", "send", "cancel") and self.painter.pressed == "talk":
                self.painter.pressed = ""  # the dock's pill was lit while the hold began
            if name == "wake":
                self.model.locked = self.model.locked_off = False  # a person, so Hermes's lock is over
                self.model.activity_at = now
                self.painter.armed_at = now + ARM_S  # the touch that woke it answers nothing
            elif name == "press":
                self.painter.pressed = action[1]
            elif name == "focus":  # keys: the approval's other choice
                self.painter.focus = action[1]
                self.model.activity_at = now
            elif name == "choose":  # the one button, held on a choice: it fills as it is held
                self.painter.choosing = (action[1], now) if action[1] else None
            elif name == "answer":
                prompt = self.model.prompt
                asked = action[2] if len(action) > 2 else str((prompt or {}).get("id") or "")
                if prompt and asked != str(prompt.get("id") or ""):
                    log.info("an answer for a question no longer on screen: not sent")
                elif prompt and prompt.get("kind") == "approval" and self.link is not None:
                    log.info("approval answered on the screen: %s", action[1])
                    self._spawn(self.link.send("answer", id=prompt.get("id"), choice=action[1]))
                    self.model.activity_at = now
            elif name == "pause":
                self.painter.pause_paging()
                self.model.activity_at = now
            elif name in ("type", "erase", "clear"):
                draft = self.model.draft
                self.model.draft = (draft + action[1] if name == "type" else draft[:-1] if name == "erase" else "")
                self.model.notice = None  # typing again: whatever went wrong has been read
                self.model.activity_at = now
            elif name == "submit":
                text, self.model.draft = self.model.draft.strip(), ""
                if text:
                    self._spawn(self._submit(text))
                self.model.activity_at = now
            elif name == "pick":
                prompt = self.model.prompt or {}
                choices = prompt.get("choices") or []
                if 0 < action[1] <= len(choices):
                    choice = choices[action[1] - 1]
                    self._spawn(self._submit(str(choice.get("label") or choice.get("id") or ""),
                                             choice=str(choice.get("id") or ""), prompt=str(prompt.get("id") or "")))
                self.model.activity_at = now
            elif name == "stop" and self.link is not None:
                log.info("stopped from the keyboard")
                self._spawn(self.link.send("stop"))
                self.model.activity_at = now
            elif name == "page":
                self.painter.turn_page(int(action[1]), now)
                self.model.activity_at = now
            elif name == "record":
                device = self._mic()
                if device:
                    self.capture = Capture(device)
                    self.painter.pressed = "talk"
                    self._spawn(self._talk(self.capture))
            elif name == "hold" and self.capture is not None:
                self.capture.set("holding")
                self.model.voice = {"id": "", "state": "listening", "since": now, "level": 0.0, "levels": []}
            elif name == "send" and self.capture is not None:
                self.capture.set("released")
            elif name == "drop" and self.capture is not None:
                self.capture.set("dropped")
            elif name == "cancel":
                self._cancel()
            elif name in ("chats", "chats.move", "chats.open", "chats.close", "new", "earlier"):
                self._chats(action, now)
        if actions:
            self.wake.set()

    def _chats(self, action: touch.Action, now: float) -> None:
        """The list of chats (Ctrl+O), a new chat (Ctrl+N), and back from a fresh chat to the
        earlier one."""
        model, link, name = self.model, self.link, action[0]
        model.activity_at = now
        if name == "chats.move" and model.chats:
            model.chat_at = min(max(model.chat_at + int(action[1]), 0), len(model.chats) - 1)
        elif name == "chats.close":
            model.chats, model.chats_loading = None, False
        elif link is None:
            return
        elif name == "chats":
            model.chats, model.chats_loading, model.chat_at = [], True, 0
            self._spawn(self._load_chats())
        elif name == "chats.open" and model.chats:
            row = model.chats[min(model.chat_at, len(model.chats) - 1)]
            model.chats, model.chats_loading = None, False
            log.info("opening an earlier chat from the list")
            self._spawn(self._open(session_id=None if row.get("is_main") else str(row.get("id") or "")))
        elif name == "new":
            log.info("a new chat from the keyboard")
            self._spawn(self._open(new=True))
        elif name == "more":
            self._spawn(self._more())
        elif name == "earlier" and model.earlier:
            log.info("back to the earlier chat")
            self._spawn(self._open(session_id=str(model.earlier.get("session_id") or "")))

    async def _load_chats(self) -> None:
        model, link = self.model, self.link
        try:
            if link is None:
                raise LanternError("Not connected to Lantern.")
            found = await link.request("sessions.list", profile=model.profile, main=True, limit=20)
        except (LanternError, asyncio.TimeoutError) as exc:
            if model.chats is not None:
                model.chats, model.chats_loading = None, False
                model.notice = (str(exc) or "The chats could not be listed.", "error", time.monotonic() + 10)
            self.wake.set()
            return
        if model.chats is None:
            return  # closed while it loaded
        rows = [r for r in found.get("sessions") or [] if isinstance(r, dict) and r.get("id")]
        model.chats, model.chats_loading = rows, False
        here = [n for n, r in enumerate(rows) if r.get("id") == model.session_id]
        model.chat_at = here[0] if here else 0
        self.wake.set()

    async def _open(self, session_id: Optional[str] = None, new: bool = False) -> None:
        link = self.link
        try:
            if link is None:
                raise LanternError("Not connected to Lantern.")
            if new:
                await link.request("chat.new", main=True, timeout=60)
            else:
                await link.request("chat.open", profile=self.model.profile, timeout=60,
                                   **({"session_id": session_id} if session_id else {}))
        except (LanternError, asyncio.TimeoutError) as exc:
            self.model.notice = (str(exc) or "That chat could not be opened.", "error", time.monotonic() + 10)
            self.wake.set()

    async def _more(self) -> None:
        """Ctrl+L: ask Hermes for the full version of its newest reply (the desk asked for a short one)."""
        reply = next((m for m in reversed(self.model.messages)
                      if m.get("role") == "assistant" and m.get("id") and m.get("text")), None)
        try:
            if self.link is None:
                raise LanternError("Not connected to Lantern.")
            if reply is None:
                raise LanternError("There is no answer here to make longer yet.")
            await self.link.request("expand", message_id=str(reply["id"]), timeout=60)
        except (LanternError, asyncio.TimeoutError) as exc:
            self.model.notice = (str(exc) or "That did not reach Hermes.", "error", time.monotonic() + 10)
            self.wake.set()

    async def _submit(self, text: str, choice: str = "", prompt: str = "") -> None:
        """What was typed: an answer to Hermes's question (or one of its choices), one of Hermes's
        commands, or a message. When it fails, it goes back where it was typed, with the reason."""
        link, asked = self.link, self.model.prompt or {}
        try:
            if link is None:
                raise LanternError("Not connected to Lantern.")
            if choice or asked.get("kind") == "clarify":
                if prompt and prompt != str(asked.get("id") or ""):
                    return  # that question has gone
                fields: Dict[str, Any] = {"choice": choice} if choice else {"text": text}
                await link.request("answer", id=asked.get("id"), **fields)
            elif text.startswith("/") and len(text) > 1 and not text.startswith("//"):
                await link.request("command", text=text, timeout=60)
            else:
                await link.request("send", text=text, timeout=60)
        except (LanternError, asyncio.TimeoutError) as exc:
            if not choice and not self.model.draft:
                self.model.draft = text  # put it back, to try again
            self.model.notice = (str(exc) or "That wasn't sent.", "error", time.monotonic() + 10)
            self.wake.set()

    def _cancel(self) -> None:
        capture = self.capture
        voice_id = (capture.id if capture else "") or str(self.model.voice.get("id") or "")
        if capture is not None:
            capture.set("cancelled")
        if voice_id and self.link is not None:
            self._spawn(self.link.send("voice.cancel", id=voice_id))
        self.model.voice = {}

    # -- keys -----------------------------------------------------------------------------------

    def attach_keys(self, fd: int, kind: str, path: str = "", name: str = "") -> None:
        """Read presses from ``fd`` (a keyboard, a mouse or a button's event device, opened
        non-blocking). ``kind`` is what :func:`keys.find` called it."""
        path = path or f"fd:{fd}"
        self._keyboards[path] = (fd, keys.Reader(kind, self.layout, self.button), kind)
        asyncio.get_running_loop().add_reader(fd, self._key_readable, path)
        log.info("keys: %s (%s, %s)", path, name or "?", kind)
        self._controls()

    def detach_keys(self, path: str) -> None:
        entry = self._keyboards.pop(path, None)
        if entry is None:
            return
        with contextlib.suppress(Exception):
            asyncio.get_running_loop().remove_reader(entry[0])
        with contextlib.suppress(OSError):
            os.close(entry[0])
        self._controls()

    def _controls(self) -> None:
        kinds = [kind for _, _, kind in self._keyboards.values()]
        controls = keys.controls(kinds)
        keyboard = "keyboard" in kinds
        if keyboard != self.model.keyboard:
            self.model.keyboard = keyboard
            self.wake.set()
        if controls != self.model.keys:
            self.model.keys = controls
            self._mic_checked = -math.inf  # talking may be possible now: look for the microphone again
            self.wake.set()

    def _key_readable(self, path: str) -> None:
        fd, reader, _ = self._keyboards[path]
        try:
            data = os.read(fd, 64 * touch.EVENT.size)
        except BlockingIOError:
            return
        except OSError:  # unplugged
            data = b""
        if not data:  # unplugged (or, in the tests, the other end closed)
            log.info("keys: %s went away", path)
            self.detach_keys(path)
            return
        events = reader.feed(data)
        if not events:
            return  # a mouse moving, or keys with nothing to do here
        now = time.monotonic()
        for event in events:  # one at a time: each key typed changes what the next one means
            self.act(self.keys.feed([event], now, self._screen(now)), now)
        if self.painter.mode not in ("rest", "off"):
            self.model.activity_at = now  # (waking is the press's own action)
        self.wake.set()  # a press may have started something the loop must time

    async def watch_keys(self, setting: str = "") -> None:
        """Follow keyboards, mice and buttons as they are plugged in and out. ``setting`` is
        LANTERN_DISPLAY_KEYS: ``off`` reads none."""
        if setting == "off":
            return
        while True:
            try:
                found = {device["path"]: device for device in keys.find(button=self.button)}
            except OSError:
                found = {}
            for path, device in found.items():
                if path in self._keyboards:
                    continue
                try:
                    fd = keys.open_device(path, grab=device["kind"] == "keyboard")
                except OSError as exc:
                    if path not in self._unreadable:
                        log.warning("can't read %s (%s): %s", path, device["name"], exc)
                        self._unreadable.add(path)
                    continue
                self.attach_keys(fd, device["kind"], path, device["name"])
            for path in list(self._keyboards):
                if path.startswith("/dev/") and path not in found:
                    self.detach_keys(path)
            await asyncio.sleep(KEYS_CHECK_S)

    # -- a voice message ------------------------------------------------------------------------

    async def _talk(self, capture: Capture) -> None:
        recorder = capture.recorder
        reading: Optional["asyncio.Future[None]"] = None
        failed: Optional[mic.MicError] = None
        try:
            try:
                await recorder.start()
                reading = asyncio.ensure_future(self._read(capture))
            except mic.MicError as exc:
                failed = exc
            while capture.state == "waiting":
                await self._changed(capture, reading)
            if capture.state != "holding":
                return  # a tap or a swipe: what was recorded never leaves the display
            if failed is not None:
                raise failed
            if reading is not None and reading.done() and reading.exception() is not None:
                raise reading.exception()  # type: ignore[misc]
            link = self.link
            if link is None:
                raise LanternError("Not connected to Lantern.")
            started = time.monotonic()
            answer = await link.request("voice.start", timeout=10)
            capture.id = str(answer.get("id") or "")
            if self.model.voice.get("state") == "listening" and not self.model.voice.get("id"):
                self.model.voice["id"] = capture.id
            log.info("voice: microphone open %.0f ms after the touch, the service ready %.0f ms after the hold",
                     (recorder.first_audio_after or 0) * 1000, (time.monotonic() - started) * 1000)
            while capture.state == "holding" and not (reading is None or reading.done()):
                await self._flush(capture, link)
                await self._changed(capture, reading)
            if capture.state == "cancelled":
                await link.send("voice.cancel", id=capture.id)
                return
            await recorder.stop()
            if reading is not None:
                await reading  # the last of the audio, or the microphone's failure
            await self._flush(capture, link)
            if capture.state == "cancelled":
                await link.send("voice.cancel", id=capture.id)
                return
            capture.state = "sent"
            ended = time.monotonic()
            self.model.voice = {"id": capture.id, "state": "transcribing", "since": ended, "level": 0.0}
            self.wake.set()
            await link.request("voice.end", id=capture.id, timeout=TIMEOUT_S + 15)
            log.info("voice: sent as a message %.2f s after letting go", time.monotonic() - ended)
        except asyncio.CancelledError:
            raise
        except mic.MicError as exc:
            self._voice_error(capture, str(exc))
        except asyncio.TimeoutError:
            self._voice_error(capture, "Lantern didn't answer in time. Try again.")
        except LanternError as exc:
            if capture.state != "cancelled" and str(exc) != "Cancelled.":
                self._voice_error(capture, str(exc))
        except Exception as exc:  # the connection closed under it (websockets has its own errors)
            log.info("voice: %s", type(exc).__name__)
            if capture.state != "cancelled":
                self._voice_error(capture, "Lost the connection to Lantern. Try again.")
        finally:
            await recorder.stop()
            if reading is not None and not reading.done():
                reading.cancel()
            capture.buffer.clear()
            if self.capture is capture:
                self.capture = None
            self.wake.set()

    async def _read(self, capture: Capture) -> None:
        limit = MAX_SECONDS * BYTES_PER_SECOND - BYTES_PER_SECOND // 2
        async for chunk in capture.recorder.chunks():
            if capture.state in ("dropped", "cancelled"):
                continue
            capture.buffer += chunk
            capture.recorded += len(chunk)
            voice = self.model.voice
            if voice.get("state") == "listening":
                voice["level"] = level(chunk)
                levels = voice.setdefault("levels", [])  # the sound so far, for the screen's waveform
                levels.append(voice["level"])
                del levels[:-48]
                self.wake.set()
            if capture.recorded >= limit:  # a minute is the most: send what there is
                capture.set("released")
                await capture.recorder.stop()
            capture.changed.set()

    @staticmethod
    async def _changed(capture: Capture, reading: Optional["asyncio.Future[None]"]) -> None:
        waiter = asyncio.ensure_future(capture.changed.wait())
        waits = {waiter} | ({reading} if reading is not None and not reading.done() else set())
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiter.cancel()
        capture.changed.clear()

    @staticmethod
    async def _flush(capture: Capture, link: Link) -> None:
        while capture.buffer and capture.state != "cancelled":
            part = bytes(capture.buffer[:PART])
            del capture.buffer[:PART]
            await link.send("voice.audio", id=capture.id, pcm=base64.b64encode(part).decode("ascii"))

    def _voice_error(self, capture: Capture, text: str) -> None:
        now = time.monotonic()
        self.model.voice = {"id": capture.id, "state": "error", "since": now, "error": text, "until": now + 8}
        self.wake.set()

    # -- calibration ----------------------------------------------------------------------------

    async def calibrate(self, fd: int, pressure: Optional[Tuple[int, int]], check_s: float = 15.0,
                        ranges: Tuple[Optional[Tuple[int, int]], Optional[Tuple[int, int]]] = (None, None)) -> touch.Matrix:
        """Three targets to press; then the taps land as marks, to check. Returns the matrix."""
        reader = touch.Reader(pressure, *ranges)
        touches: "asyncio.Queue[Tuple[str, int, int]]" = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def readable() -> None:
            try:
                data = os.read(fd, 64 * touch.EVENT.size)
            except BlockingIOError:
                return
            except OSError:  # unplugged, or the driver went away: stop, rather than wait forever
                loop.remove_reader(fd)
                touches.put_nowait(("gone", 0, 0))
                return
            for item in reader.feed(data, time.monotonic()):
                touches.put_nowait(item)

        async def next_touch() -> List[Tuple[int, int]]:
            samples: List[Tuple[int, int]] = []
            while True:
                try:
                    kind, x, y = await asyncio.wait_for(touches.get(), timeout=0.02)
                except asyncio.TimeoutError:
                    for item in reader.tick(time.monotonic()):
                        touches.put_nowait(item)
                    continue
                if kind == "gone":
                    raise LanternError("The touch panel stopped answering. Check its wiring and the ads7846 line.")
                if kind in ("down", "move"):
                    samples.append((x, y))
                elif samples:
                    return samples

        def show(target: Optional[Tuple[int, int]], title: str, hint: str,
                 marks: Optional[List[Tuple[int, int]]] = None, progress: Optional[Tuple[int, int]] = None) -> None:
            self.painter.calibration(target, title, hint, marks, progress)
            self.output.show(self.painter.frame(self.rotate))

        loop.add_reader(fd, readable)
        try:
            points = touch.targets(self.width, self.height)
            hint = "Press its centre and hold."
            while True:
                raws = []
                for n, point in enumerate(points):
                    show(point, f"Tap the target: {n + 1} of 3", hint, progress=(n, 3))
                    samples = await next_touch()
                    raws.append((statistics.median(x for x, _ in samples), statistics.median(y for _, y in samples)))
                matrix = touch.solve(points, raws)
                if matrix is not None:
                    break
                hint = "Those taps were too close together. Once more."
            marks: List[Tuple[int, int]] = []
            ends = time.monotonic() + check_s
            while time.monotonic() < ends:
                left = math.ceil(ends - time.monotonic())
                show(None, "Tap anywhere to check", f"Each tap leaves a mark. Done in {left} s.", marks, (3, 3))
                with contextlib.suppress(asyncio.TimeoutError):
                    samples = await asyncio.wait_for(next_touch(), timeout=min(1.0, max(0.05, ends - time.monotonic())))
                    x, y = touch.apply(matrix, samples[-1][0], samples[-1][1])
                    marks.append((int(x), int(y)))
            return matrix
        finally:
            with contextlib.suppress(Exception):
                loop.remove_reader(fd)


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


def touch_device(setting: str = "") -> Optional[Dict[str, str]]:
    """The touch panel: LANTERN_DISPLAY_TOUCH names a device (/dev/input/event0), a device's name
    (ADS7846 Touchscreen), or ``off``; empty finds it by itself."""
    setting = setting or os.environ.get("LANTERN_DISPLAY_TOUCH", "")
    if setting == "off":
        return None
    if setting.startswith("/"):
        return {"path": setting, "name": setting} if os.path.exists(setting) else None
    found = touch.find()
    if setting and found and found["name"] != setting:
        return None
    return found


def _open_touch(found: Dict[str, str]) -> Tuple[int, Optional[Tuple[int, int]], Optional[Tuple[int, int]],
                                                Optional[Tuple[int, int]]]:
    fd = touch.open_device(found["path"])
    return (fd, touch.absinfo(fd, touch.ABS_PRESSURE), touch.absinfo(fd, touch.ABS_X),
            touch.absinfo(fd, touch.ABS_Y))


def main(args: argparse.Namespace) -> int:
    from .. import config

    config.apply_display_settings()  # settings.toml's display_* win over /etc/default/lantern-display
    if args.list:
        found = framebuffers()
        if not found:
            print("No framebuffers. Load the panel's driver with a dtoverlay line (docs/small-display.md).")
            return 1
        chosen = pick(found)
        for fb in found:
            mark = "  <- the display draws here" if fb["path"] == chosen else ""
            print(f"{fb['path']}  {fb['name'] or '?'}  {fb['width']}x{fb['height']}  {fb['bits']}-bit{mark}")
        panel = touch_device()
        print(f"touch: {panel['path']}  {panel['name']}" if panel else "touch: none found")
        pressable = [] if os.environ.get("LANTERN_DISPLAY_KEYS") == "off" else keys.find()
        for device in pressable:
            print(f"keys: {device['path']}  {device['name']}  ({device['kind']})")
        if not pressable:
            print("keys: none found (a keyboard, a mouse or a button on the header)")
        print(f"typing: {keys.layout_name(os.environ.get('LANTERN_DISPLAY_KEYMAP', ''))} layout")
        device = mic.find(os.environ.get("LANTERN_DISPLAY_MIC", ""))
        print(f"microphone: {device}" if device else "microphone: none found")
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
    accent = getattr(args, "accent", None) or ""
    if accent:
        from ..config import check_setting

        try:
            accent = check_setting("accent", accent)
        except ValueError as exc:
            raise LanternError(str(exc)) from None
    folder = _setting(getattr(args, "font", None), "LANTERN_DISPLAY_FONT")
    if folder:
        try:
            used = fonts.use_folder(folder)
        except LanternError as exc:  # the panel still lights, in Terminus
            log.warning("%s", exc)
            used = []
        log.info("lettering from %s: %s", folder, ", ".join(used) if used else "none of its sizes fit, so Terminus")

    if getattr(args, "calibrate", False):
        return _calibrate(args, rotate)
    output = _output(args, wait=not (args.demo or args.once))
    log.info("drawing on %s (%s, %dx%d, %s)%s", getattr(output, "path", args.png), output.name or "?",
             output.width, output.height, output.fmt.name, f", turned {rotate} degrees" if rotate else "")
    display = Display(output, rotate, theme, text_size, socket_path=args.socket,
                      url_file=os.environ.get("LANTERN_URL_FILE"), mic_device=os.environ.get("LANTERN_DISPLAY_MIC", ""),
                      keymap=os.environ.get("LANTERN_DISPLAY_KEYMAP", ""), font=getattr(args, "font", None))
    display.painter.accent_override = accent
    try:
        if args.demo:
            display.model = demo.draw(args.demo, display.painter)
            display.output.show(display.painter.frame(display.rotate))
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
    live = isinstance(display.output, Framebuffer)
    found = touch_device() if live or os.environ.get("LANTERN_DISPLAY_TOUCH") else None
    if found:
        try:
            fd, pressure, x_range, y_range = _open_touch(found)
        except OSError as exc:
            log.warning("can't read the touch panel %s: %s", found["path"], exc)
        else:
            display.attach_touch(fd, pressure, x_range, y_range)
            log.info("touch: %s (%s)", found["path"], found["name"])
    watching = None
    if live or os.environ.get("LANTERN_DISPLAY_KEYS"):
        watching = asyncio.ensure_future(display.watch_keys(os.environ.get("LANTERN_DISPLAY_KEYS", "")))
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        if watching is not None:
            watching.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watching
        with contextlib.suppress(Exception):
            display.blank()


def _calibrate(args: argparse.Namespace, rotate: int) -> int:
    found = touch_device()
    if not found:
        raise LanternError("No touch panel found. Is the ads7846 line in /boot/firmware/config.txt? "
                           "(docs/small-display.md)")
    output = _output(args, wait=False)
    display = Display(output, rotate, socket_path=args.socket, url_file=os.environ.get("LANTERN_URL_FILE"))

    async def run() -> touch.Matrix:
        fd, pressure, x_range, y_range = _open_touch(found)
        try:
            matrix = await display.calibrate(fd, pressure, ranges=(x_range, y_range))
        finally:
            os.close(fd)
        rounded = [round(v, 6) for v in matrix]
        try:
            async with Link(args.socket, os.environ.get("LANTERN_URL_FILE")) as link:
                await link.call("settings.set", changes={"touch_calibration": rounded})
        except (OSError, LanternError, asyncio.TimeoutError) as exc:
            print(f"Calibrated, but not saved ({exc or 'Lantern did not answer'}). Is the service running?")
            print(f"touch_calibration: {rounded}")
            raise LanternError("not saved") from None
        return rounded

    try:
        matrix = asyncio.run(run())
    except KeyboardInterrupt:
        return 130
    finally:
        with contextlib.suppress(Exception):
            display.blank()
        output.close()
    print(f"Saved. touch_calibration: {matrix}")
    return 0
