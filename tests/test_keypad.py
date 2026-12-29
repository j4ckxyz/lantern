"""The USB pad with three keys and a knob: its settings, and what `lantern keypad` writes into it."""

import pytest

from lantern import config, keypad
from lantern.errors import LanternError


def test_messages_give_each_control_a_key_that_never_types():
    sent = keypad.messages()
    assert len(sent) == 4 * 6 and all(len(m) == 64 for m in sent)
    assert sent[0][:5] == bytes((3, 0xFE, 1, 1, 1)) and sent[3][:3] == bytes((3, 0xAA, 0xAA))
    keys = {m[1]: m[6] for m in sent if m[2] == 0x11 and m[4] == 1}
    # USB's F13 to F18, on the pad's three keys and its knob's three.
    assert keys == {1: 0x68, 2: 0x69, 3: 0x6A, 13: 0x6B, 15: 0x6C, 14: 0x6D}


def test_finding_the_pad(tmp_path):
    for name, product in (("1-1.1", "8890"), ("1-1.2", "1234")):
        dev = tmp_path / name
        dev.mkdir()
        for key, value in (("idVendor", "1189"), ("idProduct", product), ("busnum", "1"), ("devnum", "4")):
            (dev / key).write_text(value + "\n")
    (tmp_path / "usb1").mkdir()
    assert keypad.find(tmp_path) == "/dev/bus/usb/001/004"
    (tmp_path / "1-1.1" / "idProduct").write_text("8842\n")
    assert keypad.find(tmp_path) is None


def test_a_pad_that_will_not_open_says_so(tmp_path):
    with pytest.raises(LanternError, match="can't be opened"):
        keypad.program(str(tmp_path / "gone"))


def test_settings():
    assert config.check_setting("keypad", " A b c  VolumeDown volumeup mute ") == "a b c volumedown volumeup mute"
    assert config.check_setting("keypad", "") == ""
    for bad in ("a b c", "a a b c d e", "a b c d e nonsense", 3):
        with pytest.raises(ValueError, match="keypad takes six keys"):
            config.check_setting("keypad", bad)
    assert config.check_setting("keypad_left", "home") == "home"
    with pytest.raises(ValueError):
        config.check_setting("keypad_left", "allow")
    # Hermes may ask for less movement, but what a key does on an approval is the owner's.
    assert config.hermes_may_not("motion") == ""
    assert all(config.hermes_may_not(k) for k in ("keypad", "keypad_left", "keypad_middle", "keypad_right"))
