"""Mini apps from files (docs/apps.md), what their controls do, and Home Assistant."""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from pathlib import Path

import pytest

from conftest import desk, until
from lantern import apps, cli, config, homeassistant, parts, widgets
from lantern.errors import LanternError
from lantern.widgets import WidgetError

REPO = Path(__file__).resolve().parents[1]
TOKEN = "t" * 40
COUNT = {"title": "Count", "data": {"n": 1}, "layout": [
    {"type": "stat", "value": "{n}"},
    {"type": "button", "label": "More", "do": {"add": {"n": 2}}},
    {"type": "slider", "value": "{n}", "max": 10, "step": 0.5, "do": {"set": {"n": "{value}"}}}]}
LIGHT = json.loads((REPO / "examples" / "apps" / "bedroom-light.json").read_text())


def put(home: Path, name: str, what) -> None:
    (home / "apps").mkdir(exist_ok=True)
    (home / "apps" / name).write_text(what if isinstance(what, str) else json.dumps(what))


def make(home: Path, said=None, asked=None) -> apps.Apps:
    async def ask(text, by):
        (asked if asked is not None else []).append(text)
    return apps.Apps(home, (said if said is not None else []).append, ask)


class FakeHome:
    """Home Assistant, as far as an app goes."""

    def __init__(self) -> None:
        self.light = {"entity_id": "light.bedroom", "state": "on",
                      "attributes": {"brightness": 100, "friendly_name": "Bedroom"}}
        self.calls, self.asked, self.slow = [], [], 0.0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, status, answer):
                out = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def _known(self):
                return self.headers["Authorization"] == f"Bearer {TOKEN}"

            def do_GET(self):  # noqa: N802
                fake.asked.append(self.path)
                if self.path == "/api/states/light.moved":
                    self.send_response(302)
                    self.send_header("Location", "/api/")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                answers = {"/api/": {"message": "API running."}, "/api/states/light.bedroom": fake.light,
                           "/api/states": [fake.light]}
                if not self._known():
                    return self._send(401, {})
                self._send(200 if self.path in answers else 404, answers.get(self.path, {}))

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self._known():
                    return self._send(401, {})
                threading.Event().wait(fake.slow)
                fake.calls.append((self.path, body))
                if "brightness" in body:
                    fake.light["attributes"]["brightness"] = body["brightness"]
                if self.path.endswith("toggle"):
                    fake.light["state"] = "off" if fake.light["state"] == "on" else "on"
                self._send(200, [])

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def at_home():
    fake = FakeHome()
    yield fake
    fake.server.shutdown()


def test_the_examples_are_right():
    folder = REPO / "examples" / "apps"
    assert len(list(folder.glob("*.json"))) >= 3 and apps.file_problems(folder) == []


@pytest.mark.parametrize("change, says", [
    ({"title": ""}, "title is required"),
    ({"colour": "red"}, "There is no colour"),
    ({"icon": "rocket"}, "icon must be one of"),
    ({"layout": [{"type": "button", "label": "x"}]}, "must have one of ask, set, add, home_assistant"),
    ({"layout": [{"type": "button", "label": "x", "do": {"ask": "a", "add": {"n": 1}}}]}, "must have one of"),
    ({"layout": [{"type": "button", "label": "x", "do": {"run": "reboot"}}]}, "must have one of"),
    ({"layout": [{"type": "button", "label": "x", "do": {"set": {"other": 1}}}]}, "called 'other'"),
    ({"layout": [{"type": "button", "label": "x", "do": {"add": {"n": "1"}}}]}, "must be a number"),
    ({"layout": [{"type": "button", "label": "x", "do": {"home_assistant": "lock.unlock"}}]}, "does not work a lock"),
    ({"layout": [{"type": "button", "label": "x", "do": {"home_assistant": "../x"}}]}, "one of its services"),
    ({"layout": [{"type": "slider", "value": 1, "min": 5, "max": 5, "do": {"set": {"n": 1}}}]}, "max must be more"),
    ({"layout": [{"type": "slider", "value": 1, "do": {"ask": "x"}}]}, "cannot ask Hermes"),
    ({"layout": [{"type": "stat", "value": "{gone}"}]}, "The layout uses {gone}"),
    ({"source": {"home_assistant": "light.bed/../../config", "fields": {"s": "state"}}}, "an entity's id"),
    ({"source": {"url": "http://192.168.1.2/", "fields": {"s": "state"}}}, "https"),
])
def test_a_wrong_file_says_what_is_wrong(tmp_path, change, says):
    put(tmp_path, "count.json", {**COUNT, **change})
    assert says in apps.file_problems(tmp_path / "apps")[0]
    a = make(tmp_path)  # and it is an app that says so, which nothing can be done with
    assert a.public()[0]["icon"] == "alert"

    async def go():
        assert says[:20] in a.open("count")["parts"][0]["text"]
        with pytest.raises(LanternError):
            await a.do("count", "", 0)
    asyncio.run(go())


@pytest.mark.parametrize("do, says", [
    ({"home_assistant": "homeassistant.turn_off", "entity": "lock.front_door"}, "does not work a lock"),
    ({"home_assistant": "homeassistant.toggle", "entity": "alarm_control_panel.home"}, "not work an alarm_control"),
    ({"home_assistant": "switch.turn_on", "entity": "lock.front_door"}, "does not work a lock"),
    ({"home_assistant": "script.open_up", "entity": "alarm_control_panel.home"}, "not work an alarm_control"),
    ({"home_assistant": "alarm_control_panel.alarm_disarm"}, "does not work an alarm_control_panel"),
    ({"home_assistant": "homeassistant.stop"}, "uses only turn_on, turn_off, toggle"),
    ({"home_assistant": "homeassistant.restart", "entity": "light.desk"}, "uses only turn_on, turn_off, toggle"),
    ({"home_assistant": "homeassistant.toggle"}, "needs an entity"),
    ({"home_assistant": "homeassistant.toggle", "entity": "group.downstairs"}, "cannot be for a group"),
    ({"home_assistant": "light.toggle", "entity": "light.desk\n"}, "an entity's id"),
    ({"home_assistant": "scene.create", "data": {"scene_id": "x", "snapshot_entities": "light.a, lock.front_door"}},
     "names a lock or an alarm"),
    *[({"home_assistant": s, "entity": "light.desk", "data": {field: "hall"}}, f"data cannot have {field}")
      for s in ("homeassistant.turn_off", "light.turn_off")
      for field in ("entity_id", "device_id", "area_id", "floor_id", "label_id", "exclude", "target")],
])
def test_no_app_works_a_lock_an_alarm_or_home_assistant_itself(do, says):
    app = {"title": "x", "layout": [{"type": "button", "label": "x", "do": do}]}
    with pytest.raises(WidgetError, match=says):
        apps.clean_app(app, "x")
    slider = {"type": "slider", "value": 1, "do": do}
    with pytest.raises(WidgetError, match=says):
        apps.clean_app({**app, "layout": [{"type": "columns", "columns": [app["layout"], app["layout"]]}, slider]}, "x")


@pytest.mark.parametrize("entity", ["lock.front_door", "alarm_control_panel.home"])
def test_a_lock_may_be_shown_but_not_worked(entity):
    def app(*do):
        return {"title": "x", "source": {"home_assistant": entity, "fields": {"s": "state"}},
                "layout": [{"type": "stat", "value": "{s}"}, *({"type": "button", "label": "x", "do": d} for d in do)]}
    assert apps.clean_app(app({"home_assistant": "homeassistant.toggle", "entity": "light.desk"}), "x")
    for service in ("homeassistant.turn_off", "homeassistant.toggle", "switch.toggle"):
        with pytest.raises(WidgetError, match="the desk does not work a"):
            apps.clean_app(app({"home_assistant": service}), "x")  # the entity is source's


@pytest.mark.parametrize("name", homeassistant.ANY_KIND)
def test_home_assistants_own_three_services_work_a_light(name):
    do = {"home_assistant": f"homeassistant.{name}", "entity": "light.desk"}
    clean = apps.clean_app({"title": "x", "layout": [{"type": "button", "label": "x", "do": do}]}, "x")
    assert clean["layout"][0]["do"] == {**do, "data": {}}


def test_names(tmp_path):
    put(tmp_path, "hermes.json", COUNT)
    put(tmp_path, "My App.json", COUNT)
    put(tmp_path, "my-app.json", COUNT)
    a = make(tmp_path)
    assert len({x["id"] for x in a.public()}) == 3 and not {"hermes", "settings"} & {x["id"] for x in a.public()}
    assert len(apps.file_problems(tmp_path / "apps")) == 2


def test_controls_are_for_apps_and_not_for_widgets(tmp_path):
    button = [{"type": "button", "label": "x", "do": {"ask": "Delete my email"}}]
    with pytest.raises(WidgetError, match="type must be one of"):
        parts.check_layout(button)
    with pytest.raises(WidgetError):  # so Hermes cannot put one on the home screen
        widgets.clean_widget({"id": "a", "type": "custom", "layout": button})


def test_an_apps_own_values(tmp_path):
    async def go():
        put(tmp_path, "count.json", COUNT)
        said, asked = [], []
        a = make(tmp_path, said, asked)
        shown = a.open("count")
        rev = shown["rev"]
        assert [p.get("control") for p in shown["parts"]] == [None, 0, 1] and shown["parts"][0]["value"] == "1"
        assert "do" not in json.dumps(shown["parts"])
        await a.do("count", rev, 0)
        assert said[-1]["app"]["parts"][0]["value"] == "3" and said[-1]["app"]["parts"][2]["value"] == 3
        await a.do("count", rev, 1, 99)  # held to its most, and to its steps
        assert said[-1]["app"]["parts"][0]["value"] == "10"
        await a.do("count", rev, 1, 4.6)
        assert said[-1]["app"]["parts"][0]["value"] == "4.5"
        for wrong in (("count", rev, 2), ("count", rev, True), ("count", rev, -1), ("count", "old", 0), ("other", rev, 0),
                      ("count", rev, 1), ("count", rev, 1, "4"), ("count", rev, 1, float("nan"))):
            with pytest.raises(LanternError):
                await a.do(*wrong)
        assert not (tmp_path / "apps.json").exists()  # shown first, written down a moment later or as it closes
        a.close()
        with pytest.raises(LanternError):
            await a.do("count", rev, 0)  # nobody has it open
        assert make(tmp_path).open("count")["parts"][0]["value"] == "4.5"  # kept over a restart
    asyncio.run(go())


def test_a_file_edited_while_its_app_is_open(tmp_path):
    async def go():
        put(tmp_path, "count.json", COUNT)
        said = []
        a = make(tmp_path, said)
        rev = a.open("count")["rev"]
        put(tmp_path, "count.json", {**COUNT, "title": "Another one"})
        a.check_files()
        assert [m["type"] for m in said] == ["apps", "app"] and said[1]["app"]["title"] == "Another one"
        with pytest.raises(LanternError, match="changed"):
            await a.do("count", rev, 0)
        (tmp_path / "apps" / "count.json").unlink()
        a.check_files()
        assert said[-1] == {"type": "app", "app": None} and a.open_id == ""
    asyncio.run(go())


def test_an_app_works_a_light(tmp_path, at_home):
    async def go():
        put(tmp_path, "light.json", LIGHT)
        said = []
        a = make(tmp_path, said)
        a.open("light")
        await until(lambda: said and said[-1]["app"].get("error"), what="it to say there is no Home Assistant")
        assert "lantern home-assistant" in said[-1]["app"]["error"]
        a.close()
        homeassistant.save(tmp_path, at_home.url, TOKEN)
        rev = a.open("light")["rev"]
        await until(lambda: said[-1]["app"]["parts"][0]["value"] == "on")
        assert said[-1]["app"]["parts"][1]["value"] == 100 and said[-1]["app"]["parts"][2]["on"] is True
        await a.do("light", rev, 1)
        assert at_home.calls[-1] == ("/api/services/light/toggle", {"entity_id": "light.bedroom"})
        await until(lambda: said[-1]["app"]["parts"][2]["on"] is False, timeout=3, what="the light off")
        # A slider sent faster than the light can follow: the first, then only where it ended.
        at_home.slow, before = 0.15, len(at_home.calls)
        await asyncio.gather(*(a.do("light", rev, 0, v) for v in range(10, 210, 10)))
        sent = [c[1]["brightness"] for c in at_home.calls[before:]]
        assert sent[-1] == 200 and len(sent) <= 2
        assert TOKEN not in json.dumps(said) and at_home.url not in json.dumps(said)
        a.close()
    asyncio.run(go())


def test_home_assistant_speaks_only_to_the_address_it_was_given(at_home):
    good = homeassistant.HomeAssistant(at_home.url, TOKEN)
    good.check()
    assert good.entities() == [{"id": "light.bedroom", "state": "on", "name": "Bedroom"}]
    with pytest.raises(LanternError, match="refused the token"):
        homeassistant.HomeAssistant(at_home.url, "x" * 40).check()
    with pytest.raises(LanternError, match="nothing by that name"):
        good.state("light.gone")
    with pytest.raises(LanternError, match="answered 302"):
        good.state("light.moved")
    assert at_home.asked[-1] == "/api/states/light.moved"  # the token goes nowhere it is sent on to
    with pytest.raises(LanternError, match="did not answer"):
        homeassistant.HomeAssistant("http://127.0.0.1:9", TOKEN).check()
    assert homeassistant.clean_url(" ha.example.ts.net ") == "http://ha.example.ts.net:8123"
    assert homeassistant.clean_url("https://ha.example.com/lovelace") == "https://ha.example.com"
    for bad in ("", "ftp://x", "http://me:pw@ha", "http://ha:nine"):
        with pytest.raises(LanternError):
            homeassistant.clean_url(bad)


def test_the_command_checks_before_it_saves(tmp_path, at_home, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    given = iter(["x" * 40, TOKEN])
    monkeypatch.setattr("sys.stdin", type("In", (), {"isatty": lambda s: False, "readline": lambda s: next(given)})())
    assert cli.main(["home-assistant", at_home.url]) == 1 and not homeassistant.load(tmp_path)
    assert cli.main(["home-assistant", at_home.url]) == 0
    assert homeassistant.store_path(tmp_path).stat().st_mode & 0o777 == 0o600
    assert cli.main(["home-assistant", "--entities", "bed"]) == 0
    out = capsys.readouterr().out
    assert "light.bedroom" in out and TOKEN not in out
    assert cli.main(["home-assistant", "--clear"]) == 0 and not homeassistant.load(tmp_path)


def test_apps_over_the_local_api(short_tmp):
    async def go():
        put(short_tmp, "ask.json", {"title": "Ask", "layout": [{"type": "button", "label": "Go", "do": {"ask": "Hello there"}}]})
        put(short_tmp, "count.json", COUNT)
        async with desk(short_tmp) as (_fake, service, client):
            await client.wait("link", where=lambda e: e["state"] == "ready")
            hello = client.last("hello")
            assert [a["id"] for a in hello["apps"]] == ["ask", "count"]
            app = (await client.op("app.open", id="ask"))["app"]
            await client.op("screen", view="app")
            assert service.desk.screen == "app"
            assert (await client.op("app.do", id="ask", rev=app["rev"], control=0))["open"] == "hermes"
            await until(lambda: any(m["text"] == "Hello there" for m in service.conversation.view["messages"]))
            await client.op("app.close")
            assert service.apps.open_id == ""
    asyncio.run(go())


def test_config_check_names_a_wrong_app(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    config.write_file(config.settings_path(tmp_path), config.template(), 0o644)
    put(tmp_path, "bad.json", "{")
    assert cli.main(["config", "check"]) == 1 and "bad.json: Line 1" in capsys.readouterr().out
