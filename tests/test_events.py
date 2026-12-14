import json
import os
import socket
import threading
import time

import pytest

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
