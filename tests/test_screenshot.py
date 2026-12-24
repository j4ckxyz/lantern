"""Hermes looking at the screen (look_at_screen): only when the person turns it on in
settings.toml, never of the lock screen, while setting up, resting or half typed, at most one
picture every 10 s, and the screen says so each time."""

from __future__ import annotations

import asyncio
import base64
import json
import logging

from lantern import config, service as service_mod

PNG = b"\x89PNG\r\n\x1a\n"


def _text(result) -> str:
    return " ".join(c.get("text", "") for c in result["content"] if c["type"] == "text")


def test_hermes_sees_the_screen_only_when_allowed(run, short_tmp, desk_ctx, caplog):
    caplog.set_level(logging.INFO, logger="lantern.service")
    png = PNG + b"\0\0\0\rIHDR" + (320).to_bytes(4, "big") + (240).to_bytes(4, "big")

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            await screen.op("capture.able")
            # Off until the person turns it on, and the screen is not even asked.
            refused = await fake.mcp_call("look_at_screen", {})
            assert refused["isError"] and "hermes_screenshots" in _text(refused)
            assert service._captured_at < 0 and not screen.of("capture")

            config.write_settings({"hermes_screenshots": True}, short_tmp)
            start = len(screen.events)
            call = asyncio.ensure_future(fake.mcp_call("look_at_screen", {}))
            asked = await screen.wait("capture", after=start)
            await screen.ws.send(json.dumps({"op": "capture.done", "id": asked["id"],
                                             "png": base64.b64encode(png).decode()}))
            seen = await call
            assert not seen["isError"], seen
            assert seen["content"][0]["type"] == "text"  # the sentence, then the picture
            image = seen["content"][1]
            assert image["type"] == "image" and image["mimeType"] == "image/png"
            assert base64.b64decode(image["data"]) == png and "320x240" in _text(seen)
            # The screen says so, and the log has a line (but never the picture).
            await screen.wait("notice", after=start, where=lambda e: e["text"] == "Hermes looked at the screen.")
            assert any("Hermes looked at the screen" in r.getMessage() for r in caplog.records)

            # At most one every 10 seconds, and never of the lock screen.
            again = await fake.mcp_call("look_at_screen", {})
            assert again["isError"] and "every 10 seconds" in _text(again)
            service._captured_at = -1e9
            await screen.op("screen", view="lock")
            locked = await fake.mcp_call("look_at_screen", {})
            assert locked["isError"] and "lock screen" in _text(locked)
            await screen.op("screen", view="chat")

            # Turned off again in the file: refused straight away.
            config.write_settings({"hermes_screenshots": False}, short_tmp)
            off = await fake.mcp_call("look_at_screen", {})
            assert off["isError"] and "hermes_screenshots" in _text(off)
            assert len(screen.of("capture")) == 1  # only the one picture that was taken
    run(main())


def test_only_a_screen_that_says_it_can_is_asked_and_it_must_send_a_picture(run, short_tmp, desk_ctx, monkeypatch):
    async def main():
        config.write_settings({"hermes_screenshots": True}, short_tmp)
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("mcp", where=lambda e: e["mcp"]["state"] == "connected")
            # Nothing connected says it can draw itself: nobody is asked.
            nobody = await fake.mcp_call("look_at_screen", {})
            assert nobody["isError"] and "not connected" in _text(nobody)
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
