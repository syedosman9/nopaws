import threading
import time

from nopaws import catclient
from nopaws.events import EventHub


class Collector:
    def __init__(self):
        self.states = []
        self.cv = threading.Condition()

    def __call__(self, s):
        with self.cv:
            self.states.append(s)
            self.cv.notify_all()

    def wait_for(self, pred, timeout=5.0):
        with self.cv:
            return self.cv.wait_for(lambda: pred(self.states), timeout)


def run(path, retry=0.3):
    col, stop = Collector(), threading.Event()
    t = threading.Thread(target=catclient.follow, args=(path, col, stop, retry), daemon=True)
    t.start()
    return col, stop, t


def names(col):
    return [s["state"] for s in col.states]


def test_follow_gets_states(tmp_path):
    hub = EventHub(str(tmp_path / "e.sock"))
    hub.start()
    col, stop, t = run(hub._path)
    try:
        assert col.wait_for(lambda s: len(s) >= 1)
        hub.publish({"state": "frozen"})
        hub.publish({"state": "touched"})
        assert col.wait_for(lambda s: len(s) >= 3)
        assert names(col)[-2:] == ["frozen", "touched"]
    finally:
        stop.set()
        t.join(3)
        hub.close()
    assert not t.is_alive()


def test_follow_reports_unfrozen_on_disconnect_and_reconnects(tmp_path):
    path = str(tmp_path / "e.sock")
    hub = EventHub(path)
    hub.start()
    hub.publish({"state": "frozen"})
    col, stop, t = run(path)
    try:
        assert col.wait_for(lambda s: s and s[-1]["state"] == "frozen")
        hub.close()
        assert col.wait_for(lambda s: s[-1]["state"] == "unfrozen")
        time.sleep(1.0)  # daemon stays down: no repeated unfrozen
        assert names(col).count("unfrozen") == 1
        hub2 = EventHub(path)
        hub2.start()
        hub2.publish({"state": "frozen"})
        assert col.wait_for(lambda s: s[-1]["state"] == "frozen", timeout=1.3)
        hub2.close()
    finally:
        stop.set()
        t.join(3)


def test_follow_ignores_malformed_and_stops_promptly(tmp_path):
    hub = EventHub(str(tmp_path / "e.sock"))
    hub.start()
    col, stop, t = run(hub._path)
    try:
        assert col.wait_for(lambda s: len(s) >= 1)
        for c in list(hub._clients):
            c.send(b"garbage\n")
        hub.publish({"state": "frozen"})
        assert col.wait_for(lambda s: s[-1]["state"] == "frozen")
        start = time.monotonic()
        stop.set()
        t.join(3)
        assert not t.is_alive()
        assert time.monotonic() - start < 1.5
    finally:
        stop.set()
        hub.close()


def test_follow_stops_promptly_while_down(tmp_path):
    col, stop, t = run(str(tmp_path / "none.sock"), retry=30)
    assert col.wait_for(lambda s: len(s) >= 1)
    start = time.monotonic()
    stop.set()
    t.join(3)
    assert not t.is_alive() and time.monotonic() - start < 1.5
