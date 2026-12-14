"""Read-only Unix socket that broadcasts lock state to the cat helper.

World-connectable, but nothing a client sends is ever read. `publish` is
called from the daemon's critical threads, so it never blocks: sockets are
non-blocking, what a client cannot take yet is queued (a flusher thread
retries), and a client whose queue passes MAX_PENDING is dropped.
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


class EventHub:
    def __init__(self, path: str) -> None:
        self._path = path
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._flusher: threading.Thread | None = None
        self._lock = threading.Lock()
        self._clients: dict[socket.socket, bytearray] = {}
        self._line = _encode({"state": "unfrozen"})

    def start(self) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        old_umask = os.umask(0o000)
        try:
            sock.bind(self._path)
        finally:
            os.umask(old_umask)
        os.chmod(self._path, 0o666)
        sock.listen(8)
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
        for attr in ("_thread", "_flusher"):
            thread = getattr(self, attr)
            if thread is not None:
                thread.join(2.0)
                setattr(self, attr, None)
        with self._lock:
            for client in self._clients:
                client.close()
            self._clients.clear()
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass

    def _serve(self) -> None:
        sock = self._sock
        while sock is not None and self._sock is sock:
            try:
                conn, _ = sock.accept()
            except OSError:
                return  # closed
            conn.setblocking(False)
            with self._lock:
                if self._sock is not sock:
                    conn.close()
                    continue
                self._clients[conn] = bytearray()
                self._queue(conn, self._line)

    def _flush_loop(self) -> None:
        while self._sock is not None:
            time.sleep(FLUSH_INTERVAL)
            with self._lock:
                for client, pending in list(self._clients.items()):
                    if pending:
                        self._queue(client, b"")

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

    def _drop(self, client: socket.socket) -> None:
        del self._clients[client]
        client.close()


def _encode(payload: dict) -> bytes:
    return json.dumps(payload).encode() + b"\n"

