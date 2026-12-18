"""The installer's release download (device/install.sh): the newest release found, fetched and
checked against its published checksum, against a stand-in for GitHub on this machine."""

from __future__ import annotations

import hashlib
import http.server
import json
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
