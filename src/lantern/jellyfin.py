"""What is playing on the owner's Jellyfin, for the lock screen.

``lantern jellyfin`` keeps the server's address, an API key and whose listening to follow
(``jellyfin.json``, mode 0600, readable only by the service's account). A Jellyfin is usually on the
home network or the tailnet, where ``links.py`` refuses to go, so it is fetched here instead: from
the one address the owner typed, for two fixed kinds of path, with redirects refused. Hermes can
name neither the address nor a path, so this opens nothing else on the network to it.

The key goes in a header, never in an address, a log line or anything the screen or Hermes sees.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from . import __version__, config
from .errors import LanternError

TIMEOUT_S = 6
MAX_JSON, MAX_IMAGE = 4_000_000, 6_000_000
_ID = re.compile(r"^[0-9a-fA-F-]{8,40}$")
_KEY = re.compile(r"^[0-9A-Za-z._-]{8,200}$")
_TYPES = ("Audio", "MusicVideo", "Movie", "Episode", "AudioBook")


def store_path(home: Path) -> Path:
    return home / "jellyfin.json"


def load(home: Path) -> Dict[str, str]:
    saved = config.read_json(store_path(home), {})
    return saved if isinstance(saved, dict) and saved.get("url") and saved.get("key") else {}


def configured(home: Path) -> bool:
    return bool(load(home))


def save(home: Path, url: str, key: str, user: str) -> None:
    config.write_private(store_path(home), json.dumps({"url": url, "key": key, "user": user}, indent=1) + "\n")


def forget(home: Path) -> None:
    store_path(home).unlink(missing_ok=True)


def clean_url(text: str) -> str:
    """The server's address as typed: ``jellyfin.lan:8096`` is http, a bare https one keeps its path."""
    text = text.strip().rstrip("/")
    if "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment \
            or port == -1:
        raise LanternError("That is not a Jellyfin address. It looks like http://jellyfin.local:8096")
    return text


def clean_key(text: str) -> str:
    if not _KEY.match(text.strip()):
        raise LanternError("That doesn't look like a Jellyfin API key (Dashboard, then API Keys).")
    return text.strip()


class Client:
    def __init__(self, url: str, key: str, user: str = ""):
        self.base, self.key, self.user = clean_url(url), key, user

    def _get(self, path: str, limit: int) -> Tuple[str, bytes]:
        parts = urlsplit(self.base)
        if parts.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                parts.hostname, parts.port, timeout=TIMEOUT_S, context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=TIMEOUT_S)
        try:
            conn.request("GET", parts.path.rstrip("/") + path, headers={
                "Authorization": f'MediaBrowser Client="Lantern", Device="Desk", DeviceId="lantern", '
                                 f'Version="{__version__}", Token="{self.key}"',
                "Accept": "application/json, image/*"})
            answer = conn.getresponse()
            if answer.status in (401, 403):
                raise LanternError("Jellyfin refused the API key. Run lantern jellyfin again.")
            if answer.status != 200:  # a redirect too: the key never follows one
                raise LanternError(f"Jellyfin answered with {answer.status}.")
            body = answer.read(limit + 1)
            if len(body) > limit:
                raise LanternError("Jellyfin's answer was too long.")
            return (answer.getheader("Content-Type") or "").split(";")[0].strip().lower(), body
        except (OSError, http.client.HTTPException) as exc:
            raise LanternError(f"Can't reach Jellyfin ({type(exc).__name__}).") from exc
        finally:
            conn.close()

    def _json(self, path: str) -> Any:
        try:
            return json.loads(self._get(path, MAX_JSON)[1])
        except ValueError:
            raise LanternError("That address did not answer as Jellyfin does.") from None

    def users(self) -> List[str]:
        """Everyone on the server, which also shows that the address and key work."""
        rows = self._json("/Users")
        return [str(u["Name"]) for u in rows if isinstance(u, dict) and u.get("Name")] if isinstance(rows, list) else []

    def playing(self) -> Optional[Dict[str, Any]]:
        rows = self._json("/Sessions?activeWithinSeconds=900")
        return read_sessions(rows if isinstance(rows, list) else [], self.user)

    def picture(self, item: str) -> Tuple[bytes, str]:
        if not _ID.match(item):
            raise LanternError("No such picture.")
        mime, body = self._get(f"/Items/{quote(item)}/Images/Primary?maxWidth=720&quality=90", MAX_IMAGE)
        if not mime.startswith("image/"):
            raise LanternError("No such picture.")
        return body, mime


def _words(value: Any, limit: int = 300) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()[:limit] if isinstance(value, str) else ""


def read_sessions(rows: List[Any], user: str) -> Optional[Dict[str, Any]]:
    """The track in Jellyfin's sessions, as ``music`` events have it: music before anything else, and
    only what ``user`` plays (everyone's, when that is empty)."""
    found = []
    for row in rows:
        if not isinstance(row, dict) or (user and str(row.get("UserName") or "").lower() != user.lower()):
            continue
        item, state = row.get("NowPlayingItem"), row.get("PlayState")
        if not isinstance(item, dict) or (isinstance(state, dict) and state.get("IsPaused") is True):
            continue
        if item.get("Type") in _TYPES and _words(item.get("Name")):
            found.append(item)
    if not found:
        return None
    item = min(found, key=lambda i: _TYPES.index(i["Type"]))
    artists = item.get("Artists") if isinstance(item.get("Artists"), list) else []
    by = ", ".join(filter(None, map(_words, artists))) or _words(item.get("AlbumArtist") or item.get("SeriesName"))
    tags = item.get("ImageTags") if isinstance(item.get("ImageTags"), dict) else {}
    # A track's cover is usually its album's.
    cover = item.get("Id") if tags.get("Primary") else item.get("AlbumId") if item.get("AlbumPrimaryImageTag") else \
        item.get("SeriesId") if item.get("SeriesPrimaryImageTag") else None
    return {"kind": "track", "title": _words(item["Name"]), "by": by[:300], "source": "jellyfin",
            "art": f"/art/jellyfin/{cover}" if _ID.match(str(cover or "")) else None}
