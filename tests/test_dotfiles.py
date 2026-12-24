"""Your files over the desk's own (docs/configuration.md): the shipped looks as files, the
settings file's layout and its migrations, export and import, and what each side may change."""

from __future__ import annotations

import io
import re
import tarfile
from pathlib import Path

import pytest

from lantern import cli, config, mcp, theme
from lantern.deskhost import DeskHost
from lantern.widgets import WidgetError

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def desk_files(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_CONFIG", str(tmp_path / "etc"))
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path / "var"))
    (tmp_path / "etc").mkdir()
    (tmp_path / "var").mkdir()
    return tmp_path / "etc"


# -- the looks that ship, and yours over them -------------------------------------------------------

def test_the_shipped_looks_are_files_and_yours_go_over_them(desk_files, capsys):
    assert list(theme.PRESETS) == ["lantern", "ember", "forest", "ocean", "rose", "mono"]
    schema = next(t for t in mcp.TOOLS if t["name"] == "set_theme")["inputSchema"]
    assert schema["properties"]["preset"]["enum"] == list(theme.PRESETS)  # Hermes is offered the same
    for name in theme.PRESETS:
        look, problem = theme.load_look(name)
        assert not problem and theme.look_source(name) == "the desk's own"
    assert theme.load_look("ocean")[0]["accent"] == "#3fb6ff"

    (desk_files / "themes").mkdir()
    (desk_files / "themes" / "ocean.toml").write_text('schema = 1\naccent = "#7ad7ff"\n')
    (desk_files / "themes" / "harbour.toml").write_text('preset = "ocean"\n')
    (desk_files / "themes" / "next.toml").write_text('schema = 2\naccent = "#7ad7ff"\n')
    assert theme.load_look("ocean")[0]["accent"] == "#7ad7ff"
    assert theme.look_source("ocean") == "yours, over the desk's own" and theme.look_source("harbour") == "yours"
    assert "newer Lantern" in theme.load_look("next")[1]

    assert cli.main(["config", "looks"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"\* lantern +the desk's own", out) and re.search(r"ocean +yours, over the desk's own", out)
    assert re.search(r"next +yours  \(can't be used", out)
    assert cli.main(["config", "look", "forest"]) == 0
    assert capsys.readouterr().out == (theme.SHIPPED_DIR / "forest.toml").read_text()


# -- the settings file's layout -----------------------------------------------------------------------

def test_a_file_from_a_newer_lantern_is_read_as_far_as_it_can_be():
    text = 'schema = 9\nfuture_thing = 1\n[screen]\ntheme = "light"\n'
    values, problems = config.parse_settings(text)
    assert values == {"theme": "light"}
    assert problems == ["future_thing is from a newer Lantern (this file's layout is 9; this version reads 1), "
                        "so it is left as it is."]
    assert config.parse_settings('schema = "one"\n')[1][0].startswith("schema must be a whole number")
    assert config.template().count(f"\nschema = {config.SCHEMA}\n") == 1


def test_an_older_layout_is_moved_across_once_and_the_old_file_kept(desk_files, monkeypatch):
    def rename(raw):  # say layout 1 called it dim_s, and layout 2 dim_after_s
        if "dim_s" in raw:
            raw["dim_after_s"] = raw.pop("dim_s")
        return raw, ["dim_s is called dim_after_s now."]

    path = config.settings_path()
    old = '# Mine.\n\n[sleep]\n# the panel rests early\ndim_s = 300\n\n[screen]\ntheme = "light"\n'
    path.write_text(old)
    monkeypatch.setattr(config, "SCHEMA", 2)
    monkeypatch.setattr(config, "MIGRATIONS", {1: rename})
    assert config.read_settings_file(path)[0] == {"dim_after_s": 300, "theme": "light"}  # in memory already

    assert config.migrate_settings_file() == ["dim_s is called dim_after_s now."]
    new = path.read_text()
    assert path.with_name("settings.toml.schema-1").read_text() == old
    assert new.startswith("# Mine.\n\nschema = 2\n") and "# the panel rests early" in new
    assert "# dim_s = 300" in new and "dim_after_s = 300" in new
    assert config.read_settings_file(path) == ({"dim_after_s": 300, "theme": "light"}, [])
    assert config.migrate_settings_file() == []  # once
    assert path.read_text() == new


def test_a_secret_pasted_into_the_file_is_never_used_and_says_so():
    for value in ("sk-or-v1-0123456789abcdef", "ghp_abcdefghijklmnopqrstuvwxyz0123", "tskey-auth-abc123"):
        values, problems = config.parse_settings(f'[voice]\nstt_model = "{value}"\n')
        assert values == {} and "looks like a key or a token" in problems[0]


# -- export and import ----------------------------------------------------------------------------------

def test_export_and_import_carry_your_files_and_nothing_else(desk_files, tmp_path, capsys):
    config.write_settings({"theme": "light", "colours": "lantern"})
    (desk_files / "themes").mkdir()
    (desk_files / "themes" / "harbour.toml").write_text('accent = "#5cc8ff"\n')
    (desk_files / "fonts" / "vga").mkdir(parents=True)
    (desk_files / "fonts" / "vga" / "Uni2-VGA16.psf.gz").write_bytes(b"font")
    (desk_files / "fonts" / "notes.txt").write_text("not a font")
    (tmp_path / "var" / "credentials.json").write_text('{"secret": 1}')

    pack = tmp_path / "desk.tar.gz"
    assert cli.main(["config", "export", str(pack)]) == 0
    with tarfile.open(pack) as tar:
        assert sorted(tar.getnames()) == ["fonts/vga/Uni2-VGA16.psf.gz", "settings.toml", "themes/harbour.toml"]

    # Onto a fresh desk.
    other = tmp_path / "other"
    other.mkdir()
    import os
    os.environ["LANTERN_CONFIG"] = str(other)
    assert cli.main(["config", "import", str(pack)]) == 0
    assert config.read_settings_file(config.settings_path())[0]["theme"] == "light"
    assert (other / "themes" / "harbour.toml").read_text() == 'accent = "#5cc8ff"\n'
    assert (other / "fonts" / "vga" / "Uni2-VGA16.psf.gz").stat().st_mode & 0o777 == 0o644


def _pack(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, body in files.items():
            info = tarfile.TarInfo(name)
            if body is None:
                info.type, info.linkname = tarfile.SYMTYPE, "/var/lib/lantern/credentials.json"
                tar.addfile(info)
                continue
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


@pytest.mark.parametrize("files, says", [
    ({"../credentials.json": b"x"}, "is not something"),
    ({"/etc/passwd": b"x"}, "is not something"),
    ({"themes/link.toml": None}, "is not something"),
    ({"credentials.json": b"{}"}, "is not something"),
    ({"themes/x.toml": b'accent = "#101010"\n'}, "too dark"),
    ({"settings.toml": b'[voice]\nstt_model = "sk-or-v1-0123456789"\n'}, "key or a token"),
    ({"settings.toml": b"not = = toml"}, "not valid TOML"),
    ({"fonts/run.sh": b"#!/bin/sh"}, "is not something"),
])
def test_import_refuses_a_pack_with_anything_wrong_and_writes_nothing(desk_files, tmp_path, capsys, files, says):
    files = {"themes/fine.toml": b'accent = "#5cc8ff"\n', **files}
    pack = tmp_path / "bad.tar.gz"
    pack.write_bytes(_pack(files))
    assert cli.main(["config", "import", str(pack)]) == 1
    assert says in capsys.readouterr().err
    assert not (desk_files / "themes").exists()


# -- what each side may change -----------------------------------------------------------------------------

def test_hermess_widget_and_colour_tools_never_change_a_setting(tmp_path, monkeypatch):
    """Hermes reaches the desk only through its MCP tools. Its widget and colour tools never change a
    setting, whatever they are sent; settings change only through change_settings and
    restore_defaults, which the service checks against what is the owner's alone
    (test_desk_control.py). Nothing reads anything back but their own, and a picture of the screen
    when the person allows it in settings.toml (test_screenshot.py)."""
    monkeypatch.setenv("LANTERN_CONFIG", str(tmp_path))
    assert {t["name"] for t in mcp.TOOLS} == {"desk_status", "set_widgets", "put_widget", "update_widget_data",
                                              "remove_widget", "set_theme", "reset_theme", "show_notice",
                                              "look_at_screen", "lock_screen", "change_settings", "restore_defaults",
                                              "new_chat", "list_chats", "open_chat", "list_fonts", "install_font",
                                              "list_voices", "change_voice"}
    desk = DeskHost(tmp_path, lambda event: None, port=0)
    before = config.settings_path().read_text() if config.settings_path().exists() else None
    for name, args in [("set_theme", {"lock_after_s": 0}), ("set_theme", {"accent": "#3fb6ff", "colours": "x"}),
                       ("put_widget", {"widget": {"id": "w", "type": "nothing"}})]:
        with pytest.raises((theme.ThemeError, WidgetError)):
            desk._call(name, args)
    # A widget keeps only what a widget is: anything else Hermes adds is dropped.
    kept = desk._call("put_widget", {"widget": {"id": "w", "type": "text", "title": "t", "data": {"text": "hi"},
                                                "lock_after_s": 0, "script": "x"}})["widget"]
    assert "lock_after_s" not in kept and "script" not in kept
    status = desk._call("desk_status", {})
    assert set(status) == {"device", "screen", "someone_there", "last_used_seconds_ago", "widgets", "on_screen", "theme",
                           "limits"}
    after = config.settings_path().read_text() if config.settings_path().exists() else None
    assert before == after and not (tmp_path / "credentials.json").exists()


def test_the_installer_leaves_your_files_alone():
    """An update must never overwrite /etc/lantern: the installer only makes its folders, and turns
    display_rotate when it is told --rotate."""
    script = (REPO / "device" / "install.sh").read_text()
    # Every line that could write under /etc/lantern (or into "$toml", its settings.toml).
    writes = [line.strip() for line in script.splitlines() if not line.strip().startswith("#") and (
        (re.search(r">\s*/etc/lantern|(install|cp|mv|rm|tee|chmod|chown)\b[^#]*/etc/lantern", line)
         and "<dir>" not in line)
        or (re.search(r"sed -[A-Za-z]*i", line) and ("/etc/lantern" in line or '"$toml"' in line)))]
    assert sorted(writes) == sorted(["install -d -m 0755 -o lantern -g lantern /etc/lantern",
                                     "install -d -m 0755 -o lantern -g lantern /etc/lantern/themes /etc/lantern/fonts",
                                     'sed -Ei "s/^#? *display_rotate *=.*/display_rotate = $ROTATE/" "$toml"',
                                     '"ROTATE=$ROTATE" >/etc/lantern/display']), writes
    rotate = script[script.index("local toml=/etc/lantern/settings.toml"):]
    assert 'sed -Ei "s/^#? *display_rotate *=.*/display_rotate = $ROTATE/" "$toml"' in rotate.split("}")[0]
    assert '[ "$ROTATE_GIVEN" = 1 ] || return 0' in script[:script.index("local toml=/etc/lantern/settings.toml")]
    # The touch screen's way round is kept from last time unless --rotate says otherwise.
    assert "if [ -r /etc/lantern/display ]; then" in script[:script.index('case "$ROTATE" in')]
