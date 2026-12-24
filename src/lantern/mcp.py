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
import hmac
import json
import logging
import secrets
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import __version__, parts

log = logging.getLogger("lantern.mcp")

PORT = 8771
PATH = "/mcp"
VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_BODY = 256_000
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
    "new values with update_widget_data (for example from a scheduled job). You can also change the "
    "desk's colours with set_theme, and do for the owner what they could do on the desk's keyboard: lock "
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
                    "screen_off: true switches the screen off instead (the touch screen shows its lock screen). "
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
     "description": "The desk's typefaces: for the small display (bitmap fonts: the one in use, those installed, "
                    "and those you may install), and for the touch screen (TrueType families installed). Use it "
                    "before install_font.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "install_font",
     "description": "Add a typeface and, unless use is false, switch to it. screen \"small_display\": name is one "
                    "of list_fonts' small display fonts (some are on the desk already, some are fetched from a "
                    "fixed address and checked against a known checksum). screen \"touch_screen\" (also the native screen): name is any "
                    "Google Fonts family, such as \"Atkinson Hyperlegible\", fetched from Google's own repository "
                    "and checked file by file; the native screen uses it at once, the touch screen once it restarts. "
                    "Nothing else can be "
                    "fetched. To go back, change_settings or restore_defaults with display_font or font.",
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string"}, "screen": {"type": "string", "enum": ["small_display", "touch_screen"]},
         "use": {"type": "boolean"}}, "required": ["name", "screen"], "additionalProperties": False}},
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
]


class McpServer:
    """Streamable HTTP MCP endpoint on ``host:port`` at ``/mcp``, for tools only."""

    def __init__(self, token: str, handler: ToolHandler, host: str = "0.0.0.0", port: int = PORT):
        self.token, self.handler, self.host, self.port = token, handler, host, port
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
            while True:
                try:
                    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), IDLE_S)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError):
                    return
                lines = head.decode("latin-1").split("\r\n")
                method, target, version = (lines[0].split(" ") + ["", "", ""])[:3]
                headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
                length = int(headers.get("content-length") or 0)
                if length > MAX_BODY:
                    await self._send(writer, 413, {"error": "too large"}, close=True)
                    return
                body = await asyncio.wait_for(reader.readexactly(length), 30) if length else b""
                keep = version == "HTTP/1.1" and headers.get("connection", "").lower() != "close"
                status, payload, extra = await self._route(method, target.split("?")[0], headers, body)
                await self._send(writer, status, payload, extra=extra, close=not keep)
                if not keep:
                    return
        except (ConnectionError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            return
        finally:
            writer.close()

    async def _route(self, method: str, path: str, headers: Dict[str, str], body: bytes):
        if path != PATH:
            return 404, {"error": "not found"}, {}
        if headers.get("origin"):
            return 403, {"error": "not for browsers"}, {}
        given = headers.get("authorization", "")
        if not (given.startswith("Bearer ") and hmac.compare_digest(given[7:].strip(), self.token)):
            return 401, {"error": "unauthorised"}, {"WWW-Authenticate": "Bearer"}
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
            return _result(mid, {"tools": TOOLS})
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if name not in {t["name"] for t in TOOLS}:
                return _error(mid, -32602, f"Unknown tool: {name}")
            if not isinstance(args, dict):
                return _error(mid, -32602, "arguments must be an object")
            try:
                value, failed = await self.handler(name, args)
            except Exception as exc:  # the tool's own error, for Hermes to read and correct
                value, failed = str(exc) or type(exc).__name__, True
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
