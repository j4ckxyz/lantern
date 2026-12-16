"""Sample screens, drawn without the service: to check a panel's wiring, colours and way round
straight after setting it up (``lantern display --demo reply``), for the docs' pictures, and in
tests. The clock is fixed, so the pictures come out the same every time."""

from __future__ import annotations

import time
from typing import Callable, Dict, Tuple

from .model import Model

NOW = 10_000.0  # a monotonic moment for the scene
WALL = time.mktime((2026, 12, 15, 9, 41, 0, 0, 0, -1))  # 09:41 on Tuesday 15 December 2026, local time

RAIN = ("Yes, light rain is likely from about 10:00 until early afternoon, then it should clear.\n\n"
        "- High of 9°C, low of 4°C\n"
        "- Wind from the south west, 15 mph\n\n"
        "Take a coat if you're out in the morning.")

STARTER = ("Your starter will be fine for up to two weeks in the fridge. Before you go:\n\n"
           "1. Feed it as normal and leave it out for an hour, so the yeast gets going.\n"
           "2. Put it in the fridge in a jar with the lid on loosely.\n"
           "3. Leave a note on the jar saying when you fed it.\n\n"
           "## When you're back\n\n"
           "Take it out and let it come up to room temperature, then discard half and feed it. It may "
           "look grey and have a layer of liquid on top: that's normal, and it's called hooch. Pour it "
           "off or stir it in. After two or three feeds over a day or two it should be doubling again, "
           "and it's ready to bake with.\n\n"
           "If it's away for more than a month, dry some on baking paper first as a backup: it keeps "
           "for months in a sealed jar.")

PORT = ("Use `ss`, which comes with the system:\n\n"
        "```sh\nsudo ss -ltnp 'sport = :8080'\n```\n\n"
        "The last column names the process and its PID. To stop it: `kill <pid>`.")


def _model(state: str = "ready") -> Model:
    model = Model()
    model.service = True
    model.service_since = NOW - 600
    model.state = state
    model.agent = "Hermes"
    model.activity_at = NOW
    return model


def _say(model: Model, question: str, answer: str = "", **extra) -> None:
    model.messages.append({"id": f"u{len(model.messages)}", "role": "user", "text": question, "ts": WALL - 30, "media": []})
    if answer:
        model.messages.append({"id": f"a{len(model.messages)}", "role": "assistant", "text": answer,
                               "ts": WALL - 20, "media": [], **extra})


def _reply() -> Model:
    model = _model()
    _say(model, "Will it rain in Manchester tomorrow?", RAIN)
    return model


def _long() -> Model:
    model = _model()
    _say(model, "How do I keep my sourdough starter alive while I'm away for a fortnight?", STARTER)
    return model


def _code() -> Model:
    model = _model()
    _say(model, "Which process is using port 8080?", PORT)
    return model


def _thinking() -> Model:
    model = _model()
    _say(model, "Find me a train to Leeds after five")
    model.turn = {"id": "t1", "text": "", "status": "", "tools": []}
    return model


def _working() -> Model:
    model = _model()
    _say(model, "Find me a train to Leeds after five")
    model.turn = {"id": "t1", "status": "", "tools": [
        {"id": "x1", "name": "web_search", "label": "Searching the web: trains to Leeds", "state": "running"}],
        "text": "There are three direct trains after 17:00 from Manchester Piccadilly:\n\n"
                "- 17:12, arriving 18:04\n- 17:42, arriving 18:35\n- 18:12"}
    return model


def _media() -> Model:
    model = _model()
    _say(model, "Send me the floor plan and a summary I can listen to",
         "Here's the plan from the estate agent, and a two minute summary.",
         media=[{"id": "m1", "kind": "image", "name": "floor-plan.png", "mime": "image/png", "url": "/media/m1"},
                {"id": "m2", "kind": "audio", "name": "summary.mp3", "mime": "audio/mpeg", "url": "/media/m2"}])
    return model


def _approval() -> Model:
    model = _model()
    _say(model, "Clear out the old builds in Downloads")
    model.turn = {"id": "t1", "text": "", "status": "", "tools": []}
    model.prompt = {"id": "p1", "kind": "approval", "title": "Allow this command?",
                    "text": "Hermes wants to run a command in the terminal.",
                    "command": "rm -rf ~/Downloads/old-builds", "choices": [
                        {"id": "once", "label": "Allow once"}, {"id": "deny", "label": "Deny"}], "free_text": False}
    return model


def _offline() -> Model:
    model = _reply()
    model.state = "offline"
    model.error = "Can't reach Hermes. Check the network and that Hermes is running."
    model.retry_at = NOW + 8
    return model


def _setup() -> Model:
    return _model("setup")


def _pairing() -> Model:
    model = _model("signin")
    model.error = "Signed out."
    model.pairing = {"state": "waiting", "code": "K7P-4MX", "expires_in": 540,
                     "addresses": ["http://desk.local:8766", "http://192.168.1.40:8766"],
                     "url": "http://192.168.1.40:8766/?k=example"}
    return model


def _rest() -> Model:
    model = _reply()
    model.activity_at = NOW - 300
    return model


def _starting() -> Model:
    model = _model()
    model.service = False
    model.service_since = NOW - 5
    return model


def _empty() -> Model:
    return _model()


SCENES: Dict[str, Callable[[], Model]] = {
    "reply": _reply, "long": _long, "code": _code, "thinking": _thinking, "working": _working,
    "media": _media, "approval": _approval, "offline": _offline, "setup": _setup, "pairing": _pairing,
    "rest": _rest, "starting": _starting, "empty": _empty,
}
NAMES = tuple(SCENES)


def scene(name: str) -> Tuple[Model, float, float]:
    """``(model, now, wall)`` for a sample screen."""
    return SCENES[name](), NOW, WALL
