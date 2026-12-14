"""Read-only Unix socket that broadcasts lock state to the cat helper.

World-connectable, but nothing a client sends is ever read. `publish` is
called from the daemon's critical threads, so it never blocks: sockets are
non-blocking, what a client cannot take yet is queued (a flusher thread
retries only while something is pending), a client whose queue passes
MAX_PENDING is dropped, and at most MAX_CLIENTS are served at once.
"""

import json
import logging
import os
import socket
import threading
import time

log = logging.getLogger(__name__)

DEFAULT_SOCKET = "/run/nopaws/events.sock"
MAX_PENDING = 1 << 20  # bytes queued per client before it is dropped
FLUSH_INTERVAL = 0.02
MAX_CLIENTS = 16  # the daemon runs as root: keep local users from eating its fds
ACCEPT_RETRY = 0.1


class EventHub:
    def __init__(self, path: str) -> None:
        self._path = path
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._flusher: threading.Thread | None = None
        self._lock = threading.Lock()
        self._clients: dict[socket.socket, bytearray] = {}
        self._wake = threading.Event()  # set while some client has queued bytes
        self._full_logged = False
        self._line = _encode({"state": "unfrozen"})

    def start(self) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, mode=0o755, exist_ok=True)
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        try:
            sock.bind(self._path)
            os.chmod(self._path, 0o666)
            sock.listen(MAX_CLIENTS * 2)
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="events", daemon=True)
        self._thread.start()
        self._flusher = threading.Thread(target=self._flush_loop, name="events-flush", daemon=True)
        self._flusher.start()

    def publish(self, payload: dict) -> None:
        line = _encode(payload)
        with self._lock:
            self._line = line
            for client in list(self._clients):
                self._queue(client, line)

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)  # wakes the blocked accept()
            except OSError:
                pass
            sock.close()
        self._wake.set()  # let the flusher see the hub is closed
        for attr in ("_thread", "_flusher"):
            thread = getattr(self, attr)
            if thread is not None:
                thread.join(2.0)
                setattr(self, attr, None)
        with self._lock:
            for client in self._clients:
                client.close()
            self._clients.clear()
        if sock is not None:
            try:
                os.unlink(self._path)
            except OSError:
                pass

    def _serve(self) -> None:
        sock = self._sock
        while sock is not None and self._sock is sock:
            try:
                conn, _ = self._accept(sock)
            except OSError as e:
                if self._sock is not sock:
                    return  # closed
                log.warning("event socket accept failed: %s", e)
                time.sleep(ACCEPT_RETRY)
                continue
            conn.setblocking(False)
            with self._lock:
                if self._sock is not sock:
                    conn.close()
                    continue
                if len(self._clients) >= MAX_CLIENTS:
                    conn.close()
                    if not self._full_logged:
                        self._full_logged = True
                        log.warning("event socket full (%d clients), refusing", MAX_CLIENTS)
                    continue
                self._full_logged = False
                self._clients[conn] = bytearray()
                self._queue(conn, self._line)

    def _accept(self, sock: socket.socket) -> tuple[socket.socket, object]:
        return sock.accept()

    def _flush_loop(self) -> None:
        while True:
            self._wake.wait()  # idle: no wakeups
            if self._sock is None:
                return
            time.sleep(FLUSH_INTERVAL)
            with self._lock:
                self._wake.clear()
                for client, pending in list(self._clients.items()):
                    if pending:
                        self._queue(client, b"")
            if self._sock is None:
                return  # closed while we slept or flushed; _wake may be clear

    def _queue(self, client: socket.socket, data: bytes) -> None:
        """Send as much as the client takes now, queue the rest. Lock held."""
        pending = self._clients[client]
        pending += data
        try:
            if pending:
                del pending[: client.send(pending)]
        except BlockingIOError:
            pass
        except OSError:
            self._drop(client)
            return
        if len(pending) > MAX_PENDING:
            self._drop(client)
        elif pending:
            self._wake.set()

    def _drop(self, client: socket.socket) -> None:
        del self._clients[client]
        client.close()


def _encode(payload: dict) -> bytes:
    return json.dumps(payload).encode() + b"\n"

