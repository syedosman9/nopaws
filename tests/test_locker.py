import os
import threading
import time

from nopaws import locker as locker_mod
from nopaws.devices import Device, Kind
from nopaws.locker import EvdevLocker, wait_keys_up


class FakeDev:
    """Stands in for evdev.InputDevice, backed by a pipe so select() works."""

    def __init__(self, path, name="fake", held=()):
        self.path, self.name = path, name
        self.held = list(held)
        self.grabbed = False
        self.closed = False
        self.events = []
        self._r, self._w = os.pipe()
        os.set_blocking(self._r, False)

    @property
    def fd(self):
        return self._r

    def active_keys(self):
        return list(self.held)

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def close(self):
        self.closed = True

    def push(self, event):
        self.events.append(event)
        os.write(self._w, b"e")

    def read(self):
        os.read(self._r, 64)
        out, self.events = self.events, []
        return out


DEVICES = [
    Device("/dev/input/event0", "Lid", Kind.SWITCH),
    Device("/dev/input/event1", "Power", Kind.POWER),
    Device("/dev/input/event3", "kbd", Kind.KEYBOARD),
    Device("/dev/input/event5", "pad", Kind.POINTER),
]


def make(fakes, **kw):
    return EvdevLocker(discover=lambda: DEVICES, open_device=fakes.__getitem__, **kw)


def test_grabs_only_target_devices_and_releases():
    fakes = {d.node: FakeDev(d.node, d.name) for d in DEVICES}
    lk = make(fakes)
    lk.grab()
    assert {n for n, f in fakes.items() if f.grabbed} == {"/dev/input/event3", "/dev/input/event5"}
    lk.release()
    assert not any(f.grabbed for f in fakes.values())
    assert fakes["/dev/input/event3"].closed


def test_waits_for_held_key_before_grabbing():
    kbd = FakeDev("/dev/input/event3", held=[28])  # Enter still down
    fakes = {"/dev/input/event3": kbd, "/dev/input/event5": FakeDev("/dev/input/event5")}
    threading.Timer(0.2, kbd.held.clear).start()
    start = time.monotonic()
    make(fakes).grab()
    assert kbd.grabbed
    assert time.monotonic() - start >= 0.18


def test_device_with_key_held_waits_until_released(monkeypatch):
    monkeypatch.setattr(locker_mod, "KEYS_UP_WAIT_BEFORE_GRAB", 0.05)
    kbd = FakeDev("/dev/input/event3", held=[30])
    pad = FakeDev("/dev/input/event5")
    lk = make({"/dev/input/event3": kbd, "/dev/input/event5": pad})
    lk.grab()
    assert pad.grabbed and not kbd.grabbed  # never grab under a held key
    time.sleep(0.1)
    assert not kbd.grabbed
    kbd.held.clear()
    time.sleep(0.1)
    assert kbd.grabbed
    lk.release()
    assert not kbd.grabbed and not pad.grabbed


def test_release_closes_still_pending_device(monkeypatch):
    monkeypatch.setattr(locker_mod, "KEYS_UP_WAIT_BEFORE_GRAB", 0.05)
    monkeypatch.setattr(locker_mod, "KEYS_UP_WAIT_BEFORE_RELEASE", 0.05)
    kbd = FakeDev("/dev/input/event3", held=[30])
    lk = make({"/dev/input/event3": kbd, "/dev/input/event5": FakeDev("/dev/input/event5")})
    lk.grab()
    lk.release()
    assert kbd.closed and not kbd.grabbed


def test_unopenable_or_busy_device_is_skipped():
    class Busy(FakeDev):
        def grab(self):
            raise OSError(16, "busy")

    def opener(node):
        if node.endswith("event5"):
            raise PermissionError("no")
        return Busy(node)

    lk = EvdevLocker(discover=lambda: DEVICES, open_device=opener)
    lk.grab()
    assert lk.grabbed_count == 0
    lk.release()


def test_swallowed_events_go_to_callback():
    seen = []
    fakes = {d.node: FakeDev(d.node) for d in DEVICES}
    lk = make(fakes, on_event=lambda dev, ev: seen.append(ev))
    lk.grab()
    fakes["/dev/input/event3"].push("key")
    time.sleep(0.1)
    lk.release()
    assert seen == ["key"]


def test_wait_keys_up_timeout():
    assert wait_keys_up([FakeDev("x", held=[1])], 0.05) is False
    assert wait_keys_up([FakeDev("x")], 0.05) is True
