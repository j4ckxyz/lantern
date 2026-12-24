"""``lantern run``: the service between the desk's screen and Hermes.

It holds the one connection to Hermes and the credentials, and serves the protocol in
``docs/local-api.md`` twice: to the screen over a WebSocket on 127.0.0.1 (``bridge.py``) and to
the ``lantern`` command over a Unix socket. It reconnects by itself, with a growing, jittered
delay that the screen can show as a countdown.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import os
import random
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlsplit

from . import __version__, config
from . import address
from . import jellyfin
from . import mcp
from . import media as media_mod
from . import scenes as scenes_mod
from . import theme as theme_mod
from . import voices
from .auth import Auth
from .bridge import Bridge
from .conversation import Conversation
from .pairing import PORT as PAIR_PORT, Pairing
from .deskhost import DeskHost
from .dashboard import SpeechFallback, Hermes
from .errors import LanternError, NeedsSignIn, NotReady
from .links import Blocked, Fetcher
from .music import Music
from .reading import Reading
from .stt import BYTES_PER_SECOND, MAX_SECONDS, OpenRouter, SttError, to_wav, trim_silence

log = logging.getLogger("lantern.service")

SETUP, SIGNIN, CONNECTING, OFFLINE, READY = "setup", "signin", "connecting", "offline", "ready"
SOCKET_LIMIT = 4 * 1024 * 1024
NO_VOICE_KEY = "Voice needs an OpenRouter key. Over SSH, run: lantern stt-key"
# Hermes looking at the screen (look_at_screen): at most one picture this often, the screen's
# answer waited for this long, and no bigger than this.
CAPTURE_EVERY_S = 10.0
# How Hermes shows a picture on the desk: told in desk_status, so "show me" needs no other tool.
PICTURES_HELP = ("To show a picture on the desk, put it in your reply: MEDIA:/absolute/path.png for a file on your "
                 "machine (an image tool's output), or ![what it shows](https://...) for one on the web. "
                 "![...](/absolute/path.png) and a picture's https address on a line of its own work too. The desk "
                 "scales it to fit the chat with its shape kept, never taller than most of the screen; the owner "
                 "can open it whole. PNG, JPEG, GIF (first frame) and WebP; not SVG.")
CAPTURE_WAIT_S = 5.0
CAPTURE_MAX = 2 * 1024 * 1024
PREVIEW_WAIT_S = 12.0  # a program gets a moment to run up to the times asked for
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class _Client:
    """One screen (WebSocket) or one command (Unix socket)."""

    def __init__(self, kind: str, send_text, send_bytes=None, close=None):
        self.kind = kind
        self._send_text, self._send_bytes, self._close = send_text, send_bytes, close
        self.queue: "asyncio.Queue[Any]" = asyncio.Queue(maxsize=2000)
        self.captures = False  # it said capture.able: it can draw what it shows as a picture
        self.scenes = False  # it said scene.able: it draws scenes, and previews of them
        self.widgets: Optional[Dict[str, Any]] = None  # it said widgets.shown: the types it draws, and those on show
        self.page: Optional[Tuple[int, int]] = None  # it said screen.size: the columns and lines of a reply it shows
        self.speaks = True  # it plays speech.*; one that says screen.size says whether it does

    def send(self, msg: Dict[str, Any]) -> None:
        self._put(json.dumps(msg, separators=(",", ":"), ensure_ascii=False))

    def send_binary(self, data: bytes) -> None:
        if self._send_bytes is not None:
            self._put(data)

    def _put(self, item: Any) -> None:
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:  # a client that stopped reading is dropped, never waited for
            log.warning("a %s client stopped reading; disconnecting it", self.kind)
            if self._close is not None:
                asyncio.ensure_future(self._close())

    async def pump(self) -> None:
        try:
            while True:
                item = await self.queue.get()
                if isinstance(item, bytes):
                    await self._send_bytes(item)
                else:
                    await self._send_text(item)
        except asyncio.CancelledError:
            raise
        except Exception:  # the client went away; _serve notices and cleans up
            return


class _Voice:
    """One voice message being recorded or turned into text. The audio stays in memory only."""

    def __init__(self, client: Optional[_Client], interrupt: bool = False, answer: str = "", part: str = ""):
        self.interrupt = interrupt  # it was begun over a reply being read out
        self.answer = answer  # the question from Hermes it answers, else it is a message
        self.part = part  # which of that prompt's questions, as one prompt can ask several in turn
        self.id = f"v{uuid.uuid4().hex[:10]}"
        self.client = client
        self.pcm = bytearray()
        self.ending = False
        self.cancelled = False
        self.task: Optional["asyncio.Future[Any]"] = None

    def forget(self) -> None:
        self.pcm = bytearray()


RESTART_S = 600.0  # how long after losing Hermes the desk keeps trying every few seconds
SETTINGS_POLL_S = 2.0  # how often settings.toml is looked at for changes
QUIET_CHECK_S = 30.0  # how often the open chat is looked at for a quiet spell (new_chat_after_s)
AFTER_REPLY_MAX_S = 600.0  # a chat Hermes asked for waits this long at most for its reply to finish
# What someone does with the open chat: each starts its quiet spell again (as do commands, and a
# voice message by the message it sends).
USES = frozenset({"send", "react", "expand", "history.more", "speak", "answer", "chat.open", "chat.new",
                  "chat.compact"})


# How long a message spoken over a reply waits for Hermes to stop writing that reply. Longer than
# conversation.STOPPING_S, after which the desk stops waiting for it.
STOP_WAIT_S = 8.0
_STOPS = frozenset({"stop", "stop it", "stop that", "stop talking", "ok stop", "okay stop", "please stop", "stop please",
                    "be quiet", "quiet", "shush", "shut up", "enough", "thats enough", "cancel", "never mind",
                    "nevermind"})


def _only_stop(text: str) -> bool:
    """Whether what was said over a reply only asks for quiet."""
    return re.sub(r"[^a-z ]", "", text.lower()).strip() in _STOPS


def _span(seconds: float) -> str:
    """``seconds`` for a log line: ``4 h 10 min``."""
    minutes = int(seconds // 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _stamp(path: Path) -> Optional[Tuple[int, int, int]]:
    """Enough to tell that a file changed (or was replaced) without reading it."""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


class Service:
    def __init__(self, home: Optional[Path] = None, port: int = 8765, dev: bool = False, token: str = ""):
        from . import net

        net.install()  # a Tailscale name resolves even where MagicDNS is turned off
        self.home = Path(home) if home else config.home()
        self.cfg = config.load(self.home)
        self.settings = config.load_settings(self.home)
        self.clients: Set[_Client] = set()
        self.state = SETUP if not self.cfg.get("url") else CONNECTING
        self.error, self.detail = "", ""
        self.retry_at = 0.0
        self._opened = False  # this connection reached Hermes
        self._worked = ""  # the address of a Hermes this desk has talked to since it started
        self.conversation = Conversation(self.home, self.broadcast)
        self.conversation.on_writing = self._read_along
        self.fetcher = Fetcher()
        self.bridge = Bridge(self, port=port, dev=dev, token=token)
        self.dev = dev
        self.auth: Optional[Auth] = None
        self.hermes: Optional[Hermes] = None
        self.last_alive = 0.0
        self._wake = asyncio.Event()
        self._stopping = False
        self._unix = None
        self._reading: Optional[Reading] = None  # the reply being read aloud, or the last one that was
        self._speaking: Set["asyncio.Future[Any]"] = set()
        self.pairing: Optional[Pairing] = None
        self.stt = OpenRouter(lambda: config.read_key(self.home), self.cfg["stt_model"], self.cfg["stt_providers"],
                              self.cfg["stt_language"])
        self._voice: Optional[_Voice] = None
        self._voice_sent_at = 0.0  # when a transcript went to Hermes, to time its first words
        self._voice_available = False  # as the last hello said
        self.desk = DeskHost(self.home, self.broadcast)
        self.desk.screen_picture = self.picture_for_hermes
        self.desk.control, self.desk.details = self.desk_control, self.desk_details
        self.desk.screen_widgets = lambda: next((c.widgets for c in self.clients if c.widgets), None)
        self.desk.scene_picture, self.desk.fetch_picture = self.scene_preview, self._fetch_picture
        self.desk.host_picture = self._host_picture
        self.desk.settings_now, self.desk.settings_back = self._hermes_file, self._hermes_write
        self.music = Music(self.home, self.broadcast, self._music_wanted, self._music_followed, self._cover,
                           lambda: self.desk._setting("restyle_covers") is True)
        self.desk.files.playing = lambda: self.music.track is not None
        self._hermes_tasks: Set["asyncio.Future[Any]"] = set()  # chats Hermes asked for, waiting on its reply
        self._captures: Dict[str, Tuple[_Client, "asyncio.Future[Dict[str, Any]]"]] = {}
        self._captured_at = -1e9  # when Hermes last asked to see the screen (monotonic)
        self.reactions_seen: Optional[bool] = None  # Hermes's display.message_reactions, once known
        self._settings_seen: Optional[Tuple[int, int, int]] = None  # settings.toml as last read
        self._look_seen: Optional[Tuple[str, Any]] = None  # the look's name and its file, as last read
        self._settings_task: Optional[asyncio.Task] = None
        self._quiet_task: Optional[asyncio.Task] = None
        self._setup_auth()

    def _setup_auth(self) -> None:
        url = self.cfg.get("url") or ""
        self.auth = Auth(url, self.home / "credentials.json") if url else None

    # -- lifecycle --------------------------------------------------------------------------

    async def run(self) -> None:
        await self.start()
        try:
            await self._connect_forever()
        finally:
            await self.stop()

    async def start(self) -> None:
        await self.bridge.start()
        path = config.socket_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if await _socket_alive(path):
                raise LanternError(f"lantern is already running here ({path}).")
            path.unlink()
        self._unix = await asyncio.start_unix_server(self._serve_unix, path=str(path), limit=SOCKET_LIMIT)
        os.chmod(path, 0o600)
        log.info("local socket at %s", path)
        try:
            settings_file = config.ensure_settings_file(self.home)
            for note in config.migrate_settings_file(self.home):  # a file from an older layout
                log.info("%s (the old file is kept beside it)", note)
            self._settings_seen = _stamp(settings_file)
            self.settings = config.load_settings(self.home)  # what was carried over, the first time
        except (OSError, ValueError) as exc:
            log.warning("can't make %s: %s", config.settings_path(self.home), exc)
        self._refresh_look(self._look_name())
        self._settings_task = asyncio.ensure_future(self._watch_settings())
        self._quiet_task = asyncio.ensure_future(self._watch_quiet())
        self.music.start()
        if self.settings.get("hermes_tools"):
            await self.desk.start()

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        for task in (self._settings_task, self._quiet_task, *self._hermes_tasks):
            if task is not None:
                task.cancel()
        if self.pairing is not None:
            await self.pairing.stop()
        self.music.stop()
        await self.desk.stop()
        if self.hermes is not None:
            await self.hermes.gateway.close()
        await self.bridge.stop()
        if self._voice is not None:
            self._voice_cancel(self._voice.id)
        self.stt.close()
        if self._unix is not None:
            self._unix.close()
            self._unix = None
        with contextlib.suppress(OSError):
            config.socket_path(self.home).unlink()

    async def _connect_forever(self) -> None:
        delay = 1.0
        lost_at = -1e9  # when a connection that had worked was lost
        while not self._stopping:
            if not self.cfg.get("url") or self.auth is None:
                await self._set_state(SETUP)
                await self._sleep(None)
                continue
            self.hermes = Hermes(self.auth.base, self.auth, self.conversation.on_event, self.conversation.on_request)
            await self._set_state(CONNECTING)
            self._attempt = asyncio.ensure_future(self.hermes.gateway.run(self._on_open))
            try:
                await self._attempt
                error, detail = "The connection to Hermes closed.", ""
            except NeedsSignIn as exc:
                self.conversation.connection_lost()
                await self._set_state(SIGNIN, error=str(exc))
                await self._sleep(None)
                delay = 1.0
                continue
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if self._stopping or (task is not None and task.cancelling()):
                    raise
                # Only this attempt was cancelled: a new address or a sign-in. Start again at once.
                self.conversation.connection_lost()
                delay = 1.0
                continue
            except Exception as exc:  # anything at all: say so, wait, try again
                error, detail = _explain(exc)
                if isinstance(exc, NotReady) and self._worked == self.auth.base:
                    error = "Hermes is restarting. Reconnecting."
                log.info("connection to Hermes ended: %s (%s)", error, detail)
            self.conversation.connection_lost()
            if self._stopping:
                break
            if self._opened:
                self._opened, delay, lost_at = False, 1.0, time.monotonic()  # it had been working
            # A Hermes that restarts is back within minutes: keep looking every few seconds, then ease off.
            most = 4.0 if time.monotonic() - lost_at < RESTART_S else 30.0
            delay = min(delay, most)
            wait = delay + random.uniform(0, delay / 2)
            self.retry_at = time.time() + wait
            await self._set_state(OFFLINE, error=error, detail=detail, retry_in=round(wait))
            if await self._sleep(wait):
                delay = 1.0
            else:
                delay = min(delay * 2, most)
        await self._set_state(OFFLINE)

    async def _sleep(self, seconds: Optional[float]) -> bool:
        """Wait, but wake at once when asked (a sign-in, a new address, Retry), including when that
        was asked while the last attempt was still running. True when woken."""
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
            woke = True
        except asyncio.TimeoutError:
            woke = False
        self._wake.clear()
        return woke

    def _restart_attempt(self) -> None:
        """Give up on a connection attempt in progress (to an address that is no longer wanted)."""
        attempt = getattr(self, "_attempt", None)
        if attempt is not None and not attempt.done() and (self.hermes is None or not self.hermes.gateway.connected):
            attempt.cancel()

    async def _on_open(self) -> None:
        assert self.hermes is not None
        await self.conversation.start(self.hermes, self.settings)
        self.error = self.detail = ""
        self._opened, self._worked = True, self.auth.base if self.auth is not None else ""
        self._features = self.features()
        await self._set_state(READY)
        await self.check_quiet()  # a desk that comes back after a quiet spell starts afresh
        self.broadcast(self.snapshot())
        asyncio.ensure_future(self._learn_features())
        asyncio.ensure_future(self._offer_desk())
        asyncio.ensure_future(self._learn_hermes_settings())

    async def _learn_hermes_settings(self) -> None:
        """Whether Hermes tells the model about reactions (its ``display.message_reactions``)."""
        if self.hermes is None:
            return
        with contextlib.suppress(Exception):
            cfg = await self.hermes.config()
            display = cfg.get("display") if isinstance(cfg.get("display"), dict) else {}
            self.reactions_seen = bool(display.get("message_reactions")) if cfg else None
            self.broadcast({"type": "hermes", "hermes": {"reactions_seen": self.reactions_seen}})

    async def _offer_desk(self) -> None:
        """Make sure Hermes has this desk among its MCP servers (instant when it already has)."""
        if self.hermes is None or not self.settings.get("hermes_tools"):
            return
        await self.desk.start()
        await self.desk.register(self.hermes, [p["name"] for p in self.conversation.profiles] or ["default"])

    async def _desk_tools(self, on: bool) -> None:
        """The owner turned Hermes's desk tools on or off."""
        names = [p["name"] for p in self.conversation.profiles] or ["default"]
        if on:
            await self.desk.start()
            if self.hermes is not None and self.state == READY:
                await self.desk.register(self.hermes, names)
        else:
            if self.hermes is not None and self.state == READY:
                await self.desk.unregister(self.hermes, names)
            await self.desk.stop()
            self.desk._status(state="off", error="")

    def features(self) -> Dict[str, bool]:
        """What the connected Hermes can do for the desk (all true until it shows otherwise)."""
        if self.hermes is None:
            return {"commands": True, "compact": True, "profiles": True, "speech": True}
        return self.hermes.features()

    def _features_changed(self) -> None:
        now = self.features()
        if now != getattr(self, "_features", None):
            self._features = now
            self.broadcast({"type": "features", "features": now})

    async def _learn_features(self) -> None:
        """Ask for the command list once after connecting, so the screen knows straight away whether
        this Hermes has commands (an older one may not)."""
        with contextlib.suppress(Exception):
            await self.conversation.commands()
        self._features_changed()

    async def _set_state(self, state: str, error: str = "", detail: str = "", **extra: Any) -> None:
        changed = (state, error, detail) != (self.state, self.error, self.detail)
        self.state, self.error, self.detail = state, error, detail
        if changed or extra:
            self.broadcast({"type": "link", "state": state, "error": error, "detail": detail, **extra})
        if state == READY and self.pairing is not None and self.pairing.state in ("waiting", "working"):
            await self.pairing.stop("done")  # signed in (here or from the phone): the page closes

    # -- settings -------------------------------------------------------------------------

    async def _watch_settings(self) -> None:
        """Follow settings.toml: what a person or an agent changes in it reaches every screen within
        a few seconds, with no restart."""
        path = config.settings_path(self.home)
        while not self._stopping:
            await asyncio.sleep(SETTINGS_POLL_S)
            try:
                self.desk.files.tick()  # desk.toml, the scenes, and the rules' times
            except OSError as exc:
                log.warning("the desk's files: %s", exc)
            stamp = _stamp(path)
            if stamp != self._settings_seen:
                self._settings_seen = stamp
                with contextlib.suppress(Exception):
                    await self.reload_settings()
            elif self._look_seen is not None:
                self._refresh_look(self._look_seen[0])  # its file edited

    def _look_name(self, values: Optional[Dict[str, Any]] = None) -> str:
        """The look settings.toml names (its colours setting)."""
        if values is None:
            values, _ = config.read_settings_file(config.settings_path(self.home))
        return str(values.get("colours") or config.FILE_DEFAULTS["colours"])

    def _refresh_look(self, name: str) -> None:
        """Show the look called ``name``, if it or its file changed. A look chosen or edited after
        the desk started goes over Hermes's colours."""
        seen = (name, _stamp(config.themes_dir(self.home) / f"{name}.toml"))
        if seen == self._look_seen:
            return
        chosen, self._look_seen = self._look_seen is not None, seen
        look, problem = theme_mod.load_look(name, self.home)
        if problem:
            log.warning("%s", problem)
            if chosen:
                self.broadcast({"type": "notice", "level": "warning", "ttl_s": 12, "text":
                                f"The look {name} can't be used, so the desk shows its own. lantern config check says why."})
        elif chosen:
            log.info("the look is %s now", name)
        self.desk.set_look(look, chosen=chosen)

    async def _watch_quiet(self) -> None:
        """After new_chat_after_s with nothing new in the open chat, show a fresh one."""
        while not self._stopping:
            await asyncio.sleep(QUIET_CHECK_S)
            await self.check_quiet()

    async def check_quiet(self) -> bool:
        """Show a fresh chat if the open one has been quiet long enough. True when it did."""
        c = self.conversation
        if self.state != READY or self._voice is not None:
            return False
        if not c.fresh_due(float(self.settings.get("new_chat_after_s") or 0)):
            return False
        try:
            await c.fresh()
        except Exception as exc:  # the next check tries again
            log.info("could not start a fresh chat: %s", exc)
            return False
        log.info("the open chat was quiet for %s; showing a fresh one", _span(c.quiet_for()))
        return True

    async def reload_settings(self) -> Dict[str, Any]:
        """Read settings.toml again and apply what changed. A file that is not TOML changes nothing
        until it is fixed; a value it cannot use is left at its default. Returns the changes."""
        path = config.settings_path(self.home)
        if not path.exists():  # removed: back to the defaults, in a fresh file to edit
            with contextlib.suppress(OSError):
                config.write_file(path, config.template(), 0o644)
                self._settings_seen = _stamp(path)
        try:
            values, problems = config.read_settings_strict(path)
        except config.SettingsFileError as exc:
            log.warning("%s", exc)
            self.broadcast({"type": "notice", "level": "warning", "ttl_s": 12,
                            "text": "settings.toml has a mistake, so nothing in it changed. lantern config check says where."})
            return {}
        for problem in problems:
            log.warning("%s", problem)
        self._refresh_look(self._look_name(values))
        wanted = dict(config.SETTINGS_DEFAULTS)
        wanted.update({k: v for k, v in values.items() if k in config.SETTINGS_DEFAULTS})
        changes = {k: v for k, v in wanted.items() if self.settings.get(k) != v}
        if changes:
            log.info("settings.toml changed %s", ", ".join(sorted(changes)))
            await self._apply_settings(changes)
        if problems:
            self.broadcast({"type": "notice", "level": "warning", "ttl_s": 12, "text":
                            f"settings.toml has {len(problems)} {'value' if len(problems) == 1 else 'values'} the desk "
                            "can't use. lantern config check says which."})
        return changes

    async def _apply_settings(self, changes: Dict[str, Any]) -> None:
        """Settings changed (from a screen, or settings.toml): tell every screen, and do what follows."""
        self.settings.update(changes)
        self.broadcast({"type": "settings", "settings": dict(self.settings)})
        if "now_playing" in changes:
            self.music.check()
        if "hermes_tools" in changes:
            asyncio.ensure_future(self._desk_tools(bool(changes["hermes_tools"])))
        if self.settings.get("conversations") or self.hermes is None or self.state != READY:
            return
        view = self.conversation.view
        profile = self.settings.get("default_profile") or "default"
        names = [p["name"] for p in self.conversation.profiles]
        profile = profile if profile in names else view["profile"]
        if (changes.get("conversations") is False and view.get("kind") != "main") or (
                "default_profile" in changes and profile != view.get("profile")):
            # The simple desk's one conversation is the default bot's main chat.
            with contextlib.suppress(Exception):
                await self.conversation.open(profile, None)

    # -- what clients see -----------------------------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        c = self.conversation
        return {
            "type": "hello", "version": 2, "state": self.state, "error": self.error, "detail": self.detail,
            "server": {"url": self.cfg.get("url") or "", "version": self.hermes.version if self.hermes else ""},
            "device": {"name": self.cfg.get("name") or "", "software": __version__},
            "account": {"username": self.auth.username if self.auth else "",
                        "remembered": self.auth.remembered if self.auth else False},
            "profiles": c.profiles, "view": c.public_view(), "turn": c.public_turn(), "prompt": c.public_prompt(),
            "settings": dict(self.settings), "dev": self.dev, "voice": self._voice_status(),
            "pairing": self.pairing.public() if self.pairing and self.pairing.state in ("waiting", "working") else None,
            "features": self.features(),
            "widgets": self.desk.widgets.public(), "theme": self.desk.theme, "mcp": dict(self.desk.status),
            "music": self.music.public(), "scene": self.desk.scenes.public(),
            "background": self.desk.files.background, "art": self.music.art(),
            "hermes": {"reactions_seen": self.reactions_seen},
        }

    def _music_wanted(self) -> bool:
        """Whether to ask Spotify what is playing: only while a lock screen shows it."""
        return self.settings.get("now_playing") is True and self.desk.screen == "lock" and bool(self.clients)

    def _music_followed(self) -> bool:
        """Whether the scene on show follows the music, and so the last track is worth keeping."""
        return self.settings.get("now_playing") is True and scenes_mod.uses_art(self.desk.scenes.current)

    async def _cover(self, path: str) -> Tuple[bytes, str]:
        """The bytes of a cover, from the path a track has for it."""
        if path.startswith("/art/jellyfin/"):
            return await self.jellyfin_picture(path[len("/art/jellyfin/"):])
        return await self.fetcher.image((parse_qs(urlsplit(path).query).get("url") or [""])[0])

    async def jellyfin_picture(self, item: str) -> Tuple[bytes, str]:
        saved = jellyfin.load(self.home)
        if not saved:
            raise LanternError("No such picture.")
        return await asyncio.to_thread(jellyfin.Client(saved["url"], saved["key"]).picture, item)

    async def _fetch_picture(self, url: str) -> bytes:
        """A public picture for a scene, under links.py's rules: nothing on this network or tailnet."""
        if not url.startswith("https://"):
            raise LanternError("A picture's url starts with https://.")
        body, _ = await self.fetcher.image(url)
        return body

    async def _host_picture(self, path: str) -> bytes:
        """A picture on Hermes's own machine, by the same way as the pictures in its replies."""
        if not path.startswith(("/", "~/")) or media_mod.kind_of(path) != "image" or "\x00" in path:
            raise LanternError("file is the full path of a PNG, JPEG, GIF or WebP on your machine, such as /home/you/beach.jpg.")
        if self.hermes is None:
            raise LanternError("The desk is not connected to Hermes right now.")
        registry = media_mod.Registry()  # for this one only: the screen is not told of it
        body, _ = await registry.fetch(self.hermes.http, registry.add(self.conversation.view.get("profile") or "", path)["id"],
                                       scenes_mod.MAX_PICTURE)
        return body

    def _hermes_file(self) -> Dict[str, Any]:
        """The settings Hermes may change, as settings.toml has them (None: at the default)."""
        values, _ = config.read_settings_file(config.settings_path(self.home))
        return {k: values.get(k) for k in config.HERMES_SETTINGS}

    def broadcast(self, msg: Dict[str, Any]) -> None:
        if msg.get("type") == "scene":
            self.music.check()  # it may follow the music, or have stopped doing so
        if self._voice_sent_at and msg.get("type") in ("turn.delta", "turn.end"):
            if msg.get("type") == "turn.delta":
                log.info("voice: Hermes's first words %.2f s after the transcript", time.monotonic() - self._voice_sent_at)
            self._voice_sent_at = 0.0
        for client in list(self.clients):
            client.send(msg)

    def _broadcast_binary(self, data: bytes) -> None:
        for client in list(self.clients):
            client.send_binary(data)

    async def serve_screen(self, connection) -> None:
        async def close() -> None:
            await connection.close()

        client = _Client("screen", connection.send, connection.send, close)
        await self._serve(client, connection)

    async def _serve_unix(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send_text(text: str) -> None:
            writer.write(text.encode() + b"\n")
            await writer.drain()

        async def close() -> None:
            writer.close()

        async def lines():
            while True:
                line = await reader.readline()
                if not line:
                    return
                yield line

        client = _Client("command", send_text, None, close)
        try:
            await self._serve(client, lines())
        finally:
            writer.close()

    async def _serve(self, client: _Client, incoming) -> None:
        self.clients.add(client)
        client.send(self.snapshot())
        pump = asyncio.ensure_future(client.pump())
        try:
            async for raw in incoming:
                if isinstance(raw, (bytes, bytearray)) and not raw.strip():
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    asyncio.ensure_future(self._handle(client, msg))
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        except Exception as exc:  # websockets raises its own ConnectionClosed family
            if "ConnectionClosed" not in type(exc).__name__:
                log.exception("a client failed")
        finally:
            self.clients.discard(client)
            pump.cancel()
            if client.scenes and not self._stopping and self.desk.scenes.screen_lost():
                self.broadcast({"type": "notice", "level": "warning", "ttl_s": 30, "text":
                                "The lock screen's scene was taken down: the screen kept stopping while it showed."})
            if self._voice is not None and self._voice.client is client and not self._voice.ending:
                self._voice_cancel(self._voice.id)  # recording for a screen that went away

    async def _handle(self, client: _Client, msg: Dict[str, Any]) -> None:
        op, req = str(msg.get("op") or ""), msg.get("req")
        if op not in ("alive", "status", "screen", "widgets.shown"):
            self.desk.last_used = time.time()  # someone is at the desk (for Hermes's desk_status)
        try:
            try:
                result = await self._op(op, msg, client)
            finally:
                self._features_changed()
        except Exception as exc:  # every op gets an answer, never a silent hang
            if not isinstance(exc, (LanternError, ConnectionError, asyncio.TimeoutError, ValueError, KeyError, TypeError)):
                log.exception("op %s failed", op)
            error, _ = _explain(exc) if not isinstance(exc, LanternError) else (str(exc), "")
            client.send({"type": "result", "req": req, "op": op, "ok": False, "error": error})
            if isinstance(exc, NeedsSignIn) and self.state == READY:
                self._wake.set()
            return
        if req is not None:
            client.send({"type": "result", "req": req, "op": op, "ok": True, **(result or {})})

    # -- Hermes looking at the screen ----------------------------------------------------------

    # -- what Hermes may do on the desk (its MCP tools) ---------------------------------------------

    async def _screen_write(self, changes: Dict[str, Any]) -> None:
        """A screen's changes (None: back to the default) into settings.toml, then applied."""
        try:
            self._settings_seen = _stamp(config.write_settings(changes, self.home))
        except ValueError as exc:  # settings.toml has a mistake a person must fix first
            raise LanternError(str(exc)) from None
        except OSError as exc:
            log.warning("can't save the settings in %s: %s", config.settings_path(self.home), exc)
            if any(v is None for v in changes.values()) or "colours" in changes:
                raise LanternError(f"The desk could not save its settings: {exc.strerror or exc}") from None
            stuck = config.gestures_problem({**self.settings, **changes})
            if stuck:
                raise LanternError(f"{stuck} Nothing was changed.") from None
            await self._apply_settings(changes)
            return
        await self.reload_settings()

    @staticmethod
    def _why_not(raw: Any) -> str:
        """Why none of ``raw``'s changes could be made, in a sentence each: what a setting takes,
        or where it is changed. A change with some good values keeps those and drops the rest."""
        why = []
        for key, value in (raw.items() if isinstance(raw, dict) else ()):
            if key not in config.ALL_DEFAULTS:
                why.append(f"There is no setting called {key}.")
            elif key not in config.SETTINGS_DEFAULTS:
                why.append(f"{key} is changed in settings.toml only (lantern config).")
            else:
                try:
                    config.check_setting(key, value, clamp=True)
                except ValueError as exc:
                    why.append(str(exc))
        return " ".join(why)

    def _describe_settings(self) -> Dict[str, Any]:
        """Every setting for a settings screen (docs/local-api.md, "A settings screen")."""
        from . import fontstore

        try:
            values, _ = config.read_settings_strict(config.settings_path(self.home))
        except (config.SettingsFileError, OSError):
            values = {}
        values = {**config.ALL_DEFAULTS, **values, **self.settings, "colours": self._look_name()}
        profiles = [str(p.get("name")) for p in self.conversation.profiles if p.get("name")]
        return config.describe(values, theme_mod.look_names(self.home), profiles, fontstore.installed(self.home))

    def desk_details(self) -> Dict[str, Any]:
        """What desk_status adds from here: the screen, the chat on show, and every setting Hermes
        may change (its value, its default and what it takes)."""
        values = dict(self.settings)
        values["colours"] = self._look_name()
        pages = [c.page for c in self.clients if c.page]
        device = (f"Lantern desk with a small screen: {pages[0][0]} characters by {pages[0][1]} lines of text"
                  if pages else "Lantern desk (its screen is not connected)")
        view = self.conversation.view
        return {
            "device": device,
            "chat": {"profile": view.get("profile"), "session_id": view.get("session_id"), "kind": view.get("kind"),
                     "fresh": bool(view.get("fresh")), "many_chats": bool(self.settings.get("conversations"))},
            "settings": {k: {"value": values.get(k), "default": config.ALL_DEFAULTS[k], "takes": config.allowed(k)}
                         for k in config.HERMES_SETTINGS},
            "looks": theme_mod.look_names(self.home),
            "owner_only": sorted(config.OWNER_ONLY),
            "pictures": PICTURES_HELP,
        }

    async def desk_control(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """What Hermes's tools do beyond widgets and colours (deskhost.CONTROL_TOOLS). The limits
        are here, whatever the tools offer: nothing here unlocks the desk, answers an approval,
        reads a secret, or changes a setting that is the owner's alone (config.OWNER_ONLY)."""
        c = self.conversation
        if name == "lock_screen":
            off = args.get("screen_off") is True
            self.broadcast({"type": "lock", "off": off})
            log.info("Hermes locked the screen%s", " and switched it off" if off else "")
            return {"locked": True, "screen_off": off}
        if name == "change_settings":
            raw = args.get("changes")
            if not isinstance(raw, dict) or not raw:
                raise LanternError("changes is an object of setting names and their new values.")
            changes: Dict[str, Any] = {}
            for key, value in raw.items():
                why = config.hermes_may_not(str(key))
                if why:
                    raise LanternError(f"{key}: {why} Nothing was changed.")
                try:
                    changes[key] = config.check_setting(key, value)
                except ValueError as exc:
                    raise LanternError(f"{exc} Nothing was changed.") from None
            self._check_choices(changes)
            done = await self._hermes_write(changes)
            self._tell_owner("Hermes changed", done)
            return {"changed": done}
        if name == "restore_defaults":
            everything = args.get("all") is True
            names = list(config.HERMES_SETTINGS) if everything else args.get("settings")
            if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
                raise LanternError("settings is a list of setting names, or all is true.")
            for key in names:
                why = config.hermes_may_not(key)
                if why:
                    raise LanternError(f"{key}: {why} Nothing was changed.")
            done = await self._hermes_write({k: None for k in names})
            if everything and self.desk.hermes_theme:
                self.desk.set_theme({})
            self._tell_owner("Hermes put back", done)
            return {"restored": done, **({"colours": "the look's own"} if everything else {})}
        if name == "list_fonts":
            from . import fontstore

            return {"now": self.settings.get("font") or "Lantern's own", "installed": fontstore.installed(self.home),
                    "can_install": "any Google Fonts family, by its name"}
        if name == "install_font":
            return await self._install_font(str(args.get("name") or "").strip(), args.get("use") is not False)
        self._ready()
        if name in ("list_voices", "change_voice"):
            return await self._voices(str(args.get("voice") or "").strip() if name == "change_voice" else None)
        if name == "list_chats":
            limit = args.get("limit") if isinstance(args.get("limit"), int) else 10
            rows = await c.sessions(c.view["profile"], limit=max(1, min(int(limit), 30)),
                                    main=not self.settings.get("conversations"))
            return {"chats": [{k: r.get(k) for k in ("id", "title", "preview", "last_active", "is_main")} for r in rows]}
        if name == "new_chat":
            waits = self._after_reply(self._new_chat_for_hermes)
            return {"new_chat": "once this reply is finished" if waits else "now"}
        if name == "open_chat":
            sid = str(args.get("session_id") or "").strip()
            if not sid or len(sid) > 200 or not sid.isprintable():
                raise LanternError("session_id is a chat's id from list_chats, or main.")
            profile = c.view["profile"]
            waits = self._after_reply(lambda: c.open(profile, None if sid == "main" else sid))
            return {"open_chat": sid, "when": "once this reply is finished" if waits else "now"}
        raise LanternError(f"Unknown tool {name}.")

    async def _install_font(self, name: str, use: bool) -> Dict[str, Any]:
        """A family from Google Fonts (fontstore.py), then (``use``) the setting that shows it."""
        from . import fontstore

        loop = asyncio.get_running_loop()
        folder, _ = await loop.run_in_executor(None, lambda: fontstore.install_family(name, self.home))
        log.info("Hermes installed the font %s in %s", name, folder)
        out: Dict[str, Any] = {"installed": str(folder)}
        if use:
            out["changed"] = await self._hermes_write({"font": folder.name})
        self.broadcast({"type": "notice", "level": "info", "ttl_s": 8, "text": f"Hermes added the font {folder.name}."})
        return out

    def _check_choices(self, changes: Dict[str, Any]) -> None:
        """What only the desk knows: the looks it has, and the bots on this Hermes."""
        if "colours" in changes and changes["colours"] not in theme_mod.look_names(self.home):
            raise LanternError(f"There is no look called {changes['colours']}; desk_status lists them. Nothing was changed.")
        names = [p.get("name") for p in self.conversation.profiles]
        if "default_profile" in changes and names and changes["default_profile"] not in names:
            raise LanternError(f"There is no bot called {changes['default_profile']} (there are: {', '.join(map(str, names))}). "
                               "Nothing was changed.")

    def _hermes_values(self) -> Dict[str, Any]:
        return {**self.settings, "colours": self._look_name()}

    async def _hermes_write(self, changes: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Write ``changes`` to settings.toml (None: back to the default), apply them, and say what
        each was before and is now."""
        before = self._hermes_values()
        try:
            self._settings_seen = _stamp(config.write_settings(changes, self.home))
        except ValueError as exc:  # a mistake in the file that a person must fix first
            raise LanternError(str(exc)) from None
        except OSError as exc:
            raise LanternError(f"The desk could not save its settings: {exc.strerror or exc}") from None
        await self.reload_settings()
        after = self._hermes_values()
        log.info("Hermes set %s", ", ".join(sorted(changes)))
        return {k: {"from": before.get(k), "to": after.get(k)} for k in changes}

    def _tell_owner(self, what: str, done: Dict[str, Dict[str, Any]]) -> None:
        """Every change Hermes makes shows on the screen for a few seconds."""
        moved = [k.replace("_", " ") for k, v in done.items() if v["from"] != v["to"]]
        if moved:
            self.broadcast({"type": "notice", "level": "info", "ttl_s": 8, "text": f"{what} {', '.join(moved)}."})

    async def _new_chat_for_hermes(self) -> None:
        if self.settings.get("conversations"):
            await self.conversation.new_chat(None)
        else:
            await self.conversation.fresh()  # the one conversation's next main chat

    def _after_reply(self, action) -> bool:
        """Do ``action`` once the reply on the desk has finished (now if none is being written), so a
        chat Hermes asks for never cuts off the reply it is writing. True when it waits."""
        waits = bool(self.conversation.turn)

        async def run() -> None:
            give_up = time.monotonic() + AFTER_REPLY_MAX_S
            while self.conversation.turn and time.monotonic() < give_up:
                await asyncio.sleep(0.25)
            try:
                await action()
            except Exception as exc:
                log.info("what Hermes asked for could not be done: %s", exc)
                self.broadcast({"type": "notice", "level": "warning", "ttl_s": 8, "text": str(exc)})

        task = asyncio.ensure_future(run())
        self._hermes_tasks.add(task)
        task.add_done_callback(self._hermes_tasks.discard)
        return waits

    async def picture_for_hermes(self) -> mcp.Picture:
        """A PNG of what the screen shows, for Hermes's look_at_screen. Only when the person
        turned hermes_screenshots on in settings.toml (a file-only setting), never of the lock
        screen or while the desk is being set up, at most one every CAPTURE_EVERY_S, and only from
        a client that can draw itself, which refuses too when resting, dark or half typed. Every
        picture shows a notice on the screen and leaves a line in the log; none is kept."""
        values, _ = config.read_settings_file(config.settings_path(self.home))
        if values.get("hermes_screenshots") is not True:
            raise LanternError("The desk's owner has not let Hermes see the screen. They can turn on "
                               "hermes_screenshots in the desk's settings.toml.")
        if self.state != READY or (self.pairing is not None and self.pairing.state in ("waiting", "working")):
            raise LanternError("The desk is being set up, so it shows nothing to Hermes.")
        if self.desk.screen == "lock":
            raise LanternError("The desk is locked. Hermes never sees the lock screen.")
        now = time.monotonic()
        if now - self._captured_at < CAPTURE_EVERY_S:
            wait = int(CAPTURE_EVERY_S - (now - self._captured_at)) + 1
            raise LanternError(f"One picture every {int(CAPTURE_EVERY_S)} seconds. Try again in {wait} s.")
        client = next((c for c in self.clients if c.captures), None)
        if client is None:
            raise LanternError("The desk's screen is not connected, so there is no picture of it.")
        self._captured_at = now
        cid = f"c{uuid.uuid4().hex[:10]}"
        future: "asyncio.Future[Dict[str, Any]]" = asyncio.get_running_loop().create_future()
        self._captures[cid] = (client, future)
        try:
            client.send({"type": "capture", "id": cid})
            answer = await asyncio.wait_for(future, CAPTURE_WAIT_S)
        except asyncio.TimeoutError:
            raise LanternError("The screen did not answer.") from None
        finally:
            self._captures.pop(cid, None)
        if answer.get("error"):
            log.info("Hermes asked to see the screen; it said no: %s", str(answer["error"])[:200])
            raise LanternError(str(answer["error"])[:200])
        try:
            data = base64.b64decode(str(answer.get("png") or ""), validate=True)
        except (ValueError, binascii.Error):
            data = b""
        if not data.startswith(PNG_MAGIC) or len(data) > CAPTURE_MAX:
            raise LanternError("The screen did not send a picture.")
        self.broadcast({"type": "notice", "text": "Hermes looked at the screen.", "level": "info", "ttl_s": 8})
        log.info("Hermes looked at the screen (%d bytes)", len(data))
        width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        return mcp.Picture(data, note=f"The desk's screen as it is now, {width}x{height} pixels. To see it, "
                                      "look at the picture (vision_analyze takes its MEDIA path).")

    async def scene_preview(self, scene: Optional[Dict[str, Any]], at: List[float],
                            behind: Optional[Dict[str, Any]] = None) -> mcp.Picture:
        """A scene (or ``behind``, a picture for behind the chat) drawn by the screen, off the panel, for Hermes's preview_scene. It shows nothing of
        the desk: no clock, widget or cover, only the scene and boxes where those would go."""
        client = next((c for c in self.clients if c.scenes), None)
        if client is None:
            raise LanternError("The desk's screen is not connected, so nothing can draw a preview.")
        if any(c is client for c, _ in self._captures.values()):
            raise LanternError("The screen is drawing another picture. Try again in a few seconds.")
        cid = f"p{uuid.uuid4().hex[:10]}"
        future: "asyncio.Future[Dict[str, Any]]" = asyncio.get_running_loop().create_future()
        self._captures[cid] = (client, future)
        try:
            client.send({"type": "scene.preview", "id": cid, "at": at,
                         **({"scene": scene} if behind is None else {"background": behind})})
            answer = await asyncio.wait_for(future, PREVIEW_WAIT_S)
        except asyncio.TimeoutError:
            raise LanternError("The screen did not answer.") from None
        finally:
            self._captures.pop(cid, None)
        if answer.get("error"):
            raise LanternError(str(answer["error"])[:500])
        try:
            data = base64.b64decode(str(answer.get("png") or ""), validate=True)
        except (ValueError, binascii.Error):
            data = b""
        if not data.startswith(PNG_MAGIC) or len(data) > CAPTURE_MAX:
            raise LanternError("The screen did not send a picture.")
        if scene is None:
            return mcp.Picture(data, note="The chat's background as this screen would draw it, without the chat over it. To "
                                          "see it, look at the picture (vision_analyze takes its MEDIA path).")
        return mcp.Picture(data, note=f"The scene {scene['name']} at {', '.join(f'{t:g}' for t in at)} seconds, left to "
                                      "right. Boxes mark the clock and widgets. To see it, look at the picture "
                                      "(vision_analyze takes its MEDIA path).")

    # -- operations ---------------------------------------------------------------------------

    def _ready(self) -> None:
        if self.state != READY:
            raise LanternError({SETUP: "Set up the Hermes address first.", SIGNIN: "Sign in to Hermes first."}
                               .get(self.state, "Not connected to Hermes right now."))

    async def _op(self, op: str, msg: Dict[str, Any], client: Optional[_Client] = None) -> Optional[Dict[str, Any]]:
        c = self.conversation
        if op == "status":
            return {"status": self.snapshot()}
        if op == "alive":
            self.last_alive = time.time()
            return None
        if op == "retry":
            self._wake.set()
            return None
        if op == "settings.set":
            raw = msg.get("changes")
            changes = config.clean_settings(raw)
            look = raw.get("colours") if isinstance(raw, dict) else None
            if look is not None:  # the look: in the file only, but a screen may choose it
                try:
                    changes["colours"] = config.check_setting("colours", look)
                except ValueError as exc:
                    raise LanternError(str(exc)) from None
                self._check_choices(changes)
            if not changes:
                raise LanternError(self._why_not(raw) or "Nothing to change.")
            await self._screen_write(changes)
            return {"settings": dict(self.settings)}
        if op == "settings.describe":
            return self._describe_settings()
        if op == "settings.reset":
            everything = msg.get("all") is True
            keys = ([k for k in (*config.SETTINGS_DEFAULTS, *config.SCREEN_FILE) if k not in config.KEEP_ON_RESTORE]
                    if everything else msg.get("keys"))
            if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
                raise LanternError("keys is a list of setting names, or all is true.")
            for key in keys:
                if key not in config.ALL_DEFAULTS:
                    raise LanternError(f"There is no setting called {key}.")
                if key not in config.SETTINGS_DEFAULTS and key not in config.SCREEN_FILE:
                    raise LanternError(f"{key} is changed in settings.toml only (lantern config).")
            await self._screen_write({k: None for k in keys})
            if everything and self.desk.hermes_theme:
                self.desk.set_theme({})
            log.info("the screen put back %s", "every setting" if everything else ", ".join(keys))
            return {"settings": dict(self.settings)}
        if op == "setup":
            await self.configure(str(msg.get("url") or ""))
            return None
        if op == "commands.list":
            self._ready()
            rows = await self.conversation.commands()
            local = [{"name": "/new", "description": "Start a new chat", "args": None},
                     {"name": "/stop", "description": "Stop Hermes", "args": None}]
            names = {r["name"] for r in local}
            return {"commands": local + [r for r in rows if r["name"] not in names]}
        if op == "command":
            self._ready()
            self.conversation.used()
            text = str(msg.get("text") or "").strip()
            name = text.split(" ", 1)[0].lower()
            if not name.startswith("/") or len(name) < 2:
                raise LanternError("A command starts with / and a name.")
            if name in ("/new", "/reset", "/clear"):
                if not self.settings.get("conversations"):
                    return {"view": await self.conversation.fresh()}  # the one conversation's next main chat
                view = await self.conversation.new_chat(None)
                return {"view": view}
            if name == "/stop":
                await self.conversation.stop()
                return {}
            return await self.conversation.run_command(text)
        if op == "screen":
            self.desk.screen = "lock" if msg.get("view") == "lock" else "chat"
            self.music.check()
            return None
        if op == "capture.able":
            if client is not None:
                client.captures = True
            return None
        if op == "scene.able":
            if client is not None:
                client.scenes = True
            return None
        if op == "scene.clear":
            self.desk.files.set_lock("")
            return None
        if op == "scene.trouble":  # its program stopped: Hermes and the owner should hear why
            why = " ".join(str(msg.get("error") or "").split())[:300]
            log.warning("the scene's program stopped: %s", why)
            self.desk.scene_trouble = why
            return None
        if op == "changes.list":
            return {"changes": self.desk.changes.public(40)}
        if op == "changes.undo":
            return await self.desk.undo(msg.get("id") if isinstance(msg.get("id"), int) else None)
        if op == "screen.size":
            cols, rows = msg.get("cols"), msg.get("rows")
            if not (isinstance(cols, int) and isinstance(rows, int) and 8 <= cols <= 200 and 2 <= rows <= 100):
                raise LanternError("screen.size takes cols (8 to 200) and rows (2 to 100).")
            if client is not None:
                client.page, client.speaks = (cols, rows), msg.get("speaks") is True
            return None
        if op == "capture.done":
            asked = self._captures.get(str(msg.get("id") or ""))
            if asked is not None and asked[0] is client and not asked[1].done():
                asked[1].set_result(msg)
            return None
        if op == "music.check":
            self.music.check()
            return None
        if op == "widgets.shown":  # what the screen can draw, and what it is showing, for Hermes
            if client is not None:
                client.widgets = {key: [v for v in msg.get(key) or [] if isinstance(v, str)][:32]
                                  for key in ("draws", "shown", "cut")}
            return None
        if op == "widgets.clear":
            self.desk.widgets.set_all([])
            return None
        if op == "theme.reset":
            self.desk.set_theme({})
            return None
        if op == "mcp.retry":
            self._ready()
            await self._offer_desk()
            return {"mcp": dict(self.desk.status)}
        if op == "pair.start":
            if self.pairing is not None and self.pairing.state in ("waiting", "working"):
                return {"pairing": self.pairing.public()}
            pairing = Pairing(self._pair_submit, lambda p: self.broadcast({"type": "pair", "pairing": p}),
                              current_url=str(self.cfg.get("url") or ""),
                              port=int(os.environ.get("LANTERN_PAIR_PORT") or PAIR_PORT))
            try:
                await pairing.start()
            except OSError as exc:
                raise LanternError(f"The desk could not open its setup page (port {pairing.port}): {exc.strerror or exc}") from None
            self.pairing = pairing
            return {"pairing": pairing.public()}
        if op == "pair.stop":
            if self.pairing is not None:
                await self.pairing.stop()
            return None
        if op == "setup.check":
            return await check_address(str(msg.get("url") or ""))
        if op == "signin":
            if self.auth is None:
                raise LanternError("Set up the Hermes address first.")
            await self.auth.sign_in(str(msg.get("username") or ""), str(msg.get("password") or ""),
                                    bool(msg.get("remember", True)))
            self._wake.set()
            return None
        if op == "signout":
            if self.auth is not None:
                self.auth.sign_out()
            if self.hermes is not None:
                await self.hermes.gateway.close()
            await self._set_state(SIGNIN, error="Signed out.")
            self.broadcast(self.snapshot())
            return None
        if op == "link.preview":
            url = str(msg.get("url") or "")
            try:
                return {"preview": await self.fetcher.preview(url)}
            except Blocked as exc:
                raise LanternError(str(exc)) from None
        if op == "speak.stop":
            self._stop_speaking()
            return None
        # A voice message's parts are handled without waiting on anything before they take effect, so
        # they apply in the order they arrived.
        if op == "voice.start":
            return self._voice_start(client, msg.get("interrupt") is True, str(msg.get("answer") or ""))
        if op == "voice.audio":
            self._voice_audio(str(msg.get("id") or ""), msg.get("pcm"))
            return None
        if op == "voice.end":
            return await self._voice_end(str(msg.get("id") or ""))
        if op == "voice.cancel":
            self._voice_cancel(str(msg.get("id") or ""))
            return None
        if op == "voice.check":
            before = self._voice_available
            voice = self._voice_status()
            if voice["available"] != before:
                self.broadcast(self.snapshot())
            return {"voice": voice}
        self._ready()
        if op in USES:
            c.used()
        if op == "send":
            style = "full" if msg.get("length") == "full" else self._reply_style()
            return {"id": await c.send(str(msg.get("text") or ""), style=style, **self._reply_fit(client))}
        if op == "react":
            emoji = msg.get("emoji")
            if emoji is not None and (not isinstance(emoji, str) or not 0 < len(emoji) <= 8):
                raise LanternError("That is not an emoji the desk can send.")
            return {"reactions": await c.react(str(msg.get("message_id") or ""), emoji)}
        if op == "expand":
            return {"id": await c.expand(str(msg.get("message_id") or ""), spoken=self._will_speak(client))}
        if op == "reactions.enable":
            assert self.hermes is not None
            await self.hermes.set_config({"display": {"message_reactions": True}})
            self.reactions_seen = True
            self.broadcast({"type": "hermes", "hermes": {"reactions_seen": True}})
            return None
        if op == "stop":
            self._stop_speaking()
            await c.stop()
            return None
        if op == "chat.open":
            profile = str(msg.get("profile") or c.view["profile"])
            return {"view": await c.open(profile, str(msg.get("session_id") or "") or None)}
        if op == "chat.new":
            if msg.get("main") is True:
                return {"view": await c.fresh(str(msg.get("profile") or "") or None)}
            return {"view": await c.new_chat(str(msg.get("profile") or "") or None)}
        if op == "chat.compact":
            await c.compact()
            return None
        if op == "history.more":
            return await c.more()
        if op == "sessions.list":
            return {"sessions": await c.sessions(str(msg.get("profile") or c.view["profile"]), str(msg.get("query") or ""),
                                                 int(msg.get("limit") or 30), int(msg.get("offset") or 0),
                                                 main=msg.get("main") is True)}
        if op == "answer":
            await c.answer(str(msg.get("id") or ""), msg.get("choice"), msg.get("text"))
            return None
        if op == "speak":
            return {"id": self.speak(str(msg.get("message_id") or ""))}
        raise LanternError(f"Unknown operation: {op or '(none)'}.")

    # -- voice messages ---------------------------------------------------------------------------

    def _voice_status(self) -> Dict[str, Any]:
        available = self._voice_available = bool(config.read_key(self.home))
        return {"available": available, "error": "" if available else NO_VOICE_KEY}

    def _reply_style(self) -> str:
        return "brief" if self.settings.get("short_replies") else ""

    def _reply_fit(self, client: Optional[_Client]) -> Dict[str, Any]:
        """How long a short answer may be: a budget from settings.toml, else the screen's size."""
        return {"page": client.page if client is not None else None,
                "words": int(self.settings.get("short_reply_words") or 0),
                "spoken": self._will_speak(client)}

    def _will_speak(self, client: Optional[_Client]) -> bool:
        """Whether the answer to what this client sends will be read out."""
        return bool(client is not None and client.speaks and self.settings.get("read_aloud")
                    and self.features().get("speech"))

    def _voice_start(self, client: Optional[_Client], interrupt: bool = False, answer: str = "") -> Dict[str, Any]:
        self._ready()
        if not config.read_key(self.home):
            raise LanternError(NO_VOICE_KEY)
        part = ""
        if answer:  # its turn waits for this, so it is neither a reason to refuse nor to be stopped
            part, interrupt = str(self._question(answer).get("_qid") or ""), False
        elif self.conversation.turn and not interrupt:
            raise LanternError("Hermes is still answering. Wait a moment, or stop it.")
        if interrupt:  # quiet at once; the reply itself is stopped once something is said (_voice_end)
            self._stop_speaking()
        if self._voice is not None:
            self._voice_cancel(self._voice.id)
        cfg = config.load(self.home)  # `lantern stt-model` may have changed it since the start
        self.stt.model, self.stt.providers, self.stt.language = cfg["stt_model"], cfg["stt_providers"], cfg["stt_language"]
        voice = self._voice = _Voice(client, interrupt, answer, part)
        self.broadcast({"type": "voice", "id": voice.id, "state": "listening"})
        asyncio.ensure_future(self._warm())
        return {"id": voice.id}

    def _question(self, prompt_id: str) -> Dict[str, Any]:
        """The open question ``prompt_id``, for a voice to answer. Never an approval: anyone in the
        room can speak, so those take a deliberate press."""
        prompt = self.conversation.prompt
        if prompt is None or prompt["id"] != prompt_id:
            raise LanternError("That question has already been answered.")
        if prompt["kind"] != "clarify":
            raise LanternError("A voice can't approve this. Answer it on the desk.")
        return prompt

    async def _stop_turn(self) -> None:
        try:
            await self.conversation.stop()
        except Exception as exc:  # the message then finds Hermes still answering, and says so
            log.info("could not stop the reply: %s", exc)

    async def _warm(self) -> None:
        took = await asyncio.to_thread(self.stt.warm)
        if took:
            log.info("voice: connection to OpenRouter opened in %.0f ms, while recording", took * 1000)

    def _voice_audio(self, voice_id: str, pcm: Any) -> None:
        voice = self._voice
        if voice is None or voice.id != voice_id or voice.ending:
            raise LanternError("That recording has ended.")
        if not isinstance(pcm, str) or len(pcm) > 65536:
            raise LanternError("Send the recording in smaller parts.")
        try:
            data = base64.b64decode(pcm, validate=True)
        except ValueError:
            raise LanternError("That audio could not be read.") from None
        if len(voice.pcm) + len(data) > MAX_SECONDS * BYTES_PER_SECOND:
            self._voice_fail(voice, "That was over a minute. Keep it shorter.")
        voice.pcm += data

    def _voice_fail(self, voice: _Voice, error: str) -> None:
        """Give up on ``voice``: every screen hears why, and the audio is dropped."""
        voice.forget()
        if self._voice is voice:
            self._voice = None
        self.broadcast({"type": "voice", "id": voice.id, "state": "error", "error": error})
        raise SttError(error)

    def _voice_cancel(self, voice_id: str) -> None:
        voice = self._voice
        if voice is None or voice.id != voice_id:
            return
        voice.cancelled = True
        voice.forget()
        if voice.task is not None:
            voice.task.cancel()
        self._voice = None
        self.broadcast({"type": "voice", "id": voice.id, "state": "cancelled"})

    async def _voice_end(self, voice_id: str) -> Dict[str, Any]:
        voice = self._voice
        if voice is None or voice.id != voice_id or voice.ending:
            raise LanternError("That recording has ended.")
        voice.ending = True
        if self.state != READY:
            self._voice_fail(voice, "Not connected to Hermes right now.")
        recorded = len(voice.pcm) / BYTES_PER_SECOND
        pcm = trim_silence(bytes(voice.pcm))
        voice.forget()
        if not pcm:
            self._voice_fail(voice, "I didn't catch that.")
        kept = len(pcm) / BYTES_PER_SECOND
        wav = to_wav(pcm)
        del pcm
        self.broadcast({"type": "voice", "id": voice.id, "state": "transcribing"})
        started = time.monotonic()
        voice.task = asyncio.ensure_future(asyncio.to_thread(self.stt.transcribe, wav))
        try:
            text, facts = await asyncio.wait_for(voice.task, timeout=self.stt.timeout + 5)
        except asyncio.CancelledError:
            if voice.cancelled:
                raise LanternError("Cancelled.") from None
            raise
        except asyncio.TimeoutError:
            self._voice_fail(voice, "Turning that into text took too long. Try again.")
        except SttError as exc:
            log.info("voice: %.1f s recorded, %.1f s sent, not transcribed after %.2f s", recorded, kept,
                     time.monotonic() - started)
            self._voice_fail(voice, str(exc))
        finally:
            del wav  # the audio is gone as soon as the request is over
        if voice.cancelled or self._voice is not voice:
            raise LanternError("Cancelled.")
        log.info("voice: %.1f s recorded, %.1f s sent, transcribed in %.2f s (%s, HTTP %s in %.2f s on a %s connection%s)",
                 recorded, kept, time.monotonic() - started, self.stt.model, facts.get("status"), facts.get("seconds", 0),
                 "kept-alive" if facts.get("reused") else "new",
                 f", ${facts['cost']:.6f}" if isinstance(facts.get("cost"), (int, float)) else "")
        if not text:
            self._voice_fail(voice, "I didn't catch that.")
        if voice.interrupt:
            self._stop_speaking()
            if self.conversation.turn:
                await self._stop_turn()
            if _only_stop(text):  # "Alexa, stop": the reply has stopped, and there is nothing to ask
                self._voice_cancel(voice.id)
                return {"text": text, "message_id": ""}
            deadline = time.monotonic() + STOP_WAIT_S
            while self.conversation.turn and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            if voice.cancelled or self._voice is not voice:
                raise LanternError("Cancelled.")
        try:  # as if typed by the client that recorded it: with the same note, to fit its screen
            message_id = ""
            if voice.answer:
                prompt = self._question(voice.answer)
                if str(prompt.get("_qid") or "") != voice.part:  # answered by hand meanwhile: not these words' question
                    raise LanternError("That question has already been answered.")
                choice, said = spoken_answer(text, prompt)
                await self.conversation.answer(voice.answer, choice, said)
            else:
                message_id = await self.conversation.send(text, style=self._reply_style(), **self._reply_fit(voice.client))
        except LanternError as exc:
            self._voice_fail(voice, str(exc))
        self._voice = None
        self._voice_sent_at = time.monotonic()
        self.broadcast({"type": "voice", "id": voice.id, "state": "transcript", "text": text, "message_id": message_id})
        return {"text": text, "message_id": message_id}

    async def configure(self, raw: str) -> None:
        """Point the desk at a Hermes (first run, or a corrected address) and start connecting."""
        found = await check_address(raw)
        url = found["url"] or found["tried"][0]  # nothing answered: keep the likeliest and keep trying
        if url == self.cfg.get("url") and self.auth is not None:
            self._wake.set()
            return
        self.cfg["url"] = url
        config.save(self.cfg, self.home)
        self._setup_auth()
        self.bridge.forget_avatars()
        self.conversation.profiles = []
        self.conversation.view = self.conversation._empty_view("default")
        if self.hermes is not None:
            await self.hermes.gateway.close()
        self._restart_attempt()
        self._wake.set()
        self.broadcast(self.snapshot())

    async def _pair_submit(self, url: str, username: str, password: str, remember: bool) -> None:
        """Details typed on a phone: set the address and sign in, as the screen would."""
        found = await check_address(url)
        if not found["url"]:
            raise LanternError("Nothing answers at that address from the desk. Check it, and that the desk is on "
                               "the same network or tailnet as Hermes.")
        await self.configure(found["url"])
        assert self.auth is not None
        await self.auth.sign_in(username, password, remember)
        self._wake.set()

    async def media_bytes(self, media_id: str) -> Tuple[bytes, str]:
        if self.hermes is None:
            raise LanternError("Not connected to Hermes right now.")
        return await self.conversation.media.fetch(self.hermes.http, media_id)

    async def avatar(self, profile: str) -> Optional[Dict[str, Any]]:
        if self.hermes is None or not self.hermes.gateway.connected:
            return None
        return await self.hermes.avatar(profile)

    # -- reading aloud ------------------------------------------------------------------------

    def _read_along(self, message_id: str, text: str, state: str) -> None:
        """Hermes is writing a reply (Conversation.on_writing). With read_aloud on it is spoken from
        its first sentence, while the rest is still being written."""
        reading = self._reading
        if reading is None or reading.message_id != message_id:
            if state in ("over", "stopped") or not text or not self.settings.get("read_aloud"):
                return
            reading = Reading(message_id)
            reading.write(text, whole=state != "writing")
            if not reading.said:
                return  # not a whole sentence yet
            self._start_speaking(reading)
        elif state == "stopped":
            reading.stop.set()
        elif state != "over":
            reading.write(text, whole=state != "writing")
        if state in ("done", "over", "stopped"):
            reading.finish()

    def speak(self, message_id: str) -> str:
        message = next((m for m in self.conversation.view["messages"] if m["id"] == message_id), None)
        if message is None or message.get("role") != "assistant":
            raise LanternError("There is no reply to read aloud.")
        reading = Reading(message_id)
        reading.write(message.get("text") or "", whole=True)
        reading.finish()
        if not reading.said:
            raise LanternError("That reply has nothing to read aloud.")
        self._start_speaking(reading)
        return reading.id

    async def _voices(self, wanted: Optional[str]) -> Dict[str, Any]:
        """The voices Hermes's speech can use, and with ``wanted`` a change to one. One value of
        Hermes's configuration is written, from the desk's own list, and nothing else of it is told."""
        assert self.hermes is not None
        profile = str(self.conversation.view.get("profile") or "")
        path, now, choices = voices.of((await self.hermes.config(profile)).get("tts"))
        if wanted is None:
            return {"now": now, "voices": choices, "speech_speed": self.settings.get("speech_speed"),
                    "speech_volume": self.settings.get("speech_volume")}
        if wanted not in choices:
            raise LanternError(f"That is not one of the voices here: {', '.join(choices)}. Nothing was changed.")
        await self.hermes.set_config({"tts": {path: {"voice": wanted}}}, profile)
        log.info("Hermes changed its voice from %s to %s", now or "its default", wanted)
        self.broadcast({"type": "notice", "text": f"Hermes changed its voice to {wanted}.", "level": "info", "ttl_s": 6})
        return {"voice": wanted, "before": now, "from": "your next reply"}

    def _start_speaking(self, reading: Reading) -> None:
        self._stop_speaking()
        self._reading = reading
        task = asyncio.ensure_future(self._speak(reading))
        self._speaking.add(task)
        task.add_done_callback(self._speaking.discard)

    def _stop_speaking(self) -> None:
        # Kept, so that the rest of a reply still being written is not read out after all.
        if self._reading is not None:
            self._reading.stop.set()

    async def _speak(self, reading: Reading) -> None:
        assert self.hermes is not None
        started = False
        reason, error = "done", ""
        begun = time.monotonic()
        about = {"id": reading.id, "message_id": reading.message_id}

        async def on_start(rate: int) -> None:
            nonlocal started
            if not started and not reading.stop.is_set():
                started = True
                log.info("reading aloud: first sound %.2f s after the first sentence%s", time.monotonic() - begun,
                         "" if reading.over.is_set() else ", with Hermes still writing")
                self.broadcast({"type": "speech.start", **about, "sample_rate": rate})

        async def on_audio(data: bytes) -> None:
            if started and not reading.stop.is_set():
                self._broadcast_binary(data)

        profile = str(self.conversation.view.get("profile") or "")
        try:
            try:
                await self.hermes.speak_stream(reading.parts, on_start, on_audio, reading.stop, profile=profile)
            except SpeechFallback:
                # This voice cannot stream: wait for the last word, fetch the whole clip and let the
                # screen play it.
                await _first(reading.over, reading.stop)
                if not reading.stop.is_set():
                    clip = await self.hermes.speak_once("".join(reading.said).strip(), profile=profile)
                if not reading.stop.is_set():
                    media = self.conversation.media.add_bytes(_data_url_bytes(str(clip.get("data_url") or "")),
                                                              str(clip.get("mime_type") or "audio/mpeg"))
                    started = True
                    self.broadcast({"type": "speech.clip", **about, "url": media["url"]})
            if reading.stop.is_set():
                reason = "stopped"
        except Exception as exc:
            reason, error = "error", _explain(exc)[0]
            log.info("speaking failed: %s", exc)
        finally:
            if not started and reason != "stopped":
                self.broadcast({"type": "speech.start", **about, "sample_rate": 24000})
            self.broadcast({"type": "speech.end", "id": reading.id, "reason": reason, **({"error": error} if error else {})})
            self._features_changed()


async def _first(*events: asyncio.Event) -> None:
    """Until one of ``events`` is set."""
    waits = [asyncio.ensure_future(e.wait()) for e in events]
    try:
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waits:
            w.cancel()


def _data_url_bytes(data_url: str) -> bytes:
    import base64

    head, _, body = data_url.partition(",")
    if not body:
        raise LanternError("Hermes sent no audio.")
    return base64.b64decode(body) if ";base64" in head else body.encode()


def spoken_answer(text: str, prompt: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """What was said, as ``(choice, text)`` for ``Conversation.answer``: one of the question's choices
    when it names exactly one, else the words themselves where the question takes them."""
    def plain(s: str) -> str:
        return " ".join(re.findall(r"\w+", s.lower().replace("'", "")))

    said = plain(text)
    choices = [str(c["id"]) for c in prompt.get("choices") or []]
    exact = [c for c in choices if plain(c) == said]
    if len(exact) == 1:
        return exact[0], None
    if prompt.get("free_text") or not choices:
        return None, text  # Hermes makes better sense of "the second one" or "not Tuesday" than this can
    named = [c for c in choices if plain(c) and f" {plain(c)} " in f" {said} "]
    if len(named) == 1 and not re.search(r"\b(no|not|dont|isnt|neither)\b", said.replace(plain(named[0]), "")):
        return named[0], None
    raise LanternError("That wasn't one of the answers. Say one as it is written.")


def _explain(exc: BaseException) -> Tuple[str, str]:
    """A sentence for the screen, and the technical detail."""
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    if isinstance(exc, LanternError):
        return str(exc), ""
    if isinstance(exc, ConnectionError) or "cannot reach" in str(exc):
        return "Can't reach Hermes. Check the network and that Hermes is running.", detail
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "Hermes took too long to answer.", detail
    name = type(exc).__name__
    if "InvalidStatus" in name or "InvalidHandshake" in name:
        return "Hermes refused the connection.", detail
    if "ConnectionClosed" in name:
        return "The connection to Hermes dropped.", detail
    if isinstance(exc, OSError):
        return "Can't reach Hermes. Check the network and that Hermes is running.", detail
    return "Something went wrong talking to Hermes.", detail


def _probe(url: str) -> Optional[Dict[str, Any]]:
    """``{"version": ...}`` when a Hermes dashboard answers at ``url``, else None."""
    from . import net

    net.install()
    try:
        with urllib.request.urlopen(url + "/api/status", timeout=4) as response:
            body = json.loads(response.read(65536) or b"null")
            if not isinstance(body, dict):
                return None
            return {"version": str(body.get("version") or body.get("hermes_version") or "")}
    except urllib.error.HTTPError as exc:
        return {"version": ""} if exc.code in (401, 403) else None
    except Exception:
        return None


async def check_address(raw: str) -> Dict[str, Any]:
    """Try every likely URL for what was typed, together, and keep the likeliest that answers.

    ``{"url", "version", "tried", "insecure"}``; ``url`` is None when nothing answered.
    """
    try:
        tried = address.candidates(raw)
    except ValueError as exc:
        raise LanternError(str(exc)) from None
    loop = asyncio.get_running_loop()
    answers = await asyncio.gather(*(loop.run_in_executor(None, _probe, u) for u in tried))
    for url, answer in zip(tried, answers):
        if answer is not None:
            return {"url": url, "version": answer["version"], "tried": tried, "insecure": address.needs_warning(url)}
    return {"url": None, "version": "", "tried": tried, "insecure": address.needs_warning(tried[0])}


async def _socket_alive(path: Path) -> bool:
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), 1)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True
