"""Touch and voice: the touch panel's reports, calibration, what a touch means, the microphone,
trimming silence, and voice messages through a stand-in OpenRouter, end to end with the service
and the small display. No real key, microphone or panel is involved."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import http.server
import io
import json
import logging
import math
import os
import stat
import struct
import threading
import time
import wave
from array import array
from pathlib import Path
from typing import Any, Dict, List

import pytest

from conftest import until
from lantern import config, stt
from lantern.display import app, canvas, demo, keys, mic, touch
from lantern.display.app import Display
from lantern.display.model import Model
from lantern.display.outputs import Memory
from lantern.display.painter import BUTTON_MIN_HEIGHT, Layout, Painter, _paginate
from lantern.display.text import GAP, Line

KEY = "sk-or-v1-test-0123456789abcdef-never-shown"
RATE = 16_000


def tone(seconds: float, amplitude: int = 8000, hz: int = 440) -> bytes:
    samples = array("h", (int(amplitude * math.sin(2 * math.pi * hz * n / RATE)) for n in range(int(seconds * RATE))))
    return samples.tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * RATE) * 2)


SPEECH = silence(0.6) + tone(1.0) + silence(0.6)


# -- the touch panel -------------------------------------------------------------------------------

def test_a_touch_needs_two_steady_readings_and_ends_after_a_moment():
    reader = touch.Reader((0, 255))
    assert reader.feed(touch.press(100, 200), 0.00) == []  # one reading is not yet a touch
    assert reader.feed(touch.press(104, 202), 0.01) == [("down", 104, 202)]
    assert reader.feed(touch.press(105, 200), 0.02) == [("move", 105, 200)]
    assert reader.feed(touch.lift(), 0.03) == []
    assert reader.tick(0.05) == []  # a flicker of contact is not the end of the touch...
    assert reader.feed(touch.press(106, 201), 0.06) == [("move", 106, 201)]
    assert reader.feed(touch.lift(), 0.07) == []
    assert reader.deadline() == pytest.approx(0.07 + touch.RELEASE_S)
    assert reader.tick(0.07 + touch.RELEASE_S) == [("up", 106, 201)]  # ...but staying up is
    assert not reader.touching


def test_a_reading_that_jumps_as_the_pen_lands_is_not_where_the_touch_starts():
    reader = touch.Reader((0, 255), (0, 4095), (0, 4095))
    assert reader.feed(touch.press(3900, 150), 0.00) == []  # the first contact, far from the pen
    assert reader.feed(touch.press(1000, 2000), 0.01) == []  # a jump: not steady yet
    assert reader.feed(touch.press(1010, 2006), 0.02) == [("down", 1010, 2006)]  # two that agree


def test_a_light_brush_is_not_a_touch():
    reader = touch.Reader((0, 255))
    for n in range(5):
        assert reader.feed(touch.press(100, 100, pressure=3), n / 100) == []
    unknown = touch.Reader(None)  # a panel that reports no pressure: contact alone counts
    unknown.feed(touch.press(10, 10, pressure=None), 0)
    assert unknown.feed(touch.press(10, 10, pressure=None), 0.01) == [("down", 10, 10)]


def test_reports_split_across_reads_are_put_back_together():
    reader = touch.Reader((0, 255))
    data = touch.press(50, 60) + touch.press(50, 60)
    out = []
    for n in range(0, len(data), 7):  # a few bytes at a time
        out += reader.feed(data[n:n + 7], 0)
    assert out == [("down", 50, 60)]
    assert touch.EVENT.size == struct.calcsize("llHHi")


def test_calibration_takes_three_taps_to_the_screen_whatever_way_round_the_panel_is():
    # A panel turned a quarter and mirrored: raw x runs down the screen, raw y runs right to left.
    def raw_of(x, y):
        return (200 + y * 15, 3900 - x * 11)

    points = touch.targets(320, 240)
    matrix = touch.solve(points, [raw_of(x, y) for x, y in points])
    assert matrix is not None
    for x, y in [(0, 0), (319, 239), (160, 120), (17, 230)]:
        got = touch.apply(matrix, *raw_of(x, y))
        assert got == pytest.approx((x, y), abs=1e-6)
    assert touch.solve(points, [(1, 1), (2, 2), (3, 3)]) is None  # in a line: no answer


def test_the_touch_panel_is_found_by_its_name(tmp_path):
    def device(n: int, name: str, abs_bits: int, key_bits: int) -> None:
        caps = tmp_path / f"event{n}" / "device" / "capabilities"
        caps.mkdir(parents=True)
        (tmp_path / f"event{n}" / "device" / "name").write_text(name + "\n")
        (caps / "abs").write_text(f"{abs_bits:x}\n")
        words = [f"{(key_bits >> (64 * i)) & (2 ** 64 - 1):x}" for i in reversed(range(6))]
        (caps / "key").write_text(" ".join(words) + "\n")

    device(0, "Some Keyboard", 0, 1 << 30)
    device(1, "Generic Tablet", 0b11, 1 << touch.BTN_TOUCH)
    device(2, "ADS7846 Touchscreen", 0b11 | (1 << touch.ABS_PRESSURE), 1 << touch.BTN_TOUCH)
    assert touch.find(str(tmp_path)) == {"path": "/dev/input/event2", "name": "ADS7846 Touchscreen"}


# -- what a touch means ----------------------------------------------------------------------------

def screen(**kw) -> touch.Screen:
    base = dict(mode="chat", buttons={}, armed_at=0.0, buttons_armed_at=0.0, voice="", can_talk=True)
    base.update(kw)
    return touch.Screen(**base)


def test_a_tap_turns_the_page_and_its_audio_never_leaves():
    g = touch.Gestures(320, 240)
    assert g.down(250, 100, 1.0, screen()) == [("pause",), ("record",)]
    assert g.deadline() == pytest.approx(1.0 + touch.HOLD_S)
    assert g.tick(1.1) == []
    assert g.up(250, 100, 1.12) == [("drop",), ("page", 1)]
    g.down(40, 100, 2.0, screen(can_talk=False))
    assert g.up(40, 100, 2.1) == [("page", -1)]


def test_a_hold_records_and_letting_go_sends():
    g = touch.Gestures(320, 240)
    g.down(160, 120, 1.0, screen())
    assert g.tick(1.0 + touch.HOLD_S) == [("hold",)]
    assert g.move(170, 125, 1.5) == []  # a wobble is fine
    assert g.up(170, 125, 3.0) == [("send",)]


def test_sliding_away_while_recording_cancels_and_a_swipe_is_not_a_hold():
    g = touch.Gestures(320, 240)
    g.down(160, 120, 1.0, screen())
    g.tick(1.3)
    assert g.move(300, 120, 1.5) == [("cancel",)]
    assert g.up(300, 120, 1.6) == []
    g.down(250, 120, 2.0, screen())
    assert g.move(150, 120, 2.1) == [("drop",)]  # moved before the hold: a swipe
    assert g.tick(2.5) == []
    assert g.up(100, 120, 2.6) == [("page", 1)]  # right to left: onwards


def test_sliding_away_shows_how_close_it_is_to_cancelling():
    g = touch.Gestures(320, 240)
    g.down(160, 120, 1.0, screen())
    assert g.slide == 0.0
    g.tick(1.3)
    g.move(160 + 64, 120, 1.5)
    assert g.slide == pytest.approx(0.5)  # half way to the 40% of the width that cancels
    g.move(170, 125, 1.6)
    assert g.slide < 0.1  # back again: still recording
    assert g.up(170, 125, 2.0) == [("send",)]


def test_a_tap_beside_an_approvals_buttons_turns_its_pages_and_nothing_else():
    g = touch.Gestures(320, 240)
    buttons = {"once": (164, 176, 148, 56), "deny": (8, 176, 148, 56)}
    shown = screen(buttons=buttons, buttons_armed_at=0.0)
    assert g.down(250, 80, 1.0, shown) == []  # no recording, no pause
    assert g.up(250, 80, 1.1) == [("page", 1)]
    g.down(40, 80, 2.0, shown)
    assert g.up(40, 80, 2.1) == [("page", -1)]


def test_the_hold_to_talk_pill_lights_while_a_hold_begins():
    model, now, wall = demo.scene("empty")
    painter = Painter(320, 240, canvas.RGB24)
    painter.paint(model, now, wall)
    y = 240 - painter.lay.dock // 2
    resting = [painter.canvas.pixel(x, y) for x in range(320)]
    assert resting.count(painter.t.accent) < 20  # only the little microphone
    painter.pressed = "talk"
    painter.paint(model, now, wall)
    lit = [painter.canvas.pixel(x, y) for x in range(320)]
    assert lit != resting and lit.count(painter.t.accent) > 60  # the pill is filled with the accent


def test_a_tap_while_transcribing_cancels():
    g = touch.Gestures(320, 240)
    assert g.down(10, 10, 1.0, screen(voice="transcribing")) == [("cancel",)]
    assert g.up(10, 10, 1.1) == []


def test_the_touch_that_wakes_the_screen_does_nothing_else():
    g = touch.Gestures(320, 240)
    buttons = {"once": (164, 176, 148, 56), "deny": (8, 176, 148, 56)}
    assert g.down(200, 200, 5.0, screen(mode="off", buttons=buttons)) == [("wake",)]
    assert g.up(200, 200, 5.1) == []
    # The display then ignores touches for a moment: a second quick tap answers nothing.
    assert g.down(200, 200, 5.2, screen(buttons=buttons, armed_at=5.3)) == []
    assert g.up(200, 200, 5.25) == []


def test_buttons_answer_only_when_pressed_and_released_on_them():
    g = touch.Gestures(320, 240)
    buttons = {"once": (164, 176, 148, 56), "deny": (8, 176, 148, 56)}
    shown = screen(buttons=buttons, buttons_armed_at=10.0)
    assert g.down(200, 200, 9.9, shown) == []  # they appeared a moment ago
    assert g.up(200, 200, 10.2) == []
    assert g.down(200, 200, 10.5, shown) == [("press", "once")]
    assert g.move(100, 200, 10.6) == [("press", "")]  # slid off: no longer pressed
    assert g.up(100, 200, 10.7) == [("press", "")]
    g.down(60, 200, 11.0, shown)
    assert g.up(61, 199, 11.1) == [("press", ""), ("answer", "deny", "")]
    assert g.down(160, 60, 12.0, shown) == []  # elsewhere on an approval: nothing, and no recording


# -- the screens -----------------------------------------------------------------------------------

def test_approval_buttons_are_big_and_wait_a_moment():
    for size in [(320, 240), (240, 320)]:
        model, now, wall = demo.scene("approval")
        painter = Painter(*size, canvas.RGB565)
        painter.paint(model, now, wall)
        once, deny = painter.buttons["once"], painter.buttons["deny"]
        assert once[3] >= BUTTON_MIN_HEIGHT and deny[3] >= BUTTON_MIN_HEIGHT
        assert once[2] == deny[2] and once[2] * 2 >= size[0] - 3 * painter.lay.gutter - 1  # the width, all but margins
        assert once[0] > deny[0]  # Deny on the left, Allow once on the right
        assert "[Allow once]" in painter.shown and "[Deny]" in painter.shown
        assert painter.status == "Asking"
        model.prompt_at = now - 0.1
        painter.paint(model, now, wall)
        assert painter.buttons_armed_at == pytest.approx(now + 0.2)
    painter = Painter(320, 240, canvas.RGB565)
    model, now, wall = demo.scene("elsewhere")
    painter.paint(model, now, wall)
    assert not painter.buttons and painter.hint == "Answer this on another device"


def test_the_voice_screens():
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(*demo.scene("listening"))
    assert painter.shown == ["Listening", "0:04"] and painter.status == "Listening"
    assert painter.hint == "Let go to send. Slide away to cancel"
    painter.paint(*demo.scene("sliding"))
    assert painter.hint == "Keep sliding to cancel"
    painter.paint(*demo.scene("transcribing"))
    assert painter.shown == ["Transcribing"] and painter.hint == "Tap to cancel"
    painter.paint(*demo.scene("voice-error"))
    assert " ".join(painter.shown).startswith("Can't reach OpenRouter right now.")
    assert painter.status == "Not sent" and painter.hint == "Hold to talk"  # hold again to try again
    model, now, wall = demo.scene("empty")
    painter.paint(model, now, wall)
    assert painter.status == "Ready" and painter.hint == "Hold to talk"
    assert painter.shown[0] == "Talk to Hermes"
    model.voice_available = False
    painter.paint(model, now, wall)
    assert painter.status == "Ready" and painter.hint == "Voice needs a key: lantern stt-key"
    assert painter.shown[0] == "Voice is off"
    model.voice_available, model.mic = True, False
    painter.paint(model, now, wall)
    assert painter.hint == "No microphone: plug one in"


def test_pages_end_between_items_rather_than_in_one():
    lay = Layout(320, 240)
    lines = [Line([(f"Line {n} of the intro", "")]) for n in range(5)] + [Line(kind=GAP)]
    for item in range(3):
        lines += [Line([(f"{item + 1}. An item that runs", "")]), Line([("   over two lines", "")])]
    pages = _paginate(lines, lay.font.height * 9, lay)
    assert pages[0][-1].text == "   over two lines"  # not "1. An item that runs" alone
    assert all(line.kind != GAP for page in pages for line in page[:1])


def test_a_touch_stops_the_pages_turning_by_themselves():
    model, now, wall = demo.scene("long")
    painter = Painter(320, 240, canvas.RGB565)
    painter.paint(model, now, wall)
    painter.pause_paging()
    painter.paint(model, now + 100, wall)
    assert painter.page[0] == 0
    assert painter.turn_page(1, now + 100) and painter.page[0] == 1
    assert painter.turn_page(-1, now + 101) and not painter.turn_page(-1, now + 102)


def test_the_accent_setting_colours_the_small_display():
    model, now, wall = demo.scene("empty")
    painter = Painter(320, 240, canvas.RGB24)
    for accent, colour in [("amber", (255, 176, 46)), ("green", (112, 208, 136))]:
        model.settings["accent"] = accent
        painter.paint(model, now, wall)
        assert painter.t.accent == colour


# -- settings --------------------------------------------------------------------------------------

def test_settings_for_touch_and_voice_are_checked():
    good = config.clean_settings({"accent": "green", "mic": "plughw:CARD=Device,DEV=0",
                                  "touch_calibration": [0, -0.08, 340, 0.06, 0, -14]})
    assert good == {"accent": "green", "mic": "plughw:CARD=Device,DEV=0",
                    "touch_calibration": [0.0, -0.08, 340.0, 0.06, 0.0, -14.0]}
    bad = config.clean_settings({"accent": "purple", "mic": "-D /etc/passwd", "touch_calibration": [1, 2]})
    assert bad == {}
    assert config.clean_settings({"touch_calibration": None}) == {"touch_calibration": None}


# -- the microphone --------------------------------------------------------------------------------

def test_the_usb_microphone_is_found_by_its_card_name(tmp_path):
    (tmp_path / "cards").write_text(
        " 0 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0\n                      vc4-hdmi-0\n"
        " 2 [Device         ]: USB-Audio - USB PnP Sound Device\n"
        "                      C-Media Electronics Inc. USB PnP Sound Device at usb-0000:01:00.0-1.3\n")
    (tmp_path / "pcm").write_text("00-00: MAI PCM i2s-hifi-0 : MAI PCM i2s-hifi-0 : playback 1\n"
                                  "02-00: USB Audio : USB Audio : capture 1\n")
    assert mic.find("", str(tmp_path)) == "plughw:CARD=Device,DEV=0"
    assert mic.find("hw:1,0", str(tmp_path)) == "hw:1,0"  # the setting wins
    assert mic.find("", str(tmp_path / "missing")) is None


def test_a_missing_arecord_says_what_to_install(run):
    async def main():
        recorder = mic.Recorder("default")
        recorder.command = "lantern-test-no-such-arecord"
        with pytest.raises(mic.MicError, match="alsa-utils"):
            await recorder.start()
    run(main())


# -- the audio -------------------------------------------------------------------------------------

def test_silence_is_trimmed_from_both_ends():
    trimmed = stt.trim_silence(SPEECH)
    seconds = len(trimmed) / stt.BYTES_PER_SECOND
    assert 1.0 <= seconds <= 1.6  # the speech and a quarter of a second either side
    assert stt.trim_silence(silence(2)) == b""
    noisy = array("h", (int(200 * math.sin(n)) for n in range(RATE)))  # a quiet hum, no words
    assert stt.trim_silence(noisy.tobytes()) == b""


def test_the_request_asks_for_no_data_collection_and_a_set_language():
    client = stt.OpenRouter(lambda: KEY, "openai/whisper-large-v3-turbo", ["groq", "deepinfra"], "en",
                            url="https://openrouter.ai/api/v1")
    wav = stt.to_wav(tone(0.1))
    body = json.loads(client.body(wav))
    assert body["model"] == "openai/whisper-large-v3-turbo" and body["language"] == "en"
    assert body["provider"] == {"allow_fallbacks": True, "data_collection": "deny", "order": ["groq", "deepinfra"]}
    assert body["input_audio"]["format"] == "wav"
    with wave.open(io.BytesIO(base64.b64decode(body["input_audio"]["data"]))) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, RATE)
    assert KEY not in json.dumps(body)


# -- a stand-in OpenRouter -------------------------------------------------------------------------

class FakeOpenRouter:
    """Answers POST /api/v1/audio/transcriptions on 127.0.0.1, keeping each request to look at."""

    def __init__(self, text: str = "What's the weather like tomorrow?", status: int = 200, delay: float = 0.0):
        self.text, self.status, self.delay = text, status, delay
        self.requests: List[Dict[str, Any]] = []
        self.connections = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # keep-alive, as OpenRouter does

            def setup(self) -> None:
                super().setup()
                fake.connections += 1

            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.requests.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
                time.sleep(fake.delay)
                if fake.status == 200:
                    out = json.dumps({"text": fake.text, "usage": {"seconds": 1.4, "cost": 0.000015}}).encode()
                else:
                    out = json.dumps({"error": {"code": fake.status, "message": "nope"}}).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.send_header("X-Generation-Id", "gen-test")
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def openrouter(monkeypatch):
    fake = FakeOpenRouter()
    monkeypatch.setenv("LANTERN_OPENROUTER_URL", fake.url)
    try:
        yield fake
    finally:
        fake.close()


def with_key(home: Path) -> None:
    config.write_private(config.key_path(home), KEY + "\n")


def b64(pcm: bytes) -> str:
    return base64.b64encode(pcm).decode()


async def send_voice(screen, pcm: bytes = SPEECH, **fields: Any) -> str:
    started = await screen.op("voice.start", **fields)
    assert started["ok"], started
    for at in range(0, len(pcm), 3200):
        await screen.ws.send(json.dumps({"op": "voice.audio", "id": started["id"], "pcm": b64(pcm[at:at + 3200])}))
    return started["id"]


def assert_never_shown(screen, caplog) -> None:
    """The key is in no event, no result and no log line; the words and audio are in no log line."""
    everything = json.dumps(screen.events)
    assert KEY not in everything and "sk-or-" not in everything
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("lantern")
                     and not r.name.startswith("lantern.fakehermes"))
    assert KEY not in ours and "Bearer" not in ours
    assert "weather like tomorrow" not in ours  # the transcript is not logged either


# -- voice messages through the service ------------------------------------------------------------

def test_a_voice_message_goes_to_hermes_as_if_typed(run, short_tmp, desk_ctx, openrouter, caplog):
    caplog.set_level(logging.DEBUG)

    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            assert screen.of("hello")[0]["voice"] == {"available": True, "error": ""}
            start = len(screen.events)
            voice_id = await send_voice(screen)
            ended = await screen.op("voice.end", id=voice_id)
            assert ended["ok"] and ended["text"] == "What's the weather like tomorrow?"
            states = [e["state"] for e in screen.of("voice")]
            assert states == ["listening", "transcribing", "transcript"]
            sent = await screen.wait("message", after=start, where=lambda e: e["message"]["role"] == "user")
            assert sent["message"]["text"] == "What's the weather like tomorrow?"
            await screen.wait("turn.end", after=start)
            assert fake.styles[-1] == "brief"  # spoken, it asks for a short answer as typing does

            request = openrouter.requests[0]
            assert request["path"] == "/api/v1/audio/transcriptions"
            assert request["headers"]["Authorization"] == f"Bearer {KEY}"
            body = request["body"]
            assert body["model"] == "openai/whisper-large-v3-turbo" and body["language"] == "en"
            assert body["provider"]["data_collection"] == "deny" and body["provider"]["order"] == ["groq", "deepinfra"]
            with wave.open(io.BytesIO(base64.b64decode(body["input_audio"]["data"]))) as w:
                kept = w.getnframes() / RATE
            assert 1.0 <= kept < 1.7  # the silence either side was trimmed off
            assert service._voice is None  # and the audio is gone

            # A second message reuses the connection opened (and kept alive) for the first.
            voice_id = await send_voice(screen)
            assert (await screen.op("voice.end", id=voice_id))["ok"]
            assert len(openrouter.requests) == 2 and openrouter.connections == 1, openrouter.connections
            assert_never_shown(screen, caplog)
            assert any("transcribed in" in r.getMessage() for r in caplog.records)
    run(main())


def test_voice_is_refused_without_a_key_and_turns_on_when_one_is_saved(run, short_tmp, desk_ctx, openrouter):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            hello = screen.of("hello")[0]
            assert not hello["voice"]["available"] and "lantern stt-key" in hello["voice"]["error"]
            refused = await screen.op("voice.start")
            assert not refused["ok"] and "lantern stt-key" in refused["error"]
            start = len(screen.events)
            with_key(short_tmp)
            assert (await screen.op("voice.check"))["voice"]["available"]
            again = await screen.wait("hello", after=start)
            assert again["voice"]["available"] and KEY not in json.dumps(again)
            assert not openrouter.requests
    run(main())


def test_voice_waits_while_hermes_is_answering(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp, word_delay=0.05) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("send", text="tell me a long story please")
            await screen.wait("turn.start")
            refused = await screen.op("voice.start")
            assert not refused["ok"] and "still answering" in refused["error"]
    run(main())


def test_a_voice_answers_an_open_question(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            start = len(screen.events)
            await screen.op("send", text="ask me")
            first = (await screen.wait("prompt", after=start))["prompt"]

            async def say(words, prompt):
                openrouter.text = words
                return await screen.op("voice.end", id=await send_voice(screen, answer=prompt["id"]))

            wrong = await say("Water, please.", first)
            assert not wrong["ok"] and "one of the answers" in wrong["error"]
            assert service.conversation.prompt["id"] == first["id"]  # still open, to try again
            mark = len(screen.events)
            assert (await say("Coffee, please.", first))["message_id"] == ""
            second = (await screen.wait("prompt", after=mark))["prompt"]
            assert (await say("A biscuit", second))["ok"]
            await screen.wait("turn.end", after=start)
            late = await screen.op("voice.start", answer=second["id"])
            assert not late["ok"] and "already been answered" in late["error"]
            reply = screen.last("message")["message"]["text"]
            assert '"q1": "Coffee"' in reply and '"q2": "A biscuit"' in reply
    run(main())


def test_words_for_a_question_answered_by_hand_do_not_answer_the_next(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("send", text="ask me")
            prompt = (await screen.wait("prompt"))["prompt"]
            voice_id = await send_voice(screen, answer=prompt["id"])
            mark = len(screen.events)
            await screen.op("answer", id=prompt["id"], choice="Tea")
            await screen.wait("prompt", after=mark)  # the next question, with the same id
            late = await screen.op("voice.end", id=voice_id)
            assert not late["ok"] and "already been answered" in late["error"]
            assert service.conversation.prompt["text"] == "Anything to go with it?"
    run(main())


def test_a_voice_never_answers_an_approval(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("send", text="please approve this")
            prompt = (await screen.wait("prompt"))["prompt"]
            refused = await screen.op("voice.start", answer=prompt["id"])
            assert not refused["ok"] and "can't approve" in refused["error"]
            assert not (await screen.op("voice.start"))["ok"]
            assert service._voice is None and not openrouter.requests
            assert service.conversation.prompt["id"] == prompt["id"]
    run(main())


def test_what_a_spoken_answer_means():
    from lantern.errors import LanternError
    from lantern.service import spoken_answer

    def prompt(*choices, free_text=False):
        return {"choices": [{"id": c, "label": c} for c in choices], "free_text": free_text}

    assert spoken_answer("Tea.", prompt("Tea", "Coffee")) == ("Tea", None)
    assert spoken_answer("I'll have the coffee", prompt("Tea", "Coffee")) == ("Coffee", None)
    assert spoken_answer("No.", prompt("Yes", "No")) == ("No", None)
    assert spoken_answer("tea", prompt("Tea", "Coffee", free_text=True)) == ("Tea", None)
    assert spoken_answer("The second one", prompt("Tea", "Coffee", free_text=True)) == (None, "The second one")
    assert spoken_answer("Anything", prompt()) == (None, "Anything")
    for words in ("tea or coffee", "not tea", "Teapot", "don't, tea"):
        with pytest.raises(LanternError):
            spoken_answer(words, prompt("Tea", "Coffee"))


def test_talking_over_a_reply_stops_it_and_asks_the_next_thing(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp, word_delay=0.05) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("settings.set", changes={"read_aloud": True, "short_replies": False})
            await screen.op("send", text="tell me a long story please")
            await screen.wait("speech.start")
            start = len(screen.events)
            voice_id = await send_voice(screen, interrupt=True)
            assert (await screen.op("voice.end", id=voice_id))["ok"]
            assert (await screen.wait("speech.end", after=start))["reason"] == "stopped"
            assert (await screen.wait("turn.end", after=start))["outcome"] == "cancelled"
            await screen.wait("speech.start", after=start)  # the next answer, spoken in its turn
            assert "weather like tomorrow" in (await screen.wait("speech.end", after=start, where=lambda e: e["reason"] == "done")
                                               and fake.speech_texts[-1])

            # "Alexa, stop" only stops: there is nothing to ask Hermes.
            await screen.op("send", text="tell me a long story again")
            await screen.wait("turn.delta", after=len(screen.events))
            asked, start = len(fake.notes), len(screen.events)
            openrouter.text = " Stop."
            voice_id = await send_voice(screen, interrupt=True)
            assert (await screen.op("voice.end", id=voice_id))["ok"]
            assert screen.of("voice")[-1]["state"] == "cancelled"
            await screen.wait("turn.end", after=start)
            assert len(fake.notes) == asked
    run(main())


def test_a_reply_that_never_comes_can_be_talked_over(run, short_tmp, desk_ctx, openrouter, monkeypatch):
    monkeypatch.setattr("lantern.conversation.STOPPING_S", 0.5)

    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("send", text="stuck")
            await screen.wait("turn.start")
            # Nothing said after all: Hermes goes on with it.
            voice_id = await send_voice(screen, interrupt=True)
            await screen.op("voice.cancel", id=voice_id)
            assert service.conversation.turn
            # The next question ends it, though Hermes never says that it has.
            start = len(screen.events)
            voice_id = await send_voice(screen, interrupt=True)
            assert service.conversation.turn  # not before the words are in
            assert (await screen.op("voice.end", id=voice_id))["ok"]
            assert (await screen.wait("turn.end", after=start))["outcome"] == "cancelled"
            await screen.wait("turn.end", after=start, where=lambda e: e["outcome"] == "success")
            # What still comes of a stopped turn is not taken for the next one.
            chat = service.conversation
            await screen.op("send", text="stuck once more")
            await screen.wait("turn.start", after=len(screen.events) - 1)
            await screen.op("stop")
            await screen.wait("turn.end", after=len(screen.events) - 1)
            shown = len(chat.view["messages"])
            await chat.on_event("message.delta", chat.sid, {"text": "late"})
            await chat.on_event("message.complete", chat.sid, {"text": "late", "status": "interrupted"})
            assert not chat.turn and len(chat.view["messages"]) == shown
            await chat.on_event("message.start", chat.sid, {})
            await chat.on_event("message.complete", chat.sid, {"text": "new"})
            assert chat.view["messages"][-1]["text"] == "new"

            await screen.op("send", text="stuck again")
            await screen.wait("turn.start", after=len(screen.events) - 1)
            start = len(screen.events)
            openrouter.text = "Stop!"
            voice_id = await send_voice(screen, interrupt=True)
            assert (await screen.op("voice.end", id=voice_id))["ok"]
            await screen.wait("turn.end", after=start)
            assert screen.of("voice")[-1]["state"] == "cancelled" and not service.conversation.turn
    run(main())


def test_cancelling_while_listening_sends_nothing(run, short_tmp, desk_ctx, openrouter):
    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            voice_id = await send_voice(screen)
            assert (await screen.op("voice.cancel", id=voice_id))["ok"]
            ended = await screen.op("voice.end", id=voice_id)
            assert not ended["ok"] and ended["error"] == "That recording has ended."
            assert [e["state"] for e in screen.of("voice")] == ["listening", "cancelled"]
            assert not openrouter.requests and service._voice is None
    run(main())


def test_cancelling_while_transcribing_sends_nothing_to_hermes(run, short_tmp, desk_ctx, openrouter):
    async def main():
        openrouter.delay = 1.0
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            start = len(screen.events)
            voice_id = await send_voice(screen)
            ending = asyncio.ensure_future(screen.op("voice.end", id=voice_id))
            await screen.wait("voice", where=lambda e: e["state"] == "transcribing")
            await screen.op("voice.cancel", id=voice_id)
            ended = await ending
            assert not ended["ok"] and ended["error"] == "Cancelled."
            await asyncio.sleep(1.2)  # the request finishes; its words go nowhere
            assert not [e for e in screen.events[start:] if e["type"] == "message"]
            assert screen.of("voice")[-1]["state"] == "cancelled"
    run(main())


def test_a_slow_transcription_gives_up_with_a_plain_message(run, short_tmp, desk_ctx, openrouter):
    async def main():
        openrouter.delay = 2.0
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            service.stt.timeout = 0.5
            voice_id = await send_voice(screen)
            ended = await screen.op("voice.end", id=voice_id)
            assert not ended["ok"] and "took too long" in ended["error"]
            assert screen.of("voice")[-1] == {"type": "voice", "id": voice_id, "state": "error", "error": ended["error"]}
    run(main())


def test_silence_and_refusals_say_what_happened(run, short_tmp, desk_ctx, openrouter, caplog):
    caplog.set_level(logging.DEBUG)

    async def main():
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            voice_id = await send_voice(screen, silence(1.5))
            ended = await screen.op("voice.end", id=voice_id)
            assert not ended["ok"] and ended["error"] == "I didn't catch that."
            assert not openrouter.requests  # nothing worth sending
            openrouter.status = 401
            voice_id = await send_voice(screen)
            ended = await screen.op("voice.end", id=voice_id)
            assert not ended["ok"] and "lantern stt-key" in ended["error"]
            too_big = await screen.op("voice.audio", id="v-none", pcm="A" * 70000)
            assert not too_big["ok"]
            started = await screen.op("voice.start")
            too_big = await screen.op("voice.audio", id=started["id"], pcm="A" * 70000)
            assert not too_big["ok"] and "smaller" in too_big["error"]
            assert_never_shown(screen, caplog)
    run(main())


def test_unreachable_openrouter_says_so(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        monkeypatch.setenv("LANTERN_OPENROUTER_URL", "http://127.0.0.1:9/api/v1")  # nothing listens there
        with_key(short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            voice_id = await send_voice(screen)
            ended = await screen.op("voice.end", id=voice_id)
            assert not ended["ok"] and ended["error"] == "Can't reach OpenRouter right now."
    run(main())


# -- the key on the command line -------------------------------------------------------------------

def test_the_key_is_read_from_standard_input_and_kept_private(tmp_path, monkeypatch, capsys):
    from lantern.cli import main

    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO(KEY + "\n"))
    assert main(["stt-key"]) == 0
    path = tmp_path / "openrouter-key"
    assert path.read_text() == KEY + "\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    with pytest.raises(SystemExit):
        main(["stt-key", KEY])  # never as an argument: it would end up in the shell's history and ps
    assert main(["stt-key", "--clear"]) == 0 and not path.exists()
    monkeypatch.setattr("sys.stdin", io.StringIO("two words\n"))
    assert main(["stt-key"]) == 1 and not path.exists()


def test_the_model_and_providers_can_be_changed(tmp_path, monkeypatch, capsys):
    from lantern.cli import main

    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    assert main(["stt-model", "openai/whisper-large-v3", "--providers", "deepinfra, groq"]) == 0
    cfg = config.load(tmp_path)
    assert cfg["stt_model"] == "openai/whisper-large-v3" and cfg["stt_providers"] == ["deepinfra", "groq"]
    assert cfg["stt_language"] == "en"


# -- the small display, touched --------------------------------------------------------------------

class FakeRecorder:
    """Plays SPEECH as if arecord were recording it, 100 ms at a time, until stopped."""
    started: List["FakeRecorder"] = []

    def __init__(self, device: str):
        self.device = device
        self.stopped = asyncio.Event()
        self.first_audio_after = 0.01
        FakeRecorder.started.append(self)

    async def start(self) -> None:
        pass

    async def chunks(self):
        at = 0
        while not self.stopped.is_set():
            yield (SPEECH * 3)[at:at + mic.CHUNK]
            at += mic.CHUNK
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.stopped.wait(), 0.1)

    async def stop(self) -> None:
        self.stopped.set()


class Finger:
    """Writes touch reports into a pipe the display reads, as the panel's driver would."""

    def __init__(self, display: Display):
        self.read, self.write = os.pipe()
        os.set_blocking(self.read, False)
        display.attach_touch(self.read, (0, 255), (0, 320), (0, 240))  # raw units are pixels here

    async def hold(self, x: int, y: int, seconds: float) -> None:
        ends = time.monotonic() + seconds
        while time.monotonic() < ends:
            os.write(self.write, touch.press(x, y))
            await asyncio.sleep(0.02)
        os.write(self.write, touch.lift())
        await asyncio.sleep(touch.RELEASE_S + 0.1)

    def close(self) -> None:
        os.close(self.write)


@contextlib.asynccontextmanager
async def touched(short_tmp, desk_ctx, monkeypatch, **fake_kw):
    FakeRecorder.started.clear()
    monkeypatch.setattr(mic, "Recorder", FakeRecorder)
    monkeypatch.setattr(mic, "find", lambda setting="", root="": "plughw:CARD=Fake,DEV=0")
    async with desk_ctx(short_tmp, **fake_kw) as (fake, service, screen):
        await screen.wait("link", where=lambda e: e["state"] == "ready")
        url_file = short_tmp / "start-url"
        url_file.write_text(service.bridge.start_url + "\n")
        display = Display(Memory(320, 240, canvas.RGB565), url_file=str(url_file))
        task = asyncio.ensure_future(display.run())
        finger = None
        try:
            await until(lambda: display.model.service and display.model.state == "ready", what="the display")
            finger = Finger(display)
            await until(lambda: display.painter.mode == "chat" and display.model.touch)
            yield fake, service, screen, display, finger
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if finger is not None:
                finger.close()


def test_holding_the_display_sends_a_voice_message(run, short_tmp, desk_ctx, openrouter, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    async def main():
        with_key(short_tmp)
        async with touched(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, finger):
            assert display.painter.hint == "Hold to talk"
            holding = asyncio.ensure_future(finger.hold(160, 120, 1.6))
            await until(lambda: display.model.voice.get("state") == "listening", what="listening")
            await until(lambda: "Listening" in display.painter.shown, what="the listening screen")
            await holding
            await until(lambda: "What's the weather like tomorrow?" in " ".join(display.painter.shown),
                        what="the transcript as your message")
            assert [e["state"] for e in screen.of("voice")] == ["listening", "transcribing", "transcript"]
            body = openrouter.requests[0]["body"]
            with wave.open(io.BytesIO(base64.b64decode(body["input_audio"]["data"]))) as w:
                assert w.getnframes() > RATE // 2
            assert FakeRecorder.started[0].stopped.is_set()  # the microphone is closed again
            await until(lambda: display.model.turn is None and display.capture is None)
            assert_never_shown(screen, caplog)
    run(main())


def test_a_quick_tap_on_the_display_records_nothing_that_leaves_it(run, short_tmp, desk_ctx, openrouter, monkeypatch):
    async def main():
        with_key(short_tmp)
        async with touched(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, finger):
            await finger.hold(250, 120, 0.08)
            await until(lambda: display.capture is None and FakeRecorder.started and
                        FakeRecorder.started[0].stopped.is_set(), what="the recording dropped")
            await asyncio.sleep(0.3)
            assert not screen.of("voice") and not openrouter.requests
    run(main())


def test_the_display_answers_an_approval_with_its_buttons(run, short_tmp, desk_ctx, monkeypatch):
    # Buttons answer nothing for a moment after they appear. Longer here than on the desk, so
    # "straight away" still is on a busy test machine.
    monkeypatch.setattr("lantern.display.painter.ARM_S", 1.5)

    async def main():
        async with touched(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, finger):
            start = len(screen.events)
            await screen.op("send", text="please approve this")
            await until(lambda: "once" in display.painter.buttons, what="the buttons")
            x, y, w, h = display.painter.buttons["once"]
            await finger.hold(x + w // 2, y + h // 2, 0.1)  # straight away: too soon to count
            await asyncio.sleep(0.4)
            assert display.model.prompt is not None
            await asyncio.sleep(1.2)
            await finger.hold(x + w // 2, y + h // 2, 0.1)
            await screen.wait("turn.end", after=start)
            assert screen.last("message")["message"]["text"] == "You chose **once**."
            assert not FakeRecorder.started  # taps on an approval never open the microphone
    run(main())


def test_calibration_saves_three_taps(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            display = Display(Memory(320, 240, canvas.RGB565))
            read, write = os.pipe()
            os.set_blocking(read, False)

            def raw_of(x, y):
                return (4000 - y * 15, 300 + x * 11)  # turned and mirrored

            async def taps():
                for x, y in touch.targets(320, 240):
                    await until(lambda: any("Tap the target" in line for line in display.painter.shown))
                    for _ in range(4):
                        os.write(write, touch.press(*raw_of(x, y)))
                        await asyncio.sleep(0.01)
                    os.write(write, touch.lift())
                    await asyncio.sleep(0.15)

            tapping = asyncio.ensure_future(taps())
            matrix = await display.calibrate(read, (0, 255), check_s=0.3)
            await tapping
            os.close(read)
            os.close(write)
            for x, y in [(10, 10), (300, 200)]:
                assert touch.apply(matrix, *raw_of(x, y)) == pytest.approx((x, y), abs=0.5)
            from lantern.display.link import Link

            async with Link(str(config.socket_path(short_tmp))) as link:
                answer = await link.call("settings.set", changes={"touch_calibration": matrix})
            assert answer["ok"] and service.settings["touch_calibration"] == pytest.approx(matrix)
    run(main())


def test_a_voice_message_that_loses_the_service_says_so(run, monkeypatch):
    class Closed(Exception):  # what websockets raises when the connection drops mid-send
        pass

    class GoneLink:
        async def request(self, op, timeout=30, **fields):
            if op == "voice.start":
                return {"ok": True, "id": "v9"}
            raise Closed("no close frame received or sent")

        async def send(self, op, **fields):
            pass

    async def main():
        monkeypatch.setattr(mic, "Recorder", FakeRecorder)
        display = Display(Memory(320, 240, canvas.RGB565))
        display.link = GoneLink()
        capture = app.Capture("plughw:CARD=Fake,DEV=0")
        display.capture = capture
        talking = asyncio.ensure_future(display._talk(capture))
        await asyncio.sleep(0.05)
        capture.set("holding")
        await asyncio.sleep(0.3)
        capture.set("released")
        await asyncio.wait_for(talking, 5)
        assert display.model.voice["state"] == "error"
        assert display.model.voice["error"] == "Lost the connection to Lantern. Try again."
        assert display.capture is None
    run(main())


def test_a_lost_service_forgets_the_voice_message_on_screen():
    model = Model()
    model.connected(True)
    model.voice = {"id": "v1", "state": "transcribing", "since": 1.0, "level": 0.0}
    model.connected(False)
    assert model.voice == {}  # not stuck on "Transcribing" once it is back


def test_calibration_stops_with_a_sentence_if_the_panel_goes_away(run, monkeypatch):
    from lantern.errors import LanternError

    async def main():
        display = Display(Memory(320, 240, canvas.RGB565))
        read, write = os.pipe()
        os.set_blocking(read, False)
        real = os.read

        def broken(fd, n):
            if fd == read:
                raise OSError(19, "No such device")
            return real(fd, n)

        monkeypatch.setattr(app.os, "read", broken)
        os.write(write, b"x")
        try:
            with pytest.raises(LanternError, match="stopped answering"):
                await asyncio.wait_for(display.calibrate(read, (0, 255), check_s=0.3), 5)
        finally:
            monkeypatch.setattr(app.os, "read", real)
            os.close(read)
            os.close(write)
    run(main())


def test_the_model_follows_voice_events():
    model = Model()
    model.apply({"type": "hello", "state": "ready", "view": {"messages": []}, "voice": {"available": True, "error": ""}})
    assert model.voice_available
    model.voice = {"id": "", "state": "listening", "since": 1.0, "level": 0.2}  # the display's own, before its id
    model.apply({"type": "voice", "id": "v1", "state": "listening"})
    assert model.voice["id"] == "v1" and model.voice["level"] == 0.2
    model.apply({"type": "voice", "id": "v1", "state": "error", "error": "I didn't catch that."})
    assert model.voice_now(time.monotonic())["error"] == "I didn't catch that."
    assert model.voice_now(time.monotonic() + 9) == {}


# -- the small display, with keys instead of touch ------------------------------------------------

class Keyboard:
    """Writes key reports into a pipe the display reads, as a keyboard's (or a button's) driver would."""

    def __init__(self, display: Display, kind: str):
        self.read, self.write = os.pipe()
        os.set_blocking(self.read, False)
        display.attach_keys(self.read, kind, "/test/keys", "Test keys")

    def press(self, data: bytes) -> None:
        os.write(self.write, data)

    async def hold(self, code: int, seconds: float) -> None:
        os.write(self.write, keys.key(code, 1))
        await asyncio.sleep(seconds)
        os.write(self.write, keys.key(code, 0))
        await asyncio.sleep(keys.BOUNCE_S + 0.15)

    def close(self) -> None:
        os.close(self.write)


@contextlib.asynccontextmanager
async def pressed(short_tmp, desk_ctx, monkeypatch, kind="keyboard", keymap="us", **fake_kw):
    FakeRecorder.started.clear()
    monkeypatch.setattr(mic, "Recorder", FakeRecorder)
    monkeypatch.setattr(mic, "find", lambda setting="", root="": "plughw:CARD=Fake,DEV=0")
    async with desk_ctx(short_tmp, **fake_kw) as (fake, service, screen):
        await screen.wait("link", where=lambda e: e["state"] == "ready")
        url_file = short_tmp / "start-url"
        url_file.write_text(service.bridge.start_url + "\n")
        display = Display(Memory(320, 240, canvas.RGB565), url_file=str(url_file), keymap=keymap)
        task = asyncio.ensure_future(display.run())
        board = None
        try:
            await until(lambda: display.model.service and display.model.state == "ready", what="the display")
            board = Keyboard(display, kind)
            await until(lambda: display.painter.mode == "chat" and display.model.keys == keys.controls([kind]))
            yield fake, service, screen, display, board
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if board is not None:
                board.close()


def test_holding_space_sends_a_voice_message(run, short_tmp, desk_ctx, openrouter, monkeypatch, caplog):
    async def main():
        with_key(short_tmp)
        async with pressed(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, board):
            await until(lambda: display.painter.hint == "Type, or hold Space to talk", what="the hint")
            holding = asyncio.ensure_future(board.hold(keys.KEY_SPACE, 1.4))
            await until(lambda: display.model.voice.get("state") == "listening", what="listening")
            await until(lambda: display.painter.hint == "Let go to send. Esc to cancel", what="how to send")
            await holding
            await until(lambda: "What's the weather like tomorrow?" in " ".join(display.painter.shown),
                        what="the transcript as your message")
            assert [e["state"] for e in screen.of("voice")] == ["listening", "transcribing", "transcript"]
            assert FakeRecorder.started[0].stopped.is_set()
            await until(lambda: fake.notes, what="the message at Hermes")
            lay = display.painter.lay  # sized for the display that recorded it
            assert f"Its screen shows {lay.cols} characters by {lay.rows} lines" in fake.notes[-1]
            assert_never_shown(screen, caplog)
    run(main())


def test_esc_throws_a_recording_away(run, short_tmp, desk_ctx, openrouter, monkeypatch):
    async def main():
        with_key(short_tmp)
        async with pressed(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, board):
            os.write(board.write, keys.key(keys.KEY_SPACE, 1))
            await until(lambda: display.model.voice.get("state") == "listening", what="listening")
            os.write(board.write, keys.key(keys.KEY_ESC, 1) + keys.key(keys.KEY_ESC, 0))
            await until(lambda: display.capture is None and not display.model.voice, what="cancelled")
            os.write(board.write, keys.key(keys.KEY_SPACE, 0))
            await asyncio.sleep(0.4)
            assert not openrouter.requests
            assert [e["state"] for e in screen.of("voice")][-1] == "cancelled"
    run(main())


def test_the_one_button_allows_with_a_tap_and_denies_with_a_hold(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch, kind="button") as (fake, service, screen, display, board):
            await screen.op("settings.set", changes={"button_approval": "tap"})  # not the default: chosen
            await until(lambda: display.model.settings.get("button_approval") == "tap", what="the setting")
            start = len(screen.events)
            await screen.op("send", text="please approve this")
            await until(lambda: "once" in display.painter.buttons, what="the buttons")
            assert display.painter.hint == "Tap to allow once, hold to deny"
            await asyncio.sleep(0.4)  # they wait a moment before answering anything
            await board.hold(keys.KEY_VOICECOMMAND, 0.1)  # a tap: allow once
            await screen.wait("turn.end", after=start)
            assert screen.last("message")["message"]["text"] == "You chose **once**."

            start = len(screen.events)
            await screen.op("send", text="please approve this")
            await until(lambda: "once" in display.painter.buttons, what="the buttons again")
            await asyncio.sleep(0.4)
            await board.hold(keys.KEY_VOICECOMMAND, keys.HOLD_S + 0.3)  # let go before Deny filled: nothing
            await asyncio.sleep(0.2)
            assert display.model.prompt is not None
            await board.hold(keys.KEY_VOICECOMMAND, keys.HOLD_S + keys.CHOOSE_S + 0.2)
            await screen.wait("turn.end", after=start)
            assert screen.last("message")["message"]["text"] == "You chose **deny**."
            assert not FakeRecorder.started  # presses on an approval never open the microphone
    run(main())


def test_the_one_button_can_switch_and_hold_to_answer(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch, kind="button") as (fake, service, screen, display, board):
            # The default: no single tap allows anything.
            start = len(screen.events)
            await screen.op("send", text="please approve this")
            await until(lambda: "once" in display.painter.buttons, what="the buttons")
            assert display.painter.hint == "Press to switch, hold to answer" and display.painter.focus == "deny"
            await asyncio.sleep(0.4)  # they wait a moment before answering anything
            await board.hold(keys.KEY_VOICECOMMAND, 0.1)  # a press: the other choice
            await until(lambda: display.painter.focus == "once", what="Allow once shown")
            assert display.model.prompt is not None
            await board.hold(keys.KEY_VOICECOMMAND, 0.6)  # let go before it filled: nothing
            await asyncio.sleep(0.2)
            assert display.model.prompt is not None and display.painter.focus == "once"
            await board.hold(keys.KEY_VOICECOMMAND, keys.CHOOSE_S + 0.2)
            await screen.wait("turn.end", after=start)
            assert screen.last("message")["message"]["text"] == "You chose **once**."
            assert not FakeRecorder.started  # presses on an approval never open the microphone
    run(main())
