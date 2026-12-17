"""Older and newer Hermes releases: the desk keeps working with what each one offers.

``FakeHermes(flavour="old")`` lacks profiles, commands, compaction, speech and the heartbeat, takes
fewer keys and words its refusals differently. ``flavour="future"`` adds events, fields and the
session-authority way of listing refused keys.
"""

from __future__ import annotations



def test_an_older_hermes_still_chats_and_what_it_lacks_is_turned_off(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, flavour="old") as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready", timeout=20)
            hello = (await screen.op("status"))["status"]
            assert [p["name"] for p in hello["profiles"]] == ["default"]  # no profiles: just the one
            assert hello["view"]["kind"] == "main"

            # A conversation works: keys it does not know are left out and the turn goes through.
            start = len(screen.events)
            assert (await screen.op("send", text="hello from an old desk"))["ok"]
            end = await screen.wait("turn.end", after=start)
            assert end["outcome"] == "success"
            submits = [p for m, p in fake.rpc_log if m == "prompt.submit"]
            assert submits and "surface" not in submits[-1] and "profile" not in submits[-1]

            # The command list is learnt at connect: none here, so the screen is told.
            features = await screen.wait("features", where=lambda e: not e["features"]["commands"])
            assert features["features"]["commands"] is False
            refused = await screen.op("command", text="/usage")
            assert not refused["ok"] and "does not run commands" in refused["error"]

            compact = await screen.op("chat.compact")
            assert not compact["ok"] and "cannot compact" in compact["error"]
            await screen.wait("features", where=lambda e: not e["features"]["compact"])

            start = len(screen.events)
            spoken = await screen.op("speak", message_id=next(
                m["id"] for m in reversed(service.conversation.view["messages"]) if m["role"] == "assistant"))
            assert spoken["ok"]
            ended = await screen.wait("speech.end", after=start)
            assert ended["reason"] == "error" and "cannot read replies aloud" in ended["error"]
            await screen.wait("features", where=lambda e: not e["features"]["speech"])

            # Nothing it lacks is asked for twice on one connection.
            assert sum(1 for m, _ in fake.rpc_log if m == "commands.catalog") == 1
    run(main())


def test_a_newer_hermes_with_more_of_everything(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, flavour="future") as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            start = len(screen.events)
            assert (await screen.op("send", text="hello from the present"))["ok"]
            end = await screen.wait("turn.end", after=start)
            assert end["outcome"] == "success"
            # Refusals listed the session-authority way (data.fields) are handled on a plain socket too.
            made = await screen.op("chat.new")
            assert made["ok"] and made["view"]["kind"] == "session"
            creates = [p for m, p in fake.rpc_log if m == "session.create"]
            assert "idempotency_key" not in creates[-1]
            features = (await screen.op("status"))["status"]["features"]
            assert all(features.values())
    run(main())


def test_an_older_hermes_signs_in_with_a_cookie_and_shows_the_newest_messages(run, short_tmp, desk_ctx):
    import json

    async def main():
        async with desk_ctx(short_tmp, flavour="old") as (fake, service, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready", timeout=20)
            creds = json.loads((short_tmp / "credentials.json").read_text())
            assert creds.get("cookie") and not creds.get("access_token")  # no native sign-in on 0.16 to 0.19
            for i in range(130):
                fake._add("bot-1", "user" if i % 2 == 0 else "assistant", f"message {i}")
            await screen.op("chat.new")
            view = (await screen.op("chat.open", profile="default"))["view"]
            # It ignores newest-first, so the desk pages from the end itself.
            assert view["messages"][-1]["text"] == "message 129" and len(view["messages"]) == 120
            older = await screen.op("history.more")
            assert older["messages"][-1]["text"] == "message 9"
    run(main())


def test_a_hermes_too_old_for_the_desk_says_so(run, short_tmp, desk_ctx):
    async def main():
        async with desk_ctx(short_tmp, signed_in=False, version="0.11.4") as (fake, service, screen):
            link = await screen.wait("link", where=lambda e: "too old" in (e.get("error") or "") + (e.get("detail") or ""),
                                     timeout=20)
            assert "0.12.0 or later" in link["error"] + link["detail"]
    run(main())
