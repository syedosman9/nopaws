"""The root daemon: control socket, lock state and watchdog pings."""

import logging
import os
import signal
import threading

from nopaws import config, ipc
from nopaws.controller import Controller
from nopaws.locker import EvdevLocker, StubLocker
from nopaws.notify import sd_notify, watchdog_interval

log = logging.getLogger(__name__)


def run(
    *,
    config_path: str,
    socket_path: str,
    dev: bool,
    lock_seconds_override: float | None = None,
    stub: bool = False,
    lock_on_start: bool = False,
) -> int:
    cfg = config.load(config_path)
    seconds: float = cfg.lock_seconds(dev)
    if lock_seconds_override is not None:
        # Can only make a lock shorter, never longer.
        seconds = min(seconds, lock_seconds_override)

    # The kernel backstop relies on SIGALRM killing the process.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)

    controller = Controller(StubLocker() if stub else EvdevLocker(), seconds)
    stop = threading.Event()

    def on_signal(signum, _frame):
        log.info("got %s, shutting down", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    def handle(command: str) -> dict:
        if command == "lock":
            changed = controller.lock()
        elif command == "unlock":
            changed = controller.unlock("remote")
        else:
            changed = False
        return {"ok": True, "changed": changed, **controller.status()}

    allowed = {0, os.geteuid()}
    server = ipc.Server(socket_path, handle, allowed)
    server.start()
    log.info(
        "nopaws daemon ready%s, locks auto-release after %d s",
        " (dev mode)" if dev else "",
        seconds,
    )
    sd_notify("READY=1")
    if lock_on_start:
        controller.lock()

    ping = min(watchdog_interval() or 1.0, 1.0)
    try:
        while not stop.wait(ping):
            sd_notify("WATCHDOG=1")
            if lock_on_start and not controller.status()["locked"]:
                log.info("test lock finished, exiting")
                break
    finally:
        sd_notify("STOPPING=1")
        controller.unlock("shutdown")
        server.close()
    return 0
