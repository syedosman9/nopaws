"""Follows the daemon's event socket for the cat window."""

import json
import logging
import socket
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 2.0
POLL = 0.5  # how often an idle connection checks `stop`


def follow(
    path: str,
    on_state: Callable[[dict], None],
    stop: threading.Event,
    retry: float = 3.0,
) -> None:
    """Call on_state for every event line until `stop` is set.

    A lost or failed connection reports {"state": "unfrozen"} once, then
    reconnects every `retry` seconds.
    """
    down_reported = False
    while not stop.is_set():
        sock = _connect(path)
        if sock is None:
            if not down_reported:
                down_reported = True
                on_state({"state": "unfrozen"})
        else:
            down_reported = False
            try:
                _read_lines(sock, on_state, stop)
            finally:
                sock.close()
            if stop.is_set():
                return
            down_reported = True
            on_state({"state": "unfrozen"})
        stop.wait(retry)


def _connect(path: str) -> socket.socket | None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    sock.settimeout(CONNECT_TIMEOUT)
    try:
        sock.connect(path)
    except OSError as e:
        log.debug("event socket %s unavailable: %s", path, e)
        sock.close()
        return None
    sock.settimeout(POLL)
    return sock


def _read_lines(sock: socket.socket, on_state: Callable[[dict], None], stop: threading.Event) -> None:
    buf = b""
    while not stop.is_set():
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        except OSError:
            return
        if not chunk:
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            try:
                state = json.loads(line)
            except ValueError:
                log.debug("ignoring malformed event line: %r", line[:80])
                continue
            if isinstance(state, dict):
                on_state(state)
        if len(buf) > 1 << 16:
            return  # no newline in 64 KiB: not our daemon
