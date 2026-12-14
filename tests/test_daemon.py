"""End-to-end: run the real daemon (stub locker) and talk to it over the socket."""

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time

import pytest

from nopaws import ipc


@pytest.fixture
def daemon(tmp_path):
    sock = str(tmp_path / "run" / "nopaws.sock")
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "nopaws", "--socket", sock, "daemon", "--dev",
            "--config", str(tmp_path / "none.toml"), "--lock-seconds", "1", "--stub",
            "--photo-dir", str(tmp_path / "photos"),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    for _ in range(50):
        if os.path.exists(sock):
            break
        time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("daemon did not start: " + proc.communicate()[0])
    yield proc, sock
    if proc.poll() is None:
        proc.terminate()
        proc.wait(5)


def cli(sock, *args):
    return subprocess.run(
        [sys.executable, "-m", "nopaws", "--socket", sock, *args],
        capture_output=True, text=True, timeout=10,
    )


def test_socket_is_owner_only(daemon):
    _, sock = daemon
    assert stat.S_IMODE(os.stat(sock).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(sock)).st_mode) == 0o755


def test_lock_status_unlock(daemon):
    _, sock = daemon
    assert "frozen" in cli(sock, "lock").stdout
    assert ipc.request(sock, "status")["locked"] is True
    assert cli(sock, "unlock").stdout.strip() == "not frozen"
    assert cli(sock, "unlock").stdout.strip() == "was not frozen"


def test_bare_nopaws_locks(daemon):
    _, sock = daemon
    cli(sock)
    assert ipc.request(sock, "status")["locked"] is True


def test_timeout_releases(daemon):
    _, sock = daemon
    cli(sock, "lock")
    time.sleep(1.5)
    assert ipc.request(sock, "status") == {
        "ok": True, "changed": False, "locked": False, "touches": 0, "photos": [],
    }


def read_event(s):
    data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(1)
        if not chunk:
            break
        data += chunk
    return json.loads(data)


def test_event_socket_reports_lock(daemon):
    _, sock = daemon
    events = os.path.join(os.path.dirname(sock), "events.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(events)
        assert read_event(s) == {"state": "unfrozen"}
        cli(sock, "lock")
        assert read_event(s)["state"] == "frozen"
        assert ipc.request(sock, "status")["touches"] == 0
        assert read_event(s) == {"state": "unfrozen"}


def test_sigterm_unlocks_and_cleans_up(daemon):
    proc, sock = daemon
    cli(sock, "lock")
    proc.send_signal(signal.SIGTERM)
    out = proc.communicate(timeout=5)[0]
    assert proc.returncode == 0
    assert "unlocked (shutdown)" in out
    assert not os.path.exists(sock)


def test_unknown_command_refused(daemon):
    _, sock = daemon
    assert ipc.request(sock, "explode")["ok"] is False


def test_unlock_without_daemon_suggests_systemctl(tmp_path):
    r = cli(str(tmp_path / "missing.sock"), "unlock")
    assert r.returncode == 1
    assert "systemctl stop nopaws" in r.stderr


def test_lock_and_unlock_are_logged(daemon):
    proc, sock = daemon
    cli(sock, "lock")
    cli(sock, "unlock")
    proc.terminate()
    out = proc.communicate(timeout=5)[0]
    assert "locked (auto-unlock in 1 s)" in out
    assert "unlocked (remote)" in out


def start_real_daemon(tmp_path, cfg_path):
    """Real (non-stub) locker. Unprivileged, so it can open and grab nothing."""
    sock = str(tmp_path / "real" / "nopaws.sock")
    proc = subprocess.Popen(
        [sys.executable, "-m", "nopaws", "--socket", sock, "daemon", "--dev",
         "--config", cfg_path, "--lock-seconds", "2"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    for _ in range(50):
        if os.path.exists(sock):
            return proc, sock
        time.sleep(0.1)
    proc.kill()
    pytest.fail("daemon did not start")


def test_lock_refused_without_pin(tmp_path):
    proc, sock = start_real_daemon(tmp_path, str(tmp_path / "none.toml"))
    try:
        r = cli(sock, "lock")
        assert r.returncode == 1
        assert "set-pin" in r.stderr
        assert ipc.request(sock, "status")["locked"] is False
    finally:
        proc.terminate()
        proc.wait(5)


def test_lock_allowed_with_pin(tmp_path):
    from nopaws import config

    cfg_path = str(tmp_path / "config.toml")
    config.save(config.Config().with_pin("4719"), cfg_path)
    proc, sock = start_real_daemon(tmp_path, cfg_path)
    try:
        assert cli(sock, "lock").returncode == 0
        assert ipc.request(sock, "status")["locked"] is True
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert "4719" not in out


def test_daemon_runs_without_event_socket(tmp_path):
    # A directory squats on events.sock, so the hub cannot bind: the cat
    # won't show, but locking must work exactly as before.
    run = tmp_path / "run"
    (run / "events.sock").mkdir(parents=True)
    (run / "events.sock" / "keep").write_text("")
    sock = str(run / "nopaws.sock")
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "nopaws", "--socket", sock, "daemon", "--dev",
            "--config", str(tmp_path / "none.toml"), "--lock-seconds", "1", "--stub",
            "--photo-dir", str(tmp_path / "photos"),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for _ in range(50):
            if os.path.exists(sock) or proc.poll() is not None:
                break
            time.sleep(0.1)
        assert proc.poll() is None, proc.communicate()[0]
        assert "frozen" in cli(sock, "lock").stdout
        assert ipc.request(sock, "status")["locked"] is True
        assert cli(sock, "unlock").stdout.strip() == "not frozen"
    finally:
        if proc.poll() is None:
            proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert proc.returncode == 0, out
    assert "event socket unavailable, the cat won't show" in out
    assert (run / "events.sock" / "keep").exists()
