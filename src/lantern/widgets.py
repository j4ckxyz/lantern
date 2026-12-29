"""Widgets on the desk's home screen, defined as small JSON blocks.

Hermes sets them through the desk's MCP tools (``mcp.py``); the screen draws them. A widget is data,
never markup: the screen has a fixed renderer per type, so nothing Hermes sends can run or style
itself. Where the numbers come from is up to the widget:

* **pushed by Hermes**: ``update_widget`` with new ``data`` (an unread count, a list of emails);
* **fetched by the desk**: ``source`` names a public JSON address and which fields to read, and the
  desk polls it itself (no Hermes needed; same guards as link previews: public addresses only,
  small answers, not too often);
* **computed on the desk**: ``clock`` (any time zone), ``weather`` (Open-Meteo, no key needed) and
  ``system`` (this machine's CPU, memory and storage).

A widget::

    {"id": "tokyo", "type": "clock", "title": "Tokyo", "zone": "Asia/Tokyo"}
    {"id": "inbox", "type": "stat", "title": "Inbox", "data": {"value": 4, "unit": "unread"}}
    {"id": "mail", "type": "list", "title": "Email", "data": {"items": [{"text": "Ada", "detail": "Tea?"}]}}
    {"id": "home", "type": "weather", "title": "St Albans", "latitude": 51.75, "longitude": -0.34}
    {"id": "btc", "type": "stat", "title": "Bitcoin", "source": {"url": "https://api.example.com/btc",
        "fields": {"value": "price.gbp"}, "every_s": 900}, "data": {"unit": "GBP"}}

A ``custom`` widget is one Hermes designs itself: its ``layout`` is built from the parts in
``parts.py``, so a new kind of widget needs no change here or on the screen.

**Widget files.** The desk's owner, or any agent with a shell on it, can also keep widgets as files:
``widgets/*.json`` beside settings.toml, one widget each, in the order of their names. They need no
Hermes. They are checked like any other, read again when they change, and come before Hermes's, which
cannot change them. One that is wrong shows what is wrong with it, in its place. docs/widgets.md is
the guide to writing one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, parts
from . import theme as theme_mod
from .errors import LanternError
from .parts import WidgetError
from .parts import number as _number
from .parts import text as _text

log = logging.getLogger("lantern.widgets")

TYPES = ("clock", "weather", "stat", "text", "list", "progress", "image", "system", "custom")
SIZES = ("small", "wide")
MAX_WIDGETS = 8
MAX_FETCHED = 6
MAX_CUSTOM_BYTES = 12_000  # a custom widget's layout and values, as JSON
MIN_EVERY_S = 300
FILE_MIN_EVERY_S = 60  # the owner's own files may ask a little more often
MAX_FILES = 12
FILE_BYTES = 32_000
DAYS = 30              # how many days of a number are kept, for charts over days
DAYS_SAVE_S = 900      # they are written to the card no more often than this, but for a new day
SYSTEM_EVERY_S = 10
SOURCE_BYTES = 256_000
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_PATH = re.compile(r"^[A-Za-z0-9_$-]+(\.[A-Za-z0-9_$-]+|\[\d+\])*$")
WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
               "&current=temperature_2m,weather_code,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min"
               "&timezone=auto&forecast_days=1&temperature_unit={unit}")

# Open-Meteo's WMO weather codes, as words a person reads.
WEATHER_WORDS = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Freezing fog",
                 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
                 61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
                 71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers",
                 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm",
                 96: "Thunderstorm with hail", 99: "Thunderstorm with hail"}


def clean_data(kind: str, data: Any) -> Dict[str, Any]:
    """The shown values of a widget, checked for its type."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise WidgetError("data must be an object.")
    if kind == "custom":
        return parts.clean_values(data)
    out: Dict[str, Any] = {}
    if kind == "stat":
        if "value" in data:
            v = data["value"]
            out["value"] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else _text(v, "data.value", 24)
        for key, limit in (("unit", 16), ("caption", 80)):
            if data.get(key) not in (None, ""):
                out[key] = _text(data[key], f"data.{key}", limit)
        if data.get("trend") not in (None, ""):
            if data["trend"] not in ("up", "down", "flat"):
                raise WidgetError("data.trend must be up, down or flat.")
            out["trend"] = data["trend"]
    elif kind == "text":
        out["text"] = _text(data.get("text"), "data.text", 280)
    elif kind == "list":
        items = data.get("items") or []
        if not isinstance(items, list):
            raise WidgetError("data.items must be a list.")
        if len(items) > 6:
            raise WidgetError("data.items holds at most 6 items.")
        out["items"] = []
        for i, item in enumerate(items):
            if isinstance(item, str):
                item = {"text": item}
            if not isinstance(item, dict):
                raise WidgetError(f"data.items[{i}] must be text or an object.")
            row = {"text": _text(item.get("text"), f"data.items[{i}].text", 80, required=True)}
            if item.get("detail") not in (None, ""):
                row["detail"] = _text(item["detail"], f"data.items[{i}].detail", 80)
            out["items"].append(row)
    elif kind == "progress":
        if "value" in data:
            out["value"] = _number(data["value"], "data.value", 0, 1)
        if data.get("caption") not in (None, ""):
            out["caption"] = _text(data["caption"], "data.caption", 80)
    elif kind == "system":
        if data:
            raise WidgetError("A system widget is filled in by the desk; leave data out.")
    elif kind == "image":
        out.update(parts.pixels(data, "data"))
        if data.get("caption") not in (None, ""):
            out["caption"] = _text(data["caption"], "data.caption", 120)
    elif kind in ("clock", "weather"):
        pass  # computed on the desk
    return out


def _is_path(path: Any) -> bool:
    return isinstance(path, str) and len(path) <= 200 and bool(_PATH.match(path))


def _check_custom(w: Dict[str, Any]) -> None:
    """That a custom widget's values and layout go together, and are not too much for the desk."""
    parts.check_count({**w["data"], **(w.get("source") or {}).get("fields", {})})
    if len(json.dumps([w["layout"], w["data"]])) > MAX_CUSTOM_BYTES:
        raise WidgetError("That is too much for one widget. Make the layout or its data smaller.")
    own = set(w["data"]) | set((w.get("source") or {}).get("fields", {}))
    known = own | {n + parts.TODAY for n in own} | set(parts.DESK_VALUES)
    missing = sorted(parts.names_used(w["layout"]) - known)
    if missing:
        raise WidgetError(f"The layout uses {{{missing[0]}}}, but neither data nor source.fields has {missing[0]!r}.")


def clean_widget(raw: Any, least_every_s: int = MIN_EVERY_S) -> Dict[str, Any]:
    """One widget as it was sent, checked and normalised. Raises WidgetError saying what is wrong."""
    if not isinstance(raw, dict):
        raise WidgetError("A widget must be an object.")
    wid = str(raw.get("id") or "").strip().lower()
    if not _ID.match(wid):
        raise WidgetError("id must be 1 to 32 lower-case letters, digits, - or _.")
    kind = raw.get("type")
    if kind not in TYPES:
        raise WidgetError(f"type must be one of {', '.join(TYPES)}.")
    w: Dict[str, Any] = {"id": wid, "type": kind, "title": _text(raw.get("title"), "title", 40)}
    size = raw.get("size") or ("wide" if kind in ("list", "image", "custom") else "small")
    if size not in SIZES:
        raise WidgetError("size must be small or wide.")
    w["size"] = size
    if kind == "clock":
        zone = _text(raw.get("zone"), "zone", 64, required=True)
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise WidgetError(f"zone {zone!r} is not a time zone (use names like Europe/London or Asia/Tokyo).") from None
        w["zone"] = zone
        w["title"] = w["title"] or zone.split("/")[-1].replace("_", " ")
    if kind == "weather":
        w["latitude"] = _number(raw.get("latitude"), "latitude", -90, 90)
        w["longitude"] = _number(raw.get("longitude"), "longitude", -180, 180)
        units = raw.get("units") or "C"
        if units not in ("C", "F"):
            raise WidgetError("units must be C or F.")
        w["units"] = units
    if kind == "custom":
        w["layout"] = parts.check_layout(raw.get("layout"))
    elif raw.get("layout") is not None:
        raise WidgetError(f"A {kind} widget has its own layout. Use type custom to design one.")
    w["data"] = clean_data(kind, raw.get("data"))
    source = raw.get("source")
    if source is not None:
        if kind in ("clock", "weather", "system"):
            raise WidgetError(f"A {kind} widget gets its own data; leave source out.")
        if not isinstance(source, dict):
            raise WidgetError("source must be an object.")
        if kind == "image":
            raise WidgetError("An image widget is pushed by Hermes; leave source out.")
        url = _text(source.get("url"), "source.url", 500, required=True)
        if not url.startswith("https://"):
            raise WidgetError("source.url must be an https address.")
        fields = source.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise WidgetError("source.fields must map widget fields to paths in the answer, like {\"value\": \"price.gbp\"}.")
        if kind == "custom" and len(fields) > parts.MAX_VALUES:
            raise WidgetError(f"source.fields holds at most {parts.MAX_VALUES} values.")
        allowed = () if kind == "custom" else {"stat": ("value", "unit", "caption"), "text": ("text",), "list": ("items",),
                   "progress": ("value", "caption")}[kind]
        clean_fields = {}
        for key, path in fields.items():
            if kind == "custom":
                clean_fields[key] = parts.clean_field(str(key), path, _is_path)
                continue
            if key not in allowed:
                raise WidgetError(f"source.fields for a {kind} widget can set: {', '.join(allowed)}.")
            if not _is_path(path):
                raise WidgetError(f"source.fields.{key} must be a path like current.temperature or items[0].name.")
            clean_fields[key] = path
        every = source.get("every_s", 900)
        if not parts.is_number(every) or every < least_every_s:
            raise WidgetError(f"source.every_s must be at least {least_every_s} seconds.")
        w["source"] = {"url": url, "fields": clean_fields, "every_s": int(min(every, 86400))}
    if kind == "custom":
        _check_custom(w)
    stale = raw.get("stale_after_s")
    if stale is not None:
        w["stale_after_s"] = int(_number(stale, "stale_after_s", 60, 7 * 86400))
    try:
        style = theme_mod.clean_widget_style(raw.get("style"))
    except theme_mod.ThemeError as exc:
        raise WidgetError(str(exc)) from None
    if style:
        w["style"] = style
    return w


# What a widget file may hold. Hermes's widgets may carry more, unread; a person's typing mistake
# should say so instead.
FILE_KEYS = {"id", "type", "title", "size", "zone", "latitude", "longitude", "units", "layout", "data", "source",
             "stale_after_s", "style", "app"}


def file_id(path: Path) -> str:
    """The id of the widget in a file, from the file's name."""
    return "file-" + (re.sub(r"[^a-z0-9_-]+", "-", path.stem.lower()).strip("-_")[:24] or "widget")


def file_problems(folder: Path) -> List[str]:
    """What is wrong with the widget files, a line each, for ``lantern config check``."""
    out, seen = [], {}
    paths = sorted(p for p in folder.glob("*.json") if not p.name.startswith(".")) if folder.is_dir() else []
    for path in paths[:MAX_FILES]:
        wid = file_id(path)
        if wid in seen:
            out.append(f"{path}: its name is too like {seen[wid]}'s. Rename one.")
            continue
        seen[wid] = path.name
        try:
            _load_file(path)
        except WidgetError as exc:
            out.append(f"{path}: {exc}")
    if len(paths) > MAX_FILES:
        out.append(f"{folder}: only the first {MAX_FILES} widget files are shown.")
    return out


def wrong_file(wid: str, path: Path, why: str) -> Dict[str, Any]:
    """What shows in place of a widget file that cannot be used."""
    log.warning("the widget file %s: %s", path.name, why)
    return {"id": wid, "type": "text", "size": "wide", "title": path.name[:40], "data": {"text": why[:280]},
            "updated": time.time()}


def load_owner_file(path: Path, what: str, clean: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Dict[str, Any]:
    """The widget or app (``what``) in one of the owner's files, checked. Raises WidgetError, whatever is in it."""
    try:
        if path.stat().st_size > FILE_BYTES:
            raise WidgetError(f"It is over {FILE_BYTES // 1000} kB.")
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise WidgetError(f"It must hold one {what}, in {{ }}.")
        return clean(raw)
    except WidgetError:
        raise
    except OSError as exc:
        raise WidgetError(f"{exc.strerror or 'It could not be read'}.") from None
    except UnicodeDecodeError:
        raise WidgetError("It is not UTF-8 text.") from None
    except json.JSONDecodeError as exc:
        raise WidgetError(f"Line {exc.lineno} is not right: {exc.msg}.") from None
    except Exception:  # a number of thousands of digits, brackets without end: the desk still starts
        log.exception("reading the %s file %s", what, path.name)
        raise WidgetError("The desk could not read this. Its log says more.") from None


def known_keys(raw: Dict[str, Any], known: Any, where: str = "") -> None:
    """That a file has only the keys it may: a person's typing mistake should say so."""
    extra = sorted(str(k) for k in set(raw) - set(known))
    if extra:
        raise WidgetError(f"There is no {where}{extra[0][:40]}. It can be: {', '.join(sorted(known))}.")


def _load_file(path: Path) -> Dict[str, Any]:
    def clean(raw: Dict[str, Any]) -> Dict[str, Any]:
        known_keys(raw, FILE_KEYS)
        if isinstance(raw.get("source"), dict):
            known_keys(raw["source"], {"url", "fields", "every_s"}, "source.")
        w = clean_widget({"type": "custom" if "layout" in raw else None, **raw, "id": file_id(path)}, FILE_MIN_EVERY_S)
        if raw.get("app") is not None:  # the mini app a tap on it opens, by its file's name
            if not isinstance(raw["app"], str) or not _ID.match(raw["app"]):
                raise WidgetError("app is the name of an app's file, without .json, such as bedroom-light.")
            w["app"] = raw["app"]
        return w
    return load_owner_file(path, "widget", clean)


def read_file(path: Path) -> Dict[str, Any]:
    """The widget in one of the owner's files. A wrong one is a widget that says what is wrong."""
    try:
        return dict(_load_file(path), updated=time.time())
    except WidgetError as exc:
        return wrong_file(file_id(path), path, str(exc))


def _fetched(w: Dict[str, Any]) -> Dict[str, Any]:
    return (w.get("source") or {}).get("fields", {})


def _own_data(w: Dict[str, Any]) -> Dict[str, Any]:
    """A widget's data without what it fetches: those are only shown until the first answer, and are
    no reading of anything."""
    return {k: v for k, v in w.get("data", {}).items() if k not in _fetched(w)}


def _origin(w: Dict[str, Any], name: str) -> str:
    """Tells one source of a number from another, so that its days start again when it changes. A
    digest, as an address is nobody else's business."""
    if name not in _fetched(w):
        return ""
    return hashlib.sha256(json.dumps([w["source"]["url"], _fetched(w)[name]]).encode()).hexdigest()[:12]


def _read_days(path: Path) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """widget-days.json, with anything that is not as this program writes it left out."""
    def row_ok(row: Any) -> bool:
        try:
            return len(row) == 3 and bool(date.fromisoformat(row[0])) and all(parts.is_number(v) for v in row[1:])
        except (TypeError, ValueError):
            return False

    kept = config.read_json(path, {})
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for wid, names in kept.items() if isinstance(kept, dict) else ():
        for name, entry in names.items() if isinstance(names, dict) else ():
            if isinstance(entry, dict) and isinstance(entry.get("days"), list):
                rows = [row for row in entry["days"] if row_ok(row)][-DAYS:]
                out.setdefault(wid, {})[name] = {"from": entry.get("from"), "days": rows}
    return out


def pick(answer: Any, path: str) -> Any:
    """``current.temperature`` or ``items[0].name`` out of a JSON answer; None when it is not there."""
    value = answer
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            index = int(part[1:-1])
            value = value[index] if isinstance(value, list) and index < len(value) else None
        else:
            value = value.get(part) if isinstance(value, dict) else None
        if value is None:
            return None
    return value


class Widgets:
    """The home screen's widgets: Hermes's, kept in ``widgets.json``, after the owner's files. They are
    refreshed when they fetch their own data."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None],
                 fetch_json: Optional[Callable[[str], Any]] = None):
        self.folder = config.widgets_dir(home)
        self.files: List[Dict[str, Any]] = []  # the owner's, from the files in folder
        self._files_seen: Any = None            # those files, and when each last changed
        # id -> a number's name -> {from: its _origin, days: [day, its first value then, its last], oldest first}
        self.days = _read_days(home / "widget-days.json")
        self._days_saved, self._days_new = time.monotonic(), False
        self.home, self.emit = home, emit
        self.fetch_json = fetch_json or _fetch_json
        saved = config.read_json(home / "widgets.json", {}) or {}
        self.items: List[Dict[str, Any]] = [w for w in saved.get("widgets") or [] if isinstance(w, dict) and _kept(w)]
        self.state: Dict[str, Dict[str, Any]] = {}  # id -> {"updated", "error", "data"} for fetched values
        self.styles: Dict[str, Dict[str, str]] = {}  # the look's colours for widgets, by type or id
        self._task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()
        self._cpu_prev: Optional[tuple] = None
        self._system: Dict[str, Any] = {}    # this machine's numbers, and when they were read: more
        self._system_at = -1e9               # than one widget may show them (monotonic)
        self.desk_values: Dict[str, Any] = {}  # parts.DESK_VALUES, for custom widgets
        self.history: Dict[str, Dict[str, List[float]]] = {}  # id -> a charted number's latest values
        self._sent = ""                      # the widgets as the screen last heard them
        self.read_files()

    # -- the owner's files --------------------------------------------------------------------

    @property
    def all(self) -> List[Dict[str, Any]]:
        return self.files + self.items

    def _look_at_files(self) -> List[Any]:
        """The widget files, and when each last changed."""
        seen: List[Any] = []
        try:
            for path in sorted(self.folder.glob("*.json")):
                if not path.name.startswith(".") and path.is_file():
                    st = path.stat()
                    seen.append((path, st.st_mtime_ns, st.st_size))
        except OSError as exc:
            log.warning("the widget files: %s", exc)
        return seen

    def check_files(self) -> None:
        """If a widget file changed, has the loop read them again now."""
        if self._look_at_files() != self._files_seen:
            self._wake.set()

    def read_files(self) -> bool:
        """Reads the widget files again if any changed. True if so."""
        seen = self._look_at_files()
        if seen == self._files_seen:
            return False
        self._files_seen = seen
        if len(seen) > MAX_FILES:
            log.warning("only the first %d widget files are shown", MAX_FILES)
        before = {w["id"]: {k: v for k, v in w.items() if k != "updated"} for w in self.files}
        self.files = []
        for path, *_ in seen[:MAX_FILES]:
            w = read_file(path)
            if any(x["id"] == w["id"] for x in self.files):
                w = wrong_file(f"file-same-name-{len(self.files)}", path,
                               "Another widget file has the same name, or the same first 24 letters. Rename this one.")
            self.files.append(w)
            if before.get(w["id"]) != {k: v for k, v in w.items() if k != "updated"}:
                self.state.pop(w["id"], None)
                self.history.pop(w["id"], None)
                self._remember(w, {**_own_data(w), **self.desk_values})
        return True

    # -- what Hermes changes ----------------------------------------------------------------

    def set_all(self, widgets: Any) -> List[Dict[str, Any]]:
        if not isinstance(widgets, list):
            raise WidgetError("widgets must be a list.")
        if len(widgets) > MAX_WIDGETS:
            raise WidgetError(f"The home screen holds at most {MAX_WIDGETS} widgets.")
        clean = []
        for i, raw in enumerate(widgets):
            try:
                clean.append(clean_widget(raw))
            except WidgetError as exc:
                raise WidgetError(f"widgets[{i}]: {exc}") from None
        ids = [w["id"] for w in clean]
        self._check_ids(ids)
        if len(set(ids)) != len(ids):
            raise WidgetError("Each widget needs its own id.")
        self._check_fetch_limit(clean)
        self.items = [dict(w, updated=time.time()) for w in clean]
        mine = {w["id"] for w in self.files}
        self.state = {k: v for k, v in self.state.items() if k in ids or k in mine}
        self.history = {k: v for k, v in self.history.items() if k in mine}
        for w in self.items:
            self._remember(w, {**_own_data(w), **self.desk_values})
        self._changed()
        return self.definitions()

    def upsert(self, raw: Any) -> Dict[str, Any]:
        w = clean_widget(raw)
        self._check_ids([w["id"]])
        items = [x for x in self.items if x["id"] != w["id"]]
        if len(items) >= MAX_WIDGETS:
            raise WidgetError(f"The home screen holds at most {MAX_WIDGETS} widgets; remove one first.")
        position = next((i for i, x in enumerate(self.items) if x["id"] == w["id"]), len(items))
        items.insert(position, dict(w, updated=time.time()))
        self._check_fetch_limit(items)
        self.items = items
        self.state.pop(w["id"], None)
        self._remember(w, {**_own_data(w), **self.desk_values})
        self._changed()
        return self.definition(self.items[position])

    def update_data(self, wid: str, data: Any) -> Dict[str, Any]:
        w = next((x for x in self.items if x["id"] == wid), None)
        if w is None:
            raise WidgetError(f"There is no widget {wid!r}. Add it first.")
        new = clean_data(w["type"], data)
        merged = {**w.get("data", {}), **new}
        if w["type"] == "custom":
            _check_custom({**w, "data": merged})
            self._remember(w, new)
        w["data"] = merged
        w["updated"] = time.time()
        self._changed(refetch=False)
        return self.definition(w)

    def remove(self, wid: str) -> bool:
        before = len(self.items)
        self.items = [x for x in self.items if x["id"] != wid]
        self.state.pop(wid, None)
        self.history.pop(wid, None)
        if len(self.items) != before:
            self._changed(refetch=False)
            return True
        return False

    def _remember(self, w: Dict[str, Any], values: Dict[str, Any]) -> None:
        """Keeps the latest values of a number a custom widget draws as a chart (in memory only)."""
        if w["type"] != "custom":
            return
        wanted = parts.charted(w["layout"])
        kept = {k: v for k, v in self.history.get(w["id"], {}).items() if k in wanted}
        for name in wanted:
            if parts.is_number(values.get(name)):
                kept[name] = (kept.get(name, []) + [float(values[name])])[-parts.MAX_POINTS:]
        self.history[w["id"]] = kept
        self._remember_days(w, values)

    def _remember_days(self, w: Dict[str, Any], values: Dict[str, Any]) -> None:
        """Keeps a number's first and last value on each day, over restarts (``widget-days.json``)."""
        today = datetime.now().date().isoformat()
        for name in parts.by_day(w["layout"]):
            value = values.get(name)
            if not parts.is_number(value):
                continue
            entry = self.days.setdefault(w["id"], {}).get(name)
            if entry is None or entry["from"] != _origin(w, name):  # new, or it now comes from elsewhere
                entry = self.days[w["id"]][name] = {"from": _origin(w, name), "days": []}
            rows = entry["days"]
            if rows and rows[-1][0] > today:
                continue  # the clock is behind: a Pi has none of its own until the network tells it
            if rows and rows[-1][0] == today:
                if rows[-1][2] == value:
                    continue
                rows[-1][2] = value
            else:
                rows.append([today, value, value])
                del rows[:-DAYS]
                self._days_saved = -1e9  # a new day is written at once
            self._days_new = True
        if self._days_new and time.monotonic() - self._days_saved >= DAYS_SAVE_S:
            self._save_days()

    def _save_days(self) -> None:
        """Writes the days, without those of numbers nothing shows any more: Hermes's at once, a
        file's once its last is too old for a chart (it may only be being edited)."""
        used = {w["id"]: parts.by_day(w["layout"]) for w in self.all if w["type"] == "custom"}
        oldest = (datetime.now().date() - timedelta(days=DAYS)).isoformat()
        for wid, names in list(self.days.items()):
            for name, entry in list(names.items()):
                recent = wid.startswith("file-") and entry["days"] and entry["days"][-1][0] > oldest
                if name not in used.get(wid, ()) and not recent:
                    del names[name]
            if not names:
                del self.days[wid]
        self._days_saved, self._days_new = time.monotonic(), False
        try:
            config.write_private(self.home / "widget-days.json", json.dumps(self.days) + "\n")
        except OSError as exc:  # a chart's past is not worth a widget
            log.warning("widget-days.json could not be written: %s", exc)

    def _by_day(self, w: Dict[str, Any]) -> tuple:
        """A custom widget's numbers by day, for charts, and how much each has changed today."""
        series, changes = {}, {}
        today = datetime.now().date()
        oldest, yesterday = (today - timedelta(days=DAYS)).isoformat(), (today - timedelta(days=1)).isoformat()
        for name, entry in self.days.get(w["id"], {}).items():
            if entry["from"] != _origin(w, name):
                continue
            rows = [r for r in entry["days"] if oldest < r[0] <= today.isoformat()]
            series[name] = [r[2] for r in rows]
            if rows and rows[-1][0] == today.isoformat():
                # Since yesterday's last value or, if the desk has none, since today's first.
                before = rows[-2][2] if len(rows) > 1 and rows[-2][0] == yesterday else rows[-1][1]
                change = rows[-1][2] - before
                changes[name + parts.TODAY] = ("+" if change > 0 else "") + parts.show(change)
        return series, changes

    def definitions(self) -> List[Dict[str, Any]]:
        """The widgets as Hermes set them. What a custom one fetched is left out: those are someone
        else's words, and Hermes has no need to read them here."""
        return [self.definition(w) for w in self.items]

    def definition(self, w: Dict[str, Any]) -> Dict[str, Any]:
        if w["type"] != "custom":
            return self._public_one(w)
        error = (self.state.get(w["id"]) or {}).get("error")
        return {**w, **({"error": error} if error else {})}

    @staticmethod
    def _check_ids(ids: List[str]) -> None:
        if any(i.startswith("file-") for i in ids):
            raise WidgetError("Ids that start with file- are for the owner's own widget files.")

    def _check_fetch_limit(self, items: List[Dict[str, Any]]) -> None:
        if sum(1 for w in items if w.get("source") or w["type"] == "weather") > MAX_FETCHED:
            raise WidgetError(f"At most {MAX_FETCHED} widgets can fetch their own data.")

    # -- what the screen sees ------------------------------------------------------------------

    def restyle(self, styles: Dict[str, Dict[str, str]]) -> None:
        """The look's colours for widgets (by type, then id) changed."""
        if styles != self.styles:
            self.styles = dict(styles)
            self._tell()

    def drop_styles(self) -> None:
        """Take away the colours Hermes gave its widgets (Reset colours, or a look chosen)."""
        if any("style" in w for w in self.items):
            for w in self.items:
                w.pop("style", None)
            self._changed(refetch=False)

    def _public_one(self, w: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: v for k, v in w.items() if k not in ("source", "style", "layout")}
        # Its colours: the look's for its type, then for it, then the ones Hermes gave it.
        style = {**self.styles.get(w["type"], {}), **self.styles.get(w["id"], {}), **(w.get("style") or {})}
        if style:
            out["style"] = style
        st = self.state.get(w["id"])
        if st:
            out["data"] = {**out.get("data", {}), **st.get("data", {})}
            out["updated"] = st.get("updated", out.get("updated"))
            if st.get("error"):
                out["error"] = st["error"]
        if w["type"] == "custom":  # the screen gets the parts filled in, and nothing to work out
            days, changes = self._by_day(w)
            values = {**changes, **out.pop("data", {}), **self.desk_values}
            out["data"] = {}
            out["parts"] = parts.resolve(w["layout"], values, self.history.get(w["id"], {}), days=days)
        if w.get("source"):
            from urllib.parse import urlsplit

            out["from"] = urlsplit(w["source"]["url"]).hostname or ""
        stale = w.get("stale_after_s")
        if stale and time.time() - float(out.get("updated") or 0) > stale:
            out["stale"] = True
        return out

    def public(self) -> List[Dict[str, Any]]:
        return [self._public_one(w) for w in self.all]

    def _tell(self, always: bool = True) -> None:
        """The screens hear of the widgets as they are now (or, without ``always``, only if a
        word or a number on one is different)."""
        shown = self.public()
        words = json.dumps([{k: v for k, v in w.items() if k != "updated"} for w in shown])
        if always or words != self._sent:
            self.emit({"type": "widgets", "widgets": shown})
        self._sent = words

    def _changed(self, refetch: bool = True) -> None:
        config.write_private(self.home / "widgets.json", json.dumps({"widgets": self.items}, indent=1) + "\n")
        self._tell()
        if refetch:
            self._wake.set()

    # -- fetching their own data --------------------------------------------------------------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
        if self._days_new:
            self._save_days()

    async def refresh(self, force: bool = False) -> None:
        """Fetch what is due (or everything, with ``force``)."""
        now = time.time()
        if self.read_files():
            self._tell()
        custom = [w for w in self.all if w["type"] == "custom"]
        about_desk = [w for w in custom if _about_desk(w)]
        if about_desk and (force or time.monotonic() - self._system_at >= SYSTEM_EVERY_S - 1):
            self.desk_values = await asyncio.get_running_loop().run_in_executor(None, self._desk_values)
            for w in about_desk:
                self._remember(w, self.desk_values)
        if custom:  # clocks, countdowns and the desk's own numbers
            self._tell(always=False)
        for w in self.all:
            if w["type"] == "system":
                every = SYSTEM_EVERY_S
            elif w["type"] == "weather":
                every = 900
            elif w.get("source"):
                every = w["source"]["every_s"]
            else:
                continue
            st = self.state.get(w["id"]) or {}
            if not force and now - float(st.get("tried") or 0) < every - 1:  # the loop's own minute
                continue
            self.state[w["id"]] = st = {**st, "tried": now}
            try:
                st["data"] = await self._fetch(w)
                st["updated"], st["error"] = time.time(), ""
                self._remember(w, st["data"])
            except Exception as exc:  # shown on the widget, retried on the next round
                st["error"] = str(exc) if isinstance(exc, LanternError) else "Could not fetch this."
                log.info("widget %s: %s", w["id"], exc)
            self._tell()

    def _desk_values(self) -> Dict[str, Any]:
        """parts.DESK_VALUES, read from this machine; one it cannot tell is left out."""
        d = self._system_data()
        out = {"desk.cpu": d.get("cpu"), "desk.memory": d.get("memory"), "desk.storage": d.get("storage"),
               "desk.storage_used_gb": d.get("storage_used_gb"), "desk.storage_total_gb": d.get("storage_total_gb"),
               "desk.temperature": _temperature(), "desk.uptime": _uptime()}
        for key in ("used", "total"):
            if f"memory_{key}_mb" in d:
                out[f"desk.memory_{key}_gb"] = round(d[f"memory_{key}_mb"] / 1024, 1)
        return {k: v for k, v in out.items() if v is not None}

    def _system_data(self) -> Dict[str, Any]:
        """This machine's CPU, memory and storage, read from /proc and statvfs. Readings a few
        seconds old are used again: the CPU's is a difference, so two at once would say 0."""
        if time.monotonic() - self._system_at < SYSTEM_EVERY_S / 2:
            return dict(self._system)
        self._system, self._system_at = self._read_system(), time.monotonic()
        return dict(self._system)

    def _read_system(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        times = _cpu_times()
        if times is not None:
            if self._cpu_prev is not None:
                total, idle = times
                p_total, p_idle = self._cpu_prev
                d_total, d_idle = total - p_total, idle - p_idle
                cpu = round(100 * (1 - d_idle / d_total)) if d_total > 0 else 0
            else:
                try:
                    cpu = round(min(100, os.getloadavg()[0] / (os.cpu_count() or 1) * 100))
                except OSError:
                    cpu = 0
            self._cpu_prev = times
            data["cpu"] = max(0, min(100, int(cpu)))
        memory = _memory()
        if memory is not None:
            used_kb, total_kb = memory
            data["memory"] = round(100 * used_kb / total_kb) if total_kb else 0
            data["memory_used_mb"] = round(used_kb / 1024)
            data["memory_total_mb"] = round(total_kb / 1024)
        disk = _disk(self.home)
        if disk is not None:
            used, total = disk
            data["storage"] = round(100 * used / (total or 1))
            data["storage_used_gb"] = round(used / 1024 ** 3, 1)
            data["storage_total_gb"] = round(total / 1024 ** 3, 1)
        return data

    async def _fetch(self, w: Dict[str, Any]) -> Dict[str, Any]:
        loop = asyncio.get_running_loop()
        if w["type"] == "system":
            return await loop.run_in_executor(None, self._system_data)
        if w["type"] == "weather":
            url = WEATHER_URL.format(lat=w["latitude"], lon=w["longitude"],
                                     unit="fahrenheit" if w.get("units") == "F" else "celsius")
            answer = await loop.run_in_executor(None, self.fetch_json, url)
            current = answer.get("current") or {}
            daily = answer.get("daily") or {}
            code = current.get("weather_code")
            first = lambda key: (daily.get(key) or [None])[0]  # noqa: E731
            return {k: v for k, v in {
                "temperature": current.get("temperature_2m"), "wind": current.get("wind_speed_10m"),
                "summary": WEATHER_WORDS.get(code, ""), "code": code,
                "high": first("temperature_2m_max"), "low": first("temperature_2m_min")}.items() if v is not None}
        answer = await loop.run_in_executor(None, self.fetch_json, w["source"]["url"])
        if w["type"] == "custom":
            read = {key: parts.read_field(answer, spec, pick) for key, spec in w["source"]["fields"].items()}
            if all(v is None for v in read.values()):
                raise LanternError("The answer did not have the fields this widget reads.")
            return {k: v for k, v in read.items() if v is not None}
        picked = {key: pick(answer, path) for key, path in w["source"]["fields"].items()}
        if all(v is None for v in picked.values()):
            raise LanternError("The answer did not have the fields this widget reads.")
        return clean_data(w["type"], {k: v for k, v in picked.items() if v is not None})

    async def _loop(self) -> None:
        while True:
            try:
                await self.refresh()
            except Exception:
                log.exception("refreshing widgets failed")
            self._wake.clear()
            wait: float = 60
            if any(w["type"] == "system" or w["type"] == "custom" and _about_desk(w) for w in self.all):
                wait = SYSTEM_EVERY_S
            if any(w["type"] == "custom" and parts.moves_with_the_clock(w["layout"]) for w in self.all):
                wait = min(wait, 60 - time.time() % 60 + 0.05)  # as the minute changes
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except asyncio.TimeoutError:
                pass


def _kept(w: Dict[str, Any]) -> bool:
    """Whether a widget out of widgets.json can still be shown (a custom one's parts may have changed)."""
    if str(w.get("id") or "").startswith("file-"):
        return False  # the owner's files have these ids
    if w.get("type") != "custom":
        return True
    try:
        clean_widget(w)
        return True
    except LanternError as exc:
        log.warning("the widget %s was dropped: %s", w.get("id"), exc)
        return False


def _about_desk(w: Dict[str, Any]) -> bool:
    return any(name in parts.DESK_VALUES for name in parts.names_used(w["layout"]))


def _temperature() -> Optional[float]:
    """The processor's temperature in Celsius, or None where the kernel does not say."""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="ascii") as f:
            return round(int(f.read()) / 1000, 1)
    except (OSError, ValueError):
        return None


def _uptime() -> Optional[str]:
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            minutes = int(float(f.read().split()[0]) // 60)
    except (OSError, ValueError, IndexError):
        return None
    days, hours = minutes // 1440, minutes // 60 % 24
    return f"{days} d {hours} h" if days else f"{hours} h {minutes % 60} min" if hours else f"{minutes} min"


def _cpu_times() -> Optional[tuple]:
    """(total, idle) jiffies from /proc/stat, or None where there is no /proc."""
    try:
        with open("/proc/stat", encoding="ascii") as f:
            parts = f.readline().split()
        if not parts or parts[0] != "cpu":
            return None
        nums = [int(x) for x in parts[1:8]]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        return sum(nums), idle
    except (OSError, ValueError, IndexError):
        return None


def _memory() -> Optional[tuple]:
    """(used kB, total kB) from /proc/meminfo, or None."""
    try:
        info: Dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for row in f:
                key, _, rest = row.partition(":")
                if key in ("MemTotal", "MemAvailable", "MemFree"):
                    info[key] = int(rest.split()[0])
        total = info.get("MemTotal")
        if not total:
            return None
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        return max(0, total - avail), total
    except (OSError, ValueError, IndexError):
        return None


def _disk(path: Path) -> Optional[tuple]:
    """(used bytes, total bytes) of the filesystem holding path, or None."""
    try:
        st = os.statvfs(str(path))
        total = st.f_blocks * st.f_frsize
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        return used, total
    except OSError:
        return None


def _fetch_json(url: str) -> Any:
    from .links import _get

    _final, kind, body = _get(url, SOURCE_BYTES, "application/json")
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise LanternError("That address did not answer with JSON.") from None


def now_in(zone: str) -> str:
    """The time in a zone, for a quick check (the screen draws clocks itself)."""
    return datetime.now(ZoneInfo(zone)).strftime("%H:%M")
