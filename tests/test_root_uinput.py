"""Real-kernel tests on a virtual keyboard (uinput). Need root; skipped otherwise.

They grab only the virtual device, so real input is never frozen:

  pkexec env PYTHONPATH=/home/osman/Projects/nopaws PYTHONDONTWRITEBYTECODE=1 \
    python3 -m pytest -p no:cacheprovider -q /home/osman/Projects/nopaws/tests/test_root_uinput.py
"""

import errno
import os
import time

import pytest

pytestmark = pytest.mark.skipif(os.geteuid() != 0, reason="needs root for uinput")

from nopaws import locker as locker_mod  # noqa: E402
from nopaws.devices import Device, Kind  # noqa: E402
from nopaws.locker import EvdevLocker  # noqa: E402


@pytest.fixture
def vkbd():
    from evdev import UInput, ecodes as e

    ui = UInput({e.EV_KEY: [e.KEY_A, e.KEY_ENTER]}, name="nopaws-selftest keyboard")
    time.sleep(0.3)  # let the kernel create the event node
    yield ui
    ui.close()


def press(ui, key, down):
    from evdev import ecodes as e

    ui.write(e.EV_KEY, key, 1 if down else 0)
    ui.syn()
    time.sleep(0.05)


def grabbed_by_someone(path):
    """True if another process (our locker) holds the grab."""
    import evdev

    probe = evdev.InputDevice(path)
    try:
        probe.grab()
    except OSError as err:
        assert err.errno == errno.EBUSY
        return True
    finally:
        probe.close()  # closing also drops our own probe grab
    return False


def make_locker(ui):
    target = Device(ui.device.path, "selftest", Kind.KEYBOARD)
    return EvdevLocker(discover=lambda: [target])


def test_grab_and_release_real_device(vkbd):
    lk = make_locker(vkbd)
    lk.grab()
    assert grabbed_by_someone(vkbd.device.path)
    lk.release()
    assert not grabbed_by_someone(vkbd.device.path)


def test_held_key_delays_grab_until_released(vkbd, monkeypatch):
    from evdev import ecodes as e

    monkeypatch.setattr(locker_mod, "KEYS_UP_WAIT_BEFORE_GRAB", 0.2)
    press(vkbd, e.KEY_ENTER, True)
    lk = make_locker(vkbd)
    lk.grab()
    time.sleep(0.3)
    assert not grabbed_by_someone(vkbd.device.path), "grabbed while Enter was down"
    press(vkbd, e.KEY_ENTER, False)
    time.sleep(0.2)
    assert grabbed_by_someone(vkbd.device.path), "not grabbed after Enter came up"
    lk.release()


def test_events_while_grabbed_are_swallowed(vkbd):
    import evdev
    from evdev import ecodes as e

    seen = []
    target = Device(vkbd.device.path, "selftest", Kind.KEYBOARD)
    lk = EvdevLocker(discover=lambda: [target], on_event=lambda d, ev: seen.append(ev))
    watcher = evdev.InputDevice(vkbd.device.path)  # stands in for the desktop
    lk.grab()
    press(vkbd, e.KEY_A, True)
    press(vkbd, e.KEY_A, False)
    time.sleep(0.1)
    lk.release()
    try:
        desktop_saw = [ev for ev in watcher.read() if ev.type == e.EV_KEY]
    except BlockingIOError:
        desktop_saw = []
    watcher.close()
    assert desktop_saw == []
    assert [ev.value for ev in seen if ev.type == e.EV_KEY] == [1, 0]


def run_daemon_on(ui, tmp_path, pin_code="4719", lock_seconds="20", only_name=None):
    import subprocess
    import sys

    from nopaws import config

    cfg = str(tmp_path / "config.toml")
    config.save(config.Config().with_pin(pin_code), cfg)
    sock = str(tmp_path / "run" / "nopaws.sock")
    proc = subprocess.Popen(
        [sys.executable, "-m", "nopaws", "--socket", sock, "daemon", "--dev",
         "--config", cfg, "--lock-seconds", lock_seconds, "--only-name", only_name or ui.name],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    for _ in range(50):
        if os.path.exists(sock):
            return proc, sock
        time.sleep(0.1)
    proc.kill()
    pytest.fail("daemon did not start: " + proc.communicate()[0])


def type_keys(ui, text):
    from evdev import ecodes as e

    for ch in text:
        code = e.KEY_ENTER if ch == "\n" else getattr(e, f"KEY_{ch}")
        press(ui, code, True)
        press(ui, code, False)


@pytest.fixture
def numkbd():
    from evdev import UInput, ecodes as e

    keys = [getattr(e, f"KEY_{d}") for d in range(10)] + [e.KEY_ENTER, e.KEY_A]
    ui = UInput({e.EV_KEY: keys}, name="nopaws-selftest numbers")
    time.sleep(0.3)
    yield ui
    ui.close()


def test_pin_unlocks_and_wrong_pins_back_off(numkbd, tmp_path):
    from nopaws import ipc

    proc, sock = run_daemon_on(numkbd, tmp_path)
    try:
        assert ipc.request(sock, "lock")["locked"]
        time.sleep(0.3)
        assert grabbed_by_someone(numkbd.device.path)
        for _ in range(5):
            type_keys(numkbd, "1111\n")  # wrong 5 times
        time.sleep(0.5)
        assert ipc.request(sock, "status")["locked"], "wrong PIN unlocked it"
        type_keys(numkbd, "4719\n")  # right, but inside the back-off wait
        time.sleep(0.5)
        assert ipc.request(sock, "status")["locked"], "back-off was not enforced"
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert "wrong PIN (3 wrong so far), next try in 5 s" in out
    assert "unlock attempt ignored" in out
    assert "1111" not in out and "4719" not in out


def test_right_pin_unlocks(numkbd, tmp_path):
    from nopaws import ipc

    proc, sock = run_daemon_on(numkbd, tmp_path)
    try:
        ipc.request(sock, "lock")
        time.sleep(0.3)
        type_keys(numkbd, "4719\n")
        time.sleep(1.5)  # scrypt check + release wait
        assert ipc.request(sock, "status")["locked"] is False
        assert not grabbed_by_someone(numkbd.device.path)
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert "unlocked (pin)" in out


def test_caps_led_blinks_on_real_device(tmp_path):
    from evdev import UInput, ecodes as e

    ui = UInput({e.EV_KEY: [e.KEY_A, e.KEY_ENTER], e.EV_LED: [e.LED_CAPSL]},
                name="nopaws-selftest leds")
    time.sleep(0.3)
    target = Device(ui.device.path, "selftest", Kind.KEYBOARD)
    lk = EvdevLocker(discover=lambda: [target], led_mode=lambda: "blink")
    lk.grab()
    time.sleep(1.6)
    lk.release()
    time.sleep(0.1)
    led_values = []
    try:
        led_values = [ev.value for ev in ui.read() if ev.type == e.EV_LED]
    except BlockingIOError:
        pass
    ui.close()
    assert 1 in led_values and 0 in led_values
    assert led_values[-1] == 0  # restored to off


def test_lock_combo_freezes_then_pin_unlocks(numkbd_with_mods, tmp_path):
    from evdev import ecodes as e

    from nopaws import ipc

    ui = numkbd_with_mods
    proc, sock = run_daemon_on(ui, tmp_path)
    try:
        time.sleep(0.3)
        assert ipc.request(sock, "status")["locked"] is False
        for key in (e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT, e.KEY_L):
            press(ui, key, True)
        for key in (e.KEY_L, e.KEY_LEFTSHIFT, e.KEY_LEFTALT, e.KEY_LEFTCTRL):
            press(ui, key, False)
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is True, "combo did not lock"
        assert grabbed_by_someone(ui.device.path)
        type_keys(ui, "4719\n")
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is False
        # Combo works again after an unlock
        for key in (e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT, e.KEY_L):
            press(ui, key, True)
        for key in (e.KEY_L, e.KEY_LEFTSHIFT, e.KEY_LEFTALT, e.KEY_LEFTCTRL):
            press(ui, key, False)
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is True, "combo did not lock twice"
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert out.count("Ctrl+Alt+Shift+L pressed") == 2


def test_partial_combo_does_not_lock(numkbd_with_mods, tmp_path):
    from evdev import ecodes as e

    from nopaws import ipc

    ui = numkbd_with_mods
    proc, sock = run_daemon_on(ui, tmp_path)
    try:
        time.sleep(0.3)
        for key in (e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_L):  # no Shift
            press(ui, key, True)
        for key in (e.KEY_L, e.KEY_LEFTALT, e.KEY_LEFTCTRL):
            press(ui, key, False)
        time.sleep(1.0)
        assert ipc.request(sock, "status")["locked"] is False
    finally:
        proc.terminate()
        proc.communicate(timeout=5)


@pytest.fixture
def numkbd_with_mods():
    from evdev import UInput, ecodes as e

    keys = [getattr(e, f"KEY_{d}") for d in range(10)] + [
        e.KEY_ENTER, e.KEY_L, e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT,
    ]
    ui = UInput({e.EV_KEY: keys}, name="nopaws-selftest combo")
    time.sleep(0.3)
    yield ui
    ui.close()


def new_vkbd(name):
    from evdev import UInput, ecodes as e

    keys = [getattr(e, f"KEY_{d}") for d in range(10)] + [
        e.KEY_ENTER, e.KEY_L, e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT,
    ]
    ui = UInput({e.EV_KEY: keys}, name=name)
    time.sleep(0.3)
    return ui


def test_hotplugged_device_is_grabbed_while_locked(tmp_path):
    from nopaws import ipc

    first = new_vkbd("nopaws-selftest hp-first")
    proc, sock = run_daemon_on(first, tmp_path, only_name="nopaws-selftest hp")
    second = None
    try:
        ipc.request(sock, "lock")
        time.sleep(0.3)
        assert grabbed_by_someone(first.device.path)
        second = new_vkbd("nopaws-selftest hp-second")  # plugged in while frozen
        time.sleep(1.0)
        assert grabbed_by_someone(second.device.path), "hot-plugged device not grabbed"
        type_keys(second, "4719\n")  # PIN works on the new keyboard too
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is False
        assert not grabbed_by_someone(second.device.path)
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
        first.close()
        if second:
            second.close()
    assert "grabbed newly plugged" in out


def test_hotplugged_keyboard_can_lock_with_combo(tmp_path):
    from evdev import ecodes as e

    from nopaws import ipc

    first = new_vkbd("nopaws-selftest hc-first")
    proc, sock = run_daemon_on(first, tmp_path, only_name="nopaws-selftest hc")
    second = None
    try:
        time.sleep(0.3)
        second = new_vkbd("nopaws-selftest hc-second")
        time.sleep(1.0)
        for key in (e.KEY_LEFTCTRL, e.KEY_LEFTALT, e.KEY_LEFTSHIFT, e.KEY_L):
            press(second, key, True)
        for key in (e.KEY_L, e.KEY_LEFTSHIFT, e.KEY_LEFTALT, e.KEY_LEFTCTRL):
            press(second, key, False)
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is True
    finally:
        proc.terminate()
        proc.communicate(timeout=5)
        first.close()
        if second:
            second.close()


def test_unplug_while_locked_keeps_working(tmp_path):
    from nopaws import ipc

    first = new_vkbd("nopaws-selftest up-first")
    second = new_vkbd("nopaws-selftest up-second")
    proc, sock = run_daemon_on(first, tmp_path, only_name="nopaws-selftest up")
    try:
        ipc.request(sock, "lock")
        time.sleep(0.3)
        second.close()  # unplugged while frozen
        time.sleep(0.5)
        assert proc.poll() is None, "daemon died on unplug"
        assert ipc.request(sock, "status")["locked"] is True
        assert grabbed_by_someone(first.device.path)
        type_keys(first, "4719\n")
        time.sleep(1.5)
        assert ipc.request(sock, "status")["locked"] is False
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
        first.close()
    assert "was unplugged" in out
    assert "Traceback" not in out
