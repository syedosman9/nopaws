"""Escape-hatch checks against the installed nopaws.service. Run as root:

  pkexec python3 -I /home/osman/Projects/nopaws/scripts/systemd-checks.py

Each scenario freezes your real input for a few seconds; don't touch the
keyboard while it runs (about 90 s). The service runs in dev mode (30 s cap)
during the checks, and an outside timer SIGKILLs it after 180 s no matter what.
"""

import errno
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, "/usr/local/lib/nopaws")

import evdev  # noqa: E402

from nopaws import devices  # noqa: E402

NOPAWS = "/usr/local/bin/nopaws"
DROPIN_DIR = "/run/systemd/system/nopaws.service.d"
DROPIN = f"{DROPIN_DIR}/dev-checks.conf"


def sh(*cmd, check=True):
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def main_pid() -> int:
    return int(sh("systemctl", "show", "-p", "MainPID", "--value", "nopaws").stdout.strip() or 0)


def active() -> bool:
    return sh("systemctl", "is-active", "nopaws", check=False).stdout.strip() == "active"


def keyboards_grabbed() -> bool:
    """True if any real keyboard is grabbed by someone else."""
    for d in devices.discover():
        if d.kind is not devices.Kind.KEYBOARD:
            continue
        probe = evdev.InputDevice(d.node)
        try:
            probe.grab()
        except OSError as e:
            if e.errno == errno.EBUSY:
                return True
        finally:
            probe.close()
    return False


def wait_for(pred, timeout: float) -> float | None:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if pred():
            return time.monotonic() - start
        time.sleep(0.2)
    return None


def lock() -> None:
    r = sh(NOPAWS, "lock", check=False)
    if r.returncode != 0:
        raise RuntimeError(f"lock failed: {r.stderr.strip()}")
    if wait_for(keyboards_grabbed, 3) is None:
        raise RuntimeError("keyboards were not grabbed after lock")


def wait_restarted(old_pid: int) -> bool:
    return wait_for(lambda: active() and main_pid() not in (0, old_pid), 15) is not None


results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'  (' + detail + ')' if detail else ''}", flush=True)


def scenario_remote_unlock():
    lock()
    time.sleep(2)
    sh(NOPAWS, "unlock")
    took = wait_for(lambda: not keyboards_grabbed(), 3)
    check("nopaws unlock gives input back", took is not None, f"{took:.1f} s" if took else "")


def scenario_kill9():
    lock()
    pid = main_pid()
    time.sleep(2)
    os.kill(pid, signal.SIGKILL)
    took = wait_for(lambda: not keyboards_grabbed(), 3)
    check("kill -9 gives input back", took is not None, f"{took:.1f} s" if took else "")
    check("service restarts after kill -9", wait_restarted(pid))


def scenario_sigstop():
    lock()
    pid = main_pid()
    time.sleep(2)
    os.kill(pid, signal.SIGSTOP)  # simulated hang: nothing in the process runs
    took = wait_for(lambda: not keyboards_grabbed(), 30)
    check("watchdog frees input from a hung daemon", took is not None,
          f"{took:.1f} s after the hang" if took else "still grabbed after 30 s")
    check("service restarts after watchdog", wait_restarted(pid))


def scenario_timeout():
    lock()
    took = wait_for(lambda: not keyboards_grabbed(), 40)
    check("lock times out by itself (dev cap 30 s)", took is not None, f"{took:.1f} s" if took else "")


def main() -> int:
    if os.geteuid() != 0:
        print("run as root", file=sys.stderr)
        return 1
    if not os.path.exists(NOPAWS):
        print("nopaws is not installed (run sudo ./install.sh first)", file=sys.stderr)
        return 1
    # Outside kill switch, independent of this script and of nopaws.
    safety = subprocess.Popen(
        ["sh", "-c", "sleep 180; systemctl kill -s KILL nopaws.service"],
        start_new_session=True,
    )
    os.makedirs(DROPIN_DIR, exist_ok=True)
    with open(DROPIN, "w") as f:
        f.write("[Service]\nExecStart=\nExecStart=/usr/local/bin/nopaws daemon --dev\n")
    try:
        sh("systemctl", "daemon-reload")
        sh("systemctl", "restart", "nopaws")
        time.sleep(1.5)
        print("Hands off the keyboard and mouse for about 90 seconds.", flush=True)
        for scenario in (scenario_remote_unlock, scenario_kill9, scenario_sigstop, scenario_timeout):
            try:
                scenario()
            except Exception as e:  # keep going, report it
                check(scenario.__name__, False, str(e))
            time.sleep(1.5)
    finally:
        os.unlink(DROPIN)
        sh("systemctl", "daemon-reload")
        sh("systemctl", "restart", "nopaws", check=False)
        os.killpg(safety.pid, signal.SIGKILL)  # the sh and its sleep
    print(f"\n{sum(results)}/{len(results)} checks passed. Service back in normal mode.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
