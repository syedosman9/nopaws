#!/bin/sh
# Run the real daemon for development: it waits for Ctrl+Alt+Shift+L.
#
#   scripts/try-daemon.sh [run_seconds]
#
# Dev mode caps each lock at 30 s. `timeout -s KILL` stops the whole daemon
# after run_seconds (default 90) no matter what, which also releases any grab.
set -eu
RUN=${1:-90}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
exec pkexec env PYTHONPATH="$ROOT" \
  timeout -s KILL "$RUN" \
  python3 -m nopaws --socket /run/nopaws-test/nopaws.sock daemon --dev
