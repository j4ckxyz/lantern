"""The desk as an MCP server, so Hermes can see it and change what it shows.

Hermes connects to this over the network (Tailscale or the home network) as it does to any MCP
server with a URL: Streamable HTTP, JSON-RPC 2.0 in POST bodies, answered with plain JSON. The desk
adds itself to Hermes's MCP servers as soon as it is signed in (``dashboard.py``), with a bearer
token only the two of them know.

It is deliberately small: no server-sent events (a GET is refused, which the transport allows),
and tools only. Requests that carry an ``Origin`` header are refused, so no web page in a browser
can reach it; Hermes's MCP client does not send one.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple, Union

from . import __version__, guide, parts, scenes

log = logging.getLogger("lantern.mcp")

PORT = 8771
PATH = "/mcp"
VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_BODY = 3_000_000  # a picture for add_picture, as base64
CALLS_A_MINUTE, CALLS_AT_ONCE = 120, 60
IDLE_S = 120

ToolHandler = Callable[[str, Dict[str, Any]], Awaitable[Tuple[Any, bool]]]


class Picture:
    """A tool's answer that is a picture (look_at_screen), with a sentence about it."""

    def __init__(self, data: bytes, mime: str = "image/png", note: str = ""):
        self.data, self.mime, self.note = data, mime, note

INSTRUCTIONS = (
    "This is the owner's Lantern: a small desk device with a screen that talks to you. "
    "Messages typed or spoken on it end with a note in brackets, \"Sent from my Lantern desk\", saying how long to answer; follow it for that message only. "
    "When the owner is away from the conversation the desk shows a lock screen: a clock and up to "
    "8 widgets you define as JSON with these tools (weather, clocks in other time zones, an inbox count, a "
    "short list, or a custom one you design yourself). When the owner wants a widget the ready-made types do not "
    "cover, design a custom one with put_widget: never change Lantern's code or its repository for a widget. Widgets can fetch their own data from a public JSON address, or you can push "
    "new values with update_widget_data (for example from a scheduled job). How the desk "
    "looks is as open as a Linux desktop: colours, a picture behind the chat, and anything you can draw on the lock "
    "screen (pixel art, animation, wallpapers, the cover of what is playing), kept in files you can read and write "
    "(desk.toml, scenes, themes) with rules by time, day or music. When the owner asks for a look no tool is named "
    "after, do not say it cannot be done: call desk_guide first, which says how to compose it. Nothing you change "
    "there can break the desk: every file is checked, and list_changes and undo_change put it back. You can also do for the owner what they could do on the desk's keyboard: lock "
    "the screen, start or open a chat, change its settings (text size, theme, look, sleep times and more) "
    "and put them back. Call desk_status first: it lists each setting you may change, its value and its "
    "default. The owner keeps a few things to themselves, and the desk refuses them whatever you send: "
    "unlocking it, the lock's timing, answering approvals, which tools you have, where voice goes, its "
    "hardware set-up, and its secrets. If the owner has allowed it, look_at_screen gives you a picture of "
    "what the desk shows.")

_WIDGET_HELP = (
    "The ready-made types come first; for anything else use type custom and design it here, with no change to "
    "Lantern's code or repository. "
    "A widget is an object: id (lower-case, unique), type, title, size ('small' or 'wide'), and by type: "
    "clock: zone (an IANA time zone such as 'Asia/Tokyo'); "
    "weather: latitude, longitude, units ('C' or 'F'), fetched by the desk from Open-Meteo; "
    "stat: data {value, unit, caption, trend: up|down|flat}; "
    "text: data {text} (up to 280 characters); "
    "list: data {items: [{text, detail}]} (up to 6); "
    "progress: data {value 0 to 1, caption}; "
    "system: this computer's CPU, memory and storage, filled in by the desk every 10 seconds (no data or source); "
    "image: a tiny picture pushed by you, not fetched: data {cols, rows (each 1 to 64, cols times rows at "
    "most 1024), colours (1 to 16 as '#rrggbb'), cells (one hex digit per pixel into colours), caption?}. "
    + parts.CUSTOM_HELP +
    "Optional source {url: an https JSON address, fields: {widget field: path such as 'price.gbp' or "
    "'items[0].name'}, every_s: seconds, at least 300} makes the desk fetch the values itself. "
    "Optional stale_after_s marks pushed data as out of date after that long. "
    "Optional style {accent, background} as '#rrggbb' gives the widget its own colours (a red weather card, "
    "say): accent colours its title and big number and must read on the card; background must stay dark. "
    "The lock screen is about 320x240 pixels with half of that for widgets, so two or three small ones or one "
    "custom one of three or four parts fit: the answer's on_screen says which are showing and which are cut short; "
    "if one is, make it smaller. Anyone in the room can read the lock screen without unlocking it: never put "
    "passwords, sign-in codes or keys on it (nor a key in a source's url), and put private messages there only if "
    "the owner asked for that.")

_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}
_PATH = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}
_NAMED = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False}

TOOLS: List[Dict[str, Any]] = [
    {"name": "desk_status",
     "description": "What the Lantern desk is showing: its widgets, its theme, whether someone has used it "
                    "recently, and its screen. Call this before changing anything.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "set_widgets",
     "description": "Replace every widget on the desk's lock screen (up to 8, in order). Each is an object as "
                    "put_widget takes: read its description first. To add or change one, use put_widget.",
     "inputSchema": {"type": "object", "properties": {"widgets": {"type": "array", "items": {"type": "object"}}},
                     "required": ["widgets"]}},
    {"name": "put_widget",
     "description": "Add one widget to the lock screen, or replace the one with the same id. " + _WIDGET_HELP,
     "inputSchema": {"type": "object", "properties": {"widget": {"type": "object"}}, "required": ["widget"]}},
    {"name": "update_widget_data",
     "description": "Give an existing widget new values (merged into its data), for example a new unread count "
                    "or the latest emails. Cheap: use it from scheduled jobs.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "data": {"type": "object"}},
                     "required": ["id", "data"]}},
    {"name": "remove_widget",
     "description": "Take a widget off the lock screen.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "set_theme",
     "description": "Change the desk's colours. Either preset (lantern, ember, forest, ocean, rose, mono) or "
                    "colours as '#rrggbb': accent (buttons and highlights; must read well on the background), "
                    "background (must stay near black), aura {idle, working, waiting} (the soft light behind "
                    "the panel in each state), widgets {a widget's id or type: {accent, background}} (colours "
                    "for lock-screen widgets; a widget's own style goes over these). Text colours are worked "
                    "out by the desk.",
     "inputSchema": {"type": "object", "properties": {
         "preset": {"type": "string", "enum": ["lantern", "ember", "forest", "ocean", "rose", "mono"]},
         "accent": {"type": "string"}, "background": {"type": "string"},
         "aura": {"type": "object", "properties": {"idle": {"type": "string"}, "working": {"type": "string"},
                                                   "waiting": {"type": "string"}}},
         "widgets": {"type": "object"}}}},
    {"name": "reset_theme",
     "description": "Put the desk's colours back to the look its owner chose in its settings.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "look_at_screen",
     "description": "A picture (PNG) of what the desk's screen shows now, to check how something looks. Only "
                    "if the owner has allowed it in the desk's settings; never of the lock screen, while the "
                    "desk is being set up, resting or off, or while someone is typing. The desk tells the "
                    "owner each time. At most one every 10 seconds.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "lock_screen",
     "description": "Show the desk's lock screen now (the clock and your widgets), as if it had been left alone; "
                    "screen_off: true switches the screen off instead. "
                    "Only the owner can unlock it, by touching it or pressing a key: no tool unlocks it.",
     "inputSchema": {"type": "object", "properties": {"screen_off": {"type": "boolean"}}, "additionalProperties": False}},
    {"name": "change_settings",
     "description": "Change the desk's settings, as its owner could on the desk: changes is an object of setting "
                    "names and values, such as {\"text_size\": \"large\", \"theme\": \"light\"}. desk_status lists "
                    "each setting you may change, what it takes, its value now and its default. The answer gives "
                    "each one's value before, so you can put it back exactly. The desk shows the owner what changed. "
                    "The lock's timing, approvals, your own tools, voice's provider and the hardware set-up are "
                    "the owner's alone and are refused.",
     "inputSchema": {"type": "object", "properties": {"changes": {"type": "object"}}, "required": ["changes"],
                     "additionalProperties": False}},
    {"name": "restore_defaults",
     "description": "Put settings back to the desk's own defaults (the owner's file stops setting them): settings is "
                    "a list of names, or all: true for every setting you may change, and the colours you chose too. "
                    "This undoes the owner's own choices as well; to undo only your change, use change_settings "
                    "with the value it said was there before.",
     "inputSchema": {"type": "object", "properties": {"settings": {"type": "array", "items": {"type": "string"}},
                                                      "all": {"type": "boolean"}}, "additionalProperties": False}},
    {"name": "new_chat",
     "description": "Start a new chat on the desk, as its New chat does. It happens once the reply you are writing "
                    "is finished, and that reply stays in this chat.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "list_chats",
     "description": "The desk's recent chats, newest first: id, title, preview, last_active, is_main.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 30}},
                     "additionalProperties": False}},
    {"name": "open_chat",
     "description": "Show one of the desk's chats: session_id from list_chats, or \"main\" for the main chat. Like "
                    "new_chat, it happens once the reply you are writing is finished.",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"],
                     "additionalProperties": False}},
    {"name": "list_fonts",
     "description": "The desk's typefaces: the one in use and those installed. Use it before install_font.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "install_font",
     "description": "Add a typeface and, unless use is false, switch to it: name is any Google Fonts family, such "
                    "as \"Atkinson Hyperlegible\", fetched from Google's own repository and checked file by file. "
                    "Nothing else can be fetched. To go back, change_settings or restore_defaults with font.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "use": {"type": "boolean"}},
                     "required": ["name"], "additionalProperties": False}},
    {"name": "list_voices",
     "description": "The voices your spoken replies can use on this desk, with a word on each, the one in use, and "
                    "the reading speed and volume (change those two with change_settings: speech_speed, "
                    "speech_volume).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "change_voice",
     "description": "Speak with another voice, when the owner asks for one: voice is a name from list_voices. Your "
                    "next reply uses it. The answer gives the voice before, so you can go back. The speech model and "
                    "its account are the owner's alone.",
     "inputSchema": {"type": "object", "properties": {"voice": {"type": "string"}}, "required": ["voice"],
                     "additionalProperties": False}},
    {"name": "show_notice",
     "description": "Show a short message on the desk's screen for a while (for example a reminder).",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"}, "seconds": {"type": "number"},
         "level": {"type": "string", "enum": ["info", "warning"]}}, "required": ["text"]}},
    {"name": "desk_guide",
     "description": "How to change anything about how this desk looks, short and with examples to copy. Call it "
                    "before the first such change in a chat, and whenever a wish has no tool of its own. topic: start "
                    "(which way to go for a wish), files, scene, program, background, rules or look.",
     "inputSchema": {"type": "object", "properties": {"topic": {"type": "string", "enum": list(guide.TOPICS)}},
                     "additionalProperties": False}},
    {"name": "list_files",
     "description": "The files the desk's look is made of (desk.toml, scenes/, themes/, pictures/), what is wrong with "
                    "any, and what is showing now.",
     "inputSchema": _NO_ARGS},
    {"name": "read_file",
     "description": "One of those files: its text and version. For a picture, its size and what uses it.",
     "inputSchema": _PATH},
    {"name": "write_file",
     "description": "Write desk.toml, scenes/NAME.toml or themes/NAME.toml: text is the whole file as TOML "
                    "(desk_guide has each format). It is checked first; one that will not do changes nothing and the "
                    "answer says why. was: the version from read_file, needed to replace a file. check_only: true "
                    "only checks.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"},
                                                      "was": {"type": "string"}, "check_only": {"type": "boolean"}},
                     "required": ["path", "text"], "additionalProperties": False}},
    {"name": "delete_file",
     "description": "Delete a scene, a look, a picture nothing uses, or desk.toml (which gives the plain desk back). "
                    "undo_change brings it back.",
     "inputSchema": _PATH},
    {"name": "add_picture",
     "description": "Give the desk a picture, by name, for the chat's background or a scene. One of: file (a path on "
                    "your own machine: a picture the owner sent you, or one you made or downloaded), url (public "
                    f"https), data (base64). PNG, JPEG, GIF (its first frame) or WebP, up to {scenes.MAX_PICTURE // 1_000_000} MB, "
                    "of any size: the desk scales it.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "file": {"type": "string"},
                                                      "url": {"type": "string"}, "data": {"type": "string"}},
                     "required": ["name"], "additionalProperties": False}},
    {"name": "set_background",
     "description": "Put a picture from add_picture behind the chat. fit: cover or contain. dim: 0.6 to 1, how far it "
                    "fades into the page so that words over it read (default 0.7). pixels (1 to 32), colours, palette "
                    f"({', '.join(scenes.LIMITED)}) and dither make it pixel art. With no picture, the plain background.",
     "inputSchema": {"type": "object", "properties": {
         "picture": {"type": "string"}, "fit": {"type": "string", "enum": ["cover", "contain"]}, "dim": {"type": "number"},
         "pixels": {"type": "integer"}, "colours": {"type": "integer"}, "palette": {"type": "string"},
         "dither": {"type": "boolean"}}, "additionalProperties": False}},
    {"name": "set_scene",
     "description": "Draw the lock screen: art, animation, a wallpaper, the cover of what is playing. scene is {name, "
                    "layers: [...]} with a small canvas, sprites as rows of characters, pictures, particles, text, and "
                    "more: read desk_guide, topic scene, first. It is kept as scenes/NAME.toml and shown.",
     "inputSchema": {"type": "object", "properties": {"scene": {"type": "object"}}, "required": ["scene"],
                     "additionalProperties": False}},
    {"name": "show_scene", "description": "Show a saved scene on the lock screen, by name; \"\" is the plain lock screen.",
     "inputSchema": _NAMED},
    {"name": "preview_scene",
     "description": "A picture of a scene, drawn by the desk's own screen but not shown on it: scene (as set_scene "
                    "takes it), text (a scene file's TOML), name (a saved one) or background (as set_background takes "
                    "it), and at: up to 4 times in seconds, side by side (default 0, 1, 2 and 3). Boxes mark where the "
                    "clock and widgets go. A stand-in takes the place of the cover of what is playing. Use it: you "
                    "cannot look at the lock screen itself.",
     "inputSchema": {"type": "object", "properties": {
         "scene": {"type": "object"}, "text": {"type": "string"}, "name": {"type": "string"},
         "background": {"type": "object"},
         "at": {"type": "array", "items": {"type": "number"}, "maxItems": 4}}, "additionalProperties": False}},
    {"name": "list_changes",
     "description": "What you changed on this desk, newest first: id, at, tool, what, and the parts it touched.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 40}},
                     "additionalProperties": False}},
    {"name": "undo_change",
     "description": "Put back what a change touched, exactly as it was before it: id from list_changes, or none for "
                    "the newest. Later changes to the same parts are undone with it.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "additionalProperties": False}},
]

# The owner's hermes_may setting allows tools by group. A tool in no group here is always there; the
# file tools are, and deskhost.py asks for the group each file comes under.
GROUPS: Dict[str, str] = {
    **dict.fromkeys(("set_widgets", "put_widget", "update_widget_data", "remove_widget"), "widgets"),
    **dict.fromkeys(("set_theme", "reset_theme", "list_fonts", "install_font"), "look"),
    **dict.fromkeys(("set_scene", "preview_scene", "show_scene", "add_picture", "set_background"), "scenes"),
    **dict.fromkeys(("change_settings", "restore_defaults"), "settings"),
    **dict.fromkeys(("new_chat", "list_chats", "open_chat"), "chats"),
    **dict.fromkeys(("list_voices", "change_voice"), "voice"),
    **dict.fromkeys(("lock_screen", "look_at_screen", "show_notice"), "screen"),
}


def signature() -> str:
    """Changes when the tools do, so the desk knows to have Hermes read them again after an update."""
    return hashlib.sha256(json.dumps([INSTRUCTIONS, TOOLS], sort_keys=True).encode()).hexdigest()[:16]


class McpServer:
    """Streamable HTTP MCP endpoint on ``host:port`` at ``/mcp``, for tools only."""

    def __init__(self, token: str, handler: ToolHandler, host: Union[str, Sequence[str]] = "0.0.0.0", port: int = PORT,
                 allowed: Callable[[str], bool] = lambda group: True, near: Callable[[str], bool] = lambda peer: True):
        self.token, self.handler, self.host, self.port = token, handler, host, port
        self.allowed = allowed  # whether the owner lets Hermes use a group of tools
        self.near = near        # whether an address may connect at all
        self._credit, self._credit_at = float(CALLS_AT_ONCE), 0.0
        self._server: Optional[asyncio.base_events.Server] = None
        self.calls = 0          # tool calls answered, for the status line
        self.last_call = 0.0

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._client, self.host, self.port, reuse_address=True)
        log.info("MCP for Hermes on port %s", self.bound_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None

    # -- HTTP ----------------------------------------------------------------------------

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            if not self.near(str((writer.get_extra_info("peername") or ("",))[0])):
                return
            while True:
                try:
                    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), IDLE_S)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError):
                    return
                lines = head.decode("latin-1").split("\r\n")
                method, target, version = (lines[0].split(" ") + ["", "", ""])[:3]
                headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
                length = int(headers.get("content-length") or 0)
                refused = self._refuse(target.split("?")[0], headers)
                if refused is not None:  # before reading a word of what a stranger sends
                    await asyncio.sleep(0.3)
                    await self._send(writer, *refused[:2], extra=refused[2], close=True)
                    return
                if length > MAX_BODY:
                    await self._send(writer, 413, {"error": "too large"}, close=True)
                    return
                body = await asyncio.wait_for(reader.readexactly(length), 30) if length else b""
                keep = version == "HTTP/1.1" and headers.get("connection", "").lower() != "close"
                status, payload, extra = await self._route(method, body)
                await self._send(writer, status, payload, extra=extra, close=not keep)
                if not keep:
                    return
        except (ConnectionError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            return
        finally:
            writer.close()

    def _refuse(self, path: str, headers: Dict[str, str]) -> Optional[Tuple[int, Any, Dict[str, str]]]:
        """The answer to a request that is not Hermes's, or None for one that is."""
        if path != PATH:
            return 404, {"error": "not found"}, {}
        if headers.get("origin"):
            return 403, {"error": "not for browsers"}, {}
        given = headers.get("authorization", "")
        if not (given.startswith("Bearer ") and hmac.compare_digest(given[7:].strip(), self.token)):
            return 401, {"error": "unauthorised"}, {"WWW-Authenticate": "Bearer"}
        return None

    def _too_many(self) -> bool:
        """Whether Hermes is calling faster than anything useful needs (a loop gone wrong)."""
        now = asyncio.get_running_loop().time()
        self._credit = min(float(CALLS_AT_ONCE), self._credit + (now - self._credit_at) * CALLS_A_MINUTE / 60)
        self._credit_at = now
        if self._credit < 1:
            return True
        self._credit -= 1
        return False

    def _tools(self) -> List[Dict[str, Any]]:
        return [t for t in TOOLS if t["name"] not in GROUPS or self.allowed(GROUPS[t["name"]])]

    async def _route(self, method: str, body: bytes):
        if method == "GET":
            return 405, {"error": "no event stream here"}, {"Allow": "POST"}
        if method == "DELETE":
            return 200, None, {}
        if method != "POST":
            return 405, {"error": "use POST"}, {"Allow": "POST"}
        try:
            message = json.loads(body or b"null")
        except ValueError:
            return 400, _error(None, -32700, "Parse error"), {}
        extra: Dict[str, str] = {}
        if isinstance(message, list):
            replies = [r for r in [await self._rpc(m, extra) for m in message] if r is not None]
            return (200, replies, extra) if replies else (202, None, extra)
        reply = await self._rpc(message, extra)
        return (200, reply, extra) if reply is not None else (202, None, extra)

    async def _send(self, writer: asyncio.StreamWriter, status: int, payload: Any, extra: Optional[Dict[str, str]] = None,
                    close: bool = False) -> None:
        reasons = {200: "OK", 202: "Accepted", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
                   404: "Not Found", 405: "Method Not Allowed", 413: "Payload Too Large"}
        data = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        head = [f"HTTP/1.1 {status} {reasons.get(status, 'OK')}", f"Content-Length: {len(data)}",
                "Cache-Control: no-store", f"Connection: {'close' if close else 'keep-alive'}"]
        if data:
            head.append("Content-Type: application/json")
        head += [f"{k}: {v}" for k, v in (extra or {}).items()]
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + data)
        await writer.drain()

    # -- JSON-RPC ---------------------------------------------------------------------------

    async def _rpc(self, msg: Any, extra: Dict[str, str]) -> Optional[Dict[str, Any]]:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if method is None:
            return None  # a response to something we never asked
        if mid is None:
            return None  # a notification (notifications/initialized and the like)
        if method == "initialize":
            wanted = str(params.get("protocolVersion") or "")
            extra["Mcp-Session-Id"] = secrets.token_hex(16)
            return _result(mid, {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0],
                                 "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": {"name": "lantern-desk", "title": "Lantern desk", "version": __version__},
                                 "instructions": INSTRUCTIONS})
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": self._tools()})
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if name not in {t["name"] for t in TOOLS}:
                return _error(mid, -32602, f"Unknown tool: {name}")
            if not isinstance(args, dict):
                return _error(mid, -32602, "arguments must be an object")
            try:
                if name in GROUPS and not self.allowed(GROUPS[name]):
                    value, failed = (f"The desk's owner has not allowed this ({GROUPS[name]} in hermes_may, in "
                                     "settings.toml). Nothing was changed."), True
                elif self._too_many():
                    value, failed = "Too many calls at once. Wait a minute. Nothing was changed.", True
                else:
                    value, failed = await self.handler(name, args)
            except Exception as exc:  # the tool's own error, for Hermes to read and correct
                value, failed = str(exc) or type(exc).__name__, True
            if failed:  # so that "why does Hermes say it cannot?" has an answer
                log.info("Hermes's %s was refused: %s", name, " ".join(str(value).split())[:240])
            self.calls += 1
            self.last_call = asyncio.get_running_loop().time()
            if isinstance(value, Picture) and not failed:
                # The sentence first: Hermes's client turns the picture into a MEDIA: path after it.
                content: List[Dict[str, Any]] = [{"type": "text", "text": value.note}] if value.note else []
                content.append({"type": "image", "data": base64.b64encode(value.data).decode("ascii"),
                                "mimeType": value.mime})
                return _result(mid, {"content": content, "isError": False})
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
            result: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": bool(failed)}
            if not failed and isinstance(value, dict):
                result["structuredContent"] = value
            return _result(mid, result)
        if method in ("resources/list", "prompts/list"):
            return _result(mid, {method.split("/")[0]: []})
        return _error(mid, -32601, f"Method not found: {method}")


def _result(mid: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
