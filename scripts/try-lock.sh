#!/bin/sh
# Real test lock for development, with an outside kill switch.
#
#   scripts/try-lock.sh [lock_seconds] [kill_after_seconds] [start_delay]
#
# Grabs input for lock_seconds (default 10). `timeout -s KILL` is a separate
# process that kills the daemon after kill_after_seconds (default 20) no matter
# what, and the kernel then releases every grab. Asks for your password in a
# desktop dialog (pkexec), so it works from Claude Code's `!` prompt too.
# start_delay (default 0) waits that many seconds after the password before
# starting, e.g. to hold a key down for the stuck-key test. The kill switch
# counts from the start of the daemon, not of the delay.
set -eu
LOCK=${1:-10}
KILL=${2:-20}
DELAY=${3:-0}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
exec pkexec env PYTHONPATH="$ROOT" \
  sh -c 'sleep "$1"; shift; exec "$@"' sh "$DELAY" \
  timeout -s KILL "$KILL" \
  python3 -m nopaws --socket /run/nopaws-test/nopaws.sock \
  daemon --dev --lock-seconds "$LOCK" --lock-on-start
