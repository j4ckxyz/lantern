"""The desk as an MCP server for Hermes: added as soon as it is signed in, and what the tools do."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

import pytest

from lantern import theme as theme_mod
from lantern.widgets import WidgetError, clean_widget, pick


def test_it_adds_itself_to_hermes_as_soon_as_it_is_signed_in(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            status = await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            url = status["mcp"]["url"]
            assert url.startswith("http://127.0.0.1:") and url.endswith("/mcp")
            assert ":8771/" not in url  # LANTERN_MCP_PORT (0 in the tests) is the port it opens
            for profile in ("default", "sidequest-content"):
                assert fake.mcp_servers[profile]["lantern-desk"]["url"] == url
            assert fake.mcp_reloads == 1  # open chats get the tools straight away
            assert status["mcp"]["tools"] == 19

            # Reconnecting finds everything in place: nothing is changed, and no reload.
            for ws in list(fake.connections):
                await ws.close()
            await screen.wait("mcp", after=len(screen.events), where=lambda e: e["mcp"]["state"] == "connected", timeout=20)
            assert fake.mcp_reloads == 1
    run(main())


def test_hermes_sets_widgets_and_a_theme_and_the_screen_hears(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            status = await fake.mcp_call("desk_status", {})
            assert not status["isError"] and status["structuredContent"]["widgets"] == []

            start = len(screen.events)
            result = await fake.mcp_call("set_widgets", {"widgets": [
                {"id": "tokyo", "type": "clock", "zone": "Asia/Tokyo"},
                {"id": "inbox", "type": "stat", "title": "Inbox", "data": {"value": 4, "unit": "unread"}},
                {"id": "mail", "type": "list", "title": "Email", "data": {"items": [{"text": "Ada", "detail": "Tea?"}]}},
            ]})
            assert not result["isError"]
            shown = await screen.wait("widgets", after=start)
            assert [w["id"] for w in shown["widgets"]] == ["tokyo", "inbox", "mail"]
            assert shown["widgets"][0]["title"] == "Tokyo" and shown["widgets"][2]["size"] == "wide"

            # New values pushed later, merged into the widget.
            await fake.mcp_call("update_widget_data", {"id": "inbox", "data": {"value": 7}})
            pushed = await screen.wait("widgets", after=len(screen.events) - 1,
                                       where=lambda e: e["widgets"][1]["data"].get("value") == 7)
            assert pushed["widgets"][1]["data"]["unit"] == "unread"

            # Mistakes come back to Hermes as readable errors, and change nothing.
            bad = await fake.mcp_call("put_widget", {"widget": {"id": "x", "type": "clock", "zone": "Mars/Base"}})
            assert bad["isError"] and "not a time zone" in bad["content"][0]["text"]

            themed = await fake.mcp_call("set_theme", {"preset": "ocean"})
            assert not themed["isError"]
            theme = await screen.wait("theme", after=start)
            assert theme["theme"]["accent"] == "#3fb6ff" and theme["theme"]["on_accent"]
            too_bright = await fake.mcp_call("set_theme", {"background": "#ffffff"})
            assert too_bright["isError"] and "near black" in too_bright["content"][0]["text"]

            await fake.mcp_call("show_notice", {"text": "Bins go out tonight"})
            notice = await screen.wait("notice", after=start, where=lambda e: "Bins" in e["text"])
            assert notice["level"] == "info"

            # It all survives a restart of the service.
            hello = (await screen.op("status"))["status"]
            assert [w["id"] for w in hello["widgets"]] == ["tokyo", "inbox", "mail"]
            assert hello["theme"]["preset"] == "ocean"
            saved = json.loads((short_tmp / "widgets.json").read_text())
            assert len(saved["widgets"]) == 3
    run(main())


def test_the_desk_tells_hermes_when_someone_is_there(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            before = (await fake.mcp_call("desk_status", {}))["structuredContent"]
            await screen.op("send", text="hello")
            await screen.op("screen", view="lock")
            after = (await fake.mcp_call("desk_status", {}))["structuredContent"]
            assert after["someone_there"] is True and after["screen"] == "lock"
            assert before["last_used_seconds_ago"] is None or before["last_used_seconds_ago"] >= 0
    run(main())


def test_turning_it_off_takes_the_desk_out_of_hermes(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            url = service.desk.status["url"]
            start = len(screen.events)  # the desk starts "off", so only an "off" after this counts
            await screen.op("settings.set", changes={"hermes_tools": False})
            await screen.wait("mcp", after=start, where=lambda e: e["mcp"]["state"] == "off")
            assert "lantern-desk" not in fake.mcp_servers["default"]
            with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
                urllib.request.urlopen(url, timeout=3)
            start = len(screen.events)
            await screen.op("settings.set", changes={"hermes_tools": True})
            await screen.wait("mcp", after=start, where=lambda e: e["mcp"]["state"] == "connected")
            assert "lantern-desk" in fake.mcp_servers["default"]
    run(main())


def test_the_mcp_endpoint_wants_the_token_and_refuses_browsers(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            url, token = service.desk.status["url"], service.desk.token
            loop = asyncio.get_running_loop()

            def post(headers):
                req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
                                             headers={"Content-Type": "application/json", **headers}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=5) as r:
                        return r.status
                except urllib.error.HTTPError as exc:
                    return exc.code

            assert await loop.run_in_executor(None, post, {}) == 401
            assert await loop.run_in_executor(None, post, {"Authorization": "Bearer wrong"}) == 401
            assert await loop.run_in_executor(None, post, {"Authorization": f"Bearer {token}",
                                                           "Origin": "https://evil.example"}) == 403
            assert await loop.run_in_executor(None, post, {"Authorization": f"Bearer {token}"}) == 200
    run(main())


def test_fetched_widgets_read_their_own_data(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            answers = {
                "https://api.example.com/btc": {"price": {"gbp": 51234.5}},
                "open-meteo": {"current": {"temperature_2m": 11.2, "weather_code": 3, "wind_speed_10m": 9.1},
                               "daily": {"temperature_2m_max": [13.0], "temperature_2m_min": [6.5]}},
            }
            service.desk.widgets.fetch_json = lambda url: answers["open-meteo" if "open-meteo" in url else url]
            await fake.mcp_call("set_widgets", {"widgets": [
                {"id": "btc", "type": "stat", "title": "Bitcoin", "data": {"unit": "GBP"},
                 "source": {"url": "https://api.example.com/btc", "fields": {"value": "price.gbp"}, "every_s": 600}},
                {"id": "home", "type": "weather", "title": "Home", "latitude": 51.5, "longitude": -0.12},
                {"id": "pi", "type": "system", "title": "Pi"},
            ]})
            await service.desk.widgets.refresh(force=True)
            widgets = {w["id"]: w for w in service.desk.widgets.public()}
            assert widgets["btc"]["data"] == {"unit": "GBP", "value": 51234.5} and widgets["btc"]["from"] == "api.example.com"
            assert widgets["home"]["data"]["summary"] == "Cloudy" and widgets["home"]["data"]["high"] == 13.0
            assert "source" not in widgets["btc"]  # the address stays on the desk
            pi = widgets["pi"]["data"]
            assert "source" not in widgets["pi"] and 0 <= pi["cpu"] <= 100 and 0 < pi["memory"] <= 100
            assert pi["memory_total_mb"] > 0 and 0 < pi["storage"] <= 100 and pi["storage_total_gb"] > 0
    run(main())


@pytest.mark.parametrize("raw, says", [
    ({"id": "A B", "type": "text"}, "id must be"),
    ({"id": "a", "type": "chart"}, "type must be"),
    ({"id": "a", "type": "stat", "source": {"url": "http://x.example/a", "fields": {"value": "a"}}}, "https"),
    ({"id": "a", "type": "stat", "source": {"url": "https://x.example/a", "fields": {"value": "a"}, "every_s": 10}},
     "at least 300"),
    ({"id": "a", "type": "list", "data": {"items": ["x"] * 7}}, "at most 6"),
    ({"id": "a", "type": "progress", "data": {"value": 3}}, "between 0 and 1"),
    ({"id": "a", "type": "text", "data": {"text": "x" * 300}}, "at most 280"),
    ({"id": "a", "type": "weather", "latitude": 99, "longitude": 0}, "latitude"),
    ({"id": "a", "type": "image", "data": {"cols": 2, "rows": 2, "colours": ["#ff0000"], "cells": "000"}},
     "one character per pixel"),
    ({"id": "a", "type": "image", "data": {"cols": 2, "rows": 2, "colours": ["#ff0000"], "cells": "0001"}},
     "one character per pixel"),
    ({"id": "a", "type": "image", "data": {"cols": 33, "rows": 33, "colours": ["#ff0000"], "cells": "0" * 1089}},
     "at most 1024"),
    ({"id": "a", "type": "image", "data": {"cols": 1, "rows": 1, "colours": ["red"], "cells": "0"}}, "colours like"),
    ({"id": "a", "type": "system", "data": {"cpu": 5}}, "leave data out"),
    ({"id": "a", "type": "system", "source": {"url": "https://x.example/a", "fields": {"value": "a"}, "every_s": 300}},
     "leave source out"),
])
def test_widgets_that_cannot_be_shown_are_explained(raw, says):
    with pytest.raises(WidgetError, match=says):
        clean_widget(raw)


def test_an_image_widget_is_a_checked_pixel_grid():
    w = clean_widget({"id": "art", "type": "image", "title": "Spotify",
                      "data": {"cols": 2, "rows": 2, "colours": ["#FF0000", "#0000ff"], "cells": "0110",
                               "caption": "Queen – Some Day One Day"}})
    assert w["size"] == "wide" and w["data"] == {"cols": 2, "rows": 2, "colours": ["#ff0000", "#0000ff"],
                                                  "cells": "0110", "caption": "Queen – Some Day One Day"}
    with pytest.raises(WidgetError, match="leave source out"):
        clean_widget({"id": "art", "type": "image",
                      "data": {"cols": 1, "rows": 1, "colours": ["#000000"], "cells": "0"},
                      "source": {"url": "https://x.example/a", "fields": {"caption": "a"}, "every_s": 300}})


def test_paths_into_an_answer():
    answer = {"current": {"t": 3}, "items": [{"name": "a"}, {"name": "b"}]}
    assert pick(answer, "current.t") == 3 and pick(answer, "items[1].name") == "b" and pick(answer, "nope.x") is None


def test_themes_keep_the_desk_readable_and_black_at_the_edges():
    assert theme_mod.clean_theme({"accent": "#3fb6ff"})["on_accent"] in ("#ffffff", "#05050a")
    with pytest.raises(theme_mod.ThemeError, match="too dark to read"):
        theme_mod.clean_theme({"accent": "#101020"})
    with pytest.raises(theme_mod.ThemeError, match="near black"):
        theme_mod.clean_theme({"background": "#334455"})
    with pytest.raises(theme_mod.ThemeError, match="not font"):
        theme_mod.clean_theme({"font": "Comic Sans"})
    assert theme_mod.clean_theme({"preset": "rose", "accent": "#ff8fb0"})["accent"] == "#ff8fb0"


def test_asked_on_the_desk_hermes_uses_its_tools_and_the_turn_shows_them_plainly(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            start = len(screen.events)
            await screen.op("send", text="Put my inbox on the lock screen, and change the colours")
            await screen.wait("turn.end", after=start)
            labels = [t["label"] for e in screen.events[start:] if e["type"] == "turn.activity" for t in e["tools"]]
            assert "Setting up the lock screen" in labels and "Changing the desk's colours" in labels
            widgets = [e["widgets"] for e in screen.events[start:] if e["type"] == "widgets"][-1]
            assert [w["id"] for w in widgets] == ["home", "tokyo", "inbox", "nyc", "mail"]
            assert [e["theme"] for e in screen.events[start:] if e["type"] == "theme"][-1]["preset"] == "forest"
    run(main())
