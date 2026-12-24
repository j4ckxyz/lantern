"""Hermes's dashboard API: the only file that speaks it.

The desk talks to Hermes the way Hermes's own apps do:

* ``/api/ws``: the gateway JSON-RPC 2.0 stream. Events arrive as
  ``{"method": "event", "params": {type, session_id, payload}}``; Hermes may also ask the client
  something (``approval``, ``clarify``) as a JSON-RPC request with a string id.
* REST under ``/api`` for history, files and speech.

A socket is either a plain gateway socket or a session-authority socket (``gateway.ready`` says
``session_authority: true``). Since Hermes v2026.9.14 both refuse any key a method's contract does
not declare, so requests are shaped per mode (as in Hermes Desktop's ``wire.rs``).

Older and newer Hermes releases differ, so nothing here assumes a version:

* **Keys.** Only a method's ``ESSENTIAL`` keys are needed; any other key a Hermes refuses, however
  it words the refusal, is left out and the request sent again, and stays left out for the rest of
  that connection.
* **Methods.** A method a Hermes does not have (``-32601``, or "unknown method") raises
  :class:`Unsupported` and is remembered for the connection, so the feature that needs it turns
  off (:meth:`Gateway.supports`) instead of failing again and again.
* **Everything else** in what Hermes sends is read with defaults; unknown events and fields are
  ignored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set
from urllib.parse import quote, urlencode

from .auth import Auth, Http, split_url
from .errors import LanternError, NeedsSignIn, NotReady

log = logging.getLogger("lantern.dashboard")

SOURCE = "lantern"
COMMAND_TIMEOUT_S = 45
BOT_CHAT_TITLE = "Bot Chat"
PING_EVERY_S = 15
SILENCE_LIMIT_S = 45
WS_MAX_BYTES = 32 * 1024 * 1024
QUIET_SOURCES = "cron,subagent,kanban,tool,oneshot"
NOT_CONVERSATIONS = set(QUIET_SOURCES.split(","))

# The keys a request cannot do without; every other key it carries is optional, and left out when a
# Hermes refuses it.
ESSENTIAL: Dict[str, Set[str]] = {
    "reload.mcp": {"confirm"},
    "session.create": set(),
    "session.resume": {"session_id"},
    "session.close": {"session_id"},
    "session.detach": {"session_id", "subscription_id"},
    "session.interrupt": {"session_id"},
    "session.compress": {"session_id"},
    "session.mutate": {"session_id", "operation"},
    "session.delete": {"session_id"},
    "prompt.submit": {"session_id", "text"},
    "message.react": {"session_id"},
    "approval.respond": {"session_id", "choice"},
    "clarify.respond": {"session_id", "prompt_id", "answer"},
    "slash.exec": {"session_id", "command"},
    "command.dispatch": {"name"},
    "profiles.get_asset": {"name", "asset"},
}
_PLAIN_REFUSAL = re.compile(r"invalid params for [\w.]+: ([\w.]+)")
# Other ways a refusal of one key has been or could be worded.
_KEY_IN_MESSAGE = re.compile(r"(?:unexpected keyword argument|unknown field|extra (?:field|input)s?|not permitted|"
                             r"unexpected (?:field|key|param\w*))\W+['\"`]?([A-Za-z_][\w.]*)", re.I)
_UNKNOWN_METHOD = re.compile(r"(method not found|unknown method|no such method|not implemented)", re.I)

EventHandler = Callable[[str, str, Dict[str, Any]], Awaitable[None]]
RequestHandler = Callable[[str, str, Dict[str, Any]], Awaitable[None]]


class RpcError(LanternError):
    def __init__(self, method: str, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.method, self.code, self.data = method, code, data


# /api/ws with the gateway's JSON-RPC arrived in Hermes 0.12.0; everything the desk uses (native
# sign-in, profiles, newest-first history, hidden main chats) by 0.20.3.
OLDEST_HERMES = (0, 12, 0)
FULL_HERMES = (0, 20, 3)


def parse_version(text: str) -> tuple:
    """``0.22.5`` (or ``v0.22.5``, ``0.22.5rc1``) as a tuple; ``()`` when it is not a version."""
    m = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text.strip())
    return tuple(int(g or 0) for g in m.groups()) if m else ()


class TooOld(LanternError):
    """The Hermes answering is older than the oldest the desk can work with."""


class Unsupported(RpcError):
    """This Hermes does not have the method at all (an older release, or one that dropped it)."""


class Gateway:
    """One WebSocket to Hermes: requests, events, server requests and the heartbeat."""

    def __init__(self, http: Http, auth: Auth, on_event: EventHandler, on_request: RequestHandler):
        self.http, self.auth = http, auth
        self._on_event, self._on_request = on_event, on_request
        self._ws = None
        self._calls: Dict[str, asyncio.Future] = {}
        self._n = 0
        self._send_lock = asyncio.Lock()
        self._dropped: Dict[str, Set[str]] = {}
        self.missing: Set[str] = set()  # methods this Hermes said it does not have, this connection
        self.authority = False
        self.heartbeat = False
        self.ready_payload: Dict[str, Any] = {}
        self._last_heard = 0.0

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def run(self, on_open: Callable[[], Awaitable[None]]) -> None:
        """Connect, call ``on_open`` once ready, and return when the connection ends."""
        from websockets.asyncio.client import connect

        scheme, rest = split_url(self.http.base)
        url = f"{scheme}://{rest}/api/ws?{await self._credential()}"
        loop = asyncio.get_running_loop()
        async with connect(url, max_size=WS_MAX_BYTES, open_timeout=20, ping_interval=20, ping_timeout=40,
                           user_agent_header="lantern-desk") as ws:
            self._ws = ws
            self._dropped = {}
            self.missing = set()
            self._last_heard = loop.time()
            ready = loop.create_future()
            reader = asyncio.ensure_future(self._read(ws, ready))
            beat: Optional[asyncio.Task] = None
            try:
                try:
                    await asyncio.wait_for(asyncio.shield(ready), 10)
                except asyncio.TimeoutError:
                    log.info("no gateway.ready within 10 s; assuming a plain gateway")
                if reader.done():
                    reader.result()
                try:
                    await self.call("client.capabilities", server_requests=True)
                except RpcError as exc:  # a Hermes without it still talks; approvals then come as events
                    log.info("client.capabilities: %s", exc)
                beat = asyncio.ensure_future(self._heartbeat(ws))
                await on_open()
                done, _ = await asyncio.wait({reader, beat}, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in (reader, beat):
                    if task is not None:
                        task.cancel()
                self._ws = None
                for future in self._calls.values():
                    if not future.done():
                        future.set_exception(ConnectionError("the connection to Hermes dropped"))
                self._calls.clear()

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def _credential(self) -> str:
        status = await self.http.raw("GET", "/api/status", timeout=15, signed=False)
        info = status.json()
        if status.status != 200 or not isinstance(info, dict) or "version" not in info:
            raise NotReady(f"{self.http.base} does not look like a Hermes dashboard.")
        self.status = info
        version = parse_version(str(info.get("version") or ""))
        if version and version < OLDEST_HERMES:
            raise TooOld(f"This Hermes ({info.get('version')}) is too old for Lantern. Lantern needs Hermes "
                         f"{'.'.join(map(str, OLDEST_HERMES))} or later, and {'.'.join(map(str, FULL_HERMES))} or later "
                         "for everything. Update Hermes, then come back.")
        if info.get("auth_required"):
            self.auth.open_dashboard = False
            if not self.auth.signed_in:
                raise NeedsSignIn("Sign in to your Hermes to use this desk.")
            ticket = await self.http.post("/api/auth/ws-ticket", {})
            return urlencode({"ticket": ticket["ticket"]})
        self.auth.open_dashboard = True
        if not await self.auth.read_page_token():
            raise NotReady("This Hermes dashboard did not offer a way to connect.")
        return urlencode({"token": self.auth.page_token})

    async def _heartbeat(self, ws) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(PING_EVERY_S)
            if self.heartbeat:
                try:
                    await self.call("gateway.ping", timeout=SILENCE_LIMIT_S)
                except RpcError:
                    self.heartbeat = False  # a Hermes that does not know it; the transport pings remain
            if loop.time() - self._last_heard > SILENCE_LIMIT_S + PING_EVERY_S:
                raise ConnectionError("Hermes stopped answering")

    async def _read(self, ws, ready: asyncio.Future) -> None:
        loop = asyncio.get_running_loop()
        async for raw in ws:
            self._last_heard = loop.time()
            if isinstance(raw, (bytes, bytearray)):
                continue
            for line in raw.splitlines():
                if not line.strip():
                    continue
                try:
                    frame = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(frame, dict):
                    continue
                method = frame.get("method")
                if method is None:
                    future = self._calls.get(str(frame.get("id")))
                    if future is not None and not future.done():
                        future.set_result(frame)
                elif method == "event":
                    params = frame.get("params") or {}
                    kind = str(params.get("type") or "")
                    payload = params.get("payload") if isinstance(params.get("payload"), dict) else {}
                    if kind == "gateway.ready":
                        self.ready_payload = payload
                        self.authority = payload.get("session_authority") is True
                        self.heartbeat = payload.get("heartbeat") is True
                        if not ready.done():
                            ready.set_result(payload)
                        continue
                    asyncio.ensure_future(self._safe(self._on_event(kind, str(params.get("session_id") or ""), payload)))
                elif "id" in frame:
                    params = frame.get("params") if isinstance(frame.get("params"), dict) else {}
                    asyncio.ensure_future(self._safe(self._on_request(str(frame["id"]), str(method), params)))

    @staticmethod
    async def _safe(coro) -> None:
        try:
            await coro
        except Exception:
            log.exception("handling a message from Hermes failed")

    def supports(self, method: str) -> bool:
        """False once this Hermes has said it does not have ``method`` (until the next connection)."""
        return method not in self.missing

    async def call(self, method: str, timeout: float = 30, **params: Any) -> Dict[str, Any]:
        """A request. Optional keys this Hermes refused before are left out; newly refused optional keys
        are dropped and the request retried (a few times, one key or more at a time)."""
        if method in self.missing:
            raise Unsupported(method, -32601, f"This Hermes does not offer {method}.")
        params = {k: v for k, v in params.items() if v is not None and k not in self._dropped.get(method, set())}
        essential = ESSENTIAL.get(method, {"session_id"})
        for _ in range(4):
            try:
                return await self._call(method, params, timeout)
            except RpcError as exc:
                if exc.code == -32601 or (exc.code in (-32600, -32000) and _UNKNOWN_METHOD.search(str(exc))):
                    self.missing.add(method)
                    raise Unsupported(method, exc.code, str(exc), exc.data) from None
                refused = [k for k in refused_keys(exc, params) if k in params]
                if not refused or set(refused) & essential:
                    raise
                log.info("Hermes refused %s for %s; sending without", ",".join(refused), method)
                self._dropped.setdefault(method, set()).update(refused)
                params = {k: v for k, v in params.items() if k not in refused}
        return await self._call(method, params, timeout)

    async def _call(self, method: str, params: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected to Hermes")
        self._n += 1
        call_id = f"d{self._n}"
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._calls[call_id] = future
        try:
            async with self._send_lock:
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}))
            reply = await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise LanternError(f"Hermes did not answer in time ({method}).") from None
        finally:
            self._calls.pop(call_id, None)
        if "error" in reply:
            error = reply.get("error") if isinstance(reply.get("error"), dict) else {"message": str(reply.get("error"))}
            message = str(error.get("message") or error)
            if "client_upgrade_required" in f"{message} {error.get('data')}":
                message = f"Your Hermes needs a newer version of Lantern for this ({method}). Update the desk to keep using it."
            try:
                code = int(error.get("code") or 0)
            except (TypeError, ValueError):
                code = 0
            raise RpcError(method, code, message, error.get("data"))
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    async def respond(self, request_id: str, result: Optional[Dict[str, Any]] = None,
                      error: Optional[Dict[str, Any]] = None) -> None:
        ws = self._ws
        if ws is None:
            return
        body: Dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
        body["error" if error else "result"] = error or result or {}
        async with self._send_lock:
            await ws.send(json.dumps(body))


def _profile_query(profile: str) -> str:
    return "?" + urlencode({"profile": profile}) if profile and profile != "default" else ""


def refused_keys(exc: RpcError, sent: Optional[Dict[str, Any]] = None) -> List[str]:
    """Keys a contract refused. The authority lists them in ``data.fields``; a plain socket names the
    first in its message. Any other invalid-params error counts only when it names a key we sent."""
    if isinstance(exc.data, dict) and isinstance(exc.data.get("fields"), list):
        return [str(f).split(".")[0] for f in exc.data["fields"]]
    message = str(exc)
    match = _PLAIN_REFUSAL.search(message)
    if match:
        return [match.group(1).split(".")[0]]
    if exc.code in (4000, 4001, -32602) and sent:
        named = [m.group(1).split(".")[0] for m in _KEY_IN_MESSAGE.finditer(message)]
        named += [k for k in sent if re.search(rf"['\"`]{re.escape(k)}['\"`]", message)]
        return [k for k in dict.fromkeys(named) if k in sent]
    return []


class Hermes:
    """What the desk asks of Hermes, shaped for whichever socket mode is connected."""

    def __init__(self, base: str, auth: Auth, on_event: EventHandler, on_request: RequestHandler):
        self.base = base
        self.auth = auth
        self.http = Http(base, auth)
        self.gateway = Gateway(self.http, auth, on_event, on_request)
        # Per runtime session: the fences the authority wants (generation, revision, subscription).
        self.fences: Dict[str, Dict[str, Any]] = {}
        self.speech_ok = True  # until this Hermes shows it cannot speak

    def features(self) -> Dict[str, bool]:
        """What this Hermes can do for the desk, as far as it has shown so far."""
        g = self.gateway
        return {
            "commands": g.supports("commands.catalog") and (g.supports("slash.exec") or g.supports("command.dispatch")),
            "compact": g.supports("session.compress") or g.supports("session.mutate"),
            "profiles": g.supports("profiles.list"),
            "speech": self.speech_ok,
        }

    @property
    def version(self) -> str:
        return str(getattr(self.gateway, "status", {}).get("version") or "")

    # -- profiles and main chats ----------------------------------------------------------

    async def profiles(self) -> List[Dict[str, Any]]:
        try:
            result = await self.gateway.call("profiles.list")
        except Unsupported:
            # A Hermes from before profiles: there is one, and it is the default.
            return [{"name": "default", "display_name": "Hermes", "is_default": True}]
        return [p for p in result.get("profiles") or [] if isinstance(p, dict) and p.get("name")]

    async def avatar(self, profile: str) -> Optional[Dict[str, Any]]:
        try:
            result = await self.gateway.call("profiles.get_asset", name=profile, asset="avatar", timeout=20)
        except RpcError:
            return None
        return result if result.get("found") and result.get("data") else None

    async def find_main(self, profile: str) -> str:
        """The stored id of a profile's main chat (its canonical Bot Chat), or "" when it has none."""
        try:
            chats = await self.main_chats(profile)
        except RpcError:
            return ""
        if not chats:
            return ""
        best = chats[0]
        return str(best.get("resolved_id") or best.get("id") or best.get("session_id") or "")

    async def main_chats(self, profile: str, limit: int = 20) -> List[Dict[str, Any]]:
        """A profile's main chats, most recently active first: the one it has now, and earlier ones
        a long break set aside (each a hidden session titled "Bot Chat"). Rows as ``session.list``
        gives them (``id``, ``resolved_id``, ``preview``, ``last_active``, ``message_count``)."""
        params: Dict[str, Any] = {"profile": profile, "title": BOT_CHAT_TITLE, "limit": min(max(limit, 1), 100),
                                  "include_hidden": True}
        if self.gateway.authority:
            params["scope"] = "stored"
        try:
            rows = (await self.gateway.call("session.list", **params)).get("sessions") or []
        except Unsupported:
            rows = await self._stored_sessions(profile)  # the REST listing has the same rows
        chats = [r for r in rows if isinstance(r, dict) and (r.get("root_title") or r.get("title")) == BOT_CHAT_TITLE]
        chats.sort(key=lambda r: -float(r.get("last_active") or r.get("started_at") or 0))
        return chats[:limit]

    async def _stored_sessions(self, profile: str) -> List[Dict[str, Any]]:
        query = {"limit": 100, "order": "recent", **({"profile": profile} if profile else {})}
        try:
            listing = await self.http.get("/api/sessions?" + urlencode(query))
        except LanternError:
            return []
        return [r for r in listing.get("sessions") or [] if isinstance(r, dict)]

    async def create(self, profile: str, main: bool) -> Dict[str, Any]:
        """A new live session: the profile's main chat (hidden, titled "Bot Chat") or a side chat."""
        key = uuid.uuid4().hex
        # A session-authority socket only takes the sources Hermes's own apps use (cli, tui, gui, ...).
        params: Dict[str, Any] = {"profile": profile, "source": "gui" if main or self.gateway.authority else SOURCE}
        if main:
            params.update(title=BOT_CHAT_TITLE, hidden=True, follow_profile_config=True)
        params["request_id" if self.gateway.authority else "idempotency_key"] = key
        result = await self.gateway.call("session.create", timeout=60, **params)
        self._remember_fences(result)
        return result

    async def resume(self, profile: str, stored_id: str, shared: bool = False) -> Dict[str, Any]:
        """Open a stored chat live. A ``shared`` one (a profile's main chat, also open on the phone and
        computer) is resumed as Hermes's own apps resume it: a live session takes its platform (and so
        its system prompt) from whoever opens it first, and the desk must never make the phone's
        answers desk-sized. The desk's own style travels with its own turns instead (``DESK_NOTE``)."""
        result = await self.gateway.call("session.resume", timeout=60, session_id=stored_id, profile=profile,
                                         source="gui" if self.gateway.authority or shared else SOURCE,
                                         defer_history=True, omit_messages=True)
        self._remember_fences(result)
        return result

    def _remember_fences(self, result: Dict[str, Any]) -> None:
        sid = str(result.get("session_id") or "")
        if sid:
            info = result.get("info") if isinstance(result.get("info"), dict) else {}
            self.fences[sid] = {k: result.get(k, info.get(k)) for k in
                                ("execution_generation", "revision", "subscription_id")}
            self.fences[sid]["stored"] = str(result.get("stored_session_id") or "")

    async def react(self, profile: str, sid: str, emoji: Optional[str], row_id: Optional[int] = None,
                    newest_role: str = "") -> List[Dict[str, Any]]:
        """Set (or, with the same emoji again or None, clear) the person's reaction on a message
        (``message.react``). Returns the message's reactions. Hermes tells the model on its next turn
        when its ``display.message_reactions`` is on."""
        params: Dict[str, Any] = {"session_id": sid, "profile": profile, "emoji": emoji, "author": "user"}
        if row_id is not None:
            params["row_id"] = row_id
        else:
            params["newest_role"] = newest_role or "assistant"
        try:
            result = await self.gateway.call("message.react", timeout=20, **params)
        except Unsupported:
            raise LanternError("This Hermes does not take reactions. A newer Hermes does.") from None
        return [r for r in result.get("reactions") or [] if isinstance(r, dict)]

    async def config(self, profile: str = "") -> Dict[str, Any]:
        """Hermes's configuration (``GET /api/config``), or {} when it will not say."""
        response = await self.http.raw("GET", "/api/config" + _profile_query(profile))
        if response.status != 200:
            return {}
        body = response.json()
        cfg = body.get("config") if isinstance(body, dict) and isinstance(body.get("config"), dict) else body
        return cfg if isinstance(cfg, dict) else {}

    async def set_config(self, changes: Dict[str, Any], profile: str = "") -> None:
        """Merge ``changes`` into Hermes's configuration (``PUT /api/config`` deep-merges)."""
        body: Dict[str, Any] = {"config": changes}
        if profile and profile != "default":
            body["profile"] = profile
        response = await self.http.raw("PUT", "/api/config" + _profile_query(profile), body=body, timeout=30)
        self.http.checked(response, "changing Hermes's settings")

    async def submit(self, profile: str, sid: str, text: str) -> Dict[str, Any]:
        params: Dict[str, Any] = {"session_id": sid, "text": text, "profile": profile}
        if self.gateway.authority:
            params["submission_id"] = uuid.uuid4().hex
        return await self.gateway.call("prompt.submit", timeout=60, **params)

    async def interrupt(self, profile: str, sid: str) -> None:
        params: Dict[str, Any] = {"session_id": sid, "profile": profile}
        if self.gateway.authority:
            fresh = await self.resume(profile, str(self.fences.get(sid, {}).get("stored") or sid))
            params["execution_generation"] = fresh.get("execution_generation")
        await self.gateway.call("session.interrupt", **params)

    async def compact(self, profile: str, sid: str) -> Dict[str, Any]:
        try:
            return await self.gateway.call("session.compress", timeout=180, session_id=sid, profile=profile)
        except Unsupported:
            pass
        fence = self.fences.get(sid, {})
        try:
            return await self.gateway.call("session.mutate", timeout=180, session_id=sid, profile=profile,
                                           request_id=uuid.uuid4().hex, expected_revision=fence.get("revision"),
                                           expected_generation=fence.get("execution_generation"),
                                           operation="compress", payload={})
        except Unsupported:
            raise LanternError("This Hermes cannot compact a chat from the desk. A newer Hermes can.") from None

    async def leave(self, profile: str, sid: str) -> None:
        """Stop watching a live session (the conversation itself carries on in Hermes)."""
        try:
            if self.gateway.authority:
                fence = self.fences.get(sid, {})
                await self.gateway.call("session.detach", session_id=sid,
                                        subscription_id=fence.get("subscription_id"))
            else:
                await self.gateway.call("session.close", session_id=sid, profile=profile)
        except (RpcError, ConnectionError, LanternError) as exc:
            log.debug("leaving %s: %s", sid, exc)
        self.fences.pop(sid, None)

    # An approval or question carries the execution generation it belongs to; the answer must quote
    # that one, not whatever the session had when the desk last resumed it.
    async def answer_approval(self, profile: str, sid: str, request_id: str, prompt_id: str, choice: str,
                              generation: Any = None) -> None:
        if request_id:
            await self.gateway.respond(request_id, {"choice": choice})
        elif self.gateway.authority:
            await self.gateway.call("approval.respond", session_id=sid, prompt_id=prompt_id, choice=choice,
                                    execution_generation=generation if generation is not None
                                    else self.fences.get(sid, {}).get("execution_generation"))
        else:  # a plain socket names the approval by request_id (none: the oldest pending one)
            await self.gateway.call("approval.respond", session_id=sid, profile=profile, choice=choice,
                                    request_id=prompt_id or None)

    async def answer_clarify(self, profile: str, sid: str, request_id: str, prompt_id: str, answers: Any,
                             generation: Any = None) -> None:
        if request_id:
            await self.gateway.respond(request_id, {"answers": answers} if isinstance(answers, dict) else {"answer": answers})
        else:
            await self.gateway.call("clarify.respond", session_id=sid, prompt_id=prompt_id, answer=answers,
                                    execution_generation=generation if generation is not None
                                    else self.fences.get(sid, {}).get("execution_generation"))

    async def delete(self, profile: str, stored_id: str) -> None:
        """Delete a stored conversation. A session-authority socket refuses ``session.delete``, so that
        mode (or a plain socket that has stopped offering it) uses the REST route, which goes through
        the authority."""
        if not self.gateway.authority:
            try:
                await self.gateway.call("session.delete", session_id=stored_id, profile=profile)
                return
            except RpcError as exc:
                if exc.code not in (-32601, 4001):
                    raise
        # The REST route checks the session has not changed underneath: quote its current state.
        path = f"/api/sessions/{quote(stored_id, safe='')}"
        query: Dict[str, Any] = {"profile": profile} if profile else {}
        snapshot = await self.http.raw("GET", path + "/mutation-snapshot" + ("?" + urlencode(query) if query else ""))
        if snapshot.status == 200 and isinstance(snapshot.json(), dict):
            snap = snapshot.json()
            if snap.get("exists") is False:
                return
            query.update(request_id=uuid.uuid4().hex, expected_revision=snap.get("runtime_revision") or 0)
            if snap.get("runtime_generation") is not None:
                query["expected_generation"] = snap["runtime_generation"]
        response = await self.http.raw("DELETE", path + ("?" + urlencode(query) if query else ""))
        if response.status not in (200, 204, 404):
            self.http.checked(response, "delete")

    # -- slash commands -------------------------------------------------------------------

    async def commands(self, profile: str, sid: str = "") -> Dict[str, Any]:
        """Hermes's command catalogue (``commands.catalog``): names, descriptions, argument modes.
        Empty for a Hermes without one."""
        params: Dict[str, Any] = {"profile": profile}
        if sid:
            params["session_id"] = sid
        try:
            return await self.gateway.call("commands.catalog", timeout=20, **params)
        except Unsupported:
            return {}

    async def run_command(self, profile: str, sid: str, text: str) -> Dict[str, Any]:
        """Run ``/name arg`` the way Hermes's own apps do: ``slash.exec`` first, and
        ``command.dispatch`` when Hermes says the command needs it (skills, bundles, input-taking
        commands). Answers one directive: ``exec``/``plugin`` with ``output``, ``send``/``skill``
        with a ``message`` to submit, ``prefill`` with a ``message`` for the box, or ``alias``."""
        name, _, arg = text.strip().lstrip("/").partition(" ")
        try:
            # Without the leading "/", as Hermes's desktop app sends it. Commands Hermes cannot answer
            # in-process start its command worker, which can be slow (or stuck) on some hosts.
            result = await self.gateway.call("slash.exec", timeout=COMMAND_TIMEOUT_S, session_id=sid,
                                             command=text.strip().lstrip("/"), profile=profile)
        except RpcError as exc:
            if isinstance(exc, Unsupported) or exc.code == 4018:
                try:
                    result = await self.gateway.call("command.dispatch", timeout=120, name=name.lower(),
                                                     arg=arg.strip() or None, session_id=sid, profile=profile)
                except Unsupported:
                    raise LanternError("This Hermes does not run commands from the desk. A newer Hermes does.") from None
            elif "unsupported_command" in f"{exc} {exc.data}":
                detail = exc.data.get("detail") if isinstance(exc.data, dict) else ""
                raise LanternError(f"/{name} is not available from the desk." + (f" {detail}" if detail else "")) from None
            else:
                raise
        except LanternError as exc:
            if "did not answer in time" in str(exc):
                raise LanternError(f"Hermes did not finish /{name} in time. Commands that need Hermes's command "
                                   "worker can be slow to start; try again in a minute.") from None
            raise
        if not result.get("type"):
            result = {**result, "type": "exec"}
        return result

    # -- the desk as one of Hermes's MCP servers --------------------------------------------

    async def mcp_servers(self, profile: str) -> List[Dict[str, Any]]:
        """Hermes's MCP servers for a profile (``GET /api/mcp/servers``); [] on a Hermes without the API."""
        response = await self.http.raw("GET", "/api/mcp/servers" + _profile_query(profile))
        if response.status in (404, 405):
            return []
        rows = self.http.checked(response, "MCP servers").get("servers") or []
        return [r for r in rows if isinstance(r, dict)]

    async def add_mcp_server(self, profile: str, name: str, url: str, token: str) -> None:
        """Add an HTTP MCP server with a bearer token (Hermes keeps the token in its own .env)."""
        body: Dict[str, Any] = {"name": name, "url": url, "auth": "header", "bearer_token": token}
        if profile and profile != "default":
            body["profile"] = profile
        response = await self.http.raw("POST", "/api/mcp/servers" + _profile_query(profile), body=body, timeout=30)
        if response.status in (404, 405):
            raise LanternError("This Hermes cannot add MCP servers from the desk. A newer Hermes can.")
        self.http.checked(response, "adding the desk to Hermes")

    async def remove_mcp_server(self, profile: str, name: str) -> None:
        response = await self.http.raw("DELETE", f"/api/mcp/servers/{quote(name, safe='')}" + _profile_query(profile))
        if response.status not in (200, 204, 404):
            self.http.checked(response, "removing the desk from Hermes")

    async def test_mcp_server(self, profile: str, name: str) -> Dict[str, Any]:
        """Hermes connects to the server and lists its tools: ``{ok, tools, error}``."""
        response = await self.http.raw("POST", f"/api/mcp/servers/{quote(name, safe='')}/test" + _profile_query(profile),
                                       body={}, timeout=60)
        if response.status >= 400:
            return {"ok": False, "error": response.detail() or f"Hermes answered {response.status}", "tools": []}
        body = response.json()
        return body if isinstance(body, dict) else {"ok": False, "error": "no answer", "tools": []}

    async def reload_mcp(self) -> str:
        """Ask Hermes to reconnect its MCP servers and refresh every open chat's tools. Confirmed
        up front: it costs Hermes its prompt cache once, which the desk accepts by registering."""
        try:
            result = await self.gateway.call("reload.mcp", timeout=120, confirm=True)
        except Unsupported:
            return "unsupported"
        return str(result.get("status") or "")

    # -- history --------------------------------------------------------------------------

    async def messages(self, profile: str, stored_id: str, limit: int = 60, offset: int = 0) -> List[Dict[str, Any]]:
        """Stored messages, oldest first: the latest ``limit`` after skipping ``offset`` newer ones."""
        query = {"limit": limit, "offset": offset, "order": "latest", "inline_images": "false"}
        if profile:
            query["profile"] = profile
        path = f"/api/sessions/{quote(stored_id, safe='')}"
        response = await self.http.raw("GET", path + "/messages?" + urlencode(query))
        if response.status == 404:
            return []  # a chat with no stored rows yet
        body = self.http.checked(response, "messages")
        if "order" not in body:
            # Before Hermes 0.20.1 the newest-first order is ignored and the oldest rows come back:
            # work out where the newest page starts from the chat's message count instead.
            detail = await self.http.raw("GET", path + ("?" + urlencode({"profile": profile}) if profile else ""))
            info = detail.json() if detail.status == 200 and isinstance(detail.json(), dict) else {}
            total = int((info.get("session") if isinstance(info.get("session"), dict) else info).get("message_count") or 0)
            start = max(0, total - offset - limit)
            count = max(0, min(limit, total - offset))
            if not count:
                return []
            old = {"limit": count, "offset": start, **({"profile": profile} if profile else {})}
            response = await self.http.raw("GET", path + "/messages?" + urlencode(old))
            body = self.http.checked(response, "messages")
        rows = body.get("messages") or []
        return [r for r in rows if isinstance(r, dict)]

    async def sessions(self, profile: str, query: str = "", limit: int = 30, offset: int = 0) -> List[Dict[str, Any]]:
        if query:
            found = await self.http.get("/api/sessions/search?" + urlencode(
                {"q": query, "limit": limit, "profile": profile, "exclude_sources": QUIET_SOURCES}))
            return [{"id": h.get("session_id") or h.get("id"), "title": h.get("title"), "preview": h.get("snippet"),
                     "source": h.get("source"), "last_active": h.get("last_active") or h.get("session_started"),
                     "message_count": h.get("message_count") or 0}
                    for h in found.get("results") or [] if h.get("session_id") or h.get("id")]
        listing = await self.http.get("/api/sessions?" + urlencode(
            {"limit": min(max(limit, 1), 100), "offset": max(offset, 0), "order": "recent", "min_messages": 1,
             "exclude_sources": QUIET_SOURCES, "profile": profile}))
        return [r for r in listing.get("sessions") or [] if isinstance(r, dict)
                and str(r.get("source") or "") not in NOT_CONVERSATIONS]

    # -- speech ---------------------------------------------------------------------------

    async def speak_stream(self, parts: "asyncio.Queue[Optional[str]]", on_start: Callable[[int], Awaitable[None]],
                           on_audio: Callable[[bytes], Awaitable[None]], stop: asyncio.Event,
                           profile: str = "") -> None:
        """Hermes's streaming text-to-speech: PCM (s16le mono) per sentence as it is synthesised.

        ``parts`` gives the text as it is written, then None. Hermes cuts it into sentences itself and
        speaks each at once, so the first is heard while the rest is still being written.
        Raises :class:`SpeechFallback` when Hermes's voice cannot stream; ``speak_once`` then works."""
        from websockets.asyncio.client import connect

        from websockets.exceptions import InvalidStatus

        ticket = (await self.http.post("/api/auth/ws-ticket", {}))["ticket"]
        scheme, rest = split_url(self.base)
        query = {"ticket": ticket, **({"profile": profile} if profile and profile != "default" else {})}
        try:
            ws = await connect(f"{scheme}://{rest}/api/audio/speak-stream?" + urlencode(query),
                               max_size=WS_MAX_BYTES, open_timeout=15)
        except InvalidStatus as exc:  # a Hermes without streaming speech: try the whole clip instead
            log.info("speak-stream unavailable (%s); using the whole clip", exc)
            raise SpeechFallback() from None
        async with ws:
            moved = time.monotonic()

            async def feed() -> None:
                nonlocal moved
                while (part := await parts.get()) is not None:
                    await ws.send(json.dumps({"text": part}))
                await ws.send(json.dumps({"done": True}))
                moved = time.monotonic()

            feeder = asyncio.ensure_future(feed())
            stopper = asyncio.ensure_future(stop.wait())
            receive = asyncio.ensure_future(ws.recv())
            try:
                while True:
                    done, _ = await asyncio.wait({receive, stopper}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
                    if stopper in done:
                        await ws.send(json.dumps({"stop": True}))
                        return
                    if not done:
                        # Quiet is only wrong once it has all the words: until then Hermes may be thinking.
                        if feeder.done() and time.monotonic() - moved > 60:
                            raise LanternError("Hermes stopped sending speech.")
                        continue
                    message = receive.result()
                    moved = time.monotonic()
                    receive = asyncio.ensure_future(ws.recv())
                    if isinstance(message, (bytes, bytearray)):
                        await on_audio(bytes(message))
                        continue
                    frame = json.loads(message)
                    kind = frame.get("type")
                    if kind == "start":
                        await on_start(int(frame.get("sample_rate") or 24000))
                    elif kind == "end":
                        return
                    elif kind == "fallback":
                        raise SpeechFallback()
                    elif kind == "error":
                        raise LanternError(str(frame.get("message") or "Hermes could not speak that."))
            finally:
                for task in (feeder, stopper, receive):
                    task.cancel()
                await asyncio.gather(feeder, stopper, receive, return_exceptions=True)

    async def speak_once(self, text: str, profile: str = "") -> Dict[str, Any]:
        """The whole reply as one audio file (``/api/audio/speak``): ``{data_url, mime_type}``."""
        path = "/api/audio/speak" + (("?" + urlencode({"profile": profile})) if profile and profile != "default" else "")
        response = await self.http.raw("POST", path, body={"text": text[:4000]}, timeout=120)
        if response.status in (404, 405):
            self.speech_ok = False
            raise LanternError("This Hermes cannot read replies aloud. A newer Hermes can.")
        return self.http.checked(response, "speech")


class SpeechFallback(LanternError):
    """Hermes's voice cannot stream; ask for the whole clip with ``speak_once`` instead."""
