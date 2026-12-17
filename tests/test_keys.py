"""Keys and buttons for a small display without touch: finding them, reading them, what a press
means, and how the screens change with them. No real keyboard or button is involved."""

from __future__ import annotations

import pytest

from lantern.display import canvas, demo, keys, touch
from lantern.display.keys import (BTN_LEFT, BTN_RIGHT, EV_REL, KEY_DOWN, KEY_ENTER, KEY_ESC, KEY_PAGEUP, KEY_SPACE,
                                  KEY_VOICECOMMAND, REL_WHEEL)
from lantern.display.painter import BUTTON_MIN_HEIGHT, Painter
from lantern.display.touch import event


# -- finding them ---------------------------------------------------------------------------------

def _words(bits: int, count: int) -> str:
    return " ".join(f"{(bits >> (64 * i)) & (2 ** 64 - 1):x}" for i in reversed(range(count)))


def test_keyboards_mice_and_buttons_are_found_and_the_rest_left_alone(tmp_path):
    def device(n: int, name: str, key_bits: int, rel_bits: int = 0, bus: int = 3) -> None:
        base = tmp_path / f"event{n}" / "device"
        (base / "capabilities").mkdir(parents=True)
        (base / "id").mkdir()
        (base / "name").write_text(name + "\n")
        (base / "capabilities" / "key").write_text(_words(key_bits, 12) + "\n")
        (base / "capabilities" / "rel").write_text(f"{rel_bits:x}\n")
        (base / "id" / "bustype").write_text(f"{bus:04x}\n")

    full = sum(1 << code for code in range(1, 120))  # a keyboard: Space and a hundred more
    device(0, "Power Button", (1 << 116) | (1 << 142), bus=0x19)
    device(1, "USB Keyboard", full)
    device(2, "USB Keyboard Consumer Control", sum(1 << c for c in range(0x160, 0x260)))
    device(3, "2.4G Wireless Mouse", sum(1 << c for c in range(0x110, 0x118)), rel_bits=0b100000011)
    device(4, "button@1a", 1 << KEY_VOICECOMMAND, bus=0x19)
    device(5, "vc4-hdmi-0", full, bus=keys.BUS_CEC)  # a television's remote, always there on a Pi
    device(6, "ADS7846 Touchscreen", 1 << touch.BTN_TOUCH, bus=0x1C)
    device(7, "Presenter", (1 << KEY_PAGEUP) | (1 << 109) | (1 << 63) | (1 << KEY_ESC) | (1 << 48))
    found = {d["name"]: d["kind"] for d in keys.find(str(tmp_path))}
    assert found == {"USB Keyboard": "keyboard", "USB Keyboard Consumer Control": "extra",
                     "2.4G Wireless Mouse": "mouse", "button@1a": "button", "Presenter": "button"}
    assert keys.find(str(tmp_path))[0]["path"] == "/dev/input/event1"


def test_what_the_hints_name_follows_what_is_plugged_in():
    assert keys.controls([]) == "" and keys.controls(["extra"]) == ""
    assert keys.controls(["keyboard", "extra"]) == "keyboard"
    assert keys.controls(["keyboard", "button"]) == "button"  # the button on the header is the desk's own
    assert keys.controls(["mouse"]) == "button" and keys.controls(["mouse", "keyboard"]) == "keyboard"


def test_reports_become_roles_and_the_rest_is_dropped():
    keyboard = keys.Reader("keyboard")
    data = (keys.key(KEY_SPACE, 1) + keys.key(KEY_SPACE, 2) + keys.key(KEY_SPACE, 2) + keys.key(KEY_SPACE, 0)
            + keys.key(30, 1) + keys.key(30, 0))  # held Space repeats; "a" means nothing here
    assert keyboard.feed(data) == [("select", 1), ("select", 0)]
    split = keys.key(KEY_DOWN, 1)
    assert keyboard.feed(split[:10]) == [] and keyboard.feed(split[10:]) == [("next", 1)]
    mouse = keys.Reader("mouse")
    assert mouse.feed(keys.key(BTN_LEFT, 1) + keys.key(BTN_RIGHT, 1)) == [("button", 1)]
    assert mouse.feed(event(EV_REL, REL_WHEEL, -1) + event(EV_REL, REL_WHEEL, 2)) == [
        ("next", 1), ("back", 1), ("back", 1)]
    remote = keys.Reader("button")  # a presenter: its page keys turn pages, any other is the button
    assert remote.feed(keys.key(KEY_PAGEUP, 1) + keys.key(48, 1) + keys.key(KEY_ENTER, 1)) == [
        ("back", 1), ("button", 1), ("button", 1)]


# -- what a press means ---------------------------------------------------------------------------

def screen(**kw) -> touch.Screen:
    base = dict(mode="chat", buttons={}, armed_at=0.0, buttons_armed_at=0.0, voice="", can_talk=True,
                focus="deny", page=0, pages=1)
    base.update(kw)
    return touch.Screen(**base)


APPROVAL = {"once": (164, 150, 148, 34), "deny": (8, 150, 148, 34)}


def press(k: keys.Keys, role: str, at: float, held: float, shown: touch.Screen):
    """Press and let go, as the display's loop would see it: the release counts once it has
    stayed released a moment (a button's contacts bounce)."""
    out = k.feed([(role, 1)], at, shown)
    out += k.tick(at + held - 0.001)
    out += k.feed([(role, 0)], at + held, shown)
    out += k.tick(at + held + keys.BOUNCE_S)
    return out


def test_a_press_of_the_button_turns_the_page_and_goes_round_to_the_first():
    k = keys.Keys()
    assert press(k, "button", 1.0, 0.1, screen(page=0, pages=3)) == [("record",), ("drop",), ("page", 1)]
    assert press(k, "button", 2.0, 0.1, screen(page=2, pages=3)) == [("record",), ("drop",), ("page", -2)]
    assert press(k, "button", 3.0, 0.1, screen(can_talk=False)) == []  # one page, no microphone: nothing


def test_holding_the_button_records_and_letting_go_sends():
    k = keys.Keys()
    assert k.feed([("button", 1)], 1.0, screen()) == [("record",)]
    assert k.deadline() == pytest.approx(1.0 + keys.HOLD_S)
    assert k.tick(1.0 + keys.HOLD_S) == [("hold",)]
    assert k.feed([("button", 0)], 3.0, screen(voice="listening")) == []
    assert k.tick(3.0 + keys.BOUNCE_S) == [("send",)]
    assert not k.held


def test_a_bouncing_button_is_one_press():
    k = keys.Keys()
    k.feed([("button", 1)], 1.0, screen())
    k.tick(1.0 + keys.HOLD_S)
    assert k.feed([("button", 0), ("button", 1)], 1.5, screen(voice="listening")) == []  # 5 ms apart: a bounce
    assert k.tick(1.6) == [] and k.held  # still recording
    assert k.feed([("button", 0)], 3.0, screen(voice="listening")) == [] and k.tick(3.0 + keys.BOUNCE_S) == [("send",)]


def test_space_records_like_the_button_and_esc_cancels():
    k = keys.Keys()
    k.feed([("select", 1)], 1.0, screen())
    assert k.tick(1.5) == [("hold",)]
    assert k.feed([("cancel", 1)], 2.0, screen(voice="listening")) == [("cancel",)]
    assert k.feed([("select", 0)], 2.5, screen()) == [] and k.tick(2.6) == []  # nothing left to send
    assert k.feed([("next", 1)], 3.0, screen(page=0, pages=2)) == [("page", 1)]
    assert k.feed([("back", 1)], 3.1, screen(page=1, pages=2)) == [("page", -1)]


def test_a_press_while_transcribing_cancels():
    k = keys.Keys()
    assert press(k, "button", 1.0, 0.1, screen(voice="transcribing")) == [("cancel",)]
    assert k.feed([("cancel", 1)], 2.0, screen(voice="transcribing")) == [("cancel",)]


def test_the_press_that_wakes_the_screen_does_nothing_else():
    k = keys.Keys()
    assert press(k, "button", 1.0, 0.1, screen(mode="off")) == [("wake",)]
    assert press(k, "button", 1.2, 0.5, screen(armed_at=1.4)) == []  # too soon after waking: not even a hold
    assert k.feed([("next", 1)], 5.0, screen(mode="rest", pages=3)) == [("wake",)]


def test_the_one_button_on_an_approval_switches_with_a_press_and_answers_with_a_hold():
    k = keys.Keys()
    shown = screen(buttons=APPROVAL, focus="deny", prompt="p1")
    assert press(k, "button", 1.0, 0.1, shown) == [("choose", "deny"), ("choose", ""), ("focus", "once")]
    shown = shown._replace(focus="once")
    assert press(k, "button", 2.0, 0.7, shown) == [("choose", "once"), ("choose", "")]  # let go too soon
    assert k.feed([("button", 1)], 3.0, shown) == [("choose", "once")]
    assert k.deadline() == pytest.approx(3.0 + keys.CHOOSE_S)
    assert k.tick(3.0 + keys.CHOOSE_S) == [("choose", ""), ("answer", "once", "p1")]
    assert k.feed([("button", 0)], 4.5, shown) == [] and k.tick(4.6) == []  # answered once only


def test_an_approval_ignores_a_press_that_began_as_it_appeared():
    k = keys.Keys()
    shown = screen(buttons=APPROVAL, buttons_armed_at=1.3)
    assert k.feed([("button", 1)], 1.2, shown) == []
    assert k.tick(1.2 + keys.CHOOSE_S) == []  # held right through: still nothing
    assert k.feed([("button", 0)], 2.5, shown) == [] and k.tick(2.6) == []
    assert press(k, "select", 3.0, 0.1, shown) == [("press", "deny"), ("press", ""), ("answer", "deny", "")]


def test_a_keyboard_chooses_with_the_arrows_and_answers_with_enter():
    k = keys.Keys()
    shown = screen(buttons=APPROVAL, focus="deny", page=0, pages=2)
    assert k.feed([("right", 1)], 1.0, shown) == [("focus", "once")]
    assert k.feed([("left", 1)], 1.1, shown) == []  # already there
    assert k.feed([("switch", 1)], 1.2, shown) == [("focus", "once")]
    assert k.feed([("next", 1)], 1.3, shown) == [("page", 1)]  # Down: the question's next page
    assert press(k, "select", 2.0, 0.2, shown._replace(focus="once")) == [
        ("press", "once"), ("press", ""), ("answer", "once", "")]
    assert not k.held


# -- the screens ----------------------------------------------------------------------------------

def test_approval_buttons_with_keys_are_slimmer_and_show_the_choice():
    for size in [(320, 240), (240, 320)]:
        model, now, wall = demo.scene("button-approval")
        painter = Painter(*size, canvas.RGB24)
        painter.paint(model, now, wall)
        once, deny = painter.buttons["once"], painter.buttons["deny"]
        assert once[3] < BUTTON_MIN_HEIGHT and once[0] > deny[0]
        assert once[1] + once[3] <= size[1] - painter.lay.dock  # above the dock, which says what to do
        assert painter.hint in ("Press to switch, hold to answer", "Press: switch. Hold: answer")
        assert painter.focus == "deny"
        middle = lambda rect: painter.canvas.pixel(rect[0] + 6, rect[1] + rect[3] // 2)  # noqa: E731
        assert middle(deny) == painter.t.text and middle(once) == painter.t.bg  # Deny is the choice shown
        painter.focus = "once"
        painter.paint(model, now, wall)
        assert middle(once) == painter.t.accent and middle(deny) == painter.t.bg
    painter = Painter(320, 240, canvas.RGB24)
    model, now, wall = demo.scene("keyboard-approval")
    painter.paint(model, now, wall)
    assert painter.hint == "← → to choose, Enter to answer"


def test_a_new_question_begins_on_deny():
    model, now, wall = demo.scene("button-approval")
    painter = Painter(320, 240, canvas.RGB24)
    painter.paint(model, now, wall)
    painter.focus = "once"
    model.prompt = dict(model.prompt, id="p2")
    painter.paint(model, now, wall)
    assert painter.focus == "deny"


def test_holding_the_button_on_a_choice_fills_it():
    painter = Painter(320, 240, canvas.RGB24)
    model, now, wall = demo.scene("button-approval")
    painter.paint(model, now - 1, wall)
    painter.focus, painter.choosing = "once", ("once", now - 0.5)
    wait = painter.paint(model, now, wall)
    x, y, w, h = painter.buttons["once"]
    row = [painter.canvas.pixel(x + n, y + h - 4) for n in range(w)]
    filled = sum(1 for colour in row if colour == painter.t.accent)
    assert 0.35 * w < filled < 0.65 * w and wait < 0.1  # half way, and drawn again soon


def test_with_nothing_to_press_a_question_goes_round_by_itself():
    model, now, wall = demo.scene("approval-long")
    model.touch = False  # nothing to press at all
    painter = Painter(320, 240, canvas.RGB24)
    painter.paint(model, now, wall)
    assert not painter.buttons and painter.hint == "Answer this on another device"
    pages = painter.page[1]
    assert pages > 1
    seen = []
    t = now
    for _ in range(pages * 3):
        t += painter.paint(model, t, wall) + 0.01
        seen.append(painter.page[0])
    assert set(seen) == set(range(pages)) and seen.count(0) >= 2  # every page, and round again
    model.touch = True  # with touch, they wait for a tap
    painter = Painter(320, 240, canvas.RGB24)
    painter.paint(model, now, wall)
    painter.paint(model, now + 120, wall)
    assert painter.page[0] == 0


def test_the_hints_name_the_key_to_hold():
    painter = Painter(320, 240, canvas.RGB24)
    for scene, hint, words in [("button", "Hold the button to talk", None),
                               ("keyboard", "Hold Space to talk", None),
                               ("button-empty", "Hold the button to talk", "Hold the button and speak."),
                               ("keyboard-listening", "Let go to send. Esc to cancel", None),
                               ("watch", "", None),
                               ("watch-empty", "", "Plug in a keyboard or a")]:
        model, now, wall = demo.scene(scene)
        painter.paint(model, now, wall)
        assert painter.hint == hint, scene
        if words:
            assert any(line.startswith(words) for line in painter.shown), (scene, painter.shown)
    narrow = Painter(240, 320, canvas.RGB24)
    model, now, wall = demo.scene("long")
    model.touch, model.keys = False, "button"
    narrow.paint(model, now, wall)
    assert narrow.page[1] > 1 and narrow.hint == "Hold to talk"  # beside the page dots there is no room to say which
    model, now, wall = demo.scene("keyboard")
    model.voice = {"id": "v1", "state": "transcribing", "since": now, "level": 0.0}
    painter.paint(model, now, wall)
    assert painter.hint == "Esc to cancel"


def test_a_hold_never_answers_a_question_that_appeared_under_it(run):
    import asyncio

    from lantern.display.app import Display
    from lantern.display.outputs import Memory

    sent = []

    class Link:
        async def send(self, op, **fields):
            sent.append((op, fields))

    async def main():
        display = Display(Memory(320, 240, canvas.RGB24))
        display.link = Link()
        model, now, wall = demo.scene("button-approval")
        display.model = model
        display.painter.paint(model, now, wall)
        display.act([("answer", "once", "p0")], now)  # began on an earlier question
        display.act([("answer", "deny", "p1")], now)
        await asyncio.sleep(0)
        assert sent == [("answer", {"id": "p1", "choice": "deny"})]
    run(main())
