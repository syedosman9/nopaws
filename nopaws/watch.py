"""Touch detection and intruder-photo decisions while locked.

WatchState is pure logic with no I/O; Watch runs it on its own thread and
carries out its actions (publish, capture, save).

A touch's photo is thrown away only if that touch was nothing but PIN typing
and ended with the correct PIN; anything else (mouse, other keys, a wrong PIN)
keeps it. Only timestamps and "was it a PIN key" are recorded; key codes are
never stored or logged.
"""

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from evdev import ecodes as e

from nopaws import camera as camera_mod
from nopaws.camera import PhotoStore
from nopaws.pin import is_pin_key

log = logging.getLogger(__name__)

TOUCH_GAP = 30.0
QUIET_AFTER = 5.0
MAX_PHOTOS_PER_LOCK = 10


def is_touch(type: int, code: int, value: int) -> bool:
    """True for a key press or relative motion; releases, repeats and the rest are not touches."""
    if type == e.EV_KEY:
        return value == 1
    return type == e.EV_REL and value != 0


@dataclass(frozen=True)
class Emit:
    payload: dict


@dataclass(frozen=True)
class Capture:
    touch_id: int


@dataclass(frozen=True)
class Save:
    touch_id: int
    data: bytes
    taken_at: float


@dataclass(frozen=True)
class Drop:
    touch_id: int


Action = Emit | Capture | Save | Drop


class _Photo:
    """A requested capture: in flight, held, or decided ('save' or 'drop')."""

    def __init__(self, start: float):
        self.start = start
        self.decision: str | None = None
        self.held: tuple[bytes, float] | None = None


class WatchState:
    def __init__(self, camera: bool):
        self.camera = camera
        self.touches = 0
        self._locked = False
        self._next_id = 1
        self._reset()

    def _reset(self) -> None:
        self.touches = 0
        self._last_input: float | None = None
        self._quiet_sent = False
        self._captures = 0
        self._photos: dict[int, _Photo] = {}

    def _emit(self, state: str) -> Emit:
        # Every locked state carries the camera flag: a cat that connects
        # mid-lock only sees the last line and must still mention the camera.
        return Emit({"state": state, "camera": self.camera})

    def lock(self, now: float) -> list[Action]:
        self._reset()
        self._locked = True
        return [self._emit("frozen")]

    def _keep_all(self) -> list[Action]:
        """Someone other than a PIN typist is here: keep every undecided photo."""
        actions: list[Action] = []
        for touch_id, photo in self._photos.items():
            if photo.decision is None:
                photo.decision = "save"
                if photo.held:
                    data, taken_at = photo.held
                    photo.held = None
                    actions.append(Save(touch_id, data, taken_at))
        return actions

    def wrong_pin(self, now: float) -> list[Action]:
        return self._keep_all() if self._locked else []

    def input(self, now: float, pin_key: bool = False) -> list[Action]:
        if not self._locked:
            return []
        keep = [] if pin_key else self._keep_all()
        new_touch = self._last_input is None or now - self._last_input >= TOUCH_GAP
        self._last_input = now
        was_quiet = self._quiet_sent
        self._quiet_sent = False
        if new_touch:
            self.touches += 1
            actions: list[Action] = [self._emit("touched")]
            if self.camera and self._captures < MAX_PHOTOS_PER_LOCK:
                self._captures += 1
                touch_id = self._next_id
                self._next_id += 1
                photo = _Photo(now)
                if not pin_key:
                    photo.decision = "save"
                self._photos[touch_id] = photo
                actions.append(Capture(touch_id))
            return keep + actions
        return keep + ([self._emit("touched")] if was_quiet else [])

    def frame(self, touch_id: int, data: bytes | None, taken_at: float,
              now: float) -> list[Action]:
        photo = self._photos.get(touch_id)
        if photo is None or data is None:
            return []
        if photo.decision == "drop":
            return [Drop(touch_id)]
        if photo.decision == "save":
            return [Save(touch_id, data, taken_at)]
        photo.held = (data, taken_at)
        return []

    def tick(self, now: float) -> list[Action]:
        if not self._locked:
            return []
        actions: list[Action] = []
        if (self._last_input is not None and not self._quiet_sent
                and now - self._last_input >= QUIET_AFTER):
            self._quiet_sent = True
            actions.append(self._emit("quiet"))
        return actions

    def unlock(self, reason: str, now: float) -> list[Action]:
        if not self._locked:
            return []
        self._locked = False
        actions: list[Action] = []
        for touch_id, photo in self._photos.items():
            if photo.decision is not None:
                continue
            drop = reason == "pin"
            photo.decision = "drop" if drop else "save"
            if photo.held:
                data, taken_at = photo.held
                photo.held = None
                actions.append(Drop(touch_id) if drop else Save(touch_id, data, taken_at))
        actions.append(Emit({"state": "unfrozen"}))
        return actions


_STOP = object()
TICK = 0.5


class Watch:
    """Runs WatchState on one thread. The entry points only put on a queue.

    `lock_changed` runs inside the controller's state lock and `input` in the
    locker's reader thread, so neither may block or do I/O.
    """

    def __init__(
        self,
        camera: str | None,
        store: PhotoStore,
        publish: Callable[[dict], None],
        capture: Callable[[str], bytes | None] = camera_mod.capture,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._camera = camera
        self._store = store
        self._publish = publish
        self._capture = capture
        self._clock = clock
        self._wall = wall
        self._state = WatchState(camera is not None)
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._in_flight = 0  # captures whose frame is not back yet (watch thread only)
        self._summary_lock = threading.Lock()
        self._touches = 0
        self._photos: list[str] = []

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="watch", daemon=True)
        self._thread.start()

    def lock_changed(self, locked: bool, reason: str) -> None:
        self._queue.put(("lock", locked, reason, self._clock()))

    def input(self, type: int, code: int, value: int) -> None:
        if is_touch(type, code, value):
            pin_key = type == e.EV_KEY and is_pin_key(code)
            self._queue.put(("input", self._clock(), pin_key))  # never the key itself

    def wrong_pin(self) -> None:
        self._queue.put(("wrong", self._clock()))

    def summary(self) -> dict:
        """Touches and saved photos of the current or last lock."""
        with self._summary_lock:
            return {"touches": self._touches, "photos": list(self._photos)}

    def close(self, timeout: float = 3.0) -> None:
        """Unlock with "shutdown" if still locked, save what is pending, stop.

        Waits at most `timeout` in all; frames arriving later are lost.
        """
        if self._thread is None:
            return
        deadline = time.monotonic() + timeout
        self._queue.put((_STOP, deadline))
        self._thread.join(max(0.0, deadline - time.monotonic()))
        if self._thread.is_alive():
            log.warning("watch did not stop within %.1f s", timeout)
        self._thread = None

    # the watch thread

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=TICK)
            except queue.Empty:
                item = None
            if item is not None and item[0] is _STOP:
                self._shutdown(item[1])
                return
            try:
                if item is not None:
                    self._handle(item)
                self._execute(self._state.tick(self._clock()))
            except Exception:
                log.exception("watch step failed")

    def _shutdown(self, deadline: float) -> None:
        self._execute(self._state.unlock("shutdown", self._clock()))
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                remaining = deadline - time.monotonic()
                if self._in_flight <= 0 or remaining <= 0:
                    break
                try:
                    item = self._queue.get(timeout=remaining)
                except queue.Empty:
                    break
            if item[0] == "frame":  # anything else arrived after shutdown
                try:
                    self._handle(item)
                except Exception:
                    log.exception("watch step failed")
        if self._in_flight > 0:
            log.warning("%d photo(s) still being taken at shutdown, lost", self._in_flight)

    def _handle(self, item: tuple) -> None:
        kind, *args = item
        if kind == "lock":
            locked, reason, now = args
            if locked:
                with self._summary_lock:
                    self._touches = 0
                    self._photos = []
                self._execute(self._state.lock(now))
            else:
                self._execute(self._state.unlock(reason, now))
        elif kind == "input":
            before = self._state.touches
            actions = self._state.input(*args)
            if self._state.touches != before:
                with self._summary_lock:
                    self._touches = self._state.touches
                log.info("touched while frozen (touch %d)", self._state.touches)
            self._execute(actions)
        elif kind == "wrong":
            self._execute(self._state.wrong_pin(args[0]))
        elif kind == "frame":
            touch_id, data, taken_at = args
            self._in_flight -= 1
            self._execute(self._state.frame(touch_id, data, taken_at, self._clock()))

    def _execute(self, actions: list[Action]) -> None:
        for action in actions:
            try:
                self._do(action)
            except Exception:
                log.exception("watch action %s failed", type(action).__name__)

    def _do(self, action: Action) -> None:
        if isinstance(action, Emit):
            self._publish(action.payload)
        elif isinstance(action, Capture):
            threading.Thread(
                target=self._take, args=(action.touch_id,), name="capture", daemon=True,
            ).start()
            self._in_flight += 1
        elif isinstance(action, Save):
            path = self._store.save(action.data, action.taken_at)
            with self._summary_lock:
                self._photos.append(path)
            log.info("photo saved: %s", path)
        elif isinstance(action, Drop):
            log.info("photo dropped (unlocked with PIN)")

    def _take(self, touch_id: int) -> None:
        """Capture thread: always queues exactly one frame (None on failure)."""
        data = None
        try:
            data = self._capture(self._camera)
        except Exception:
            log.exception("camera capture failed")
        finally:
            self._queue.put(("frame", touch_id, data, self._wall()))
