"""Widgets on the desk's lock screen, defined as small JSON blocks.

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
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config
from . import theme as theme_mod
from .errors import LanternError

log = logging.getLogger("lantern.widgets")

TYPES = ("clock", "weather", "stat", "text", "list", "progress", "image", "system")
SIZES = ("small", "wide")
MAX_WIDGETS = 8
MAX_FETCHED = 6
MIN_EVERY_S = 300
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


class WidgetError(LanternError):
    """A widget Hermes sent that the desk cannot show, and why (Hermes reads this and can fix it)."""


def _text(value: Any, field: str, limit: int, required: bool = False) -> str:
    if value is None or value == "":
        if required:
            raise WidgetError(f"{field} is required.")
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise WidgetError(f"{field} must be text.")
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value).strip()
    if len(value) > limit:
        raise WidgetError(f"{field} must be at most {limit} characters.")
    return value


def _number(value: Any, field: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WidgetError(f"{field} must be a number.")
    if not low <= value <= high:
        raise WidgetError(f"{field} must be between {low} and {high}.")
    return float(value)


def clean_data(kind: str, data: Any) -> Dict[str, Any]:
    """The shown values of a widget, checked for its type."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise WidgetError("data must be an object.")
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
        cols, rows = data.get("cols"), data.get("rows")
        for name, value in (("cols", cols), ("rows", rows)):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 64:
                raise WidgetError(f"data.{name} must be a whole number from 1 to 64.")
        if cols * rows > 1024:
            raise WidgetError("data.cols times data.rows must be at most 1024 pixels.")
        colours = data.get("colours")
        if not isinstance(colours, list) or not 1 <= len(colours) <= 16:
            raise WidgetError("data.colours must be a list of 1 to 16 colours like #rrggbb.")
        if not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colours):
            raise WidgetError("data.colours must be colours like #rrggbb.")
        colours = [c.lower() for c in colours]
        cells = data.get("cells")
        if not isinstance(cells, str) or len(cells) != cols * rows:
            raise WidgetError("data.cells must be one character per pixel, each 0-9 or a-f into data.colours.")
        if not re.fullmatch(r"[0-9a-f]+", cells) or any(int(ch, 16) >= len(colours) for ch in cells):
            raise WidgetError("data.cells must be one character per pixel, each 0-9 or a-f into data.colours.")
        out.update(cols=cols, rows=rows, colours=colours, cells=cells)
        if data.get("caption") not in (None, ""):
            out["caption"] = _text(data["caption"], "data.caption", 120)
    elif kind in ("clock", "weather"):
        pass  # computed on the desk
    return out


def clean_widget(raw: Any) -> Dict[str, Any]:
    """One widget as Hermes sent it, checked and normalised. Raises WidgetError saying what is wrong."""
    if not isinstance(raw, dict):
        raise WidgetError("A widget must be an object.")
    wid = str(raw.get("id") or "").strip().lower()
    if not _ID.match(wid):
        raise WidgetError("id must be 1 to 32 lower-case letters, digits, - or _.")
    kind = raw.get("type")
    if kind not in TYPES:
        raise WidgetError(f"type must be one of {', '.join(TYPES)}.")
    w: Dict[str, Any] = {"id": wid, "type": kind, "title": _text(raw.get("title"), "title", 40)}
    size = raw.get("size") or ("wide" if kind in ("list", "image") else "small")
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
        allowed = {"stat": ("value", "unit", "caption"), "text": ("text",), "list": ("items",),
                   "progress": ("value", "caption")}[kind]
        clean_fields = {}
        for key, path in fields.items():
            if key not in allowed:
                raise WidgetError(f"source.fields for a {kind} widget can set: {', '.join(allowed)}.")
            if not isinstance(path, str) or not _PATH.match(path):
                raise WidgetError(f"source.fields.{key} must be a path like current.temperature or items[0].name.")
            clean_fields[key] = path
        every = source.get("every_s", 900)
        if isinstance(every, bool) or not isinstance(every, (int, float)) or every < MIN_EVERY_S:
            raise WidgetError(f"source.every_s must be at least {MIN_EVERY_S} seconds.")
        w["source"] = {"url": url, "fields": clean_fields, "every_s": int(min(every, 86400))}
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
    """The lock screen's widgets: kept in ``widgets.json``, refreshed when they fetch their own data."""

    def __init__(self, home: Path, emit: Callable[[Dict[str, Any]], None],
                 fetch_json: Optional[Callable[[str], Any]] = None):
        self.home, self.emit = home, emit
        self.fetch_json = fetch_json or _fetch_json
        saved = config.read_json(home / "widgets.json", {}) or {}
        self.items: List[Dict[str, Any]] = [w for w in saved.get("widgets") or [] if isinstance(w, dict)]
        self.state: Dict[str, Dict[str, Any]] = {}  # id -> {"updated", "error", "data"} for fetched values
        self.styles: Dict[str, Dict[str, str]] = {}  # the look's colours for widgets, by type or id
        self._task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()
        self._cpu_prev: Optional[tuple] = None

    # -- what Hermes changes ----------------------------------------------------------------

    def set_all(self, widgets: Any) -> List[Dict[str, Any]]:
        if not isinstance(widgets, list):
            raise WidgetError("widgets must be a list.")
        if len(widgets) > MAX_WIDGETS:
            raise WidgetError(f"The lock screen holds at most {MAX_WIDGETS} widgets.")
        clean = []
        for i, raw in enumerate(widgets):
            try:
                clean.append(clean_widget(raw))
            except WidgetError as exc:
                raise WidgetError(f"widgets[{i}]: {exc}") from None
        ids = [w["id"] for w in clean]
        if len(set(ids)) != len(ids):
            raise WidgetError("Each widget needs its own id.")
        self._check_fetch_limit(clean)
        self.items = [dict(w, updated=time.time()) for w in clean]
        self.state = {k: v for k, v in self.state.items() if k in ids}
        self._changed()
        return self.public()

    def upsert(self, raw: Any) -> Dict[str, Any]:
        w = clean_widget(raw)
        items = [x for x in self.items if x["id"] != w["id"]]
        if len(items) >= MAX_WIDGETS:
            raise WidgetError(f"The lock screen holds at most {MAX_WIDGETS} widgets; remove one first.")
        position = next((i for i, x in enumerate(self.items) if x["id"] == w["id"]), len(items))
        items.insert(position, dict(w, updated=time.time()))
        self._check_fetch_limit(items)
        self.items = items
        self.state.pop(w["id"], None)
        self._changed()
        return self._public_one(self.items[position])

    def update_data(self, wid: str, data: Any) -> Dict[str, Any]:
        w = next((x for x in self.items if x["id"] == wid), None)
        if w is None:
            raise WidgetError(f"There is no widget {wid!r}. Add it first.")
        w["data"] = {**w.get("data", {}), **clean_data(w["type"], data)}
        w["updated"] = time.time()
        self._changed(refetch=False)
        return self._public_one(w)

    def remove(self, wid: str) -> bool:
        before = len(self.items)
        self.items = [x for x in self.items if x["id"] != wid]
        self.state.pop(wid, None)
        if len(self.items) != before:
            self._changed(refetch=False)
            return True
        return False

    def _check_fetch_limit(self, items: List[Dict[str, Any]]) -> None:
        if sum(1 for w in items if w.get("source") or w["type"] == "weather") > MAX_FETCHED:
            raise WidgetError(f"At most {MAX_FETCHED} widgets can fetch their own data.")

    # -- what the screen sees ------------------------------------------------------------------

    def restyle(self, styles: Dict[str, Dict[str, str]]) -> None:
        """The look's colours for widgets (by type, then id) changed."""
        if styles != self.styles:
            self.styles = dict(styles)
            self.emit({"type": "widgets", "widgets": self.public()})

    def drop_styles(self) -> None:
        """Take away the colours Hermes gave its widgets (Reset colours, or a look chosen)."""
        if any("style" in w for w in self.items):
            for w in self.items:
                w.pop("style", None)
            self._changed(refetch=False)

    def _public_one(self, w: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: v for k, v in w.items() if k not in ("source", "style")}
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
        if w.get("source"):
            from urllib.parse import urlsplit

            out["from"] = urlsplit(w["source"]["url"]).hostname or ""
        stale = w.get("stale_after_s")
        if stale and time.time() - float(out.get("updated") or 0) > stale:
            out["stale"] = True
        return out

    def public(self) -> List[Dict[str, Any]]:
        return [self._public_one(w) for w in self.items]

    def _changed(self, refetch: bool = True) -> None:
        config.write_private(self.home / "widgets.json", json.dumps({"widgets": self.items}, indent=1) + "\n")
        self.emit({"type": "widgets", "widgets": self.public()})
        if refetch:
            self._wake.set()

    # -- fetching their own data --------------------------------------------------------------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()

    async def refresh(self, force: bool = False) -> None:
        """Fetch what is due (or everything, with ``force``)."""
        now = time.time()
        for w in list(self.items):
            if w["type"] == "system":
                every = SYSTEM_EVERY_S
            elif w["type"] == "weather":
                every = 900
            elif w.get("source"):
                every = w["source"]["every_s"]
            else:
                continue
            st = self.state.get(w["id"]) or {}
            if not force and now - float(st.get("tried") or 0) < every:
                continue
            self.state[w["id"]] = st = {**st, "tried": now}
            try:
                st["data"] = await self._fetch(w)
                st["updated"], st["error"] = time.time(), ""
            except Exception as exc:  # shown on the widget, retried on the next round
                st["error"] = str(exc) if isinstance(exc, LanternError) else "Could not fetch this."
                log.info("widget %s: %s", w["id"], exc)
            self.emit({"type": "widgets", "widgets": self.public()})

    def _system_data(self) -> Dict[str, Any]:
        """This machine's CPU, memory and storage, read from /proc and statvfs."""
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
            wait = SYSTEM_EVERY_S if any(w["type"] == "system" for w in self.items) else 60
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except asyncio.TimeoutError:
                pass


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
