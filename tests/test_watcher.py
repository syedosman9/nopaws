import os

from evdev import ecodes as e

from nopaws.devices import Device, Kind
from nopaws.watcher import Watcher, is_lock_combo


class Ev:
    def __init__(self, code, value, type_=e.EV_KEY):
        self.type, self.code, self.value = type_, code, value


class FakeKbd:
    __hash__ = None

    def __init__(self, path, held=()):
        self.path, self.name = path, "kbd"
        self._held = list(held)
        self.queue = []
        self.closed = False
        self._r, self._w = os.pipe()

    @property
    def fd(self):
        return self._r

    def active_keys(self):
        return list(self._held)

    def read(self):
        out, self.queue = self.queue, []
        return out

    def read_one(self):
        return self.queue.pop(0) if self.queue else None

    def close(self):
        self.closed = True


CTRL, ALT, SHIFT, L = e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT, e.KEY_L


def test_is_lock_combo():
    assert is_lock_combo(L, {CTRL, ALT, SHIFT})
    assert is_lock_combo(L, {e.KEY_RIGHTCTRL, e.KEY_RIGHTALT, e.KEY_RIGHTSHIFT})
    assert not is_lock_combo(L, {CTRL, ALT})
    assert not is_lock_combo(e.KEY_K, {CTRL, ALT, SHIFT})
    assert not is_lock_combo(L, set())


DEVS = [
    Device("/dev/input/event3", "kbd", Kind.KEYBOARD),
    Device("/dev/input/event5", "pad", Kind.POINTER),
    Device("/dev/input/event8", "media", Kind.EXTRA_KEYS),
]


def make(fakes):
    w = Watcher(discover=lambda: DEVS, open_device=fakes.__getitem__)
    w.refresh()
    return w


def press(dev, *codes):
    for c in codes:
        dev.queue.append(Ev(c, 1))


def release(dev, *codes):
    for c in codes:
        dev.queue.append(Ev(c, 0))


def test_watches_keyboards_only():
    kbd = FakeKbd("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    assert w.fds() == [kbd.fd]


def test_combo_detected_in_order():
    kbd = FakeKbd("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    press(kbd, CTRL, ALT, SHIFT)
    assert w.handle([kbd.fd]) is False
    press(kbd, L)
    assert w.handle([kbd.fd]) is True


def test_combo_not_detected_after_modifier_released():
    kbd = FakeKbd("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    press(kbd, CTRL, ALT, SHIFT)
    release(kbd, ALT)
    press(kbd, L)
    assert w.handle([kbd.fd]) is False


def test_autorepeat_does_not_retrigger():
    kbd = FakeKbd("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    press(kbd, CTRL, ALT, SHIFT, L)
    assert w.handle([kbd.fd]) is True
    kbd.queue.append(Ev(L, 2))  # autorepeat
    assert w.handle([kbd.fd]) is False


def test_modifiers_already_held_when_watching_starts():
    kbd = FakeKbd("/dev/input/event3", held=[CTRL, ALT, SHIFT])
    w = make({"/dev/input/event3": kbd})
    press(kbd, L)
    assert w.handle([kbd.fd]) is True


def test_resync_forgets_keys_and_drains_queue():
    kbd = FakeKbd("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    press(kbd, CTRL, ALT, SHIFT)
    w.handle([kbd.fd])
    kbd.queue.append(Ev(L, 1))  # queued but stale
    w.resync()  # kernel now says nothing held
    assert kbd.queue == []
    press(kbd, L)
    assert w.handle([kbd.fd]) is False


def test_unplugged_keyboard_is_dropped():
    class Gone(FakeKbd):
        def read(self):
            raise OSError(19, "No such device")

    kbd = Gone("/dev/input/event3")
    w = make({"/dev/input/event3": kbd})
    assert w.handle([kbd.fd]) is False
    assert w.fds() == [] and kbd.closed


def test_unopenable_keyboard_is_skipped():
    def opener(node):
        raise PermissionError("no")

    w = Watcher(discover=lambda: DEVS, open_device=opener)
    w.refresh()
    assert w.fds() == []
