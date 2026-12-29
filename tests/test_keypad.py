"""The USB pad with three keys and a knob: its settings, and what `lantern keypad` writes into it."""

import pytest

from lantern import config, keypad
from lantern.cli import main
from lantern.errors import LanternError


def test_messages_give_each_control_a_key_that_never_types():
    sent = keypad.messages()
    assert len(sent) == 4 * 6 and all(len(m) == 64 for m in sent)
    assert sent[0][:5] == bytes((3, 0xFE, 1, 1, 1)) and sent[3][:3] == bytes((3, 0xAA, 0xAA))
    keys = {m[1]: m[6] for m in sent if m[2] == 0x11 and m[4] == 1}
    # USB's F13 to F18, on the pad's three keys and its knob's three.
    assert keys == {1: 0x68, 2: 0x69, 3: 0x6A, 13: 0x6B, 15: 0x6C, 14: 0x6D}


def test_the_lights_messages():
    for name, mode in (("off", 0), ("press", 1), ("rainbow", 2)):
        sent = keypad.light_messages(name)
        assert all(len(m) == 64 for m in sent)
        assert [m.rstrip(b"\0") for m in sent] == [
            bytes((3, 0xA1, 1)), bytes((3, 0xB0, 0x18, mode)).rstrip(b"\0"), bytes((3, 0xAA, 0xA1))]


def test_the_command_can_change_only_the_lights(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(keypad, "find", lambda: "/dev/pad")
    monkeypatch.setattr(keypad, "program", lambda path, what: sent.append(what))
    assert main(["keypad", "--lights", "rainbow"]) == 0
    assert main(["keypad"]) == 0
    assert sent == [keypad.light_messages("rainbow"), keypad.messages() + keypad.light_messages("press")]
    assert "light up when they are pressed" in capsys.readouterr().out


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
        keypad.program(str(tmp_path / "gone"), keypad.messages())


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
