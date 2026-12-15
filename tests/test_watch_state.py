from evdev import ecodes as e
from nopaws.watch import WatchState, Emit, Capture, Save, is_touch

def kinds(actions): return [type(a).__name__ for a in actions]

def test_key_up_and_repeat_are_not_touches():
    assert is_touch(e.EV_KEY, e.KEY_A, 1)
    assert not is_touch(e.EV_KEY, e.KEY_L, 0)
    assert not is_touch(e.EV_KEY, e.KEY_L, 2)
    assert is_touch(e.EV_REL, e.REL_X, 3)
    assert not is_touch(e.EV_REL, e.REL_X, 0)
    assert not is_touch(e.EV_SYN, 0, 0)
    assert not is_touch(e.EV_ABS, e.ABS_X, 500)
    assert is_touch(e.EV_KEY, e.BTN_TOUCH, 1)

def test_lock_emits_frozen_with_camera_flag():
    assert WatchState(camera=True).lock(0) == [Emit({"state": "frozen", "camera": True})]

T = lambda cam: Emit({"state": "touched", "camera": cam})

def test_first_input_is_a_touch_with_capture():
    w = WatchState(camera=True); w.lock(0)
    assert w.input(1) == [T(True), Capture(1)]
    assert w.input(2) == []                      # same touch, still jumping
    assert w.touches == 1

def test_quiet_then_input_within_gap_jumps_again_without_capture():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    assert w.tick(7) == [Emit({"state": "quiet", "camera": True})]
    assert w.input(20) == [T(True)]
    assert w.touches == 1

def test_input_after_gap_is_new_touch():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    w.tick(7)
    assert kinds(w.input(31)) == ["Emit", "Capture"]
    assert w.touches == 2

def test_no_capture_when_camera_off():
    w = WatchState(camera=False); w.lock(0)
    assert w.input(1) == [T(False)]
    assert w.wrong_pin(2) == []

def test_pin_keys_never_capture():
    w = WatchState(camera=True); w.lock(0)
    assert w.input(1, pin_key=True) == [T(False)]
    assert w.input(2, pin_key=True) == []
    assert w.tick(8) == [Emit({"state": "quiet", "camera": True})]
    assert w.input(9, pin_key=True) == [T(False)]
    assert w.unlock("pin", 10) == [Emit({"state": "unfrozen"})]

def test_other_key_after_pin_keys_captures_and_tells_the_cat():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    assert w.input(2) == [T(True), Capture(1)]
    assert w.input(3) == []                      # one photo per touch

def test_wrong_pin_captures_once():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    assert w.wrong_pin(2) == [T(True), Capture(1)]
    assert w.wrong_pin(3) == []

def test_frames_are_saved_even_after_unlock():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    assert w.frame(1, b"jpg", 1001.0, 2) == [Save(1, b"jpg", 1001.0)]
    w.lock(5); w.input(6)
    w.unlock("pin", 7)
    assert w.frame(2, b"b", 1006.0, 8) == [Save(2, b"b", 1006.0)]

def test_unknown_or_repeated_frame_is_ignored():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    assert w.frame(9, b"x", 1.0, 2) == []
    w.frame(1, b"x", 1.0, 2)
    assert w.frame(1, b"x", 1.0, 3) == []

def test_failed_capture_produces_nothing():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    assert w.frame(1, None, 1001.0, 2) == []

def test_at_most_ten_captures_per_lock():
    w = WatchState(camera=True); w.lock(0)
    captures = 0
    for i in range(15):
        w.tick(i * 40)
        captures += sum(isinstance(a, Capture) for a in w.input(i * 40 + 1))
    assert captures == 10 and w.touches == 15

def test_input_while_unlocked_is_ignored():
    assert WatchState(camera=True).input(1) == []

def test_wrong_pin_while_unlocked_is_ignored():
    assert WatchState(camera=True).wrong_pin(1) == []
