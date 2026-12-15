"""The root daemon: lock combo watcher, control socket, lock state, watchdog,
and the touch watch (photos, cat events) while frozen."""

import logging
import os
import select
import signal
import threading
from dataclasses import replace

from evdev import ecodes

from nopaws import camera, config, devices, ipc
from nopaws.controller import Controller
from nopaws.events import EventHub
from nopaws.locker import EvdevLocker, StubLocker
from nopaws.notify import sd_notify, watchdog_interval
from nopaws.pin import PinMatcher
from nopaws.watch import Watch
from nopaws.watcher import COMBO_NAME, Watcher

log = logging.getLogger(__name__)


def run(
    *,
    config_path: str,
    socket_path: str,
    dev: bool,
    lock_seconds_override: float | None = None,
    stub: bool = False,
    lock_on_start: bool = False,
    only_name: str | None = None,
    photo_dir: str = camera.DEFAULT_PHOTO_DIR,
) -> int:
    cfg = config.load(config_path)
    seconds: float = cfg.lock_seconds(dev)
    if lock_seconds_override is not None:
        # Can only make a lock shorter, never longer.
        seconds = min(seconds, lock_seconds_override)

    # The kernel backstop relies on SIGALRM killing the process.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)

    matcher: PinMatcher | None = None
    hub = EventHub(os.path.join(os.path.dirname(socket_path), "events.sock"))
    watch = Watch(cfg.camera_device, camera.PhotoStore(photo_dir), hub.publish)

    def on_event(_dev, event) -> None:
        # Runs in the locker's reader thread. Nothing here is logged; the
        # matcher sees key-downs only and goes first (unlocking never waits on
        # the cat), watch only queues a timestamp and "was it a PIN key".
        if matcher is not None and event.type == ecodes.EV_KEY and event.value == 1:
            wrong = matcher.wrong
            matcher.key_down(event.code)
            if matcher.wrong != wrong:
                watch.wrong_pin()
        watch.input(event.type, event.code, event.value)

    def unlock_by_pin() -> None:
        # Hand off: unlocking stops the reader thread we are called from.
        threading.Thread(target=controller.unlock, args=("pin",), daemon=True).start()

    def discover():
        found = devices.discover()
        if only_name:  # tests: use only devices whose name starts with this
            found = [
                replace(d, kind=devices.Kind.KEYBOARD)
                for d in found
                if d.name.startswith(only_name)
            ]
        return found

    locker = StubLocker() if stub else EvdevLocker(
        discover=discover,
        on_event=on_event,
        led_mode=lambda: "solid" if matcher is not None and matcher.waiting else "blink",
    )
    controller = Controller(locker, seconds, on_change=watch.lock_changed)
    stop = threading.Event()

    lock_request = threading.Lock()  # combo and socket can both ask to lock

    def do_lock() -> dict:
        with lock_request:
            return _do_lock()

    def _do_lock() -> dict:
        nonlocal matcher
        if controller.status()["locked"]:
            return {"ok": True, "changed": False, **controller.status()}
        if not stub:
            try:
                pin_hash = config.load(config_path).unlock_pin_hash
            except config.ConfigError as e:
                return {"ok": False, "error": f"bad config: {e}"}
            if not pin_hash:
                return {"ok": False, "error": "no unlock PIN set, run: sudo nopaws set-pin"}
            matcher = PinMatcher(pin_hash, unlock_by_pin)
        changed = controller.lock()
        return {"ok": True, "changed": changed, **controller.status()}

    def on_signal(signum, _frame):
        log.info("got %s, shutting down", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    def handle(command: str) -> dict:
        if command == "lock":
            return do_lock()
        if command == "unlock":
            changed = controller.unlock("remote")
        else:
            changed = False
        return {"ok": True, "changed": changed, **controller.status(), **watch.summary()}

    watcher = None if stub else Watcher(discover=discover)
    if watcher:
        watcher.refresh()
    hotplug = None if stub else _udev_monitor()

    allowed = {0, os.geteuid()}
    server = ipc.Server(socket_path, handle, allowed)
    try:
        hub.start()
    except OSError as e:
        # Only the cat needs it; locking works the same without it.
        log.error("event socket unavailable, the cat won't show: %s", e)
    watch.start()
    server.start()
    log.info(
        "nopaws daemon ready%s, press %s to freeze, locks auto-release after %d s",
        " (dev mode)" if dev else "",
        COMBO_NAME,
        seconds,
    )
    sd_notify("READY=1")

    # Main loop. It pings the systemd watchdog every round, so if it hangs,
    # systemd kills us and the kernel releases every grab.
    ping = min(watchdog_interval() or 1.0, 1.0)
    try:
        if lock_on_start:
            reply = do_lock()
            if not reply["ok"]:
                log.error("cannot lock: %s", reply["error"])
                return 1
        was_locked = lock_on_start or controller.status()["locked"]
        while not stop.is_set():
            fds = watcher.fds() if watcher else []
            if hotplug:
                fds.append(hotplug.fileno())
            try:
                ready, _, _ = select.select(fds, [], [], ping)
            except InterruptedError:
                ready = []
            sd_notify("WATCHDOG=1")

            locked = controller.status()["locked"]
            if was_locked and not locked:
                if watcher:
                    watcher.resync()  # keys pressed while frozen weren't seen
                if lock_on_start:
                    log.info("test lock finished, exiting")
                    break
            was_locked = locked

            if hotplug and hotplug.fileno() in ready and _devices_added(hotplug):
                watcher.refresh()
                if locked:
                    locker.rescan()

            if watcher and watcher.handle(ready) and not locked:
                log.info("%s pressed", COMBO_NAME)
                reply = do_lock()
                if not reply["ok"]:
                    log.error("cannot lock: %s", reply["error"])
                was_locked = controller.status()["locked"]
    finally:
        sd_notify("STOPPING=1")
        controller.unlock("shutdown")
        watch.close()
        hub.close()
        if watcher:
            watcher.close()
        server.close()
    return 0


def _udev_monitor():
    import pyudev

    monitor = pyudev.Monitor.from_netlink(pyudev.Context())
    monitor.filter_by("input")
    monitor.start()
    return monitor


def _devices_added(monitor) -> bool:
    """Drain pending udev events. True if an input event device was added."""
    added = False
    while (device := monitor.poll(timeout=0)) is not None:
        if device.action == "add" and device.sys_name.startswith("event"):
            log.info("input device plugged in: %s", device.device_node)
            added = True
    return added
