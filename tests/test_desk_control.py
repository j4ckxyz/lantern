"""Hermes doing for the owner what the desk's keyboard can: locking it, chats, settings and their
defaults, through the desk's MCP tools; and what stays the owner's alone, whatever Hermes sends."""

from __future__ import annotations

import asyncio
import json
import time

from conftest import until
from lantern import config, mcp
from lantern.display import canvas, demo


def _text(result) -> str:
    return " ".join(c.get("text", "") for c in result["content"] if c["type"] == "text")


def _value(result):
    assert not result["isError"], _text(result)
    return result.get("structuredContent") or json.loads(_text(result))


def test_every_setting_is_either_hermess_to_change_or_the_owners():
    every = set(config.ALL_DEFAULTS)
    hermes, owner = set(config.HERMES_SETTINGS), set(config.OWNER_ONLY)
    assert hermes | owner == every and not hermes & owner  # a new setting has to be put in one
    for key in ("lock_after_s", "hermes_tools", "hermes_screenshots", "button", "button_approval", "mic",
                "touch_calibration", "stt_model", "display_rotate", "wake_word", "speaker"):
        assert config.hermes_may_not(key), key
    assert config.hermes_may_not("no_such_thing") == "There is no setting called no_such_thing."
    names = {t["name"] for t in mcp.TOOLS}
    assert not any("unlock" in n or "approv" in n or "secret" in n or "key" in n for n in names)
    # The owner's settings, by name, are in the docs Hermes's limits are written in.
    doc = (config.Path(__file__).parent.parent / "docs" / "configuration.md").read_text()
    section = doc.split("## What Hermes may change", 1)[1].split("\n## ", 1)[0]
    for key in config.HERMES_SETTINGS:
        assert f"`{key}`" in section, key


def test_hermes_changes_what_it_may_and_puts_it_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            status = _value(await fake.mcp_call("desk_status", {}))
            assert status["settings"]["text_size"] == {"value": "comfortable", "default": "comfortable",
                                                       "takes": config.allowed("text_size")}
            assert "lantern" in status["looks"] and "lock_after_s" in status["owner_only"]
            assert "touchscreen" in status["device"] and status["chat"]["profile"] == "default"

            start = len(screen.events)
            done = _value(await fake.mcp_call("change_settings", {"changes": {"text_size": "large", "theme": "light"}}))
            assert done["changed"] == {"text_size": {"from": "comfortable", "to": "large"},
                                       "theme": {"from": "dark", "to": "light"}}
            await screen.wait("settings", after=start, where=lambda e: e["settings"]["text_size"] == "large")
            notice = await screen.wait("notice", after=start)
            assert notice["text"] == "Hermes changed text size, theme."  # the owner sees what Hermes did
            text = config.settings_path(service.home).read_text()
            assert 'text_size = "large"' in text and 'theme = "light"' in text

            # The owner's own: refused with the reason, and nothing in the same call changes.
            for changes, reason in (({"lock_after_s": 0}, "The lock is the owner's"),
                                    ({"theme": "dark", "button_approval": "tap"}, "approvals"),
                                    ({"hermes_tools": False}, "Which tools Hermes has"),
                                    ({"hermes_screenshots": True}, "see the screen"),
                                    ({"stt_model": "a/b"}, "voice"),
                                    ({"mic": "hw:1"}, "hardware"),
                                    ({"text_size": "huge"}, "text_size takes"),
                                    ({"colours": "nonesuch"}, "no look called nonesuch"),
                                    ({"default_profile": "nobody"}, "no bot called nobody")):
                refused = await fake.mcp_call("change_settings", {"changes": changes})
                assert refused["isError"] and reason in _text(refused), (changes, _text(refused))
                assert "Nothing was changed" in _text(refused)
            assert service.settings["theme"] == "light" and service.settings["lock_after_s"] == 120
            assert config.settings_path(service.home).read_text() == text

            # The button's gestures are Hermes's to change, but never so the button is stuck.
            pad = {"button_press": "back", "button_double": "ok", "button_hold": "menu"}
            done = _value(await fake.mcp_call("change_settings", {"changes": pad}))
            assert done["changed"]["button_hold"] == {"from": "talk", "to": "menu"}
            for call, args in (("change_settings", {"changes": {"button_hold": "none"}}),
                               ("restore_defaults", {"settings": ["button_hold"]})):
                refused = await fake.mcp_call(call, args)
                assert refused["isError"] and "would be stuck" in _text(refused), _text(refused)
                assert "Nothing was changed" in _text(refused)
            assert service.settings["button_hold"] == "menu"
            _value(await fake.mcp_call("restore_defaults", {"settings": list(pad)}))
            assert service.settings["button_press"] == "next"

            # A look by name; then back to the desk's defaults, one setting and then everything.
            _value(await fake.mcp_call("change_settings", {"changes": {"colours": "ember"}}))
            await until(lambda: service.desk.theme.get("from") == "settings", what="the look")
            back = _value(await fake.mcp_call("restore_defaults", {"settings": ["text_size"]}))
            assert back["restored"] == {"text_size": {"from": "large", "to": "comfortable"}}
            assert "\ntext_size = " not in config.settings_path(service.home).read_text()  # commented out
            refused = await fake.mcp_call("restore_defaults", {"settings": ["lock_after_s"]})
            assert refused["isError"] and "The lock is the owner's" in _text(refused)
            _value(await fake.mcp_call("set_theme", {"accent": "#3fb6ff"}))
            everything = _value(await fake.mcp_call("restore_defaults", {"all": True}))
            assert everything["restored"]["theme"] == {"from": "light", "to": "dark"}
            assert everything["restored"]["colours"] == {"from": "ember", "to": "lantern"}
            assert service.settings["theme"] == "dark" and not service.desk.hermes_theme
    run(main())


def test_hermes_changes_its_voice_within_the_owners_speech_model(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            speech = {"model": "hexgrad/kokoro-82m", "voice": "bf_emma", "api_key": "sk-or-secret",
                      "base_url": "https://openrouter.ai/api/v1"}
            fake.config["tts"] = {"provider": "openai", "openai": dict(speech)}
            listed = await fake.mcp_call("list_voices", {})
            assert _value(listed)["now"] == "bf_emma" and "af_heart" in _value(listed)["voices"]
            assert "sk-or" not in _text(listed) and "https" not in _text(listed)
            start = len(screen.events)
            assert _value(await fake.mcp_call("change_voice", {"voice": "af_heart"}))["before"] == "bf_emma"
            assert (await screen.wait("notice", after=start))["text"] == "Hermes changed its voice to af_heart."
            # That one value, and nothing else.
            assert fake.config["tts"] == {"provider": "openai", "openai": {**speech, "voice": "af_heart"}}
            for voice in ("eve", "af_heart+af_bella", "", "../x"):
                refused = await fake.mcp_call("change_voice", {"voice": voice})
                assert refused["isError"] and "Nothing was changed" in _text(refused)
            assert fake.config["tts"]["openai"]["voice"] == "af_heart"

            fake.config["tts"]["openai"]["model"] = "x-ai/grok-voice-tts-1.0"
            assert set(_value(await fake.mcp_call("list_voices", {}))["voices"]) >= {"eve", "leo"}
            fake.config["tts"]["openai"]["model"] = "someone/else"
            assert "no list of voices" in _text(await fake.mcp_call("change_voice", {"voice": "eve"}))
            fake.config["tts"] = {}
            assert "en-GB-SoniaNeural" in _value(await fake.mcp_call("list_voices", {}))["voices"]

            done = _value(await fake.mcp_call("change_settings", {"changes": {"speech_speed": 1.2}}))
            assert done["changed"] == {"speech_speed": {"from": 1.0, "to": 1.2}}
            assert (await fake.mcp_call("change_settings", {"changes": {"speech_speed": 5}}))["isError"]
    run(main())


def test_hermes_starts_and_opens_chats_once_its_reply_is_done(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            await screen.op("send", text="hello there")
            await screen.wait("turn.end")
            c = service.conversation
            chats = _value(await fake.mcp_call("list_chats", {"limit": 5}))["chats"]
            assert chats and chats[0]["is_main"] and set(chats[0]) == {"id", "title", "preview", "last_active", "is_main"}

            # While a reply is being written, the new chat waits for it.
            c.turn = {"id": "t", "text": "Starting a new chat", "status": "", "tools": []}
            start = len(screen.events)
            waited = _value(await fake.mcp_call("new_chat", {}))
            assert waited == {"new_chat": "once this reply is finished"}
            await asyncio.sleep(0.6)
            assert not [e for e in screen.events[start:] if e["type"] == "view"] and not c.view.get("fresh")
            c.turn = None
            fresh = await screen.wait("view", after=start)
            assert fresh["view"]["fresh"] and not fresh["view"]["messages"]

            start = len(screen.events)
            assert _value(await fake.mcp_call("open_chat", {"session_id": "main"}))["when"] == "now"
            back = await screen.wait("view", after=start)
            assert back["view"]["kind"] == "main" and back["view"]["messages"]
            refused = await fake.mcp_call("open_chat", {"session_id": ""})
            assert refused["isError"]
    run(main())


def test_a_new_chat_hermes_asks_for_in_its_reply_stays_once_the_reply_is_done(run, short_tmp, desk_ctx):
    # The reply's own change to the main chat comes after the fresh chat, and is not someone
    # carrying on with it elsewhere.
    async def main():
        async with desk_ctx(short_tmp, word_delay=0.1) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            start = len(screen.events)
            await screen.op("send", text="hello there")
            await screen.wait("turn.start", after=start)
            assert _value(await fake.mcp_call("new_chat", {})) == {"new_chat": "once this reply is finished"}
            await screen.wait("turn.end", after=start)
            fresh = await screen.wait("view", after=start)
            assert fresh["view"]["fresh"]
            await asyncio.sleep(2)  # the refresh after the reply's change has been and gone
            assert [e for e in screen.events[start:] if e["type"] == "view"] == [fresh]
            assert service.conversation.view.get("fresh")
    run(main())


def test_hermes_locks_the_screen_and_only_a_person_unlocks_it(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            start = len(screen.events)
            assert _value(await fake.mcp_call("lock_screen", {})) == {"locked": True, "screen_off": False}
            locked = await screen.wait("lock", after=start)
            assert locked["off"] is False
            assert _value(await fake.mcp_call("lock_screen", {"screen_off": True}))["screen_off"]
    run(main())

    # On the small display: resting while Hermes's reply carries on, dark if asked, a question for
    # the person still shows, and only a person's touch or key ends it.
    from lantern.display.app import Display
    from lantern.display.outputs import Memory

    display = Display(Memory(320, 240, canvas.RGB565))
    model, now, wall = demo.scene("reply")
    display.model = model
    painter = display.painter
    painter.paint(model, now, wall)
    assert painter.mode == "chat"
    model.apply({"type": "lock"})
    model.apply({"type": "turn.start", "turn": {"id": "t", "text": "", "status": "", "tools": []}})
    model.apply({"type": "turn.delta", "text": "Locked. Touch the screen to wake it."})
    painter.paint(model, model.activity_at, wall)
    assert painter.mode == "rest"
    model.apply({"type": "prompt", "prompt": {"id": "p", "kind": "approval", "title": "Run this?", "text": "ls",
                                              "choices": ["once", "deny"]}})
    painter.paint(model, model.activity_at, wall)
    assert painter.mode == "chat"  # a question for the person comes first
    model.apply({"type": "prompt.close", "id": "p"})
    model.apply({"type": "lock", "off": True})
    painter.paint(model, model.activity_at, wall)
    assert painter.mode == "off"
    display.act([("wake",)], time.monotonic())
    painter.paint(model, model.activity_at, wall)
    assert painter.mode == "chat" and not model.locked


def test_hermes_sees_the_small_display_described_as_it_is(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            assert (await screen.op("screen.size", cols=30, rows=9))["ok"]
            status = _value(await fake.mcp_call("desk_status", {}))
            assert status["device"] == "Lantern desk with a small display: 30 characters by 9 lines of text"
            assert not any(word in json.dumps(status) for word in ("password", "openrouter", "token", "credentials"))
    run(main())
