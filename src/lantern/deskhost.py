"""The desk offering itself to Hermes: its MCP server, adding it to Hermes, and what the tools do.

As soon as the desk is signed in, it makes sure each Hermes profile lists it as an MCP server
(``lantern-desk``), checks Hermes can reach it, and asks Hermes to reload its MCP servers once so
open chats get the tools straight away. When everything is already in place nothing is changed
(no reload, no lost prompt cache): reconnecting is instant.

Hermes has to be able to reach the desk: over Tailscale (the desk's tailnet name) or the home
network. ``LANTERN_MCP_URL`` overrides the address the desk gives Hermes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import config, theme as theme_mod
from .errors import LanternError
from .mcp import PATH, PORT, McpServer
from .widgets import TYPES, WidgetError, Widgets

log = logging.getLogger("lantern.deskhost")

SERVER_NAME = "lantern-desk"
SCREEN_ANSWERS_S = 0.4  # after widgets change, how long the screen has to say which of them show
# Tools that act through the service (service.py's desk_control): the screen, chats, settings.
CONTROL_TOOLS = ("lock_screen", "change_settings", "restore_defaults", "new_chat", "list_chats", "open_chat",
                 "list_fonts", "install_font", "list_voices", "change_voice")


def tailnet_name() -> str:
    """This machine's Tailscale name (``lantern.tail1234.ts.net``), or "" without Tailscale."""
    if not shutil.which("tailscale"):
        return ""
    try:
        out = subprocess.run(["tailscale", "status", "--json", "--self=true", "--peers=false"], capture_output=True,
                             text=True, timeout=5).stdout
        return str((json.loads(out).get("Self") or {}).get("DNSName") or "").rstrip(".")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def desk_url(port: int) -> str:
    """The address Hermes should use to reach this desk's MCP server."""
    if os.environ.get("LANTERN_MCP_URL"):
        return os.environ["LANTERN_MCP_URL"]
    if os.environ.get("LANTERN_MCP_HOST"):  # a fixed host name or address, with whatever port is in use
        return f"http://{os.environ['LANTERN_MCP_HOST']}:{port}{PATH}"
    name = tailnet_name()
    if name:
        return f"http://{name}:{port}{PATH}"
    from .pairing import addresses

    found = addresses()
    return f"http://{found[0]}:{port}{PATH}" if found else ""


class DeskHost:
    """Owns the MCP server, the widgets and the theme, and keeps Hermes pointed at the desk."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None], port: Optional[int] = None):
        self.home, self.emit = home, emit
        self.port = int(os.environ.get("LANTERN_MCP_PORT") or (PORT if port is None else port))
        state = config.read_json(home / "mcp.json", {}) or {}
        self.token = str(state.get("token") or "") or secrets.token_urlsafe(32)
        self.registered: Dict[str, str] = dict(state.get("registered") or {})  # profile -> url Hermes has
        if not state.get("token"):
            self._save()
        self.widgets = Widgets(home, emit)
        self.hermes_theme = theme_mod.load(home)  # the colours Hermes chose, over the look
        self.look: Dict[str, Any] = {}             # the look settings.toml's colours names
        self.widgets.styles = dict(self.theme.get("widgets") or {})
        self.server: Optional[McpServer] = None
        self.status: Dict[str, Any] = {"state": "off", "url": "", "error": "", "calls": 0}
        self.last_used = 0.0          # when someone last did something on the desk
        self.screen = "chat"          # what the screen is showing: chat or lock
        # look_at_screen: the service's picture of the screen, with its own checks (None: no screen)
        self.screen_picture: Optional[Callable[[], Awaitable[Any]]] = None
        # CONTROL_TOOLS, done by the service with its own checks; and what desk_status adds from it
        # What the screen in use says it can draw, and which widgets it is showing (None: no screen
        # has said, because none is connected or it is older than this)
        self.screen_widgets: Callable[[], Optional[Dict[str, Any]]] = lambda: None
        self.control: Optional[Callable[[str, Dict[str, Any]], Awaitable[Any]]] = None
        self.details: Optional[Callable[[], Dict[str, Any]]] = None

    def _save(self) -> None:
        config.write_private(self.home / "mcp.json",
                             json.dumps({"token": self.token, "registered": self.registered}, indent=1) + "\n")

    def _status(self, **changes: Any) -> None:
        self.status.update(changes)
        if self.server is not None:
            self.status["calls"] = self.server.calls
        self.emit({"type": "mcp", "mcp": dict(self.status)})

    # -- the server ------------------------------------------------------------------------

    async def start(self) -> None:
        self.widgets.start()
        if self.server is None:
            self.server = McpServer(self.token, self.call, port=self.port)
            try:
                await self.server.start()
            except OSError as exc:
                self.server = None
                self._status(state="error", error=f"The desk could not open port {self.port} for Hermes: {exc.strerror or exc}")
                return
            self.status["url"] = desk_url(self.server.bound_port)

    async def stop(self) -> None:
        self.widgets.stop()
        if self.server is not None:
            await self.server.stop()
            self.server = None

    # -- telling Hermes about the desk ------------------------------------------------------

    async def register(self, hermes, profiles: List[str]) -> None:
        """Make sure every profile has the desk among its MCP servers, then reload once if anything changed."""
        if self.server is None:
            return
        url = self.status.get("url") or desk_url(self.server.bound_port)
        if not url:
            self._status(state="unreachable", error="The desk has no address Hermes could reach.")
            return
        changed = False
        try:
            for profile in profiles:
                rows = await hermes.mcp_servers(profile)
                mine = next((r for r in rows if r.get("name") == SERVER_NAME), None)
                if mine and mine.get("url") == url and self.registered.get(profile) == url and mine.get("enabled", True):
                    continue
                self._status(state="registering", url=url, error="")
                if mine:
                    await hermes.remove_mcp_server(profile, SERVER_NAME)
                await hermes.add_mcp_server(profile, SERVER_NAME, url, self.token)
                self.registered[profile] = url
                self._save()
                changed = True
            test = await hermes.test_mcp_server(profiles[0] if profiles else "default", SERVER_NAME)
            if not test.get("ok"):
                self._status(state="unreachable", url=url,
                             error=f"Hermes cannot reach the desk at {url}: {test.get('error') or 'no answer'}")
                return
            if changed:
                await hermes.reload_mcp()
            self._status(state="connected", url=url, error="", tools=len(test.get("tools") or []))
        except LanternError as exc:
            self._status(state="error", url=url, error=str(exc))

    async def unregister(self, hermes, profiles: List[str]) -> None:
        for profile in profiles:
            try:
                await hermes.remove_mcp_server(profile, SERVER_NAME)
            except LanternError as exc:
                log.info("removing the desk from %s: %s", profile, exc)
        self.registered = {}
        self._save()
        try:
            await hermes.reload_mcp()
        except LanternError:
            pass

    # -- what Hermes's tools do --------------------------------------------------------------

    async def call(self, name: str, args: Dict[str, Any]) -> Tuple[Any, bool]:
        try:
            if name == "look_at_screen":
                if self.screen_picture is None:
                    return "This desk cannot show Hermes its screen.", True
                return await self.screen_picture(), False
            if name in CONTROL_TOOLS:
                if self.control is None:
                    return "This desk cannot do that.", True
                return await self.control(name, args), False
            if name in ("set_widgets", "put_widget"):
                self._check_drawn(args.get("widgets") if name == "set_widgets" else [args.get("widget")])
            result = self._call(name, args)
            if name in ("set_widgets", "put_widget", "update_widget_data"):
                await asyncio.sleep(SCREEN_ANSWERS_S)  # long enough for the screen to lay them out and say
                result["on_screen"] = self._on_screen()
            if name == "desk_status" and self.details is not None:
                result.update(self.details())
            return result, False
        except LanternError as exc:  # WidgetError and ThemeError are ones too
            return str(exc), True

    def _check_drawn(self, raw: Any) -> None:
        """Refuses a type of widget the screen in use has no drawing for, before anything changes."""
        said = self.screen_widgets()
        for w in raw if said and isinstance(raw, list) else []:
            kind = w.get("type") if isinstance(w, dict) else None
            if kind in TYPES and kind not in said["draws"]:
                raise WidgetError(f"The desk's screen cannot draw a {kind} widget (its software may need an update). "
                                  f"It draws: {', '.join(said['draws'])}. Nothing was changed.")

    def _on_screen(self) -> Dict[str, Any]:
        """What the lock screen makes of the widgets, for Hermes: it cannot look at the lock screen."""
        said = self.screen_widgets()
        ids = [w["id"] for w in self.widgets.items]
        if said is None:
            return {"note": "No screen has said which widgets it can draw: it may be off, or need an update. "
                            "Tell the owner that you cannot be sure these show."}
        shown = [i for i in ids if i in said["shown"]]
        out: Dict[str, Any] = {"showing": shown, "not_showing": [i for i in ids if i not in shown],
                               "cut_short": [i for i in shown if i in said["cut"]]}
        if out["not_showing"] or out["cut_short"]:
            out["note"] = ("Widgets show in order until the screen is full. Put the most useful first, and use fewer "
                           "or shorter parts in the rest.")
            if self.widgets.files:
                out["note"] += " The owner's own widgets come before yours."
        return out

    def _call(self, name: str, args: Dict[str, Any]) -> Any:
        if name == "desk_status":
            idle = time.time() - self.last_used if self.last_used else None
            return {"device": "Lantern desk",
                    "screen": self.screen,
                    "someone_there": idle is not None and idle < 300,
                    "last_used_seconds_ago": None if idle is None else int(idle),
                    "widgets": self.widgets.definitions(), "on_screen": self._on_screen(), "theme": self.theme or {"preset": "lantern"},
                    "limits": {"widgets": 8, "fetching_widgets": 6, "fetch_every_s_at_least": 300}}
        if name == "set_widgets":
            return {"widgets": self.widgets.set_all(args.get("widgets"))}
        if name == "put_widget":
            return {"widget": self.widgets.upsert(args.get("widget"))}
        if name == "update_widget_data":
            return {"widget": self.widgets.update_data(str(args.get("id") or ""), args.get("data"))}
        if name == "remove_widget":
            wid = str(args.get("id") or "")
            if not self.widgets.remove(wid):
                raise WidgetError(f"There is no widget {wid!r}.")
            return {"removed": wid}
        if name == "set_theme":
            self.set_theme(theme_mod.clean_theme(args))
            return {"theme": self.theme}
        if name == "reset_theme":
            self.set_theme({})
            return {"theme": self.theme or {"preset": "lantern"}}
        if name == "show_notice":
            text = str(args.get("text") or "").strip()[:200]
            if not text:
                raise WidgetError("text is required.")
            seconds = args.get("seconds") if isinstance(args.get("seconds"), (int, float)) else 12
            level = args.get("level") if args.get("level") in ("info", "warning") else "info"
            self.emit({"type": "notice", "text": text, "level": level, "ttl_s": max(3, min(float(seconds), 120))})
            return {"shown": text}
        raise WidgetError(f"Unknown tool {name}.")

    @property
    def theme(self) -> Dict[str, Any]:
        """The colours the desk shows, and who chose them: Hermes, if it chose some, else the
        look in settings.toml. {} is the desk's own look."""
        if self.hermes_theme:
            return {**self.hermes_theme, "from": "hermes"}
        return {**self.look, "from": "settings"} if self.look else {}

    def set_theme(self, value: Dict[str, Any]) -> None:
        """Hermes's colours; {} puts the look back, and takes away the colours Hermes gave widgets."""
        self.hermes_theme = value
        theme_mod.save(self.home, value)
        if not value:
            self.widgets.drop_styles()
        self.emit({"type": "theme", "theme": self.theme})
        self.widgets.restyle(self.theme.get("widgets") or {})

    def set_look(self, look: Dict[str, Any], chosen: bool = False) -> None:
        """The look from settings.toml. ``chosen``: the person has just picked it, so it goes over
        Hermes's colours, which are dropped (the last one to choose wins)."""
        before = self.theme
        self.look = look
        if chosen:
            self.widgets.drop_styles()
            if self.hermes_theme:
                self.hermes_theme = {}
                theme_mod.save(self.home, {})
        if self.theme != before:
            self.emit({"type": "theme", "theme": self.theme})
        self.widgets.restyle(self.theme.get("widgets") or {})
