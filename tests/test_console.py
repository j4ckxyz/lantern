"""The text console kept off the desk's screen (device/console.sh): only when they share a framebuffer."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "device" / "console.sh"


def released(tmp_path: Path, names: dict, settings: str = "") -> bool:
    """Whether `release` takes the console off, on a Pi with these framebuffers."""
    for n, name in names.items():
        fb = tmp_path / "sys" / "class" / "graphics" / f"fb{n}"
        fb.mkdir(parents=True)
        (fb / "name").write_text(name + "\n")
    con = tmp_path / "sys" / "class" / "vtconsole" / "vtcon1"
    con.mkdir(parents=True)
    (con / "name").write_text("(M) frame buffer device\n")
    (con / "bind").write_text("1\n")
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "settings.toml").write_text(settings)
    env = {"PATH": os.environ["PATH"], "LANTERN_SYS": str(tmp_path / "sys"), "LANTERN_CONFIG": str(tmp_path / "etc")}
    subprocess.run(["sh", str(SCRIPT), "release"], check=True, env=env, timeout=10)
    off = (con / "bind").read_text().strip() == "0"
    subprocess.run(["sh", str(SCRIPT), "restore"], check=True, env=env, timeout=10)
    assert (con / "bind").read_text().strip() == "1"
    return off


@pytest.mark.parametrize("names,settings,off", [
    ({0: "fb_ili9341"}, "", True),
    ({0: "vc4drmfb", 1: "fb_ili9341"}, "", False),
    ({0: "vc4drmfb"}, "", True),
    ({0: "vc4drmfb", 1: "fb_ili9341"}, '[display]\ndisplay_fb = "vc4drmfb"\n', True),
    ({0: "vc4drmfb", 1: "fb_ili9341"}, '[display]\ndisplay_fb = "/dev/fb0"  # the big one\n', True),
    ({0: "fb_ili9341"}, '[display]\n# display_fb = "/dev/fb1"\n', True),
    ({}, "", False),
])
def test_the_console_makes_way_only_on_its_own_framebuffer(tmp_path, names, settings, off):
    assert released(tmp_path, names, settings) is off
