import json
import os
import socket
import threading
import time

import pytest

from nopaws import events
from nopaws.events import EventHub


@pytest.fixture
def hub(tmp_path):
    h = EventHub(str(tmp_path / "ev.sock"))
    h.start()
    yield h
    h.close()


def connect(hub, timeout=2.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(hub._path)
    return s


def read_line(s):
    data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(1)
        if not chunk:
            break
        data += chunk
    return json.loads(data)


def test_initial_state_is_unfrozen(hub):
    with connect(hub) as c:
        assert read_line(c) == {"state": "unfrozen"}


def test_new_client_gets_current_state(hub):
    hub.publish({"state": "frozen", "camera": True})
    with connect(hub) as c:
        assert read_line(c) == {"state": "frozen", "camera": True}


def test_publish_reaches_all_clients(hub):
    a, b = connect(hub), connect(hub)
    read_line(a), read_line(b)
    hub.publish({"state": "touched"})
    assert read_line(a) == {"state": "touched"}
    assert read_line(b) == {"state": "touched"}
    a.close(), b.close()


def test_stalled_client_does_not_block(hub):
    stalled = connect(hub)
    reader = connect(hub)
    read_line(reader)
    seen = []

    def drain():
        buf = b""
        while True:
            try:
                chunk = reader.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for ln in lines:
                seen.append(json.loads(ln))
                if seen[-1] == {"state": "last"}:
                    return

    t = threading.Thread(target=drain, daemon=True)
    t.start()
    payload = {"state": "touched", "pad": "x" * 200}
    start = time.monotonic()
    for _ in range(5000):
        hub.publish(payload)
    assert time.monotonic() - start < 1.0
    hub.publish({"state": "last"})
    t.join(3.0)
    assert seen and seen[-1] == {"state": "last"}
    stalled.close(), reader.close()


def test_socket_mode_0666(hub):
    assert os.stat(hub._path).st_mode & 0o777 == 0o666


def test_close_removes_socket_and_clients(tmp_path):
    h = EventHub(str(tmp_path / "ev.sock"))
    h.start()
    c = connect(h)
    read_line(c)
    h.close()
    assert not os.path.exists(h._path)
    assert c.recv(10) == b""
    c.close()


def test_client_limit(hub):
    conns = []
    for _ in range(events.MAX_CLIENTS + 5):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2.0)
        s.connect(hub._path)
        conns.append(s)
    kept = 0
    for s in conns:
        data = s.recv(100)
        if data:
            kept += 1
        else:
            assert data == b""
    assert kept == events.MAX_CLIENTS
    with hub._lock:
        assert len(hub._clients) == events.MAX_CLIENTS
    for s in conns:
        s.close()


def test_accept_error_does_not_end_server(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "ACCEPT_RETRY", 0.01)
    h = EventHub(str(tmp_path / "ev.sock"))
    real = h._accept
    calls = []

    def flaky(sock):
        if not calls:
            calls.append(1)
            raise OSError(24, "Too many open files")
        return real(sock)

    h._accept = flaky
    h.start()
    try:
        with connect(h) as c:
            assert read_line(c) == {"state": "unfrozen"}
    finally:
        h.close()


def test_stalled_client_dropped_past_max_pending(hub, monkeypatch):
    monkeypatch.setattr(events, "MAX_PENDING", 50_000)
    stalled = connect(hub)
    read_line(stalled)
    deadline = time.monotonic() + 3
    while hub._clients and time.monotonic() < deadline:
        hub.publish({"pad": "x" * 1000})
    assert not hub._clients
    stalled.close()


def test_flusher_idle_until_pending_and_close_is_prompt(tmp_path):
    h = EventHub(str(tmp_path / "ev.sock"))
    h.start()
    time.sleep(0.1)
    assert not h._wake.is_set()
    start = time.monotonic()
    h.close()
    assert time.monotonic() - start < 1.0


def test_late_client_after_touch_learns_camera(hub):
    from nopaws.watch import WatchState

    w = WatchState(camera=True)
    for action in w.lock(0) + w.input(1):
        if hasattr(action, "payload"):
            hub.publish(action.payload)
    with connect(hub) as c:
        assert read_line(c) == {"state": "touched", "camera": True}


def test_close_while_flusher_flushes_does_not_stall(tmp_path, monkeypatch):
    # close() lands while the flusher sleeps; the flush then empties every
    # queue, so nothing re-sets _wake: the flusher must still notice the close.
    monkeypatch.setattr(events, "FLUSH_INTERVAL", 0.3)
    h = EventHub(str(tmp_path / "ev.sock"))
    h.start()
    c = connect(h)
    c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    read_line(c)
    while True:  # stall the reader until bytes are queued in the hub
        h.publish({"pad": "x" * 1000})
        with h._lock:
            if any(h._clients.values()):
                break

    def drain():  # the reader wakes up and takes everything
        try:
            while c.recv(65536):
                pass
        except OSError:
            pass

    threading.Thread(target=drain, daemon=True).start()
    flusher = h._flusher
    start = time.monotonic()
    h.close()
    assert time.monotonic() - start < 0.5
    assert not flusher.is_alive()
    c.close()


def test_failed_start_leaves_a_harmless_hub(tmp_path):
    squat = tmp_path / "ev.sock"
    squat.mkdir()
    h = EventHub(str(squat))
    with pytest.raises(OSError):
        h.start()
    h.publish({"state": "frozen", "camera": True})
    h.close()
    h.close()
    assert squat.is_dir()
