"""The parts Hermes builds a ``custom`` widget from: a small closed set, checked here.

A layout is **data, never a program**: a list of parts, each with fixed fields, that the native
screen has one drawing for (``screen/src/parts.rs``, ``screen/ui/widget-parts.slint``). There is no
markup, no code, no address and no file path in one, and nothing here evaluates anything.

Words and numbers in a part may name a value in braces, and the service fills it in before the
screen sees it:

* ``{temp}``: one of the widget's own values (its ``data``, pushed by Hermes or fetched by the
  widget's ``source``); ``{temp:1}`` shows a number to one decimal place;
* ``{desk.cpu}``: something about this computer, from ``DESK_VALUES`` and nothing else.

``check_layout`` refuses what the desk cannot show, saying why, so Hermes can put it right;
``resolve`` turns a checked layout and its values into what the screen draws.
"""

from __future__ import annotations

import itertools
import re
import time
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Set
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import LanternError

MAX_PARTS = 6          # down a widget
MAX_COLUMNS = 3
MAX_COLUMN_PARTS = 3
MAX_ITEMS = 6
MAX_POINTS = 48        # in a chart, and how many past values of a number the desk remembers
MAX_VALUES = 24        # named values in a widget's data
TONES = ("normal", "muted", "accent", "good", "warn", "bad")
TEXT_SIZES = ("small", "normal", "large")
CHARTS = ("line", "bars")
TRENDS = ("up", "down", "flat")
CHART_OVER = ("readings", "days")  # a single number's chart: its latest readings, or its last on each day
TODAY = "_today"       # {followers_today}: how much the number called followers has changed today
# Drawn by the native screen (icon_path in screen/src/parts.rs); a test keeps the two in step.
ICONS = ("alert", "battery", "bell", "bin", "bolt", "book", "calendar", "car", "chart", "check", "clock", "cloud",
         "cpu", "cross", "disk", "drop", "heart", "home", "info", "mail", "memory", "moon", "music", "parcel", "person",
         "pin", "rain", "snow", "star", "sun", "thermometer", "train",
         "bulb", "chat", "minus", "play", "plus", "power", "sliders", "wifi")
# Everything a widget may say about this computer. Nothing that names it, places it on a network
# or reads a file someone chose: add to this list with care.
DESK_VALUES = {
    "desk.cpu": "processor use, percent",
    "desk.memory": "memory in use, percent",
    "desk.memory_used_gb": "memory in use, GB",
    "desk.memory_total_gb": "memory fitted, GB",
    "desk.storage": "storage in use, percent",
    "desk.storage_used_gb": "storage in use, GB",
    "desk.storage_total_gb": "storage fitted, GB",
    "desk.temperature": "processor temperature, Celsius",
    "desk.uptime": "time since it started, as words",
}
# In braces a name may be longer, as it may end in _today.
VALUE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_NAMED = re.compile(r"\{([a-z][a-z0-9_]{0,29}|desk\.[a-z_]{1,24})(?::([0-4]))?\}")


class WidgetError(LanternError):
    """A widget Hermes sent that the desk cannot show, and why (Hermes reads this and can fix it)."""


def text(value: Any, field: str, limit: int, required: bool = False) -> str:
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


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e15


def number(value: Any, field: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WidgetError(f"{field} must be a number.")
    if not low <= value <= high:
        raise WidgetError(f"{field} must be between {low} and {high}.")
    return float(value)


def pixels(data: Dict[str, Any], field: str) -> Dict[str, Any]:
    """A tiny picture as a grid of palette colours: nothing is fetched and nothing is decoded."""
    cols, rows = data.get("cols"), data.get("rows")
    for name, value in (("cols", cols), ("rows", rows)):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 64:
            raise WidgetError(f"{field}.{name} must be a whole number from 1 to 64.")
    if cols * rows > 1024:
        raise WidgetError(f"{field}.cols times {field}.rows must be at most 1024 pixels.")
    colours = data.get("colours")
    if not isinstance(colours, list) or not 1 <= len(colours) <= 16:
        raise WidgetError(f"{field}.colours must be a list of 1 to 16 colours like #rrggbb.")
    if not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colours):
        raise WidgetError(f"{field}.colours must be colours like #rrggbb.")
    cells = data.get("cells")
    if (not isinstance(cells, str) or len(cells) != cols * rows or not re.fullmatch(r"[0-9a-f]+", cells)
            or any(int(ch, 16) >= len(colours) for ch in cells)):
        raise WidgetError(f"{field}.cells must be one character per pixel, each 0-9 or a-f into {field}.colours.")
    return {"cols": cols, "rows": rows, "colours": [c.lower() for c in colours], "cells": cells}


# -- values ------------------------------------------------------------------------------------------

def clean_items(raw: Any, field: str) -> List[Dict[str, str]]:
    if not isinstance(raw, list):
        raise WidgetError(f"{field} must be a list.")
    if len(raw) > MAX_ITEMS:
        raise WidgetError(f"{field} holds at most {MAX_ITEMS} items.")
    out = []
    for i, item in enumerate(raw):
        item = {"text": item} if isinstance(item, str) else item
        if not isinstance(item, dict):
            raise WidgetError(f"{field}[{i}] must be text or an object.")
        row = {"text": text(item.get("text"), f"{field}[{i}].text", 80, required=True)}
        for key, limit in (("detail", 80), ("meta", 16)):
            if item.get(key) not in (None, ""):
                row[key] = text(item[key], f"{field}[{i}].{key}", limit)
        out.append(row)
    return out


def clean_values(raw: Any) -> Dict[str, Any]:
    """A custom widget's ``data``: named words, numbers, lists of numbers (a chart) or lists of items."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise WidgetError("data must be an object.")
    out: Dict[str, Any] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not VALUE_NAME.match(name):
            raise WidgetError(f"data: {str(name)[:40]!r} is not a name (a lower-case letter, then up to 23 letters, digits or _).")
        field = f"data.{name}"
        if value is None:
            continue
        if is_number(value):
            out[name] = value
        elif isinstance(value, str):
            out[name] = text(value, field, 280)
        elif isinstance(value, list) and value and all(is_number(v) for v in value):
            if len(value) > MAX_POINTS:
                raise WidgetError(f"{field} holds at most {MAX_POINTS} numbers.")
            out[name] = list(value)
        elif isinstance(value, list):
            out[name] = clean_items(value, field)
        else:
            raise WidgetError(f"{field} must be text, a number, a list of numbers, or a list of {{text, detail, meta}}.")
    return out


def check_count(values: Dict[str, Any]) -> None:
    if len(values) > MAX_VALUES:
        raise WidgetError(f"data holds at most {MAX_VALUES} values.")


def clean_field(name: str, spec: Any, path_ok: Callable[[Any], bool]) -> Any:
    """One of a custom widget's ``source.fields``: a path, or how to read a list out of the answer."""
    field = f"source.fields.{name}"
    if not VALUE_NAME.match(name):
        raise WidgetError(f"source.fields: {name[:40]!r} is not a name (a lower-case letter, then up to 23 letters, digits or _).")
    if path_ok(spec):
        return spec
    if not isinstance(spec, dict):
        raise WidgetError(f"{field} must be a path like current.temperature, or {{path, text, detail, meta}} or "
                          "{path, number} to read a list.")
    keys = {"path", "text", "detail", "meta", "number"}
    if set(spec) - keys or not path_ok(spec.get("path")) or ("text" in spec) == ("number" in spec):
        raise WidgetError(f"{field} reads a list with path, and either text (with detail and meta if you like) or "
                          "number, each a path inside one item.")
    if not all(path_ok(v) for v in spec.values()):
        raise WidgetError(f"{field}: each value must be a path like name or price.gbp.")
    return dict(spec)


def _short(value: Any, limit: int) -> str:
    """Words out of someone else's answer: cut to fit, never refused for being long."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if is_number(value):
        return show(value)
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def read_field(answer: Any, spec: Any, pick: Callable[[Any, str], Any]) -> Any:
    """A value for one of ``source.fields``, or None when the answer has nothing usable there."""
    if isinstance(spec, str):
        value = pick(answer, spec)
        if is_number(value):
            return value
        if isinstance(value, list):
            if value and all(is_number(v) for v in value[:MAX_POINTS]):
                return value[:MAX_POINTS]
            return [{"text": _short(v, 80)} for v in value[:MAX_ITEMS] if _short(v, 80)]
        return _short(value, 280) or None
    rows = pick(answer, spec["path"])
    if not isinstance(rows, list):
        return None
    if "number" in spec:
        found = [pick(row, spec["number"]) for row in rows[:MAX_POINTS]]
        return [v for v in found if is_number(v)] or None
    out = []
    for row in rows[:MAX_ITEMS]:
        item = {key: _short(pick(row, spec[key]), limit)
                for key, limit in (("text", 80), ("detail", 80), ("meta", 16)) if key in spec}
        if item["text"]:
            out.append({k: v for k, v in item.items() if v})
    return out


def is_on(value: Any) -> bool:
    """Whether a value says that something is on: a light's state, a yes, a number that is not 0."""
    if is_number(value):
        return value != 0
    return isinstance(value, str) and value.strip().lower() in ("on", "yes", "true", "open", "playing", "home")


def controls(layout: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A mini app's buttons and sliders, in the order the screen numbers them."""
    return [p for part in layout for p in [part, *(q for column in part.get("columns", []) for q in column)]
            if p["type"] in _CONTROLS]


def show(value: Any, places: Optional[int] = None) -> str:
    """A value as a person reads it: 1,234 and 7.5, not 1234.0 or 7.4999."""
    if is_number(value):
        if places is not None:
            return f"{value:,.{places}f}"
        rounded = round(float(value), 0 if abs(value) >= 1000 else 1 if abs(value) >= 10 else 2)
        return f"{rounded:,.2f}".rstrip("0").rstrip(".")
    return value if isinstance(value, str) else ""


# -- layouts -----------------------------------------------------------------------------------------

_FIELDS = {
    "text": {"text", "tone", "size", "icon"},
    "stat": {"value", "unit", "caption", "trend", "tone", "icon", "warn_at", "bad_at"},
    "progress": {"value", "max", "label", "note", "tone", "warn_at", "bad_at"},
    "chart": {"values", "kind", "low", "high", "caption", "tone", "over"},
    "list": {"items", "empty"},
    "pixels": {"cols", "rows", "colours", "cells"},
    "clock": {"zone", "caption"},
    "countdown": {"until", "caption", "done", "icon"},
    "divider": set(),
    "columns": {"columns"},
}
PART_TYPES = tuple(_FIELDS)
# What a person can work, in a mini app only (apps.py): never on a widget, which anyone passing can touch.
_CONTROLS = {
    "button": {"label", "icon", "tone", "on", "do"},
    "slider": {"value", "min", "max", "step", "label", "unit", "tone", "do"},
}
# Checks what a control does: (its do, where it is, whether it is a slider) -> the same, checked
Doing = Callable[[Any, str, bool], Dict[str, Any]]


def _names(value: Any) -> Set[str]:
    if isinstance(value, str):
        return {m.group(1) for m in _NAMED.finditer(value)}
    if isinstance(value, dict):
        return {n for v in value.values() for n in _names(v)}
    if isinstance(value, list):
        return {n for v in value for n in _names(v)}
    return set()


def names_used(layout: Any) -> Set[str]:
    """Every value a layout names, its own and the desk's."""
    return _names(layout)


def _whole(value: Any) -> Optional[str]:
    """The name in ``"{name}"`` when that is all there is."""
    match = _NAMED.fullmatch(value.strip()) if isinstance(value, str) else None
    return match.group(1) if match else None


def _number_or_name(value: Any, field: str) -> Any:
    if is_number(value):
        return value
    if _whole(value):
        return value.strip()
    raise WidgetError(f"{field} must be a number, or a value's name in braces such as \"{{temp}}\".")


def check_layout(raw: Any, doing: Optional[Doing] = None) -> List[Dict[str, Any]]:
    """A layout as Hermes sent it, checked. Raises WidgetError saying which part is wrong, and how.
    With ``doing`` it is a mini app's, and may have buttons and sliders."""
    if not isinstance(raw, list) or not raw:
        raise WidgetError("layout must be a list of parts, such as [{\"type\": \"stat\", \"value\": \"{temp}\"}].")
    if len(raw) > MAX_PARTS:
        raise WidgetError(f"layout holds at most {MAX_PARTS} parts.")
    layout = [_part(p, f"layout[{i}]", doing=doing) for i, p in enumerate(raw)]
    unknown = sorted(n for n in names_used(layout) if n.startswith("desk.") and n not in DESK_VALUES)
    if unknown:
        raise WidgetError(f"The desk has no value {unknown[0]!r}. It has: {', '.join(DESK_VALUES)}.")
    return layout


def _part(raw: Any, at: str, inside: bool = False, doing: Optional[Doing] = None) -> Dict[str, Any]:
    known = {**_FIELDS, **_CONTROLS} if doing else _FIELDS
    if not isinstance(raw, dict):
        raise WidgetError(f"{at} must be an object with a type.")
    kind = raw.get("type")
    if kind not in known:
        raise WidgetError(f"{at}.type must be one of {', '.join(known)}.")
    if inside and kind in ("columns", "list"):
        raise WidgetError(f"{at}: a {kind} part cannot go inside columns.")
    extra = sorted(str(k) for k in set(raw) - known[kind] - {"type"})
    if extra:
        takes = ", ".join(sorted(known[kind])) or "nothing else"
        raise WidgetError(f"{at}: a {kind} part has no {extra[0][:40]!r}. It takes: {takes}.")
    out: Dict[str, Any] = {"type": kind}

    def words(key: str, limit: int, required: bool = False) -> None:
        value = text(raw.get(key), f"{at}.{key}", limit * 4, required)
        if len(_NAMED.sub("000000", value)) > limit:  # a value's name is longer than what it shows
            raise WidgetError(f"{at}.{key} must be at most {limit} characters.")
        if value:
            out[key] = value

    def choice(key: str, options: Any) -> None:
        if raw.get(key) in (None, ""):
            return
        if raw[key] not in options:
            raise WidgetError(f"{at}.{key} must be one of {', '.join(options)}.")
        out[key] = raw[key]

    def numbers(*keys: str) -> None:
        for key in keys:
            if raw.get(key) is not None:
                out[key] = _number_or_name(raw[key], f"{at}.{key}")

    if "tone" in known[kind]:
        choice("tone", TONES)
    if "icon" in known[kind]:
        choice("icon", ICONS)
    if kind == "text":
        words("text", 280, required=True)
        choice("size", TEXT_SIZES)
    elif kind == "stat":
        if is_number(raw.get("value")):
            out["value"] = raw["value"]
        else:
            words("value", 40, required=True)
        words("unit", 24)
        words("caption", 80)
        if _whole(raw.get("trend")):
            out["trend"] = raw["trend"].strip()
        else:
            choice("trend", TRENDS)
        numbers("warn_at", "bad_at")
    elif kind == "progress":
        out["value"] = _number_or_name(raw.get("value"), f"{at}.value")
        numbers("max", "warn_at", "bad_at")
        if is_number(out.get("max")) and out["max"] <= 0:
            raise WidgetError(f"{at}.max must be more than 0.")
        words("label", 40)
        words("note", 40)
    elif kind == "chart":
        values = raw.get("values")
        if isinstance(values, list) and values and all(is_number(v) for v in values):
            if len(values) > MAX_POINTS:
                raise WidgetError(f"{at}.values holds at most {MAX_POINTS} numbers.")
            out["values"] = list(values)
        elif _whole(values):
            out["values"] = values.strip()
        else:
            raise WidgetError(f"{at}.values must be a list of numbers, or a value's name in braces such as \"{{temps}}\".")
        choice("kind", CHARTS)
        choice("over", CHART_OVER)
        if "over" in out and not isinstance(out["values"], str):
            raise WidgetError(f"{at}.over is for a chart of one number, named in braces.")
        numbers("low", "high")
        words("caption", 80)
    elif kind == "list":
        items = raw.get("items")
        out["items"] = items.strip() if _whole(items) else clean_items(items, f"{at}.items")
        words("empty", 40)
    elif kind == "pixels":
        out.update(pixels(raw, at))
    elif kind == "clock":
        zone = text(raw.get("zone"), f"{at}.zone", 64, required=True)
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise WidgetError(f"{at}.zone {zone!r} is not a time zone (use names like Europe/London or Asia/Tokyo).") from None
        out["zone"] = zone
        words("caption", 80)
    elif kind == "countdown":
        until = text(raw.get("until"), f"{at}.until", 40, required=True)
        if not _whole(until) and _moment(until) is None:
            raise WidgetError(f"{at}.until must be a date (2026-12-31) or a date and time (2026-12-31T18:00+00:00).")
        out["until"] = until
        words("caption", 80)
        words("done", 40)
    elif kind == "columns":
        columns = raw.get("columns")
        if not isinstance(columns, list) or not 2 <= len(columns) <= MAX_COLUMNS:
            raise WidgetError(f"{at}.columns must be 2 or {MAX_COLUMNS} lists of parts, side by side.")
        out["columns"] = []
        for i, column in enumerate(columns):
            if not isinstance(column, list) or not 1 <= len(column) <= MAX_COLUMN_PARTS:
                raise WidgetError(f"{at}.columns[{i}] must be a list of 1 to {MAX_COLUMN_PARTS} parts.")
            out["columns"].append([_part(p, f"{at}.columns[{i}][{j}]", inside=True, doing=doing)
                                   for j, p in enumerate(column)])
    elif kind == "button" and doing:
        words("label", 24, required=True)
        if raw.get("on") is not None:
            out["on"] = _number_or_name(raw["on"], f"{at}.on")
        out["do"] = doing(raw.get("do"), f"{at}.do", False)
    elif kind == "slider" and doing:
        out["value"] = _number_or_name(raw.get("value"), f"{at}.value")
        for key, plain in (("min", 0), ("max", 100), ("step", 1)):
            out[key] = number(raw.get(key, plain), f"{at}.{key}", -1e6, 1e6)
        if out["max"] <= out["min"] or not 0 < out["step"] <= out["max"] - out["min"]:
            raise WidgetError(f"{at}: max must be more than min, and step more than 0 and no more than the way between them.")
        words("label", 40)
        words("unit", 8)
        out["do"] = doing(raw.get("do"), f"{at}.do", True)
    return out


def _moment(value: str) -> Any:
    """A date, or a moment as a timestamp; None when it is neither."""
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()  # no zone: the desk's own
    except (ValueError, OverflowError, OSError):
        return None


def left_until(value: str, now: float) -> str:
    """How long there is to go, in words; "" once it has come."""
    moment = _moment(value)
    if moment is None:
        return "–"
    if isinstance(moment, date):
        days = (moment - datetime.fromtimestamp(now).date()).days
        return "" if days < 0 else "Today" if days == 0 else "Tomorrow" if days == 1 else f"{days:,} days"
    left = int(-(-(moment - now) // 60))  # whole minutes, rounded up
    if left <= 0:
        return ""
    if left >= 48 * 60:
        return f"{left // 1440:,} days"
    return f"{left // 60} h {left % 60:02d} min" if left >= 60 else f"{left} min"


def moves_with_the_clock(layout: List[Dict[str, Any]]) -> bool:
    return any(p["type"] in ("clock", "countdown") for part in layout
               for p in [part, *(q for column in part.get("columns", []) for q in column)])


def charted(layout: List[Dict[str, Any]]) -> Set[str]:
    """The values drawn as charts, so the desk remembers how a single number changed."""
    parts = [p for part in layout for p in [part, *(q for column in part.get("columns", []) for q in column)]]
    return {name for p in parts if p["type"] == "chart" for name in [_whole(p["values"])] if name}


def by_day(layout: List[Dict[str, Any]]) -> Set[str]:
    """The numbers whose value on each day is kept: those charted over days, or whose change today shows."""
    parts = [p for part in layout for p in [part, *(q for column in part.get("columns", []) for q in column)]]
    days = {_whole(p["values"]) or "" for p in parts if p["type"] == "chart" and p.get("over") == "days"}
    return (days | {n[:-len(TODAY)] for n in names_used(layout) if n.endswith(TODAY)}) - {""}


def resolve(layout: List[Dict[str, Any]], values: Dict[str, Any], history: Dict[str, List[float]],
            now: Optional[float] = None, days: Optional[Dict[str, List[float]]] = None) -> List[Dict[str, Any]]:
    """What the screen draws: the layout with every value filled in, and nothing left to work out."""
    now = time.time() if now is None else now

    def fill(template: Any) -> str:
        if not isinstance(template, str):
            return show(template)

        def one(match: "re.Match[str]") -> str:
            return show(values.get(match.group(1)), int(match.group(2)) if match.group(2) else None) or "–"
        return _NAMED.sub(one, template)

    def value_of(field: Any) -> Any:
        name = _whole(field)
        return values.get(name) if name else field

    def numeric(field: Any) -> Optional[float]:
        value = value_of(field)
        return float(value) if is_number(value) else None

    def tone(part: Dict[str, Any], value: Optional[float]) -> str:
        for key, name in (("bad_at", "bad"), ("warn_at", "warn")):
            limit = numeric(part.get(key))
            if limit is not None and value is not None and value >= limit:
                return name
        return part.get("tone", "normal")

    def one(part: Dict[str, Any]) -> Dict[str, Any]:
        kind = part["type"]
        out: Dict[str, Any] = {"type": kind}
        for key in ("icon", "size"):
            if key in part:
                out[key] = part[key]
        for key in ("caption", "unit", "label", "note"):
            if key in part:
                out[key] = fill(part[key])
        if kind == "text":
            out.update(text=fill(part["text"]), tone=part.get("tone", "normal"))
        elif kind == "stat":
            out.update(value=fill(part["value"]), tone=tone(part, numeric(part["value"])))
            trend = value_of(part.get("trend"))
            if trend in TRENDS:
                out["trend"] = trend
        elif kind == "progress":
            value, most = numeric(part["value"]), numeric(part.get("max", 1))
            out.update(value=max(0.0, min(1.0, value / most)) if value is not None and most and most > 0 else 0.0,
                       tone=tone(part, value))
        elif kind == "chart":
            points = value_of(part["values"])
            if not isinstance(points, list):
                kept = (days or {}) if part.get("over") == "days" else history
                points = kept.get(_whole(part["values"]) or "", [])
            points = [float(v) for v in points if is_number(v)]
            low, high = numeric(part.get("low")), numeric(part.get("high"))
            if points:
                bars = part.get("kind") == "bars"
                low = min(points + ([0.0] if bars else [])) if low is None else low
                high = max(points + ([0.0] if bars else [])) if high is None else high
                span = high - low
                points = [round(max(0.0, min(1.0, (v - low) / span)), 4) if span > 0 else 0.5 for v in points]
            out.update(kind=part.get("kind", "line"), points=points, tone=part.get("tone", "accent"))
        elif kind == "list":
            items = value_of(part["items"])
            items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
            out.update(items=[{k: fill(v) if isinstance(part["items"], list) else v for k, v in i.items()} for i in items],
                       empty=part.get("empty", "Nothing here"))
        elif kind == "pixels":
            out.update({k: part[k] for k in ("cols", "rows", "colours", "cells")})
        elif kind == "clock":
            out.update(type="stat", value=datetime.fromtimestamp(now, ZoneInfo(part["zone"])).strftime("%H:%M"), tone="normal")
        elif kind == "countdown":
            until = value_of(part["until"])
            out.update(type="stat", tone="normal", value=left_until(until, now) or part.get("done", "Now")
                       if isinstance(until, str) else "–")
        elif kind == "columns":
            out["columns"] = [[one(p) for p in column] for column in part["columns"]]
        elif kind == "button":
            out.update(label=fill(part["label"]), tone=part.get("tone", "normal"), control=next(count))
            if "on" in part:
                out["on"] = is_on(value_of(part["on"]))
        elif kind == "slider":
            value = numeric(part["value"])
            out.update({k: part[k] for k in ("min", "max", "step")}, control=next(count), tone=part.get("tone", "accent"),
                       value=part["min"] if value is None else max(part["min"], min(part["max"], value)))
        return out

    count = itertools.count()
    return [one(p) for p in layout]


CUSTOM_HELP = (
    "custom: your own design, for anything the other types do not cover. layout is a list of up to 6 parts, drawn "
    "top to bottom: "
    "text {text, size: small|normal|large}; "
    "stat {value, unit, caption, trend: up|down|flat} (a big number or word); "
    "progress {value, max (1 unless you say), label, note} (a bar); "
    "chart {values: up to 48 numbers, kind: line|bars, low, high, caption, over: readings|days}; "
    "list {items: up to 6 of {text, detail, meta}, empty}; "
    "pixels {cols, rows, colours, cells} (a tiny picture, as for image); "
    "clock {zone, caption}; "
    "countdown {until: '2026-12-31' or a date and time with its zone, caption, done}; "
    "divider {}; "
    "columns {columns: 2 or 3 lists of up to 3 parts each} (side by side; no list or columns inside). "
    f"text, stat, progress and chart take tone: {'|'.join(TONES)}; stat and progress take warn_at and bad_at "
    "(numbers from which they turn amber or red); text, stat and countdown take icon: "
    f"{', '.join(ICONS)}. "
    "Any words or number in a part can be a value in braces: {temp}, or {temp:1} for one decimal place, from the "
    "widget's data {name: text, number, list of numbers, or list of {text, detail, meta}}. Change those with "
    "update_widget_data, or have the desk fetch them: source.fields maps each name to a path, or to {path, text, "
    "detail, meta} for a list of things or {path, number} for a chart (paths inside one item). A chart whose value "
    "is a single number draws how it changed since the desk started, up to 48 readings, or with over: days its last "
    "value on each day the desk has seen, up to 30. {name_today} is how much the number called name has changed today, such as +6. "
    "About this computer, with no data or source: " + ", ".join("{" + n + "}" for n in DESK_VALUES) + ". "
    "Example: {\"id\": \"tank\", \"type\": \"custom\", \"title\": \"Fish tank\", \"layout\": [{\"type\": \"columns\", "
    "\"columns\": [[{\"type\": \"stat\", \"icon\": \"thermometer\", \"value\": \"{temp:1}\", \"unit\": \"°C\", \"warn_at\": 27}], "
    "[{\"type\": \"countdown\", \"until\": \"{feed}\", \"caption\": \"to feeding\"}]]}, {\"type\": \"chart\", \"values\": \"{temps}\"}], "
    "\"data\": {\"temp\": 24.6, \"temps\": [24.1, 24.4, 24.6], \"feed\": \"2026-12-24T18:00+00:00\"}}. ")
