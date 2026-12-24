"""Scenes on the lock screen, what Hermes may do, and undoing it."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import http.server
import json
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from conftest import desk, until
from lantern import config, deskfiles, deskhost, jellyfin, mcp, music, scenes
from lantern.errors import LanternError

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SCENE = {"name": "night", "palette": {"y": "#ffee88"}, "sprites": {"moon": {"frames": [["yy", "y."]]}},
         "layers": [{"type": "gradient", "colours": ["#000010", "#203060"]},
                    {"type": "sprite", "sprite": "moon", "x": 10, "y": 10, "wave": {"y": 2, "every_s": 4}}]}
PROGRAM = {"name": "waves", "layers": [{"type": "program", "code": "fn draw(t, frame) { clear(0); }"}]}


def allow(home, *groups: str) -> None:
    config.write_settings({"hermes_may": list(groups)}, home)


def text(result) -> str:
    return result["content"][0]["text"]


# -- what a scene may be ------------------------------------------------------------------------------

def test_a_scene_is_filled_in_so_that_a_screen_need_not_guess():
    scene = scenes.clean_scene(SCENE)
    assert scene["canvas"] == [160, 120] and scene["fps"] == 10 and scene["widgets"] == "right"
    assert scene["clock"] == {"place": "left", "size": "normal", "colour": "#ffffff"}
    assert (scene["layers"][0]["w"], scene["layers"][0]["h"], scene["layers"][0]["direction"]) == (160, 120, "down")
    assert scenes.clean_scene(json.loads(json.dumps(scene))) == scene  # a saved one is still one


@pytest.mark.parametrize("change, says", [
    ({"name": "../x"}, "name"),
    ({"canvas": [4000, 10]}, "canvas"),
    ({"canvas": [640, 480], "fps": 15}, "fps"),
    ({"background": "red"}, "background"),
    ({"layers": [{"type": "hologram"}]}, "type"),
    ({"layers": [{"type": "sprite", "sprite": "sun"}]}, "sun"),
    ({"layers": [{"type": "circle", "r": float("nan"), "colour": "#ffffff"}]}, "r is a number"),
    ({"layers": [{"type": "rect", "w": 1, "h": 1, "colour": "#ffffff", "onclick": "x"}]}, "onclick"),
    ({"layers": [{"type": "picture", "from": "/etc/passwd", "w": 9, "h": 9}]}, "from"),
    ({"layers": PROGRAM["layers"] * 2}, "one"),
    ({"sprites": {"moon": {"frames": [["q"]]}}}, "q"),
    ({"layers": [{"type": "rect", "w": 1, "h": 1, "colour": "#ffffff"}] * 41}, "40"),
])
def test_a_scene_that_will_not_do_is_explained(change, says):
    with pytest.raises(scenes.SceneError) as exc:
        scenes.clean_scene({**SCENE, **change})
    assert says in str(exc.value)


def test_a_scene_that_keeps_stopping_the_screen_is_taken_down(short_tmp):
    sent = []
    kept = scenes.Scenes(short_tmp, sent.append, lambda: True)
    files = deskfiles.DeskFiles(short_tmp, sent.append, kept)
    files.set_scene(SCENE, True)
    assert kept.name == "night"
    assert [kept.screen_lost() for _ in range(3)] == [False, False, True]
    assert kept.current is None and "night" in kept.saved and sent[-1]["scene"] is None
    again = scenes.Scenes(short_tmp, sent.append, lambda: True)
    files = deskfiles.DeskFiles(short_tmp, sent.append, again)
    assert again.current is None  # and stays down after a restart, until it is edited or asked for by name
    files.set_lock("night")
    assert again.name == "night"


# -- Hermes, over MCP ----------------------------------------------------------------------------------

def test_hermes_draws_the_lock_screen_and_puts_it_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            start = len(screen.events)
            done = await fake.mcp_call("set_scene", {"scene": SCENE})
            assert not done["isError"], done
            shown = await screen.wait("scene", after=start)
            assert shown["scene"]["name"] == "night" and shown["scene"]["layers"][1]["wave"]["y"] == 2
            assert (await screen.op("status"))["status"]["scene"]["name"] == "night"

            await fake.mcp_call("set_scene", {"scene": {**SCENE, "background": "#400000"}})
            await fake.mcp_call("put_widget", {"widget": {"id": "a", "type": "text", "data": {"text": "secret plans"}}})
            changes = (await fake.mcp_call("list_changes", {}))["structuredContent"]["changes"]
            assert [c["tool"] for c in changes] == ["put_widget", "set_scene", "set_scene"]
            assert "secret" not in json.dumps(changes)

            # Undoing the first undoes the second with it, and leaves the widget alone.
            undone = (await fake.mcp_call("undo_change", {"id": changes[2]["id"]}))["structuredContent"]
            assert undone["undone_with_it"] == [changes[1]["id"]] and "file scenes/night.toml" in undone["put_back"]
            assert service.desk.scenes.saved == {} and service.desk.scenes.current is None
            assert [w["id"] for w in service.desk.widgets.items] == ["a"]
            # The owner does the same with lantern undo.
            assert (await screen.op("changes.undo"))["undone"]["tool"] == "put_widget"
            assert service.desk.widgets.items == []
            assert not (await screen.op("changes.undo"))["ok"]
    run(main())


def test_a_setting_hermes_changed_is_put_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            await fake.mcp_call("change_settings", {"changes": {"text_size": "large", "theme": "light"}})
            assert service.settings.get("text_size") == "large"
            back = await fake.mcp_call("undo_change", {})
            assert not back["isError"], back
            assert service.settings.get("text_size") == "comfortable" and service.settings.get("theme") == "dark"
    run(main())


def test_the_owner_decides_which_tools_hermes_has(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            # Programs are off until the owner adds them.
            no = await fake.mcp_call("set_scene", {"scene": PROGRAM})
            assert no["isError"] and "program" in text(no) and service.desk.scenes.current is None
            allow(short_tmp, *config.HERMES_GROUPS)
            assert not (await fake.mcp_call("set_scene", {"scene": PROGRAM}))["isError"]
            assert service.desk.scenes.public()["layers"][0]["type"] == "program"
            # Taken away again, the one on show goes too, and undo cannot bring it back.
            await fake.mcp_call("delete_file", {"path": "scenes/waves.toml"})
            allow(short_tmp, "scenes")
            assert (await fake.mcp_call("undo_change", {}))["isError"]
            assert "waves" not in service.desk.scenes.saved
            no = await fake.mcp_call("put_widget", {"widget": {"id": "a", "type": "clock"}})
            assert no["isError"] and "hermes_may" in text(no) and service.desk.widgets.items == []
            listed = (await fake.mcp_request("lantern-desk", "tools/list", {}))["result"]["tools"]
            names = {t["name"] for t in listed}
            assert "set_scene" in names and not names & {"put_widget", "change_settings", "lock_screen", "open_chat"}
            # Nor may it change this for itself.
            assert config.hermes_may_not("hermes_may") and config.hermes_may_not("hermes_from")
    run(main())


def test_hermes_sees_a_preview_drawn_by_the_screen(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            none = await fake.mcp_call("preview_scene", {"scene": SCENE})
            assert none["isError"] and "not connected" in text(none)
            await screen.op("scene.able")
            asked = asyncio.ensure_future(fake.mcp_call("preview_scene", {"scene": SCENE, "at": [0, 2.5]}))
            wanted = await screen.wait("scene.preview")
            assert wanted["at"] == [0, 2.5] and wanted["scene"]["name"] == "night"
            await screen.op("capture.done", id=wanted["id"], png=base64.b64encode(PNG).decode())
            answer = await asked
            assert not answer["isError"] and any(c["type"] == "image" for c in answer["content"])
            assert service.desk.scenes.current is None and not service.desk.changes.entries  # nothing was shown

            # The same for a picture behind the chat.
            assert (await fake.mcp_call("preview_scene", {"background": {"picture": "dot"}}))["isError"]
            await fake.mcp_call("add_picture", {"name": "dot", "data": base64.b64encode(PNG).decode()})
            start = len(screen.events)
            asked = asyncio.ensure_future(fake.mcp_call("preview_scene", {"background": {"picture": "dot", "dim": 0.9}}))
            wanted = await screen.wait("scene.preview", after=start)
            assert "scene" not in wanted and wanted["background"]["dim"] == 0.9 and "/dot" in wanted["background"]["url"]
            await screen.op("capture.done", id=wanted["id"], png=base64.b64encode(PNG).decode())
            assert not (await asked)["isError"] and service.desk.files.background is None
    run(main())


def test_a_picture_is_kept_by_what_it_is_not_by_what_it_says(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            assert not (await fake.mcp_call("add_picture", {"name": "dot", "data": base64.b64encode(PNG).decode()}))["isError"]
            for bad in ({"name": "x", "data": base64.b64encode(b"<svg/>").decode()}, {"name": "../x", "data": "AAAA"},
                        {"name": "x"}, {"name": "x", "url": "http://127.0.0.1:1/x.png"}):
                assert (await fake.mcp_call("add_picture", bad))["isError"], bad
            wall = {"name": "wall", "layers": [{"type": "picture", "from": "dot"}]}
            assert not (await fake.mcp_call("set_scene", {"scene": wall}))["isError"]
            assert (await fake.mcp_call("delete_file", {"path": "pictures/dot"}))["isError"]  # a scene uses it

            def get(path: str, token: str):
                url = f"http://127.0.0.1:{service.bridge.bound_port}{path}?t={token}"
                try:
                    with urllib.request.urlopen(url, timeout=5) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as exc:
                    return exc.code, b""

            loop = asyncio.get_running_loop()
            assert await loop.run_in_executor(None, get, "/scene/picture/dot", service.bridge.token) == (200, PNG)
            assert (await loop.run_in_executor(None, get, "/scene/picture/dot", "wrong"))[0] == 403
            assert (await loop.run_in_executor(None, get, "/scene/picture/..%2Fmcp.json", service.bridge.token))[0] == 404
    run(main())


# -- who may reach the tools -----------------------------------------------------------------------------

def test_only_the_tailnet_reaches_the_tools(run, short_tmp, monkeypatch, caplog):
    monkeypatch.delenv("LANTERN_MCP_HOST", raising=False)
    assert deskhost.on_tailnet("100.64.0.1") and deskhost.on_tailnet("fd7a:115c:a1e0::1")
    assert deskhost.on_tailnet("::ffff:100.100.1.2")
    for stranger in ("192.168.1.9", "100.128.0.1", "8.8.8.8", "::ffff:192.168.1.9", "fe80::1%eth0", "nonsense", ""):
        assert not deskhost._near(stranger), stranger
    assert deskhost._near("127.0.0.1")

    async def main():
        host = deskhost.DeskHost(short_tmp, lambda e: None)
        host.port = 0
        # Without Tailscale it stays shut, and never opens to the whole network instead.
        monkeypatch.setattr(deskhost, "tailnet_addresses", lambda: [])
        await host.start()
        assert host.server is None and "Tailscale" in host.status["error"]
        assert "Tailscale is not up" in caplog.text
        monkeypatch.setattr(deskhost, "tailnet_addresses", lambda: ["127.0.0.2"])
        await host.start()
        assert host.server is not None and "0.0.0.0" not in host.server.host
        await host.stop()
    run(main())


def test_strangers_are_turned_away_and_a_loop_gone_wrong_is_slowed(run):
    async def main():
        async def tool(name, args):
            return {"ok": True}, False

        async def ask(server, headers: str, body: bytes = b"") -> bytes:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.bound_port)
            writer.write(f"POST /mcp HTTP/1.1\r\nHost: x\r\n{headers}\r\n".encode() + body)
            out = b""
            with contextlib.suppress(ConnectionError):  # hung up on: the answer is that there is none
                await writer.drain()
                out = await asyncio.wait_for(reader.read(65536), 5)
            writer.close()
            return out

        server = mcp.McpServer("t", tool, host="127.0.0.1", port=0, near=lambda peer: False)
        await server.start()
        assert await ask(server, "Authorization: Bearer t\r\n") == b""  # not even an answer
        await server.stop()

        server = mcp.McpServer("t", tool, host="127.0.0.1", port=0)
        await server.start()
        # Refused on the header, before the desk reads what they say they will send.
        assert b" 401 " in await ask(server, "Content-Length: 2900000\r\n")
        call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "desk_status", "arguments": {}}}).encode()
        head = f"Authorization: Bearer t\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: {len(call)}\r\n"
        answers = [await ask(server, head, call) for _ in range(mcp.CALLS_AT_ONCE + 3)]
        assert b"Too many" not in answers[0] and b"Too many" in answers[-1]
        await server.stop()
    run(main())


# -- the cover of what is playing ---------------------------------------------------------------------------

KEY = "0123456789abcdef0123456789abcdef"
ITEM = "aaaabbbbccccddddeeeeffff00001111"


@pytest.fixture
def jelly():
    """A stand-in Jellyfin with one person playing one track."""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            asked.append(self.path)
            assert KEY not in self.path
            if KEY not in (self.headers["Authorization"] or ""):
                return self._send(401, b"", "text/plain")
            if self.path == "/Users":
                return self._send(200, json.dumps([{"Name": "ada"}, {"Name": "grace"}]).encode())
            if self.path.startswith("/Sessions"):
                item = {"Name": "Vespers", "Type": "Audio", "Artists": ["Ada"], "Id": ITEM, "AlbumId": ITEM,
                        "AlbumPrimaryImageTag": "x", "ImageTags": {"Primary": "x"}}
                return self._send(200, json.dumps([{"UserName": "ada", "NowPlayingItem": item,
                                                    "PlayState": {"IsPaused": False}}]).encode())
            if self.path.startswith(f"/Items/{ITEM}/Images/Primary"):
                return self._send(200, PNG, "image/png")
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/")
            self.end_headers()

        def _send(self, status, body, mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", asked
    server.shutdown()
    server.server_close()


def test_jellyfin_says_what_one_person_plays_and_keeps_its_key(jelly, short_tmp):
    url, _ = jelly
    track = jellyfin.Client(url, KEY, "ada").playing()
    assert track["title"] == "Vespers" and track["by"] == "Ada" and track["art"] == f"/art/jellyfin/{ITEM}"
    assert jellyfin.Client(url, KEY, "grace").playing() is None
    with pytest.raises(LanternError):
        jellyfin.Client(url, "f" * 32).users()
    with pytest.raises(LanternError, match="302"):  # the key does not follow a redirect
        jellyfin.Client(url, KEY)._get("/elsewhere", 100)
    jellyfin.save(short_tmp, url, KEY, "ada")
    assert (jellyfin.store_path(short_tmp).stat().st_mode & 0o777) == 0o600
    for bad in ("ftp://x", "http://u:p@x", "", "http://x/?a=b"):
        with pytest.raises(LanternError):
            jellyfin.clean_url(bad)


def test_a_scene_follows_the_music_and_the_last_cover_stays(run, short_tmp, jelly):
    async def main():
        jellyfin.save(short_tmp, jelly[0], KEY, "ada")
        async with desk(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            await screen.op("screen", view="lock")
            await until(lambda: service.music.track, what="the track")
            assert service.music.art() is None  # nothing on show follows it, so nothing is kept
            start = len(screen.events)
            await fake.mcp_call("set_scene", {"scene": {"name": "cover", "layers": [{"type": "picture", "from": "art"}]}})
            art = (await screen.wait("art", after=start, timeout=20, where=lambda e: e["art"] and e["art"]["cover"]))["art"]
            assert art["title"] == "Vespers" and art["restyle"] is True and art["cover"].startswith("/art/now")
            assert service.music.art_bytes()[0] == PNG
            assert KEY not in json.dumps((await screen.op("status"))["status"])
    run(main())


def test_a_spotify_cover_is_left_as_it_is_unless_the_owner_says(short_tmp):
    for owner_says in (False, True):
        m = music.Music(short_tmp, lambda e: None, lambda: True, follow=lambda: True, restyle=lambda: owner_says)
        m.last = {"title": "x", "by": "y", "source": "spotify", "cover": "/art/now?v=1"}
        assert m.art()["restyle"] is owner_says


def test_the_commands_are_there():
    import sys

    for command in ("jellyfin", "changes", "undo"):
        out = subprocess.run([sys.executable, "-m", "lantern", command, "--help"], capture_output=True, text=True, timeout=30)
        assert out.returncode == 0 and command in out.stdout, out.stderr
