"""Typefaces Hermes may add: only from Google Fonts, checked by checksum, written whole into a
folder of their own, and chosen with the font setting."""

from __future__ import annotations

import hashlib
import json

import pytest

from lantern import config, fontstore
from lantern.errors import LanternError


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
    assert fontstore.installed(tmp_path) == ["Test Sans"]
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
    # Never over a folder the owner made.
    (folder / fontstore.MARK).unlink()
    listing[0].update(download_url=raw + "TestSans%5Bwght%5D.ttf", sha=blob(ttf))
    files[raw + "TestSans%5Bwght%5D.ttf"] = ttf
    with pytest.raises(LanternError, match="did not make"):
        fontstore.install_family("Test Sans", tmp_path, fetch)
    for bad in ("", "../etc", "a" * 80):
        with pytest.raises(LanternError, match="family's name"):
            fontstore.install_family(bad, tmp_path, fetch)
    with pytest.raises(LanternError, match="no family called Nope"):
        fontstore.install_family("Nope", tmp_path, fetch)


def test_hermes_installs_a_font_and_switches_to_it(run, short_tmp, desk_ctx, monkeypatch):
    def install(family, base):
        folder = config.fonts_dir(base) / family
        folder.mkdir(parents=True)
        (folder / "A.ttf").write_bytes(b"")
        return folder, ["A.ttf"]

    monkeypatch.setattr(fontstore, "install_family", install)

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            # A chat that began before an update may still say which of the old screens it means.
            done = await fake.mcp_call("install_font", {"name": "Test Sans", "screen": "touch_screen"})
            assert not done["isError"], done
            assert done["structuredContent"]["changed"]["font"] == {"from": "", "to": "Test Sans"}
            listed = (await fake.mcp_call("list_fonts", {}))["structuredContent"]
            assert listed["now"] == "Test Sans" and listed["installed"] == ["Test Sans"]
            back = await fake.mcp_call("restore_defaults", {"settings": ["font"]})
            assert not back["isError"] and service.settings["font"] == ""
    run(main())
