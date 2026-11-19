"""Finding Hermes from what was typed, and commands that never answer."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from lantern import dashboard, service
from lantern.address import candidates


def _fake_probes(monkeypatch, answers, delay=0.3):
    """Every probe takes ``delay`` seconds; ``answers`` maps a URL to what answers there."""
    seen, active, peak = [], [0], [0]
    lock = threading.Lock()

    def probe(url):
        with lock:
            seen.append(url)
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(delay)
        with lock:
            active[0] -= 1
        return answers.get(url)

    monkeypatch.setattr(service, "_probe", probe)
    return seen, peak


def test_every_likely_address_is_tried_at_once(run, monkeypatch):
    seen, peak = _fake_probes(monkeypatch, {"http://hermes.example.com:9119": {"version": "0.22.5"}}, delay=0.5)
    start = time.monotonic()
    found = run(service.check_address("hermes.example.com"))
    took = time.monotonic() - start
    assert found["url"] == "http://hermes.example.com:9119" and found["version"] == "0.22.5"
    assert sorted(seen) == sorted(candidates("hermes.example.com"))
    assert peak[0] == 3 and took < 1.2  # together, not one after another (3 x 0.5 s)
    assert found["insecure"] is True  # plain http to somewhere on the internet


def test_the_likeliest_answer_wins_when_several_answer(run, monkeypatch):
    _fake_probes(monkeypatch, {"https://hermes.example.com": {"version": "0.22.5"},
                               "http://hermes.example.com": {"version": "0.22.5"}})
    found = run(service.check_address("hermes.example.com"))
    assert found["url"] == "https://hermes.example.com" and found["insecure"] is False


def test_a_proxy_on_port_80_is_found_and_kept_without_a_port(run, monkeypatch):
    _fake_probes(monkeypatch, {"http://hermes.lan": {"version": ""}})
    found = run(service.check_address("http://hermes.lan"))
    assert found["url"] == "http://hermes.lan" and found["tried"] == ["http://hermes.lan:9119", "http://hermes.lan"]


def test_nothing_answering_keeps_the_likeliest_and_says_so(run, monkeypatch):
    _fake_probes(monkeypatch, {})
    found = run(service.check_address("192.168.1.20"))
    assert found["url"] is None and found["tried"][0] == "http://192.168.1.20:9119"


def test_a_typing_mistake_that_cannot_be_repaired_is_an_error(run, monkeypatch):
    _fake_probes(monkeypatch, {})
    with pytest.raises(service.LanternError, match="Leave the username"):
        run(service.check_address("ada:pw@hermes.example.com"))


def test_the_command_limit_is_45_seconds():
    assert dashboard.COMMAND_TIMEOUT_S == 45


def test_a_command_hermes_never_answers_gives_up_and_the_desk_carries_on(run, short_tmp, desk_ctx, monkeypatch):
    monkeypatch.setattr(dashboard, "COMMAND_TIMEOUT_S", 0.5)

    async def main():
        async with desk_ctx(short_tmp, hang_commands=True) as (fake, svc, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            started = time.monotonic()
            result = await screen.op("command", text="/usage")
            assert time.monotonic() - started < 5
            assert not result["ok"] and "did not finish /usage in time" in result["error"]
            assert "try again in a minute" in result["error"]
            # The connection and the chat are fine afterwards, and commands stay offered.
            start = len(screen.events)
            assert (await screen.op("send", text="still there?"))["ok"]
            assert (await screen.wait("turn.end", after=start))["outcome"] == "success"
            assert svc.features()["commands"] is True
            assert svc.state == "ready"
    run(main())


def test_a_corrected_address_is_tried_at_once(run, short_tmp, desk_ctx):
    """A connection attempt to a wrong address is abandoned when the address is corrected, rather
    than waited out (it can hang for many seconds) and then backed off from."""
    async def main():
        async with desk_ctx(short_tmp, signed_in=True) as (fake, svc, screen):
            await screen.wait("link", where=lambda e: e["state"] == "ready")
            # An address that never answers (a black-hole range): the attempt hangs.
            await svc.configure("http://10.255.255.1:9119")
            await screen.wait("link", where=lambda e: e["state"] == "connecting", after=len(screen.events) - 5)
            await asyncio.sleep(1)
            start = len(screen.events)
            began = time.monotonic()
            await svc.configure(fake.base)
            await screen.wait("link", where=lambda e: e["state"] in ("ready", "signin"), after=start, timeout=15)
            assert time.monotonic() - began < 8
    run(main())
