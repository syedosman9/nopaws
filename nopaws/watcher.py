"""Watch keyboards, without grabbing them, for the lock combo.

The desktop keeps receiving every key as usual; we only read along. Typed
keys are never logged or kept, only which keys are currently held.
"""

import logging
from typing import Callable

from evdev import ecodes as e

from nopaws import devices

log = logging.getLogger(__name__)

# Ctrl+Alt+Shift+L, either side's modifier keys
MODIFIER_GROUPS = (
    frozenset({e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL}),
    frozenset({e.KEY_LEFTALT, e.KEY_RIGHTALT}),
    frozenset({e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT}),
)
TRIGGER_KEY = e.KEY_L
COMBO_NAME = "Ctrl+Alt+Shift+L"


def is_lock_combo(code: int, held: set[int]) -> bool:
    """True when `code` goes down while all modifier groups are held."""
    return code == TRIGGER_KEY and all(held & group for group in MODIFIER_GROUPS)


class Watcher:
    def __init__(
        self,
        discover: Callable[[], list[devices.Device]] = devices.discover,
        open_device: Callable[[str], object] | None = None,
    ) -> None:
        self._discover = discover
        self._open = open_device or _open_evdev
        self._watched: dict[int, object] = {}  # fd -> device
        self._held: dict[int, set[int]] = {}  # fd -> keys down
        self._nodes: set[str] = set()

    def refresh(self) -> None:
        """Start watching keyboards we aren't watching yet."""
        for target in self._discover():
            if target.kind is not devices.Kind.KEYBOARD or target.node in self._nodes:
                continue
            try:
                dev = self._open(target.node)
            except OSError as err:
                log.warning("cannot watch %s (%s): %s", target.node, target.name, err)
                continue
            self._watched[dev.fd] = dev
            self._held[dev.fd] = set(_active_keys(dev))
            self._nodes.add(target.node)
            log.info("watching %s (%s) for %s", target.name, target.node, COMBO_NAME)

    def fds(self) -> list[int]:
        return list(self._watched)

    def handle(self, ready: list[int]) -> bool:
        """Read events from ready fds. True if the lock combo was pressed."""
        combo = False
        for fd in ready:
            dev = self._watched.get(fd)
            if dev is None:
                continue
            held = self._held[fd]
            try:
                for event in dev.read():
                    if event.type != e.EV_KEY:
                        continue
                    if event.value == 1:
                        if is_lock_combo(event.code, held):
                            combo = True
                        held.add(event.code)
                    elif event.value == 0:
                        held.discard(event.code)
            except BlockingIOError:
                pass
            except OSError:
                log.info("%s went away", dev.name)
                self._forget(fd)
        return combo

    def resync(self) -> None:
        """Re-read held keys, e.g. after a lock swallowed key-ups."""
        for fd, dev in list(self._watched.items()):
            self._held[fd] = set(_active_keys(dev))
            try:
                while dev.read_one() is not None:
                    pass  # drop anything queued before/while locked
            except OSError:
                pass

    def close(self) -> None:
        for fd in list(self._watched):
            self._forget(fd)

    def _forget(self, fd: int) -> None:
        dev = self._watched.pop(fd)
        self._held.pop(fd, None)
        self._nodes.discard(dev.path)
        try:
            dev.close()
        except OSError:
            pass


def _open_evdev(node: str):
    import evdev

    return evdev.InputDevice(node)


def _active_keys(dev) -> list[int]:
    try:
        return list(dev.active_keys())
    except OSError:
        return []
