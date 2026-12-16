"""One connection to ``lantern run`` from the small display or ``lantern talk``: events in,
operations out (``docs/local-api.md``).

On the device this is the screen's WebSocket on 127.0.0.1 with this boot's token, read from the
start URL file the service writes for the kiosk account. From a shell it can be the service's
Unix socket instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional
from urllib.parse import parse_qs, quote, urlsplit

from .. import config
from ..errors import LanternError

DEFAULT_URL_FILE = "/run/lantern/start-url"
SOCKET_LIMIT = 8 * 1024 * 1024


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


class Link:
    _numbers = itertools.count(1)

    def __init__(self, socket_path: Optional[str] = None, url_file: Optional[str] = None):
        self.socket_path, self.url_file = socket_path, url_file
        self._ws: Any = None
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._pending: Dict[str, "asyncio.Future[Dict[str, Any]]"] = {}

    async def __aenter__(self) -> "Link":
        url = None if self.socket_path else screen_url(self.url_file or DEFAULT_URL_FILE)
        if url:
            from websockets.asyncio.client import connect

            self._ws = await connect(url, max_size=None, open_timeout=10, ping_interval=20)
        else:
            path = self.socket_path or str(config.socket_path())
            self._reader, self._writer = await asyncio.open_unix_connection(path, limit=SOCKET_LIMIT)
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def close(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(LanternError("The connection to Lantern closed."))
        self._pending.clear()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
            self._ws = None
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        """Everything the service sends, except the answers to this link's own requests."""
        while True:
            if self._ws is not None:
                try:
                    raw = await self._ws.recv()
                except Exception:  # closed: the caller reconnects
                    return
                if not isinstance(raw, str):  # binary frames are spoken audio: not for this screen
                    continue
            else:
                assert self._reader is not None
                raw = await self._reader.readline()
                if not raw:
                    return
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "result" and msg.get("req") in self._pending:
                future = self._pending.pop(msg["req"])
                if not future.done():
                    future.set_result(msg)
                continue
            yield msg

    async def send(self, op: str, **fields: Any) -> None:
        """An operation whose answer nobody waits for (a failure still comes back as a result)."""
        await self._write({"op": op, **fields})

    async def request(self, op: str, timeout: float = 30, **fields: Any) -> Dict[str, Any]:
        """An operation and its answer. Raises :class:`LanternError` with the service's sentence."""
        req = f"d{next(self._numbers)}"
        future: "asyncio.Future[Dict[str, Any]]" = asyncio.get_running_loop().create_future()
        self._pending[req] = future
        try:
            await self._write({"op": op, "req": req, **fields})
            answer = await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(req, None)
        if not answer.get("ok"):
            raise LanternError(str(answer.get("error") or "That did not work."))
        return answer

    async def call(self, op: str, timeout: float = 30, **fields: Any) -> Dict[str, Any]:
        """:meth:`request` for when nothing else is reading the events (answers arrive with them)."""
        async def drain() -> None:
            async for _ in self.events():
                pass

        reading = asyncio.ensure_future(drain())
        try:
            return await self.request(op, timeout, **fields)
        finally:
            reading.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reading

    async def _write(self, msg: Dict[str, Any]) -> None:
        data = json.dumps(msg, separators=(",", ":"))
        if self._ws is not None:
            await self._ws.send(data)
        elif self._writer is not None:
            self._writer.write(data.encode() + b"\n")
            await self._writer.drain()
        else:
            raise LanternError("Not connected to Lantern.")
