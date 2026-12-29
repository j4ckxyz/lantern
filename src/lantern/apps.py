"""Mini apps: small screens of the desk's own, opened from its home screen, each one a file.

``apps/*.json`` beside settings.toml, one app each, in the order of their names. Like a widget
(``widgets.py``), an app is **data, never a program**: a layout of the parts in ``parts.py``, which an
app may also have buttons and sliders among. What a control does is one of a few things, checked
here and done by the service:

* ``ask``: sends Hermes a message, as if it were typed, and opens Hermes;
* ``set`` and ``add``: change the app's own values, which the desk keeps (``apps.json``);
* ``home_assistant``: asks the owner's Home Assistant for one of its services (``homeassistant.py``).

The screen only ever says which control was worked, and a slider's number. Only the owner's files
make apps: Hermes cannot, and does not see them. docs/apps.md is the guide to writing one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import config, homeassistant, parts, widgets
from . import theme as theme_mod
from .errors import LanternError
from .parts import WidgetError

log = logging.getLogger("lantern.apps")

MAX_APPS = 24
APP_KEYS = {"title", "icon", "layout", "data", "source", "style"}
HA_EVERY_S = 5       # how often an open app looks at Home Assistant, unless its file says otherwise
AFTER_S = (0.3, 1.5)  # and again this long after it asked for something: a lamp takes a moment
KEEP_S = 1.0  # an app's own values are written down this long after they change
_SERVICE = re.compile(r"^[a-z_]{1,40}\.[a-z0-9_]{1,60}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
RESERVED = ("hermes", "settings")  # the desk's own two apps


def app_id(path: Path) -> str:
    """The id of the app in a file, from the file's name."""
    return re.sub(r"[^a-z0-9_-]+", "-", path.stem.lower()).strip("-_")[:32] or "app"


def _action(raw: Any, at: str, slider: bool, data: Dict[str, Any], entity: str) -> Dict[str, Any]:
    """What a control does, checked."""
    kinds = ("ask", "set", "add", "home_assistant")
    if not isinstance(raw, dict) or sum(k in raw for k in kinds) != 1:
        raise WidgetError(f"{at} must have one of {', '.join(kinds)}, such as {{\"ask\": \"What is on today?\"}}.")
    if "ask" in raw:
        widgets.known_keys(raw, {"ask"}, f"{at}.")
        if slider:
            raise WidgetError(f"{at}: a slider cannot ask Hermes something. Use a button.")
        return {"ask": parts.text(raw["ask"], f"{at}.ask", 500, required=True)}
    for kind in ("set", "add"):
        if kind not in raw:
            continue
        widgets.known_keys(raw, {kind}, f"{at}.")
        changes = raw[kind]
        if not isinstance(changes, dict) or not changes:
            raise WidgetError(f"{at}.{kind} must name values, like {{\"count\": 1}}.")
        for name, value in changes.items():
            if not isinstance(data.get(name), (int, float, str)):
                raise WidgetError(f"{at}.{kind}: data has no number or words called {str(name)[:40]!r}.")
            fits = parts.is_number(value) or (kind == "set" and isinstance(value, str) and len(value) <= 280)
            if not fits or (kind == "add" and not parts.is_number(data[name])):
                raise WidgetError(f"{at}.{kind}.{name} must be a number{'' if kind == 'add' else ' or words'}.")
        return {kind: dict(changes)}
    widgets.known_keys(raw, {"home_assistant", "entity", "data"}, f"{at}.")
    service = raw["home_assistant"]
    if not isinstance(service, str) or not _SERVICE.match(service):
        raise WidgetError(f"{at}.home_assistant must be one of its services, such as light.toggle.")
    if service.split(".")[0] not in homeassistant.DOMAINS:
        raise WidgetError(f"{at}: the desk does not work a {service.split('.')[0]}. It can work: "
                          f"{', '.join(homeassistant.DOMAINS)}.")
    target = raw.get("entity", entity)
    if target and not (isinstance(target, str) and homeassistant.ENTITY.match(target)):
        raise WidgetError(f"{at}.entity must be an entity's id, such as light.bedroom.")
    extra = raw.get("data") or {}
    if not isinstance(extra, dict) or len(extra) > 8 or "entity_id" in extra:
        raise WidgetError(f"{at}.data must be up to 8 of the service's own fields, without entity_id.")
    for key, value in extra.items():
        plain = isinstance(value, bool) or parts.is_number(value) or (isinstance(value, str) and len(value) <= 120) or (
            isinstance(value, list) and 0 < len(value) <= 5 and all(parts.is_number(v) for v in value))
        if not isinstance(key, str) or not _KEY.match(key) or not plain:
            raise WidgetError(f"{at}.data.{str(key)[:40]} must be words, a number, true or false, or a few numbers.")
    return {"home_assistant": service, "entity": target or "", "data": dict(extra)}


def clean_app(raw: Dict[str, Any], aid: str) -> Dict[str, Any]:
    """One app as its file has it, checked. Raises WidgetError saying what is wrong."""
    widgets.known_keys(raw, APP_KEYS)
    if aid in RESERVED:
        raise WidgetError(f"The desk has an app called {aid} already. Rename this file.")
    app: Dict[str, Any] = {"id": aid, "title": parts.text(raw.get("title"), "title", 24, required=True)}
    app["icon"] = raw.get("icon") or "star"
    if app["icon"] not in parts.ICONS:
        raise WidgetError(f"icon must be one of {', '.join(parts.ICONS)}.")
    data = parts.clean_values(raw.get("data"))
    source, entity, fields = raw.get("source"), "", {}
    if source is not None:
        if not isinstance(source, dict) or ("url" in source) == ("home_assistant" in source):
            raise WidgetError("source must have url, or home_assistant with an entity's id such as light.bedroom.")
        widgets.known_keys(source, {"url", "home_assistant", "fields", "every_s"}, "source.")
        at_home = "home_assistant" in source
        if at_home:
            entity = source["home_assistant"]
            if not isinstance(entity, str) or not homeassistant.ENTITY.match(entity):
                raise WidgetError("source.home_assistant must be an entity's id, such as light.bedroom.")
        else:
            url = parts.text(source["url"], "source.url", 500, required=True)
            if not url.startswith("https://"):
                raise WidgetError("source.url must be an https address.")
        raw_fields = source.get("fields")
        if not isinstance(raw_fields, dict) or not raw_fields:
            raise WidgetError("source.fields must name what to read, like {\"state\": \"state\"}.")
        fields = {k: parts.clean_field(str(k), v, widgets._is_path) for k, v in raw_fields.items()}
        least = 2 if at_home else widgets.FILE_MIN_EVERY_S
        every = source.get("every_s", HA_EVERY_S if at_home else 900)
        if not parts.is_number(every) or every < least:
            raise WidgetError(f"source.every_s must be at least {least} seconds.")
        app["source"] = {**({"home_assistant": entity} if at_home else {"url": url}),
                         "fields": fields, "every_s": int(min(every, 86400))}
    app["data"] = data
    app["layout"] = parts.check_layout(raw.get("layout"), lambda do, at, slider: _action(do, at, slider, data, entity))
    parts.check_count({**data, **fields})
    if parts.by_day(app["layout"]):
        raise WidgetError("Numbers by day (over: days, and names ending in _today) are for widgets.")
    # What a control does names no values in braces but a slider's own {value}, so it is left out here.
    shown = [{k: v for k, v in p.items() if k != "do"} for p in _flat(app["layout"])]
    missing = sorted(parts.names_used(shown) - set(data) - set(fields) - set(parts.DESK_VALUES))
    if missing:
        raise WidgetError(f"The layout uses {{{missing[0]}}}, but neither data nor source.fields has {missing[0]!r}.")
    try:
        app["style"] = theme_mod.clean_widget_style(raw.get("style"))
    except theme_mod.ThemeError as exc:
        raise WidgetError(str(exc)) from None
    # The screen says which app it means by this, so a file edited meanwhile cannot be worked by its old face.
    app["rev"] = hashlib.sha256(json.dumps(app, sort_keys=True).encode()).hexdigest()[:12]
    return app


def _flat(layout: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [p for part in layout for p in [{k: v for k, v in part.items() if k != "columns"},
                                          *(q for column in part.get("columns", []) for q in column)]]


def load_file(path: Path) -> Dict[str, Any]:
    return widgets.load_owner_file(path, "app", lambda raw: clean_app(raw, app_id(path)))


def file_problems(folder: Path) -> List[str]:
    """What is wrong with the app files, a line each, for ``lantern config check``."""
    out, seen = [], {}
    paths = sorted(p for p in folder.glob("*.json") if not p.name.startswith(".")) if folder.is_dir() else []
    for path in paths[:MAX_APPS]:
        aid = app_id(path)
        if aid in seen:
            out.append(f"{path}: its name is too like {seen[aid]}'s. Rename one.")
            continue
        seen[aid] = path.name
        try:
            load_file(path)
        except WidgetError as exc:
            out.append(f"{path}: {exc}")
    if len(paths) > MAX_APPS:
        out.append(f"{folder}: only the first {MAX_APPS} app files are used.")
    return out


class Apps:
    """The owner's apps, and the one that is open: only that one is kept up to date."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None],
                 ask: Callable[[str, Any], Awaitable[Any]],
                 desk_values: Callable[[], Dict[str, Any]] = dict,
                 fetch_json: Optional[Callable[[str], Any]] = None):
        self.home, self.folder = home, config.apps_dir(home)
        self.emit, self.ask, self.desk_values = emit, ask, desk_values
        self.fetch_json = fetch_json or widgets._fetch_json
        self.items: List[Dict[str, Any]] = []
        self._seen: Any = None
        kept = config.read_json(home / "apps.json", {})
        self.kept: Dict[str, Dict[str, Any]] = {k: v for k, v in kept.items() if isinstance(v, dict)} \
            if isinstance(kept, dict) else {}
        self.open_id = ""
        self._opener: Any = None  # who opened it: an app closes with its screen
        self._fetched: Dict[str, Any] = {}
        self._last: Dict[str, Dict[str, Any]] = {}  # what each app last fetched, to open with
        self._error = ""
        self._history: Dict[str, List[float]] = {}
        self._task: Optional[asyncio.Task] = None
        self._soon = asyncio.Event()
        self._after: List[float] = []
        self._sent = ""
        self._lock = asyncio.Lock()  # one thing asked of Home Assistant at a time, in order
        self._newest: Dict[int, object] = {}
        self._keeping: Optional[asyncio.TimerHandle] = None
        self.read_files()

    # -- the files ----------------------------------------------------------------------------

    def read_files(self) -> bool:
        """Reads the app files again if any changed. True if so."""
        seen = []
        try:
            for path in sorted(self.folder.glob("*.json")):
                if not path.name.startswith(".") and path.is_file():
                    st = path.stat()
                    seen.append((path, st.st_mtime_ns, st.st_size))
        except OSError as exc:
            log.warning("the app files: %s", exc)
        if seen == self._seen:
            return False
        self._seen, items = seen, []
        for path, *_ in seen[:MAX_APPS]:
            aid = app_id(path)
            try:
                if any(a["id"] == aid for a in items):
                    aid = f"same-name-{len(items)}"
                    raise WidgetError("Another app file has the same name. Rename this one.")
                items.append(load_file(path))
            except WidgetError as exc:
                log.warning("the app file %s: %s", path.name, exc)
                items.append({"id": aid if aid not in RESERVED else f"same-name-{len(items)}", "title": path.stem[:24],
                              "icon": "alert", "wrong": f"{path.name}: {exc}"[:400], "rev": ""})
        self.items = items
        return True

    def check_files(self) -> None:
        if not self.read_files():
            return
        self.emit({"type": "apps", "apps": self.public()})
        if self.open_id:
            if self._app(self.open_id) is None:
                self._shut()
                self.emit({"type": "app", "app": None})
            else:
                self.open(self.open_id, self._opener)
                self._last.pop(self.open_id, None)
                self._sent = ""
                self._tell()

    def _app(self, aid: str) -> Optional[Dict[str, Any]]:
        return next((a for a in self.items if a["id"] == aid), None)

    def public(self) -> List[Dict[str, Any]]:
        """The apps, for the home screen."""
        return [{"id": a["id"], "title": a["title"], "icon": a["icon"], **({"style": a["style"]} if a.get("style") else {})}
                for a in self.items]

    # -- the one that is open -----------------------------------------------------------------

    def open(self, aid: str, opener: Any = None) -> Dict[str, Any]:
        app = self._app(aid)
        if app is None:
            raise LanternError("That app is not here any more.")
        self._shut()
        self.open_id, self._opener, self._fetched = aid, opener, dict(self._last.get(aid, {}))
        if app.get("source") or parts.moves_with_the_clock(app.get("layout", [])) or self._about_desk(app):
            self._task = asyncio.ensure_future(self._loop(app["id"]))
        shown = self.shown()
        self._sent = json.dumps(shown)
        return shown

    def close(self, opener: Any = None) -> None:
        """Nobody is looking at it now. With ``opener``, only if it was opened there."""
        if opener is None or opener is self._opener:
            self._shut()

    def _shut(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._task, self.open_id, self._opener = None, "", None
        self._fetched, self._history, self._error, self._sent = {}, {}, "", ""
        self._after, self._newest = [], {}
        self._keep()

    @staticmethod
    def _about_desk(app: Dict[str, Any]) -> bool:
        return any(n in parts.DESK_VALUES for n in parts.names_used(app.get("layout", [])))

    def _values(self, app: Dict[str, Any]) -> Dict[str, Any]:
        kept = {k: v for k, v in self.kept.get(app["id"], {}).items()
                if k in app["data"] and parts.is_number(v) == parts.is_number(app["data"][k])}
        return {**app["data"], **kept, **self._fetched, **self.desk_values()}

    def shown(self) -> Dict[str, Any]:
        """The open app as the screen draws it: every value filled in."""
        app = self._app(self.open_id)
        assert app is not None
        out = {"id": app["id"], "rev": app["rev"], "title": app["title"], "icon": app["icon"]}
        if app.get("style"):
            out["style"] = app["style"]
        if app.get("wrong"):
            return {**out, "parts": [{"type": "text", "text": app["wrong"][:280], "tone": "warn"}]}
        out["parts"] = parts.resolve(app["layout"], self._values(app), self._history)
        if self._error:
            out["error"] = self._error
        return out

    def _tell(self) -> None:
        if not self.open_id:
            return
        shown = self.shown()
        words = json.dumps(shown)
        if words != self._sent:
            self._sent = words
            self.emit({"type": "app", "app": shown})

    async def _loop(self, aid: str) -> None:
        due = 0.0
        while self.open_id == aid:
            app = self._app(aid) or {}
            source = app.get("source")
            if source and time.monotonic() >= due:
                await self._refresh(app)
                due = time.monotonic() + source["every_s"]
            self._tell()
            wait = max(0.05, due - time.monotonic()) if source else 10.0
            if parts.moves_with_the_clock(app.get("layout", [])):
                wait = min(wait, 60 - time.time() % 60 + 0.05)
            if self._about_desk(app):
                wait = min(wait, 10.0)
            if self._after:
                wait = min(wait, max(0.05, self._after[0] - time.monotonic()))
            self._soon.clear()
            try:
                await asyncio.wait_for(self._soon.wait(), wait)
            except asyncio.TimeoutError:
                pass
            now = time.monotonic()
            if self._after and now >= self._after[0]:
                self._after = [t for t in self._after if t > now]
                due = 0.0

    async def _refresh(self, app: Dict[str, Any]) -> None:
        source, loop = app["source"], asyncio.get_running_loop()
        try:
            if "url" in source:
                answer = await loop.run_in_executor(None, self.fetch_json, source["url"])
            else:
                there = homeassistant.HomeAssistant.saved(self.home)
                answer = await loop.run_in_executor(None, there.state, source["home_assistant"])
                if answer.get("state") == "unavailable":
                    raise LanternError("Home Assistant cannot reach it.")
            read = {k: parts.read_field(answer, spec, widgets.pick) for k, spec in source["fields"].items()}
            if self.open_id != app["id"]:
                return
            self._fetched, self._error = {k: v for k, v in read.items() if v is not None}, ""
            self._last[app["id"]] = self._fetched
            for name in parts.charted(app["layout"]):
                if parts.is_number(self._fetched.get(name)):
                    self._history[name] = (self._history.get(name, []) + [float(self._fetched[name])])[-parts.MAX_POINTS:]
        except Exception as exc:  # shown in the app, and tried again
            if self.open_id == app["id"]:
                self._error = str(exc) if isinstance(exc, LanternError) else "Could not fetch this."
            log.info("app %s: %s", app["id"], exc)

    # -- its controls -------------------------------------------------------------------------

    async def do(self, aid: str, rev: str, control: Any, value: Any = None, by: Any = None) -> Dict[str, Any]:
        """Someone worked a control of the open app. ``{"open": "hermes"}`` when Hermes was asked something."""
        app = self._app(aid)
        if app is None or aid != self.open_id or app["rev"] != rev or app.get("wrong"):
            raise LanternError("That app changed. Open it again.")
        found = parts.controls(app["layout"])
        if isinstance(control, bool) or not isinstance(control, int) or not 0 <= control < len(found):
            raise LanternError("That app has no such control.")
        part = found[control]
        if part["type"] == "slider":
            if not parts.is_number(value):
                raise LanternError("A slider needs a number.")
            steps = round((min(part["max"], max(part["min"], value)) - part["min"]) / part["step"])
            value = round(min(part["max"], part["min"] + steps * part["step"]), 6)
            value = int(value) if value == int(value) else value
        do = part["do"]
        if "ask" in do:
            await self.ask(do["ask"], by)
            return {"open": "hermes"}
        if "home_assistant" in do:
            return await self._call(app, control, part["type"] == "slider", do, value)
        kept = self.kept.setdefault(aid, {})
        now = self._values(app)
        for name, change in do.get("set", {}).items():
            kept[name] = value if change == "{value}" else change
        for name, change in do.get("add", {}).items():
            kept[name] = round(min(1e12, max(-1e12, now[name] + change)), 6)
        self._tell()
        if self._keeping is None:
            self._keeping = asyncio.get_running_loop().call_later(KEEP_S, self._keep)
        return {}

    def _keep(self) -> None:
        """Writes the apps' own values down: after the screen has them, as an SD card takes its time, and once
        for all that a slider or a run of presses changed."""
        if self._keeping is not None:
            self._keeping.cancel()
            self._keeping = None
            try:
                config.write_private(self.home / "apps.json", json.dumps(self.kept, indent=1) + "\n")
            except OSError as exc:
                log.warning("the apps' own values were not kept: %s", exc)

    async def _call(self, app: Dict[str, Any], control: int, slider: bool, do: Dict[str, Any], value: Any) -> Dict[str, Any]:
        there = homeassistant.HomeAssistant.saved(self.home)
        mine = self._newest[control] = object()
        async with self._lock:
            if slider and self._newest.get(control) is not mine:
                return {}  # the slider has moved on since: only where it is now matters
            data = {k: value if v == "{value}" else v for k, v in do["data"].items()}
            await asyncio.get_running_loop().run_in_executor(None, there.call, do["home_assistant"], do["entity"], data)
        if self.open_id == app["id"]:
            now = time.monotonic()
            self._after = [now + s for s in AFTER_S]
            self._soon.set()
        return {}
