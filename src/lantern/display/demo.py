"""Sample screens, drawn without the service: to check a panel's wiring, colours and way round
straight after setting it up (``lantern display --demo reply``), for the docs' pictures, and in
tests. The clock is fixed, so the pictures come out the same every time."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Callable, Dict, List, Tuple

from .model import Model

if TYPE_CHECKING:
    from .painter import Painter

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


CALIBRATION = [0.0, -0.0882, 340.0, 0.0662, 0.0, -14.0]  # a panel turned a quarter, as the Pi sees it


def _model(state: str = "ready") -> Model:
    """A desk with the usual hardware: a calibrated touch panel and a USB microphone."""
    model = Model()
    model.service = True
    model.service_since = NOW - 600
    model.state = state
    model.agent = "Hermes"
    model.activity_at = NOW
    model.touch = model.mic = model.voice_available = True
    model.settings["touch_calibration"] = list(CALIBRATION)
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


def _pressed() -> Model:
    return _approval()  # with "Allow once" held down: see prepare()


def _approval_long() -> Model:
    model = _approval()
    assert model.prompt is not None
    model.prompt["command"] = ("cd ~/Downloads && for d in old-builds/*/; do\n"
                               "  du -sh \"$d\"\n  rm -rf \"$d\"\ndone && echo cleared")
    model.prompt["text"] = "Hermes wants to run a command in the terminal to clear out the old builds."
    return model


def _elsewhere() -> Model:
    model = _approval()
    model.touch = False  # a panel without touch: the approval waits for another device
    return model


def _page() -> Model:
    return _long()  # its second page: see prepare()


def _speech(seconds: float) -> List[float]:
    """Levels a tenth of a second apart, rising and falling like a short sentence."""
    out = []
    for n in range(int(seconds * 10)):
        word = abs(math.sin(n * 0.9)) * (0.55 + 0.45 * math.sin(n * 0.23))
        out.append(round(0.02 + 0.5 * word * word, 3) if n > 2 else 0.01)
    return out


def _listening() -> Model:
    model = _reply()
    model.voice = {"id": "v1", "state": "listening", "since": NOW - 4.2, "level": 0.32, "levels": _speech(4.2)}
    return model


def _sliding() -> Model:
    model = _listening()
    model.voice["slide"] = 0.6  # a finger sliding away: past half way to cancelling
    return model


def _transcribing() -> Model:
    model = _reply()
    model.voice = {"id": "v1", "state": "transcribing", "since": NOW - 0.4, "level": 0.0, "levels": _speech(4.4)}
    return model


def _holding() -> Model:
    return _empty()  # a finger just down, before it counts as a hold: see prepare()


def _voice_error() -> Model:
    model = _reply()
    model.voice = {"id": "v1", "state": "error", "since": NOW - 1, "error": "Can't reach OpenRouter right now.",
                   "until": NOW + 7}
    return model


def _calibrate() -> Model:
    return _model()  # the targets: see prepare()


def _check() -> Model:
    return _model()  # the check after calibrating: see prepare()


def _uncalibrated() -> Model:
    model = _model()
    model.settings["touch_calibration"] = None  # the first boot, before lantern display --calibrate
    return model


def _connecting() -> Model:
    model = _reply()
    model.state = "connecting"
    return model


def _command() -> Model:
    model = _model()
    model.messages.append({"id": "k1", "role": "assistant", "command": "/usage", "ts": WALL - 5, "media": [],
                           "text": "**Today:** 41 messages, 182k tokens in, 23k out.\n\n"
                                   "**This month:** $4.18 of your $20 limit."})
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


def _lock() -> Model:
    """Resting with Hermes's widgets: a clock in another zone, the weather, a count and a list."""
    model = _rest()
    model.widgets = [
        {"id": "tokyo", "type": "clock", "title": "Tokyo", "zone": "Asia/Tokyo", "size": "small"},
        {"id": "home", "type": "weather", "title": "St Albans", "size": "small",
         "data": {"temperature": 7.4, "summary": "Light rain", "high": 9, "low": 3}},
        {"id": "inbox", "type": "stat", "title": "Inbox", "size": "small",
         "data": {"value": 4, "unit": "unread", "trend": "up"}},
        {"id": "steps", "type": "progress", "title": "Steps", "size": "small",
         "data": {"value": 0.62, "caption": "6,200 of 10,000"}},
        {"id": "mail", "type": "list", "title": "Email", "size": "wide",
         "data": {"items": [{"text": "Ada", "detail": "Tea on Friday?"}, {"text": "Council", "detail": "Bin day moved"}]}},
    ]
    return model


def _starting() -> Model:
    model = _model()
    model.service = False
    model.service_since = NOW - 5
    return model


def _empty() -> Model:
    return _model()


def _without_touch(model: Model, keys: str) -> Model:
    """The same desk with no touch layer: a button on the header, a keyboard, or nothing ("")."""
    model.touch = False
    model.keys = keys
    model.keyboard = keys == "keyboard"
    model.settings["touch_calibration"] = None
    return model


def _button() -> Model:
    return _without_touch(_reply(), "button")


def _button_empty() -> Model:
    return _without_touch(_empty(), "button")


def _button_approval() -> Model:
    return _without_touch(_approval(), "button")


def _button_choosing() -> Model:
    return _button_approval()  # "Allow once" shown, the button held most of a second: see prepare()


def _keyboard() -> Model:
    return _without_touch(_reply(), "keyboard")


def _keyboard_approval() -> Model:
    return _without_touch(_approval_long(), "keyboard")  # "Allow once" chosen with the arrows


def _keyboard_listening() -> Model:
    return _without_touch(_listening(), "keyboard")


def _typing() -> Model:
    model = _keyboard()
    model.draft = "And on Saturday? I'm walking up Kinder Scout"
    return model


def _keyboard_empty() -> Model:
    return _without_touch(_empty(), "keyboard")


def _question() -> Model:
    model = _without_touch(_model(), "keyboard")
    _say(model, "Book somewhere for dinner on Friday")
    model.turn = {"id": "t1", "text": "", "status": "", "tools": []}
    model.prompt = {"id": "p2", "kind": "clarify", "title": "Hermes asks", "text": "Which restaurant?",
                    "choices": [{"id": c, "label": c} for c in ("Mowgli", "Rudy's", "Hawksmoor")], "free_text": True}
    return model


def _fresh() -> Model:
    """A new chat after a quiet spell, on a desk with a keyboard: the earlier one a key away."""
    model = _without_touch(_model(), "keyboard")
    model.fresh = True
    model.earlier = {"session_id": "s1", "kind": "main", "title": "", "last_active": WALL - 13 * 3600,
                     "preview": "Yes, light rain is likely from about 10:00 until early afternoon, then it should clear."}
    return model


def _fresh_button() -> Model:
    model = _fresh()
    model.keyboard = False
    model.keys = "button"
    return model


def _chats() -> Model:
    """The list of chats (Ctrl+O), the second one chosen."""
    model = _without_touch(_model(), "keyboard")
    model.session_id = "s0"
    model.chats = [
        {"id": "s0", "is_main": True, "last_active": WALL - 600, "preview": "Will it rain this afternoon?"},
        {"id": "s1", "is_main": False, "last_active": WALL - 13 * 3600, "preview": "Set a timer for the bread, 40 minutes"},
        {"id": "s2", "is_main": False, "last_active": WALL - 2 * 86400, "preview": "What's a good walk near Edale for a wet day?"},
        {"id": "s3", "is_main": False, "last_active": WALL - 9 * 86400, "preview": "Remind me what the plumber said about the boiler"},
    ]
    model.chat_at = 1
    return model


def _watch() -> Model:
    return _without_touch(_long(), "")  # nothing to press: the pages turn by themselves


def _watch_empty() -> Model:
    return _without_touch(_empty(), "")


SCENES: Dict[str, Callable[[], Model]] = {
    "reply": _reply, "long": _long, "page": _page, "code": _code, "thinking": _thinking, "working": _working,
    "media": _media, "command": _command, "approval": _approval, "pressed": _pressed,
    "approval-long": _approval_long, "elsewhere": _elsewhere, "holding": _holding, "listening": _listening,
    "sliding": _sliding, "transcribing": _transcribing, "voice-error": _voice_error, "offline": _offline,
    "connecting": _connecting, "setup": _setup, "pairing": _pairing, "rest": _rest, "lock": _lock,
    "starting": _starting,
    "empty": _empty, "uncalibrated": _uncalibrated, "calibrate": _calibrate, "check": _check,
    "button": _button, "button-empty": _button_empty, "button-approval": _button_approval,
    "button-choosing": _button_choosing, "keyboard": _keyboard, "keyboard-approval": _keyboard_approval,
    "keyboard-listening": _keyboard_listening, "typing": _typing, "keyboard-empty": _keyboard_empty,
    "question": _question, "watch": _watch, "watch-empty": _watch_empty,
    "fresh": _fresh, "fresh-button": _fresh_button, "chats": _chats,
}
NAMES = tuple(SCENES)


def scene(name: str) -> Tuple[Model, float, float]:
    """``(model, now, wall)`` for a sample screen."""
    model = SCENES[name]()
    if model.prompt is not None:
        model.prompt_at = NOW - 5
    return model, NOW, WALL


def draw(name: str, painter: "Painter") -> Model:
    """Draw a sample screen with ``painter``, as it would look on the desk."""
    model, now, wall = scene(name)
    if name in ("calibrate", "check"):
        from .touch import targets

        points = targets(painter.width, painter.height)
        if name == "calibrate":
            painter.calibration(points[1], "Tap the target: 2 of 3", "Press its centre and hold.",
                                progress=(1, 3))
        else:
            marks = [(x + dx, y + dy) for (x, y), (dx, dy) in zip(points, [(2, -1), (-1, 2), (1, 1)])]
            painter.calibration(None, "Tap anywhere to check", "Each tap leaves a mark. Done in 9 s.", marks, (3, 3))
        return model
    if name == "page":
        painter.paint(model, now - 1, wall)
        painter.turn_page(1, now - 1)
    if name == "pressed":
        painter.pressed = "once"
    if name == "holding":
        painter.pressed = "talk"
    if name in ("button-choosing", "keyboard-approval"):
        painter.paint(model, now - 1, wall)
        painter.focus = "once"
        if name == "button-choosing":  # held past a tap: Deny fills until it answers
            painter.choosing = ("deny", now - 0.6)
    if name in ("reply", "long", "code", "media", "command", "button", "keyboard", "typing", "watch"):
        painter.paint(model, now - 1, wall)  # already on screen: no new message rising
    painter.paint(model, now, wall)
    return model
