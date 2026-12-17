"""Typefaces Hermes may add to the desk, from a short list of trusted places only.

Two kinds, for two kinds of screen:

* **The small display** draws with bitmap (PSF) console fonts. It can have one of
  :data:`SMALL_FONTS`: families on the desk already (the console fonts Raspberry Pi OS ships, and
  Terminus's bold), or a few from the internet at a fixed address whose SHA-256 is written here.
  Nothing else: a file whose checksum differs is refused.
* **The touch screen**, and the native screen to come, draw with TrueType. Any family in Google
  Fonts can be fetched from Google's own repository of them (``github.com/google/fonts``): the
  repository's listing gives each file's git checksum, and every file is checked against it.

Every fetch goes through ``links.py`` (public addresses only), to GitHub's hosts only, with a size
cap per file and per family. Only font files and their licence are written, as plain files
(0644), into a folder of their own under ``/etc/lantern/fonts`` with a ``.lantern-font`` note,
written whole or not at all. A folder the owner made is never touched.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from . import config
from .errors import LanternError

MARK = ".lantern-font"  # in a folder the desk wrote: it may replace it
FILE_BYTES = 6_000_000
FAMILY_BYTES = 24_000_000
FAMILY_FILES = 12
HOSTS = {"github.com", "api.github.com", "raw.githubusercontent.com", "objects.githubusercontent.com",
         "release-assets.githubusercontent.com", "codeload.github.com"}
CONSOLE_FONTS = Path("/usr/share/consolefonts")
_TAMZEN = "https://raw.githubusercontent.com/sunaku/tamzen-font/3255e8259bc9b880c60ab8b737ec8aa574e00d75/"
_SPLEEN = "https://github.com/fcambus/spleen/releases/download/2.3.0/spleen-2.3.0.tar.gz"

# The small display's families: what each is, and where its files come from. "files" are fetched
# one by one; "archive" is one tarball and the members taken from it; "local" are on the desk.
SMALL_FONTS: Dict[str, Dict[str, Any]] = {
    "tamzen": {
        "about": "Tamzen: slim and friendly, a little narrower than Terminus (6x12, 8x16 and 10x20, the "
                 "2.8 inch panel's text size)",
        "files": [(_TAMZEN + "psf/Tamzen6x12.psf", "74dc23ae81da6450310af21e1efb6911def22af08977d7f0dd55b8642e0a1da3",
                   "Tamzen6x12.psf"),
                  (_TAMZEN + "psf/Tamzen8x16.psf", "663fdbb2989e5e7f9da030577105df6217513de90b2271a7d9ec4a458657079b",
                   "Tamzen8x16.psf"),
                  (_TAMZEN + "psf/Tamzen10x20.psf", "fd26393767d0e543f87445fda03f4c33b094aa6ec2ada087f352fb2a5b631198",
                   "Tamzen10x20.psf"),
                  (_TAMZEN + "LICENSE", "a968208958611502ff494de85aa5cf1b1dd6c8b5bc9561a6f793dc4a36d2619e",
                   "LICENSE.txt")],
    },
    "spleen": {
        "about": "Spleen: rounded and clean (6x12, 8x16, 12x24 and 16x32; text at 10x20 stays Terminus)",
        "archive": (_SPLEEN, "7b5729aaa8378e9987eccdb98c644180a875dcc22ee7258d8be3791238b87a02"),
        "members": {"spleen-2.3.0/spleen-6x12.psfu": "spleen-6x12.psf",
                    "spleen-2.3.0/spleen-8x16.psfu": "spleen-8x16.psf",
                    "spleen-2.3.0/spleen-12x24.psfu": "spleen-12x24.psf",
                    "spleen-2.3.0/spleen-16x32.psfu": "spleen-16x32.psf",
                    "spleen-2.3.0/LICENSE": "LICENSE.txt"},
    },
    "terminus-heavy": {
        "about": "Terminus in bold throughout, heavier and easier to read from further away (on the desk already)",
        "local": "terminus-bold",
    },
    "vga": {
        "about": "VGA: the classic PC lettering (8x16 and 16x32; the other sizes stay Terminus; on the desk already)",
        "local": ["Uni2-VGA16.psf.gz", "Uni2-VGA32x16.psf.gz"],
    },
    "fixed": {
        "about": "Fixed: the X11 terminal's narrow lettering (8x16; the other sizes stay Terminus; on the desk already)",
        "local": ["Uni2-Fixed16.psf.gz"],
    },
}

_FAMILY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,60}[A-Za-z0-9]$")
_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.,\[\]-]{0,120}\.(ttf|otf)$")
_TRUETYPE = (b"\x00\x01\x00\x00", b"true", b"OTTO")


def _download(url: str, max_bytes: int, accept: str = "*/*") -> bytes:
    """One file from GitHub, through links.py's checks (public addresses, few redirects, a cap)."""
    from .links import _get

    if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in HOSTS:
        raise LanternError("Fonts come only from GitHub's addresses.")
    final, _kind, body = _get(url, max_bytes, accept)
    if urlsplit(final).hostname not in HOSTS:
        raise LanternError("That font's address led away from GitHub, so it was not used.")
    return body


Fetch = Callable[[str, int, str], bytes]


def installed(base: Optional[Path] = None) -> Dict[str, List[str]]:
    """The folders in fonts/: those with PSF fonts (for the small display) and those with
    TrueType (a family for the touch screen, by its folder's name)."""
    small, families = [], []
    folder = config.fonts_dir(base)
    try:
        entries = sorted(p for p in folder.iterdir() if p.is_dir())
    except OSError:
        return {"small_display": [], "touch_screen": []}
    for entry in entries:
        names = [p.name.lower() for p in entry.iterdir() if p.is_file()]
        if any(n.endswith((".psf", ".psf.gz", ".psfu")) for n in names):
            small.append(entry.name)
        if any(n.endswith((".ttf", ".otf")) for n in names):
            families.append(entry.name)
    return {"small_display": small, "touch_screen": families}


def _write_folder(name: str, files: Dict[str, bytes], source: str, base: Optional[Path]) -> Path:
    """Write ``files`` as ``fonts/<name>/``, whole or not at all. A folder the owner made stays."""
    root = config.fonts_dir(base)
    target = root / name
    if target.exists() and not (target / MARK).exists():
        raise LanternError(f"There is already a folder {target} that the desk did not make, so it was left alone.")
    work: Optional[Path] = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=".new-", dir=root))
        for filename, data in files.items():
            (work / filename).write_bytes(data)
            (work / filename).chmod(0o644)
        (work / MARK).write_text(json.dumps({"source": source}) + "\n", encoding="utf-8")
        (work / MARK).chmod(0o644)
        work.chmod(0o755)
        if target.exists():
            shutil.rmtree(target)
        work.rename(target)
    except OSError as exc:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        raise LanternError(f"The desk could not write the font into {root}: {exc.strerror or exc}") from None
    return target


def _checked(data: bytes, sha256: str, what: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise LanternError(f"{what} did not match its checksum, so it was not used.")
    return data


def install_small(name: str, base: Optional[Path] = None, fetch: Optional[Fetch] = None,
                  console: Optional[Path] = None) -> Path:
    """One of :data:`SMALL_FONTS` into ``fonts/<name>/``."""
    fetch, console = fetch or _download, console or CONSOLE_FONTS
    entry = SMALL_FONTS.get(name)
    if entry is None:
        raise LanternError(f"There is no small display font called {name}. There are: {', '.join(SMALL_FONTS)}.")
    files: Dict[str, bytes] = {}
    if entry.get("local") == "terminus-bold":
        from .display.fonts import FONT_DIR, LADDER

        for width, height, _regular, bold in LADDER:
            if bold:  # named without "bold", so the display draws all its text with it
                files[f"TerminusHeavy{width}x{height}.psf.gz"] = (FONT_DIR / bold).read_bytes()
        files["LICENSE.txt"] = (FONT_DIR / "LICENSE.txt").read_bytes()
        source = "Terminus Font (bundled)"
    elif entry.get("local"):
        for filename in entry["local"]:
            path = console / filename
            if not path.is_file():
                raise LanternError(f"{name} needs {path}, which this desk does not have.")
            files[filename] = path.read_bytes()
        source = str(console)
    elif entry.get("files"):
        for url, sha256, filename in entry["files"]:
            files[filename] = _checked(fetch(url, 1_000_000, "*/*"), sha256, filename)
        source = entry["files"][0][0].rsplit("/", 2)[0]
    else:
        url, sha256 = entry["archive"]
        data = _checked(fetch(url, 2_000_000, "application/gzip"), sha256, url.rsplit("/", 1)[-1])
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                for member, filename in entry["members"].items():
                    info = tar.getmember(member)
                    handle = tar.extractfile(info) if info.isreg() and info.size <= 1_000_000 else None
                    if handle is None:
                        raise LanternError(f"{member} is not a plain file in {url}.")
                    files[filename] = handle.read()
        except (tarfile.TarError, KeyError) as exc:
            raise LanternError(f"{url} was not the archive expected ({exc}).") from None
        source = url
    return _write_folder(name, files, source, base)


def _git_blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def install_family(family: str, base: Optional[Path] = None, fetch: Optional[Fetch] = None) -> Tuple[Path, List[str]]:
    """A Google Fonts family (``Atkinson Hyperlegible``) into ``fonts/<family>/``: its TrueType
    files and its licence, each checked against the checksum in Google's repository."""
    fetch = fetch or _download
    family = " ".join(str(family or "").split())
    if not _FAMILY_RE.match(family):
        raise LanternError("A Google Fonts family's name, such as \"Atkinson Hyperlegible\".")
    folder = re.sub(r"[^a-z0-9]", "", family.lower())
    listing = None
    for licence in ("ofl", "apache", "ufl"):
        url = f"https://api.github.com/repos/google/fonts/contents/{licence}/{quote(folder)}?ref=main"
        try:
            listing = json.loads(fetch(url, 512_000, "application/vnd.github+json").decode("utf-8"))
            break
        except LanternError as exc:
            if "404" not in str(exc):
                raise
        except ValueError:
            raise LanternError("Google Fonts' listing was not readable.") from None
    if not isinstance(listing, list):
        raise LanternError(f"Google Fonts has no family called {family}.")
    rows = [r for r in listing if isinstance(r, dict) and r.get("type") == "file"]
    fonts = [r for r in rows if _FILE_RE.match(str(r.get("name") or ""))]
    licences = [r for r in rows if r.get("name") in ("OFL.txt", "LICENSE.txt", "UFL.txt")]
    if not fonts:
        raise LanternError(f"Google Fonts has no TrueType files for {family}.")
    fonts = sorted(fonts, key=lambda r: ("Italic" in r["name"], r["name"]))[:FAMILY_FILES]
    if sum(int(r.get("size") or 0) for r in fonts) > FAMILY_BYTES:
        raise LanternError(f"{family} is too large for the desk.")
    files: Dict[str, bytes] = {}
    for row in fonts + licences[:1]:
        url = str(row.get("download_url") or "")
        if not url.startswith("https://raw.githubusercontent.com/google/fonts/"):
            raise LanternError("That file is not in Google's repository of fonts.")
        data = fetch(url, FILE_BYTES, "*/*")
        if _git_blob(data) != row.get("sha"):
            raise LanternError(f"{row['name']} did not match its checksum, so it was not used.")
        if row in fonts and data[:4] not in _TRUETYPE:
            raise LanternError(f"{row['name']} is not a TrueType font.")
        files[row["name"]] = data
    return _write_folder(family, files, f"github.com/google/fonts ({folder})", base), [r["name"] for r in fonts]
