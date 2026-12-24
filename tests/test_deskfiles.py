"""The desk's look as files: what Hermes may write, what it may not, and getting back."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import tomllib
from datetime import datetime

import pytest

from conftest import until
from lantern import config, deskfiles, guide, scenes, theme
from lantern.errors import LanternError

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
PNG2 = PNG + b"\0"
SCENE = 'schema = 1\n# mine\n[[layers]]\ntype = "gradient"\ncolours = ["#000010", "#203060"]\n'


def text(result) -> str:
    return result["content"][0]["text"]


def data(result):
    assert not result["isError"], text(result)
    return result["structuredContent"]


@pytest.fixture
def files(short_tmp):
    sent = []
    made = deskfiles.DeskFiles(short_tmp, sent.append, scenes.Scenes(short_tmp, sent.append))
    made.sent = sent
    return made


async def connected(screen) -> None:
    await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")


# -- the guide, and the files themselves ------------------------------------------------------------

def test_every_example_in_the_guide_is_one_the_desk_takes():
    seen = 0
    for topic, words in guide.TOPICS.items():
        assert len(words) < 6500, topic  # Hermes reads it in a chat
        for kind, body in re.findall(r"```(toml|json)\n(.*?)```", words, re.S):
            seen += 1
            if kind == "json":
                scenes.clean_scene(json.loads(body.replace("\n", "")))
                continue
            raw = tomllib.loads(body)
            {"look": theme.look_of, "scene": lambda r: scenes.scene_of(r, "night")}.get(topic, deskfiles.clean_desk)(raw)
    assert seen >= 7


def test_a_scene_is_written_so_that_a_person_can_read_it():
    raw = {"schema": 1, "palette": {"y": "#ffee88"}, "sprites": {"moon": {"frames": [["yy", "y."], [".y", "yy"]], "fps": 2}},
           "layers": [{"type": "sprite", "sprite": "moon", "wave": {"y": 2, "every_s": 4}, "x": None},
                      {"type": "program", "code": "fn draw(t, frame) {\n  // \"it's\" \\n\n  clear(0);\n}\n"}]}
    out = deskfiles.dump(raw)
    assert '    "yy",\n    "y.",\n' in out and "fn draw(t, frame) {\n  //" in out
    del raw["layers"][0]["x"]
    assert tomllib.loads(out) == raw


def test_changing_one_line_of_desk_toml_keeps_the_rest_and_its_comments(files):
    files.put("scenes/a.toml", SCENE)
    (files.root / "desk.toml").write_text('schema = 1\n# my own words\n[lock]\nscene = ""  # none\n\n[[rule]]\n'
                                          'when = {after = "21:00"}\nscene = "a"\n')
    files.tick(datetime(2026, 12, 24, 12))
    files.scenes.add_picture("dot", PNG)
    files.set_lock("a")
    files.set_chat({"picture": "dot", "dim": 0.8})
    now = (files.root / "desk.toml").read_text()
    assert "# my own words" in now and "[[rule]]" in now
    assert files.desk["lock"] == {"scene": "a"} and files.desk["chat"]["dim"] == 0.8 and len(files.desk["rules"]) == 1
    files.set_chat(None)
    assert files.desk["chat"] is None and "[chat]" not in (files.root / "desk.toml").read_text()


@pytest.mark.parametrize("when, at, holds", [
    ({"after": "21:00", "before": "07:00"}, "2026-12-24 23:00", True),
    ({"after": "21:00", "before": "07:00"}, "2026-12-24 06:59", True),
    ({"after": "21:00", "before": "07:00"}, "2026-12-24 07:00", False),
    ({"after": "09:00", "before": "17:00"}, "2026-12-24 08:59", False),
    ({"after": "18:00"}, "2026-12-24 18:00", True),
    ({"from": "12-01", "until": "01-06"}, "2027-01-06 23:59", True),
    ({"from": "12-01", "until": "01-06"}, "2026-11-30 10:00", False),
    ({"days": ["thu"]}, "2026-12-24 10:00", True),
    ({"days": ["sat", "sun"]}, "2026-12-24 10:00", False),
    ({"playing": True}, "2026-12-24 10:00", False),
    ({"playing": False, "before": "11:00"}, "2026-12-24 10:00", True),
])
def test_when_a_rule_holds(when, at, holds):
    assert deskfiles.holds(when, datetime.fromisoformat(at), False) is holds


def test_the_first_rule_that_names_a_part_decides_it():
    desk = deskfiles.clean_desk({"lock": {"scene": "day"}, "rule": [
        {"when": {"after": "20:00"}, "look": "ember"}, {"when": {"after": "18:00"}, "scene": "night", "look": "ocean"}]})
    now = deskfiles.effective(desk, datetime(2026, 12, 24, 21), False)
    assert (now["scene"], now["look"], now["rule"]) == ("night", "ember", {"look": 1, "scene": 2})
    assert deskfiles.effective(desk, datetime(2026, 12, 24, 12), False)["scene"] == "day"


@pytest.mark.parametrize("raw, says", [
    ({"locks": {}}, "locks"), ({"schema": 9}, "schema"), ({"chat": {"picture": "a", "dim": 0.1}}, "0.6"),
    ({"rule": [{"when": {}, "scene": "a"}]}, "when"), ({"rule": [{"when": {"after": "9pm"}, "scene": "a"}]}, "18:00"),
    ({"rule": [{"when": {"playing": True}}]}, "scene, look or chat"), ({"lock": {"scene": "../x"}}, "name"),
    ({"rule": [{"when": {"playing": True}, "scene": "a"}] * 13}, "12"),
])
def test_a_desk_toml_that_will_not_do_is_explained(raw, says):
    with pytest.raises(LanternError) as exc:
        deskfiles.clean_desk(raw)
    assert says in str(exc.value)


# -- Hermes, over MCP ------------------------------------------------------------------------------------

def test_a_picture_from_hermess_machine_goes_behind_the_chat_and_away_again(run, short_tmp, desk_ctx):
    """What the owner asks for: "use this picture as the background"."""
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            photo = short_tmp / "beach.png"
            photo.write_bytes(PNG)
            fake.files[str(photo)] = PNG
            assert "set_background" in text(await fake.mcp_call("desk_guide", {}))
            no = await fake.mcp_call("set_background", {"picture": "beach"})
            assert no["isError"] and "add_picture" in text(no)
            for bad in ("/etc/passwd", "beach.png", "https://x/y.png"):
                assert (await fake.mcp_call("add_picture", {"name": "beach", "file": bad}))["isError"], bad
            assert data(await fake.mcp_call("add_picture", {"name": "beach", "file": str(photo)}))["picture"]["width"] == 1
            start = len(screen.events)
            done = data(await fake.mcp_call("set_background", {"picture": "beach", "pixels": 4}))
            assert done["showing"]["chat_background"] == "beach"
            shown = (await screen.wait("background", after=start))["background"]
            assert shown["url"].startswith("/scene/picture/beach?v=") and shown["dim"] == 0.7 and shown["pixels"] == 4
            assert (await screen.op("status"))["status"]["background"] == shown
            assert (config.config_dir(short_tmp) / "pictures" / "beach.png").read_bytes() == PNG
            assert (await fake.mcp_call("delete_file", {"path": "pictures/beach"}))["isError"]  # it is on show
            data(await fake.mcp_call("undo_change", {}))
            await screen.wait("background", after=start, where=lambda e: e["background"] is None)
    run(main())


def test_hermes_writes_files_and_a_bad_one_changes_nothing(run, short_tmp, desk_ctx, caplog):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            root = config.config_dir(short_tmp)
            done = data(await fake.mcp_call("write_file", {"path": "scenes/calm.toml", "text": SCENE}))
            assert (root / "scenes" / "calm.toml").read_text() == SCENE  # comments and all
            read = data(await fake.mcp_call("read_file", {"path": "scenes/calm.toml"}))
            assert read["version"] == done["version"] and read["text"] == SCENE
            with caplog.at_level(logging.INFO, "lantern.mcp"):
                no = await fake.mcp_call("write_file", {"path": "scenes/calm.toml", "was": read["version"],
                                                        "text": SCENE.replace("gradient", "hologram")})
            assert no["isError"] and "type is one of" in text(no) and "desk_guide" in text(no)
            assert "write_file was refused" in caplog.text  # and the owner can see why
            # Not without having read it, nor over a newer one.
            assert (await fake.mcp_call("write_file", {"path": "scenes/calm.toml", "text": SCENE + "\n"}))["isError"]
            assert (root / "scenes" / "calm.toml").read_text() == SCENE
            tried = data(await fake.mcp_call("write_file", {"path": "desk.toml", "check_only": True,
                                                            "text": '[lock]\nscene = "calm"\n'}))
            assert tried["ok"] and not (root / "desk.toml").exists()
            data(await fake.mcp_call("write_file", {"path": "desk.toml", "text": '[lock]\nscene = "calm"\n'}))
            assert service.desk.scenes.name == "calm"
            missing = await fake.mcp_call("write_file", {"path": "desk.toml", "text": '[lock]\nscene = "gone"\n'})
            assert missing["isError"] and "calm" in text(missing)
            listed = data(await fake.mcp_call("list_files", {}))
            assert [f["path"] for f in listed["files"]] == ["desk.toml", "scenes/calm.toml"]
            data(await fake.mcp_call("delete_file", {"path": "desk.toml"}))
            assert service.desk.scenes.name is None  # the plain desk
            data(await fake.mcp_call("undo_change", {}))
            assert service.desk.scenes.name == "calm"
    run(main())


def test_nothing_but_the_looks_files_can_be_named(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            root = config.config_dir(short_tmp)
            settings = config.settings_path(short_tmp).read_text()
            for path in ("settings.toml", "../credentials.json", "scenes/../settings.toml", "/etc/passwd", "scenes/a.toml/..",
                         "scenes/A.toml", "themes/x.toml\n", "pictures/../mcp.json", "", None, 3, ["desk.toml"]):
                for tool in ("read_file", "write_file", "delete_file"):
                    no = await fake.mcp_call(tool, {"path": path, "text": SCENE})
                    assert no["isError"], (tool, path)
            (root / "scenes").mkdir()
            (root / "scenes" / "link.toml").symlink_to(config.settings_path(short_tmp))
            for tool in ("read_file", "write_file", "delete_file"):
                assert (await fake.mcp_call(tool, {"path": "scenes/link.toml", "text": SCENE}))["isError"], tool
            assert config.settings_path(short_tmp).read_text() == settings
    run(main())


def test_the_owner_decides_which_files(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            data(await fake.mcp_call("write_file", {"path": "themes/dusk.toml", "text": 'accent = "#ff9ecf"\n'}))
            config.write_settings({"hermes_may": ["scenes"]}, short_tmp)
            for tool, args in (("write_file", {"path": "themes/x.toml", "text": 'accent = "#ff9ecf"\n'}),
                               ("delete_file", {"path": "themes/dusk.toml"}), ("undo_change", {}),
                               ("write_file", {"path": "desk.toml", "text": '[[rule]]\nwhen = {after = "20:00"}\nlook = "dusk"\n'}),
                               ("write_file", {"path": "scenes/p.toml", "text":
                                               '[[layers]]\ntype = "program"\ncode = "fn draw(t, frame) {}"\n'})):
                no = await fake.mcp_call(tool, args)
                assert no["isError"] and "allowed" in text(no), (tool, args)
            data(await fake.mcp_call("write_file", {"path": "scenes/calm.toml", "text": SCENE}))
            config.write_settings({"hermes_may": ["look"]}, short_tmp)
            assert (await fake.mcp_call("delete_file", {"path": "scenes/calm.toml"}))["isError"]
    run(main())


# -- the owner, by hand --------------------------------------------------------------------------------------

def test_a_file_edited_by_hand_shows_and_a_slip_changes_nothing(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            root = config.config_dir(short_tmp)
            (root / "scenes").mkdir()
            (root / "scenes" / "calm.toml").write_text(SCENE)
            (root / "desk.toml").write_text('[lock]\nscene = "calm"\n')
            await until(lambda: service.desk.scenes.name == "calm", what="the scene")
            (root / "desk.toml").write_text('[lock\n')
            await until(lambda: service.desk.files.problem, what="the mistake")
            assert service.desk.scenes.name == "calm"
            told = data(await fake.mcp_call("desk_status", {}))["scene"]
            assert told["lock_scene"] == "calm" and "desk.toml" in told["problem"]
            no = await fake.mcp_call("show_scene", {"name": ""})  # nor is it written over
            assert no["isError"] and (root / "desk.toml").read_text() == "[lock\n"
            assert any("desk.toml" in p for p in deskfiles.file_problems(short_tmp))
    run(main())


def test_undo_never_loses_what_the_owner_wrote_since(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            data(await fake.mcp_call("write_file", {"path": "scenes/calm.toml", "text": SCENE}))
            path = config.config_dir(short_tmp) / "scenes" / "calm.toml"
            mine = SCENE.replace("#203060", "#603020")
            path.write_text(mine)
            os.utime(path, (1, 1))
            no = await fake.mcp_call("undo_change", {})
            assert no["isError"] and "owner" in text(no) and path.read_text() == mine
            assert (await screen.op("changes.undo"))["kept_beside"] == ["scenes/calm.toml.before-undo"]
            assert not path.exists() and path.with_name("calm.toml.before-undo").read_text() == mine
    run(main())


def test_a_picture_replaced_or_deleted_comes_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            for body in (PNG, PNG2):
                data(await fake.mcp_call("add_picture", {"name": "dot", "data": base64.b64encode(body).decode()}))
            data(await fake.mcp_call("delete_file", {"path": "pictures/dot"}))
            data(await fake.mcp_call("undo_change", {}))
            assert service.desk.scenes.picture_bytes("dot") == (PNG2, "image/png")
            data(await fake.mcp_call("undo_change", {}))
            assert service.desk.scenes.picture_bytes("dot")[0] == PNG
            data(await fake.mcp_call("undo_change", {}))
            assert service.desk.scenes.pictures() == []
    run(main())


def test_a_rules_look_goes_over_hermess_colours_and_gives_them_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await connected(screen)
            await fake.mcp_call("set_theme", {"preset": "rose"})
            rule = '[[rule]]\nwhen = {days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]}\nlook = "ocean"\n'
            done = data(await fake.mcp_call("write_file", {"path": "desk.toml", "text": rule}))
            assert done["showing"]["decided_by_rule"] == {"look": 1}
            assert service.desk.theme["preset"] == "ocean" and service.desk.theme["from"] == "rule"
            await fake.mcp_call("delete_file", {"path": "desk.toml"})
            assert service.desk.theme["preset"] == "rose"
    run(main())


def test_the_files_travel_with_the_rest_of_the_desk(short_tmp, monkeypatch, capsys):
    from lantern import cli

    monkeypatch.setenv("LANTERN_CONFIG", str(short_tmp / "one"))
    monkeypatch.setenv("LANTERN_HOME", str(short_tmp))
    kept = scenes.Scenes(short_tmp, lambda e: None)
    files = deskfiles.DeskFiles(short_tmp, lambda e: None, kept)
    kept.add_picture("dot", PNG)
    files.set_scene({"name": "wall", "layers": [{"type": "picture", "from": "dot"}]}, True)
    pack = str(short_tmp / "desk.tar.gz")
    assert cli._export(pack) == 0
    monkeypatch.setenv("LANTERN_CONFIG", str(short_tmp / "two"))
    assert cli._import(pack) == 0, capsys.readouterr().err
    kept = scenes.Scenes(short_tmp, lambda e: None)
    deskfiles.DeskFiles(short_tmp, lambda e: None, kept)
    assert kept.name == "wall" and kept.has_picture("dot")
