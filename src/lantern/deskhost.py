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
import copy
import ipaddress
import json
import logging
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import config, guide, mcp, scenes as scenes_mod, theme as theme_mod
from .changes import Changes
from .deskfiles import DESK, DeskFiles, FileError, clean_background
from .errors import LanternError
from .mcp import PATH, PORT, McpServer
from .widgets import TYPES, WidgetError, Widgets

log = logging.getLogger("lantern.deskhost")

SERVER_NAME = "lantern-desk"
SCREEN_ANSWERS_S = 0.4  # after widgets change, how long the screen has to say which of them show
# Tools that act through the service (service.py's desk_control): the screen, chats, settings.
CONTROL_TOOLS = ("lock_screen", "change_settings", "restore_defaults", "new_chat", "list_chats", "open_chat",
                 "list_fonts", "install_font", "list_voices", "change_voice")
# Tools whose changes are remembered. New values for a widget are not: a scheduled job sends those
# all day, and undoing one would only show old news.
RECORDED = frozenset({"set_widgets", "put_widget", "remove_widget", "set_theme", "reset_theme", "change_settings",
                      "restore_defaults", "install_font", "set_scene", "show_scene", "set_background", "add_picture",
                      "write_file", "delete_file"})
# Tools about the desk's files (deskfiles.py), pictures and scenes, done here.
FILE_TOOLS = frozenset({"list_files", "read_file", "write_file", "delete_file", "set_background", "add_picture",
                        "set_scene", "show_scene", "preview_scene"})


_TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _tailscale() -> Dict[str, Any]:
    """What Tailscale says of itself; {} without it, or while it cannot say."""
    if not shutil.which("tailscale"):
        return {}
    try:
        out = subprocess.run(["tailscale", "status", "--json", "--self=true", "--peers=false"], capture_output=True,
                             text=True, timeout=5).stdout
        said = json.loads(out)
        return said if isinstance(said, dict) else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def tailnet_name() -> str:
    """This machine's Tailscale name (``lantern.tail1234.ts.net``), or "" without Tailscale."""
    return str((_tailscale().get("Self") or {}).get("DNSName") or "").rstrip(".")


def on_tailnet(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return any((mapped or ip) in net for net in _TAILNET)


def _near(address: str) -> bool:
    """Whether a caller is on the tailnet or this machine: checked as well as where the port is open,
    because Linux answers for its tailnet address on every network it is on."""
    try:
        return on_tailnet(address) or ipaddress.ip_address(address.partition("%")[0]).is_loopback
    except ValueError:
        return False


def tailnet_addresses() -> List[str]:
    """This machine's addresses on the tailnet, while Tailscale is up."""
    said = _tailscale()
    if said.get("BackendState") != "Running":
        return []
    return [a for a in map(str, (said.get("Self") or {}).get("TailscaleIPs") or []) if on_tailnet(a)]


def _words(name: str, args: Dict[str, Any]) -> str:
    """A few words on a change, for the list of them: names only, never a widget's contents."""
    scene, widget, changes = args.get("scene"), args.get("widget"), args.get("changes")
    about = args.get("path") or args.get("picture") or args.get("name") or args.get("id") or args.get("preset") or (
        (isinstance(scene, dict) and scene.get("name")) or (isinstance(widget, dict) and widget.get("id")) or
        (isinstance(changes, dict) and ", ".join(map(str, changes))) or "")
    return f"{name.replace('_', ' ')} {about}".strip()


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
        self.tools_seen = str(state.get("tools") or "")  # which version of the tools Hermes last read
        self.registered: Dict[str, str] = dict(state.get("registered") or {})  # profile -> url Hermes has
        if not state.get("token"):
            self._save()
        self.widgets = Widgets(home, emit)
        self.scene_trouble = ""  # why the scene's program stopped, for desk_status
        self.scenes = scenes_mod.Scenes(home, emit, lambda: self.allowed("programs"))
        self.changes = Changes(home)
        self.rule_look: Optional[Dict[str, Any]] = None  # a rule's look, over all else while it holds
        self._rule_look_seen: Any = None
        self.hermes_theme = theme_mod.load(home)  # the colours Hermes chose, over the look
        self.look: Dict[str, Any] = {}             # the look settings.toml's colours names
        self.widgets.styles = dict(self.theme.get("widgets") or {})
        self.files = DeskFiles(home, emit, self.scenes, self._rule_look)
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
        # The rest is the service's too: a scene drawn off screen, a public picture fetched, and the
        # settings in settings.toml Hermes may change (read, and put back; None: the default).
        self.scene_picture: Optional[Callable[..., Awaitable[Any]]] = None
        self.fetch_picture: Optional[Callable[[str], Awaitable[bytes]]] = None
        self.host_picture: Optional[Callable[[str], Awaitable[bytes]]] = None  # a file on Hermes's machine
        self.settings_now: Callable[[], Dict[str, Any]] = dict
        self.settings_back: Optional[Callable[[Dict[str, Any]], Awaitable[Any]]] = None

    def _save(self) -> None:
        config.write_private(self.home / "mcp.json",
                             json.dumps({"token": self.token, "registered": self.registered, "tools": self.tools_seen},
                                        indent=1) + "\n")

    def _status(self, **changes: Any) -> None:
        self.status.update(changes)
        if self.server is not None:
            self.status["calls"] = self.server.calls
        self.emit({"type": "mcp", "mcp": dict(self.status)})

    # -- the server ------------------------------------------------------------------------

    async def start(self) -> None:
        self.widgets.start()
        if self.server is None:
            hosts: List[str] = ["0.0.0.0"]
            close = self._setting("hermes_from") == "tailscale" and not os.environ.get("LANTERN_MCP_HOST")
            if close:
                hosts = await asyncio.to_thread(tailnet_addresses)
                if not hosts:  # never opened wider instead: the service tries again as it reaches Hermes
                    log.warning("Tailscale is not up, so Hermes cannot reach the desk's tools (hermes_from in settings.toml)")
                    self._status(state="error", error="Tailscale is not up, and Hermes may reach the desk only over it. For "
                                                      "a Hermes on the home network: lantern config set hermes_from=anywhere")
                    return
                hosts.append("127.0.0.1")
            self.server = McpServer(self.token, self.call, host=hosts, port=self.port, allowed=self.allowed,
                                    near=_near if close else lambda peer: True)
            try:
                await self.server.start()
            except OSError as exc:
                self.server = None
                self._status(state="error", error=f"The desk could not open port {self.port} for Hermes: {exc.strerror or exc}")
                return
            self.status["url"] = desk_url(self.server.bound_port)

    def _setting(self, key: str) -> Any:
        """One of settings.toml's own settings, as the file has it now."""
        values, _ = config.read_settings_file(config.settings_path(self.home))
        return values.get(key, config.FILE_DEFAULTS[key])

    def allowed(self, group: str) -> bool:
        return group in self._setting("hermes_may")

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
            if changed or self.tools_seen != mcp.signature():  # new here, or the desk was updated
                await hermes.reload_mcp()
                self.tools_seen = mcp.signature()
                self._save()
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
        """A tool, with what it changed remembered so that it can be undone."""
        before = self._parts() if name in RECORDED else {}
        value, failed = await self._do(name, args)
        if before and not failed:
            self.changes.add(name, _words(name, args), before, self._parts())
        return value, failed

    def _parts(self) -> Dict[str, Any]:
        """Everything about the desk that Hermes can change and undo, part by part."""
        return {"widgets": copy.deepcopy(self.widgets.items), "theme": dict(self.hermes_theme),
                **{f"file {path}": text for path, text in self.files.texts().items()},
                **{f"picture {name}": kept for name, kept in self.scenes.digests().items()},
                **{f"setting {key}": value for key, value in self.settings_now().items()}}

    def _needs(self, part: str) -> str:
        """The group in hermes_may that a part of the desk, or a file, comes under."""
        if part == "theme" or part.startswith("file themes/"):
            return "look"
        return "widgets" if part == "widgets" else "settings" if part.startswith("setting ") else "scenes"

    def _may(self, group: str) -> None:
        if not self.allowed(group):
            raise LanternError(f"The desk's owner has not allowed this ({group} in hermes_may, in settings.toml). "
                               "Nothing was changed.")

    async def undo(self, wanted: Any = None, owner: bool = True) -> Dict[str, Any]:
        """Put back what one of Hermes's changes touched. Hermes may only where it may change it, and
        not over what someone else has changed since; the owner may, and their edit is kept beside it."""
        entry = self.changes.find(wanted)
        before = self.changes.before(entry)
        edited = [p[5:] for p in self.changes.edited(entry, self._parts()) if p.startswith("file ")]
        files = {part[5:]: text for part, text in before.items() if part.startswith("file ")}
        if not owner:
            for part in before:
                self._may(self._needs(part))
            if edited:
                raise LanternError(f"{', '.join(edited)} has been changed since by someone else, most likely the owner, so it "
                                   "was left as it is. Ask them; or read_file it and change only what they want changed.")
            for path, text in files.items():
                if text and path.startswith("scenes/") and not self.allowed("programs") and "program" in text:
                    self.files.check(path, text, False)
        pictures = {part[8:]: kept for part, kept in before.items() if part.startswith("picture ")}
        gone_for_good = [name for name, kept in pictures.items() if not self.scenes.aside(kept)]
        if gone_for_good:
            raise LanternError(f"The desk no longer has the picture {', '.join(gone_for_good)} as it was. Send it again with add_picture.")
        for path in edited:
            self.files.keep_beside(path)
        for name, kept in pictures.items():
            self.scenes.bring_back(name, kept)
        for path, text in files.items():
            self.files.put(path, text, show=False)
        if files or pictures:
            self.files.tick()
        settings = {k.partition(" ")[2]: v for k, v in before.items() if k.startswith("setting ")}
        if settings and self.settings_back is not None:
            await self.settings_back(settings)
        widgets = before.get("widgets", copy.deepcopy(self.widgets.items))
        if "theme" in before:
            self.set_theme(before["theme"])  # none at all also takes the widgets' own colours
        if "theme" in before or "widgets" in before:
            self.widgets.put_back(widgets)
        gone = self.changes.forget_from(entry)
        return {"undone": {"id": entry["id"], "tool": entry["tool"], "what": entry["what"]}, "put_back": sorted(before),
                **({"undone_with_it": gone} if gone else {}),
                **({"kept_beside": [f"{path}.before-undo" for path in edited]} if edited else {})}

    async def _file_tool(self, name: str, args: Dict[str, Any]) -> Any:
        files, scenes, wanted, programs = self.files, self.scenes, str(args.get("name") or ""), self.allowed("programs")
        if name == "list_files":
            return files.list()
        if name in ("read_file", "write_file", "delete_file"):
            path = args.get("path")
            if name == "read_file":
                return files.read(path)
            self._may(self._needs(f"file {path}"))
            if name == "delete_file":
                return {**files.delete(path), "showing": files.showing()}
            checked = files.check(path, args.get("text"), programs)
            if path == DESK and any(r.get("look") for r in checked["rules"]):
                self._may("look")
            if args.get("check_only") is True:
                return {"ok": True, "path": path, "note": "It would do. Nothing was changed."}
            return {**files.write(path, args["text"], programs, args.get("was")), "showing": files.showing()}
        if name == "set_background":
            files.set_chat({k: v for k, v in args.items() if v is not None} if args.get("picture") else None)
            return {"showing": files.showing()}
        if name == "set_scene":
            raw = args.get("scene")
            if not isinstance(raw, dict):
                raise LanternError("scene is an object.")
            self.scene_trouble = ""
            files.set_scene(raw, programs)
            return {"showing": files.showing(), "saved": sorted(scenes.saved)}
        if name == "show_scene":
            if not programs and any(la["type"] == "program" for la in scenes.saved.get(wanted, {}).get("layers", ())):
                raise LanternError("That scene has a program, and the desk's owner has not allowed programs.")
            files.set_lock(wanted)
            return {"showing": files.showing(), "saved": sorted(scenes.saved)}
        if name == "preview_scene":
            return await self._preview(args, wanted, programs)
        given = [k for k in ("url", "file", "data") if args.get(k) is not None]
        if len(given) != 1:
            raise LanternError("Give one of file (a path on your machine), url or data.")
        fetch = {"url": self.fetch_picture, "file": self.host_picture}.get(given[0])
        if given[0] == "data":
            data = scenes_mod.decode_picture(args["data"])
        elif fetch is not None:
            data = await fetch(str(args[given[0]]))
        else:
            raise LanternError("This desk cannot fetch pictures.")
        added = scenes.add_picture(wanted, data)
        files.tick()  # it may be on show already
        return {"picture": added, "next": "set_background puts it behind the chat; a scene's picture layer, on the lock screen."}

    async def _preview(self, args: Dict[str, Any], wanted: str, programs: bool) -> Any:
        raw, text, background = args.get("scene"), args.get("text"), args.get("background")
        if self.scene_picture is None:
            raise LanternError("This desk cannot draw a preview.")
        if background is not None:
            checked = self.files.with_url(clean_background(background, "background"))
            if checked is None:
                raise LanternError("background needs the name of a picture that is there. Send it with add_picture first.")
            return await self.scene_picture(None, [0.0], checked)
        if text is not None:
            scene = self.files.check(f"scenes/{wanted or 'preview'}.toml", text, programs)
        elif raw is None and wanted not in self.scenes.saved:
            raise LanternError("Give scene, text (a scene as TOML), background, or the name of a saved scene.")
        else:
            scene = scenes_mod.clean_scene(raw if raw is not None else self.scenes.saved[wanted], programs)
        self.scenes.pictures_there(scene)
        at = args.get("at") or [0, 1, 2, 3]
        if not isinstance(at, list) or len(at) > 4 or not all(
                isinstance(t, (int, float)) and not isinstance(t, bool) and 0 <= t <= 3600 for t in at):
            raise LanternError("at is up to 4 times in seconds, from 0 to 3600.")
        return await self.scene_picture(scene, [float(t) for t in at])

    async def _do(self, name: str, args: Dict[str, Any]) -> Tuple[Any, bool]:
        try:
            if name == "desk_guide":
                topic = str(args.get("topic") or "start")
                if topic not in guide.TOPICS:
                    raise LanternError(f"The topics are {', '.join(guide.TOPICS)}.")
                return guide.TOPICS[topic], False
            if name in FILE_TOOLS:
                try:
                    return await self._file_tool(name, args), False
                except (scenes_mod.SceneError, FileError, theme_mod.ThemeError) as exc:
                    # Said in full, and where the format is: most of these are a field to put right.
                    topic = "look" if isinstance(exc, theme_mod.ThemeError) else \
                        "scene" if isinstance(exc, scenes_mod.SceneError) else "files"
                    return f"{exc} Nothing was changed. (desk_guide, topic {topic}, has the format.)", True
            if name == "list_changes":
                limit = args.get("limit") if isinstance(args.get("limit"), int) else 20
                return {"changes": self.changes.public(limit)}, False
            if name == "undo_change":
                return await self.undo(args.get("id"), owner=False), False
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
        return out

    def _call(self, name: str, args: Dict[str, Any]) -> Any:
        if name == "desk_status":
            idle = time.time() - self.last_used if self.last_used else None
            return {"device": "Lantern desk",
                    "screen": self.screen,
                    "someone_there": idle is not None and idle < 300,
                    "last_used_seconds_ago": None if idle is None else int(idle),
                    "widgets": self.widgets.definitions(), "on_screen": self._on_screen(), "theme": self.theme or {"preset": "lantern"},
                    "scene": {**self.files.showing(), "saved": sorted(self.scenes.saved),
                              **({"program_stopped": self.scene_trouble} if self.scene_trouble else {})},
                    "you_may_use": list(self._setting("hermes_may")),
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
        look in settings.toml. {} is the desk's own look. A rule in desk.toml goes over both."""
        if self.rule_look is not None:
            return {**self.rule_look, "from": "rule"} if self.rule_look else {}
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

    def _rule_look(self, name: Optional[str]) -> None:
        """The look a rule wants now (None: no rule does), read again when its file changes."""
        path = theme_mod.look_file(name, self.home) if name else None
        seen = (name, path and path.stat().st_mtime_ns)
        if seen == self._rule_look_seen:
            return
        self._rule_look_seen = seen
        look, problem = theme_mod.load_look(name, self.home) if name else (None, "")
        if problem:
            log.warning("%s", problem)
            look = None
        if look != self.rule_look:
            self.rule_look = look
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
