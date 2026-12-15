"""Command line: `nopaws`, `nopaws unlock`, `nopaws status`, `nopaws daemon`."""

import argparse
import getpass
import logging
import os
import sys

from nopaws import __version__, config, ipc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nopaws",
        description="Freeze your keyboard and mouse. The screen keeps playing.",
    )
    p.add_argument("--version", action="version", version=f"nopaws {__version__}")
    p.add_argument("--socket", default=ipc.DEFAULT_SOCKET, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command")
    sub.add_parser("lock", help="freeze input now (the default)")
    sub.add_parser("unlock", help="unfreeze input (works over SSH)")
    sub.add_parser("status", help="show whether input is frozen")
    sub.add_parser("devices", help="list input devices and which ones a lock grabs")
    sp = sub.add_parser("set-pin", help="set the unlock PIN (run with sudo)")
    sp.add_argument("--config", default=config.DEFAULT_PATH)
    ph = sub.add_parser("photos", help="list photos taken during locks")
    ph.add_argument("--photo-dir", default=None, help=argparse.SUPPRESS)
    c = sub.add_parser("cat", help="show the cat while input is frozen")
    c.add_argument("--events", default=None, help=argparse.SUPPRESS)
    d = sub.add_parser("daemon", help="run the root daemon (systemd starts this)")
    d.add_argument("--dev", action="store_true", help="cap every lock at 30 s")
    d.add_argument("--config", default=config.DEFAULT_PATH)
    d.add_argument("--lock-seconds", type=float, help=argparse.SUPPRESS)
    d.add_argument("--stub", action="store_true", help=argparse.SUPPRESS)
    d.add_argument("--lock-on-start", action="store_true", help=argparse.SUPPRESS)
    d.add_argument("--only-name", help=argparse.SUPPRESS)
    d.add_argument("--photo-dir", default=None, help=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    command = args.command or "lock"

    if command == "devices":
        from nopaws import devices

        print(devices.format_table(devices.discover()))
        return 0

    if command == "photos":
        return photos(args.photo_dir)

    if command == "cat":
        from nopaws import catwin

        events = args.events or os.path.join(os.path.dirname(args.socket), "events.sock")
        return catwin.main(events)

    if command == "set-pin":
        return set_pin(args.config)

    if command == "daemon":
        logging.basicConfig(
            level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
        )
        try:
            return run_daemon(args)
        except config.ConfigError as e:
            logging.critical("bad config: %s", e)
            return 78  # EX_CONFIG

    try:
        reply = ipc.request(args.socket, command)
    except ipc.ClientError as e:
        print(f"nopaws: {e}", file=sys.stderr)
        if command == "unlock":
            print(
                "nopaws: if input is still frozen, run: sudo systemctl stop nopaws",
                file=sys.stderr,
            )
        return 1
    if not reply.get("ok"):
        print(f"nopaws: {reply.get('error', 'request failed')}", file=sys.stderr)
        return 1
    print(describe(command, reply))
    return 0


def set_pin(path: str) -> int:
    from nopaws import pin

    if os.geteuid() != 0 and path == config.DEFAULT_PATH:
        print("nopaws: run this with sudo", file=sys.stderr)
        return 1
    try:
        current = config.load(path)
    except config.ConfigError as e:
        print(f"nopaws: {e}", file=sys.stderr)
        return 1
    print(f"Choose a PIN: {pin.MIN_LENGTH} to {pin.MAX_LENGTH} digits. "
          "While frozen, type it and press Enter to unlock.")
    first = getpass.getpass("New PIN: ")
    try:
        pin.validate(first)
    except pin.PinError as e:
        print(f"nopaws: {e}", file=sys.stderr)
        return 1
    if getpass.getpass("Same PIN again: ") != first:
        print("nopaws: the PINs did not match, nothing changed", file=sys.stderr)
        return 1
    config.save(current.with_pin(first), path)
    print(f"PIN saved to {path}. It is used from the next lock on.")
    return 0


def photos(photo_dir: str | None) -> int:
    from nopaws import camera

    try:
        paths = camera.PhotoStore(photo_dir or camera.DEFAULT_PHOTO_DIR).list()
    except PermissionError:
        print("nopaws: run this with sudo", file=sys.stderr)
        return 1
    if not paths:
        print("no photos")
    for path in paths:
        stamp = os.path.basename(path)[:19]  # YYYY-MM-DD_HH-MM-SS
        day, _, clock = stamp.partition("_")
        print(f"{day} {clock.replace('-', ':')}  {path}")
    return 0


def run_daemon(args) -> int:
    from nopaws import camera, daemon

    return daemon.run(
        config_path=args.config,
        socket_path=args.socket,
        dev=args.dev,
        lock_seconds_override=args.lock_seconds,
        stub=args.stub,
        lock_on_start=args.lock_on_start,
        only_name=args.only_name,
        photo_dir=args.photo_dir or camera.DEFAULT_PHOTO_DIR,
    )


def describe(command: str, reply: dict) -> str:
    if reply.get("locked"):
        state = f"frozen (auto-unlock in {reply['remaining_seconds']} s)"
    else:
        state = "not frozen"
    touches = reply.get("touches") or 0
    if touches > 0:
        when = "this lock" if reply.get("locked") else "the last lock"
        photos = reply.get("photos") or []
        state += (
            f"\ntouched {touches} {'time' if touches == 1 else 'times'} during {when}, "
            f"{len(photos)} {'photo' if len(photos) == 1 else 'photos'} saved"
        )
        for path in photos:
            state += f"\n{path}"
    if command == "lock" and not reply.get("changed"):
        return f"already {state}"
    if command == "unlock" and not reply.get("changed"):
        return "was not frozen"
    return state
