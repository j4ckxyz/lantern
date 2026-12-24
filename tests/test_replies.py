"""How the desk asks for short answers, longer ones, and reactions, without changing the shared chat."""

from __future__ import annotations

from conftest import until


def _submits(fake):
    return [p for m, p in fake.rpc_log if m == "prompt.submit"]


def test_desk_messages_ask_for_short_answers_and_the_shared_chat_is_left_alone(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            # The main chat is shared with the phone: resumed as Hermes's own apps resume it, so its
            # system prompt (and every other client's answers) never take the desk's style.
            resumes = [p for m, p in fake.rpc_log if m == "session.resume"]
            assert resumes and all(p.get("source") == "gui" for p in resumes)

            start = len(screen.events)
            await screen.op("send", text="something long please")
            await screen.wait("turn.end", after=start)
            assert "answer in a few short lines" in _submits(fake)[-1]["text"]
            mine = next(e["message"] for e in screen.events[start:] if e["type"] == "message" and e["message"]["role"] == "user")
            assert mine["text"] == "something long please"  # the note is never shown on the desk
            short = screen.last("message")["message"]["text"]
            assert short.startswith("Three things this week") and len(short) < 200

            # Held send button: the full answer, this time only.
            start = len(screen.events)
            await screen.op("send", text="something long again", length="full")
            await screen.wait("turn.end", after=start)
            assert "full answer is fine" in _submits(fake)[-1]["text"]
            assert "## Your week at a glance" in screen.last("message")["message"]["text"]

            # Turned off in Settings: plain messages, as any other client sends them.
            await screen.op("settings.set", changes={"short_replies": False})
            start = len(screen.events)
            await screen.op("send", text="plain please")
            await screen.wait("turn.end", after=start)
            assert "Lantern desk" not in _submits(fake)[-1]["text"]

            # Reloaded from Hermes, the desk's messages show without their note.
            await screen.op("chat.new")
            view = (await screen.op("chat.open", profile="default"))["view"]
            texts = [m["text"] for m in view["messages"] if m["role"] == "user"]
            assert "something long please" in texts and not any("Lantern desk" in t for t in texts)
    run(main())


def test_a_screen_that_says_its_size_gets_answers_that_fit_it(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            assert (await screen.op("screen.size", cols=30, rows=8))["ok"]  # the 2.8 inch panel's page
            start = len(screen.events)
            await screen.op("send", text="something long please")
            await screen.wait("turn.end", after=start)
            note = fake.notes[-1]
            assert "30 characters by 8 lines" in note and "Answer in at most 50 words" in note, note
            assert fake.styles[-1] == "brief" and "Three things this week" in screen.last("message")["message"]["text"]
            mine = next(e["message"] for e in screen.events[start:] if e["type"] == "message" and e["message"]["role"] == "user")
            assert mine["text"] == "something long please"  # the longer note is hidden as well

            # A budget of one's own, for every screen.
            await screen.op("settings.set", changes={"short_reply_words": 30})
            start = len(screen.events)
            await screen.op("send", text="something long again")
            await screen.wait("turn.end", after=start)
            assert "Answer in at most 30 words" in fake.notes[-1]

            # Ctrl+L, or Longer answer: the full version, with no budget.
            reply = screen.last("message")["message"]
            start = len(screen.events)
            await screen.op("expand", message_id=reply["id"])
            await screen.wait("turn.end", after=start)
            assert fake.styles[-1] == "full" and "at most" not in fake.notes[-1]

            for cols, rows in ((4, 8), (30, 1), ("30", 8), (30, None)):
                result = await screen.op("screen.size", cols=cols, rows=rows)
                assert not result["ok"], (cols, rows)
    run(main())


def test_the_note_fits_the_screen_it_came_from():
    from lantern.conversation import _NOTE_RE, DESK_NOTE, brief_note, reply_words, spoken_note

    assert reply_words(30, 8) == 50  # the panel: about a screenful and a quarter
    assert reply_words(28, 15) == 90 and reply_words(8, 2) == 20 and reply_words(200, 100) == 400
    assert brief_note() == DESK_NOTE["brief"]  # a screen that never said its size
    assert "at most 40 words" in brief_note(words=40) and "Its screen" not in brief_note(words=40)
    for note in (brief_note(30, 8), brief_note(30, 8, 25), DESK_NOTE["brief"], DESK_NOTE["full"],
                 brief_note(30, 8, spoken=True), brief_note(spoken=True), spoken_note(), spoken_note(full=True)):
        assert _NOTE_RE.sub("", f"Will it rain?\n\n{note}") == "Will it rain?", note


def test_hermes_is_told_when_its_answer_will_be_read_out(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")

            async def note(**fields):
                start = len(screen.events)
                assert (await screen.op("send", text="Will it rain?", **fields))["ok"]
                await screen.wait("turn.end", after=start)
                mine = next(e["message"] for e in screen.events[start:]
                            if e["type"] == "message" and e["message"]["role"] == "user")
                assert mine["text"] == "Will it rain?"
                return fake.notes[-1]

            assert "out loud" not in await note()
            await screen.op("settings.set", changes={"read_aloud": True})
            assert "spoken out loud" in await note()
            assert "full answer is fine" in await note(length="full")
            # A small display is silent unless it says that it speaks.
            await screen.op("screen.size", cols=30, rows=8)
            assert "out loud" not in await note()
            await screen.op("screen.size", cols=30, rows=8, speaks=True)
            told = await note()
            assert "spoken out loud" in told and "at most 50 words" in told
            await screen.op("settings.set", changes={"short_replies": False})
            assert "spoken out loud" in await note()
    run(main())


def test_side_chats_are_the_desks_own(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            await screen.op("chat.new")
            await screen.op("chat.open", profile="default", session_id="disc-1")
            resumes = [p for m, p in fake.rpc_log if m == "session.resume"]
            assert resumes[-1]["source"] == "lantern"  # a chat only the desk uses keeps its own platform
    run(main())


def test_a_longer_answer_to_one_reply(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            start = len(screen.events)
            await screen.op("send", text="something long please")
            await screen.wait("turn.end", after=start)
            reply = screen.last("message")["message"]
            start = len(screen.events)
            assert (await screen.op("expand", message_id=reply["id"]))["ok"]
            await screen.wait("turn.end", after=start)
            asked = next(e["message"] for e in screen.events[start:] if e["type"] == "message" and e["message"]["role"] == "user")
            assert asked["text"] == "Longer answer, please"
            sent = _submits(fake)[-1]["text"]
            assert "full, detailed version" in sent and "Three things this week" in sent and "full answer is fine" in sent
    run(main())


def test_reactions_go_to_hermes_and_come_back(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            # On a stored message: by its row.
            stored = next(m for m in service.conversation.view["messages"] if m["role"] == "assistant")
            result = await screen.op("react", message_id=stored["id"], emoji="👍")
            assert result["ok"] and result["reactions"] == [{"emoji": "👍", "author": "you"}]
            row = next(r for r in fake.messages["bot-1"] if f"m{r['id']}" == stored["id"])
            assert row["reactions"][0]["emoji"] == "👍"
            again = await screen.op("react", message_id=stored["id"], emoji="👍")
            assert again["reactions"] == []  # the same emoji again takes it back

            # On the reply that just arrived (no row id yet): as the newest reply.
            start = len(screen.events)
            await screen.op("send", text="hello")
            await screen.wait("turn.end", after=start)
            live = screen.last("message")["message"]
            result = await screen.op("react", message_id=live["id"], emoji="❤️")
            assert result["ok"]
            painted = await screen.wait("message", after=start, where=lambda e: e["message"].get("reactions"))
            assert painted["message"]["id"] == live["id"]
            assert [p for m, p in fake.rpc_log if m == "message.react"][-1]["newest_role"] == "assistant"

            bad = await screen.op("react", message_id=live["id"], emoji="x" * 20)
            assert not bad["ok"]
    run(main())


def test_hermes_seeing_reactions_is_a_setting_the_desk_can_turn_on(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp) as (fake, service, screen):
            def known(e):
                return e["type"] in ("hello", "hermes") and (e.get("hermes") or {}).get("reactions_seen") is not None

            # In the snapshot if the service already knew when the screen connected; else an event.
            seen = await until(lambda: next((e for e in screen.events if known(e)), None), what="the reactions setting")
            assert seen["hermes"]["reactions_seen"] is False
            assert (await screen.op("reactions.enable"))["ok"]
            assert fake.config["display"]["message_reactions"] is True
            await screen.wait("hermes", where=lambda e: e["hermes"]["reactions_seen"] is True)
    run(main())


def test_the_desks_own_tools_have_plain_labels():
    from lantern.conversation import _tool_label

    assert _tool_label("mcp_lantern_desk_set_widgets", {}) == "Setting up the lock screen"
    assert _tool_label("mcp_lantern_desk_set_theme", {}) == "Changing the desk's colours"
    assert _tool_label("mcp_github_list_issues", {}) == "Github list issues"
    assert _tool_label("web_search", {"context": "weather\nmore"}) == "Web search: weather"
