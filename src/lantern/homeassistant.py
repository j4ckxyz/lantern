"""Home Assistant, for mini apps: reading one thing's state, and asking for something to be done.

The address and the token are the owner's, given once with ``lantern home-assistant`` and kept in
``home-assistant.json`` (mode 0600). Unlike everything ``links.py`` fetches, the address may be on the
home network or the tailnet, because a person typed it here: the desk sends the token to that one
address and nowhere else, and follows no redirect. An app's file never holds either.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from . import config
from .errors import LanternError

TIMEOUT_S = 5
MOST_BYTES = 4_000_000  # every state in a large home, for `lantern home-assistant --entities`
ENTITY = re.compile(r"^[a-z_]{1,40}\.[a-z0-9_]{1,120}\Z")
# What an app may ask for. Locks and alarms are left out on purpose: anyone at the desk can press a button.
DOMAINS = ("automation", "button", "climate", "cover", "fan", "homeassistant", "humidifier", "input_boolean",
           "input_button", "input_number", "input_select", "light", "media_player", "number", "scene", "script", "select",
           "switch", "vacuum")
# Nor may one be what something else is pointed at. homeassistant.* works things of every kind, and stops Home
# Assistant itself, so of its services only these.
NEVER = ("lock", "alarm_control_panel")
ANY_KIND = ("turn_on", "turn_off", "toggle")
# Home Assistant's own fields for what a service is pointed at. An app names one entity, where it can be checked.
TARGETS = ("entity_id", "device_id", "area_id", "floor_id", "label_id", "exclude", "target")
_NAMES_ONE = re.compile(rf"\b({'|'.join(NEVER)})\s*\.", re.I)
NOT_SET = "Home Assistant is not set up. Over SSH, run: lantern home-assistant"


def store_path(home: Path) -> Path:
    return home / "home-assistant.json"


def load(home: Path) -> Dict[str, str]:
    saved = config.read_json(store_path(home), {})
    return saved if isinstance(saved, dict) and saved.get("url") and saved.get("token") else {}


def save(home: Path, url: str, token: str) -> None:
    config.write_private(store_path(home), json.dumps({"url": url, "token": token}, indent=1) + "\n")


def forget(home: Path) -> None:
    store_path(home).unlink(missing_ok=True)


def clean_url(raw: str) -> str:
    """The address someone typed, as scheme://host:port. Home Assistant's own port when none is given."""
    raw = raw.strip()
    parts = urlsplit(raw if "://" in raw else "http://" + raw)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme not in ("http", "https") or not parts.hostname or port == -1:
        raise LanternError("That is not an address like http://homeassistant.example.ts.net:8123.")
    if parts.username or parts.password:
        raise LanternError("Leave the name and password out of the address: the desk uses a token.")
    if port is None and parts.scheme == "http":
        port = 8123
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def clean_token(raw: str) -> str:
    token = raw.strip()
    if not 20 <= len(token) <= 1024 or not token.isascii() or not token.isprintable() or " " in token:
        raise LanternError("That doesn't look like a long-lived access token (one line, no spaces).")
    return token


def _a(kind: str) -> str:
    return f"{'an' if kind[:1] in 'aeiou' else 'a'} {kind}"


def refusal(service: str, entity: str, data: Dict[str, Any]) -> str:
    """Why an app may not ask for this, in a sentence, or "". A script, a scene or an automation may still do
    whatever its owner made it do: nothing here can see inside one."""
    (domain, name), kind = service.split(".", 1), entity.split(".")[0]
    if domain not in DOMAINS:
        return f"the desk does not work {_a(domain)}. It can work: {', '.join(DOMAINS)}."
    if kind in NEVER:
        return f"the desk does not work {_a(kind)}, whatever the service, so {entity} cannot be what this is for."
    if domain == "homeassistant":
        if name not in ANY_KIND:
            return f"of homeassistant's services, the desk uses only {', '.join(ANY_KIND)}."
        if not entity:
            return f"{service} needs an entity, such as light.bedroom."
        if kind not in DOMAINS:  # a group too: it may have a lock in it
            return f"{service} cannot be for {_a(kind)}. Use a service of its own, such as light.toggle."
    for key, value in data.items():
        if key in TARGETS:
            return f"data cannot have {key}. Name one thing, in entity."
        if isinstance(value, str) and _NAMES_ONE.search(value):
            return f"data.{key} names a lock or an alarm, which the desk does not work."
    return ""


class HomeAssistant:
    """The owner's Home Assistant. Every call opens its own connection, so call it from a thread."""

    def __init__(self, url: str, token: str):
        self.url, self.token = url, token

    @classmethod
    def saved(cls, home: Path) -> "HomeAssistant":
        kept = load(home)
        if not kept:
            raise LanternError(NOT_SET)
        return cls(kept["url"], kept["token"])

    def _ask(self, method: str, path: str, body: Any = None) -> Any:
        parts = urlsplit(self.url)
        assert parts.hostname
        if parts.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                parts.hostname, parts.port, timeout=TIMEOUT_S, context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=TIMEOUT_S)
        try:
            conn.request(method, path, None if body is None else json.dumps(body),
                         {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
            response = conn.getresponse()
            answer = response.read(MOST_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, ssl.SSLCertVerificationError):
                raise LanternError("Home Assistant's certificate is not one the desk trusts.") from None
            raise LanternError("Home Assistant did not answer.") from None
        finally:
            conn.close()
        if response.status in (401, 403):
            raise LanternError("Home Assistant refused the token. Over SSH, run: lantern home-assistant")
        if response.status == 404:
            raise LanternError("Home Assistant has nothing by that name.")
        if response.status >= 300:
            raise LanternError(f"Home Assistant answered {response.status}.")
        if len(answer) > MOST_BYTES:
            raise LanternError("Home Assistant's answer was too large.")
        try:
            return json.loads(answer or b"null")
        except ValueError:
            raise LanternError("That address answered, but not as Home Assistant does.") from None

    def check(self) -> None:
        """Raises LanternError unless Home Assistant is there and takes the token."""
        answer = self._ask("GET", "/api/")
        if not isinstance(answer, dict) or "message" not in answer:
            raise LanternError("That address answered, but not as Home Assistant does.")

    def state(self, entity: str) -> Dict[str, Any]:
        answer = self._ask("GET", f"/api/states/{entity}")
        if not isinstance(answer, dict):
            raise LanternError("Home Assistant's answer made no sense.")
        return answer

    def entities(self) -> List[Dict[str, str]]:
        """Everything it has, for a person writing an app: the id, its name and its state."""
        rows = self._ask("GET", "/api/states")
        return [{"id": str(r.get("entity_id") or ""), "state": str(r.get("state") or ""),
                 "name": str((r.get("attributes") or {}).get("friendly_name") or "")}
                for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict)]

    def call(self, service: str, entity: Optional[str], data: Dict[str, Any]) -> None:
        domain, name = service.split(".", 1)
        self._ask("POST", f"/api/services/{domain}/{name}", {**data, **({"entity_id": entity} if entity else {})})
