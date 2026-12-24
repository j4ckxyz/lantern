"""The desk's screen talks to the service here: a WebSocket and the pictures it shows, on 127.0.0.1.

One small server (the ``websockets`` library the service already uses answers plain HTTP GETs
before any WebSocket handshake), so there is nothing else to install. Every path needs the per-boot
token, as ``?t=<token>``: the screen reads it from the start address the service writes for its
account. ``docs/local-api.md`` describes the paths.
"""

from __future__ import annotations

import base64
import logging
import re
import secrets
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from .errors import LanternError

if TYPE_CHECKING:
    from .service import Service

log = logging.getLogger("lantern.bridge")

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_PROFILE = re.compile(r"^[\w.-]{1,64}$")


class Bridge:
    def __init__(self, service: "Service", host: str = "127.0.0.1", port: int = 8765, dev: bool = False,
                 token: str = ""):
        self.service = service
        self.host, self.port = host, port
        self.dev = dev
        self.token = "dev" if dev else (token or secrets.token_urlsafe(24))
        self._server = None
        self._avatars: Dict[str, Tuple[bytes, str]] = {}

    @property
    def start_url(self) -> str:
        return f"http://{self.host}:{self.bound_port}/?t={self.token}"

    @property
    def bound_port(self) -> int:
        if self._server is not None:
            for sock in self._server.sockets:
                return sock.getsockname()[1]
        return self.port

    async def start(self) -> None:
        self._server = await serve(self._handle, self.host, self.port, process_request=self._process,
                                   max_size=1_000_000, server_header="lantern", compression=None)
        log.info("waiting for the screen at http://%s:%s/", self.host, self.bound_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- requests --------------------------------------------------------------------------

    def _allowed(self, query: Dict[str, Any]) -> bool:
        return secrets.compare_digest((query.get("t") or [""])[0].encode(), self.token.encode())

    async def _process(self, connection: ServerConnection, request: Request) -> Optional[Response]:
        parts = urlsplit(request.path)
        path, query = unquote(parts.path), parse_qs(parts.query)
        if not self._allowed(query):
            return _plain(403, "This is only for the desk's own screen.")
        if path == "/ws":
            return None  # carry on with the WebSocket handshake
        try:
            if path.startswith("/media/"):
                body, mime = await self.service.media_bytes(path[len("/media/"):])
                return _ranged(request, body, mime)
            if path == "/proxy/image":
                body, mime = await self.service.fetcher.image((query.get("url") or [""])[0])
                if mime == "image/svg+xml":
                    return _bytes(200, body, mime, cache="private, max-age=86400",
                                  extra={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
                return _bytes(200, body, mime, cache="private, max-age=86400")
            if path == "/art/now":
                return _bytes(200, *self.service.music.art_bytes())
            if path.startswith("/art/jellyfin/"):
                body, mime = await self.service.jellyfin_picture(path[len("/art/jellyfin/"):])
                return _bytes(200, body, mime, cache="private, max-age=86400")
            if path.startswith("/scene/picture/"):
                return _bytes(200, *self.service.desk.scenes.picture_bytes(path[len("/scene/picture/"):]))
            if path.startswith("/avatar/"):
                return await self._avatar(path[len("/avatar/"):])
            return _plain(404, "Not found.")
        except LanternError as exc:
            return _plain(404 if "No such" in str(exc) else 502, str(exc))
        except (ConnectionError, OSError) as exc:
            return _plain(502, f"Could not fetch that: {exc}")

    async def _avatar(self, profile: str) -> Response:
        if not _PROFILE.match(profile):
            return _plain(404, "Not found.")
        if profile not in self._avatars:
            asset = await self.service.avatar(profile)
            if not asset:
                return _plain(404, "No avatar.")
            data_url = str(asset.get("data") or "")
            header, _, encoded = data_url.partition(",")
            mime = str(asset.get("mime") or header[5:].split(";")[0] or "image/png")
            self._avatars[profile] = (base64.b64decode(encoded), mime)
        body, mime = self._avatars[profile]
        return _bytes(200, body, mime, cache="private, max-age=600")

    def forget_avatars(self) -> None:
        self._avatars.clear()

    # -- the WebSocket ---------------------------------------------------------------------

    async def _handle(self, connection: ServerConnection) -> None:
        await self.service.serve_screen(connection)


def _headers(mime: str, length: int, cache: str = "no-store", extra: Optional[Dict[str, str]] = None) -> Headers:
    headers = Headers()
    headers["Content-Type"] = mime + ("; charset=utf-8" if mime.startswith("text/") else "")
    headers["Content-Length"] = str(length)
    headers["Cache-Control"] = cache
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Connection"] = "close"
    for key, value in (extra or {}).items():
        headers[key] = value
    return headers


def _bytes(status: int, body: bytes, mime: str, cache: str = "no-store", extra: Optional[Dict[str, str]] = None) -> Response:
    reason = {200: "OK", 206: "Partial Content"}.get(status, "OK")
    return Response(status, reason, _headers(mime, len(body), cache, extra), body)


def _plain(status: int, text: str) -> Response:
    reasons = {403: "Forbidden", 404: "Not Found", 416: "Range Not Satisfiable", 502: "Bad Gateway", 503: "Service Unavailable"}
    body = (text + "\n").encode()
    return Response(status, reasons.get(status, "Error"), _headers("text/plain", len(body)), body)


def _ranged(request: Request, body: bytes, mime: str) -> Response:
    """Media with ``Range`` support, so an audio player can seek."""
    wanted = request.headers.get("Range", "")
    match = _RANGE.match(wanted.strip()) if wanted else None
    extra = {"Accept-Ranges": "bytes"}
    if not match or not (match.group(1) or match.group(2)):
        return _bytes(200, body, mime, cache="private, max-age=3600", extra=extra)
    size = len(body)
    if match.group(1):
        start = int(match.group(1))
        end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
    else:
        start, end = max(size - int(match.group(2)), 0), size - 1
    if start >= size or start > end:
        response = _plain(416, "Range not satisfiable.")
        response.headers["Content-Range"] = f"bytes */{size}"
        return response
    extra["Content-Range"] = f"bytes {start}-{end}/{size}"
    return _bytes(206, body[start:end + 1], mime, cache="private, max-age=3600", extra=extra)
