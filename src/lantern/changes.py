"""What Hermes changed on the desk, and how to put it back.

Every tool that changes something leaves an entry: when, which tool, a few words, and how the parts
it touched were before. ``undo`` puts those parts back as they were, so undoing an old entry also
undoes what came after it in the same parts (the answer says so). Hermes has it as tools, the owner
as ``lantern changes`` and ``lantern undo``. The file (``changes.json``, mode 0600) keeps the last
:data:`KEEP`; it has the desk's looks in it, and no secret or conversation.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List

from . import config
from .errors import LanternError

KEEP = 40
MAX_BYTES = 4_000_000  # scenes can be large: the oldest entries go first


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


class Changes:
    def __init__(self, home: Path):
        self.path = home / "changes.json"
        saved = config.read_json(self.path, {}) or {}
        self.entries: List[Dict[str, Any]] = [e for e in saved.get("entries") or [] if isinstance(e, dict) and "id" in e]
        self.next = int(saved.get("next") or 1)

    def add(self, tool: str, what: str, before: Dict[str, Any], after: Dict[str, Any]) -> int:
        """Record a change by the parts of the desk that differ. 0 when nothing did."""
        parts = sorted(set(before) | set(after))  # one that was not there before is put back as None
        moved = {part: before.get(part) for part in parts if before.get(part) != after.get(part)}
        if not moved:
            return 0
        entry = {"id": self.next, "at": round(time.time()), "tool": tool, "what": what[:120], "before": moved,
                 "after": {part: digest(after.get(part)) for part in moved}}
        self.next += 1
        self.entries.append(entry)
        del self.entries[:-KEEP]
        self._save()
        return entry["id"]

    def _save(self) -> None:
        text = json.dumps({"next": self.next, "entries": self.entries})
        while len(text) > MAX_BYTES and len(self.entries) > 1:
            self.entries.pop(0)
            text = json.dumps({"next": self.next, "entries": self.entries})
        config.write_private(self.path, text + "\n")

    def public(self, limit: int = 20) -> List[Dict[str, Any]]:
        """The newest first, without what was there before."""
        rows = self.entries[-max(1, min(limit, KEEP)):]
        return [{**{k: e[k] for k in ("id", "at", "tool", "what")}, "parts": sorted(e["before"])} for e in reversed(rows)]

    def find(self, wanted: Any = None) -> Dict[str, Any]:
        """The entry ``wanted`` (an id), or the newest."""
        if not self.entries:
            raise LanternError("Hermes has changed nothing the desk remembers.")
        if wanted is None:
            return self.entries[-1]
        for entry in self.entries:
            if entry["id"] == wanted:
                return entry
        raise LanternError(f"There is no change {wanted}. The desk remembers the last {KEEP}.")

    def before(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """How each part ``entry`` touched was before it."""
        return dict(entry["before"])

    def edited(self, entry: Dict[str, Any], now: Dict[str, Any]) -> List[str]:
        """The parts of ``entry`` that are not as Hermes last left them: someone else changed them."""
        last: Dict[str, str] = {}
        for e in self.entries:
            last.update(e.get("after") or {})
        return sorted(part for part in entry["before"] if part in last and digest(now.get(part)) != last[part])

    def forget_from(self, entry: Dict[str, Any]) -> List[int]:
        """After undoing ``entry``: later changes to the same parts went with it. Their ids."""
        parts, gone = set(entry["before"]), []
        for e in list(self.entries):
            if e["id"] < entry["id"]:
                continue
            e["before"] = {k: v for k, v in e["before"].items() if k not in parts}
            if not e["before"]:
                self.entries.remove(e)
                if e["id"] != entry["id"]:
                    gone.append(e["id"])
        self._save()
        return gone
