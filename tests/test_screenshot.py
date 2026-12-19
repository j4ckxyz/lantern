"""Hermes looking at the screen (look_at_screen): only when the person turns it on in
settings.toml, never of the lock screen, while setting up, resting or half typed, at most one
picture every 10 s, and the screen says so each time."""

from __future__ import annotations

import asyncio
import base64
import json
import logging

from conftest import until
from lantern import config, service as service_mod
from test_voice import pressed

PNG = b"\x89PNG\r\n\x1a\n"


def _text(result) -> str:
    return " ".join(c.get("text", "") for c in result["content"] if c["type"] == "text")


def test_hermes_sees_the_small_display_only_when_allowed(run, short_tmp, desk_ctx, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="lantern.service")

    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen, display, board):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            # Off until the person turns it on, and the display is not even asked.
            refused = await fake.mcp_call("look_at_screen", {})
            assert refused["isError"] and "hermes_screenshots" in _text(refused)
            assert service._captured_at < 0 and not service._captures
            assert [c.captures for c in service.clients].count(True) == 1  # the display said it can

            config.write_settings({"hermes_screenshots": True}, short_tmp)
            start = len(screen.events)
            seen = await fake.mcp_call("look_at_screen", {})
            assert not seen["isError"], seen
            assert seen["content"][0]["type"] == "text"  # the sentence, then the picture
            image = seen["content"][1]
            assert image["type"] == "image" and image["mimeType"] == "image/png"
            data = base64.b64decode(image["data"])
            assert data.startswith(PNG)
            assert (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")) == (320, 240)
            assert "320x240" in _text(seen)
            # The screen says so, on both screens, and the log has a line (but never the picture).
            await screen.wait("notice", after=start, where=lambda e: e["text"] == "Hermes looked at the screen.")
            await until(lambda: display.model.notice and display.model.notice[0] == "Hermes looked at the screen.",
                        what="the notice on the display")
            assert any("Hermes looked at the screen" in r.getMessage() for r in caplog.records)

            # At most one every 10 seconds.
            again = await fake.mcp_call("look_at_screen", {})
            assert again["isError"] and "every 10 seconds" in _text(again)

            # Never while something is half typed, resting or dark, or on the lock screen.
            def refusal_for(setup, undo):
                async def go():
                    service._captured_at = -1e9
                    setup()
                    try:
                        result = await fake.mcp_call("look_at_screen", {})
                    finally:
                        undo()
                    assert result["isError"]
                    return _text(result)
                return go()

            display.model.draft = "my bank pin is"
            typed = await refusal_for(lambda: None, lambda: setattr(display.model, "draft", ""))
            assert "typing" in typed

            real_mode = display.painter._mode
            rest = await refusal_for(lambda: setattr(display.painter, "_mode", lambda *a: "rest"),
                                     lambda: delattr(display.painter, "_mode"))
            assert "resting" in rest and display.painter._mode == real_mode
            # Resting, the display told the service it is on its lock screen; awake, back on the chat.
            await until(lambda: service.desk.screen == "lock", what="the lock screen told")
            display.wake.set()
            await until(lambda: service.desk.screen == "chat", what="the chat told")
            dark = await refusal_for(lambda: setattr(display.painter, "_mode", lambda *a: "off"),
                                     lambda: delattr(display.painter, "_mode"))
            assert "resting" in dark

            await screen.op("screen", view="lock")
            locked = await refusal_for(lambda: None, lambda: None)
            assert "lock screen" in locked
            await screen.op("screen", view="chat")

            # Turned off again in the file: refused straight away.
            config.write_settings({"hermes_screenshots": False}, short_tmp)
            service._captured_at = -1e9
            off = await fake.mcp_call("look_at_screen", {})
            assert off["isError"] and "hermes_screenshots" in _text(off)
            notices = [e for e in screen.events[start:] if e["type"] == "notice"
                       and e["text"] == "Hermes looked at the screen."]
            assert len(notices) == 1  # only the one picture that was taken
    run(main())


def test_only_a_screen_that_says_it_can_is_asked_and_it_must_send_a_picture(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        config.write_settings({"hermes_screenshots": True}, short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            # The touch screen in a browser cannot draw itself: nobody is asked.
            nobody = await fake.mcp_call("look_at_screen", {})
            assert nobody["isError"] and "No screen here can take a picture" in _text(nobody)
            assert not screen.of("capture")

            # A client that says it can is asked, and only it may answer.
            await screen.op("capture.able")

            async def answer(**fields):
                service._captured_at = -1e9
                start = len(screen.events)
                call = asyncio.ensure_future(fake.mcp_call("look_at_screen", {}))
                asked = await screen.wait("capture", after=start)
                if fields:
                    await screen.ws.send(json.dumps({"op": "capture.done", "id": asked["id"], **fields}))
                return await call

            not_png = await answer(png=base64.b64encode(b"<svg>").decode())
            assert not_png["isError"] and "did not send a picture" in _text(not_png)
            said_no = await answer(error="Someone is typing on the desk.")
            assert said_no["isError"] and _text(said_no) == "Someone is typing on the desk."
            monkeypatch.setattr(service_mod, "CAPTURE_WAIT_S", 0.3)
            silent = await answer()
            assert silent["isError"] and "did not answer" in _text(silent)
            assert not service._captures
            assert not [e for e in screen.events if e["type"] == "notice" and "looked" in e.get("text", "")]
    run(main())


def test_no_screen_and_nothing_hermes_can_reach_turns_it_on(run, short_tmp, desk_ctx):
    assert "hermes_screenshots" in config.FILE_DEFAULTS and config.ALL_DEFAULTS["hermes_screenshots"] is False
    assert config.clean_settings({"hermes_screenshots": True}) == {}

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            result = await screen.op("settings.set", changes={"hermes_screenshots": True})
            assert not result["ok"]
            for name, args in [("set_theme", {"hermes_screenshots": True}),
                               ("put_widget", {"widget": {"id": "w", "type": "text", "hermes_screenshots": True,
                                                          "data": {"text": "x"}}})]:
                await fake.mcp_call(name, args)
            values, _ = config.read_settings_file(config.settings_path(short_tmp))
            assert values.get("hermes_screenshots") is not True
            assert "hermes_screenshots" not in service.snapshot()["settings"]
    run(main())
