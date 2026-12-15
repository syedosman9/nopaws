import subprocess
import sys
import textwrap
import threading
import time

import pytest

from nopaws.controller import Controller
from nopaws.locker import StubLocker


class Died(Exception):
    pass


def fake_die(code):
    raise Died(code)


def make(locker=None, seconds=30.0):
    return Controller(
        locker or StubLocker(), seconds, use_kernel_backstop=False, die=fake_die
    )


def test_lock_then_unlock():
    locker = StubLocker()
    c = make(locker)
    assert c.lock() is True
    assert locker.grabbed and c.status()["locked"]
    assert c.lock() is False  # already locked
    assert c.unlock("test") is True
    assert not locker.grabbed and c.status() == {"locked": False}
    assert c.unlock("test") is False


def test_timeout_auto_unlocks():
    locker = StubLocker()
    c = make(locker, seconds=0.2)
    c.lock()
    time.sleep(0.5)
    assert not locker.grabbed and not c.status()["locked"]


def test_stale_timer_does_not_unlock_a_newer_lock():
    locker = StubLocker()
    c = make(locker, seconds=0.3)
    c.lock()
    c.unlock("test")
    time.sleep(0.15)
    c.lock()  # new lock, its own 0.3 s timer
    time.sleep(0.2)  # first lock's timer would have fired around here
    assert locker.grabbed


def test_release_failure_kills_process():
    class Broken(StubLocker):
        def release(self):
            raise OSError("boom")

    c = make(Broken())
    c.lock()
    with pytest.raises(Died):
        c.unlock("test")


def test_grab_failure_leaves_unlocked():
    class NoGrab(StubLocker):
        def grab(self):
            raise OSError("no")

    c = make(NoGrab())
    with pytest.raises(OSError):
        c.lock()
    assert c.status() == {"locked": False}


def test_stuck_state_lock_kills_process(monkeypatch):
    monkeypatch.setattr("nopaws.controller.STATE_LOCK_WAIT_SECONDS", 0.1)
    c = make()
    c._state.acquire()  # simulate a stuck main loop holding the state
    with pytest.raises(Died):
        c.unlock("remote")


def test_kernel_backstop_kills_a_hung_process():
    """Release hangs forever: only the kernel timer can end it."""
    script = textwrap.dedent(
        """
        import signal, time
        from nopaws.controller import Controller
        from nopaws.locker import StubLocker

        class Hangs(StubLocker):
            def release(self):
                time.sleep(60)

        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        c = Controller(Hangs(), 0.3, backstop_grace=0.3)
        c.lock()
        time.sleep(60)
        """
    )
    start = time.monotonic()
    proc = subprocess.run([sys.executable, "-c", script], timeout=10)
    assert proc.returncode == -14  # killed by SIGALRM
    assert time.monotonic() - start < 5



def test_on_change_called_on_lock_and_unlock():
    calls = []
    c = Controller(
        StubLocker(), 30.0, use_kernel_backstop=False, die=fake_die,
        on_change=lambda locked, reason: calls.append((locked, reason)),
    )
    c.lock()
    c.unlock("pin")
    assert calls == [(True, "lock"), (False, "pin")]


def test_on_change_called_on_timeout():
    calls = []
    c = Controller(
        StubLocker(), 0.2, use_kernel_backstop=False, die=fake_die,
        on_change=lambda locked, reason: calls.append((locked, reason)),
    )
    c.lock()
    time.sleep(0.6)
    assert calls == [(True, "lock"), (False, "timeout")]


def test_on_change_error_does_not_break_unlock():
    def boom(locked, reason):
        raise RuntimeError("hook")

    c = Controller(
        StubLocker(), 30.0, use_kernel_backstop=False, die=fake_die, on_change=boom
    )
    assert c.lock() is True
    assert c.unlock("pin") is True
    assert c.status()["locked"] is False
