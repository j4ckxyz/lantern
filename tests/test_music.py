"""What is playing on Spotify: the sign-in, asking, and what reaches the lock screen."""

from __future__ import annotations

import http.server
import json
import threading
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import desk, until
from lantern import cli, config, music
from lantern.errors import LanternError

CLIENT = "0123456789abcdef0123456789abcdef"
ART = "https://i.scdn.co/image/"
TRACK = {"is_playing": True, "progress_ms": 1000, "currently_playing_type": "track", "item": {
    "type": "track", "name": "Clair de lune", "duration_ms": 300000,
    "artists": [{"name": "Ada"}, {"name": "Grace"}],
    "album": {"images": [{"url": ART + "big", "width": 640}, {"url": ART + "mid", "width": 300},
                         {"url": ART + "small", "width": 64}]}}}


class FakeSpotify:
    def __init__(self) -> None:
        self.refresh = "refresh-1"
        self.scope = music.SCOPE
        self.playing: Any = TRACK
        self.status = 200
        self.tokens: List[Dict[str, str]] = []
        self.asked: List[str] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, status: int, answer: Any) -> None:
                out = b"" if answer is None else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(out)))
                if status == 429:
                    self.send_header("Retry-After", "40")
                self.end_headers()
                self.wfile.write(out)

            def do_POST(self) -> None:  # noqa: N802
                form = {k: v[0] for k, v in
                        parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                fake.tokens.append(form)
                if form["grant_type"] == "refresh_token":
                    if form["refresh_token"] != fake.refresh:
                        return self._send(400, {"error": "invalid_grant"})
                    fake.refresh += "+"
                self._send(200, {"access_token": f"access-{len(fake.tokens)}", "expires_in": 3600,
                                 "refresh_token": fake.refresh, "scope": fake.scope})

            def do_GET(self) -> None:  # noqa: N802
                fake.asked.append(self.headers["Authorization"])
                if self.headers["Authorization"] != f"Bearer access-{len(fake.tokens)}":
                    return self._send(401, {})
                self._send(204, None) if fake.playing is None else self._send(fake.status, fake.playing)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def spotify(monkeypatch):
    fake = FakeSpotify()
    monkeypatch.setenv("LANTERN_SPOTIFY_ACCOUNTS_URL", fake.url)
    monkeypatch.setenv("LANTERN_SPOTIFY_API_URL", fake.url)
    try:
        yield fake
    finally:
        fake.server.shutdown()
        fake.server.server_close()


def sign_in(home) -> None:
    music.save(home, {"client_id": CLIENT, "refresh_token": "refresh-1"})


def test_the_track_is_read_and_everything_else_is_nothing():
    track = music.read_track(TRACK)
    assert track["title"] == "Clair de lune" and track["by"] == "Ada, Grace" and track["kind"] == "track"
    assert track["art"].startswith("/proxy/image?url=") and track["art"].endswith("mid")
    episode = {"is_playing": True, "item": {"type": "episode", "name": "One", "images": [], "show": {"name": "Pod"}}}
    assert music.read_track(episode) == {"kind": "episode", "title": "One", "by": "Pod", "art": None, "source": "spotify"}
    for nothing in ({}, {**TRACK, "is_playing": False}, {"is_playing": True, "item": None}, {"is_playing": True, "item": []}):
        assert music.read_track(nothing) is None
    odd = {"is_playing": True, "item": {"name": "x", "artists": [None, {"name": 3}],
                                        "album": {"images": [{"url": "http://127.0.0.1/x"}, 4]}}}
    assert music.read_track(odd) == {"kind": "track", "title": "x", "by": "", "art": None, "source": "spotify"}


def test_signing_in_asks_for_one_permission_and_checks_the_answer(spotify):
    s = music.SignIn(CLIENT)
    asked = parse_qs(urlsplit(s.url).query)
    assert asked["scope"] == ["user-read-currently-playing"] and asked["code_challenge_method"] == ["S256"]
    assert s.verifier not in s.url
    for bad in ("nonsense", f"{music.REDIRECT}?error=access_denied&state={s.state}",
                f"{music.REDIRECT}?code=c&state=other"):
        with pytest.raises(LanternError):
            s.finish(bad)
    assert not spotify.tokens
    values = s.finish(f" {music.REDIRECT}?code=c&state={s.state}\n")
    assert values["refresh_token"] == "refresh-1" and values["client_id"] == CLIENT and not s.extra
    assert spotify.tokens[0]["code_verifier"] == s.verifier
    with pytest.raises(LanternError):
        music.SignIn("not an id")


def test_the_command_keeps_the_sign_in_private(spotify, short_tmp, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(short_tmp))
    monkeypatch.setattr(music.secrets, "token_urlsafe", lambda n: "s" * n)
    answers = [f"{music.REDIRECT}?code=c&state={'s' * 16}"]
    monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))
    assert cli.main(["spotify", "--status"]) == 1
    assert cli.main(["spotify", "--client-id", CLIENT]) == 0
    path = music.store_path(short_tmp)
    assert path.stat().st_mode & 0o777 == 0o600 and music.signed_in(short_tmp)
    assert cli.main(["spotify", "--status"]) == 0
    assert "refresh-1" not in capsys.readouterr().out
    assert cli.main(["spotify", "--clear"]) == 0 and not path.exists()
    # More permission than was asked for is only kept when the person says so.
    spotify.scope += " playlist-modify-private"
    for said, kept in (("", False), ("y", True)):
        answers[:] = [f"{music.REDIRECT}?code=c&state={'s' * 16}", said]
        assert cli.main(["spotify", "--client-id", CLIENT]) == (0 if kept else 1)
        assert music.signed_in(short_tmp) is kept
    assert "playlist-modify-private" in capsys.readouterr().out


def test_only_a_lock_screen_is_told_and_the_setting_stops_it(run, short_tmp, spotify):
    async def go():
        sign_in(short_tmp)
        async with desk(short_tmp) as (_fake, service, screen):
            await screen.op("music.check")
            assert not spotify.asked and service.snapshot()["music"] is None
            await screen.op("screen", view="lock")
            shown = await screen.wait("music")
            assert shown["music"]["title"] == "Clair de lune"
            assert "access" not in json.dumps(service.snapshot()) and "refresh-" not in json.dumps(service.snapshot())
            assert music.load(short_tmp)["refresh_token"] == spotify.refresh  # a newer one is kept
            # Hermes may not turn it on or off.
            assert config.hermes_may_not("now_playing")
            asked = len(spotify.asked)
            await screen.op("settings.set", changes={"now_playing": False})
            assert service.music.track is None
            await screen.op("settings.set", changes={"now_playing": True})
            await until(lambda: service.music.track, what="the track again")
            assert len(spotify.asked) > asked
            await screen.op("screen", view="chat")
            assert service.music.track is None
    run(go())


def test_an_ended_sign_in_is_dropped_and_a_busy_spotify_is_left_alone(run, short_tmp, spotify):
    async def go():
        sign_in(short_tmp)
        seen: List[Dict[str, Any]] = []
        m = music.Music(short_tmp, seen.append, lambda: True)
        assert await m._ask() == music.PLAYING_S and m.track
        spotify.status = 429
        assert await m._ask() == 40 and m.track, "the last track stays for a little while"
        m._fresh -= music.TROUBLE_S + 1
        await m._ask()
        assert m.track is None
        spotify.status, spotify.playing = 200, None
        assert await m._ask() == music.QUIET_S and m.track is None
        spotify.playing = {**TRACK, "progress_ms": 297000}
        assert await m._ask() == 4.0, "asks again just after the track ends"
        spotify.refresh, m._access = "someone else's", ""
        await m._ask()
        assert m.track is None and not music.signed_in(short_tmp)
        assert music.load(short_tmp) == {"client_id": CLIENT, "ended": True}
    run(go())
