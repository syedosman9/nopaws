import pytest
from evdev import ecodes as e

from nopaws.devices import Device, Kind, classify, format_table, parse_key_bitmask

LETTERS = frozenset({e.KEY_A, e.KEY_B, e.KEY_ENTER})


@pytest.mark.parametrize(
    "name, tags, keys, kind",
    [
        ("AT Translated Set 2 keyboard", ["KEY", "KEYBOARD"], LETTERS | {e.KEY_POWER}, Kind.KEYBOARD),
        ("USB Mouse", ["MOUSE"], frozenset({e.BTN_LEFT}), Kind.POINTER),
        ("Touchpad", ["TOUCHPAD"], frozenset(), Kind.POINTER),
        ("Touchscreen", ["TOUCHSCREEN"], frozenset(), Kind.POINTER),
        ("Stick", ["MOUSE", "POINTINGSTICK"], frozenset(), Kind.POINTER),
        ("Power Button", ["KEY"], frozenset({e.KEY_POWER, e.KEY_WAKEUP}), Kind.POWER),
        ("System Control", ["KEY"], frozenset({e.KEY_POWER, e.KEY_SLEEP, e.KEY_WAKEUP}), Kind.POWER),
        ("Consumer Control", ["KEY"], frozenset({e.KEY_PLAYPAUSE, e.KEY_VOLUMEUP, e.KEY_POWER}), Kind.EXTRA_KEYS),
        ("Asus WMI hotkeys", ["KEY"], frozenset({e.KEY_BRIGHTNESSUP}), Kind.EXTRA_KEYS),
        ("Lid Switch", ["SWITCH"], frozenset(), Kind.SWITCH),
        ("Headphone", ["SWITCH"], frozenset(), Kind.SWITCH),
        ("Gamepad", ["JOYSTICK"], frozenset(), Kind.OTHER),
        ("nopaws virtual keyboard", ["KEY", "KEYBOARD"], LETTERS, Kind.OTHER),
    ],
)
def test_classify(name, tags, keys, kind):
    props = {"ID_INPUT": "1", **{f"ID_INPUT_{t}": "1" for t in tags}}
    assert classify(name, props, keys) is kind


def test_never_grabs_switches_or_power_buttons():
    assert not Device("/dev/input/event0", "Lid", Kind.SWITCH).grab
    assert not Device("/dev/input/event1", "Power", Kind.POWER).grab
    assert Device("/dev/input/event3", "kbd", Kind.KEYBOARD).grab


def test_parse_key_bitmask():
    # real "Power Button" value: KEY_POWER (116) and KEY_WAKEUP (143)
    assert parse_key_bitmask("10000000000000 0", word_bits=64) == {116}
    assert parse_key_bitmask("8000 10000000000000 0", word_bits=64) == {116, 143}
    assert parse_key_bitmask("0") == frozenset()


def test_format_table():
    out = format_table([Device("/dev/input/event0", "Lid Switch", Kind.SWITCH)])
    assert out.splitlines()[1].split() == ["/dev/input/event0", "switch", "-", "Lid", "Switch"]
