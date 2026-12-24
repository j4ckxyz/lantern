"""The desk's look as files: what Hermes and the owner may both edit, and nothing else.

They sit beside settings.toml (``/etc/lantern``) and are plain TOML:

* ``desk.toml``: the scene on the lock screen, the picture behind the chat, and rules that change
  either (or the look) by the time, the day, the date or whether music plays;
* ``scenes/NAME.toml``: scenes (:mod:`.scenes`);
* ``themes/NAME.toml``: looks (:mod:`.theme`);
* ``pictures/NAME.jpg`` (or .png, .gif, .webp): pictures for scenes and the chat's background.

Hermes reaches them only by these names. settings.toml, the sign-ins and the permissions are not
among them, a link to somewhere else is not followed, and a file is checked before it is written, so
what is on the disk always works. A file is replaced whole or not at all.
"""

from __future__ import annotations

import hashlib
import logging
import re
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config, scenes as scenes_mod, theme as theme_mod
from .errors import LanternError

log = logging.getLogger("lantern.files")

DESK = "desk.toml"
SCHEMA = 1
MAX_TEXT = 200_000
MAX_RULES = 12
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_PATH = re.compile(r"^(?:desk\.toml|(scenes|themes)/([a-z0-9][a-z0-9_-]{0,39})\.toml|(pictures)/([a-z0-9][a-z0-9_-]{0,39}))\Z")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d\Z")
_DATE = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\Z")
FITS = ("cover", "contain")
PLAIN: Dict[str, Any] = {"lock": {"scene": ""}, "chat": None, "rules": []}


class FileError(LanternError):
    """A file the desk will not take, and what to do about it."""


# -- TOML out ------------------------------------------------------------------------------------------

def _inline(value: Any) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_key(k)} = {_inline(v)}" for k, v in value.items() if v is not None) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_inline(v) for v in value) + "]"
    if isinstance(value, str) and "\n" in value and "'''" not in value and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", value):
        return f"'''\n{value}'''"
    return config.toml_value(value)


def _key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else config.toml_value(name)


def _frames(frames: List[List[str]]) -> str:
    """A sprite's frames, a row to a line, so that a person can see the picture."""
    out = ",\n".join("  [\n" + "".join(f"    {config.toml_value(row)},\n" for row in rows) + "  ]" for rows in frames)
    return f"[\n{out},\n]"


def dump(value: Dict[str, Any]) -> str:
    """``value`` as TOML a person can read and edit. Checked by reading it back."""
    top, tables = [], []
    for key, v in value.items():
        if v is None:
            continue
        if key == "sprites" and isinstance(v, dict):
            for name, sprite in v.items():
                rest = "".join(f"{_key(k)} = {_inline(x)}\n" for k, x in sprite.items() if k != "frames" and x is not None)
                tables.append(f"[sprites.{_key(name)}]\n{rest}frames = {_frames(sprite['frames'])}\n")
        elif isinstance(v, dict):
            tables.append(f"[{_key(key)}]\n" + "".join(f"{_key(k)} = {_inline(x)}\n" for k, x in v.items() if x is not None))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            tables += [f"[[{_key(key)}]]\n" + "".join(f"{_key(k)} = {_inline(x)}\n" for k, x in row.items() if x is not None)
                       for row in v]
        else:
            top.append(f"{_key(key)} = {_inline(v)}\n")
    text = "".join(top) + "".join("\n" + t for t in tables)
    tomllib.loads(text)
    return text


def _set(text: str, section: str, values: Dict[str, Any]) -> str:
    """``section`` of a TOML text set to ``values`` (one line each), its comments and the rest kept.
    An empty ``values`` takes the section away."""
    lines, out, inside, found = text.splitlines(), [], False, False
    fresh = [f"{_key(k)} = {_inline(v)}" for k, v in values.items() if v is not None]
    for line in lines:
        head = re.match(r"^\s*\[", line)
        if head:
            inside = re.match(rf"^\s*\[\s*{section}\s*\]\s*(#.*)?$", line) is not None
            if inside:
                found = True
                out += [line, *fresh] if values else []
                continue
        if inside and (not values or not (line.strip() == "" or line.lstrip().startswith("#"))):
            continue
        out.append(line)
    if values and not found:
        # Before the first [[rule]], as a table after one would still read well but look odd.
        at = next((i for i, line in enumerate(out) if re.match(r"^\s*\[\[", line)), len(out))
        out[at:at] = ([""] if at and out[at - 1].strip() else []) + [f"[{section}]", *fresh, ""]
    return "\n".join(out).strip("\n") + "\n"


# -- desk.toml ------------------------------------------------------------------------------------------

def _table(raw: Any, where: str, takes: Tuple[str, ...]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise FileError(f"{where} is a table.")
    extra = sorted(set(raw) - set(takes))
    if extra:
        raise FileError(f"{where} has no {', '.join(map(str, extra))[:80]}. It takes {', '.join(takes)}.")
    return raw


def _name(value: Any, where: str) -> str:
    if value == "" or (isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", value)):
        return value
    raise FileError(f"{where} is a name (lower-case letters, digits, - and _), or \"\" for none.")


def clean_background(raw: Any, where: str = "[chat]") -> Optional[Dict[str, Any]]:
    """The picture behind the chat. It is always dimmed enough for the words over it to read."""
    raw = _table(raw, where, ("picture", "fit", "dim", "pixels", "colours", "palette", "dither"))
    picture = _name(raw.get("picture", ""), f"{where} picture")
    if not picture:
        return None
    layer = {"type": "picture", "from": picture, **{k: v for k, v in raw.items() if k != "picture"}}
    layer.setdefault("dim", 0.7)
    try:
        checked = scenes_mod.clean_scene({"name": "chat", "layers": [layer]})["layers"][0]
    except scenes_mod.SceneError as exc:
        raise FileError(f"{where}: {str(exc).partition(': ')[2] or exc}") from None
    if checked["palette"] == "art":
        raise FileError(f"{where} palette: art follows the music, which only a scene does.")
    if checked["dim"] < 0.6:
        raise FileError(f"{where} dim is from 0.6 to 1 behind the chat, so that its words read over any picture. On the "
                        "lock screen, a scene, a picture may be as bright as you like.")
    return {"picture": picture, **{k: checked[k] for k in ("fit", "dim", "pixels", "colours", "palette", "dither")}}


def _when(raw: Any, where: str) -> Dict[str, Any]:
    raw = _table(raw, f"{where} when", ("after", "before", "days", "from", "until", "playing"))
    out: Dict[str, Any] = {}
    for key, pattern, says in (("after", _TIME, "a time like \"18:00\""), ("before", _TIME, "a time like \"07:00\""),
                               ("from", _DATE, "a month and day like \"12-01\""), ("until", _DATE, "a month and day like \"12-31\"")):
        if key in raw:
            if not isinstance(raw[key], str) or not pattern.match(raw[key]):
                raise FileError(f"{where} when: {key} is {says}.")
            out[key] = raw[key]
    if "days" in raw:
        if not isinstance(raw["days"], list) or not raw["days"] or not all(d in DAYS for d in raw["days"]):
            raise FileError(f"{where} when: days is a list from {', '.join(DAYS)}.")
        out["days"] = list(raw["days"])
    if "playing" in raw:
        if not isinstance(raw["playing"], bool):
            raise FileError(f"{where} when: playing is true or false.")
        out["playing"] = raw["playing"]
    if not out:
        raise FileError(f"{where} needs a when, such as when = {{after = \"18:00\", before = \"07:00\"}}.")
    return out


def clean_desk(raw: Any) -> Dict[str, Any]:
    """desk.toml, checked. What it leaves out is the plain desk."""
    raw = _table(raw, DESK, ("schema", "lock", "chat", "rule"))
    schema = raw.get("schema", SCHEMA)
    if not isinstance(schema, int) or isinstance(schema, bool) or not 1 <= schema <= SCHEMA:
        raise FileError(f"{DESK}: this Lantern reads schema {SCHEMA}.")
    lock = _table(raw.get("lock", {}), "[lock]", ("scene",))
    out: Dict[str, Any] = {"lock": {"scene": _name(lock.get("scene", ""), "[lock] scene")},
                           "chat": clean_background(raw["chat"]) if "chat" in raw else None, "rules": []}
    rules = raw.get("rule", [])
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise FileError(f"[[rule]] may be there up to {MAX_RULES} times.")
    for i, rule in enumerate(rules):
        where = f"[[rule]] {i + 1}"
        rule = _table(rule, where, ("when", "scene", "look", "chat"))
        does: Dict[str, Any] = {}
        if "scene" in rule:
            does["scene"] = _name(rule["scene"], f"{where} scene")
        if "look" in rule:
            does["look"] = _name(rule["look"], f"{where} look")
        if "chat" in rule:
            does["chat"] = clean_background(rule["chat"], f"{where} chat")
        if not does:
            raise FileError(f"{where} needs something to change: scene, look or chat.")
        out["rules"].append({"when": _when(rule.get("when", {}), where), **does})
    return out


def _between(now: str, start: Optional[str], end: Optional[str], through: bool) -> bool:
    """Whether ``now`` is from ``start`` to ``end``, which may run past midnight or the new year."""
    low, high = start or "", end or "~"
    late = now <= high if through else now < high
    return (now >= low and late) if low <= high else (now >= low or late)


def holds(when: Dict[str, Any], now: datetime, playing: bool) -> bool:
    if ("after" in when or "before" in when) and not _between(f"{now:%H:%M}", when.get("after"), when.get("before"), False):
        return False
    if ("from" in when or "until" in when) and not _between(f"{now:%m-%d}", when.get("from"), when.get("until"), True):
        return False
    return DAYS[now.weekday()] in when.get("days", DAYS) and when.get("playing", playing) == playing


def effective(desk: Dict[str, Any], now: datetime, playing: bool) -> Dict[str, Any]:
    """What to show: the desk's own, with the first rule that holds and says so over each part."""
    out = {"scene": desk["lock"]["scene"], "look": None, "chat": desk["chat"], "rule": {}}
    for i, rule in enumerate(desk["rules"]):
        if holds(rule["when"], now, playing):
            for part in ("scene", "look", "chat"):
                if part in rule and part not in out["rule"]:
                    out[part], out["rule"][part] = rule[part], i + 1
    return out


# -- the files ------------------------------------------------------------------------------------------

def version(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class DeskFiles:
    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None], scenes: "scenes_mod.Scenes",
                 on_look: Callable[[Optional[str]], None] = lambda name: None):
        self.home, self.emit, self.scenes = home, emit, scenes
        self.on_look = on_look  # told the look a rule wants, or None
        self.playing: Callable[[], bool] = lambda: False
        self.problem = ""
        self.desk: Dict[str, Any] = dict(PLAIN)
        self.now: Dict[str, Any] = effective(self.desk, datetime.now(), False)
        self.background: Optional[Dict[str, Any]] = None
        self._seen: Optional[str] = None
        self.tick()

    @property
    def root(self) -> Path:
        return config.config_dir(self.home)

    # -- what is showing ---------------------------------------------------------------------------------

    def tick(self, now: Optional[datetime] = None) -> None:
        """Read what changed on the disk, and show what the files and the rules say. Often, and cheap."""
        text = self._text(DESK) or ""
        if text != self._seen:
            self._seen = text
            try:
                self.desk, self.problem = clean_desk(tomllib.loads(text)), ""
            except (tomllib.TOMLDecodeError, LanternError) as exc:
                # The last one that worked stays on show; nobody loses their desk to a slip of the pen.
                self.problem = f"{DESK}: {exc}"
                log.warning("%s (the desk goes on as it was)", self.problem)
        self.scenes.load()
        self.now = effective(self.desk, now or datetime.now(), self.playing())
        self.scenes.want(self.now["scene"])
        self.on_look(self.now["look"])
        background = self.with_url(self.now["chat"])
        if background != self.background:
            self.background = background
            self.emit({"type": "background", "background": background})

    def with_url(self, background: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """A background as the screen gets it, or None if its picture is not there (any more)."""
        if not background or not self.scenes.has_picture(background["picture"]):
            return None
        name = background["picture"]
        return {**background, "url": f"/scene/picture/{name}?v={self.scenes.stamp(name)}"}

    def showing(self) -> Dict[str, Any]:
        """For desk_status, with the rule that decided a part, so a change that did not show is no puzzle."""
        out: Dict[str, Any] = {"lock_scene": self.scenes.name or "", "chat_background": (self.background or {}).get("picture", "")}
        if self.now["look"]:
            out["look"] = self.now["look"]
        if self.now["rule"]:
            out["decided_by_rule"] = dict(self.now["rule"])
        if self.problem:
            out["problem"] = self.problem
        return out

    # -- files by name --------------------------------------------------------------------------------------

    def _where(self, path: Any) -> Tuple[str, str, Path]:
        """(kind, name, the file) for a path Hermes gave."""
        m = _PATH.match(path) if isinstance(path, str) else None
        if m is None:
            raise FileError(f"There is no {str(path)[:60]!r} here. The files are desk.toml, scenes/NAME.toml, themes/NAME.toml and "
                            "pictures/NAME (names are lower-case letters, digits, - and _). settings.toml is changed with "
                            "change_settings, and widgets with put_widget.")
        kind, name = (m[1] or m[3] or "desk"), (m[2] or m[4] or "")
        real = (self.scenes.file(name) or self.scenes.dir / name) if kind == "pictures" else self.root / path
        if real.is_symlink() or real.parent.is_symlink():
            raise FileError(f"{path} is a link the owner made to a file elsewhere, so it is theirs to change.")
        return kind, name, real

    def _text(self, path: str) -> Optional[str]:
        try:
            data = (self.root / path).read_bytes()
            return data.decode("utf-8") if len(data) <= MAX_TEXT else None
        except (OSError, UnicodeDecodeError):
            return None

    def paths(self) -> List[str]:
        out = [DESK] if (self.root / DESK).is_file() else []
        for folder in ("scenes", "themes"):
            out += sorted(f"{folder}/{p.name}" for p in (self.root / folder).glob("*.toml") if _PATH.match(f"{folder}/{p.name}"))
        return out

    def texts(self) -> Dict[str, str]:
        return {p: t for p in self.paths() if (t := self._text(p)) is not None}

    def list(self) -> Dict[str, Any]:
        rows = []
        for path in self.paths():
            row: Dict[str, Any] = {"path": path, "bytes": len((self._text(path) or "").encode())}
            stem = Path(path).stem
            problem = self.problem if path == DESK else self.scenes.problems.get(stem, "") if path.startswith("scenes/") else \
                theme_mod.load_look(stem, self.home)[1]
            rows.append({**row, **({"problem": problem} if problem else {})})
        pictures = [{"path": f"pictures/{p['name']}", "bytes": p["bytes"]} for p in self.scenes.pictures()]
        return {"files": rows, "pictures": pictures, "showing": self.showing(),
                "ready_made_looks": list(theme_mod.PRESETS)}

    def read(self, path: Any) -> Dict[str, Any]:
        kind, name, real = self._where(path)
        if kind == "pictures":
            if not real.is_file():
                raise FileError(f"There is no {path}. list_files says which there are.")
            size = scenes_mod.picture_size(real.read_bytes()[:32])
            return {"path": path, "bytes": real.stat().st_size, **({"width": size[0], "height": size[1]} if size else {}),
                    "used_by": self.scenes.users(name) + self._backgrounds_with(name)}
        text = self._text(path)
        if text is None and kind == "themes" and name in theme_mod.PRESETS:
            text = (theme_mod.SHIPPED_DIR / f"{name}.toml").read_text(encoding="utf-8")
            return {"path": path, "text": text, "ready_made": True,
                    "note": "The desk's own. Write a file with this name, or better another, to have your own."}
        if text is None:
            hint = " Write it to begin one; without it the desk is plain." if kind == "desk" else " list_files says which there are."
            raise FileError(f"There is no {path} yet.{hint}")
        return {"path": path, "text": text, "version": version(text)}

    def check(self, path: Any, text: Any, programs: bool) -> Dict[str, Any]:
        """Whether ``text`` would do as ``path``: raises with the reason, and never writes."""
        kind, name, _ = self._where(path)
        if kind == "pictures":
            raise FileError("A picture is sent with add_picture.")
        if not isinstance(text, str) or len(text.encode()) > MAX_TEXT:
            raise FileError(f"text is the whole file as TOML, up to {MAX_TEXT // 1000} KB.")
        try:
            raw = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise FileError(f"{path} is not TOML yet: {exc}.") from None
        if kind == "scenes":
            scene = scenes_mod.scene_of(raw, name, programs)
            self.scenes.pictures_there(scene)
            return scene
        if kind == "themes":
            return theme_mod.look_of(raw)
        desk = clean_desk(raw)
        looks = theme_mod.look_names(self.home)
        for scene_name in {desk["lock"]["scene"], *(r["scene"] for r in desk["rules"] if "scene" in r)} - {""}:
            if scene_name not in self.scenes.saved:
                raise FileError(f"There is no scene called {scene_name}. There are: {', '.join(sorted(self.scenes.saved)) or 'none yet'}.")
        for rule in desk["rules"]:
            if rule.get("look") and rule["look"] not in looks:
                raise FileError(f"There is no look called {rule['look']}. There are: {', '.join(looks)}.")
        for background in [desk["chat"], *(r.get("chat") for r in desk["rules"])]:
            if background and not self.scenes.has_picture(background["picture"]):
                raise FileError(f"There is no picture called {background['picture']}. Send it with add_picture first.")
        return desk

    def write(self, path: str, text: str, programs: bool, was: Optional[str] = None) -> Dict[str, Any]:
        """Check and put ``text`` in place at once. ``was``: the version it was made from."""
        self.check(path, text, programs)
        _, _, real = self._where(path)
        there = self._text(path)
        if there is not None and was != version(there):
            raise FileError(f"{path} is there already{' and has changed since you read it' if was else ''}. read_file gives it and "
                            f"its version; send that version back as was. It is {version(there)} now.")
        self.put(path, text)
        return {"written": path, "version": version(text)}

    def put(self, path: str, text: Optional[str], show: bool = True) -> None:
        """``text`` as the file, or None for no file. Checked already, or as it was before (undo)."""
        kind, name, real = self._where(path)
        if text is None:
            real.unlink(missing_ok=True)
        else:
            if kind == "scenes" and not real.exists() and len(self.scenes.saved) >= scenes_mod.MAX_SAVED:
                raise FileError(f"The desk keeps {scenes_mod.MAX_SAVED} scenes. Take one away with delete_file first.")
            if kind == "themes" and not real.exists() and len(list(real.parent.glob("*.toml"))) >= 40:
                raise FileError("The desk keeps 40 looks. Take one away with delete_file first.")
            real.parent.mkdir(parents=True, exist_ok=True)
            config.write_file(real, text, 0o644)
        if show:
            self.tick()

    def keep_beside(self, path: str) -> None:
        """A copy of someone's own edit, before undo goes over it."""
        _, _, real = self._where(path)
        if real.is_file():
            config.write_file(real.with_name(real.name + ".before-undo"), real.read_text(encoding="utf-8"), 0o644)

    def delete(self, path: Any) -> Dict[str, Any]:
        kind, name, real = self._where(path)
        if not real.is_file():
            raise FileError(f"There is no {path}. list_files says which there are.")
        if kind == "pictures":
            users = self.scenes.users(name) + self._backgrounds_with(name)
            if users:
                raise FileError(f"{users[0]} uses it. Change that first.")
            self.scenes.remove_picture(name)
            return {"deleted": path}
        if kind == "scenes":
            at = [f"[[rule]] {i + 1}" for i, r in enumerate(self.desk["rules"]) if r.get("scene") == name]
            if at:
                raise FileError(f"{DESK} uses it in {', '.join(at)}. Change that first.")
            if self.desk["lock"]["scene"] == name:
                self.set_lock("")
        if kind == "themes":
            at = [f"[[rule]] {i + 1} in {DESK}" for i, r in enumerate(self.desk["rules"]) if r.get("look") == name]
            if config.read_settings_file(config.settings_path(self.home))[0].get("colours") == name:
                at.append("the colours setting")
            if at:
                raise FileError(f"{' and '.join(at)} uses it. Change that first.")
        self.put(path, None)
        return {"deleted": path}

    def _backgrounds_with(self, picture: str) -> List[str]:
        every = [self.desk["chat"], *(r.get("chat") for r in self.desk["rules"])]
        return [DESK] if any(b and b["picture"] == picture for b in every) else []

    # -- the easy ways in --------------------------------------------------------------------------------------

    def set_lock(self, scene: str) -> None:
        if scene and scene not in self.scenes.saved:
            raise FileError(f"There is no scene called {scene[:40]}. There are: {', '.join(sorted(self.scenes.saved)) or 'none yet'}.")
        self.ready()
        self.scenes.blocked.pop(scene, None)  # asked for by name: it gets another go
        self._edit("lock", {"scene": scene})

    def set_scene(self, raw: Dict[str, Any], programs: bool) -> str:
        """Keep a scene Hermes sent as a file, as short as it was sent, and show it. Its name."""
        scene = scenes_mod.clean_scene(raw, programs)
        self.scenes.pictures_there(scene)
        self.ready()
        self.put(f"scenes/{scene['name']}.toml", dump({"schema": scenes_mod.SCHEMA, **{k: v for k, v in raw.items() if k != "name"}}))
        self.set_lock(scene["name"])
        return scene["name"]

    def set_chat(self, background: Optional[Dict[str, Any]]) -> None:
        checked = clean_background(background) if background else None
        if checked and not self.scenes.has_picture(checked["picture"]):
            raise FileError(f"There is no picture called {checked['picture']}. Send it with add_picture first.")
        self.ready()
        self._edit("chat", background if checked and background else {})

    def ready(self) -> None:
        """Whether desk.toml can be changed a line at a time, before anything else is."""
        self._where(DESK)
        if self.problem:
            raise FileError(f"{self.problem}. Put that right first (read_file, then write_file).")

    def _edit(self, section: str, values: Dict[str, Any]) -> None:
        text = self._text(DESK) or f"# What the desk shows (docs/desk-files.md). Hermes edits this file too.\nschema = {SCHEMA}\n"
        new = _set(text, section, values)
        clean_desk(tomllib.loads(new))
        self.put(DESK, new)


def file_problems(home: Path) -> List[str]:
    """What is wrong with desk.toml and the scenes, for lantern config check. Reads, and changes nothing."""
    scenes = scenes_mod.Scenes(home, lambda event: None)
    files = DeskFiles(home, lambda event: None, scenes)
    out = [files.problem] if files.problem else []
    out += [f"scenes/{name}.toml: {why}" for name, why in sorted(scenes.problems.items())]
    if not files.problem and (text := files._text(DESK)):
        try:
            files.check(DESK, text, True)
        except LanternError as exc:
            out.append(f"{DESK}: {exc}")
    return out
