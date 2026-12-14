"""Lock state plus the timeout escape hatch.

Two independent safety nets end every lock:

1. A timer thread calls unlock() when the lock's time is up. It keeps running
   even if the main event loop is stuck.
2. A kernel interval timer (setitimer) is armed for a few seconds later, with
   SIGALRM left at its default action. If the graceful unlock didn't happen
   (for example the whole interpreter is stuck), the kernel kills the process,
   which closes the device handles and so releases every grab.

When a graceful unlock can't be done (release raised, or the state lock is
held by something stuck), the process exits on purpose: dying is the one
unlock that always works.
"""

import logging
import os
import signal
import threading
import time
from typing import Callable, Protocol

log = logging.getLogger(__name__)

BACKSTOP_GRACE_SECONDS = 5.0
STATE_LOCK_WAIT_SECONDS = 2.0
EXIT_CODE_FORCED = 70


class Locker(Protocol):
    def grab(self) -> None: ...
    def release(self) -> None: ...


class Controller:
    def __init__(
        self,
        locker: Locker,
        lock_seconds: float,
        *,
        backstop_grace: float = BACKSTOP_GRACE_SECONDS,
        use_kernel_backstop: bool = True,
        die: Callable[[int], None] = os._exit,
        on_change: Callable[[bool, str], None] | None = None,
    ) -> None:
        if lock_seconds <= 0:
            raise ValueError("lock_seconds must be positive")
        self._locker = locker
        self._seconds = lock_seconds
        self._grace = backstop_grace
        self._use_kernel_backstop = use_kernel_backstop
        self._die_fn = die
        self._on_change = on_change
        self._state = threading.Lock()
        self._timer: threading.Timer | None = None
        self._locked_at: float | None = None
        self._generation = 0

    @property
    def lock_seconds(self) -> float:
        return self._seconds

    def lock(self) -> bool:
        """Lock input. Returns False if already locked."""
        with self._hold_state("lock"):
            if self._locked_at is not None:
                return False
            # Arm the safety nets before grabbing anything.
            self._generation += 1
            self._arm(self._generation)
            try:
                self._locker.grab()
            except BaseException:
                log.exception("grab failed, releasing")
                self._disarm()
                self._release_or_die()
                raise
            self._locked_at = time.monotonic()
            log.info("locked (auto-unlock in %d s)", self._seconds)
            self._notify(True, "lock")
            return True

    def unlock(self, reason: str) -> bool:
        """Unlock input. Returns False if it wasn't locked."""
        with self._hold_state("unlock"):
            return self._unlock_held(reason)

    def status(self) -> dict:
        locked_at = self._locked_at
        if locked_at is None:
            return {"locked": False}
        remaining = max(0.0, self._seconds - (time.monotonic() - locked_at))
        return {"locked": True, "remaining_seconds": round(remaining)}

    # internals

    def _unlock_held(self, reason: str) -> bool:
        if self._locked_at is None:
            return False
        self._release_or_die()
        self._disarm()
        self._locked_at = None
        log.info("unlocked (%s)", reason)
        self._notify(False, reason)
        return True

    def _notify(self, locked: bool, reason: str) -> None:
        """Tell the change hook. Called with the state lock held, so it must be cheap."""
        if self._on_change is None:
            return
        try:
            self._on_change(locked, reason)
        except Exception:
            log.exception("on_change hook failed")

    def _release_or_die(self) -> None:
        try:
            self._locker.release()
        except BaseException:
            log.exception("release failed")
            self._die("could not release devices")

    def _on_timeout(self, generation: int) -> None:
        with self._hold_state("timeout"):
            if generation != self._generation or self._locked_at is None:
                return  # stale timer from an earlier lock
            log.warning("lock timed out after %d s", self._seconds)
            self._unlock_held("timeout")

    def _arm(self, generation: int) -> None:
        self._timer = threading.Timer(self._seconds, self._on_timeout, (generation,))
        self._timer.daemon = True
        self._timer.start()
        if self._use_kernel_backstop:
            signal.setitimer(signal.ITIMER_REAL, self._seconds + self._grace)

    def _disarm(self) -> None:
        if self._use_kernel_backstop:
            signal.setitimer(signal.ITIMER_REAL, 0)
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _hold_state(self, what: str) -> "_Held":
        if not self._state.acquire(timeout=STATE_LOCK_WAIT_SECONDS):
            self._die(f"state lock stuck during {what}")
        return _Held(self._state)

    def _die(self, why: str) -> None:
        log.critical("%s: exiting so the kernel releases all grabs", why)
        logging.shutdown()
        self._die_fn(EXIT_CODE_FORCED)
        raise SystemExit(EXIT_CODE_FORCED)  # only reached when die is faked


class _Held:
    def __init__(self, lock: threading.Lock) -> None:
        self._lock = lock

    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc) -> None:
        self._lock.release()
