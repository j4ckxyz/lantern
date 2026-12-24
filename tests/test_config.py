"""Settings: settings.toml, how each setting is checked, the service following the file, `lantern
config` and `lantern bot`, and the reference that describes them."""

from __future__ import annotations

import asyncio
import json
import stat
import tomllib

import pytest

from conftest import REPO, until

from lantern import cli, config


# -- each setting -----------------------------------------------------------------------------------

def test_every_setting_is_described_and_checked():
    assert set(config.SETTINGS_INFO) == set(config.ALL_DEFAULTS)
    assert not set(config.SETTINGS_DEFAULTS) & set(config.FILE_DEFAULTS)
    for key, default in config.ALL_DEFAULTS.items():
        section, about = config.SETTINGS_INFO[key]
        assert section in config.SECTIONS and about and not about.endswith("."), key
        assert config.allowed(key), key
        assert config.check_setting(key, default) == default, key  # every default is a valid value
    assert not set(config.RETIRED) & set(config.ALL_DEFAULTS)


def test_typed_values_are_read_and_refusals_say_why():
    assert config.parse_setting("now_playing", "on") is True
    assert config.parse_setting("read_aloud", "False") is False
    assert config.parse_setting("dim_after_s", "300") == 300
    assert config.parse_setting("brightness", "0.5") == 0.5
    assert config.parse_setting("mic", "") == ""
    assert config.parse_setting("touch_calibration", "[]") is None
    assert config.parse_setting("touch_calibration", "1, 0, 0, 0, 1, 0") == [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    assert config.parse_setting("default_profile", "  coder ") == "coder"
    assert config.parse_setting("stt_providers", "groq, deepinfra") == ["groq", "deepinfra"]
    assert config.parse_setting("stt_providers", '["groq"]') == ["groq"]
    assert config.parse_setting("button", "F13") == "f13"
    assert config.parse_setting("theme", '"light"') == "light"  # TOML's own form works too
    assert config.parse_setting("off_during_quiet", "yes") is True
    assert config.parse_setting("display_backlight", "fb_ili9341") == "fb_ili9341"
    assert config.parse_setting("display_backlight", "none") == "none"
    for key, text, says in [("theme", "purple", '"dark", "light" or "auto"'), ("read_aloud", "maybe", "true or false"),
                            ("brightness", "3", "from 0.05 to 1"), ("dim_after_s", "-1", "seconds"),
                            ("quiet_start", "7am", "HH:MM"), ("mic", "hw:0; rm -rf /", "ALSA"),
                            ("touch_calibration", "1,2,3", "six numbers"), ("nope", "1", "no setting called nope"),
                            ("display_rotate", "90", "no longer has"), ("button", "a", "never types"),
                            ("button", "30", "never types"),
                            ("stt_model", "a b", "OpenRouter model"), ("stt_providers", "groq;x", "providers"),
                            ("display_backlight", "/sys/class/backlight/../../etc", "/sys/class/backlight"),
                            ("display_backlight", "a b", "/sys/class/backlight")]:
        with pytest.raises(ValueError, match=says):
            config.parse_setting(key, text)


def test_the_screen_is_still_forgiving_and_cannot_reach_the_file_only_settings():
    """What a screen sends is cleaned, never refused: a slider past its end is brought within it. The
    speech-to-text and panel settings are not the screens' to change."""
    cleaned = config.clean_settings({"brightness": 7, "theme": "purple", "bogus": 1, "dim_after_s": 300.0,
                                     "stt_model": "someone/else", "display_keys": "off",
                                     "display_backlight": "none", "off_during_quiet": True})
    assert cleaned == {"brightness": 1.0, "dim_after_s": 300, "off_during_quiet": True}


# -- the file ---------------------------------------------------------------------------------------

def test_the_file_says_what_each_setting_does_and_sets_only_what_was_chosen():
    text = config.template({"text_size": "large", "button": "f13"})
    assert tomllib.loads(text)  # it is TOML
    assert config.parse_settings(text) == ({"text_size": "large", "button": "f13"}, [])
    for key, (section, about) in config.SETTINGS_INFO.items():
        assert f"[{section}]" in text
        assert f"{key} = " in text, key  # every setting is in it, most commented out at their default
    assert '# theme = "dark"' in text and 'text_size = "large"' in text
    assert "lantern stt-key" in text  # where the secrets are instead


def test_editing_keeps_every_other_line_as_it_was():
    text = config.template({}) + "\n# my note: the desk in the hall\n"
    text = text.replace('# theme = "dark"', 'theme = "light"  # dark at night is too much')
    edited = config.edit_settings_text(text, {"text_size": "large", "theme": None, "touch_calibration": [1, 0, 0, 0, 1, 0],
                                              "stt_providers": []})
    values, problems = config.parse_settings(edited)
    assert values == {"text_size": "large", "touch_calibration": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0], "stt_providers": []}
    assert not problems
    assert "# my note: the desk in the hall" in edited
    assert len(edited.splitlines()) == len(text.splitlines())  # each change took its own line's place
    after = edited.index("[display]")
    assert after < edited.index("touch_calibration = [") < edited.index("[hermes]")  # in its own section


def test_a_value_over_several_lines_is_rewritten_rather_than_broken(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    path = config.ensure_settings_file()
    path.write_text('[voice]\nstt_providers = [\n  "groq",\n  "deepinfra",\n]\n[screen]\ntext_size = "large"\n')
    config.write_settings({"stt_providers": ["groq"]})
    assert config.read_settings_file(path) == ({"stt_providers": ["groq"], "text_size": "large"}, [])


def test_mistakes_are_found_and_said_plainly():
    values, problems = config.parse_settings(
        '[screen]\ntext_size = "huge"\nbogus = 1\n[chats]\ntext_size = "large"\n[nonsense]\nx = 1\ntheme = "light"\n')
    assert values == {}  # the first text_size counts, and is wrong; theme is inside [nonsense]
    assert problems == [
        '[screen] text_size: text_size takes "compact", "comfortable" or "large". Its default is used.',
        "[screen] bogus: there is no setting called bogus.",
        "[chats] text_size: text_size is set twice (first as [screen] text_size); the first is used.",
        "nonsense: there is no setting called nonsense (the sections are screen, chats, sleep, sound, voice, keys, "
        "display, hermes).",
    ]
    assert config.parse_settings("text_size = 'large'\n") == ({"text_size": "large"}, [])  # sections are optional
    with pytest.raises(config.SettingsFileError, match="not valid TOML"):
        config.parse_settings_strict("text_size = \n")
    assert config.parse_settings("text_size = \n")[0] == {}


def test_a_broken_file_is_left_for_a_person_to_fix(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    path = config.ensure_settings_file()
    path.write_text('text_size = "large\n')
    with pytest.raises(ValueError, match="Fix it first"):
        config.write_settings({"theme": "light"})
    assert path.read_text() == 'text_size = "large\n'


def test_the_button_s_gestures_can_never_leave_it_stuck(tmp_path, monkeypatch):
    """docs/configuration.md, "The one button's gestures": something moves and something chooses."""
    pad = {"button_press": "back", "button_double": "ok", "button_hold": "menu"}
    assert config.gestures_problem({}) == "" and config.gestures_problem(pad) == ""
    assert "nothing to move through a list" in config.gestures_problem({"button_press": "back"})
    assert "nothing to choose" in config.gestures_problem({"button_hold": "next"})
    assert config.gestures_problem({"button_press": "menu", "button_hold": "talk"}) == ""
    with pytest.raises(ValueError, match="takes"):
        config.check_setting("button_press", "talk")  # push to talk is the hold's alone
    # By hand in the file: the three are at their defaults, and the file says why.
    values, problems = config.parse_settings('[keys]\nbutton_press = "back"\nbutton_hold = "none"\nbutton = "f13"\n')
    assert values == {"button": "f13"}
    assert problems == ["The button would be stuck, with nothing to move through a list: one of button_press, "
                        "button_double and button_hold must be next or menu. The button's gestures are at their "
                        "defaults until that is fixed."]
    # Written: refused, the file as it was; together they may move.
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    path = config.ensure_settings_file()
    config.write_settings(pad)
    text = path.read_text()
    for changes in ({"button_hold": None}, {"button_double": "none"}, {"button_press": "none", "button_hold": "back"}):
        with pytest.raises(ValueError, match="would be stuck.*Nothing was changed"):
            config.write_settings(changes)
        assert path.read_text() == text
    config.write_settings({"button_press": "next", "button_double": None, "button_hold": None})
    assert config.read_settings_file(path) == ({"button_press": "next"}, [])
    labels = {r["key"]: r for r in config.describe({}, [], [], [])["settings"]}
    assert labels["button_hold"]["shown"] == "Talk" and labels["button_hold"]["hermes"]
    assert [c["label"] for c in labels["button_double"]["choices"]] == ["Nothing", "OK", "Next", "Back", "The menu"]


def test_what_a_desk_set_before_is_carried_over_once(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    (tmp_path / "settings.json").write_text(json.dumps({"theme": "light", "dim_after_s": 300, "bogus": 1}))
    (tmp_path / "config.json").write_text(json.dumps({"url": "https://h.example", "stt_model": "openai/whisper-1",
                                                      "stt_providers": ["groq", "deepinfra"], "stt_language": "en"}))
    assert config.load_settings()["theme"] == "light"  # before there is a file: settings.json
    path = config.ensure_settings_file()
    assert path == tmp_path / "settings.toml"
    assert stat.S_IMODE(path.stat().st_mode) == 0o644  # no secrets: the screen's account reads it
    assert config.read_settings_file(path) == ({"theme": "light", "dim_after_s": 300, "stt_model": "openai/whisper-1"}, [])
    assert not (tmp_path / "settings.json").exists() and (tmp_path / "settings.json.old").exists()
    assert config.load_settings()["dim_after_s"] == 300
    config.write_settings({"stt_language": ""})
    assert config.load()["stt_model"] == "openai/whisper-1" and config.load()["stt_language"] == ""
    path.unlink()  # removed: the next file starts afresh, not from the old settings.json
    assert config.read_settings_file(config.ensure_settings_file()) == ({}, [])


def test_what_the_small_display_was_set_to_is_carried_over(tmp_path):
    defaults = tmp_path / "lantern-display"
    defaults.write_text("# comment\nLANTERN_DISPLAY_FB=fb_ili9341\nLANTERN_DISPLAY_ROTATE=90\nLANTERN_DISPLAY_THEME=\n"
                        "LANTERN_DISPLAY_TOUCH=off\nLANTERN_DISPLAY_MIC=plughw:CARD=Device,DEV=0\n"
                        "LANTERN_DISPLAY_KEYMAP=uk\n")
    assert config.read_display_defaults(defaults) == {"display_fb": "fb_ili9341", "display_touch": "off",
                                                      "mic": "plughw:CARD=Device,DEV=0"}


def test_a_file_from_before_the_old_screens_went_is_read_and_kept(tmp_path, monkeypatch, capsys):
    """An update keeps settings.toml: what only the old screens read is passed over without a word,
    everything else is used, and the lines stay for the version before, if the desk goes back to it."""
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    path = tmp_path / "settings.toml"
    old = ('schema = 1\n[screen]\ntheme = "light"\n[sound]\nsounds = true\nsound_volume = 0.2\n[keys]\n'
           'button_approval = "tap"\nbutton = "f13"\n[display]\ndisplay_rotate = 90\ndisplay_theme = "mono"\n'
           'display_font = "vga"\ndisplay_keymap = "gb"\ntouch_calibration = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]\n')
    path.write_text(old)
    kept = {"theme": "light", "button": "f13", "display_keymap": "gb", "touch_calibration": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]}
    assert config.read_settings_file(path) == (kept, [])
    assert config.migrate_settings_file() == [] and path.read_text() == old
    assert cli.main(["config", "check"]) == 0
    capsys.readouterr()
    config.write_settings({"theme": "dark"})
    assert path.read_text() == old.replace('theme = "light"', 'theme = "dark"', 1)
    assert cli.main(["config", "set", "sounds=on"]) == 1
    assert "no longer has" in capsys.readouterr().err


def test_the_desk_s_own_file_is_in_etc_lantern_once_it_may_be(tmp_path, monkeypatch):
    system = tmp_path / "etc-lantern"
    monkeypatch.setattr(config, "SYSTEM_CONFIG", system)
    monkeypatch.setattr(config, "SYSTEM_HOME", tmp_path / "var-lib-lantern")
    monkeypatch.delenv("LANTERN_CONFIG", raising=False)
    assert config.config_dir(config.SYSTEM_HOME) == config.SYSTEM_HOME  # no /etc/lantern of its own yet
    system.mkdir()
    assert config.config_dir(config.SYSTEM_HOME) == system
    assert config.config_dir(tmp_path / "elsewhere") == tmp_path / "elsewhere"  # a development desk
    monkeypatch.setenv("LANTERN_CONFIG", str(tmp_path / "chosen"))
    assert config.config_dir(config.SYSTEM_HOME) == tmp_path / "chosen"


# -- lantern config ---------------------------------------------------------------------------------

def test_lantern_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    path = tmp_path / "settings.toml"
    assert cli.main(["config", "set", "dim_after_s=300", "theme=light", "mic="]) == 0
    out = capsys.readouterr().out
    assert 'theme = "light"' in out and "within a few seconds" in out
    assert config.read_settings_file(path)[0] == {"dim_after_s": 300, "theme": "light", "mic": ""}  # set: kept

    assert cli.main(["config", "set", "theme=purple"]) == 1
    assert 'theme takes "dark", "light" or "auto"' in capsys.readouterr().err
    assert config.read_settings_file(path)[0]["theme"] == "light"  # nothing half-applied

    assert cli.main(["config", "set", "accent", "green"]) == 0  # KEY VALUE works for one
    assert cli.main(["config", "set", "display_keys=off"]) == 0
    assert "sudo systemctl restart lantern-screen" in capsys.readouterr().out
    assert cli.main(["config", "get", "dim_after_s"]) == 0
    assert capsys.readouterr().out.strip() == "300"
    assert cli.main(["config", "unset", "dim_after_s"]) == 0
    assert "(default)" in capsys.readouterr().out
    assert cli.main(["config", "get", "dim_after_s", "theme", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"dim_after_s": 120, "theme": "light"}

    assert cli.main(["config", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert set(rows) == set(config.ALL_DEFAULTS)
    assert rows["theme"] == {"value": "light", "default": "dark", "set": True, "section": "screen",
                             "takes": '"dark", "light" or "auto"', "about": config.SETTINGS_INFO["theme"][1],
                             "screens": True}
    assert rows["stt_model"]["screens"] is False
    assert cli.main(["config"]) == 0
    assert "[voice]" in capsys.readouterr().out

    assert cli.main(["config", "path"]) == 0
    assert capsys.readouterr().out.strip() == str(path)
    assert cli.main(["config", "check"]) == 0
    assert "is fine" in capsys.readouterr().out
    path.write_text(path.read_text() + '\ntext_size = "huge"\n')
    assert cli.main(["config", "check"]) == 1
    assert 'text_size takes "compact"' in capsys.readouterr().out
    assert cli.main(["config", "get", "nothing"]) == 1


def test_lantern_stt_model_writes_the_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    assert cli.main(["stt-model", "openai/whisper-1", "--providers", "groq", "--language", ""]) == 0
    assert "(detected)" in capsys.readouterr().out
    assert config.read_settings_file(tmp_path / "settings.toml")[0] == {
        "stt_model": "openai/whisper-1", "stt_providers": ["groq"], "stt_language": ""}
    assert cli.main(["stt-model", "--providers", "groq;rm"]) == 1


# -- the service ------------------------------------------------------------------------------------

def test_the_service_follows_the_file_and_writes_the_screens_changes_into_it(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setattr("lantern.service.SETTINGS_POLL_S", 0.1)

    async def go():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            path = short_tmp / "settings.toml"
            assert path.exists()

            # A person (or an agent) edits the file: every screen follows, with no restart.
            text = path.read_text().replace('# text_size = "comfortable"', 'text_size = "large"  # for my eyes')
            seen = len(screen.events)
            path.write_text(text)
            event = await screen.wait("settings", after=seen)
            assert event["settings"]["text_size"] == "large" and service.settings["text_size"] == "large"

            # A screen changes one: it goes into the file, the person's comment kept.
            await screen.op("settings.set", changes={"theme": "light", "text_size": "compact"})
            text = path.read_text()
            assert 'theme = "light"' in text and 'text_size = "compact"' in text and "# for my eyes" not in text
            assert config.read_settings_file(path)[0] == {"theme": "light", "text_size": "compact"}

            # A mistake: nothing changes, and the screen says where to look.
            seen = len(screen.events)
            path.write_text(text.replace('theme = "light"', 'theme = "light'))
            notice = await screen.wait("notice", after=seen)
            assert "lantern config check" in notice["text"] and service.settings["theme"] == "light"
            refused = await screen.op("settings.set", changes={"theme": "dark"})
            assert not refused["ok"] and "Fix it first" in refused["error"]

            # Fixed, with a value it cannot use: the rest applies, and that one is its default.
            seen = len(screen.events)
            path.write_text(text.replace('theme = "light"', 'theme = "auto"\ndim_after_s = -5'))
            event = await screen.wait("settings", after=seen)
            assert event["settings"]["theme"] == "auto" and event["settings"]["dim_after_s"] == 120
            assert "can't use" in (await screen.wait("notice", after=seen))["text"]

            # Removed: back to the defaults, in a fresh file.
            seen = len(screen.events)
            path.unlink()
            event = await screen.wait("settings", after=seen)
            assert event["settings"]["theme"] == "dark" and event["settings"]["text_size"] == "comfortable"
            await until(path.exists, what="a fresh settings.toml")
    run(go())


def test_choosing_the_bot_in_the_file_or_with_lantern_bot(run, short_tmp, desk_ctx, monkeypatch, capsys):
    monkeypatch.setattr("lantern.service.SETTINGS_POLL_S", 0.1)
    monkeypatch.setenv("LANTERN_HOME", str(short_tmp))

    async def go():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            assert service.conversation.view["profile"] == "default"
            assert await asyncio.to_thread(cli.main, ["bot"]) == 0
            out = capsys.readouterr().out
            assert "* default" in out and "sidequest-content" in out and "lantern bot NAME" in out

            assert await asyncio.to_thread(cli.main, ["bot", "Sidequest Content"]) == 0  # by its name on screen
            assert "talks to Sidequest Content (sidequest-content)" in capsys.readouterr().out
            await until(lambda: service.conversation.view["profile"] == "sidequest-content", what="its main chat")
            assert service.settings["default_profile"] == "sidequest-content"

            assert await asyncio.to_thread(cli.main, ["bot", "nobody"]) == 1
            assert "no bot called nobody" in capsys.readouterr().err
            assert await asyncio.to_thread(cli.main, ["config", "set", "default_profile=nobody"]) == 1
            assert await asyncio.to_thread(cli.main, ["bot", "--json"]) == 0
            rows = json.loads(capsys.readouterr().out)
            assert [r["name"] for r in rows if r["chosen"]] == ["sidequest-content"]

            # In the file by hand: the desk follows that too.
            config.write_settings({"default_profile": "default"})
            await until(lambda: service.conversation.view["profile"] == "default", what="back to the default bot")
    run(go())


# -- the reference ----------------------------------------------------------------------------------

def test_the_reference_covers_every_setting():
    """docs/configuration.md is what an agent reads to set the desk up: it must not fall behind."""
    reference = (REPO / "docs" / "configuration.md").read_text()
    api = (REPO / "docs" / "local-api.md").read_text()
    for key in config.ALL_DEFAULTS:
        assert f"`{key}`" in reference, f"docs/configuration.md does not describe {key}"
    for key in config.SETTINGS_DEFAULTS:
        assert f"`{key}`" in api, f"docs/local-api.md does not list {key}"
    for section in config.SECTIONS:
        assert f"`[{section}]`" in reference, f"docs/configuration.md does not mention [{section}]"


def test_a_settings_screen_sees_every_setting_and_puts_them_back(run, short_tmp, desk_ctx):
    """settings.describe, settings.set with the look, and settings.reset (docs/local-api.md)."""

    async def go():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            path = short_tmp / "settings.toml"
            got = await screen.op("settings.describe")
            rows = {r["key"]: r for r in got["settings"]}
            assert list(rows) == list(config.SETTINGS_INFO) and [s["name"] for s in got["sections"]] == list(config.SECTIONS)
            assert rows["text_size"]["kind"] == "choice" and rows["text_size"]["shown"] == "Comfortable"
            assert rows["dim_after_s"]["shown"] == "2 min" and {"value": 0, "label": "Never"} in rows["dim_after_s"]["choices"]
            assert rows["colours"]["screen"] and rows["colours"]["value"] == "lantern"
            assert rows["default_profile"]["choices"] and not rows["lock_after_s"]["hermes"]
            # What only the file changes is shown, never offered.
            for key in ("stt_model", "display_fb", "hermes_screenshots", "touch_calibration", "wake_word", "speaker"):
                assert rows[key]["kind"] == "fixed" and not rows[key]["screen"] and not rows[key]["choices"], key

            # The look and a setting, from the screen, into the file.
            seen = len(screen.events)
            await screen.op("settings.set", changes={"colours": "ember", "dim_after_s": 45})
            await screen.wait("theme", after=seen)
            assert config.read_settings_file(path)[0] == {"colours": "ember", "dim_after_s": 45}
            rows = {r["key"]: r for r in (await screen.op("settings.describe"))["settings"]}
            assert rows["colours"]["value"] == "ember" and rows["dim_after_s"]["shown"] == "45 s"
            assert [c["value"] for c in rows["dim_after_s"]["choices"]][:4] == [0, 30, 45, 60]
            refused = await screen.op("settings.set", changes={"colours": "no-such-look"})
            assert not refused["ok"] and "no look" in refused["error"]
            # A value typed on the screen that will not do: refused, saying what it takes.
            for changes, says in (({"accent": "purple"}, 'accent takes "amber"'), ({"nope": 1}, "no setting called nope"),
                                  ({"stt_model": "x"}, "settings.toml only"),
                                  ({"button_press": "none"}, "The button would be stuck")):
                refused = await screen.op("settings.set", changes=changes)
                assert not refused["ok"] and says in refused["error"], changes

            # One back to its default: its line is commented out again.
            done = await screen.op("settings.reset", keys=["dim_after_s"])
            assert done["ok"] and done["settings"]["dim_after_s"] == 120
            assert config.read_settings_file(path)[0] == {"colours": "ember"}
            for keys, says in ((["stt_model"], "settings.toml only"), (["nope"], "no setting"), ([], "keys")):
                refused = await screen.op("settings.reset", keys=keys)
                assert not refused["ok"] and says in refused["error"], keys

            # Everything back, but the calibration.
            await screen.op("settings.set", changes={"theme": "light", "touch_calibration": [1, 0, 0, 0, 1, 0]})
            done = await screen.op("settings.reset", all=True)
            assert done["ok"] and done["settings"]["theme"] == "dark"
            assert config.read_settings_file(path)[0] == {"touch_calibration": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]}

    run(go())
