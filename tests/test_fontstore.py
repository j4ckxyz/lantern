"""Typefaces Hermes may add: only from the trusted places in fontstore.py, checked by checksum,
written whole into a folder of their own, and shown by the small display as soon as it is chosen."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json

import pytest

from conftest import until
from lantern import config, fontstore
from lantern.display import canvas, fonts
from lantern.display.app import Display
from lantern.display.outputs import Memory
from lantern.errors import LanternError

TERMINUS_16 = (fonts.FONT_DIR / "Uni2-Terminus16.psf.gz").read_bytes()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def catalogue(monkeypatch):
    """A small display font fetched from the internet, its file a real PSF font."""
    monkeypatch.setitem(fontstore.SMALL_FONTS, "testfont", {
        "about": "A test", "files": [("https://raw.githubusercontent.com/x/y/z/T8x16.psf", _sha(TERMINUS_16), "T8x16.psf"),
                                     ("https://raw.githubusercontent.com/x/y/z/LICENSE", _sha(b"free"), "LICENSE.txt")]})
    served = {"https://raw.githubusercontent.com/x/y/z/T8x16.psf": TERMINUS_16,
              "https://raw.githubusercontent.com/x/y/z/LICENSE": b"free"}
    asked = []

    def fetch(url, max_bytes, accept="*/*"):
        asked.append(url)
        if url not in served:
            raise LanternError("The page answered 404.")
        return served[url]
    return served, fetch, asked


def test_a_small_display_font_is_checked_and_written_whole(tmp_path, catalogue):
    served, fetch, _ = catalogue
    folder = fontstore.install_small("testfont", tmp_path, fetch)
    assert folder == config.fonts_dir(tmp_path) / "testfont"
    assert sorted(p.name for p in folder.iterdir()) == [".lantern-font", "LICENSE.txt", "T8x16.psf"]
    assert all(oct(p.stat().st_mode & 0o777) == "0o644" for p in folder.iterdir())
    assert fontstore.installed(tmp_path)["small_display"] == ["testfont"]
    # A file that is not what the checksum says: refused, and what was there stays.
    served["https://raw.githubusercontent.com/x/y/z/T8x16.psf"] = TERMINUS_16 + b"x"
    with pytest.raises(LanternError, match="did not match its checksum"):
        fontstore.install_small("testfont", tmp_path, fetch)
    assert (folder / "T8x16.psf").read_bytes() == TERMINUS_16
    # Only the list's names; and never over a folder the owner made.
    with pytest.raises(LanternError, match="no small display font called nonesuch"):
        fontstore.install_small("nonesuch", tmp_path, fetch)
    (config.fonts_dir(tmp_path) / "vga").mkdir()
    console = tmp_path / "consolefonts"
    console.mkdir()
    for name in ("Uni2-VGA16.psf.gz", "Uni2-VGA32x16.psf.gz"):
        (console / name).write_bytes(TERMINUS_16)
    with pytest.raises(LanternError, match="did not make"):
        fontstore.install_small("vga", tmp_path, fetch, console)
    (config.fonts_dir(tmp_path) / "vga").rmdir()
    assert sorted(p.name for p in fontstore.install_small("vga", tmp_path, fetch, console).iterdir())[1:] == [
        "Uni2-VGA16.psf.gz", "Uni2-VGA32x16.psf.gz"]
    heavy = fontstore.install_small("terminus-heavy", tmp_path, fetch)  # on the desk already
    assert not any("bold" in p.name.lower() for p in heavy.iterdir())  # drawn as the regular weight


def test_fonts_come_only_from_github():
    for url in ("https://example.com/font.ttf", "http://raw.githubusercontent.com/x.ttf",
                "https://raw.githubusercontent.com.evil.example/x.ttf", "file:///etc/passwd"):
        with pytest.raises(LanternError, match="only from GitHub"):
            fontstore._download(url, 1000)


def test_a_google_fonts_family_is_checked_file_by_file(tmp_path):
    ttf = b"\x00\x01\x00\x00" + b"glyphs" * 10
    blob = lambda data: hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: E731
    raw = "https://raw.githubusercontent.com/google/fonts/main/apache/testsans/"
    listing = [{"type": "file", "name": "TestSans[wght].ttf", "size": len(ttf), "sha": blob(ttf),
                "download_url": raw + "TestSans%5Bwght%5D.ttf"},
               {"type": "file", "name": "LICENSE.txt", "size": 4, "sha": blob(b"free"), "download_url": raw + "LICENSE.txt"},
               {"type": "file", "name": "METADATA.pb", "size": 9, "sha": "x", "download_url": raw + "METADATA.pb"},
               {"type": "dir", "name": "static"}]
    files = {raw + "TestSans%5Bwght%5D.ttf": ttf, raw + "LICENSE.txt": b"free"}

    def fetch(url, max_bytes, accept="*/*"):
        if "/contents/apache/testsans" in url:
            return json.dumps(listing).encode()
        if url in files:
            return files[url]
        raise LanternError("The page answered 404.")

    folder, names = fontstore.install_family("Test  Sans", tmp_path, fetch)
    assert folder.name == "Test Sans" and names == ["TestSans[wght].ttf"]
    assert sorted(p.name for p in folder.iterdir()) == [".lantern-font", "LICENSE.txt", "TestSans[wght].ttf"]
    assert fontstore.installed(tmp_path)["touch_screen"] == ["Test Sans"]
    files[raw + "TestSans%5Bwght%5D.ttf"] = ttf + b"!"
    with pytest.raises(LanternError, match="did not match its checksum"):
        fontstore.install_family("Test Sans", tmp_path, fetch)
    files[raw + "TestSans%5Bwght%5D.ttf"] = b"MZ" + ttf[2:]
    listing[0]["sha"] = blob(b"MZ" + ttf[2:])
    with pytest.raises(LanternError, match="not a TrueType font"):
        fontstore.install_family("Test Sans", tmp_path, fetch)
    listing[0]["download_url"] = "https://raw.githubusercontent.com/someone/else/x.ttf"
    with pytest.raises(LanternError, match="not in Google's repository"):
        fontstore.install_family("Test Sans", tmp_path, fetch)
    for bad in ("", "../etc", "a" * 80):
        with pytest.raises(LanternError, match="family's name"):
            fontstore.install_family(bad, tmp_path, fetch)
    with pytest.raises(LanternError, match="no family called Nope"):
        fontstore.install_family("Nope", tmp_path, fetch)


def test_a_letter_a_font_lacks_comes_from_terminus(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / "Latin8x16.psf.gz").write_bytes((fonts.FONT_DIR / "Uni2-Terminus16.psf.gz").read_bytes())
    try:
        fonts.use_folder(folder)
        font = fonts.bundled(1)
        font._map.pop("•")  # as a smaller font, without the bullet
        assert "•" in font and font.rows("•") == fonts.load(fonts.FONT_DIR / "Uni2-Terminus16.psf.gz").rows("•")
    finally:
        fonts.use_folder(None)


def test_hermes_installs_a_font_and_the_display_switches_to_it(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setenv("LANTERN_CONFIG", str(short_tmp))

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            listed = await fake.mcp_call("list_fonts", {})
            assert not listed["isError"] and "tamzen" in listed["structuredContent"]["small_display"]["can_install"]
            refused = await fake.mcp_call("change_settings", {"changes": {"display_font": "tamzen"}})
            assert refused["isError"] and "install_font adds one" in refused["content"][0]["text"]
            done = await fake.mcp_call("install_font", {"name": "terminus-heavy", "screen": "small_display"})
            assert not done["isError"], done
            assert done["structuredContent"]["changed"]["display_font"] == {"from": "", "to": "terminus-heavy"}
            assert service.settings["display_font"] == "terminus-heavy"
            refused = await fake.mcp_call("install_font", {"name": "x", "screen": "printer"})
            assert refused["isError"]

            # The display follows the setting while it runs, and back again.
            url_file = short_tmp / "start-url"
            url_file.write_text(service.bridge.start_url + "\n")
            display = Display(Memory(320, 240, canvas.RGB565), url_file=str(url_file))
            task = asyncio.ensure_future(display.run())
            try:
                await until(lambda: display.model.service and display.painter.lay.font.name.startswith("TerminusHeavy"),
                            what="the display in the new lettering")
                back = await fake.mcp_call("restore_defaults", {"settings": ["display_font"]})
                assert not back["isError"]
                await until(lambda: display.painter.lay.font.name.startswith("Uni2-Terminus"), what="Terminus again")
            finally:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                fonts.use_folder(None)
    run(main())
