"""Keys and buttons for a small display without touch: finding them, reading them, typing with
them, what a press means, and how the screens change with them. No real keyboard or button is
involved: key reports go through a pipe, as the kernel would write them."""

from __future__ import annotations

import asyncio

import pytest

from conftest import until
from lantern.display import canvas, demo, keys, touch
from lantern.display.keys import (BTN_LEFT, BTN_RIGHT, EV_REL, KEY_BACKSPACE, KEY_DOWN, KEY_ENTER, KEY_ESC,
                                  KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_OK, KEY_PAGEUP, KEY_RIGHT, KEY_SPACE, KEY_U,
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
            + keys.key(30, 1) + keys.key(30, 0))  # held Space repeats
    # Space and letters come out as what they type; Keys decides whether they type or do their job
    assert keyboard.feed(data) == [("text", 32), ("select", 0), ("text", 97)]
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
        model.settings["button_approval"] = "hold"  # a press switches, a hold answers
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


def test_with_the_button_alone_a_press_switches_by_default_and_tap_allows_if_chosen():
    model, now, wall = demo.scene("button-approval")
    model.settings.pop("button_approval", None)
    painter = Painter(320, 240, canvas.RGB24)
    painter.paint(model, now, wall)
    assert painter.hint == "Press to switch, hold to answer" and painter.focus == "deny"  # no single tap allows
    for size in [(320, 240), (240, 320)]:
        model, now, wall = demo.scene("button-approval")
        model.settings["button_approval"] = "tap"
        painter = Painter(*size, canvas.RGB24)
        painter.paint(model, now, wall)
        assert painter.hint in ("Tap to allow once, hold to deny", "Tap: allow once. Hold: deny", "Tap: allow. Hold: deny")
        once, deny = painter.buttons["once"], painter.buttons["deny"]
        middle = lambda rect: painter.canvas.pixel(rect[0] + 6, rect[1] + rect[3] // 2)  # noqa: E731
        assert middle(once) == painter.t.accent and middle(deny) == painter.t.bg  # what a tap gives is solid
        assert painter.focus == "deny"  # a keyboard plugged in later still begins on Deny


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
                               ("keyboard", "Type, or hold Space to talk", None),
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


# -- typing -----------------------------------------------------------------------------------------

def test_the_button_setting_takes_keys_that_never_type():
    assert keys.button_code("ok") == KEY_OK and keys.button_code(" F13 ") == 183 and keys.button_code("352") == 352
    assert keys.button_code("") is None and keys.button_code("space") is None and keys.button_code("57") is None
    assert keys.button_code("enter") is None and keys.button_code("99999") is None
    assert [keys.button_label(n) for n in ("", "voice", "ok", "f13", "scrolllock", "pause", "352")] == [
        "the button", "the button", "OK", "F13", "Scroll Lock", "Pause", "the button"]
    assert keys.types(KEY_SPACE) and keys.types(KEY_ENTER) and keys.types(KEY_LEFTSHIFT) and not keys.types(KEY_OK)
    from lantern import config
    assert config.clean_settings({"button": "F13", "button_approval": "hold"}) == {
        "button": "f13", "button_approval": "hold"}
    assert config.clean_settings({"button": "a", "button_approval": "sometimes"}) == {}


def test_the_layout_comes_from_the_system_unless_set(tmp_path):
    system = tmp_path / "keyboard"
    system.write_text('XKBMODEL="pc105"\nXKBLAYOUT="gb"\nXKBVARIANT=""\n')
    assert keys.layout_name("", str(system)) == "gb"
    assert keys.layout_name("us", str(system)) == "us"
    assert keys.layout_name("UK", str(tmp_path / "missing")) == "gb"
    system.write_text("XKBLAYOUT=fr,gb\n")
    assert keys.layout_name("", str(system)) == "us"  # one it does not know: American
    assert keys.layout_name("", str(tmp_path / "missing")) == "us"


def _typed(reader: keys.Reader, data: bytes) -> str:
    return "".join(chr(value) for name, value in reader.feed(data) if name == "text")


def test_british_and_american_keys():
    for layout, two, three, hash_key in (("gb", '"', "£", "#"), ("us", "@", "#", "\\")):
        reader = keys.Reader("keyboard", layout)
        assert reader.character(3) == "2" and reader.character(43) == hash_key
        reader.feed(keys.key(KEY_LEFTSHIFT, 1))
        assert reader.character(3) == two and reader.character(4) == three and reader.character(30) == "A"
        reader.feed(keys.key(KEY_LEFTSHIFT, 0) + keys.key(58, 1) + keys.key(58, 0))  # Caps Lock
        assert reader.character(30) == "A" and reader.character(3) == "2"  # for letters only
    words = 'Is it £5 or "free"? A #1, 50% off'
    assert _typed(keys.Reader("keyboard", "gb"), keys.typing(words, "gb")) == words
    assert _typed(keys.Reader("keyboard", "us"), keys.typing("a@b.com #2", "us")) == "a@b.com #2"


def test_held_keys_repeat_and_ctrl_types_nothing():
    reader = keys.Reader("keyboard")
    assert reader.feed(keys.key(35, 1) + keys.key(35, 2) + keys.key(35, 0)) == [("text", ord("h"))]
    assert reader.feed(keys.key(KEY_BACKSPACE, 1) + keys.key(KEY_BACKSPACE, 2)) == [("backspace", 1), ("backspace", 2)]
    reader.feed(keys.key(KEY_LEFTCTRL, 1))
    assert reader.feed(keys.key(30, 1)) == [] and reader.feed(keys.key(KEY_U, 1)) == [("clear", 1)]
    reader.feed(keys.key(KEY_LEFTCTRL, 0))
    f13 = keys.Reader("keyboard", button=183)  # the button setting's key, on a keyboard
    assert f13.feed(keys.key(183, 1) + keys.key(183, 0)) == [("button", 1), ("button", 0)]


def test_ctrl_o_lists_the_chats_and_ctrl_n_starts_one():
    reader = keys.Reader("keyboard")
    reader.feed(keys.key(KEY_LEFTCTRL, 1))
    assert reader.feed(keys.key(keys.KEY_O, 1) + keys.key(keys.KEY_O, 0)) == [("chats", 1)]
    assert reader.feed(keys.key(keys.KEY_N, 1) + keys.key(keys.KEY_N, 2) + keys.key(keys.KEY_N, 0)) == [("new", 1)]
    reader.feed(keys.key(KEY_LEFTCTRL, 0))
    assert reader.feed(keys.key(keys.KEY_O, 1)) == [("text", ord("o"))]  # without Ctrl it types

    k = keys.Keys()
    assert k.feed([("chats", 1)], 5.0, screen(typing=True)) == [("chats",)]
    assert k.feed([("chats", 1)], 5.0, screen(chats=3)) == [("chats.close",)]  # again: closes it
    assert k.feed([("new", 1)], 5.0, screen(typing=True)) == [("new",)]
    assert k.feed([("chats", 1)], 5.0, screen(mode="rest")) == [("wake",)]
    assert k.feed([("chats", 1)], 5.0, screen(buttons=APPROVAL)) == []  # an approval comes first
    assert k.feed([("chats", 1)], 0.5, screen(armed_at=1.0)) == []


def test_ctrl_l_asks_for_the_longer_answer():
    reader = keys.Reader("keyboard")
    reader.feed(keys.key(KEY_LEFTCTRL, 1))
    assert reader.feed(keys.key(keys.KEY_L, 1) + keys.key(keys.KEY_L, 0)) == [("more", 1)]
    reader.feed(keys.key(KEY_LEFTCTRL, 0))
    assert reader.feed(keys.key(keys.KEY_L, 1)) == [("text", ord("l"))]  # without Ctrl it types

    k = keys.Keys()
    assert k.feed([("more", 1)], 5.0, screen(typing=True)) == [("more",)]
    assert k.feed([("more", 1)], 5.0, screen(chats=3)) == []  # not from the list of chats
    assert k.feed([("more", 1)], 5.0, screen(buttons=APPROVAL)) == []
    assert k.feed([("more", 1)], 5.0, screen(mode="rest")) == [("wake",)]


def test_ctrl_l_asks_for_the_newest_reply_in_full(run):
    from lantern.display.app import Display
    from lantern.display.outputs import Memory

    sent = []

    class Link:
        async def request(self, op, timeout=30, **fields):
            sent.append((op, fields))
            return {}

    async def main():
        display = Display(Memory(320, 240, canvas.RGB24))
        display.link = Link()
        display.model.messages = [{"id": "a1", "role": "assistant", "text": "First."},
                                  {"id": "u2", "role": "user", "text": "And?"},
                                  {"id": "a2", "role": "assistant", "text": "Second."}]
        await display._more()
        assert sent == [("expand", {"message_id": "a2"})]
        display.model.messages = [{"id": "u1", "role": "user", "text": "Hello"}]
        await display._more()
        assert len(sent) == 1 and "no answer here" in display.model.notice[0]
    run(main())


def test_the_list_of_chats_moves_opens_and_closes():
    k = keys.Keys()
    shown = screen(chats=3)
    assert press(k, "next", 1.0, 0.1, shown) == [("chats.move", 1)]
    assert press(k, "back", 2.0, 0.1, shown) == [("chats.move", -1)]
    assert press(k, "select", 3.0, 0.1, shown) == [("chats.open",)]
    assert press(k, "select", 4.0, 1.5, shown) == [("chats.open",)]  # a hold opens too, and records nothing
    assert press(k, "cancel", 5.0, 0.1, shown) == [("chats.close",)]
    assert press(k, "left", 6.0, 0.1, shown) == [("chats.close",)]
    assert press(k, "select", 7.0, 0.1, screen(chats=0)) == []  # nothing listed yet
    # A keyboard's Enter and Esc reach the list as its roles, since the list takes no typing.
    assert k.feed([("enter", 1)], 8.0, shown) == [("chats.open",)]
    k.feed([("enter", 0)], 8.1, shown)
    k.tick(8.2)
    assert k.feed([("esc", 1)], 9.0, shown) == [("chats.close",)]


def test_a_fresh_chat_goes_back_with_left_or_a_tap_of_the_button():
    k = keys.Keys()
    fresh = screen(fresh=True, can_talk=False)
    assert press(k, "left", 1.0, 0.1, fresh) == [("earlier",)]
    assert press(k, "button", 2.0, 0.1, fresh) == [("earlier",)]
    talk = screen(fresh=True)
    assert press(k, "button", 3.0, 0.1, talk) == [("record",), ("drop",), ("earlier",)]
    k.feed([("button", 1)], 4.0, talk)  # held: a voice message, which starts the new chat
    assert k.tick(4.0 + keys.HOLD_S) == [("hold",)]
    k.feed([("button", 0)], 6.0, talk)
    assert k.tick(6.0 + keys.BOUNCE_S) == [("send",)]
    # With a keyboard, Space and Enter on a fresh chat are for typing; only Left goes back.
    assert press(k, "select", 7.0, 0.1, screen(fresh=True, typing=True, can_talk=False)) == []
    assert press(k, "left", 8.0, 0.1, screen(page=1, pages=2)) == [("page", -1)]  # not fresh: a page

    gestures = touch.Gestures(320, 240)
    gestures.down(200, 100, 1.0, screen(fresh=True, can_talk=False))
    assert gestures.up(200, 100, 1.1) == [("earlier",)]


def typed(k: keys.Keys, name: str, value: int = 1, at: float = 5.0, **kw):
    return k.feed([(name, value)], at, screen(**{"typing": True, **kw}))


def test_typing_sending_and_clearing():
    k = keys.Keys()
    assert typed(k, "text", ord("h")) == [("type", "h")]
    assert typed(k, "text", ord(" "), draft="hi") == [("type", " ")]
    assert typed(k, "enter", draft="hello") == [("submit",)]
    assert typed(k, "backspace", draft="hello") == [("erase",)]
    assert typed(k, "backspace", 2, draft="hello") == [("erase",)]  # held, it goes on erasing
    assert typed(k, "esc", draft="hello") == [("clear",)]
    assert typed(k, "esc", turn=True) == [("stop",)]  # nothing typed: Esc stops Hermes
    assert typed(k, "clear", draft="hello") == [("clear",)]
    assert typed(k, "text", ord("x"), at=0.5, armed_at=1.0) == []  # the key that woke the screen
    assert typed(k, "text", ord("x"), typing=False) == []  # an approval on screen takes no words
    assert typed(k, "text", ord("n"), typing=False, page=0, pages=2) == [("page", 1)]


def test_with_nothing_typed_space_and_enter_work_like_the_button():
    k = keys.Keys()
    assert typed(k, "text", ord(" ")) == [("record",)]
    assert k.tick(5.0 + keys.HOLD_S) == [("hold",)]  # held: talking
    assert k.feed([("select", 0)], 7.0, screen(typing=True, voice="listening")) == []
    assert k.tick(7.0 + keys.BOUNCE_S) == [("send",)]
    approval = dict(typing=False, buttons=APPROVAL, focus="deny")
    assert typed(k, "enter", at=9.0, **approval) == [("press", "deny")]  # the choice shown, pressed
    assert k.feed([("select", 0)], 9.1, screen(**approval)) + k.tick(9.2) == [("press", ""), ("answer", "deny", "")]


def test_a_question_takes_a_number_or_typed_words():
    k = keys.Keys()
    assert typed(k, "text", ord("2"), choices=3) == [("pick", 2)]
    assert typed(k, "text", ord("5"), choices=3) == [("type", "5")]  # no fifth answer: it is typed
    assert typed(k, "text", ord("2"), choices=3, draft="table for ") == [("type", "2")]
    assert typed(k, "enter", draft="Rudy's", choices=3) == [("submit",)]


def test_a_key_of_its_own_taps_to_allow_and_holds_to_deny():
    approval = screen(buttons=APPROVAL, focus="deny", tap_allows=True, prompt="p1")
    k = keys.Keys()
    assert press(k, "button", 1.0, 0.1, approval) == [("answer", "once", "p1")]
    out = k.feed([("button", 1)], 3.0, approval)
    out += k.tick(3.0 + keys.HOLD_S)
    assert out == [("choose", "deny")]  # past a tap: Deny fills as it is held
    assert k.tick(3.0 + keys.HOLD_S + keys.CHOOSE_S) == [("choose", ""), ("answer", "deny", "p1")]
    k.feed([("button", 0)], 5.0, approval)
    assert k.tick(5.1) == []
    out = press(k, "button", 6.0, keys.HOLD_S + 0.3, approval)  # let go before it filled: nothing
    assert ("answer", "deny", "p1") not in out and ("answer", "once", "p1") not in out


def test_the_typing_screens_fit_and_say_what_to_do():
    for size in [(320, 240), (240, 320)]:
        for scene, words in [("keyboard", ("hold Space to talk", "Message Hermes")), ("typing", ("Kinder Scout",)),
                             ("keyboard-empty", ("Type below",)), ("question", ("number", "Type an answer"))]:
            painter = Painter(*size, canvas.RGB24)
            model, now, wall = demo.scene(scene)
            painter.paint(model, now, wall)
            seen = painter.hint + " " + " ".join(painter.shown)
            assert any(w in seen for w in words), (size, scene, painter.hint)
            assert not painter.overflow, (size, scene)
    painter = Painter(320, 240, canvas.RGB24)
    model, now, wall = demo.scene("keyboard-approval")
    model.settings.update(button="f13")
    painter.paint(model, now, wall)
    assert painter.hint == "← → to choose, Enter to answer"  # the default: no single tap allows
    model.settings.update(button_approval="tap")
    painter.paint(model, now, wall)
    assert painter.hint == "← → and Enter, or tap F13 to allow"


# -- typing on the display, with the service ----------------------------------------------------------

def _shown(display) -> str:
    return " ".join(display.painter.shown)


def test_typing_on_the_display_talks_to_hermes(run, short_tmp, desk_ctx, monkeypatch):
    from test_voice import pressed

    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch, keymap="gb") as (fake, service, screen_, display, board):
            await until(lambda: display.model.keyboard and display.painter.composing(display.model), what="the box")
            board.press(keys.typing('Is it £5 or "free"?', "gb"))
            await until(lambda: display.painter.hint == 'Is it £5 or "free"?', what="the words as they are typed")
            board.press(keys.key(KEY_BACKSPACE, 1) + keys.key(KEY_BACKSPACE, 0) + keys.typing("!\n", "gb"))
            await until(lambda: any(e["message"]["role"] == "user" and e["message"]["text"] == 'Is it £5 or "free"!'
                                    for e in screen_.of("message")), what="what was typed, sent")
            assert display.model.draft == ""

            start = len(screen_.events)
            board.press(keys.typing("/help\n"))  # a slash runs one of Hermes's commands
            await until(lambda: any(e.get("type") == "message" and "/help" in str(e["message"].get("command", ""))
                                    for e in screen_.events[start:]), what="the command's output")
    run(main())


def test_the_keyboard_answers_an_approval_and_a_question(run, short_tmp, desk_ctx, monkeypatch):
    from lantern.display import painter as painter_mod
    from test_voice import FakeRecorder, pressed

    # Buttons answer nothing for a moment after they appear. Longer here than on the desk, so
    # "too soon" still is on a busy test machine.
    arm_s = painter_mod.ARM_S
    monkeypatch.setattr(painter_mod, "ARM_S", 1.5)

    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen_, display, board):
            start = len(screen_.events)
            await screen_.op("send", text="please approve this")
            await until(lambda: "deny" in display.painter.buttons, what="the buttons")
            assert display.painter.focus == "deny"
            board.press(keys.key(KEY_RIGHT, 1) + keys.key(KEY_RIGHT, 0) + keys.key(KEY_ENTER, 1))  # too soon
            await asyncio.sleep(0.05)
            board.press(keys.key(KEY_ENTER, 0))
            await asyncio.sleep(0.5)
            assert display.model.prompt is not None
            await asyncio.sleep(1.1)
            monkeypatch.setattr(painter_mod, "ARM_S", arm_s)
            board.press(keys.key(KEY_RIGHT, 1) + keys.key(KEY_RIGHT, 0))
            await until(lambda: display.painter.focus == "once", what="Allow once chosen")
            board.press(keys.key(KEY_ENTER, 1) + keys.key(KEY_ENTER, 0))
            await screen_.wait("turn.end", after=start)
            assert screen_.last("message")["message"]["text"] == "You chose **once**."

            start = len(screen_.events)
            await screen_.op("send", text="ask me something")
            await until(lambda: "Tea or coffee?" in _shown(display), what="the question")
            await asyncio.sleep(0.5)
            board.press(keys.typing("2"))  # Coffee
            await until(lambda: "Anything to go with it?" in _shown(display), what="the second question")
            await asyncio.sleep(0.5)
            board.press(keys.typing("A biscuit\n"))
            await screen_.wait("turn.end", after=start)
            assert screen_.last("message")["message"]["text"] == 'Noted: {"q1": "Coffee", "q2": "A biscuit"}'
            assert not FakeRecorder.started  # nothing here opened the microphone
    run(main())


def test_a_key_of_its_own_on_a_keyboard_allows_with_a_tap(run, short_tmp, desk_ctx, monkeypatch):
    from test_voice import pressed

    async def main():
        async with pressed(short_tmp, desk_ctx, monkeypatch) as (fake, service, screen_, display, board):
            await screen_.op("settings.set", changes={"button": "f13", "button_approval": "tap"})
            await until(lambda: display.button == 183 and display.model.settings.get("button_approval") == "tap",
                        what="the button settings")
            start = len(screen_.events)
            await screen_.op("send", text="please approve this")
            await until(lambda: "deny" in display.painter.buttons, what="the buttons")
            await asyncio.sleep(0.4)
            await board.hold(183, 0.1)
            await screen_.wait("turn.end", after=start)
            assert screen_.last("message")["message"]["text"] == "You chose **once**."
    run(main())


def test_an_unplugged_keyboard_lets_go(run):
    import os

    from lantern.display.app import Display
    from lantern.display.outputs import Memory

    async def main():
        display = Display(Memory(320, 240, canvas.RGB565))
        read, write = os.pipe()
        os.set_blocking(read, False)
        display.attach_keys(read, "keyboard", "/test/keys", "Test keyboard")
        assert display.model.keyboard
        os.close(write)
        await until(lambda: not display.model.keyboard, what="the keyboard to go")
    run(main())
