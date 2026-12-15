from evdev import ecodes as e
from nopaws.watch import WatchState, Emit, Capture, Save, Drop, is_touch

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

def test_first_input_is_a_touch_with_capture():
    w = WatchState(camera=True); w.lock(0)
    assert w.input(1) == [Emit({"state": "touched", "camera": True}), Capture(1)]
    assert w.input(2) == []                      # same touch, still jumping
    assert w.touches == 1

def test_quiet_then_input_within_gap_jumps_again_without_capture():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    assert w.tick(7) == [Emit({"state": "quiet", "camera": True})]
    assert w.input(20) == [Emit({"state": "touched", "camera": True})]
    assert w.touches == 1

def test_input_after_gap_is_new_touch():
    w = WatchState(camera=True); w.lock(0); w.input(1)
    w.tick(7)
    assert kinds(w.input(31)) == ["Emit", "Capture"]
    assert w.touches == 2

def test_no_capture_when_camera_off():
    w = WatchState(camera=False); w.lock(0)
    assert w.input(1) == [Emit({"state": "touched", "camera": False})]

def test_pin_keys_hold_frame_until_unlock():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    assert w.frame(1, b"jpg", 1001.0, 2) == []
    assert w.tick(500) == [Emit({"state": "quiet", "camera": True})]   # no timer

def test_pin_unlock_after_only_pin_keys_drops_frame_however_long():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    w.frame(1, b"jpg", 1001.0, 2); w.input(80, pin_key=True)
    assert w.unlock("pin", 300) == [Drop(1), Emit({"state": "unfrozen"})]

def test_frame_after_pin_unlock_is_dropped():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    w.unlock("pin", 5)
    assert w.frame(1, b"jpg", 1001.0, 6) == [Drop(1)]

def test_non_pin_input_saves_at_once():
    w = WatchState(camera=True); w.lock(0)
    w.input(1, pin_key=False)
    assert w.frame(1, b"jpg", 1001.0, 2) == [Save(1, b"jpg", 1001.0)]
    assert w.unlock("pin", 3) == [Emit({"state": "unfrozen"})]

def test_non_pin_input_later_in_touch_saves_held_frame():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    w.frame(1, b"jpg", 1001.0, 2)
    assert w.input(3, pin_key=False) == [Save(1, b"jpg", 1001.0)]
    assert w.unlock("pin", 4) == [Emit({"state": "unfrozen"})]

def test_wrong_pin_saves():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    w.frame(1, b"jpg", 1001.0, 2)
    assert w.wrong_pin(3) == [Save(1, b"jpg", 1001.0)]
    assert w.unlock("pin", 9) == [Emit({"state": "unfrozen"})]

def test_wrong_pin_before_frame_saves_frame_when_it_arrives():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True)
    assert w.wrong_pin(2) == []
    w.unlock("pin", 3)
    assert w.frame(1, b"jpg", 1001.0, 4) == [Save(1, b"jpg", 1001.0)]

def test_timeout_unlock_saves_held_and_late_frames():
    w = WatchState(camera=True); w.lock(0); w.input(1, pin_key=True); w.frame(1, b"a", 1001.0, 2)
    w.tick(7); w.input(40, pin_key=True)         # touch 2, frame in flight
    assert kinds(w.unlock("timeout", 41)) == ["Save", "Emit"]
    assert w.frame(2, b"b", 1040.0, 42) == [Save(2, b"b", 1040.0)]

def test_pin_unlock_keeps_earlier_intruder_touch():
    w = WatchState(camera=True); w.lock(0); w.input(1); w.frame(1, b"a", 1001.0, 2)
    w.tick(7); w.input(600, pin_key=True); w.frame(2, b"me", 1600.0, 601)
    assert w.unlock("pin", 605) == [Drop(2), Emit({"state": "unfrozen"})]

def test_wrong_pin_while_unlocked_is_ignored():
    assert WatchState(camera=True).wrong_pin(1) == []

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
