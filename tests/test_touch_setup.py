"""The touch layer's setup (device/touch.sh, device/overlays): the boot files it changes, that a
panel the kernel will not take never reaches them, and that the shipped overlay is its source."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

DEVICE = Path(__file__).resolve().parent.parent / "device"
CONFIG = "[all]\n# lantern begin\ndtparam=spi=on\ndtoverlay=fbtft,spi0-0,ili9341,rotate=270\n# lantern end\n"

pytestmark = pytest.mark.skipif(not shutil.which("bash") or shutil.which("sed") is None, reason="needs bash and sed")


@pytest.fixture
def pi(tmp_path):
    """A boot partition, a /sys and a dtoverlay of the test's own, run as if by root."""
    (tmp_path / "boot" / "overlays").mkdir(parents=True)
    (tmp_path / "boot" / "config.txt").write_text(CONFIG)
    tools = tmp_path / "bin"
    tools.mkdir()
    device = tmp_path / "sys" / "class" / "input" / "event3" / "device"

    def tool(name: str, body: str) -> None:
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)

    tool("id", "echo 0")
    tool("sleep", "exit 0")
    tool("dtoverlay", f'[ "$1" = -r ] && exit 0; mkdir -p "{device}"; echo "ADS7846 Touchscreen" > "{device}/name"')

    def run(action: str) -> subprocess.CompletedProcess:
        env = {"PATH": f"{tools}:{os.environ['PATH']}", "LANTERN_BOOT": str(tmp_path / "boot"),
               "LANTERN_SYS": str(tmp_path / "sys")}
        return subprocess.run(["bash", str(DEVICE / "touch.sh"), action], capture_output=True, text=True, env=env,
                              timeout=60)

    run.tool = tool
    run.config = tmp_path / "boot" / "config.txt"
    return run


def test_on_keeps_the_line_once_in_the_installers_block_and_off_takes_it_out(pi):
    for _ in range(2):
        done = pi("on")
        assert done.returncode == 0, done.stderr
    assert pi.config.read_text() == CONFIG.replace("# lantern end", "dtoverlay=lantern-touch\n# lantern end")
    assert (pi.config.parent / "overlays" / "lantern-touch.dtbo").is_file()
    backups = list(pi.config.parent.glob("config.txt.touch-*"))
    assert [b.read_text() for b in backups] == [CONFIG]
    assert pi("off").returncode == 0
    assert pi.config.read_text() == CONFIG


@pytest.mark.parametrize("dtoverlay", ["exit 1", "exit 0"], ids=["refused", "no panel"])
def test_a_panel_that_does_not_come_up_leaves_the_boot_files_alone(pi, dtoverlay):
    pi.tool("dtoverlay", dtoverlay)
    done = pi("on")
    assert done.returncode != 0
    assert "config.txt is unchanged" in done.stderr
    assert pi.config.read_text() == CONFIG


def test_another_overlay_for_the_same_panel_is_refused(pi):
    pi.config.write_text(CONFIG + "dtoverlay=ads7846,cs=1\n")
    assert pi("on").returncode != 0
    assert "lantern-touch" not in pi.config.read_text()


@pytest.mark.skipif(not shutil.which("dtc"), reason="needs dtc")
def test_the_shipped_overlay_is_built_from_its_source(tmp_path):
    built = tmp_path / "lantern-touch.dtbo"
    subprocess.run(["dtc", "-@", "-Hepapr", "-I", "dts", "-O", "dtb", "-o", built,
                    DEVICE / "overlays" / "lantern-touch-overlay.dts"], check=True, capture_output=True, timeout=60)
    assert built.read_bytes() == (DEVICE / "overlays" / "lantern-touch.dtbo").read_bytes()
