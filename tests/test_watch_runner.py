import time

import pytest
from evdev import ecodes as e

from nopaws.camera import PhotoStore
from nopaws.watch import Watch


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture
def make(tmp_path):
    made = []

    def _make(capture=lambda device: b"jpeg"):
        clock = Clock()
        published = []
        store = PhotoStore(str(tmp_path / "photos"))
        w = Watch("/dev/video0", store, published.append, capture=capture,
                  clock=clock, wall=lambda: 1_700_000_000.0)
        w.start()
        made.append(w)
        return w, clock, published, store

    yield _make
    for w in made:
        w.close(timeout=1.0)


def states(published):
    return [p["state"] for p in published]


def test_non_pin_key_publishes_and_saves(make):
    w, clock, published, store = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 1)
    assert wait_for(lambda: "touched" in states(published))
    clock.now = 6.0
    assert wait_for(lambda: len(w.summary()["photos"]) == 1)
    assert wait_for(lambda: "quiet" in states(published))
    assert {"frozen", "touched", "quiet"} <= set(states(published))
    assert w.summary()["touches"] == 1
    assert store.list() == w.summary()["photos"]


def test_non_touch_input_is_ignored(make):
    w, clock, published, _ = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 0)  # release
    w.input(e.EV_SYN, 0, 0)
    assert wait_for(lambda: "frozen" in states(published))
    time.sleep(0.1)
    assert w.summary()["touches"] == 0
    assert "touched" not in states(published)


def test_mouse_motion_saves(make):
    w, clock, published, store = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_REL, e.REL_X, 4)
    assert wait_for(lambda: len(w.summary()["photos"]) == 1)


def test_pin_keys_never_take_a_photo(make):
    taken = []
    w, clock, published, store = make(capture=lambda d: taken.append(d) or b"jpeg")
    w.lock_changed(True, "lock")
    for code in (e.KEY_1, e.KEY_BACKSPACE, e.KEY_KP2, e.KEY_ESC, e.KEY_ENTER):
        w.input(e.EV_KEY, code, 1)
    assert wait_for(lambda: "touched" in states(published))
    w.lock_changed(False, "pin")
    assert wait_for(lambda: "unfrozen" in states(published))
    time.sleep(0.2)
    assert taken == [] and store.list() == []
    assert [p["camera"] for p in published if p["state"] == "touched"] == [False]


def test_wrong_pin_saves(make):
    w, clock, published, store = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_1, 1)
    w.wrong_pin()
    w.lock_changed(False, "pin")
    assert wait_for(lambda: len(store.list()) == 1)


def test_capture_raising_is_survived(make):
    def broken(device):
        raise RuntimeError("camera on fire")

    w, clock, published, store = make(capture=broken)
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 1)
    assert wait_for(lambda: "touched" in states(published))
    clock.now = 40.0
    w.lock_changed(False, "timeout")
    assert wait_for(lambda: "unfrozen" in states(published))
    assert store.list() == []


def test_publish_raising_is_survived(tmp_path):
    calls = []

    def publish(payload):
        calls.append(payload)
        raise OSError("hub gone")

    w = Watch("/dev/video0", PhotoStore(str(tmp_path / "p")), publish,
              capture=lambda d: b"x", clock=Clock())
    w.start()
    try:
        w.lock_changed(True, "lock")
        w.lock_changed(False, "timeout")
        assert wait_for(lambda: len(calls) == 2)
    finally:
        w.close(timeout=1.0)


def test_close_saves_pending(make):
    w, clock, published, store = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 1)
    assert wait_for(lambda: "touched" in states(published))
    clock.now = 3.0
    w.close()
    assert len(store.list()) == 1
    assert w.summary()["photos"] == store.list()
    assert states(published)[-1] == "unfrozen"


def test_close_is_bounded_with_stuck_capture(make):
    def stuck(device):
        time.sleep(5)
        return b"late"

    w, clock, published, store = make(capture=stuck)
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 1)
    assert wait_for(lambda: "touched" in states(published))
    start = time.monotonic()
    w.close(timeout=0.5)
    assert time.monotonic() - start < 1.5
    assert store.list() == []


def test_summary_resets_on_lock(make):
    w, clock, published, store = make()
    w.lock_changed(True, "lock")
    w.input(e.EV_KEY, e.KEY_A, 1)
    clock.now = 31.0
    assert wait_for(lambda: len(w.summary()["photos"]) == 1)
    w.lock_changed(False, "timeout")
    assert wait_for(lambda: "unfrozen" in states(published))
    assert w.summary()["touches"] == 1  # last lock stays visible
    published.clear()
    w.lock_changed(True, "lock")
    assert wait_for(lambda: "frozen" in states(published))
    assert w.summary() == {"touches": 0, "photos": []}
