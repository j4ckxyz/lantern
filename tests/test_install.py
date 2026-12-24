"""The installer's release download (device/install.sh): the newest release found, fetched and
checked against its published checksum, against a stand-in for GitHub on this machine."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
INSTALL = REPO / "device" / "install.sh"

pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("curl") and shutil.which("sha256sum")),
                                reason="needs bash, curl and sha256sum")


class _GitHub(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def github(tmp_path):
    """Serves tmp_path/site the way GitHub serves its API and release downloads."""
    site = tmp_path / "site"
    handler = lambda *a, **kw: _GitHub(*a, directory=str(site), **kw)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield site, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _release(site: Path, tag: str, body: bytes = b"a bundle", checksum: str = "") -> str:
    name = f"lantern-{tag[1:]}-arm64.tar.zst"
    folder = site / "j4ckxyz" / "lantern" / "releases" / "download" / tag
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(body)
    if checksum is not None:
        digest = checksum or hashlib.sha256(body).hexdigest()
        (folder / f"{name}.sha256").write_text(f"{digest}  {name}\n")
    latest = site / "repos" / "j4ckxyz" / "lantern" / "releases" / "latest"
    latest.parent.mkdir(parents=True, exist_ok=True)
    latest.write_text(json.dumps({"tag_name": tag}))
    return name


def _run(base: str, tmp_path: Path, script: str) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "LANTERN_INSTALL_SOURCED": "1", "LANTERN_API": base, "LANTERN_DOWNLOADS": base}
    return subprocess.run(["bash", "-c", f'. "{INSTALL}"; PREFIX="{tmp_path}/opt"; {script}'],
                          capture_output=True, text=True, env=env, timeout=60)


def test_the_newest_release_is_downloaded_and_checked(github, tmp_path):
    site, base = github
    name = _release(site, "v0.3.0")
    out = tmp_path / "dl"
    out.mkdir()
    done = _run(base, tmp_path, f'fetch_release latest "{out}"')
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(out / name) and (out / name).read_bytes() == b"a bundle"

    _release(site, "v0.4.0rc1")  # a tag asked for by name, though "latest" now says it too
    assert _run(base, tmp_path, f'fetch_release v0.4.0rc1 "{out}"').returncode == 0


def test_a_damaged_or_unchecked_download_is_refused(github, tmp_path):
    site, base = github
    out = tmp_path / "dl"
    out.mkdir()
    _release(site, "v0.3.0", checksum="0" * 64)
    done = _run(base, tmp_path, f'fetch_release latest "{out}"')
    assert done.returncode != 0 and "does not match its published checksum" in done.stderr

    _release(site, "v0.3.1", checksum=None)
    done = _run(base, tmp_path, f'fetch_release v0.3.1 "{out}"')
    assert done.returncode != 0 and "has no checksum" in done.stderr

    done = _run(base, tmp_path, f'fetch_release "v1;rm -rf x" "{out}"')
    assert done.returncode != 0 and "not a release tag" in done.stderr
    done = _run(base, tmp_path, f'fetch_release v9.9.9 "{out}"')
    assert done.returncode != 0 and "Is there a release v9.9.9" in done.stderr


def test_check_says_what_is_newer(github, tmp_path):
    site, base = github
    _release(site, "v0.3.0")
    (tmp_path / "opt" / "current").mkdir(parents=True)
    (tmp_path / "opt" / "current" / "VERSION").write_text("0.2.0\n")
    done = _run(base, tmp_path, "check_only")
    assert "Version 0.2.0 is installed; v0.3.0 is available" in done.stdout, done.stderr
    (tmp_path / "opt" / "current" / "VERSION").write_text("0.3.0\n")
    assert "is the newest" in _run(base, tmp_path, "check_only").stdout


@pytest.mark.parametrize("option", ["--rotate", "--touch-display"])
def test_options_of_the_browser_screen_are_refused(option):
    done = subprocess.run(["bash", str(INSTALL), "--latest", option], capture_output=True, text=True, timeout=30)
    assert done.returncode == 1
    assert "browser screen, which Lantern no longer has" in done.stderr


@pytest.mark.parametrize("down,well", [("", True), ("lantern-screen.service", False), ("lantern.service", False)])
def test_an_update_is_healthy_only_with_every_unit_running(tmp_path, down, well):
    """`systemctl is-active a b` is content with either, so a stand-in answers for one at a time."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, body in {"systemctl": f'shift 2; for u in "$@"; do [ "$u" = "{down}" ] || exit 0; done; exit 3',
                       "sleep": "exit 0"}.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)
    env = {"PATH": f"{tools}:/usr/bin:/bin", "LANTERN_INSTALL_SOURCED": "1"}
    done = subprocess.run(["bash", "-c", f'. "{INSTALL}"; healthy lantern.service lantern-screen.service'],
                          env=env, timeout=60)
    assert (done.returncode == 0) is well


@pytest.mark.parametrize("new, before, kept", [
    ("0.3.1", "0.3.0", {"0.3.1", "0.3.0"}),
    ("0.3.0", "0.3.1", {"0.3.0", "0.3.1"}),  # back to an older build
    ("0.3.0", "0.3.0", {"0.3.0", "0.3.2"}),  # the same version again: the newest other one stays
    ("0.3.1", "", {"0.3.1", "0.3.2"}),
])
def test_the_version_being_replaced_is_never_cleared_away(tmp_path, new, before, kept):
    """Whatever the build dates say, since a failed update goes back to it."""
    releases = tmp_path / "opt" / "releases"
    for age, version in enumerate(["0.3.2", "0.3.1", "0.3.0", "0.2.0"]):
        (releases / version).mkdir(parents=True)
        os.utime(releases / version, (1e9 - age, 1e9 - age))
    done = _run("", tmp_path, f'prune_releases "{releases / new}" "{releases / before if before else ""}"')
    assert done.returncode == 0, done.stderr
    assert {p.name for p in releases.iterdir()} == kept
