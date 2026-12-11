"""Device grabbing.

EvdevLocker grabs every device that devices.discover() marks for grabbing,
using EVIOCGRAB. While grabbed, the kernel sends their events only to us, so
the desktop sees nothing. If this process dies, the kernel drops the grabs.

Stuck keys: a key that is down when we grab would never send its key-up to
the desktop, which would then auto-repeat it (typically the Enter that ran
`nopaws`). So a device is only grabbed once none of its keys or buttons are
down: we wait briefly for everything to come up, then leave any device that
still has a key held "pending" and grab it the moment its keys are up. Before
releasing we also wait briefly for keys to come up, so the desktop doesn't get
key-ups for presses it never saw.
"""

import logging
import os
import select
import threading
import time
from typing import Callable

from nopaws import devices

_WAKE_STOP = b"x"
_WAKE_RESCAN = b"r"
_EV_LED = 0x11  # evdev.ecodes.EV_LED
_CAPSL = 0x01  # evdev.ecodes.LED_CAPSL

log = logging.getLogger(__name__)

KEYS_UP_WAIT_BEFORE_GRAB = 1.0
KEYS_UP_WAIT_BEFORE_RELEASE = 1.0
POLL_INTERVAL = 0.02
LED_TICK = 0.5
PENDING_REPORT_INTERVAL = 2.0


class StubLocker:
    """Pretends to grab input devices. Safe to run anywhere."""

    def __init__(self) -> None:
        self.grabbed = False

    def grab(self) -> None:
        log.info("stub: would grab input devices now")
        self.grabbed = True

    def rescan(self) -> None:
        log.info("stub: would grab newly plugged devices now")

    def release(self) -> None:
        log.info("stub: would release input devices now")
        self.grabbed = False


def _open_evdev(node: str):
    import evdev

    return evdev.InputDevice(node)


class EvdevLocker:
    def __init__(
        self,
        discover: Callable[[], list[devices.Device]] = devices.discover,
        open_device: Callable[[str], object] = _open_evdev,
        on_event: Callable[[object, object], None] | None = None,
        led_mode: Callable[[], str] | None = None,
    ) -> None:
        self._discover = discover
        self._open = open_device
        self._on_event = on_event
        # Feedback: Caps Lock LED "blink"s while locked, or stays "solid".
        self._led_mode = led_mode
        self._leds: list = []  # (device, Caps Lock LED state before the lock)
        self._led_lit: bool | None = None
        self._grabbed: list = []
        self._pending: list = []  # opened, waiting for held keys to come up
        self._last_pending_report = 0.0
        self._reader: threading.Thread | None = None
        self._wake_r, self._wake_w = -1, -1
        self._wake_lock = threading.Lock()  # guards the wake pipe's lifetime

    @property
    def grabbed_count(self) -> int:
        return len(self._grabbed)

    def grab(self) -> None:
        opened = self._open_new_targets()
        wait_keys_up(opened, KEYS_UP_WAIT_BEFORE_GRAB)
        for dev in opened:
            if _held(dev):
                log.info("waiting for keys to be released on %s (%s)", dev.name, dev.path)
                self._pending.append(dev)
            else:
                self._try_grab(dev)

        log.info(
            "grabbed %d of %d input devices (%d waiting)",
            len(self._grabbed), len(opened), len(self._pending),
        )
        self._start_reader()

    def rescan(self) -> None:
        """Grab devices plugged in since the lock started. Any thread."""
        with self._wake_lock:
            if self._reader is not None:
                try:
                    os.write(self._wake_w, _WAKE_RESCAN)
                except OSError:
                    pass  # pipe full: a rescan is already queued

    def release(self) -> None:
        self._stop_reader()
        self._restore_leds()
        wait_keys_up(self._grabbed, KEYS_UP_WAIT_BEFORE_RELEASE)
        count = len(self._grabbed)
        for dev in self._grabbed:
            try:
                dev.ungrab()
            except OSError:
                pass  # unplugged meanwhile, or already released
            _close(dev)
        for dev in self._pending:
            log.warning("%s (%s) was never grabbed: keys stayed held", dev.name, dev.path)
            _close(dev)
        self._grabbed, self._pending = [], []
        log.info("released %d input devices", count)

    def _open_new_targets(self) -> list:
        known = {d.path for d in self._grabbed} | {d.path for d in self._pending}
        opened = []
        for target in self._discover():
            if not target.grab or target.node in known:
                continue
            try:
                opened.append(self._open(target.node))
            except OSError as e:
                log.warning("cannot open %s (%s): %s", target.node, target.name, e)
        return opened

    def _try_grab(self, dev) -> bool:
        try:
            dev.grab()
        except OSError as e:
            log.warning("cannot grab %s (%s): %s", dev.path, dev.name, e)
            _close(dev)
            return False
        self._grabbed.append(dev)
        self._remember_led(dev)
        return True

    # Caps Lock LED feedback

    def _remember_led(self, dev) -> None:
        if self._led_mode is None:
            return
        try:
            if _CAPSL not in dict(dev.capabilities()).get(_EV_LED, []):
                return
            self._leds.append((dev, _CAPSL in dev.leds()))
        except (OSError, AttributeError):
            pass

    def _update_leds(self) -> None:
        if not self._leds:
            return
        mode = self._led_mode()
        lit = mode == "solid" or int(time.monotonic() / LED_TICK) % 2 == 0
        if lit == self._led_lit:
            return
        self._led_lit = lit
        for dev, _ in self._leds:
            _set_led(dev, lit)

    def _restore_leds(self) -> None:
        for dev, was_lit in self._leds:
            _set_led(dev, was_lit)
        self._leds = []
        self._led_lit = None

    # reading swallowed events (runs in the reader thread while locked)

    def _start_reader(self) -> None:
        self._wake_r, self._wake_w = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
        self._reader = threading.Thread(target=self._read_loop, name="reader", daemon=True)
        self._reader.start()

    def _stop_reader(self) -> None:
        if self._reader is None:
            return
        with self._wake_lock:
            os.write(self._wake_w, _WAKE_STOP)
            self._reader.join(timeout=2.0)
            if self._reader.is_alive():
                log.warning("reader thread did not stop")
            os.close(self._wake_r)
            os.close(self._wake_w)
            self._reader = None

    def _read_loop(self) -> None:
        live = {dev.fd: dev for dev in self._grabbed}
        while True:
            if self._pending:
                timeout = POLL_INTERVAL
            elif self._leds:
                timeout = LED_TICK / 2
            else:
                timeout = None
            ready, _, _ = select.select([self._wake_r, *live], [], [], timeout)
            if self._wake_r in ready:
                try:
                    wake = os.read(self._wake_r, 64)
                except BlockingIOError:
                    wake = b""
                if _WAKE_STOP in wake:
                    return
                if _WAKE_RESCAN in wake:
                    self._grab_new(live)
            self._grab_pending(live)
            self._update_leds()
            for fd in ready:
                dev = live.get(fd)
                if dev is None:
                    continue
                try:
                    for event in dev.read():
                        if self._on_event:
                            self._on_event(dev, event)
                except BlockingIOError:
                    pass
                except OSError:
                    log.info("%s (%s) was unplugged", dev.name, dev.path)
                    del live[fd]
                    self._forget(dev)

    def _grab_new(self, live: dict) -> None:
        for dev in self._open_new_targets():
            if _held(dev):
                log.info("waiting for keys to be released on %s (%s)", dev.name, dev.path)
                self._pending.append(dev)
            elif self._try_grab(dev):
                log.info("grabbed newly plugged %s (%s)", dev.name, dev.path)
                live[dev.fd] = dev

    def _forget(self, dev) -> None:
        """Drop an unplugged device, so a re-plugged one is grabbed again."""
        self._grabbed = [d for d in self._grabbed if d is not dev]
        self._leds = [(d, lit) for d, lit in self._leds if d is not dev]
        _close(dev)

    def _grab_pending(self, live: dict) -> None:
        now = time.monotonic()
        report = now - self._last_pending_report >= PENDING_REPORT_INTERVAL
        if report:
            self._last_pending_report = now
        for dev in list(self._pending):
            if _held(dev):
                if report:
                    log.info("still waiting on %s (%s): %d held", dev.name, dev.path, _held_count(dev))
                continue
            self._pending.remove(dev)
            if self._try_grab(dev):
                log.info("grabbed %s (%s) after its keys were released", dev.name, dev.path)
                live[dev.fd] = dev


def wait_keys_up(devs: list, timeout: float) -> bool:
    """Wait until no key or button is down on any device. True if all up."""
    deadline = time.monotonic() + timeout
    while True:
        if not any(_held(d) for d in devs):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL_INTERVAL)


def _held(dev) -> bool:
    try:
        return bool(dev.active_keys())
    except OSError:
        return False  # gone


def _set_led(dev, lit: bool) -> None:
    try:
        dev.set_led(_CAPSL, 1 if lit else 0)
    except OSError:
        pass  # gone


def _held_count(dev) -> int:
    try:
        return len(dev.active_keys())
    except OSError:
        return 0


def _close(dev) -> None:
    try:
        dev.close()
    except OSError:
        pass
