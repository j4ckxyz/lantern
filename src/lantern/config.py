"""Where the desk keeps its things, and its settings.

The desk's state lives under one directory: ``$LANTERN_HOME``, else ``/var/lib/lantern`` when the
service runs as the ``lantern`` system user on the device, else ``~/.config/lantern``.

    config.json       the Hermes address and this device's name
    spotify.json      the sign-in for what is playing on the home screen; mode 0600, and only
                      the service and ``lantern spotify`` read it
    credentials.json  the signed-in session (and, if chosen, the password); mode 0600
    openrouter-key    the key for turning speech into text (voice messages); mode 0600, and only
                      the service reads it: it never crosses the local API
    state.json        which chat was open, so a restart comes back to it
    lantern.sock      the local socket the `lantern` command uses
    settings.json     the settings before version 0.3: read once into settings.toml, then
                      renamed settings.json.old

The settings are a plain, commented file a person or an agent can edit, ``settings.toml``, in
``$LANTERN_CONFIG``, else ``/etc/lantern`` on the device, else the directory above. The service
picks up a change within a few seconds, and writes the screen's own changes back into it line by
line, keeping everything else as it was. ``SETTINGS_INFO`` says what each setting does, and
docs/configuration.md is the reference. No secret is ever in it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import socket
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("lantern.config")

SYSTEM_HOME = Path("/var/lib/lantern")
SYSTEM_CONFIG = Path("/etc/lantern")
SETTINGS_FILE = "settings.toml"
DISPLAY_DEFAULTS_FILE = Path("/etc/default/lantern-display")  # from before settings.toml: read once, into it

DEFAULTS: Dict[str, Any] = {
    "url": "",   # https://hermes.your-tailnet.ts.net (the Hermes dashboard)
    "name": "",  # this device's name; defaults to the host name
    # Speech to text through OpenRouter (voice messages): settings.toml's [voice] wins over these,
    # which earlier versions kept here. Never a screen setting, so that no client of the local API
    # can move the recordings to another model or provider.
    "stt_model": "openai/whisper-large-v3-turbo",
    "stt_providers": ["groq", "deepinfra"],  # tried in this order, then any other (fallbacks on)
    "stt_language": "en",
}

SETTINGS_DEFAULTS: Dict[str, Any] = {
    "text_size": "comfortable",
    "theme": "dark",
    "speech_volume": 0.8,
    "speech_speed": 1.0,
    "read_aloud": False,
    "brightness": 0.8,
    "dim_after_s": 120,
    "off_after_s": 600,
    "quiet_start": "23:00",
    "quiet_end": "07:00",
    # Off for the whole of quiet hours: nothing from Hermes lights the screen, and a touch, key or
    # press lights it for 30 seconds.
    "off_during_quiet": False,
    "touch_keyboard": "auto",
    "default_profile": "default",
    # After this long with nothing new in the open chat, the desk shows a fresh one; the first
    # message makes it. 4 hours: a morning, an afternoon and an evening each start afresh. 0: never.
    "new_chat_after_s": 14400,
    # Off by default: the desk is one conversation with your agent, like talking to an assistant.
    # On, it shows profiles, side chats, New chat and compaction.
    "conversations": False,
    "accent": "amber",  # the highlight colour, when the look has none
    "font": "",  # the screen's typeface; empty: Lantern's own
    "mic": "",  # an ALSA capture device for voice messages; empty: the first USB microphone
    "touch_calibration": None,  # six numbers, from calibrating on the screen
    # The desk offers itself to Hermes as an MCP server, so Hermes can set home-screen widgets and
    # the desk's colours. Turning it off removes the desk from Hermes's MCP servers.
    "hermes_tools": True,
    # Messages typed or spoken on the desk ask Hermes for short (but complete) answers; the chat
    # itself, which the phone and computer share, is never changed.
    "short_replies": True,
    # The word budget that note gives Hermes; 0 works it out from the screen that sent the message.
    "short_reply_words": 0,
    # The home screen (clock and widgets) after this long without use; 0 never.
    "lock_after_s": 120,
    # What is playing on Spotify, on the home screen, once `lantern spotify` has
    # signed the desk in. Until then this does nothing.
    "now_playing": True,
    # The home screen one widget at a time, large, swiped between; off, small cards beside the clock.
    "widget_pages": False,
    # Without touch: the key that is the one button ("" for the usual ones: the button on the
    # header, a mouse's left button, a small pad's keys).
    "button": "",
    # What the button's three gestures do: a press, two presses, a long hold.
    # Allow once always takes a whole hold, whatever they are (docs/configuration.md, "The one
    # button's gestures").
    "button_press": "next",
    "button_double": "none",
    "button_hold": "talk",
    # A small USB pad with three keys and a knob: what it sends ("": F13 to F18, from `lantern keypad`), and what each
    # key does. The knob always moves and its press always chooses.
    "keypad": "",
    "keypad_left": "back",
    "keypad_middle": "home",
    "keypad_right": "talk",
    # Movement on the screen: pages sliding, sheets fading in. reduced: changes are cuts.
    "motion": "full",
}

def home() -> Path:
    override = os.environ.get("LANTERN_HOME")
    if override:
        return Path(override).expanduser()
    system = SYSTEM_HOME
    if system.is_dir() and os.access(system, os.W_OK):
        return system
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "lantern"


def socket_path(base: Optional[Path] = None) -> Path:
    return (base or home()) / "lantern.sock"


def default_name() -> str:
    host = socket.gethostname().split(".")[0] or "desk"
    return host[:1].upper() + host[1:]


def load(base: Optional[Path] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    raw = read_json((base or home()) / "config.json", {})
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if k in DEFAULTS and isinstance(v, type(DEFAULTS[k]))})
    if not cfg.get("name"):
        cfg["name"] = default_name()
    voice, _ = read_settings_file(settings_path(base))  # settings.toml's [voice] wins
    cfg.update({k: v for k, v in voice.items() if k in DEFAULTS})
    if not cfg.get("stt_model"):
        cfg["stt_model"] = DEFAULTS["stt_model"]
    return cfg


def save(cfg: Dict[str, Any], base: Optional[Path] = None) -> Path:
    directory = base or home()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.json"
    kept = ("url", "name")  # the speech-to-text choices are settings.toml's now
    write_private(path, json.dumps({k: cfg.get(k, DEFAULTS[k]) for k in kept}, indent=2, sort_keys=True) + "\n")
    return path


def key_path(base: Optional[Path] = None) -> Path:
    return (base or home()) / "openrouter-key"


def read_key(base: Optional[Path] = None) -> str:
    """The OpenRouter key, or "" when there is none. Only the service and ``lantern stt-key`` call this."""
    try:
        return key_path(base).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


_CHOICES = {
    "text_size": ("compact", "comfortable", "large"),
    "theme": ("dark", "light", "auto"),
    "touch_keyboard": ("auto", "always"),
    "button_press": ("next", "ok", "back", "menu", "none"),
    "button_double": ("none", "ok", "next", "back", "menu"),
    "button_hold": ("talk", "ok", "next", "back", "menu", "none"),
    "keypad_left": ("back", "home", "talk", "menu", "ok", "next", "none"),
    "keypad_middle": ("home", "back", "talk", "menu", "ok", "next", "none"),
    "keypad_right": ("talk", "home", "back", "menu", "ok", "next", "none"),
    "motion": ("full", "reduced"),
    "display_keys": ("", "off"),
    "display_keymap": ("", "gb", "us"),
}
_BOOLS = ("now_playing", "widget_pages", "read_aloud", "conversations", "hermes_tools", "short_replies", "hermes_screenshots",
          "off_during_quiet")
_UNIT = {"speech_volume": (0.0, 1.0), "speech_speed": (0.7, 1.6), "brightness": (0.05, 1.0),
         "wake_sensitivity": (0.05, 0.95)}
_SECONDS = ("dim_after_s", "off_after_s", "lock_after_s")
_TIMES = ("quiet_start", "quiet_end")
WEEK_S = 7 * 24 * 3600
REPLY_WORDS = (20, 400)  # short_reply_words: the least and most a person may set
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MIC_RE = re.compile(r"^(|[A-Za-z0-9_][A-Za-z0-9_:,=.-]{0,63})$")  # handed to arecord -D, never a shell
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,99}$")
_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_LANGUAGE_RE = re.compile(r"^(|[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?)$")
_WAKE_RE = re.compile(r"^(|[a-z0-9][a-z0-9_]{0,39})$")  # a model's file name, without .onnx
_FB_RE = re.compile(r"^(|[A-Za-z0-9_/][A-Za-z0-9_/.-]{0,63})$")
# A backlight in /sys/class/backlight, by name or path; "none" for none. Never "..".
_BACKLIGHT_RE = re.compile(r"^(|none|[A-Za-z0-9_/][A-Za-z0-9_/.:-]{0,79})$")
_TOUCH_RE = re.compile(r"^(|[A-Za-z0-9_/][A-Za-z0-9_ /.:()-]{0,79})$")
ACCENTS = ("amber", "green", "blue", "white")  # the highlight colours that have a name
ACCENT_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
# A look's name: a file in themes/ (without .toml), or one of the desk's own (theme.PRESETS).
LOOK_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# A typeface by its family name: never quotes, brackets or semicolons.
FONT_RE = re.compile(r"^(|[A-Za-z0-9][A-Za-z0-9 ._-]{0,63})$")
FONT_DIR_RE = re.compile(r"^(|[A-Za-z0-9][A-Za-z0-9._-]{0,63})$")  # a folder in fonts/
THEMES_DIR = "themes"
FONTS_DIR = "fonts"

# Settings only settings.toml (and `lantern config`) can change: no screen can, through the local
# API, so none can move voice recordings to another model or provider, or turn the panel off. The
# screen reads the display_* ones as it starts.
FILE_DEFAULTS: Dict[str, Any] = {
    "stt_model": DEFAULTS["stt_model"],
    "stt_providers": list(DEFAULTS["stt_providers"]),
    "stt_language": DEFAULTS["stt_language"],
    # The screen listens for this phrase, on the desk itself, while it is set. An open
    # microphone is the owner's to turn on, so only the file can.
    "wake_word": "",
    # What the screen says aloud, anyone in the room hears: it is silent until this is set.
    "speaker": "",
    "wake_sensitivity": 0.5,
    "display_fb": "",
    "display_touch": "",
    "display_keys": "",
    "display_keymap": "",
    # The screen switches this off when it sleeps (bl_power): "" for the panel's own.
    "display_backlight": "",
    # The desk's look: one of its own, or a file in themes/. Hermes's colours go over it.
    "colours": "lantern",
    # Hermes may ask for a picture of the screen (its look_at_screen tool). Off unless the person
    # turns it on here: no screen, and nothing Hermes can reach, can change it.
    "hermes_screenshots": False,
}
ALL_DEFAULTS: Dict[str, Any] = {**SETTINGS_DEFAULTS, **FILE_DEFAULTS}

# Settings of the screens Lantern had before the one in screen/. A settings.toml that still sets one
# is fine: it is passed over without a word, and left in the file for the older version to read if
# the desk ever goes back to it.
RETIRED = ("sounds", "sound_volume", "button_approval", "display_rotate", "display_theme", "display_font")

# What Hermes may change through the desk's tools (deskhost.py): how the desk looks, sounds and
# rests, and how it shows chats. Everything else is the owner's alone, for the reason given, which
# is what Hermes is told if it tries (docs/configuration.md, "What Hermes may change").
HERMES_SETTINGS = ("widget_pages", "text_size", "theme", "colours", "accent", "font", "speech_volume",
                   "speech_speed", "read_aloud", "brightness", "dim_after_s", "off_after_s", "quiet_start", "quiet_end",
                   "off_during_quiet", "touch_keyboard", "default_profile", "new_chat_after_s", "conversations", "short_replies",
                   "short_reply_words", "motion", "button_press", "button_double", "button_hold")
_HARDWARE = "It is how the desk's hardware is set up, so it is changed on the desk itself."
OWNER_ONLY: Dict[str, str] = {
    "lock_after_s": "The lock is the owner's: Hermes can lock the desk, but never keep it from locking.",
    "now_playing": "Whether anyone in the room can see what is playing is the owner's to decide.",
    "hermes_tools": "Which tools Hermes has is the owner's to decide.",
    "hermes_screenshots": "Whether Hermes may see the screen is the owner's to decide, in settings.toml only.",
    "button": "It decides how approvals are answered, which is the owner's alone.",
    "keypad": _HARDWARE, "keypad_left": _HARDWARE, "keypad_middle": _HARDWARE, "keypad_right": _HARDWARE,
    "stt_model": "Where voice messages are sent is the owner's to decide.",
    "stt_providers": "Where voice messages are sent is the owner's to decide.",
    "stt_language": "Where voice messages are sent is the owner's to decide.",
    "wake_word": "When the microphone is open is the owner's to decide, in settings.toml only.",
    "wake_sensitivity": "When the microphone is open is the owner's to decide, in settings.toml only.",
    "mic": _HARDWARE, "speaker": _HARDWARE, "touch_calibration": _HARDWARE, "display_fb": _HARDWARE,
    "display_touch": _HARDWARE, "display_keys": _HARDWARE, "display_keymap": _HARDWARE,
    "display_backlight": _HARDWARE,
}


def hermes_may_not(key: str) -> str:
    """Why Hermes may not change ``key``, or "" when it may."""
    if key in HERMES_SETTINGS:
        return ""
    if key not in ALL_DEFAULTS:
        return f"There is no setting called {key}."
    return OWNER_ONLY.get(key, "It is the owner's to change.")


# The variables /etc/default/lantern-display set, before settings.toml, and the setting each became.
DISPLAY_ENV = {"display_fb": "LANTERN_DISPLAY_FB", "display_touch": "LANTERN_DISPLAY_TOUCH",
               "display_keys": "LANTERN_DISPLAY_KEYS", "display_keymap": "LANTERN_DISPLAY_KEYMAP",
               "mic": "LANTERN_DISPLAY_MIC"}

# The file's sections, in order, and what each is for. A setting may be written in any section (or
# none): they are there for reading.
SECTIONS: Dict[str, str] = {
    "screen": "How the desk looks",
    "chats": "Who the desk talks to, and its chats",
    "sleep": "Resting, switching off and quiet hours",
    "sound": "Replies read aloud",
    "voice": "Voice messages, turned into text through OpenRouter. The key is never here: lantern stt-key",
    "keys": "A button or a keyboard, for a screen without touch",
    "display": "The panel. Read as the screen starts: sudo systemctl restart lantern-screen",
    "hermes": "What the desk offers Hermes",
}

# What each setting does, and its section. `lantern config` shows these, a test keeps
# docs/configuration.md in step, and the file carries them as comments.
SETTINGS_INFO: Dict[str, Tuple[str, str]] = {
    "text_size": ("screen", "How big the text is"),
    "theme": ("screen", "Colours. auto is light from 07:00 to 19:00"),
    "colours": ("screen", "The desk's look: lantern, ember, forest, ocean, rose, mono, or the name of a file "
                          "in themes/ beside this one. Hermes may put its own colours over it until it, or "
                          "this, changes again"),
    "accent": ("screen", "The highlight colour, when the look does not set one"),
    "font": ("screen", "The screen's typeface: a font family installed on the desk, or one in fonts/ "
                       "beside this file. Empty: Lantern's own"),
    "brightness": ("screen", "How bright the backlight is, on a panel whose backlight has levels"),
    "motion": ("screen", "Movement on the screen: pages that slide and sheets that fade in. reduced: each "
                         "change is a cut"),
    "touch_keyboard": ("screen", "When the screen offers a keyboard of its own to a touch"),
    "default_profile": ("chats", "The bot (a Hermes profile) the desk talks to"),
    "new_chat_after_s": ("chats", "Seconds with nothing new in the open chat before the desk shows a fresh one "
                                  "(the first message makes it, and the earlier chat is a key or tap away). "
                                  "14400 is 4 hours. 0: never"),
    "conversations": ("chats", "On, the screen also names the open chat and lists side chats. Off, the desk is one conversation with the default bot"),
    "short_replies": ("chats", "Ask Hermes for short but complete answers to what is sent from the desk. The "
                               "chat itself, shared with the phone and computer, is not changed"),
    "short_reply_words": ("chats", "The most words a short answer should have. 0: as many as the screen "
                                   "shows at once (about 55 on the 2.8 inch panel)"),
    "now_playing": ("sleep", "Show what is playing on Spotify on the home screen, where anyone in "
                             "the room can see it. Needs lantern spotify once"),
    "widget_pages": ("sleep", "Show the home screen's widgets one at a time, each as large as fits, and swipe "
                              "between them. Off: small cards beside the clock"),
    "dim_after_s": ("sleep", "Seconds with nothing new before the screen rests on its home screen (the "
                             "clock and widgets), if lock_after_s is not sooner. 0: never"),
    "off_after_s": ("sleep", "Seconds with nothing new before the screen switches off. 0: never"),
    "lock_after_s": ("sleep", "Seconds without use before the screen goes back to its home screen (the clock "
                              "and widgets): at this or dim_after_s, whichever is sooner. 0: never"),
    "quiet_start": ("sleep", "When quiet hours begin: the screen goes off at dim_after_s, and a "
                             "message in a chat it is not showing does not wake it"),
    "quiet_end": ("sleep", "When quiet hours end. They may run past midnight"),
    "off_during_quiet": ("sleep", "Keep the screen off for the whole of quiet hours, even with a question "
                                  "waiting: nothing from Hermes lights it, and a touch, key or press lights it "
                                  "for 30 seconds"),
    "read_aloud": ("sound", "Speak each reply as Hermes writes it: only answers to what was asked at "
                            "the desk, and only with speaker set"),
    "speaker": ("sound", "The speaker for replies read aloud, as an ALSA device "
                         "(screen/device/speaker.sh sets up a Bluetooth one). Empty: it never speaks"),
    "speech_volume": ("sound", "How loud replies are read aloud"),
    "speech_speed": ("sound", "How fast replies are read aloud: 1 is the voice's own pace, and its "
                              "pitch stays the same"),
    "mic": ("voice", "The microphone, as an ALSA device (arecord -L lists them). Empty: the first USB "
                     "microphone"),
    "stt_model": ("voice", "The OpenRouter speech-to-text model"),
    "stt_providers": ("voice", "OpenRouter providers to ask first, in order; then any other"),
    "stt_language": ("voice", "The language you speak. Empty: detected, which is a little slower"),
    "wake_word": ("voice", "Say this to talk, with nothing to press: hey_hermes, hey_jarvis, alexa, hey_mycroft, "
                           "or the name of a model file in /opt/lantern-screen/wake. The microphone stays open, and the "
                           "phrase is recognised on the desk itself. Empty: off"),
    "wake_sensitivity": ("voice", "How readily the wake word is heard. Higher hears it more easily, and "
                                  "mistakes other things for it more often"),
    "button": ("keys", "The key that is the one button, everywhere: a key that never types. Empty: the "
                       "usual ones (the button on the header, a mouse's left button, a small pad's keys)"),
    "button_press": ("keys", "What a press of the button does. ok chooses, next moves on, "
                             "back goes back, menu opens the menu, none does nothing"),
    "button_double": ("keys", "What two quick presses do, as for a press. none: a press acts at once, not "
                              "waiting for a second"),
    "button_hold": ("keys", "What a long hold does, as for a press, or talk: push to talk. One gesture must move "
                            "on and one must choose; Allow once always takes a whole hold"),
    "keypad": ("keys", "What a small USB pad with three keys and a knob sends: its left, middle and right "
                       "keys, then the knob turned anticlockwise, turned clockwise and pressed. Empty: f13 to "
                       "f18, which sudo lantern keypad gives it"),
    "keypad_left": ("keys", "What the pad's left key does. home goes to the widgets, and from them to the "
                            "apps, talk is push to talk while it is held, and the rest are as for the button"),
    "keypad_middle": ("keys", "What the pad's middle key does, as for the left"),
    "keypad_right": ("keys", "What the pad's right key does, as for the left"),
    "touch_calibration": ("display", "Six numbers lining the touch panel up with the picture, from Line up "
                                     "the stylus in the screen's menu. [] or not set: not calibrated"),
    "display_fb": ("display", "Which framebuffer is the panel: a driver's name such as fb_ili9341, or a "
                              "device such as /dev/fb1. Empty: found by itself"),
    "display_touch": ("display", "The touch panel: a device such as /dev/input/event0, its name, or off. "
                                 "Empty: found by itself"),
    "display_keys": ("display", "off: read no keyboards, mice or buttons. Empty: every one plugged in"),
    "display_keymap": ("display", "The keyboard's layout for typing. Empty: the Pi's own, else us"),
    "display_backlight": ("display", "The backlight the screen switches off as it sleeps: a name in "
                                     "/sys/class/backlight, or none to draw a black screen instead. Empty: the "
                                     "panel's own, found by itself"),
    "hermes_tools": ("hermes", "Offer the desk to Hermes as an MCP server, so Hermes can set the lock "
                               "screen's widgets and the desk's colours"),
    "hermes_screenshots": ("hermes", "Let Hermes see a picture of the screen when it asks (look_at_screen). "
                                     "Never of the home screen or an app, while the desk is set up, resting or off, or while "
                                     "you type; the screen says so each time. Only this file can turn it on"),
}


# Names the ``button`` setting takes, besides a key's number (Linux's own, linux/input-event-codes.h).
KEY_NAMES: Dict[str, int] = {
    "voice": 0x246, "ok": 0x160, "select": 0x161, "pause": 119, "scrolllock": 70, "insert": 110, "menu": 139,
    "playpause": 164, "nextsong": 163, "previoussong": 165, "mute": 113, "home": 102, "end": 107,
    "printscreen": 99, "compose": 127,
    **{f"f{n}": code for n, code in zip(range(1, 11), range(59, 69))}, "f11": 87, "f12": 88,
    **{f"f{n}": code for n, code in zip(range(13, 25), range(183, 195))},
}
# The keys that type, or change what is typed: letters, digits and punctuation, Space, Enter,
# Backspace, Tab, Esc, Shift, Ctrl, Alt, Super and Caps Lock.
_TYPING = (set(range(1, 59)) - {55}) | {86, 96, 97, 100, 125, 126}


def button_ok(name: str) -> bool:
    """Whether the ``button`` setting can be ``name``: empty, or a key that never types (one of
    :data:`KEY_NAMES`, or a key's number)."""
    name = name.strip().lower()
    code = int(name) if name.isascii() and name.isdigit() else KEY_NAMES.get(name, 0)
    return not name or (0 < code < 0x300 and code not in _TYPING)


# Names the ``keypad`` setting takes besides KEY_NAMES and a key's number: keys that type are fine on a
# pad, since a pad never types.
PAD_KEY_NAMES: Dict[str, int] = {
    **KEY_NAMES, "volumedown": 114, "volumeup": 115, "wheelup": 0x300, "wheeldown": 0x301,
    "up": 103, "down": 108, "left": 105, "right": 106, "enter": 28, "space": 57, "esc": 1, "tab": 15,
    "backspace": 14, "pageup": 104, "pagedown": 109, "stop": 166, "brightnessup": 225, "brightnessdown": 224,
    **{c: 16 + i for i, c in enumerate("qwertyuiop")}, **{c: 30 + i for i, c in enumerate("asdfghjkl")},
    **{c: 44 + i for i, c in enumerate("zxcvbnm")}, **{c: 2 + i for i, c in enumerate("1234567890")},
}


def keypad_ok(value: str) -> bool:
    """Whether the ``keypad`` setting can be ``value``: empty, or six different keys."""
    names = value.lower().split()
    return not names or (len(names) == 6 and len(set(names)) == 6 and all(n in PAD_KEY_NAMES for n in names))


GESTURES = ("button_press", "button_double", "button_hold")


def gestures_problem(values: Dict[str, Any]) -> str:
    """Why the button's gestures in ``values`` (any not there at their defaults) would leave the
    button stuck, in a sentence, or "" when they would not. One gesture must move through a list
    and one must choose, or a desk with only the button could not get about."""
    does = {key: values.get(key, SETTINGS_DEFAULTS[key]) for key in GESTURES}
    if not any(v in ("next", "menu") for v in does.values()):
        return ("The button would be stuck, with nothing to move through a list: one of button_press, "
                "button_double and button_hold must be next or menu.")
    if "ok" not in does.values() and does["button_hold"] != "talk":
        return ("The button would be stuck, with nothing to choose: one of button_press, button_double and "
                "button_hold must be ok, or button_hold talk.")
    return ""


# -- checking values ------------------------------------------------------------------------------

def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _either(options: Any) -> str:
    words = [f'"{o}"' for o in options]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def allowed(key: str) -> str:
    """What ``key`` takes, in words."""
    if key in _CHOICES:
        return _either(_CHOICES[key])
    if key in _BOOLS:
        return "true or false"
    if key in _UNIT:
        return f"a number from {_UNIT[key][0]:g} to {_UNIT[key][1]:g}"
    if key in _SECONDS:
        return "seconds, from 0 to 86400"
    if key == "new_chat_after_s":
        return f"seconds, from 0 (never) to {WEEK_S} (a week)"
    if key == "short_reply_words":
        return f"0 (from the screen), or {REPLY_WORDS[0]} to {REPLY_WORDS[1]}"
    if key in _TIMES:
        return 'a time, "HH:MM"'
    if key == "accent":
        return _either(ACCENTS) + ', or a colour like "#3fb6ff" that reads on black'
    return {
        "default_profile": "a bot's name (lantern bot lists them)",
        "mic": 'an ALSA device such as "plughw:CARD=Device,DEV=0", or ""',
        "speaker": 'an ALSA device such as "bluealsa", or ""',
        "button": 'a key that never types: "f13" to "f24", "f1" to "f12", "pause", "scrolllock", "insert", '
                  '"menu", "home", "end", "printscreen", "compose", "playpause", "mute", "ok", "select", '
                  '"voice", a key\'s number, or ""',
        "keypad": 'six keys, such as "a b c volumedown volumeup mute", or ""',
        "touch_calibration": "six numbers, or []",
        "stt_model": 'an OpenRouter model, such as "openai/whisper-large-v3-turbo"',
        "stt_providers": 'a list of OpenRouter providers, such as ["groq", "deepinfra"], or []',
        "stt_language": 'a language code such as "en", or ""',
        "wake_word": 'a phrase\'s model, such as "hey_hermes", or ""',
        "display_fb": 'a framebuffer\'s driver name or device, or ""',
        "display_touch": 'a device, a device\'s name, "off", or ""',
        "colours": 'a look: "lantern", "ember", "forest", "ocean", "rose", "mono", or a file\'s name in themes/',
        "font": 'a font family\'s name, such as "Atkinson Hyperlegible", or ""',
        "display_backlight": 'a name in /sys/class/backlight, "none", or ""',
    }.get(key, "")


def check_setting(key: str, value: Any, clamp: bool = False) -> Any:
    """``value`` as ``key`` keeps it, or a ValueError that says in a sentence what it takes.

    With ``clamp``, a number past either end of its range is brought within it rather than
    refused, as the screen's sliders expect."""
    if key in RETIRED:
        raise ValueError(f"{key} was for a screen Lantern no longer has. lantern config lists the settings.")
    if key not in ALL_DEFAULTS:
        raise ValueError(f"There is no setting called {key}. lantern config lists them.")
    bad = ValueError(f"{key} takes {allowed(key)}.")
    if key in _CHOICES:
        if value not in _CHOICES[key]:
            raise bad
        return value
    if key in _BOOLS:
        if not isinstance(value, bool):
            raise bad
        return value
    if key in _UNIT:
        low, high = _UNIT[key]
        if not _number(value) or (not clamp and not low <= value <= high):
            raise bad
        return round(min(max(float(value), low), high), 3)
    if key in _SECONDS:
        if not _number(value) or not 0 <= value <= 24 * 3600:
            raise bad
        return int(value)
    if key == "new_chat_after_s":
        if not _number(value) or (not clamp and not 0 <= value <= WEEK_S):
            raise bad
        return int(min(max(value, 0), WEEK_S))
    if key == "short_reply_words":
        low, high = REPLY_WORDS
        if not _number(value) or (not clamp and value != 0 and not low <= value <= high):
            raise bad
        return 0 if value <= 0 else int(min(max(value, low), high))
    if key in _TIMES:
        if not isinstance(value, str) or not _TIME_RE.match(value):
            raise bad
        return value
    if key == "default_profile":
        if not isinstance(value, str) or not 0 < len(value.strip()) <= 64 or not value.strip().isprintable():
            raise bad
        return value.strip()
    if key == "touch_calibration":
        if value is None or value == []:
            return None
        if not (isinstance(value, list) and len(value) == 6 and all(_number(v) and abs(v) <= 1e6 for v in value)):
            raise bad
        return [float(v) for v in value]
    if key == "stt_providers":
        if not (isinstance(value, list) and len(value) <= 10
                and all(isinstance(v, str) and _PROVIDER_RE.match(v) for v in value)):
            raise bad
        return list(value)
    if not isinstance(value, str):
        raise bad
    if key == "button":
        if not button_ok(value):
            raise bad
        return value.strip().lower()
    if key == "keypad":
        if not keypad_ok(value):
            raise bad
        return " ".join(value.lower().split())
    if key == "accent":
        if value in ACCENTS:
            return value
        if not ACCENT_HEX_RE.match(value):
            raise bad
        from .theme import contrast, rgb  # the module reads this one, so not at the top

        if contrast(rgb(value), (0, 0, 0)) < 4.5:
            raise ValueError(f"accent {value} is too dark to read on the black screen; pick a brighter colour.")
        return value.lower()
    if key == "font":
        value = " ".join(value.split())
    pattern = {"mic": _MIC_RE, "speaker": _MIC_RE, "stt_model": _MODEL_RE, "stt_language": _LANGUAGE_RE, "display_fb": _FB_RE,
               "wake_word": _WAKE_RE,
               "display_touch": _TOUCH_RE, "colours": LOOK_RE, "font": FONT_RE,
               "display_backlight": _BACKLIGHT_RE}.get(key)
    if pattern is None or not pattern.match(value) or (key == "display_backlight" and ".." in value):
        raise bad
    return value


def parse_setting(key: str, text: str) -> Any:
    """A value as typed on a command line (``read_aloud=on``, ``dim_after_s=300``, ``mic=``,
    ``stt_providers=groq,deepinfra``), checked. TOML's own forms work too (``"text"``, ``[1, 2]``)."""
    text = text.strip()
    value: Any = text
    if text[:1] in ('"', "[") or text in ("true", "false"):
        with contextlib.suppress(tomllib.TOMLDecodeError):
            value = tomllib.loads(f"v = {text}")["v"]
    if isinstance(value, str):
        lowered = text.lower()
        if key in _BOOLS:
            value = (True if lowered in ("true", "on", "yes", "1") else False if lowered in ("false", "off", "no", "0")
                     else text)
        elif key in _UNIT or key in _SECONDS or key in ("new_chat_after_s", "short_reply_words"):
            with contextlib.suppress(ValueError):
                value = float(text)
                if value.is_integer():
                    value = int(value)
        elif key == "stt_providers":
            value = [p.strip() for p in text.split(",") if p.strip()]
        elif key == "touch_calibration":
            with contextlib.suppress(ValueError):
                value = [float(v) for v in text.split(",")]
    return check_setting(key, value)


def clean_settings(raw: Any) -> Dict[str, Any]:
    """The screens' settings in ``raw``, each checked (numbers brought within range). Anything
    else is dropped, including the settings only the file can change."""
    out: Dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for key in SETTINGS_DEFAULTS:
        if key in raw:
            with contextlib.suppress(ValueError):
                out[key] = check_setting(key, raw[key], clamp=True)
    return out


# -- a settings screen ---------------------------------------------------------------------------------

# In the file only, yet a screen may change it too (settings.set): it is only how the desk looks.
SCREEN_FILE = ("colours",)
# What restore-all on a screen leaves alone: calibrating sets it, and the touch panel needs it.
KEEP_ON_RESTORE = ("touch_calibration",)

# Each setting's name on a settings screen.
LABELS: Dict[str, str] = {
    "text_size": "Text size", "theme": "Theme", "colours": "Look", "accent": "Highlight colour", "font": "Typeface",
    "brightness": "Brightness", "touch_keyboard": "On-screen keyboard", "default_profile": "Bot",
    "new_chat_after_s": "New chat after", "conversations": "Many chats", "short_replies": "Short answers",
    "short_reply_words": "Words in a short answer", "now_playing": "Spotify on the home screen", "widget_pages": "Widgets as pages", "dim_after_s": "Rest after", "off_after_s": "Off after",
    "lock_after_s": "Home screen after", "quiet_start": "Quiet from", "quiet_end": "Quiet until",
    "off_during_quiet": "Off all through quiet hours", "read_aloud": "Read replies aloud",
    "speech_volume": "Reading volume", "speech_speed": "Reading speed", "mic": "Microphone", "stt_model": "Speech to text model", "stt_providers": "Speech to text providers",
    "stt_language": "Language you speak", "button": "The one button",
    "button_press": "Button: a press", "button_double": "Button: two presses", "button_hold": "Button: a hold",
    "keypad": "Keypad's keys", "keypad_left": "Keypad: left key", "keypad_middle": "Keypad: middle key",
    "keypad_right": "Keypad: right key", "motion": "Movement",
    "touch_calibration": "Touch calibration", "display_fb": "Panel",
    "display_touch": "Touch panel", "display_keys": "Keyboards",
    "display_keymap": "Keyboard layout", "display_backlight": "Backlight",
    "hermes_tools": "Hermes's desk tools", "hermes_screenshots": "Hermes may see the screen",
}
_STEP_SECONDS = (0, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200)
_STEP_NEW_CHAT = (0, 1800, 3600, 7200, 14400, 28800, 43200, 86400, WEEK_S)
_STEP_WORDS = (0, 20, 30, 40, 55, 80, 120, 200, 400)
_CHOICE_LABELS: Dict[str, Dict[Any, str]] = {
    "theme": {"auto": "Auto (light by day)"},
    **{key: {"ok": "OK", "next": "Next", "back": "Back", "menu": "The menu", "talk": "Talk", "none": "Nothing"}
       for key in ("button_press", "button_double", "button_hold")},
    **{key: {"home": "Widgets, then apps", "back": "Back", "talk": "Hold to talk", "menu": "The menu", "ok": "OK",
             "next": "Next", "none": "Nothing"} for key in ("keypad_left", "keypad_middle", "keypad_right")},
    "motion": {"full": "Full", "reduced": "Reduced"},
    "touch_keyboard": {"auto": "When no keyboard is plugged in", "always": "Always"},
    "display_keys": {"": "Every one plugged in", "off": "None"},
    "display_keymap": {"": "The Pi's own", "gb": "British (gb)", "us": "American (us)"},
}
_EMPTY: Dict[str, str] = {
    "font": "Lantern's own", "mic": "The first USB microphone",
    "button": "The usual ones", "keypad": "F13 to F18", "stt_language": "Found by itself", "display_fb": "Found by itself",
    "display_touch": "Found by itself", "display_backlight": "The panel's own",
}


def _seconds(n: float) -> str:
    n = int(n)
    if n <= 0:
        return "Never"
    for size, one, many in ((WEEK_S, "week", "weeks"), (86400, "day", "days"), (3600, "hour", "hours")):
        if n >= size and n % size == 0:
            return f"{n // size} {one if n == size else many}"
    if n >= 60 and n % 60 == 0:
        return f"{n // 60} min"
    return f"{n} s"


def say_value(key: str, value: Any) -> str:
    """``value`` of ``key`` as a person reads it on a settings screen."""
    if key in _BOOLS:
        return "On" if value else "Off"
    if key in _SECONDS or key == "new_chat_after_s":
        return _seconds(value if _number(value) else 0)
    if key in _UNIT:
        return f"{round(float(value or 0) * 100)}%"
    if key == "short_reply_words":
        return "As the screen fits" if not value else f"{int(value)} words"
    if key == "touch_calibration":
        return "Calibrated" if value else "Not calibrated"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "None"
    named = _CHOICE_LABELS.get(key, {})
    if value in named:
        return named[value]
    if value == "" and key in _EMPTY:
        return _EMPTY[key]
    if key in _CHOICES or key == "colours" or (key == "accent" and value in ACCENTS):
        return str(value).capitalize()
    return str(value)


def describe(values: Dict[str, Any], looks: List[str], profiles: List[str], fonts: List[str]) -> Dict[str, Any]:
    """Every setting, for a settings screen (docs/local-api.md, "A settings screen"): what it is,
    what it takes, its value and default, and the choices to pick from. ``values`` are the
    settings now (``colours`` as the look's name); the rest are what only the desk knows."""
    out = []
    for key, (section, about) in SETTINGS_INFO.items():
        value, default = values.get(key, ALL_DEFAULTS[key]), ALL_DEFAULTS[key]
        screen = (key in SETTINGS_DEFAULTS or key in SCREEN_FILE) and key not in KEEP_ON_RESTORE
        kind, free = "fixed", False
        options: List[Any] = []
        if not screen:
            pass
        elif key in _BOOLS:
            kind, options = "bool", [True, False]
        elif key in _CHOICES:
            kind, options = "choice", list(_CHOICES[key])
        elif key in _SECONDS:
            kind, options = "number", list(_STEP_SECONDS)
        elif key == "new_chat_after_s":
            kind, options = "number", list(_STEP_NEW_CHAT)
        elif key == "short_reply_words":
            kind, options = "number", list(_STEP_WORDS)
        elif key in _UNIT:
            low, high = _UNIT[key]
            steps = (i / 10 for i in range(int(high * 10) + 1))
            kind, options = "number", sorted({low, *(s for s in steps if s >= low)})
        elif key in _TIMES:
            kind, options = "time", [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]
        elif key == "colours":
            kind, options = "choice", list(looks)
        elif key == "default_profile":
            kind, options = "choice", list(profiles) or [value]
        elif key == "accent":
            kind, options, free = "text", list(ACCENTS), True
        elif key == "font":
            kind, options, free = "text", [""] + list(fonts), True
        elif key == "button":
            kind, options, free = "text", ["", "f13", "f14", "f15", "pause", "scrolllock", "insert"], True
        else:  # mic and anything else typed
            kind, options, free = "text", [""], True
        if kind == "number" and _number(value) and value not in options:
            options = sorted(options + [value], key=float)
        elif kind == "time" and value not in options:
            options = sorted(options + [value])
        elif kind != "fixed" and value not in options:
            options = [value] + options
        out.append({"key": key, "section": section, "label": LABELS.get(key, key), "about": about,
                    "takes": allowed(key) or "", "kind": kind, "value": value, "shown": say_value(key, value),
                    "default": default, "default_shown": say_value(key, default),
                    "choices": [{"value": v, "label": say_value(key, v)} for v in options], "free": free,
                    "screen": screen, "hermes": key in HERMES_SETTINGS})
    return {"sections": [{"name": n, "about": a} for n, a in SECTIONS.items()], "settings": out}


# -- settings.toml ----------------------------------------------------------------------------------

def config_dir(base: Optional[Path] = None) -> Path:
    """Where settings.toml is: ``$LANTERN_CONFIG``, else ``/etc/lantern`` for the desk's own
    service (once the installer has given it that folder), else beside the rest of the desk's
    files."""
    override = os.environ.get("LANTERN_CONFIG")
    if override:
        return Path(override).expanduser()
    base = base or home()
    if base == SYSTEM_HOME and ((SYSTEM_CONFIG / SETTINGS_FILE).exists() or os.access(SYSTEM_CONFIG, os.W_OK)):
        return SYSTEM_CONFIG
    return base


def settings_path(base: Optional[Path] = None) -> Path:
    return config_dir(base) / SETTINGS_FILE


def widgets_dir(base: Optional[Path] = None) -> Path:
    """Where the owner's widgets are kept as files, beside settings.toml: /etc/lantern/widgets."""
    return config_dir(base) / "widgets"


def apps_dir(base: Optional[Path] = None) -> Path:
    """Where the owner's mini apps are kept as files, beside settings.toml: /etc/lantern/apps."""
    return config_dir(base) / "apps"


def themes_dir(base: Optional[Path] = None) -> Path:
    """Where the looks are kept as files, beside settings.toml: /etc/lantern/themes."""
    return config_dir(base) / THEMES_DIR


def fonts_dir(base: Optional[Path] = None) -> Path:
    """Where typefaces are dropped in, beside settings.toml: /etc/lantern/fonts."""
    return config_dir(base) / FONTS_DIR


def toml_value(value: Any) -> str:
    """``value`` written as TOML, on one line."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")  # a JSON string is TOML's
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    raise TypeError(f"no TOML for {value!r}")


def _wrap(text: str, width: int = 98) -> List[str]:
    lines, line = [], "#"
    for word in text.split():
        if len(line) + 1 + len(word) > width and line != "#":
            lines.append(line)
            line = "#"
        line += " " + word
    return lines + [line]


HEADER = """\
# Lantern's settings.
#
# Change a line (with sudo), or run `lantern config set KEY=VALUE`, and the desk picks it up within
# a few seconds. `lantern config check` says if anything here is wrong: a value it cannot use is
# left out and its default used instead. A setting still commented out has its default, which a
# later version of Lantern may improve. docs/configuration.md describes every one.
#
# Updates never change this file, except to bring it up to a new layout (schema, below), and then
# the old file is kept beside it. No secret is kept here: the sign-in is `lantern signin`, the
# OpenRouter key `lantern stt-key`.
"""

# The file's layout. A later Lantern that renames or reshapes a setting raises it, and moves a
# file written for an older one across (MIGRATIONS), keeping the old file beside it.
SCHEMA = 1
# From each layout to the next: the settings a file sets (name: value, before checking) in, the
# same in the new layout out, with a sentence for each change. Empty until a setting changes.
MIGRATIONS: Dict[int, Callable[[Dict[str, Any]], Tuple[Dict[str, Any], List[str]]]] = {}
# What someone may paste here by mistake: a key or a token. The file is readable by everyone.
_SECRET_RE = re.compile(r"(sk-or-v1-|sk-ant-|sk-[A-Za-z0-9]{20,}|ghp_|github_pat_|xox[bap]-|tskey-|"
                        r"-----BEGIN [A-Z ]*PRIVATE KEY|eyJ[A-Za-z0-9_-]{20,}\.)")


def template(values: Optional[Dict[str, Any]] = None) -> str:
    """A whole settings.toml: every setting under its section, with what it does and what it takes.
    Those in ``values`` are set; the rest are commented out at their default."""
    values = values or {}
    out = [HEADER.rstrip("\n"), "", f"schema = {SCHEMA}"]
    for section, about in SECTIONS.items():
        out += ["", ""] + _wrap(about) + [f"[{section}]"]
        for key, (where, text) in SETTINGS_INFO.items():
            if where != section:
                continue
            out += [""] + _wrap(f"{text}. Takes {allowed(key)}.")
            if key in values and values[key] is not None:
                out.append(f"{key} = {toml_value(values[key])}")
            else:
                default = ALL_DEFAULTS[key]
                out.append(f"# {key} = {toml_value([] if default is None else default)}")
    return "\n".join(out) + "\n"


def _flatten(data: Dict[str, Any]):
    for name, value in data.items():
        if isinstance(value, dict) and name in SECTIONS:
            for key, inner in value.items():
                yield f"[{name}] {key}", key, inner
        else:
            yield name, name, value


class SettingsFileError(ValueError):
    """settings.toml cannot be used at all: it is not TOML, or cannot be read."""


def parse_settings(text: str, name: str = SETTINGS_FILE) -> Tuple[Dict[str, Any], List[str]]:
    """The settings ``text`` sets, each checked, and the problems found, in sentences. Text that
    is not TOML sets nothing."""
    try:
        return parse_settings_strict(text, name)
    except SettingsFileError as exc:
        return {}, [str(exc)]


def parse_settings_strict(text: str, name: str = SETTINGS_FILE) -> Tuple[Dict[str, Any], List[str]]:
    """As :func:`parse_settings`, but text that is not TOML raises :class:`SettingsFileError`."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsFileError(f"{name} is not valid TOML ({exc}), so none of it is used until it is "
                                "fixed.") from None
    values: Dict[str, Any] = {}
    problems: List[str] = []
    schema = data.pop("schema", 1)  # a file from before there was a layout number is the first
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        problems.append(f"schema must be a whole number, such as {SCHEMA}; this is read as {SCHEMA}.")
        schema = SCHEMA
    newer = schema > SCHEMA
    entries = list(_flatten(data))
    if schema < SCHEMA:  # an older layout: read through the migrations, in memory
        first: Dict[str, Any] = {}
        where_of: Dict[str, str] = {}
        for where, key, value in entries:
            if key not in first:
                first[key], where_of[key] = value, where
        moved, _ = migrate(first, schema)
        entries = [(where_of.get(key, key), key, value) for key, value in moved.items()]
    seen: Dict[str, str] = {}
    for where, key, value in entries:
        if isinstance(value, str) and _SECRET_RE.search(value):
            problems.append(f"{where} looks like a key or a token. Everyone on the desk can read this file: take "
                            "it out, and give a key with lantern stt-key (the sign-in with lantern signin).")
            continue
        if key in RETIRED:
            continue
        if key not in ALL_DEFAULTS:
            if newer:
                problems.append(f"{where} is from a newer Lantern (this file's layout is {schema}; this version "
                                f"reads {SCHEMA}), so it is left as it is.")
            else:
                problems.append(f"{where}: there is no setting called {key}" +
                                (f" (the sections are {', '.join(SECTIONS)})." if isinstance(value, dict) else "."))
            continue
        if key in seen:
            problems.append(f"{where}: {key} is set twice (first as {seen[key]}); the first is used.")
            continue
        seen[key] = where
        try:
            values[key] = check_setting(key, value)
        except ValueError as exc:
            problems.append(f"{where}: {exc} Its default is used.")
    stuck = gestures_problem(values) if any(k in values for k in GESTURES) else ""
    if stuck:
        for key in GESTURES:
            values.pop(key, None)
        problems.append(f"{stuck} The button's gestures are at their defaults until that is fixed.")
    return values, problems


def migrate(raw: Dict[str, Any], schema: int) -> Tuple[Dict[str, Any], List[str]]:
    """Settings written for layout ``schema`` (name: value), in this version's layout, with a
    sentence for each change. A file from a newer layout is left as it is."""
    notes: List[str] = []
    while schema < SCHEMA and schema in MIGRATIONS:
        raw, said = MIGRATIONS[schema](dict(raw))
        notes += said
        schema += 1
    return raw, notes


def file_schema(text: str) -> int:
    """The layout a settings.toml says it is written for (1 when it does not say)."""
    try:
        schema = tomllib.loads(text).get("schema", 1)
    except tomllib.TOMLDecodeError:
        return SCHEMA
    return schema if isinstance(schema, int) and not isinstance(schema, bool) and schema >= 1 else SCHEMA


def migrate_settings_file(base: Optional[Path] = None) -> List[str]:
    """Bring settings.toml up to this version's layout, if it is older: the old file is kept beside
    it (settings.toml.schema-N), every comment and value kept, only the moved settings changed.
    Returns what changed, in sentences; nothing when the file is current, newer, or broken."""
    path = settings_path(base)
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    schema = file_schema(text)
    if schema >= SCHEMA:
        return []
    data.pop("schema", None)
    before = {key: value for _, key, value in _flatten(data)}
    after, notes = migrate(before, schema)
    changes: Dict[str, Any] = {k: None for k in before if k not in after}
    changes.update({k: v for k, v in after.items() if before.get(k) != v and k in ALL_DEFAULTS})
    write_file(path.with_name(f"{path.name}.schema-{schema}"), text, 0o644)
    new = edit_settings_text(text, changes)
    line = f"schema = {SCHEMA}"
    if re.search(r"^schema\s*=", new, flags=re.M):
        new = re.sub(r"^schema\s*=.*$", line, new, count=1, flags=re.M)
    else:  # before the first section, after the opening comments
        lines = new.splitlines()
        at = next((i for i, row in enumerate(lines) if row.strip() and not row.lstrip().startswith("#")), len(lines))
        lines[at:at] = [line, ""]
        new = "\n".join(lines) + "\n"
    write_file(path, new, 0o644)
    return notes or [f"settings.toml moved from layout {schema} to {SCHEMA}."]


def read_settings_file(path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """What settings.toml at ``path`` sets, and its problems. A missing file sets nothing, and one
    that cannot be used sets nothing and says why."""
    try:
        return read_settings_strict(path)
    except SettingsFileError as exc:
        return {}, [str(exc)]


def read_settings_strict(path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """As :func:`read_settings_file`, but a file that cannot be used raises
    :class:`SettingsFileError`."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, []
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsFileError(f"{path} cannot be read: {getattr(exc, 'strerror', None) or exc}.") from None
    return parse_settings_strict(text, str(path))


def _key_line(key: str, commented: bool) -> re.Pattern:
    lead = r"#+[ \t]*" if commented else ""  # no backslash inside an f-string's braces before Python 3.12
    return re.compile(rf"^\s*{lead}{re.escape(key)}\s*=")


def edit_settings_text(text: str, changes: Dict[str, Any]) -> str:
    """``text`` with each setting in ``changes`` set, line by line, keeping every other line as it
    was. ``None`` puts a setting back to its default (its line commented out)."""
    lines = text.splitlines()
    for key, value in changes.items():
        active = [i for i, line in enumerate(lines) if _key_line(key, False).match(line)]
        if value is None:
            for i in active:
                lines[i] = "# " + lines[i].lstrip()
            continue
        line = f"{key} = {toml_value(value)}"
        if active:
            lines[active[0]] = line
            for i in reversed(active[1:]):
                del lines[i]
            continue
        commented = [i for i, row in enumerate(lines) if _key_line(key, True).match(row)]
        if commented:
            lines[commented[0]] = line
            continue
        section = SETTINGS_INFO.get(key, ("", ""))[0]
        header = next((i for i, row in enumerate(lines) if row.strip() == f"[{section}]"), None)
        if header is None:
            lines += ["", f"[{section}]", line]
            continue
        end = next((i for i in range(header + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
        # After the section's last setting, not among the words above the next section.
        while end > header + 1 and (not lines[end - 1].strip() or (
                lines[end - 1].lstrip().startswith("#") and "=" not in lines[end - 1])):
            end -= 1
        lines.insert(end, line)
    return "\n".join(lines) + "\n"


def _legacy_values(base: Optional[Path]) -> Dict[str, Any]:
    """What a desk set before settings.toml: its settings.json, the speech-to-text choices in its
    config.json, and (for the desk's own file) /etc/default/lantern-display. Only what differs
    from the defaults."""
    directory = base or home()
    values: Dict[str, Any] = clean_settings(read_json(directory / "settings.json", {}))
    if config_dir(base) != directory:  # a settings.toml beside the state, from before /etc/lantern
        values.update(read_settings_file(directory / SETTINGS_FILE)[0])
    raw = read_json(directory / "config.json", {})
    for key in ("stt_model", "stt_providers", "stt_language"):
        if isinstance(raw, dict) and key in raw:
            with contextlib.suppress(ValueError):
                values[key] = check_setting(key, raw[key])
    if config_dir(base) == SYSTEM_CONFIG:
        values.update(read_display_defaults(DISPLAY_DEFAULTS_FILE))
    return {k: v for k, v in values.items() if v != ALL_DEFAULTS[k]}


def read_display_defaults(path: Path) -> Dict[str, Any]:
    """The settings /etc/default/lantern-display sets, on a desk from before settings.toml."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    env: Dict[str, str] = {}
    for line in text.splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and not name.startswith("#"):
            env[name.strip()] = value.strip().strip("\"'")
    values: Dict[str, Any] = {}
    for key, variable in DISPLAY_ENV.items():
        if env.get(variable):
            with contextlib.suppress(ValueError):
                values[key] = parse_setting(key, env[variable])
    return values


def ensure_settings_file(base: Optional[Path] = None) -> Path:
    """settings.toml, made the first time from the defaults and whatever the desk set before."""
    path = settings_path(base)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        legacy = _legacy_values(base)
        write_file(path, template(legacy), 0o644)
        log.info("settings in %s%s", path, f" ({len(legacy)} carried over)" if legacy else "")
        # Read once: a later settings.toml starts afresh.
        old = (base or home()) / "settings.json"
        with contextlib.suppress(OSError):
            old.rename(old.with_name("settings.json.old"))
        cfg = read_json((base or home()) / "config.json", None)
        if isinstance(cfg, dict) and any(k.startswith("stt_") for k in cfg):
            with contextlib.suppress(OSError):
                write_private((base or home()) / "config.json", json.dumps(
                    {k: v for k, v in cfg.items() if not k.startswith("stt_")}, indent=2, sort_keys=True) + "\n")
    return path


def write_settings(changes: Dict[str, Any], base: Optional[Path] = None) -> Path:
    """Set each of ``changes`` (checked already; ``None`` for the default) in settings.toml,
    keeping the rest of the file as it was. A file with a mistake in it is left for the person
    to fix: this raises a ValueError saying so."""
    path = ensure_settings_file(base)
    text = path.read_text(encoding="utf-8")
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path} has a mistake in it ({exc}). Fix it first: lantern config check.") from None
    if any(k in changes for k in GESTURES):
        after, _ = parse_settings(text)
        after.update(changes)
        stuck = gestures_problem({k: v for k, v in after.items() if v is not None})
        if stuck:
            raise ValueError(f"{stuck} Nothing was changed.")
    new = edit_settings_text(text, changes)
    got, _ = parse_settings(new)
    if any(got.get(k) != v for k, v in changes.items() if v is not None) or any(
            k in got for k, v in changes.items() if v is None):
        # Not a file this can edit line by line (a value written over several lines): write it
        # afresh, every value kept, rather than leave it wrong.
        values, _ = parse_settings(text)
        values.update(changes)
        new = template({k: v for k, v in values.items() if v is not None})
    write_file(path, new, 0o644)
    return path


def load_settings(base: Optional[Path] = None) -> Dict[str, Any]:
    """The screen's settings: the defaults, and over them settings.toml (or, before there is one,
    settings.json)."""
    settings = dict(SETTINGS_DEFAULTS)
    path = settings_path(base)
    if path.exists():
        values, problems = read_settings_file(path)
        for problem in problems:
            log.warning("%s", problem)
    else:
        values = clean_settings(read_json((base or home()) / "settings.json", {}))
    settings.update({k: v for k, v in values.items() if k in SETTINGS_DEFAULTS})
    return settings


def screen_base() -> Optional[Path]:
    """For the screen's own account (which has no desk files of its own): the desk's, so its
    settings.toml and fonts/ are found wherever they are."""
    if not os.environ.get("LANTERN_CONFIG") and not os.environ.get("LANTERN_HOME"):
        return SYSTEM_HOME
    return None


def write_private(path: Path, text: str) -> None:
    """Write a file only this account can read, replacing it in one step (safe across power cuts)."""
    write_file(path, text, 0o600)


def write_file(path: Path, text: str, mode: int) -> None:
    """Write a file with ``mode`` whatever the umask, replacing it in one step (safe across power
    cuts). Run as root, the file keeps its owner, so the service can still change it."""
    owner = None
    with contextlib.suppress(OSError):
        st = path.stat()
        owner = (st.st_uid, st.st_gid)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), mode)
        if owner is not None and os.geteuid() == 0:
            os.fchown(f.fileno(), *owner)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
