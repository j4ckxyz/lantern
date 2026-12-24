"""The small display: fonts, text, drawing, the framebuffer, and following the service end to end."""

from __future__ import annotations

import asyncio
import contextlib
import struct
import time
import zlib
from array import array

import pytest

from conftest import until
from lantern import config
from lantern.display import canvas, demo, fonts, text
from lantern.display.app import Display, screen_url
from lantern.display.model import Model, quiet_hours
from lantern.display.outputs import Framebuffer, Memory, PngFile, framebuffers, pick
from lantern.display import painter as painter_mod
from lantern.display.painter import THEMES, Layout, Painter

FONT = fonts.bundled(1)  # 8x16


def has(ch: str) -> bool:
    return ch in FONT


# -- fonts ---------------------------------------------------------------------------------------

def test_the_bundled_fonts_load_in_both_psf_versions():
    for step, (width, height, _, bold) in enumerate(fonts.LADDER):
        for heavy in (False, True):
            font = fonts.bundled(step, bold=heavy)
            assert (font.width, font.height) == (width, height)
            assert any(font.rows("A")) and not any(font.rows(" "))
            for ch in "£€“”…•°│":  # what replies are full of
                assert ch in font, (step, ch)
    assert fonts.bundled(1).rows("中") == fonts.bundled(1).rows("?")  # missing: a question mark


# -- text ----------------------------------------------------------------------------------------

def test_characters_the_font_lacks_are_swapped_or_dropped():
    assert text.clean("Done ✓ \U0001F389 café ★ 中​", has) == "Done √  café * ?"
    assert text.clean("é", lambda ch: ch in "e?") == "e"  # an accent the font lacks is dropped


def test_markdown_becomes_lines_that_fit():
    md = ("# Plan\n\nSome **bold** words and a [link](https://www.example.com/a/b).\n\n"
          "- first item that is long enough to wrap\n- second\n\n"
          "```\nprint('a line that is far too long for it')\n```\n\n| A | B |\n|---|---|\n| 1 | 2 |")
    lines = text.markdown(md, 20, has)
    assert all(len(line.text) <= 20 for line in lines)
    assert lines[0].runs == [("Plan", "head")] and lines[1].kind == "gap"
    assert ("bold", "bold") in lines[2].runs and ("link", "link") in lines[3].runs
    shown = [line.text for line in lines]
    item = shown.index("• first item that is")
    assert shown[item + 1:item + 4] == ["  long enough to", "  wrap", "• second"]  # hanging, no gap
    code = [line.text for line in lines if line.kind == "code"]
    assert "".join(code) == "print('a line that is far too long for it')"
    assert shown[-2:] == ["A │ B", "1 │ 2"]


def test_links_and_long_words():
    assert text.short_url("https://www.example.com/") == "example.com"
    assert text.short_url("https://example.com/a/very/long/path?with=query") == "example.com/…"
    lines = text.wrap([(ch, "") for ch in "abcdefghijklmnop"], 6)
    assert [line.text for line in lines] == ["abcdef", "ghijkl", "mnop"]
    cut = text.plain("one two three four five six seven", 10, has, most=2)
    assert [line.text for line in cut] == ["one two", "three fou…"]


# -- drawing -------------------------------------------------------------------------------------

def test_text_is_drawn_pixel_for_pixel_in_rgb565():
    assert canvas.RGB565.pack((255, 0, 0)) == b"\x00\xf8"
    c = canvas.Canvas(40, 20, canvas.RGB565)
    c.clear((0, 0, 0))
    c.text(8, 2, "H", FONT, (255, 255, 255), (0, 0, 0))
    rows = FONT.rows("H")
    for y in range(16):
        for x in range(8):
            lit = rows[y] >> (7 - x) & 1
            assert c.pixel(8 + x, 2 + y) == ((255, 255, 255) if lit else (0, 0, 0))
    assert c.pixel(0, 0) == (0, 0, 0)


def test_rounded_corners_are_smooth_and_the_middle_solid():
    c = canvas.Canvas(40, 30, canvas.RGB24)
    c.clear((0, 0, 0))
    c.round_rect(5, 5, 30, 20, 6, (200, 200, 200), (0, 0, 0))
    assert c.pixel(5, 5) == (0, 0, 0)  # the very corner is cut away
    assert c.pixel(20, 15) == (200, 200, 200) and c.pixel(5, 15) == (200, 200, 200)
    edge = c.pixel(6, 7)  # where the curve crosses a pixel, it is blended into what is under it
    assert edge not in ((0, 0, 0), (200, 200, 200)) and edge[0] == edge[1] == edge[2]
    assert [c.pixel(x, 5) for x in range(40)] == [c.pixel(x, 24) for x in range(40)]  # top and bottom alike
    assert [c.pixel(x, 5) for x in range(5, 35)] == [c.pixel(39 - x, 5) for x in range(5, 35)]  # left and right
    d = canvas.Canvas(12, 12, canvas.RGB24)
    d.clear((0, 0, 0))
    d.disc(0, 0, 12, (255, 255, 255), (0, 0, 0))
    assert d.pixel(6, 6) == (255, 255, 255) and d.pixel(0, 0) == (0, 0, 0) and d.pixel(6, 0) != (0, 0, 0)


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_turning_moves_every_pixel_where_it_belongs(rotate):
    w, h = 3, 2
    data = array("H", range(w * h)).tobytes()  # each pixel holds its own index: y * w + x
    out = array("H")
    out.frombytes(canvas.turn(data, w, h, 2, rotate))
    nw = h if rotate in (90, 270) else w
    for i, value in enumerate(out):
        x, y = i % nw, i // nw
        old = {90: (y, h - 1 - x), 180: (w - 1 - x, h - 1 - y), 270: (w - 1 - y, x)}[rotate]
        assert value == old[1] * w + old[0]


def test_the_framebuffer_gets_only_the_rows_that_changed(tmp_path):
    path = tmp_path / "fb"
    path.write_bytes(bytes(320 * 240 * 2))
    fb = Framebuffer(str(path), (320, 240), canvas.RGB565)
    c = canvas.Canvas(320, 240, canvas.RGB565)
    c.clear((0, 0, 0))
    assert fb.show(c.frame()) == 240
    c.rect(0, 100, 320, 3, (255, 255, 255))
    assert fb.show(c.frame()) == 3
    assert fb.show(c.frame()) == 0
    assert path.read_bytes() == c.frame()
    fb.close()


def test_png_previews_are_real_pngs(tmp_path):
    out = PngFile(str(tmp_path / "screen.png"), 32, 24)
    c = canvas.Canvas(32, 24, out.fmt)
    c.clear((10, 20, 30))
    out.show(c.frame())
    data = (tmp_path / "screen.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (32, 24)
    idat = data.index(b"IDAT")
    size = struct.unpack(">I", data[idat - 4:idat])[0]
    raw = zlib.decompress(data[idat + 4:idat + 4 + size])
    assert len(raw) == 24 * (1 + 32 * 3) and raw[1:4] == bytes((10, 20, 30))


def test_the_panel_is_chosen_over_the_pis_own_outputs(tmp_path):
    def fb(n, name, size="320,240", bits="16"):
        d = tmp_path / f"fb{n}"
        d.mkdir()
        (d / "name").write_text(name + "\n")
        (d / "virtual_size").write_text(size + "\n")
        (d / "bits_per_pixel").write_text(bits + "\n")

    assert pick(framebuffers(str(tmp_path))) is None
    fb(0, "vc4drmfb", "1024,768", "32")
    assert pick(framebuffers(str(tmp_path))) == "/dev/fb0"
    fb(1, "fb_ili9341")
    found = framebuffers(str(tmp_path))
    assert found[1] == {"path": "/dev/fb1", "name": "fb_ili9341", "width": 320, "height": 240, "bits": 16}
    assert pick(found) == "/dev/fb1"


def test_early_in_boot_the_display_waits_for_the_panel_rather_than_settle_for_hdmi(monkeypatch):
    from argparse import Namespace

    from lantern.display import app

    hdmi = {"path": "/dev/fb0", "name": "vc4drmfb", "width": 1024, "height": 768, "bits": 32}
    panel = {"path": "/dev/fb1", "name": "fb_ili9341", "width": 320, "height": 240, "bits": 16}
    boots = [[hdmi], [hdmi], [hdmi, panel]]
    slept = []
    monkeypatch.delenv("LANTERN_DISPLAY_FB", raising=False)
    monkeypatch.setattr(app, "framebuffers", lambda: boots.pop(0) if len(boots) > 1 else boots[0])
    monkeypatch.setattr(app, "_uptime", lambda: 8.0)
    monkeypatch.setattr(app.time, "sleep", slept.append)
    args = Namespace(fb=None)
    assert app._choose(args, forever=False) == "/dev/fb1" and len(slept) == 2

    # Long after boot, with no panel, HDMI will do; with nothing at all, the service waits.
    monkeypatch.setattr(app, "_uptime", lambda: 600.0)
    monkeypatch.setattr(app, "framebuffers", lambda: [hdmi])
    assert app._choose(args, forever=False) == "/dev/fb0"
    monkeypatch.setattr(app, "framebuffers", lambda: [])
    assert app._choose(args, forever=False) is None

    # Named by its driver, so a swap of fb numbers between boots does not matter.
    monkeypatch.setattr(app, "framebuffers", lambda: [{**panel, "path": "/dev/fb0"}, {**hdmi, "path": "/dev/fb1"}])
    monkeypatch.setenv("LANTERN_DISPLAY_FB", "fb_ili9341")
    assert app._choose(args, forever=True) == "/dev/fb0"


# -- the screens ---------------------------------------------------------------------------------

def paint(scene: str, width: int = 320, height: int = 240, theme: str = "", now_offset: float = 0, **settings):
    model, now, wall = demo.scene(scene)
    model.settings.update(settings)
    painter = Painter(width, height, canvas.RGB565, theme)
    painter.paint(model, now + now_offset, wall + now_offset)
    return painter, model


@pytest.mark.parametrize("size", [(320, 240), (240, 320), (480, 320), (800, 480), (128, 64)])
def test_every_scene_draws_at_every_size_and_theme(size):
    for name in demo.NAMES:
        for theme in THEMES:
            for text_size in ("compact", "comfortable", "large"):
                painter = Painter(*size, canvas.RGB565, theme, text_size)
                demo.draw(name, painter)
                assert painter.shown, (name, size, theme, text_size)
                assert not painter.overflow, (name, size, theme, text_size, painter.overflow)  # nothing cut off


def test_the_layout_suits_the_28_inch_panel():
    lay = Layout(320, 240)
    # 10x20 text, 30 columns; a full page of a reply is nine lines between the bar and the dock.
    assert (lay.font.width, lay.font.height, lay.cols, lay.rows) == (10, 20, 30, 9)
    assert (lay.small.width, lay.small.height) == (8, 16)
    assert (lay.top, lay.dock, lay.body_top, lay.body_bottom) == (20, 22, 22, 216)
    assert lay.user is lay.small  # your own message, a step smaller than the reply
    compact = Layout(320, 240, "compact")
    assert (compact.font.width, compact.cols, compact.rows) == (8, 38, 11)
    assert (compact.small.width, compact.small.height) == (8, 16)  # never smaller chrome than 8x16 here
    portrait = Layout(240, 320)
    assert (portrait.font.width, portrait.cols, portrait.rows) == (8, 28, 16)


def test_a_long_reply_turns_its_own_pages():
    model, now, wall = demo.scene("long")
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    first = list(painter.shown)
    assert painter._pages > 2 and first[0].startswith("How do I keep")
    wait = painter.paint(model, now + 1, wall + 1)
    assert painter._page == 0 and 1 < wait <= 45
    painter.paint(model, now + 1 + wait, wall + 1 + wait)
    assert painter._page == 1 and painter.shown != first
    at = now + 1 + wait
    while painter._page < painter._pages - 1:
        at += painter.paint(model, at, wall)
        assert painter.mode == "chat"  # turning pages keeps the screen awake
    last = painter._page
    for _ in range(12):  # a few frames of the last page sliding in, then it stays until the clock
        at += painter.paint(model, at, wall)
        if painter.mode != "chat":
            break
    assert painter._page == last and painter.mode == "rest"  # the last page stays, then the clock


def test_a_reply_being_written_shows_its_newest_lines():
    painter, _ = paint("working")
    assert painter.shown[-1] == "• 18:12"


def test_a_heading_never_ends_a_page_even_with_space_after_it():
    from lantern.display.painter import _paginate

    lay = Layout(320, 240)
    md = ("A paragraph that runs over a few lines so the page fills up nicely before the heading. " * 2
          + "\n\n## The heading\n\n" + "Its text, which runs on for a while after it. " * 4)
    lines = text.markdown(md, lay.cols, lay.has)
    for room in range(lay.font.height * 6, lay.font.height * 12, 5):
        for page in _paginate(lines, room, lay):
            words = [line for line in page if line.kind not in ("gap", "rule")]
            assert words and words[-1].text != "The heading", room


def test_while_hermes_thinks_a_bubble_of_dots_waits_for_the_reply():
    painter, model = paint("thinking")
    assert painter.shown[-1] == "..." and painter.status == "Thinking" and painter.hint == "Thinking"
    later = Painter(320, 240, canvas.RGB565)
    model, now, wall = demo.scene("thinking")
    model.turn["text"] = "There are"
    later.paint(model, now, wall)
    assert later.shown[-1] == "There are" and later.status == "Writing"


def test_until_touch_is_calibrated_the_screen_says_how():
    painter, model = paint("uncalibrated")
    assert painter.shown[:3] == ["Touch isn't calibrated yet.", "Over SSH, run:", "lantern display --calibrate"]
    assert "Talk to Hermes" in painter.shown  # and still what to do first
    model, now, wall = demo.scene("reply")
    model.settings["touch_calibration"] = None
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)  # with a conversation too, until it is done
    assert painter.shown[:3] == ["Touch isn't calibrated yet.", "Over SSH, run:", "lantern display --calibrate"]


def test_motion_lasts_a_moment_and_then_nothing_is_drawn():
    from lantern.display.painter import FRAME_S, MOTION_S

    model, now, wall = demo.scene("long")
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    still = painter.paint(model, now + 1, wall)
    assert still > 1  # nothing moving: no frames until the page turns by itself
    assert painter.turn_page(1, now + 1)
    assert painter.paint(model, now + 1, wall) == pytest.approx(FRAME_S)  # sliding in
    sliding = bytes(painter.canvas.buf)
    assert painter.paint(model, now + 1 + MOTION_S, wall) > 1  # settled
    assert bytes(painter.canvas.buf) != sliding
    # A new exchange rises into place, then stays.
    painter.paint(model, now + 10, wall)
    model.messages.append({"id": "u9", "role": "user", "text": "And after that?", "media": []})
    assert painter.paint(model, now + 11, wall) == pytest.approx(FRAME_S)
    assert painter.paint(model, now + 11 + MOTION_S, wall) > 1


def test_the_dock_says_what_hermes_is_doing_and_for_how_long():
    painter, model = paint("working")
    assert painter.hint == "Searching the web: trains to Leeds" and painter.status == "Working"
    model.turn["started"] = demo.WALL - 12
    wait = painter.paint(model, demo.NOW, demo.WALL)
    assert wait == pytest.approx(0.2)  # the dots move
    painter, model = paint("offline")
    assert painter.status == "Offline" and painter.hint == "Trying again in 8 s"


def test_resting_then_off_then_woken():
    painter, model = paint("reply")
    assert painter.mode == "chat"
    model.activity_at = demo.NOW - 130
    painter.paint(model, demo.NOW, demo.WALL)
    assert painter.mode == "rest" and painter.shown == ["09:41", "Tuesday 15 December"]
    model.activity_at = demo.NOW - 700
    painter.paint(model, demo.NOW, demo.WALL)
    assert painter.mode == "off"
    assert painter.canvas.buf == bytearray(len(painter.canvas.buf))  # black
    model.apply({"type": "turn.start", "turn": {"id": "t", "text": "", "status": "", "tools": []}})
    painter.paint(model, model.activity_at, demo.WALL)
    assert painter.mode == "chat"


def test_the_lock_screen_shows_hermes_widgets():
    painter, model = paint("lock")
    assert painter.mode == "rest"
    for words in ("09:41", "Tuesday 15 December", "Tokyo", "7°C", "Light rain", "4 unread ↑", "6,200 of 10,000",
                  "Ada · Tea on Friday?", "Council · Bin day moved"):
        assert words in painter.shown, words
    # A widget arriving changes the lock screen but does not wake the desk.
    before = model.activity_at
    assert model.apply({"type": "widgets", "widgets": [{"id": "n", "type": "text", "size": "wide",
                                                         "data": {"text": "Bins out tonight"}}]})
    assert model.activity_at == before
    painter.paint(model, demo.NOW, demo.WALL)
    assert painter.mode == "rest" and "Bins out tonight" in painter.shown
    # Without any, the large clock as before.
    model.apply({"type": "widgets", "widgets": []})
    painter.paint(model, demo.NOW, demo.WALL)
    assert painter.shown == ["09:41", "Tuesday 15 December"]


def test_an_image_widget_draws_its_pixels_and_caption():
    model, now, wall = demo.scene("lock")
    model.widgets = [{"id": "art", "type": "image", "title": "Spotify", "size": "wide",
                      "data": {"cols": 4, "rows": 4, "colours": ["#ef4444", "#111111", "#ffffff"],
                               "cells": "0011221100112211", "caption": "Queen – Some Day One Day"}}]
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    assert painter.mode == "rest" and not painter.overflow and "Queen – Some Day One Day" in painter.shown
    for size, theme in (((240, 320), "light"), ((128, 64), "")):
        painter = Painter(*size, canvas.RGB565, theme)
        painter.paint(model, now, wall)
        assert painter.mode == "rest" and not painter.overflow, (size, theme, painter.overflow)
    # The bitmap is checked twice: the service's grid, then the screen's own reading of it.
    lay = Layout(320, 240)
    assert painter_mod.widget_image({"cols": 1, "rows": 1, "colours": ["#nope"], "cells": "0"}, 200, lay) is None
    image = painter_mod.widget_image({"cols": 2, "rows": 2, "colours": ["#ff0000", "#00ff00"], "cells": "0101"}, 200, lay)
    assert image is not None and image["scale"] == 3 and image["colours"] == [(255, 0, 0), (0, 255, 0)]


def test_a_system_widget_shows_cpu_memory_and_disk():
    model, now, wall = demo.scene("lock")
    model.widgets = [{"id": "pi", "type": "system", "title": "Pi", "size": "wide",
                      "data": {"cpu": 12, "memory": 54, "storage": 41, "memory_used_mb": 1024,
                               "memory_total_mb": 1946, "storage_used_gb": 12.4, "storage_total_gb": 28.9}}]
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    assert painter.mode == "rest" and not painter.overflow
    assert any("CPU 12% · RAM 54% · Disk 41%" in text for text in painter.shown), painter.shown
    # No data yet: it says what it is doing, and never breaks the card.
    model.widgets[0]["data"] = {}
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    assert painter.mode == "rest" and not painter.overflow and "Reading this machine" in painter.shown


def test_widgets_that_do_not_fit_take_turns():
    model, now, wall = demo.scene("lock")
    painter = Painter(320, 240, canvas.RGB565, "", "large")
    seen, waits = set(), []
    for step in range(4):
        waits.append(painter.paint(model, now, wall + step * painter_mod.WIDGET_PAGE_S))
        assert painter.mode == "rest" and not painter.overflow
        seen.update(painter.shown)
    assert {"Tokyo", "St Albans", "Inbox", "Steps", "Email"} <= seen
    assert all(w <= painter_mod.WIDGET_PAGE_S + 0.1 for w in waits)  # the next few are due


def test_the_screen_rests_at_the_sooner_of_lock_after_and_dim_after():
    assert painter_mod.rest_after({"lock_after_s": 60, "dim_after_s": 120}) == 60
    assert painter_mod.rest_after({"lock_after_s": 0, "dim_after_s": 120}) == 120
    assert painter_mod.rest_after({"lock_after_s": 0, "dim_after_s": 0}) == 0
    painter, model = paint("reply", lock_after_s=60)
    model.activity_at = demo.NOW - 61
    painter.paint(model, demo.NOW, demo.WALL)
    assert painter.mode == "rest"
    # Just after the machine starts the monotonic clock is small; no page has turned, so it rests
    # all the same (a fresh CI runner showed this).
    painter, model = paint("reply")
    model.activity_at = -100.0
    painter.paint(model, 100.0, demo.WALL)
    assert painter.mode == "rest"


def test_widget_values_read_as_a_person_writes_them():
    assert painter_mod._number(1234) == "1,234" and painter_mod._number(12.50) == "12.5"
    assert painter_mod._number(3.0) == "3" and painter_mod._number("n/a") == "n/a"
    assert painter_mod._time_in("Not/A_Zone", demo.WALL) == ("--:--", "")
    when, note = painter_mod._time_in("UTC", demo.WALL)
    assert len(when) == 5 and (note == "Same time" or note.endswith(" h"))


def test_the_display_shows_a_widget_hermes_sets_and_says_when_it_is_locked(run, short_tmp, desk_ctx, monkeypatch):
    # The real clock: between 23:00 and 07:00 the default quiet hours would switch the screen off
    # instead of resting, so they are kept out of this test.
    monkeypatch.setattr("lantern.display.model.quiet_hours", lambda *a: False)
    monkeypatch.setattr("lantern.display.painter.quiet_hours", lambda *a: False)

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            url_file = short_tmp / "start-url"
            url_file.write_text(service.bridge.start_url + "\n")
            display = Display(Memory(320, 240, canvas.RGB565), url_file=str(url_file))
            task = asyncio.ensure_future(display.run())
            try:
                await until(lambda: display.model.service and display.model.state == "ready", what="the display")
                await until(lambda: service.desk.screen == "chat", what="the chat")
                result, error = await service.desk.call("put_widget", {"widget": {
                    "id": "bins", "type": "text", "title": "Reminder", "data": {"text": "Bins out tonight"}}})
                assert not error
                await until(lambda: display.model.widgets, what="the widget on the display")

                def resting():
                    # Two minutes and more without use, whatever arrives meanwhile: on a slow machine
                    # an event that counts as use can land after the widget.
                    display.model.activity_at = min(display.model.activity_at, time.monotonic() - 200)
                    display.wake.set()
                    return display.painter.mode == "rest"
                try:
                    await until(resting, what="the lock screen")
                except AssertionError:
                    m, p, now = display.model, display.painter, time.monotonic()
                    timing = {k: m.settings.get(k) for k in ("lock_after_s", "dim_after_s", "off_after_s")}
                    raise AssertionError(
                        f"no lock screen: mode {p.mode}, state {m.state}, turn {m.turn}, prompt {m.prompt}, "
                        f"pairing {m.pairing}, voice {m.voice}, rests after {painter_mod.rest_after(m.settings)} s, "
                        f"idle {p._idle_for(m, now):.0f} s, a page turned {now - p._turned_at:.1f} s ago, "
                        f"{len(m.messages)} messages, {timing}")
                assert "Bins out tonight" in " ".join(display.painter.shown)  # a small card: two lines
                await until(lambda: service.desk.screen == "lock", what="the service told")
                status, _ = await service.desk.call("desk_status", {})
                assert status["screen"] == "lock"
                display.model.activity_at = time.monotonic()
                display.wake.set()
                await until(lambda: service.desk.screen == "chat", what="back to the chat")
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    run(main())


def test_quiet_hours_switch_the_screen_off_instead_of_resting():
    night = time.mktime((2026, 12, 15, 23, 30, 0, 0, 0, -1))
    assert quiet_hours({"quiet_start": "23:00", "quiet_end": "07:00"}, night)
    assert not quiet_hours({"quiet_start": "23:00", "quiet_end": "07:00"}, demo.WALL)
    assert quiet_hours({"quiet_start": "09:00", "quiet_end": "10:00"}, demo.WALL)
    model, now, _ = demo.scene("reply")
    model.activity_at = now - 130
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, night)
    assert painter.mode == "off"


def test_an_approval_shows_the_command_and_without_touch_says_to_answer_elsewhere():
    painter, model = paint("approval")
    assert "rm -rf ~/Downloads/old-builds" in painter.shown and "[Allow once]" in painter.shown
    painter, model = paint("elsewhere")
    assert "rm -rf ~/Downloads/old-builds" in painter.shown and not painter.buttons
    assert painter.status == "Asking" and painter.hint == "Answer this on another device"


# -- the model -----------------------------------------------------------------------------------

def test_the_model_follows_a_turn():
    model = Model()
    model.apply({"type": "hello", "state": "ready", "profiles": [{"name": "default", "display_name": "Ada's agent"}],
                 "view": {"profile": "default", "messages": []}, "settings": {"theme": "light"}})
    assert model.agent == "Ada's agent" and model.settings["theme"] == "light"
    model.apply({"type": "message", "message": {"id": "u1", "role": "user", "text": "hi"}})
    model.apply({"type": "turn.start", "turn": {"id": "t1", "text": "", "status": "", "tools": []}})
    model.apply({"type": "turn.delta", "text": "Hel"})
    model.apply({"type": "turn.delta", "text": "Hello"})  # cumulative: replaced, never appended
    assert model.turn["text"] == "Hello"
    model.apply({"type": "message", "message": {"id": "a1", "role": "assistant", "text": "Hello!"}})
    model.apply({"type": "turn.end", "outcome": "success"})
    user, replies = model.exchange()
    assert model.turn is None and user["text"] == "hi" and [r["text"] for r in replies] == ["Hello!"]
    assert not model.apply({"type": "speech.start", "id": "s"})
    model.apply({"type": "message", "message": {"id": "k1", "role": "assistant", "text": "42 tokens", "command": "/usage"}})
    user, replies = model.exchange()
    assert user is None and replies[0]["command"] == "/usage"


def test_the_screen_address_comes_from_the_start_url(tmp_path):
    path = tmp_path / "start-url"
    path.write_text("http://127.0.0.1:8765/?t=abc_DEF-1\n")
    assert screen_url(str(path)) == "ws://127.0.0.1:8765/ws?t=abc_DEF-1"
    path.write_text("http://127.0.0.1:8765/\n")
    assert screen_url(str(path)) is None
    assert screen_url(str(tmp_path / "missing")) is None


# -- with the service ----------------------------------------------------------------------------

def _everything(display: Display) -> str:
    return " ".join(display.painter.shown)


def test_the_display_follows_a_conversation_over_the_screens_websocket(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            url_file = short_tmp / "start-url"
            url_file.write_text(service.bridge.start_url + "\n")
            output = Memory(320, 240, canvas.RGB565)
            display = Display(output, url_file=str(url_file))
            task = asyncio.ensure_future(display.run())
            try:
                await until(lambda: display.model.service and display.model.state == "ready", what="the display")
                await screen.op("send", text="hello there friend")
                await until(lambda: "fake Hermes" in _everything(display), what="the reply on the display")
                assert "hello there friend" in _everything(display)
                assert display.model.turn is None and output.frames >= 2
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    run(main())


def test_the_display_needs_this_boots_token(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            url_file = short_tmp / "start-url"
            url_file.write_text(f"http://127.0.0.1:{service.bridge.bound_port}/?t=not-the-token\n")
            display = Display(Memory(320, 240), url_file=str(url_file))
            assert not await display.once(timeout=3)
            assert display.painter.shown == ["Starting Lantern"]
    run(main())


def test_the_display_can_use_the_unix_socket(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            display = Display(Memory(320, 240), socket_path=str(config.socket_path(short_tmp)))
            assert await display.once()
            assert display.model.state == "ready" and display.model.messages
            assert display.painter.mode == "chat"
    run(main())


def test_the_command_draws_a_sample_into_a_picture(tmp_path, capsys):
    from lantern.cli import main

    assert main(["display", "--demo", "code", "--png", str(tmp_path / "code.png"), "--size", "320x240"]) == 0
    assert (tmp_path / "code.png").read_bytes()[:4] == b"\x89PNG"
    assert "sudo ss -ltnp 'sport = :8080'" in capsys.readouterr().out
