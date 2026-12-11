import os
import threading
import time

from nopaws import locker as locker_mod
from nopaws.devices import Device, Kind
from nopaws.locker import EvdevLocker, wait_keys_up


class FakeDev:
    """Stands in for evdev.InputDevice, backed by a pipe so select() works."""

    __hash__ = None  # like evdev.InputDevice: can't be a dict key or set member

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


class LedDev(FakeDev):
    def __init__(self, path, lit=False):
        super().__init__(path)
        self.lit = lit
        self.writes = []

    def capabilities(self):
        return {0x11: [0x01]}

    def leds(self):
        return [0x01] if self.lit else []

    def set_led(self, led, value):
        self.writes.append(value)
        self.lit = bool(value)

    def active_keys(self):
        return []


def test_caps_led_blinks_then_is_restored(monkeypatch):
    monkeypatch.setattr(locker_mod, "LED_TICK", 0.1)
    kbd = LedDev("/dev/input/event3", lit=True)  # Caps Lock was on
    pad = FakeDev("/dev/input/event5")
    lk = make({"/dev/input/event3": kbd, "/dev/input/event5": pad}, led_mode=lambda: "blink")
    lk.grab()
    time.sleep(0.5)
    lk.release()
    assert 0 in kbd.writes and 1 in kbd.writes  # it blinked
    assert kbd.lit is True  # back to how it was


def test_caps_led_solid_mode(monkeypatch):
    monkeypatch.setattr(locker_mod, "LED_TICK", 0.1)
    kbd = LedDev("/dev/input/event3")
    lk = make({"/dev/input/event3": kbd, "/dev/input/event5": FakeDev("/dev/input/event5")},
              led_mode=lambda: "solid")
    lk.grab()
    time.sleep(0.4)
    lk.release()
    assert kbd.writes[:-1] == [1]  # on once, steady; last write restores
    assert kbd.lit is False


def test_rescan_grabs_newly_plugged_device():
    devs = list(DEVICES)
    fakes = {d.node: FakeDev(d.node) for d in devs}
    lk = EvdevLocker(discover=lambda: devs, open_device=fakes.__getitem__)
    lk.grab()
    new = Device("/dev/input/event20", "usb kbd", Kind.KEYBOARD)
    fakes[new.node] = FakeDev(new.node)
    devs.append(new)
    lk.rescan()
    time.sleep(0.1)
    assert fakes[new.node].grabbed
    assert lk.grabbed_count == 3
    lk.release()
    assert not fakes[new.node].grabbed


def test_rescan_does_not_reopen_grabbed_devices():
    opens = []
    fakes = {d.node: FakeDev(d.node) for d in DEVICES}

    def opener(node):
        opens.append(node)
        return fakes[node]

    lk = EvdevLocker(discover=lambda: DEVICES, open_device=opener)
    lk.grab()
    lk.rescan()
    time.sleep(0.1)
    lk.release()
    assert sorted(opens) == ["/dev/input/event3", "/dev/input/event5"]


def test_unplugged_device_is_dropped_and_replug_is_grabbed():
    class Unpluggable(FakeDev):
        gone = False

        def read(self):
            if self.gone:
                raise OSError(19, "No such device")
            return super().read()

    fakes = {d.node: Unpluggable(d.node) for d in DEVICES}
    lk = make(fakes)
    lk.grab()
    kbd = fakes["/dev/input/event3"]
    kbd.gone = True
    os.write(kbd._w, b"e")  # the kernel wakes readers on unplug
    time.sleep(0.1)
    assert lk.grabbed_count == 1 and kbd.closed
    fakes["/dev/input/event3"] = Unpluggable("/dev/input/event3")  # same node again
    lk.rescan()
    time.sleep(0.1)
    assert fakes["/dev/input/event3"].grabbed
    lk.release()


def test_rescan_when_not_locked_is_harmless():
    lk = make({d.node: FakeDev(d.node) for d in DEVICES})
    lk.rescan()
