"""A new chat after a quiet spell, and the way back to earlier ones (docs/local-api.md)."""

from __future__ import annotations

import asyncio
import json
import time

from conftest import until

from lantern import cli, config

HOURS = 3600


def test_a_desk_back_after_a_quiet_spell_starts_afresh_and_the_first_message_makes_the_chat(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, away_s=5 * HOURS) as (fake, service, screen):
            hello = await screen.wait("hello", where=lambda e: e["state"] == "ready")
            view = hello["view"]
            assert view["fresh"] and view["kind"] == "main" and view["session_id"] == "" and view["messages"] == []
            earlier = view["earlier"]
            assert earlier["session_id"] == "bot-1" and earlier["kind"] == "main" and "profile" not in earlier
            assert "coat" in earlier["preview"] and earlier["last_active"] < time.time() - 4 * HOURS
            # Waiting changes nothing in Hermes: the phone still has the same main chat.
            assert fake.profiles["default"]["main"] == "bot-1"
            assert not any(m == "session.create" for m, _ in fake.rpc_log)

            start = len(screen.events)
            await screen.op("send", text="What's on this afternoon?")
            made = await screen.wait("view", after=start)
            new_id = made["view"]["session_id"]
            assert new_id and new_id != "bot-1" and not made["view"].get("fresh") and made["view"]["kind"] == "main"
            mine = await screen.wait("message", after=start, where=lambda e: e["message"]["role"] == "user")
            assert screen.events.index(made) < screen.events.index(mine)  # the view first, then the message
            await screen.wait("turn.end", after=start)
            created = [p for m, p in fake.rpc_log if m == "session.create"]
            assert created[-1]["title"] == "Bot Chat" and created[-1]["hidden"] is True
            assert fake.profiles["default"]["main"] == new_id  # the phone follows from here
            submitted = [p for m, p in fake.rpc_log if m == "prompt.submit"]
            assert fake.live[submitted[-1]["session_id"]]["stored"] == new_id

            # Every main chat, this one first; the earlier one by what was said in it.
            await until(lambda: service.conversation._main_id("default") == new_id, what="the new main chat")
            rows = (await screen.op("sessions.list", profile="default", main=True))["sessions"]
            assert [r["id"] for r in rows] == [new_id, "bot-1"]
            assert rows[0]["is_main"] and rows[0]["title"] == "Main chat"
            assert not rows[1]["is_main"] and rows[1]["title"] == "Earlier chat" and rows[1]["preview"].startswith("Morning")
            # The usual list still has the side chats, and calls only the current one the main chat.
            listed = (await screen.op("sessions.list", profile="default"))["sessions"]
            assert [r["id"] for r in listed if r["is_main"]] == [new_id]

            back = await screen.op("chat.open", profile="default", session_id="bot-1")
            assert back["view"]["session_id"] == "bot-1" and back["view"]["kind"] == "session"
            assert back["view"]["title"] == "Earlier chat" and "coat" in back["view"]["messages"][-1]["text"]
    run(main())


def test_going_back_to_the_earlier_chat_before_writing_changes_nothing(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, away_s=5 * HOURS) as (fake, service, screen):
            hello = await screen.wait("hello", where=lambda e: e["state"] == "ready")
            assert hello["view"]["fresh"]
            back = await screen.op("chat.open", profile="default", session_id=hello["view"]["earlier"]["session_id"])
            assert back["view"]["kind"] == "main" and back["view"]["session_id"] == "bot-1" and not back["view"].get("fresh")
            # Opened on purpose, so its quiet spell starts again: no fresh chat at the next look.
            assert not await service.check_quiet()
            assert not any(m == "session.create" for m, _ in fake.rpc_log)
    run(main())


def test_the_phone_carrying_on_brings_the_desk_back_to_the_main_chat(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, away_s=5 * HOURS) as (fake, service, screen):
            await screen.wait("hello", where=lambda e: e["state"] == "ready" and e["view"].get("fresh"))
            start = len(screen.events)
            await fake.post_elsewhere("default", "Remind me about the parents' evening", "18:00, in the hall.")
            view = await screen.wait("view", after=start)
            assert view["view"]["session_id"] == "bot-1" and not view["view"].get("fresh")
            assert "in the hall" in view["view"]["messages"][-1]["text"]
    run(main())


def test_the_quiet_spell_is_measured_and_can_be_turned_off(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setattr("lantern.service.QUIET_CHECK_S", 0.1)

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            hello = await screen.wait("hello", where=lambda e: e["state"] == "ready")
            assert not hello["view"].get("fresh")  # an hour ago is not a quiet spell (4 hours)

            await screen.op("settings.set", changes={"new_chat_after_s": 0})
            assert not await service.check_quiet()
            service.conversation._used = 0
            for m in service.conversation.view["messages"]:
                m["ts"] -= 10 * 24 * HOURS
            assert not await service.check_quiet()  # 0: never

            start = len(screen.events)
            await screen.op("settings.set", changes={"new_chat_after_s": 600})
            fresh = await screen.wait("view", after=start, where=lambda e: e["view"].get("fresh"))
            assert fresh["view"]["earlier"]["session_id"] == "bot-1"
            assert service.settings["new_chat_after_s"] == 600
    run(main())


def test_a_new_chat_by_hand_and_nothing_in_the_way(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("hello", where=lambda e: e["state"] == "ready")
            c = service.conversation
            # A prompt waiting for an answer holds a fresh chat off, however quiet it has been.
            c.prompt = {"id": "p1"}
            c._used = 0
            for m in c.view["messages"]:
                m["ts"] -= 5 * HOURS
            assert c.quiet_for() > 4 * HOURS and not c.fresh_due(4 * HOURS)
            c.prompt = None
            assert c.fresh_due(4 * HOURS)

            made = await screen.op("chat.new", main=True)
            assert made["view"]["fresh"] and made["view"]["earlier"]["session_id"] == "bot-1"
            again = await screen.op("chat.new", main=True)  # a fresh view again keeps its way back
            assert again["view"]["earlier"]["session_id"] == "bot-1"
            # A command in a fresh view is its first message too: it makes the chat to run in.
            start = len(screen.events)
            out = await screen.op("command", text="/usage")
            assert out["ok"] and "1,234 tokens" in out["output"]
            view = await screen.wait("view", after=start)
            assert view["view"]["session_id"] not in ("", "bot-1") and not view["view"].get("fresh")
    run(main())


def test_a_reconnect_keeps_the_fresh_chat(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, away_s=5 * HOURS) as (fake, service, screen):
            await screen.wait("hello", where=lambda e: e["state"] == "ready" and e["view"].get("fresh"))
            start = len(screen.events)
            for ws in list(fake.connections):
                await ws.close()
            await screen.wait("link", after=start, where=lambda e: e["state"] == "offline")
            hello = await screen.wait("hello", after=start, where=lambda e: e["state"] == "ready", timeout=15)
            assert hello["view"]["fresh"] and hello["view"]["earlier"]["session_id"] == "bot-1"
            assert not any(m == "session.create" for m, _ in fake.rpc_log)
    run(main())


# -- from the command line ------------------------------------------------------------------------

def test_lantern_chats_lists_goes_back_and_starts_a_new_one(run, short_tmp, desk_ctx, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(short_tmp))

    async def main():
        async with desk_ctx(short_tmp, away_s=5 * HOURS) as (fake, service, screen):
            await screen.wait("hello", where=lambda e: e["state"] == "ready" and e["view"].get("fresh"))
            assert await asyncio.to_thread(cli.main, ["chats"]) == 0
            out = capsys.readouterr().out
            assert "A new chat is open" in out and " 1. " in out and "lantern chats open N" in out
            assert "* 1." not in out  # nothing listed is open: the fresh chat isn't made yet

            assert await asyncio.to_thread(cli.main, ["chats", "--json"]) == 0
            listed = json.loads(capsys.readouterr().out)
            assert listed["fresh"] and listed["chats"][0]["id"] == "bot-1" and listed["chats"][0]["is_main"]

            assert await asyncio.to_thread(cli.main, ["chats", "open", "1"]) == 0
            await until(lambda: service.conversation.view["session_id"] == "bot-1", what="back to the earlier chat")
            assert not service.conversation.view.get("fresh")
            capsys.readouterr()
            assert await asyncio.to_thread(cli.main, ["chats"]) == 0
            assert "* 1." in capsys.readouterr().out

            assert await asyncio.to_thread(cli.main, ["chats", "open", "9"]) == 1
            assert "from 1 to" in capsys.readouterr().err
            assert await asyncio.to_thread(cli.main, ["chats", "new"]) == 0
            await until(lambda: service.conversation.view.get("fresh"), what="a new chat")
            assert not any(m == "session.create" for m, _ in fake.rpc_log)  # made by the first message
    run(main())


def test_lantern_setup_asks_which_bot(run, short_tmp, desk_ctx, monkeypatch, capsys):
    monkeypatch.setenv("LANTERN_HOME", str(short_tmp))

    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("hello", where=lambda e: e["state"] == "ready")
            keep = await asyncio.to_thread(cli._choose_bot, lambda _: "")
            out = capsys.readouterr().out
            assert keep is None and "more than one bot" in out and "(now)" in out
            assert config.read_settings_file(config.settings_path())[0].get("default_profile") is None

            assert await asyncio.to_thread(cli._choose_bot, lambda _: "nobody") is None
            assert "no bot nobody" in capsys.readouterr().out
            assert await asyncio.to_thread(cli._choose_bot, lambda _: "Sidequest Content") == "sidequest-content"
            assert config.read_settings_file(config.settings_path())[0]["default_profile"] == "sidequest-content"
            names = [b["name"] for b in service.conversation.profiles]
            number = str(names.index("default") + 1)
            assert await asyncio.to_thread(cli._choose_bot, lambda _: number) == "default"
    run(main())


def test_lantern_setup_with_one_bot_asks_nothing(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_bots", lambda: ([{"name": "default", "display_name": "Hermes"}], "ready"))
    assert cli._choose_bot(lambda _: (_ for _ in ()).throw(AssertionError("asked"))) is None
    monkeypatch.setattr(cli, "_bots", lambda: ([], "offline"))
    assert cli._choose_bot(lambda _: "1", wait_s=0) is None
    assert "lantern bot" in capsys.readouterr().out


def test_when_a_chat_was_last_used():
    now = time.mktime((2026, 12, 17, 15, 0, 0, 0, 0, -1))
    assert cli._when(now - 3600, now) == "today 14:00"
    assert cli._when(time.mktime((2026, 12, 16, 21, 40, 0, 0, 0, -1)), now) == "yesterday 21:40"
    assert cli._when(time.mktime((2026, 12, 14, 18, 5, 0, 0, 0, -1)), now) == "Mon 14 Dec 18:05"
    assert cli._when(None, now) == "not used yet"


# -- on the small display ------------------------------------------------------------------------

def test_the_small_display_goes_back_lists_the_chats_and_starts_a_new_one(run, short_tmp, desk_ctx, monkeypatch):
    from lantern.display import keys
    from test_voice import pressed

    def ctrl(code: int) -> bytes:
        return (keys.key(keys.KEY_LEFTCTRL, 1) + keys.key(code, 1) + keys.key(code, 0)
                + keys.key(keys.KEY_LEFTCTRL, 0))

    def tap(code: int) -> bytes:
        return keys.key(code, 1) + keys.key(code, 0)

    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch, away_s=5 * HOURS) as (fake, service, screen, display, board):
            model = display.model
            await until(lambda: model.going_back, what="a fresh chat on the display")
            shown = " ".join(display.painter.shown)
            assert "New chat" in shown and "Earlier chat, 6 hours ago" in shown and "parents' evening" in shown

            board.press(tap(keys.KEY_LEFT))  # back to the earlier chat
            await until(lambda: not model.fresh and model.session_id == "bot-1", what="the earlier chat")
            assert not any(m == "session.create" for m, _ in fake.rpc_log)

            board.press(ctrl(keys.KEY_N))  # a new one by hand
            await until(lambda: model.going_back, what="a fresh chat again")

            board.press(ctrl(keys.KEY_O))  # the list: the main chat (bot-1, the earlier one) is all there is
            await until(lambda: model.chats, what="the list")
            assert [r["id"] for r in model.chats] == ["bot-1"]
            await until(lambda: "Earlier chats" in " ".join(display.painter.shown), what="the list on screen")
            board.press(keys.key(keys.KEY_ESC, 1) + keys.key(keys.KEY_ESC, 0))
            await until(lambda: model.chats is None, what="the list closed")

            board.press(keys.typing("Morning\n"))  # the first message makes the new chat
            await until(lambda: not model.fresh and model.session_id not in ("", "bot-1"), what="the new chat")
            await until(lambda: fake.profiles["default"]["main"] == model.session_id, what="Hermes's new main chat")

            board.press(ctrl(keys.KEY_O))
            await until(lambda: model.chats and len(model.chats) == 2, what="both chats listed")
            assert model.chats[model.chat_at]["id"] == model.session_id  # the open one is chosen to begin with
            board.press(tap(keys.KEY_DOWN) + keys.key(keys.KEY_ENTER, 1) + keys.key(keys.KEY_ENTER, 0))
            await until(lambda: model.session_id == "bot-1" and model.chats is None, what="the earlier chat, from the list")
    run(main())
