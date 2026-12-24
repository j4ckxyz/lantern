"""Scenes: what the lock screen looks like behind (or instead of) its clock and widgets.

A scene is data Hermes sends through the desk's tools: a small canvas, a palette, sprites drawn as
rows of characters, and layers that move. The screen draws it (screen/src/scene.rs) and scales it
up with hard edges, so a small canvas is pixel art on any panel. A layer may also be a picture
Hermes added, the cover of what is playing, or a small program, which the screen runs in a process
of its own that can draw and do nothing else (screen/src/program.rs).

Everything is checked here before it is kept, and again by the screen. Nothing in a scene is an
address, a path or markup: a picture is named, and only ``add_picture`` brings one in, through
``links.py`` or as bytes. docs/scenes.md is the format for people.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import math
import os
import re
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config
from .errors import LanternError

log = logging.getLogger("lantern.scenes")

MIN_SIDE, MAX_W, MAX_H = 16, 640, 480
MAX_FPS = 15
MAX_RATE = 320 * 240 * MAX_FPS  # canvas pixels a second: a big canvas moves slowly, a small one freely
MAX_LAYERS, MAX_SPRITES, MAX_FRAMES, MAX_SPRITE_SIDE = 40, 32, 24, 64
MAX_CELLS = 60_000     # over every sprite's frames
MAX_PARTICLES = 200    # over every particles layer
MAX_KEYS = 24
MAX_CODE = 16_000
MAX_SAVED, MAX_PICTURES = 20, 24
MAX_PICTURE = 8_000_000  # a phone's photo; the screen scales it
MAX_PICTURES_BYTES = 40_000_000
FAR = 4096             # how far off the canvas anything may be
CRASHES, CRASH_WINDOW_S = 3, 90.0
PICTURE_EXTS = (".jpg", ".png", ".gif", ".webp", ".jpeg")
_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}
MAX_ASIDE_BYTES = 24_000_000
SCHEMA = 1             # the layout of a scene file

PLACES = ("top-left", "top", "top-right", "left", "centre", "right", "bottom-left", "bottom", "bottom-right")
KINDS = ("snow", "rain", "stars", "fireflies", "bubbles", "dust")
LIMITED = ("gameboy", "pico8", "c64", "nes", "mono", "art")
ART_COLOURS = ("art", "art2", "art3")  # the cover's own colours, the strongest first
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}\Z")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"),
          (b"GIF89a", "image/gif"))

HELP = (
    "A scene is what the lock screen shows behind its clock and widgets: pixel art, animation, a wallpaper, the "
    "cover of what is playing, or a program that draws. It is an object: "
    "name (lower-case letters, digits, - and _); canvas [width, height] in canvas pixels (16 to 640 by 16 to 480; "
    "default [160, 120]; it is scaled to fill the screen with hard edges, so fewer pixels means chunkier art; match "
    "the screen's shape, 4:3 on the 320x240 panel); fps (1 to 15, default 10; width x height x fps at most 1152000); "
    "background '#rrggbb'; palette {one character: '#rrggbb'} (up to 64); sprites {name: {frames: [[row, row, ...], "
    "...], fps}} where each row is a string of palette characters and '.' or space is see-through (up to 32 "
    "sprites, 24 frames, 64x64); layers: a list drawn in order, up to 40; clock: false, or {place: "
    + "|".join(PLACES) + ", size: small|normal|large|huge, colour}; widgets: true, false, 'left' or 'right'; shade: 0 "
    "to 0.9, darkens the scene behind the clock and widgets so they can be read. "
    "Every layer has type, and may have x, y (its top left, in canvas pixels), opacity (0 to 1), move {keys: [{t: "
    "seconds, x, y, opacity}, ...], loop: loop|bounce|once, ease: linear|smooth|step} (x and y there are added to "
    "the layer's own), wave {x, y (how far), every_s} for bobbing, and blink {on_s, off_s}. Types: "
    "gradient {colours: 2 to 6, direction: down|right|out, bands: 0 smooth, or 2 to 32 hard steps, dither: bool}; "
    "rect {w, h, colour, radius}; circle {r, colour}; line {x2, y2, colour}; "
    "sprite {sprite, scale 1 to 8, flip, tile: none|x|y|both, scroll {x, y} pixels a second}; "
    "picture {from: 'art' (the cover of what is playing, or was last) or a name from add_picture, w, h, fit: "
    "cover|contain, pixels: 1 to 32 (block size, for a pixel-art look), colours: 0 or 2 to 64, palette: "
    + "|".join(LIMITED) + ", dither: bool, dim: 0 to 1}; "
    "particles {kind: " + "|".join(KINDS) + ", count up to 200, colours, speed 0.1 to 5, size 1 to 4}; "
    "text {text (up to 80 characters, with {time}, {day}, {date}, {title}, {by}), size 1 to 6, colour, align: "
    "left|centre|right}, in an 8x8 pixel font; "
    "program {code}, at most one, for what layers cannot do. "
    "A colour is '#rrggbb', or 'art', 'art2' or 'art3' for colours taken from the cover, so a scene can follow the "
    "music. Use preview_scene to see your work before you show it: you cannot look at the lock screen itself.")

PROGRAM_HELP = (
    "A program layer's code is a Rhai script (much like JavaScript) with fn draw(t, frame), called for each frame, "
    "where t is seconds. It has W and H and can call: clear(colour), px(x, y, colour), rect(x, y, w, h, colour), "
    "circle(x, y, r, colour), line(x1, y1, x2, y2, colour), text(x, y, size, string, colour), rgb(r, g, b), "
    "hsv(h 0 to 360, s, v), rand() (0 to 1), noise(x, y, z) (0 to 1), sin, cos, sqrt, abs, floor, min, max; "
    "hour, minute, second. this is a map that keeps its values between frames (this.x = 1; test with if \"x\" in this). "
    "Division of whole numbers is whole: write 1.0 for decimals, and x.to_int() for an index. It cannot read files, use "
    "the network or see anything else on the desk, and a frame that takes too long stops it.")


class SceneError(LanternError):
    """A scene the desk will not show, and why."""


# -- checking ---------------------------------------------------------------------------------------

def _number(raw: Dict[str, Any], key: str, low: float, high: float, default: Optional[float], where: str) -> float:
    value = raw.get(key, default)
    if value is None:
        raise SceneError(f"{where} needs {key}.")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SceneError(f"{where}: {key} is a number.")
    if not low <= value <= high:
        raise SceneError(f"{where}: {key} is from {low:g} to {high:g}.")
    return round(float(value), 3)


def _whole(raw: Dict[str, Any], key: str, low: int, high: int, default: Optional[int], where: str) -> int:
    value = _number(raw, key, low, high, default, where)
    if value != int(value):
        raise SceneError(f"{where}: {key} is a whole number.")
    return int(value)


def _one_of(raw: Dict[str, Any], key: str, choices: Tuple[str, ...], default: str, where: str) -> str:
    value = raw.get(key, default)
    if value not in choices:
        raise SceneError(f"{where}: {key} is one of {', '.join(choices)}.")
    return value


def _flag(raw: Dict[str, Any], key: str, where: str) -> bool:
    value = raw.get(key, False)
    if not isinstance(value, bool):
        raise SceneError(f"{where}: {key} is true or false.")
    return value


def _colour(value: Any, where: str) -> str:
    if isinstance(value, str) and (value in ART_COLOURS or _HEX.match(value)):
        return value.lower()
    raise SceneError(f"{where} is a colour like '#3fb6ff', or art, art2 or art3 for the cover's colours.")


def _colours(raw: Dict[str, Any], low: int, high: int, default: Optional[List[str]], where: str) -> List[str]:
    value = raw.get("colours", default)
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise SceneError(f"{where}: colours is a list of {low} to {high} colours.")
    return [_colour(c, f"{where}: colours") for c in value]


def _only(raw: Dict[str, Any], allowed: Tuple[str, ...], where: str) -> None:
    """Refuses a field nobody reads: a misspelt one would otherwise be a silent surprise."""
    extra = sorted(set(map(str, raw)) - set(allowed))
    if extra:
        raise SceneError(f"{where} has no {', '.join(extra)[:80]}. It takes: {', '.join(allowed)}.")


def _object(value: Any, where: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise SceneError(f"{where} is an object.")
    return value


def _sprites(raw: Any, palette: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    raw = _object(raw, "sprites")
    if len(raw) > MAX_SPRITES:
        raise SceneError(f"A scene has at most {MAX_SPRITES} sprites.")
    cells = 0
    for name, sprite in raw.items():
        where = f"sprite {str(name)[:40]}"
        if not _NAME.match(str(name)):
            raise SceneError(f"{where}: a name is lower-case letters, digits, - and _.")
        _only(_object(sprite, where), ("frames", "fps"), where)
        frames = sprite.get("frames")
        if not isinstance(frames, list) or not 1 <= len(frames) <= MAX_FRAMES:
            raise SceneError(f"{where}: frames is a list of 1 to {MAX_FRAMES} frames.")
        size = None
        for frame in frames:
            if not (isinstance(frame, list) and 1 <= len(frame) <= MAX_SPRITE_SIDE and all(isinstance(r, str) for r in frame)):
                raise SceneError(f"{where}: a frame is a list of 1 to {MAX_SPRITE_SIDE} rows, each a string.")
            widths = {len(r) for r in frame}
            if len(widths) != 1 or not 1 <= len(frame[0]) <= MAX_SPRITE_SIDE:
                raise SceneError(f"{where}: every row of a frame has the same length, 1 to {MAX_SPRITE_SIDE}.")
            if size not in (None, (len(frame[0]), len(frame))):
                raise SceneError(f"{where}: every frame has the same size.")
            size = (len(frame[0]), len(frame))
            unknown = sorted(set("".join(frame)) - set(palette) - {".", " "})
            if unknown:
                raise SceneError(f"{where} uses {' '.join(unknown[:8])}, which the palette does not have.")
            cells += size[0] * size[1]
        out[str(name)] = {"frames": [list(f) for f in frames], "fps": _number(sprite, "fps", 0, MAX_FPS, 4, where)}
    if cells > MAX_CELLS:
        raise SceneError(f"The sprites have {cells} pixels over all their frames; the most is {MAX_CELLS}.")
    return out


_COMMON = ("type", "x", "y", "opacity", "move", "wave", "blink")
_FIELDS: Dict[str, Tuple[str, ...]] = {
    "gradient": ("w", "h", "colours", "direction", "bands", "dither"),
    "rect": ("w", "h", "colour", "radius"),
    "circle": ("r", "colour"),
    "line": ("x2", "y2", "colour"),
    "sprite": ("sprite", "scale", "flip", "tile", "scroll"),
    "picture": ("from", "w", "h", "fit", "pixels", "colours", "palette", "dither", "dim"),
    "particles": ("kind", "count", "colours", "speed", "size"),
    "text": ("text", "size", "colour", "align"),
    "program": ("code",),
}


def _motion(raw: Dict[str, Any], out: Dict[str, Any], where: str) -> None:
    if raw.get("move") is not None:
        move = _object(raw["move"], f"{where}: move")
        _only(move, ("keys", "loop", "ease"), f"{where}: move")
        keys = move.get("keys")
        if not isinstance(keys, list) or not 2 <= len(keys) <= MAX_KEYS:
            raise SceneError(f"{where}: move.keys is a list of 2 to {MAX_KEYS} points in time.")
        points, last = [], -1.0
        for key in keys:
            _only(_object(key, f"{where}: a key"), ("t", "x", "y", "opacity"), f"{where}: a key")
            point = {"t": _number(key, "t", 0, 3600, None, f"{where}: a key"),
                     "x": _number(key, "x", -FAR, FAR, 0, f"{where}: a key"),
                     "y": _number(key, "y", -FAR, FAR, 0, f"{where}: a key"),
                     "opacity": _number(key, "opacity", 0, 1, 1, f"{where}: a key")}
            if point["t"] <= last:
                raise SceneError(f"{where}: each key's t is later than the one before it.")
            last = point["t"]
            points.append(point)
        out["move"] = {"keys": points, "loop": _one_of(move, "loop", ("loop", "bounce", "once"), "loop", where),
                       "ease": _one_of(move, "ease", ("linear", "smooth", "step"), "linear", where)}
    if raw.get("wave") is not None:
        wave = _object(raw["wave"], f"{where}: wave")
        _only(wave, ("x", "y", "every_s"), f"{where}: wave")
        out["wave"] = {"x": _number(wave, "x", -200, 200, 0, where), "y": _number(wave, "y", -200, 200, 0, where),
                       "every_s": _number(wave, "every_s", 0.2, 600, 4, where)}
    if raw.get("blink") is not None:
        blink = _object(raw["blink"], f"{where}: blink")
        _only(blink, ("on_s", "off_s"), f"{where}: blink")
        # Never faster than three flashes a second: quicker can bring on a seizure.
        out["blink"] = {"on_s": _number(blink, "on_s", 0.2, 600, 1, where),
                        "off_s": _number(blink, "off_s", 0.2, 600, 1, where)}


def _layer(raw: Any, i: int, size: Tuple[int, int], sprites: Dict[str, Any]) -> Dict[str, Any]:
    raw = _object(raw, f"layer {i}")
    kind = raw.get("type")
    if kind not in _FIELDS:
        raise SceneError(f"layer {i}: type is one of {', '.join(_FIELDS)}.")
    where = f"layer {i} ({kind})"
    _only(raw, _COMMON + _FIELDS[kind], where)
    w, h = size
    out: Dict[str, Any] = {"type": kind, "x": _number(raw, "x", -FAR, FAR, 0, where),
                           "y": _number(raw, "y", -FAR, FAR, 0, where),
                           "opacity": _number(raw, "opacity", 0, 1, 1, where)}
    _motion(raw, out, where)
    if kind in ("gradient", "picture"):
        out["w"], out["h"] = _whole(raw, "w", 1, FAR, w, where), _whole(raw, "h", 1, FAR, h, where)
    if kind == "gradient":
        out.update(colours=_colours(raw, 2, 6, None, where), bands=_whole(raw, "bands", 0, 32, 0, where),
                   direction=_one_of(raw, "direction", ("down", "right", "out"), "down", where),
                   dither=_flag(raw, "dither", where))
    elif kind == "rect":
        out.update(w=_whole(raw, "w", 1, FAR, None, where), h=_whole(raw, "h", 1, FAR, None, where),
                   colour=_colour(raw.get("colour"), f"{where}: colour"), radius=_whole(raw, "radius", 0, 240, 0, where))
    elif kind == "circle":
        out.update(r=_number(raw, "r", 0.5, 480, None, where), colour=_colour(raw.get("colour"), f"{where}: colour"))
    elif kind == "line":
        out.update(x2=_number(raw, "x2", -FAR, FAR, None, where), y2=_number(raw, "y2", -FAR, FAR, None, where),
                   colour=_colour(raw.get("colour"), f"{where}: colour"))
    elif kind == "sprite":
        if raw.get("sprite") not in sprites:
            raise SceneError(f"{where}: there is no sprite called {str(raw.get('sprite'))[:40]} in sprites.")
        scroll = _object(raw.get("scroll") or {}, f"{where}: scroll")
        _only(scroll, ("x", "y"), f"{where}: scroll")
        out.update(sprite=raw["sprite"], scale=_whole(raw, "scale", 1, 8, 1, where), flip=_flag(raw, "flip", where),
                   tile=_one_of(raw, "tile", ("none", "x", "y", "both"), "none", where),
                   scroll={k: _number(scroll, k, -400, 400, 0, where) for k in ("x", "y")})
    elif kind == "picture":
        name = str(raw.get("from") or "")
        if not _NAME.match(name):
            raise SceneError(f"{where}: from is 'art', or the name of a picture from add_picture.")
        palette = raw.get("palette")
        if palette is not None and palette not in LIMITED:
            raise SceneError(f"{where}: palette is one of {', '.join(LIMITED)}.")
        colours = _whole(raw, "colours", 0, 64, 0, where)
        if colours == 1:
            raise SceneError(f"{where}: colours is 0 for all of them, or 2 to 64.")
        out.update({"from": name, "fit": _one_of(raw, "fit", ("cover", "contain"), "cover", where),
                    "pixels": _whole(raw, "pixels", 1, 32, 1, where), "colours": colours, "palette": palette,
                    "dither": _flag(raw, "dither", where), "dim": _number(raw, "dim", 0, 1, 0, where)})
    elif kind == "particles":
        out.update(kind=_one_of(raw, "kind", KINDS, "snow", where), count=_whole(raw, "count", 1, MAX_PARTICLES, 40, where),
                   colours=_colours(raw, 1, 6, ["#ffffff"], where), speed=_number(raw, "speed", 0.1, 5, 1, where),
                   size=_whole(raw, "size", 1, 4, 1, where))
    elif kind == "text":
        text = raw.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= 80 or not text.isprintable():
            raise SceneError(f"{where}: text is 1 to 80 characters on one line.")
        out.update(text=text, size=_whole(raw, "size", 1, 6, 1, where),
                   colour=_colour(raw.get("colour", "#ffffff"), f"{where}: colour"),
                   align=_one_of(raw, "align", ("left", "centre", "right"), "left", where))
    elif kind == "program":
        code = raw.get("code")
        if not isinstance(code, str) or not code.strip() or len(code) > MAX_CODE:
            raise SceneError(f"{where}: code is a script of at most {MAX_CODE} characters.")
        if "fn draw" not in code:
            raise SceneError(f"{where}: the script needs fn draw(t, frame).")
        out["code"] = code
    return out


def clean_scene(raw: Any, programs: bool = True) -> Dict[str, Any]:
    """``raw`` as the desk keeps it, with every default filled in, or a SceneError that says what to fix."""
    raw = _object(raw, "scene")
    _only(raw, ("name", "canvas", "fps", "background", "palette", "sprites", "layers", "clock", "widgets", "shade"), "A scene")
    name = str(raw.get("name") or "scene")
    if not _NAME.match(name):
        raise SceneError("A scene's name is lower-case letters, digits, - and _, up to 40.")
    canvas = raw.get("canvas", [160, 120])
    if not (isinstance(canvas, list) and len(canvas) == 2 and all(isinstance(v, int) and not isinstance(v, bool) for v in canvas)
            and MIN_SIDE <= canvas[0] <= MAX_W and MIN_SIDE <= canvas[1] <= MAX_H):
        raise SceneError(f"canvas is [width, height]: {MIN_SIDE} to {MAX_W} by {MIN_SIDE} to {MAX_H}.")
    w, h = canvas
    most = min(MAX_FPS, max(1, MAX_RATE // (w * h)))
    fps = _whole(raw, "fps", 1, MAX_FPS, min(10, most), "The scene")
    if fps > most:
        raise SceneError(f"A {w}x{h} canvas can move at most {most} times a second. Use a smaller canvas or fps.")
    palette = _object(raw.get("palette") or {}, "palette")
    if len(palette) > 64 or not all(isinstance(k, str) and len(k) == 1 and k.isprintable() and k not in ". " for k in palette):
        raise SceneError("palette has up to 64 colours, each named by one character other than '.' and space.")
    palette = {k: _colour(v, f"palette {k}") for k, v in palette.items()}
    sprites = _sprites(raw.get("sprites") or {}, palette)
    layers = raw.get("layers")
    if not isinstance(layers, list) or not 1 <= len(layers) <= MAX_LAYERS:
        raise SceneError(f"layers is a list of 1 to {MAX_LAYERS} layers.")
    layers = [_layer(layer, i, (w, h), sprites) for i, layer in enumerate(layers)]
    if sum(layer["count"] for layer in layers if layer["type"] == "particles") > MAX_PARTICLES:
        raise SceneError(f"A scene has at most {MAX_PARTICLES} particles over all its layers.")
    code = [layer for layer in layers if layer["type"] == "program"]
    if len(code) > 1:
        raise SceneError("A scene has at most one program.")
    if code and not programs:
        raise SceneError("The desk's owner has not allowed programs (programs in hermes_may). Use layers instead.")
    clock = raw.get("clock", {})
    if clock is not False:
        clock = _object({} if clock in (None, True) else clock, "clock")
        _only(clock, ("place", "size", "colour"), "clock")
        clock = {"place": _one_of(clock, "place", PLACES, "left", "clock"),
                 "size": _one_of(clock, "size", ("small", "normal", "large", "huge"), "normal", "clock"),
                 "colour": _colour(clock.get("colour", "#ffffff"), "clock: colour")}
    widgets = raw.get("widgets", True)
    if widgets not in (True, False, "left", "right"):
        raise SceneError("widgets is true, false, 'left' or 'right'.")
    return {"name": name, "canvas": [w, h], "fps": fps, "background": _colour(raw.get("background", "#000000"), "background"),
            "palette": palette, "sprites": sprites, "layers": layers, "clock": clock,
            "widgets": "right" if widgets is True else widgets,
            "shade": _number(raw, "shade", 0, 0.9, 0.25, "The scene")}


def uses_art(scene: Optional[Dict[str, Any]]) -> bool:
    """Whether a scene follows what is playing: its cover, the cover's colours or its words."""
    def inside(value: Any) -> bool:
        if isinstance(value, dict):
            return any(inside(v) for v in value.values())
        if isinstance(value, list):
            return any(inside(v) for v in value)
        return value in ART_COLOURS

    if not scene:
        return False
    looks = {k: v for k, v in scene.items() if k not in ("name", "sprites")}
    return inside(looks) or any(layer["type"] == "text" and ("{title}" in layer["text"] or "{by}" in layer["text"])
                                for layer in scene["layers"])


def pictures_used(scene: Optional[Dict[str, Any]]) -> List[str]:
    return sorted({layer["from"] for layer in (scene or {}).get("layers", ())
                   if layer["type"] == "picture" and layer["from"] != "art"})


def picture_kind(data: bytes) -> str:
    """The type of a picture by its first bytes, or "" for anything else (SVG included)."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for magic, mime in _MAGIC if data.startswith(magic)), "")


# -- keeping them -----------------------------------------------------------------------------------

def scene_of(raw: Any, name: str, programs: bool = True) -> Dict[str, Any]:
    """A scene file's contents, checked. The file's name is the scene's."""
    if not isinstance(raw, dict):
        raise SceneError("A scene is a table.")
    schema = raw.get("schema", SCHEMA)
    if not isinstance(schema, int) or isinstance(schema, bool) or not 1 <= schema <= SCHEMA:
        raise SceneError(f"This Lantern reads scenes of schema {SCHEMA}.")
    if raw.get("name", name) != name:
        raise SceneError(f"A scene's name is its file's: leave name out, or make it {name}.")
    return clean_scene({**{k: v for k, v in raw.items() if k != "schema"}, "name": name}, programs)


def picture_size(data: bytes) -> Optional[Tuple[int, int]]:
    """A PNG's or GIF's size, from its first bytes (the rest need decoding, which the screen does)."""
    if data.startswith(_MAGIC[0][0]) and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:3] == b"GIF" and len(data) >= 10:
        return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    return None


class Scenes:
    """The scenes in ``scenes/`` beside settings.toml, the one on show, and the pictures they use.
    Which one shows is for desk.toml to say (:mod:`.deskfiles`), through :meth:`want`."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None], programs: Callable[[], bool] = lambda: True):
        self.home, self.emit, self.programs = home, emit, programs
        self.saved: Dict[str, Dict[str, Any]] = {}
        self.problems: Dict[str, str] = {}
        self._stamps: Dict[str, Tuple[int, int, int]] = {}
        # A scene that kept stopping the screen, by its file's stamp: not shown again until edited.
        self.blocked: Dict[str, List[int]] = dict((config.read_json(home / "scenes.json", {}) or {}).get("blocked") or {})
        self.name: Optional[str] = None
        self._sent: Any = None
        self._digests: Dict[str, Tuple[Any, str]] = {}
        self._lost: List[float] = []  # when the screen went away with a scene on show
        self.load()

    @property
    def folder(self) -> Path:
        return config.config_dir(self.home) / "scenes"

    @property
    def dir(self) -> Path:
        return config.config_dir(self.home) / "pictures"

    def load(self) -> None:
        """Read the files that changed. One that will not do keeps the scene as it was."""
        now: Dict[str, Tuple[int, int, int]] = {}
        for path in sorted(self.folder.glob("*.toml"))[:MAX_SAVED]:
            if _NAME.match(path.stem):
                try:
                    st = path.stat()
                except OSError:
                    continue
                now[path.stem] = (st.st_mtime_ns, st.st_size, st.st_ino)
        for name in set(self._stamps) - set(now):
            self.saved.pop(name, None)
            self.problems.pop(name, None)
        for name, stamp in now.items():
            if self._stamps.get(name) == stamp:
                continue
            try:
                self.saved[name] = scene_of(tomllib.loads((self.folder / f"{name}.toml").read_text(encoding="utf-8")), name)
                self.problems.pop(name, None)
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, LanternError) as exc:
                self.problems[name] = str(exc)
                log.warning("scenes/%s.toml: %s", name, exc)
        self._stamps = now

    @property
    def current(self) -> Optional[Dict[str, Any]]:
        return self.saved.get(self.name) if self.name else None

    def public(self) -> Optional[Dict[str, Any]]:
        """The scene on show, as the screen gets it: without its program if the owner allows none."""
        scene = self.current
        if scene and not self.programs() and any(la["type"] == "program" for la in scene["layers"]):
            return {**scene, "layers": [la for la in scene["layers"] if la["type"] != "program"]}
        return scene

    def want(self, name: str) -> None:
        """Show the scene called ``name`` ("" or one there is not: the plain lock screen)."""
        if name not in self.saved or (name in self.blocked and list(self._stamps.get(name, ())) == self.blocked[name]):
            name = ""
        if name != self.name:
            self._lost.clear()
        self.name = name or None
        now = self.public()
        if now != self._sent:
            self._sent = now
            self.emit({"type": "scene", "scene": now})

    def screen_lost(self) -> bool:
        """The screen went away. If it keeps doing so with a scene on show, the scene is to blame as
        far as anyone can tell, so it comes down rather than keep the desk from starting. True then."""
        if self.name is None:
            return False
        now = time.monotonic()
        self._lost = [t for t in self._lost if now - t < CRASH_WINDOW_S] + [now]
        if len(self._lost) < CRASHES:
            return False
        log.warning("the screen stopped %d times with the scene %s; taking it down until it is edited", len(self._lost), self.name)
        self.blocked[self.name] = list(self._stamps.get(self.name, ()))
        config.write_private(self.home / "scenes.json", json.dumps({"blocked": self.blocked}) + "\n")
        self.want(self.name)
        return True

    # -- pictures --------------------------------------------------------------------------------

    def file(self, name: str) -> Optional[Path]:
        """The picture called ``name``: NAME.jpg, .png, .gif or .webp, which the owner may drop in too."""
        if not _NAME.match(name):
            return None
        return next((p for p in (self.dir / f"{name}{ext}" for ext in PICTURE_EXTS) if p.is_file()), None)

    def has_picture(self, name: str) -> bool:
        return self.file(name) is not None

    def stamp(self, name: str) -> str:
        """Changes when the picture does, for the screen to fetch it again."""
        path = self.file(name)
        return f"{path.stat().st_mtime_ns:x}" if path else ""

    def users(self, picture: str) -> List[str]:
        return [f"scenes/{n}.toml" for n, s in sorted(self.saved.items()) if picture in pictures_used(s)]

    def pictures_there(self, scene: Dict[str, Any]) -> None:
        missing = [p for p in pictures_used(scene) if not self.has_picture(p)]
        if missing:
            raise SceneError(f"There is no picture called {', '.join(missing)}. Send it with add_picture first.")

    def pictures(self) -> List[Dict[str, Any]]:
        names = sorted({p.stem for p in self.dir.glob("*.*") if p.suffix in PICTURE_EXTS and _NAME.match(p.stem)})
        return [{"name": n, "bytes": path.stat().st_size} for n in names if (path := self.file(n))]

    def add_picture(self, name: str, data: bytes) -> Dict[str, Any]:
        if not _NAME.match(name) or name == "art":
            raise SceneError("A picture's name is lower-case letters, digits, - and _, up to 40, and not art.")
        if len(data) > MAX_PICTURE:
            raise SceneError(f"A picture is at most {MAX_PICTURE // 1_000_000} MB.")
        kind = picture_kind(data)
        if not kind:
            raise SceneError("That is not a PNG, JPEG, GIF or WebP picture.")
        others = [p for p in self.pictures() if p["name"] != name]
        if len(others) >= MAX_PICTURES or sum(p["bytes"] for p in others) + len(data) > MAX_PICTURES_BYTES:
            raise SceneError(f"The desk keeps {MAX_PICTURES} pictures, {MAX_PICTURES_BYTES // 1_000_000} MB in all. "
                             "Take one away with delete_file first.")
        self.dir.mkdir(parents=True, exist_ok=True)
        part = self.dir / f".{name}.part"
        part.write_bytes(data)
        self._set_aside(name)
        part.replace(self.dir / f"{name}{_EXT[kind]}")
        self._picture_changed(name)
        size = picture_size(data)
        return {"name": name, "bytes": len(data), "type": kind, **({"width": size[0], "height": size[1]} if size else {})}

    def remove_picture(self, name: str) -> None:
        self._set_aside(name)
        self._picture_changed(name)

    def _picture_changed(self, name: str) -> None:
        if name in pictures_used(self.current):
            self.emit({"type": "scene", "scene": self.public(), "pictures": [name]})

    # A picture replaced or deleted is set aside for a while under what it holds, so undo can bring it back.

    def _set_aside(self, name: str) -> None:
        path = self.file(name)
        if path is None:
            return
        old = self.dir / ".old"
        old.mkdir(mode=0o700, exist_ok=True)
        kept = old / self.digest(name)
        path.replace(kept)
        os.utime(kept)
        total = 0
        for path in sorted(old.iterdir(), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            total += path.stat().st_size
            if path != kept and total > MAX_ASIDE_BYTES:
                path.unlink()

    def digest(self, name: str) -> str:
        path = self.file(name)
        if path is None:
            return ""
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        if self._digests.get(name, (None, ""))[0] != stamp:
            self._digests[name] = (stamp, hashlib.sha256(path.read_bytes()).hexdigest()[:24])
        return self._digests[name][1]

    def digests(self) -> Dict[str, str]:
        return {p["name"]: self.digest(p["name"]) for p in self.pictures()}

    def aside(self, digest: Optional[str]) -> bool:
        return digest is None or (self.dir / ".old" / digest).is_file() or digest in self.digests().values()

    def bring_back(self, name: str, digest: Optional[str]) -> None:
        """The picture ``name`` as it was: ``digest`` from :meth:`digests`, or None for not there."""
        if digest is None:
            self.remove_picture(name)
            return
        kept = self.dir / ".old" / digest
        source = kept if kept.is_file() else self.file(next(n for n, d in self.digests().items() if d == digest))
        if source is not None:
            self.add_picture(name, source.read_bytes())

    def picture_bytes(self, name: str) -> Tuple[bytes, str]:
        path = self.file(name)
        if path is None or path.stat().st_size > MAX_PICTURE:
            raise SceneError("No such picture.")
        data = path.read_bytes()
        return data, picture_kind(data) or "application/octet-stream"


def decode_picture(text: Any) -> bytes:
    """Base64 (or a data: address) as bytes."""
    if not isinstance(text, str):
        raise SceneError("data is the picture as base64.")
    if text.startswith("data:"):
        text = text.partition(",")[2]
    if len(text) > MAX_PICTURE * 4 // 3 + 8:
        raise SceneError(f"A picture is at most {MAX_PICTURE // 1_000_000} MB.")
    try:
        return base64.b64decode("".join(text.split()), validate=True)
    except (ValueError, binascii.Error):
        raise SceneError("data is not base64.") from None
