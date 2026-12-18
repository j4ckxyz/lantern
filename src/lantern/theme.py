"""The desk's look: one of its own, or a file in /etc/lantern/themes chosen by the ``colours``
setting, with the colours Hermes sets through the MCP tools over it (until the person resets them
or chooses another look).

Only colours, and only ones that keep the desk readable: the accent must stand out from the
background, and the background stays dark enough to meet the display's black glass (the edges
of the screen stay true black whatever it is). Text colours are worked out here, never set. A
file is checked exactly as Hermes's colours are.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .errors import LanternError

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")

# Ready-made looks Hermes can name instead of picking colours.
PRESETS: Dict[str, Dict[str, Any]] = {
    "lantern": {},
    "ember": {"accent": "#ff8a3d", "aura": {"idle": "#7a2e0b", "working": "#ff7a1a", "waiting": "#ffc04d"}},
    "forest": {"accent": "#4fd18b", "aura": {"idle": "#0f4a2c", "working": "#36c47a", "waiting": "#e0b84a"}},
    "ocean": {"accent": "#3fb6ff", "aura": {"idle": "#0b3550", "working": "#2aa0f0", "waiting": "#f5a640"}},
    "rose": {"accent": "#ff6f9c", "aura": {"idle": "#4d1630", "working": "#ff5a8a", "waiting": "#ffb84d"}},
    "mono": {"accent": "#d9dbe6", "aura": {"idle": "#2a2b33", "working": "#8a8d9e", "waiting": "#e0c070"}},
}


class ThemeError(LanternError):
    """A theme the desk will not use, and why."""


def _rgb(text: Any, field: str) -> tuple:
    m = _HEX.match(str(text or "").strip())
    if not m:
        raise ThemeError(f"{field} must be a colour like #3fb6ff.")
    h = m.group(1)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb(text: str) -> tuple:
    """``#rrggbb`` as three numbers."""
    return _rgb(text, "colour")


def _hex(rgb: tuple) -> str:
    return "#" + "".join(f"{c:02x}" for c in rgb)


def luminance(rgb: tuple) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: tuple, b: tuple) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def clean_theme(raw: Any) -> Dict[str, Any]:
    """A theme as Hermes sent it, checked. ``{}`` is the desk's own look."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ThemeError("A theme must be an object.")
    base: Dict[str, Any] = {}
    preset = raw.get("preset")
    if preset is not None:
        if preset not in PRESETS:
            raise ThemeError(f"preset must be one of {', '.join(PRESETS)}.")
        base = json.loads(json.dumps(PRESETS[preset]))
        base["preset"] = preset
    merged = {**base, **{k: v for k, v in raw.items() if k != "preset"}}
    if isinstance(base.get("aura"), dict) and isinstance(raw.get("aura"), dict):
        merged["aura"] = {**base["aura"], **raw["aura"]}
    out: Dict[str, Any] = {"preset": base.get("preset")} if base.get("preset") else {}
    background = (5, 5, 10)
    if merged.get("background") is not None:
        background = _rgb(merged["background"], "background")
        if luminance(background) > 0.012:
            raise ThemeError("background must be very dark (near black), so the screen still meets the black glass "
                             "around it. Try something like #0a0d1f.")
        out["background"] = _hex(background)
    if merged.get("accent") is not None:
        accent = _rgb(merged["accent"], "accent")
        if contrast(accent, background) < 4.5:
            raise ThemeError("accent is too dark to read against the background; pick a brighter colour.")
        out["accent"] = _hex(accent)
        # The colour of text on an accent-filled button, whichever reads better.
        out["on_accent"] = "#ffffff" if contrast((255, 255, 255), accent) >= contrast((0, 0, 0), accent) else "#05050a"
    aura = merged.get("aura")
    if aura is not None:
        if not isinstance(aura, dict):
            raise ThemeError("aura must be an object with idle, working and waiting colours.")
        out["aura"] = {}
        for key in ("idle", "working", "waiting"):
            if aura.get(key) is not None:
                out["aura"][key] = _hex(_rgb(aura[key], f"aura.{key}"))
        unknown = set(aura) - {"idle", "working", "waiting"}
        if unknown:
            raise ThemeError("aura takes idle, working and waiting.")
    unknown = set(raw) - {"preset", "accent", "background", "aura"}
    if unknown:
        raise ThemeError(f"A theme takes preset, accent, background and aura, not {', '.join(sorted(unknown))}.")
    return out


def load(home: Path) -> Dict[str, Any]:
    saved = config.read_json(home / "theme.json", {}) or {}
    try:
        return clean_theme(saved)
    except ThemeError:
        return {}


def look_names(base: Optional[Path] = None) -> List[str]:
    """Every look the ``colours`` setting can name: the desk's own, then the files in themes/."""
    files: List[str] = []
    try:
        files = sorted(p.stem for p in config.themes_dir(base).glob("*.toml")
                       if config.LOOK_RE.match(p.stem) and p.stem not in PRESETS)
    except OSError:
        pass
    return list(PRESETS) + files


def load_look(name: str, base: Optional[Path] = None) -> Tuple[Dict[str, Any], str]:
    """The look called ``name``, checked, and "" or the reason it cannot be used (then the look
    is the desk's own). A file wins over one of the desk's own with the same name."""
    name = str(name or "").strip() or "lantern"
    if not config.LOOK_RE.match(name):
        return {}, f"colours: {name!r} is not a look's name."
    path = config.themes_dir(base) / f"{name}.toml"
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if name in PRESETS:
            return clean_theme({"preset": name}) if name != "lantern" else {}, ""
        return {}, f"colours: there is no look called {name} (no {path}, and the desk has none of its own by that name)."
    except (OSError, UnicodeDecodeError) as exc:
        return {}, f"can't read {path}: {exc}"
    except tomllib.TOMLDecodeError as exc:
        return {}, f"{path} is not TOML: {exc}"
    try:
        return clean_theme(raw), ""
    except ThemeError as exc:
        return {}, f"{path}: {exc}"


def save(home: Path, theme: Optional[Dict[str, Any]]) -> None:
    keep = {k: v for k, v in (theme or {}).items() if k != "on_accent"}
    config.write_private(home / "theme.json", json.dumps(keep, indent=1) + "\n")
