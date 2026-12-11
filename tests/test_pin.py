import pytest
from evdev import ecodes as e

from nopaws import pin
from nopaws.pin import PinMatcher

KEYS = {str(d): getattr(e, f"KEY_{d}") for d in range(10)}


@pytest.fixture(scope="module")
def stored():
    return pin.hash_pin("4719")


def test_hash_verifies_and_is_salted(stored):
    assert pin.verify("4719", stored)
    assert not pin.verify("4718", stored)
    assert "4719" not in stored
    assert pin.hash_pin("4719") != stored


@pytest.mark.parametrize("bad", ["123", "1234567890123", "12a4", "", "١٢٣٤"])
def test_validate_rejects(bad):
    with pytest.raises(pin.PinError):
        pin.validate(bad)


def test_verify_garbage_hash_is_false():
    assert not pin.verify("4719", "nonsense")
    assert not pin.verify("4719", "scrypt$x$8$1$00$00")


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def make(stored, clock=None):
    hits = []
    m = PinMatcher(stored, lambda: hits.append(1), clock=clock or Clock())
    return m, hits


def type_(m, text, enter=True):
    for ch in text:
        m.key_down(KEYS[ch])
    if enter:
        m.key_down(e.KEY_ENTER)


def test_correct_pin_unlocks(stored):
    m, hits = make(stored)
    type_(m, "4719")
    assert hits == [1]


def test_keypad_and_other_keys(stored):
    m, hits = make(stored)
    for code in (e.KEY_KP4, e.KEY_LEFTSHIFT, e.KEY_KP7, e.KEY_A, e.KEY_KP1, e.KEY_KP9, e.KEY_KPENTER):
        m.key_down(code)
    assert hits == [1]


def test_backspace_and_escape(stored):
    m, hits = make(stored)
    type_(m, "47195", enter=False)
    m.key_down(e.KEY_BACKSPACE)
    m.key_down(e.KEY_ENTER)
    assert hits == [1]
    type_(m, "999", enter=False)
    m.key_down(e.KEY_ESC)
    type_(m, "4719")
    assert hits == [1, 1]


def test_empty_enter_is_not_an_attempt(stored):
    m, _ = make(stored)
    for _ in range(10):
        m.key_down(e.KEY_ENTER)
    assert m.wrong == 0


def test_wrong_five_times_then_growing_delay(stored):
    clock = Clock()
    m, hits = make(stored, clock)
    for _ in range(3):
        type_(m, "0000")
    assert m.wrong == 3  # third wrong starts a 5 s wait
    type_(m, "4719")  # right PIN, but too early: ignored
    assert hits == [] and m.wrong == 3
    clock.now += 5
    type_(m, "1111")  # 4th wrong -> 10 s wait
    clock.now += 9
    type_(m, "2222")  # ignored, still waiting
    assert m.wrong == 4
    clock.now += 1
    type_(m, "3333")  # 5th wrong -> 20 s wait
    assert m.wrong == 5
    clock.now += 20
    type_(m, "4719")
    assert hits == [1]


def test_delay_is_capped(stored):
    clock = Clock()
    m, _ = make(stored, clock)
    for _ in range(12):
        type_(m, "0000")
        clock.now += 1000
    type_(m, "0000")
    clock.now += pin.MAX_DELAY
    m2_hits_before = m.wrong
    type_(m, "0000")
    assert m.wrong == m2_hits_before + 1  # accepted after exactly MAX_DELAY


def test_waiting_flag(stored):
    clock = Clock()
    m, _ = make(stored, clock)
    assert not m.waiting
    for _ in range(3):
        type_(m, "0000")
    assert m.waiting
    clock.now += pin.FIRST_DELAY
    assert not m.waiting
