"""Voice: the microphone, trimming silence, and voice messages through a stand-in OpenRouter, end
to end with the service. No real key or microphone is involved."""

from __future__ import annotations

import asyncio
import base64
import http.server
import io
import json
import logging
import math
import stat
import threading
import time
import wave
from array import array
from pathlib import Path
from typing import Any, Dict, List

import pytest

from lantern import config, mic, stt, talk

KEY = "sk-or-v1-test-0123456789abcdef-never-shown"
RATE = 16_000


def tone(seconds: float, amplitude: int = 8000, hz: int = 440) -> bytes:
    samples = array("h", (int(amplitude * math.sin(2 * math.pi * hz * n / RATE)) for n in range(int(seconds * RATE))))
    return samples.tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * RATE) * 2)


SPEECH = silence(0.6) + tone(1.0) + silence(0.6)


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


def test_talk_uses_the_desks_microphone(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "screen_base", lambda: tmp_path)
    assert talk.mic_setting() == ""
    config.settings_path(tmp_path).write_text('[voice]\nmic = "plughw:CARD=Mini"\n')
    assert talk.mic_setting() == "plughw:CARD=Mini"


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
