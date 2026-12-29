"""Widgets from files (docs/widgets.md), numbers kept by day, and the home screen's pages."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from lantern import cli, config, links, widgets
from lantern.widgets import MAX_FILES, WidgetError, Widgets

REPO = Path(__file__).resolve().parents[1]
URL = "https://api.example.com/me"
COUNT = {"title": "Followers", "source": {"url": URL, "fields": {"n": "followersCount"}, "every_s": 60},
         "layout": [{"type": "stat", "value": "{n}", "caption": "{n_today} today"},
                    {"type": "chart", "values": "{n}", "over": "days"}]}


def put(home: Path, name: str, what) -> Path:
    (home / "widgets").mkdir(exist_ok=True)
    path = home / "widgets" / name
    if isinstance(what, bytes):
        path.write_bytes(what)
    else:
        path.write_text(what if isinstance(what, str) else json.dumps(what))
    return path


def desk(home: Path, answer=None) -> Widgets:
    return Widgets(home, lambda e: None, fetch_json=lambda url: answer or {"followersCount": 100})


def day(ago: int) -> str:
    return (date.today() - timedelta(days=ago)).isoformat()


def keep(home: Path, rows, w: Widgets) -> None:
    """A widget-days.json with these days of n, from the source w's first file has now."""
    (home / "widget-days.json").write_text(json.dumps(
        {"file-count": {"n": {"from": widgets._origin(w.files[0], "n"), "days": rows}}}))


def test_the_examples_are_right():
    files = sorted((REPO / "examples" / "widgets").glob("*.json"))
    assert files and widgets.file_problems(REPO / "examples" / "widgets") == []


def test_files_come_first_in_the_order_of_their_names_and_hermes_cannot_touch_them(tmp_path):
    put(tmp_path, "b.json", {"type": "clock", "zone": "Asia/Tokyo"})
    put(tmp_path, "A nice one.json", COUNT)
    put(tmp_path, ".hidden.json", COUNT)
    put(tmp_path, "notes.txt", "not a widget")
    w = desk(tmp_path)
    w.upsert({"id": "inbox", "type": "stat", "data": {"value": 4}})
    assert [x["id"] for x in w.public()] == ["file-a-nice-one", "file-b", "inbox"]
    for change in (lambda: w.upsert({"id": "file-b", "type": "text", "data": {"text": "x"}}),
                   lambda: w.set_all([{"id": "file-new", "type": "text", "data": {"text": "x"}}]),
                   lambda: w.update_data("file-b", {})):
        with pytest.raises(WidgetError):
            change()
    assert not w.remove("file-b")
    # What Hermes is told has none of the owner's: a file's address may be private.
    assert [d["id"] for d in w.definitions()] == ["inbox"] and URL not in json.dumps(w.definitions())
    # Nor does the screen hear the address, only the site.
    assert URL not in json.dumps(w.public()) and w.public()[0]["from"] == "api.example.com"
    w.set_all([])  # removing every widget removes Hermes's
    assert [x["id"] for x in w.public()] == ["file-a-nice-one", "file-b"]


def test_a_saved_widget_with_a_files_id_is_dropped(tmp_path):
    (tmp_path / "widgets.json").write_text(
        json.dumps({"widgets": [{"id": "file-a", "type": "text", "data": {"text": "x"}}]}))
    assert desk(tmp_path).items == []


@pytest.mark.parametrize("body, says", [
    ('{"title": "x",\n "layout": [}', "Line 2 is not right"),
    ("[]", "one widget"),
    ("", "Line 1"),
    (b"\xff\xfe\x00", "UTF-8"),
    ("[" * 20000, "could not read"),
    ('{"type": "stat", "data": {"value": ' + "9" * 5000 + "}}", "could not read"),
    ({"title": "x"}, "type must be one of"),
    ({**COUNT, "layuot": []}, "There is no layuot"),
    ({**COUNT, "source": {**COUNT["source"], "every": 5}}, "There is no source.every"),
    ({**COUNT, "source": {**COUNT["source"], "every_s": 5}}, "at least 60"),
    ('{"type": "stat", "source": {"url": "https://a.example", "fields": {"value": "a"}, "every_s": NaN}}', "at least 60"),
    ({**COUNT, "source": {**COUNT["source"], "url": "http://a.example/x"}}, "https"),
    ({**COUNT, "source": {**COUNT["source"], "url": "file:///etc/passwd"}}, "https"),
    ({**COUNT, "layout": [{"type": "stat", "value": "{other}"}]}, "'other'"),
    ({**COUNT, "layout": [{"type": "chart", "values": [1, 2], "over": "days"}]}, "one number"),
    (" " * 40_000, "over 32 kB"),
])
def test_a_wrong_file_says_what_is_wrong_in_its_place(tmp_path, body, says):
    put(tmp_path, "good.json", COUNT)
    put(tmp_path, "wrong.json", body)
    good, wrong = desk(tmp_path).public()
    assert good["type"] == "custom"
    assert wrong["title"] == "wrong.json" and says in wrong["data"]["text"], wrong["data"]["text"]


def test_names_too_alike_and_too_many_files(tmp_path):
    put(tmp_path, "followers-of-my-own-account-one.json", COUNT)
    put(tmp_path, "followers-of-my-own-account-two.json", COUNT)
    w = desk(tmp_path)
    assert len({x["id"] for x in w.public()}) == 2 and "Rename this one" in w.public()[1]["data"]["text"]
    for i in range(20):
        put(tmp_path, f"z{i:02}.json", COUNT)
    assert w.read_files() and len(w.files) == MAX_FILES
    problems = widgets.file_problems(tmp_path / "widgets")
    assert "too like" in problems[0] and "only the first" in problems[1]


def test_a_file_edited_is_read_again_and_fetched_at_once(run, tmp_path):
    path = put(tmp_path, "count.json", COUNT)
    asked = []

    async def main():
        w = Widgets(tmp_path, lambda e: None, fetch_json=lambda url: asked.append(url) or {"followersCount": 100})
        await w.refresh()
        await w.refresh()
        w.check_files()
        assert asked == [URL] and not w._wake.is_set()
        path.write_text(json.dumps(COUNT).replace("/me", "/another"))
        w.check_files()
        assert w._wake.is_set()  # the loop does not wait out its minute
        await w.refresh()
        assert asked == [URL, "https://api.example.com/another"]
        path.unlink()
        await w.refresh()
        assert w.public() == []
    run(main())


def test_files_fetch_as_everything_else_does(run, tmp_path, monkeypatch):
    """Through links.py: nothing on the home network, the tailnet or this machine."""
    for i, url in enumerate(("https://127.0.0.1/x", "https://192.168.1.1/x", "https://100.64.0.1/x",
                             "https://user:pw@example.com/x", "https://example.com:22/x")):
        put(tmp_path, f"w{i}.json", {**COUNT, "source": {**COUNT["source"], "url": url}})
    went_out = []
    monkeypatch.setattr(links.socket, "create_connection", lambda *a, **k: went_out.append(a))

    async def main():
        w = Widgets(tmp_path, lambda e: None)
        await w.refresh()
        assert len(w.public()) == 5 and all(x.get("error") for x in w.public()) and not went_out
        assert "pw" not in json.dumps(w.public())
        # A name that leads home is refused too, whatever its address says.
        monkeypatch.setattr(links.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("192.168.1.1", 443))])
        put(tmp_path, "w0.json", COUNT)
        await w.refresh()
        assert "not a public address" in w.public()[0]["error"] and not went_out
    run(main())


def test_a_number_by_day_and_its_change_today(run, tmp_path):
    put(tmp_path, "count.json", COUNT)

    async def main():
        w = desk(tmp_path, {"followersCount": 1284})
        assert w.public()[0]["parts"][0]["caption"] == "– today"  # nothing read yet
        await w.refresh()
        stat, chart = w.public()[0]["parts"]
        assert stat["value"] == "1,284" and stat["caption"] == "0 today" and chart["points"] == [0.5]

        # The change is since yesterday's last value, and days over a month old have gone.
        keep(tmp_path, [[day(40), 1, 1], [day(2), 1200, 1260], [day(1), 1260, 1278]], w)
        w = desk(tmp_path, {"followersCount": 1284})
        await w.refresh()
        stat, chart = w.public()[0]["parts"]
        assert stat["caption"] == "+6 today" and chart["points"] == [0, 0.75, 1]
        # It was written as the day began, so a restart has it.
        saved = json.loads((tmp_path / "widget-days.json").read_text())
        assert saved["file-count"]["n"]["days"][-1] == [day(0), 1284, 1284]

        # With no yesterday, since the day's first reading; and down is down.
        keep(tmp_path, [[day(3), 9, 9], [day(0), 1300, 1290]], w)
        w = desk(tmp_path, {"followersCount": 1284})
        await w.refresh()
        assert w.public()[0]["parts"][0]["caption"] == "-16 today"
    run(main())


def test_days_start_again_when_the_number_comes_from_elsewhere(run, tmp_path):
    path = put(tmp_path, "count.json", COUNT)

    async def main():
        keep(tmp_path, [[day(1), 5, 5]], desk(tmp_path))
        w = desk(tmp_path, {"followersCount": 34_000_000})
        path.write_text(json.dumps(COUNT).replace("/me", "/another"))
        await w.refresh()
        stat, chart = w.public()[0]["parts"]
        assert stat["caption"] == "0 today" and len(chart["points"]) == 1
        # Broken for a moment while it is edited: its days are still there after.
        good = path.read_text()
        path.write_text(good[:-1])
        assert w.read_files() and w.files[0]["type"] == "text"
        w._save_days()
        path.write_text(good)
        assert w.read_files() and w._by_day(w.files[0])[1] == {"n_today": "0"}
    run(main())


def test_a_placeholder_is_not_a_reading(run, tmp_path):
    put(tmp_path, "count.json", {**COUNT, "data": {"n": 0}})

    async def main():
        w = desk(tmp_path)
        assert w.public()[0]["parts"][0]["value"] == "0"
        await w.refresh()
        assert w.public()[0]["parts"][0]["caption"] == "0 today" and w.history["file-count"]["n"] == [100]
    run(main())


def test_days_of_widgets_hermes_took_away_are_not_kept(tmp_path):
    w = desk(tmp_path)
    layout = [{"type": "chart", "values": "{n}", "over": "days"}]
    for wid in ("a", "b"):
        w.upsert({"id": wid, "type": "custom", "layout": layout, "data": {"n": 1}})
    w.remove("a")
    w._save_days()
    assert list(json.loads((tmp_path / "widget-days.json").read_text())) == ["b"]


@pytest.mark.parametrize("body", [
    "", "[]", '{"file-count": []}', '{"file-count": {"n": {"from": "", "days": 3}}}',
    '{"file-count": {"n": {"days": [["2026-01-01"], [1, 2, 3], ["x", 1, 2], ["2026-01-01", "a", null], 7]}}}',
])
def test_a_damaged_days_file_never_stops_the_desk(run, tmp_path, body):
    put(tmp_path, "count.json", COUNT)
    (tmp_path / "widget-days.json").write_text(body)

    async def main():
        w = desk(tmp_path)
        await w.refresh()
        assert w.public()[0]["parts"][0]["caption"] == "0 today"
    run(main())


def test_a_clock_that_is_behind_leaves_the_days_alone(run, tmp_path):
    put(tmp_path, "count.json", COUNT)
    keep(tmp_path, [[day(-1), 7, 7]], desk(tmp_path))

    async def main():
        w = desk(tmp_path)
        await w.refresh()
        assert w.days["file-count"]["n"]["days"] == [[day(-1), 7, 7]]
        assert w.public()[0]["parts"][0]["caption"] == "– today"
    run(main())


def test_config_check_reads_the_widget_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    put(tmp_path, "count.json", COUNT)
    assert cli.main(["config", "check"]) == 0
    put(tmp_path, "wrong.json", "{")
    capsys.readouterr()
    assert cli.main(["config", "check"]) == 1
    out = capsys.readouterr().out
    assert "wrong.json: Line 1 is not right" in out and "count.json" not in out


def test_pages_are_a_setting_the_screen_and_hermes_may_change():
    assert config.SETTINGS_DEFAULTS["widget_pages"] is False and "widget_pages" in config.HERMES_SETTINGS
    assert config.parse_settings("[sleep]\nwidget_pages = true\n") == ({"widget_pages": True}, [])
    values, problems = config.parse_settings('[sleep]\nwidget_pages = "yes"\n')
    assert values == {} and problems


def test_a_running_desk_shows_a_file_put_there_and_pages_turned_on(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            start = len(screen.events)
            put(short_tmp, "tokyo.json", {"type": "clock", "zone": "Asia/Tokyo"})
            shown = await screen.wait("widgets", after=start, where=lambda e: e["widgets"])
            assert [w["id"] for w in shown["widgets"]] == ["file-tokyo"]
            assert (await fake.mcp_call("desk_status", {}))["structuredContent"]["widgets"] == []
            changed = await fake.mcp_call("change_settings", {"changes": {"widget_pages": True}})
            assert not changed["isError"]
            await screen.wait("settings", after=start, where=lambda e: e["settings"]["widget_pages"] is True)
    run(main())
