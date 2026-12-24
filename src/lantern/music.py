"""What is playing, for the lock screen: on the owner's Jellyfin (jellyfin.py), else on Spotify. The
desk asks them itself, so nothing here uses Hermes's model or its Spotify sign-in.

``lantern spotify`` signs the desk in (PKCE: a Client ID and no secret) for one permission,
``user-read-currently-playing``: it can see what is playing and nothing else. It cannot control
playback, or read playlists, the library or the account. What is kept (``spotify.json``, mode
0600, readable only by the service's account) is the Client ID and the refresh token; the hour-long
access token stays in memory. Spotify ends a sign-in after six months.

The service asks only while the lock screen shows and the ``now_playing`` setting is on, and
forgets the track as soon as either stops. A scene that follows the music (scenes.py) is the one
exception: while it shows, the last track and its cover are kept (``art.json``, ``art.bin``), so the
wallpaper stays when the music ends. The screen gets words and a picture's address on the
service, never a token. Nothing here logs the token or what is playing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlsplit

from . import config, jellyfin
from .errors import LanternError
from .links import proxied

log = logging.getLogger("lantern.music")

SCOPE = "user-read-currently-playing"
# The address Hermes's own Spotify plugin registers, so one Spotify app does for both. Nothing
# listens there on the desk: the person copies the address the browser ends on.
REDIRECT = "http://127.0.0.1:43827/spotify/callback"
ACCOUNTS = "https://accounts.spotify.com"
API = "https://api.spotify.com"
PLAYING_S = 10.0   # how often to ask while something plays; sooner when the track is about to end
QUIET_S = 15.0     # and while nothing does
TROUBLE_S = 60.0   # after an error; also how long the last track stays up without a fresh answer
REFUSED_S = 600.0
MAX_BYTES = 1_000_000
TIMEOUT_S = 10
_CLIENT_ID = re.compile(r"^[0-9A-Za-z]{16,64}$")
SIGN_IN_AGAIN = "Spotify needs signing in again. Over SSH, run: lantern spotify"


class NotSignedIn(LanternError):
    pass


class Busy(LanternError):
    """Spotify asked the desk to wait."""

    def __init__(self, seconds: float):
        super().__init__("Spotify is busy.")
        self.seconds = seconds


def accounts_url() -> str:
    """Spotify's sign-in service, or a stand-in for tests. Only this process's own environment can
    set it, so no client can send the token elsewhere."""
    return os.environ.get("LANTERN_SPOTIFY_ACCOUNTS_URL") or ACCOUNTS


def api_url() -> str:
    return os.environ.get("LANTERN_SPOTIFY_API_URL") or API


# -- the sign-in ------------------------------------------------------------------------------------

def store_path(home: Path) -> Path:
    return home / "spotify.json"


def load(home: Path) -> Dict[str, Any]:
    saved = config.read_json(store_path(home), {})
    return saved if isinstance(saved, dict) else {}


def save(home: Path, values: Dict[str, Any]) -> None:
    config.write_private(store_path(home), json.dumps(values, indent=1) + "\n")


def signed_in(home: Path) -> bool:
    return bool(load(home).get("refresh_token"))


def forget(home: Path) -> None:
    store_path(home).unlink(missing_ok=True)


class SignIn:
    """One sign-in: ``url`` for the browser, then ``finish`` with the address it ended on."""

    def __init__(self, client_id: str):
        self.client_id = client_id.strip()
        if not _CLIENT_ID.match(self.client_id):
            raise LanternError("That doesn't look like a Spotify Client ID (letters and digits, usually 32).")
        self.extra: List[str] = []  # permissions Spotify gave beyond the one asked for
        self.verifier = secrets.token_urlsafe(64)
        self.state = secrets.token_urlsafe(16)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        self.url = f"{accounts_url()}/authorize?" + urlencode({
            "client_id": self.client_id, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPE,
            "state": self.state, "code_challenge_method": "S256", "code_challenge": challenge})

    def finish(self, address: str) -> Dict[str, Any]:
        """Trade the code in ``address`` for a sign-in, ready to ``save``."""
        query = parse_qs(urlsplit(address.strip()).query)
        first = lambda key: (query.get(key) or [""])[0]  # noqa: E731
        if first("error"):
            raise LanternError("Spotify was not given permission, so nothing changed.")
        if not first("code"):
            raise LanternError("That address has no code in it. Copy the whole address from the browser's address "
                               f"bar after agreeing: it starts with {REDIRECT}")
        if not secrets.compare_digest(first("state").encode(), self.state.encode()):
            raise LanternError("That address is from another sign-in. Run lantern spotify again.")
        status, answer, _ = _post_token({"grant_type": "authorization_code", "code": first("code"),
                                         "redirect_uri": REDIRECT, "client_id": self.client_id,
                                         "code_verifier": self.verifier})
        if status != 200 or not answer.get("refresh_token"):
            raise LanternError(f"Spotify refused the sign-in ({_why(status, answer)}). Run lantern spotify again.")
        # Hermes shares the Spotify app, so check that none of its wider permissions came along.
        self.extra = sorted(set(str(answer.get("scope") or "").split()) - {SCOPE})
        return {"client_id": self.client_id, "refresh_token": str(answer["refresh_token"]),
                "signed_in": int(time.time())}


def _why(status: int, answer: Dict[str, Any]) -> str:
    """Spotify's reason: its error's name, never anything that was sent."""
    error = answer.get("error")
    return error if isinstance(error, str) and re.match(r"^[a-z_]{1,40}$", error) else f"error {status}"


# -- talking to Spotify -----------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any):  # a token never follows a redirect
        return None


def _call(request: urllib.request.Request) -> Tuple[int, Dict[str, Any], float]:
    """``(status, answer, seconds to wait)``."""
    try:
        response = urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        status = response.getcode()
        body = response.read(MAX_BYTES + 1)
        try:
            wait = float(response.headers.get("Retry-After") or 0)
        except ValueError:
            wait = 0.0
    if len(body) > MAX_BYTES:
        raise LanternError("Spotify's answer was too long.")
    try:
        answer = json.loads(body) if body else {}
    except ValueError:
        answer = {}
    return status, answer if isinstance(answer, dict) else {}, wait


def _post_token(form: Dict[str, str]) -> Tuple[int, Dict[str, Any], float]:
    try:
        return _call(urllib.request.Request(f"{accounts_url()}/api/token", data=urlencode(form).encode(), method="POST",
                                            headers={"Content-Type": "application/x-www-form-urlencoded"}))
    except OSError as exc:
        raise LanternError("Can't reach Spotify right now.") from exc


def _words(value: Any, limit: int = 300) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()[:limit] if isinstance(value, str) else ""


def _art(images: Any) -> Optional[str]:
    """The middle-sized cover (about 300 px): enough for any of the desk's screens."""
    rows = [i for i in images if isinstance(i, dict) and str(i.get("url") or "").startswith("https://")] \
        if isinstance(images, list) else []
    if not rows:
        return None
    big = [i for i in rows if isinstance(i.get("width"), int) and i["width"] >= 200]
    chosen = min(big, key=lambda i: i["width"]) if big else rows[0]
    return proxied(chosen["url"])


def read_track(answer: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the lock screen shows of Spotify's answer: None unless something is playing."""
    item = answer.get("item")
    if answer.get("is_playing") is not True or not isinstance(item, dict):
        return None
    title = _words(item.get("name"))
    if not title:
        return None
    if item.get("type") == "episode":
        show = item.get("show") if isinstance(item.get("show"), dict) else {}
        return {"kind": "episode", "source": "spotify", "title": title, "by": _words(show.get("name")),
                "art": _art(item.get("images") or show.get("images"))}
    artists = item.get("artists") if isinstance(item.get("artists"), list) else []
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    return {"kind": "track", "source": "spotify", "title": title,
            "by": ", ".join(filter(None, (_words(a.get("name")) for a in artists if isinstance(a, dict)))),
            "art": _art(album.get("images"))}


class Music:
    """The track on the lock screen, asked for only while ``wanted`` says someone could see it."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None], wanted: Callable[[], bool],
                 follow: Callable[[], bool] = lambda: False,
                 cover: Optional[Callable[[str], Awaitable[Tuple[bytes, str]]]] = None,
                 restyle: Callable[[], bool] = lambda: False):
        self.home, self.emit, self.wanted = home, emit, wanted
        self.follow, self.cover, self.restyle = follow, cover, restyle  # for a scene that follows the music
        saved = config.read_json(home / "art.json", None)
        self.last: Optional[Dict[str, Any]] = saved if isinstance(saved, dict) and saved.get("title") else None
        self.track: Optional[Dict[str, Any]] = None
        self._access, self._access_until = "", 0.0
        self._for = ""  # the refresh token the access token came from
        self._fresh = 0.0  # when Spotify last answered (monotonic)
        self._not_before = 0.0  # Spotify asked for quiet until then (monotonic)
        self._wake = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    def public(self) -> Optional[Dict[str, Any]]:
        return dict(self.track) if self.track else None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def check(self) -> None:
        """Something changed (the lock, the setting, the sign-in): look again now."""
        if not self.wanted() or not self._anywhere():
            self._show(None)
        if self.last and not self.follow():
            self._forget()
        self._wake.set()

    def _anywhere(self) -> bool:
        return signed_in(self.home) or jellyfin.configured(self.home)

    # -- the last cover, for a scene that follows the music -----------------------------------------

    def art(self) -> Optional[Dict[str, Any]]:
        """The track a scene may follow: the one playing, or the last. None unless a scene does."""
        if self.last is None or not self.follow():
            return None
        out = {k: self.last.get(k) for k in ("title", "by", "source", "cover")}
        out["playing"] = self.track is not None
        out["restyle"] = self.last.get("source") != "spotify" or self.restyle()
        return out

    def art_bytes(self) -> Tuple[bytes, str]:
        try:
            return (self.home / "art.bin").read_bytes(), str((self.last or {}).get("mime") or "image/jpeg")
        except OSError:
            raise LanternError("No such picture.") from None

    def _forget(self) -> None:
        self.last = None
        for name in ("art.json", "art.bin"):
            (self.home / name).unlink(missing_ok=True)
        self.emit({"type": "art", "art": None})

    async def _remember(self, track: Optional[Dict[str, Any]]) -> None:
        """Keep the cover of what is playing, once, while a scene follows it."""
        if not self.follow():
            return
        if track is not None and (self.last is None or any(self.last.get(k) != track.get(k) for k in ("title", "by", "art"))):
            new = {k: track.get(k) for k in ("title", "by", "source", "art")}
            if track.get("art") and self.cover is not None:
                try:
                    body, mime = await self.cover(str(track["art"]))
                    # Its own address by its contents, so the screen knows a new one from the same again.
                    new.update(mime=mime, cover=f"/art/now?v={hashlib.sha256(body).hexdigest()[:12]}")
                    part = self.home / "art.part"
                    part.write_bytes(body)
                    part.replace(self.home / "art.bin")
                except (LanternError, OSError) as exc:
                    log.info("the cover could not be fetched: %s", type(exc).__name__)
            self.last = new
            config.write_private(self.home / "art.json", json.dumps(new) + "\n")

    def _tell_art(self) -> None:
        now = self.art()
        if now != getattr(self, "_told", None):
            self._told = now
            self.emit({"type": "art", "art": now})

    def _show(self, track: Optional[Dict[str, Any]]) -> None:
        if track != self.track:
            self.track = track
            self.emit({"type": "music", "music": self.public()})
        if self.last:
            self._tell_art()

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            wait: Optional[float] = None  # until something changes
            if self.wanted() and self._anywhere():
                wait = self._not_before - time.monotonic()
                if wait <= 0:
                    wait = await self._ask()
            else:
                self._show(None)
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except asyncio.TimeoutError:
                pass

    async def _ask(self) -> float:
        """Ask once and show the answer. Returns how long to wait before the next."""
        saved = jellyfin.load(self.home)
        if saved:
            try:
                client = jellyfin.Client(saved["url"], saved["key"], str(saved.get("user") or ""))
                track = await asyncio.to_thread(client.playing)
            except LanternError as exc:
                log.info("%s", exc)
                track = None
            if track is not None and self.wanted():
                self._fresh = time.monotonic()
                await self._remember(track)
                self._show(track)
                return PLAYING_S
        if not signed_in(self.home):
            self._show(None)
            return QUIET_S
        try:
            answer = await asyncio.to_thread(self._playing)
        except NotSignedIn as exc:
            log.warning("%s", exc)
            self._show(None)
            return REFUSED_S
        except Busy as exc:
            self._not_before = time.monotonic() + exc.seconds
            self._fade()
            return exc.seconds
        except Exception as exc:  # the network, or an answer nobody expected: try again later
            log.info("Spotify: %s", exc if isinstance(exc, LanternError) else type(exc).__name__)
            self._fade()
            return TROUBLE_S
        self._fresh = time.monotonic()
        # The lock may have opened, or the setting gone off, while Spotify was answering.
        track = read_track(answer) if self.wanted() else None
        await self._remember(track)
        self._show(track)
        if track is None:
            return QUIET_S
        item, at = answer["item"], answer.get("progress_ms")
        length = item.get("duration_ms")
        if isinstance(length, (int, float)) and isinstance(at, (int, float)):
            return min(PLAYING_S, max(2.0, (length - at) / 1000 + 1.0))
        return PLAYING_S

    def _fade(self) -> None:
        """No fresh answer: the last track stays a little while, then goes."""
        if time.monotonic() - self._fresh > TROUBLE_S:
            self._show(None)

    # -- on a worker thread --------------------------------------------------------------------

    def _playing(self) -> Dict[str, Any]:
        for attempt in (0, 1):
            token = self._token(renew=attempt == 1)
            status, answer, wait = _call(urllib.request.Request(
                f"{api_url()}/v1/me/player/currently-playing?additional_types=track,episode",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}))
            if status != 401:
                break
        if status == 204:
            return {}
        if status == 200:
            return answer
        if status == 429:
            raise Busy(max(wait, QUIET_S))
        if status in (401, 403):
            raise NotSignedIn(f"Spotify refused to say what is playing (error {status}). lantern spotify signs in again.")
        raise LanternError(f"Spotify answered with error {status}.")

    def _token(self, renew: bool) -> str:
        saved = load(self.home)
        refresh = str(saved.get("refresh_token") or "")
        if not refresh:
            raise NotSignedIn(SIGN_IN_AGAIN)
        if self._access and not renew and refresh == self._for and time.monotonic() < self._access_until:
            return self._access
        status, answer, wait = _post_token({"grant_type": "refresh_token", "refresh_token": refresh,
                                            "client_id": str(saved.get("client_id") or "")})
        if status == 429:
            raise Busy(max(wait, QUIET_S))
        if status in (400, 401) and answer.get("error") == "invalid_grant":
            # Over (six months), taken away on Spotify's site, or replaced: it will never work again.
            if load(self.home).get("refresh_token") == refresh:
                save(self.home, {"client_id": saved.get("client_id"), "ended": True})
            raise NotSignedIn(SIGN_IN_AGAIN)
        if status != 200 or not answer.get("access_token"):
            raise LanternError(f"Spotify would not renew the sign-in ({_why(status, answer)}).")
        self._access = str(answer["access_token"])
        lasts = answer.get("expires_in")
        self._access_until = time.monotonic() + max(60.0, (lasts if isinstance(lasts, (int, float)) else 3600) - 120)
        newer = str(answer.get("refresh_token") or refresh)
        # Someone may have signed in again (or out) meanwhile: their sign-in stays.
        if newer != refresh and load(self.home).get("refresh_token") == refresh:
            save(self.home, {**saved, "refresh_token": newer})
        self._for = newer
        return self._access
