"""Root-only Unix socket for `nopaws unlock` and friends.

The server runs in its own thread, so remote unlock still answers when the
main event loop is stuck. One request per connection: a command line in, one
JSON line out.
"""

import json
import logging
import os
import socket
import struct
import threading
from typing import Callable

log = logging.getLogger(__name__)

DEFAULT_SOCKET = "/run/nopaws/nopaws.sock"
COMMANDS = ("lock", "unlock", "status")
_UCRED = struct.Struct("3i")  # pid, uid, gid


class ClientError(Exception):
    pass


class Server:
    def __init__(
        self,
        path: str,
        handler: Callable[[str], dict],
        allowed_uids: set[int],
    ) -> None:
        self._path = path
        self._handler = handler
        self._allowed = allowed_uids
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, mode=0o755, exist_ok=True)  # events.sock lives here too
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        old_umask = os.umask(0o177)
        try:
            sock.bind(self._path)
        finally:
            os.umask(old_umask)
        os.chmod(self._path, 0o600)
        sock.listen(8)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="ipc", daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass

    def _serve(self) -> None:
        while self._sock is not None:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return  # closed
            with conn:
                try:
                    self._handle(conn)
                except Exception:
                    log.exception("error handling control request")

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size)
        _, uid, _ = _UCRED.unpack(creds)
        if uid not in self._allowed:
            log.warning("refused control request from uid %d", uid)
            _reply(conn, {"ok": False, "error": "permission denied"})
            return
        command = _read_line(conn)
        if command not in COMMANDS:
            _reply(conn, {"ok": False, "error": f"unknown command {command!r}"})
            return
        _reply(conn, self._handler(command))


def request(path: str, command: str, timeout: float = 3.0) -> dict:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(command.encode() + b"\n")
            return json.loads(_read_line(s))
    except FileNotFoundError:
        raise ClientError("the nopaws daemon is not running") from None
    except PermissionError:
        raise ClientError("permission denied (run with sudo)") from None
    except (OSError, ValueError) as e:
        raise ClientError(f"the nopaws daemon did not answer ({e})") from None


def _read_line(conn: socket.socket, limit: int = 4096) -> str:
    data = b""
    while b"\n" not in data and len(data) < limit:
        chunk = conn.recv(256)
        if not chunk:
            break
        data += chunk
    return data.split(b"\n", 1)[0].decode(errors="replace").strip()


def _reply(conn: socket.socket, payload: dict) -> None:
    conn.sendall(json.dumps(payload).encode() + b"\n")
