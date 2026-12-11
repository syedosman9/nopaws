"""End-to-end: run the real daemon (stub locker) and talk to it over the socket."""

import os
import signal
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
    assert stat.S_IMODE(os.stat(os.path.dirname(sock)).st_mode) == 0o700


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
    assert ipc.request(sock, "status") == {"ok": True, "changed": False, "locked": False}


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
