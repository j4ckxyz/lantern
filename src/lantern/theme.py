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

class ThemeError(LanternError):
    """A theme the desk will not use, and why."""


# The looks that ship with Lantern, as files (src/lantern/looks/NAME.toml) an update replaces.
# Yours in /etc/lantern/themes/ go over them: a file there with the same name wins.
SHIPPED_DIR = Path(__file__).resolve().parent / "looks"
SHIPPED_ORDER = ("lantern", "ember", "forest", "ocean", "rose", "mono")
SCHEMA = 1  # the keys a look file takes; a later Lantern that changes them raises this


def _shipped() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    names = [n for n in SHIPPED_ORDER if (SHIPPED_DIR / f"{n}.toml").exists()]
    names += sorted(p.stem for p in SHIPPED_DIR.glob("*.toml") if p.stem not in SHIPPED_ORDER)
    for name in names:
        out[name] = tomllib.loads((SHIPPED_DIR / f"{name}.toml").read_text(encoding="utf-8"))
    return out


# Ready-made looks Hermes can name instead of picking colours (set_theme's preset).
PRESETS: Dict[str, Dict[str, Any]] = _shipped()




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


WIDGET_TEXT = (236, 236, 242)  # a widget's words, on the dark theme
WIDGET_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")  # a widget's id, or a type (clock, weather, ...)
MAX_WIDGET_STYLES = 16


def clean_widget_style(raw: Any, field: str = "style") -> Dict[str, str]:
    """A widget's own colours, checked: an accent (its big number and title) that reads on its
    card, and a background that stays dark enough for its words. ``{}`` is the desk's look."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ThemeError(f"{field} must be an object with accent and background.")
    unknown = set(raw) - {"accent", "background"}
    if unknown:
        raise ThemeError(f"{field} takes accent and background, not {', '.join(sorted(unknown))}.")
    out: Dict[str, str] = {}
    background = (5, 5, 10)
    if raw.get("background") is not None:
        background = _rgb(raw["background"], f"{field}.background")
        if contrast(WIDGET_TEXT, background) < 7:
            raise ThemeError(f"{field}.background must stay dark, so the widget's words still read. Try something "
                             "like #2a0a0a.")
        out["background"] = _hex(background)
    if raw.get("accent") is not None:
        accent = _rgb(raw["accent"], f"{field}.accent")
        if contrast(accent, background) < 4.5:
            raise ThemeError(f"{field}.accent is too dark to read on "
                             f"{'its background' if 'background' in out else 'the screen'}; pick a brighter colour.")
        out["accent"] = _hex(accent)
    return out


def clean_widget_styles(raw: Any) -> Dict[str, Dict[str, str]]:
    """Colours for widgets by id or by type ({"weather": {"accent": "#ff5c5c"}}), each checked."""
    if not isinstance(raw, dict):
        raise ThemeError("widgets must map a widget's id or type to its colours, like {\"weather\": {\"accent\": "
                         "\"#ff5c5c\"}}.")
    if len(raw) > MAX_WIDGET_STYLES:
        raise ThemeError(f"widgets takes at most {MAX_WIDGET_STYLES} entries.")
    out: Dict[str, Dict[str, str]] = {}
    for name, style in raw.items():
        if not isinstance(name, str) or not WIDGET_NAME_RE.match(name):
            raise ThemeError(f"widgets: {name!r} is not a widget's id or type.")
        cleaned = clean_widget_style(style, f"widgets.{name}")
        if cleaned:
            out[name] = cleaned
    return out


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
    if merged.get("widgets") is not None:
        styles = clean_widget_styles(merged["widgets"])
        if styles:
            out["widgets"] = styles
    unknown = set(raw) - {"preset", "accent", "background", "aura", "widgets"}
    if unknown:
        raise ThemeError(f"A theme takes preset, accent, background, aura and widgets, not "
                         f"{', '.join(sorted(unknown))}.")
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


def look_file(name: str, base: Optional[Path] = None) -> Optional[Path]:
    """The file a look comes from: yours in themes/, else the desk's own; None if neither."""
    if not config.LOOK_RE.match(str(name or "")):
        return None
    for folder in (config.themes_dir(base), SHIPPED_DIR):
        path = folder / f"{name}.toml"
        if path.is_file():
            return path
    return None


def look_source(name: str, base: Optional[Path] = None) -> str:
    """Where a look comes from, in words: "yours", "yours, over the desk's own", "the desk's own"."""
    path = look_file(name, base)
    if path is None:
        return ""
    if path.parent == SHIPPED_DIR:
        return "the desk's own"
    return "yours, over the desk's own" if name in PRESETS else "yours"


def look_of(raw: Dict[str, Any]) -> Dict[str, Any]:
    """A look's file as a theme, checked."""
    raw = dict(raw)
    schema = raw.pop("schema", SCHEMA)
    if not isinstance(schema, int) or isinstance(schema, bool) or not 1 <= schema <= SCHEMA:
        raise ThemeError(f"schema is {SCHEMA}, the layout of a look this Lantern reads.")
    return clean_theme(raw)


def load_look(name: str, base: Optional[Path] = None) -> Tuple[Dict[str, Any], str]:
    """The look called ``name``, checked, and "" or the reason it cannot be used (then the look
    is the desk's own). Yours in themes/ wins over the desk's own with the same name."""
    name = str(name or "").strip() or "lantern"
    if not config.LOOK_RE.match(name):
        return {}, f"colours: {name!r} is not a look's name."
    path = look_file(name, base)
    if path is None:
        return {}, (f"colours: there is no look called {name} (no {config.themes_dir(base) / (name + '.toml')}, "
                    "and the desk has none of its own by that name).")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        return {}, f"can't read {path}: {exc}"
    except tomllib.TOMLDecodeError as exc:
        return {}, f"{path} is not TOML: {exc}"
    schema = raw.pop("schema", SCHEMA)
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        return {}, f"{path}: schema must be a whole number, such as {SCHEMA}."
    if schema > SCHEMA:
        return {}, f"{path} is written for a newer Lantern (schema {schema}; this one reads {SCHEMA})."
    if path.parent == SHIPPED_DIR:
        if name == "lantern":
            return {}, ""  # the desk's own look: nothing over its defaults
        raw = {"preset": name, **raw}
    try:
        return clean_theme(raw), ""
    except ThemeError as exc:
        return {}, f"{path}: {exc}"


def save(home: Path, theme: Optional[Dict[str, Any]]) -> None:
    keep = {k: v for k, v in (theme or {}).items() if k != "on_accent"}
    config.write_private(home / "theme.json", json.dumps(keep, indent=1) + "\n")
