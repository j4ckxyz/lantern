"""Looks as files (themes/NAME.toml, chosen by colours), Hermes's colours over them, the small
display's accent, and typefaces as files (docs/configuration.md)."""

from __future__ import annotations

import gzip
import shutil

from conftest import until

from lantern import cli, config, theme
from lantern.display import fonts
from lantern.display.model import Model
from lantern.display.painter import THEMES, Painter, accent_colour
from lantern.display.canvas import RGB24

HARBOUR = '''# A look for the desk
preset = "ocean"
accent = "#5cc8ff"
background = "#05070d"

[aura]
idle = "#0b3550"
'''


def test_a_look_is_one_of_the_desks_own_or_a_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_CONFIG", str(tmp_path))
    assert theme.load_look("lantern") == ({}, "")
    ember, problem = theme.load_look("ember")
    assert not problem and ember["accent"] == "#ff8a3d" and ember["preset"] == "ember"

    looks = tmp_path / "themes"
    looks.mkdir()
    (looks / "harbour.toml").write_text(HARBOUR)
    look, problem = theme.load_look("harbour")
    assert not problem and look["accent"] == "#5cc8ff" and look["background"] == "#05070d"
    assert look["aura"]["idle"] == "#0b3550" and look["aura"]["working"] == "#2aa0f0"  # the rest from ocean
    assert look["on_accent"] == "#05050a"
    assert theme.look_names() == ["lantern", "ember", "forest", "ocean", "rose", "mono", "harbour"]

    (looks / "ember.toml").write_text('accent = "#ffd166"\n')  # a file wins over the desk's own
    assert theme.load_look("ember")[0]["accent"] == "#ffd166"

    # Checked exactly as Hermes's colours are: what would not read is refused, with the reason.
    for text, says in [('accent = "#202020"\n', "too dark to read"), ('background = "#444444"\n', "near black"),
                       ('accent = "blue"\n', "a colour like"), ('font = "Inter"\n', "not font"),
                       ('accent = \n', "not TOML")]:
        (looks / "bad.toml").write_text(text)
        look, problem = theme.load_look("bad")
        assert look == {} and says in problem and "bad.toml" in problem, (text, problem)
    look, problem = theme.load_look("nowhere")
    assert look == {} and "no look called nowhere" in problem
    assert "not a look's name" in theme.load_look("../etc/passwd")[1]


def test_the_settings_for_looks_colours_and_fonts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_CONFIG", str(tmp_path))
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    assert config.parse_setting("accent", "#3FB6FF") == "#3fb6ff"
    assert config.parse_setting("accent", "green") == "green"
    for text, says in [("#101010", "too dark to read"), ("purple", '"#3fb6ff"'), ("#fff", '"#3fb6ff"')]:
        try:
            config.parse_setting("accent", text)
        except ValueError as exc:
            assert says in str(exc), (text, exc)
        else:
            raise AssertionError(text)
    assert config.parse_setting("font", "  Atkinson   Hyperlegible ") == "Atkinson Hyperlegible"
    for key, text in [("font", 'x"; color: red'), ("font", "a{b}"), ("colours", "Harbour"), ("colours", "../x"),
                      ("display_font", "../vga"), ("display_font", "/usr/share/consolefonts")]:
        try:
            config.parse_setting(key, text)
        except ValueError:
            continue
        raise AssertionError((key, text))

    # lantern config set refuses a look or a font folder that is not there, and check finds one that broke.
    assert cli.main(["config", "set", "colours=harbour"]) == 1
    assert "no look called harbour" in capsys.readouterr().err
    (tmp_path / "themes").mkdir()
    (tmp_path / "themes" / "harbour.toml").write_text(HARBOUR)
    assert cli.main(["config", "set", "colours=harbour"]) == 0
    assert config.read_settings_file(config.settings_path())[0]["colours"] == "harbour"
    assert cli.main(["config", "set", "display_font=vga"]) == 1
    assert "no folder" in capsys.readouterr().err
    (tmp_path / "fonts" / "vga").mkdir(parents=True)
    assert cli.main(["config", "set", "display_font=vga"]) == 0
    assert config.apply_display_settings({}, tmp_path)["LANTERN_DISPLAY_FONT"] == str(tmp_path / "fonts" / "vga")
    capsys.readouterr()
    (tmp_path / "themes" / "harbour.toml").write_text('accent = "#111111"\n')
    assert cli.main(["config", "check"]) == 1
    assert "harbour.toml" in capsys.readouterr().out


def test_the_look_from_the_file_and_hermess_colours_over_it(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setattr("lantern.service.SETTINGS_POLL_S", 0.1)
    looks = config.themes_dir(short_tmp)
    looks.mkdir(parents=True)
    (looks / "harbour.toml").write_text(HARBOUR)
    config.write_settings({"colours": "harbour"}, short_tmp)

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            hello = await screen.wait("hello")
            assert hello["theme"]["from"] == "settings" and hello["theme"]["accent"] == "#5cc8ff"

            # Hermes chooses colours: they go over the look, and a reset puts the look back.
            seen = len(screen.events)
            service.desk.set_theme(theme.clean_theme({"preset": "ember"}))
            event = await screen.wait("theme", after=seen)
            assert event["theme"]["from"] == "hermes" and event["theme"]["accent"] == "#ff8a3d"
            seen = len(screen.events)
            await screen.op("theme.reset")
            assert (await screen.wait("theme", after=seen))["theme"]["accent"] == "#5cc8ff"

            # Hermes again, then the person edits the look: the last to choose wins.
            seen = len(screen.events)
            service.desk.set_theme(theme.clean_theme({"preset": "rose"}))
            await screen.wait("theme", after=seen, where=lambda e: e["theme"].get("from") == "hermes")
            seen = len(screen.events)
            (looks / "harbour.toml").write_text(HARBOUR.replace("#5cc8ff", "#7ad7ff"))
            event = await screen.wait("theme", after=seen)
            assert event["theme"] == {**event["theme"], "from": "settings", "accent": "#7ad7ff"}
            assert theme.load(short_tmp) == {}  # Hermes's colours are gone, not just hidden

            # Another look in settings.toml; then one that can't be used, which says so.
            seen = len(screen.events)
            config.write_settings({"colours": "forest"}, short_tmp)
            assert (await screen.wait("theme", after=seen))["theme"]["accent"] == "#4fd18b"
            seen = len(screen.events)
            (looks / "broken.toml").write_text('accent = "#000000"\n')
            config.write_settings({"colours": "broken"}, short_tmp)
            assert (await screen.wait("theme", after=seen))["theme"] == {}
            notice = await screen.wait("notice", after=seen)
            assert "broken can't be used" in notice["text"]
            config.write_settings({"colours": None}, short_tmp)
            await until(lambda: service.desk.look == {}, what="the desk's own look")
    run(main())


def test_the_small_display_takes_the_looks_accent():
    model = Model()
    model.apply({"type": "hello", "state": "ready", "view": {"profile": "default", "messages": []},
                 "settings": {"theme": "dark", "accent": "green"}, "theme": {}})
    painter = Painter(320, 240, RGB24, "", "")
    painter.paint(model, now=1.0, wall=1.0)
    assert painter.t.accent == (112, 208, 136)  # the accent setting, with no look
    model.apply({"type": "theme", "theme": {"from": "settings", "accent": "#5cc8ff"}})
    painter.paint(model, now=2.0, wall=2.0)
    assert painter.t.accent == (0x5c, 0xc8, 0xff)
    model.apply({"type": "theme", "theme": {}})
    model.apply({"type": "settings", "settings": {"accent": "#ff6f9c"}})
    painter.paint(model, now=3.0, wall=3.0)
    assert painter.t.accent == (0xff, 0x6f, 0x9c)

    # On the light theme a colour chosen for black is darkened until it reads.
    for code in ("#5cc8ff", "#ffd166", "#ffffff", "#4fd18b"):
        light = accent_colour("amber", code, light=True)
        assert theme.contrast(light, THEMES["light"].surface) >= 4.5, code
    assert accent_colour("blue", "", light=True) == (38, 84, 200)
    assert accent_colour("#nonsense", "", light=False) == (255, 176, 46)  # never fails to draw


def test_the_small_display_draws_with_fonts_from_a_folder(tmp_path):
    folder = tmp_path / "vga"
    folder.mkdir()
    # Fonts of the bundled sizes stand in for them (by their glyphs' size, whatever the name);
    # "bold" in the name makes a bold one; a size Lantern does not use, or a file that is not a
    # font, is passed over.
    shutil.copy(fonts.FONT_DIR / "Uni2-Terminus16.psf.gz", folder / "mine-8x16.psf.gz")
    (folder / "bigger-bold.psf").write_bytes(gzip.decompress((fonts.FONT_DIR / "Uni2-TerminusBold32x16.psf.gz").read_bytes()))
    (folder / "odd.psf").write_bytes(b"not a font")
    (folder / "notes.txt").write_text("hello")
    try:
        used = fonts.use_folder(folder)
        assert used == ["bigger-bold.psf (16x32, bold)", "mine-8x16.psf.gz (8x16)"]
        assert fonts.bundled(1).name == "mine-8x16.psf.gz"
        assert fonts.bundled(1, bold=True).name == "mine-8x16.psf.gz"  # its regular, before Terminus
        assert fonts.bundled(4, bold=True).name == "bigger-bold.psf"
        assert fonts.bundled(4).name == "Uni2-Terminus32x16.psf.gz"  # no regular of that size: Terminus
        assert fonts.bundled(2).name == "Uni2-Terminus20x10.psf.gz"
    finally:
        fonts.use_folder(None)
    assert fonts.bundled(1).name == "Uni2-Terminus16.psf.gz"


# -- widgets of their own colour ---------------------------------------------------------------------

def test_a_widgets_own_colours_are_checked():
    assert theme.clean_widget_style({"accent": "#FF5C5C", "background": "#2a0a0a"}) == {
        "accent": "#ff5c5c", "background": "#2a0a0a"}
    assert theme.clean_widget_style(None) == {}
    for raw, says in [({"background": "#ff0000"}, "must stay dark"), ({"accent": "#401010"}, "too dark to read"),
                      ({"accent": "#ff5c5c", "background": "#4a4a00"}, "too dark to read on its background"),
                      ({"colour": "#ff5c5c"}, "takes accent and background"), ("red", "must be an object")]:
        try:
            theme.clean_widget_style(raw)
        except theme.ThemeError as exc:
            assert says in str(exc), (raw, exc)
        else:
            raise AssertionError(raw)
    look = theme.clean_theme({"widgets": {"weather": {"accent": "#ff5c5c"}, "mail": {"background": "#0a1a2a"}}})
    assert look["widgets"] == {"weather": {"accent": "#ff5c5c"}, "mail": {"background": "#0a1a2a"}}
    for bad in ({"Weather!": {}}, ["weather"], {f"w{n}": {"accent": "#ffffff"} for n in range(17)}):
        try:
            theme.clean_theme({"widgets": bad})
        except theme.ThemeError:
            continue
        raise AssertionError(bad)


def test_widget_colours_from_the_look_and_from_hermes(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setattr("lantern.service.SETTINGS_POLL_S", 0.1)
    looks = config.themes_dir(short_tmp)
    looks.mkdir(parents=True)
    (looks / "red.toml").write_text('[widgets.weather]\naccent = "#ff5c5c"\nbackground = "#2a0a0a"\n'
                                    '[widgets.london]\naccent = "#ffd166"\n')
    config.write_settings({"colours": "red"}, short_tmp)

    def shown(event, wid):
        return next(w for w in event["widgets"] if w["id"] == wid).get("style")

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("hello")
            desk = service.desk
            seen = len(screen.events)
            desk._call("set_widgets", {"widgets": [
                {"id": "london", "type": "clock", "zone": "Europe/London"},
                {"id": "home", "type": "weather", "latitude": 51.5, "longitude": -0.1},
                {"id": "note", "type": "text", "data": {"text": "hi"}, "style": {"accent": "#7ad7ff"}}]})
            event = await screen.wait("widgets", after=seen)
            assert shown(event, "home") == {"accent": "#ff5c5c", "background": "#2a0a0a"}  # by its type
            assert shown(event, "london") == {"accent": "#ffd166"}  # by its id
            assert shown(event, "note") == {"accent": "#7ad7ff"}  # its own, from Hermes

            # Hermes's own colours for a widget go over the look's.
            seen = len(screen.events)
            desk._call("put_widget", {"widget": {"id": "home", "type": "weather", "latitude": 51.5,
                                                 "longitude": -0.1, "style": {"accent": "#7ad7ff"}}})
            event = await screen.wait("widgets", after=seen)
            assert shown(event, "home") == {"accent": "#7ad7ff", "background": "#2a0a0a"}

            # Reset colours takes Hermes's away, widgets' too; the look's stay.
            seen = len(screen.events)
            await screen.op("theme.reset")
            event = await screen.wait("widgets", after=seen)
            assert shown(event, "home") == {"accent": "#ff5c5c", "background": "#2a0a0a"}
            assert shown(event, "note") is None

            # Editing the look goes over what Hermes chose since.
            desk._call("put_widget", {"widget": {"id": "note", "type": "text", "data": {"text": "hi"},
                                                 "style": {"accent": "#7ad7ff"}}})
            seen = len(screen.events)
            (looks / "red.toml").write_text('[widgets.text]\naccent = "#ff8a3d"\n')
            await until(lambda: any(e.get("type") == "widgets" and shown(e, "note") == {"accent": "#ff8a3d"}
                                    for e in screen.events[seen:]), what="the look's colours again")
            assert shown(screen.last("widgets"), "home") is None
    run(main())
