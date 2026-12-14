#!/bin/sh
# Install nopaws as a systemd service. Run from the repo: sudo ./install.sh
set -eu

LIB=/usr/local/lib/nopaws
BIN=/usr/local/bin/nopaws
UNIT=/etc/systemd/system/nopaws.service
SRC=$(cd "$(dirname "$0")" && pwd)

if [ "$(id -u)" -ne 0 ]; then
  echo "Run this with sudo: sudo ./install.sh" >&2
  exit 1
fi

missing=""
python3 -c "import evdev" 2>/dev/null || missing="$missing python3-evdev"
python3 -c "import pyudev" 2>/dev/null || missing="$missing python3-pyudev"
python3 -c 'import gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' 2>/dev/null || missing="$missing python3-gi gir1.2-gtk-3.0"
python3 -c 'import gi; gi.require_foreign("cairo")' 2>/dev/null || missing="$missing python3-gi-cairo"
command -v ffmpeg >/dev/null || missing="$missing ffmpeg"
if [ -n "$missing" ]; then
  if command -v apt-get >/dev/null; then
    echo "Installing:$missing"
    apt-get install -y $missing
  else
    echo "Please install these Python packages first:$missing" >&2
    exit 1
  fi
fi

echo "Installing nopaws to $LIB"
rm -rf "$LIB"
install -d -m 0755 "$LIB/nopaws"
install -m 0644 "$SRC"/nopaws/*.py "$LIB/nopaws/"
install -d -m 0755 "$LIB/nopaws/art"
set -- "$SRC"/nopaws/art/*.webp
if [ -e "$1" ]; then
  install -m 0644 "$@" "$LIB/nopaws/art/"
else
  echo "Warning: cat art (nopaws/art/*.webp) is missing; the cat will not have pictures." >&2
fi

cat > "$BIN" <<WRAPPER
#!/usr/bin/python3 -I
import sys
sys.path.insert(0, "$LIB")
from nopaws.cli import main
sys.exit(main())
WRAPPER
chmod 0755 "$BIN"

install -m 0644 "$SRC/packaging/nopaws.service" "$UNIT"
install -d -m 0755 /etc/xdg/autostart
install -m 0644 "$SRC/packaging/nopaws-cat.desktop" /etc/xdg/autostart/nopaws-cat.desktop

has_pin() {
  python3 -I -c "import sys; sys.path.insert(0, '$LIB')
from nopaws import config
sys.exit(0 if config.load().unlock_pin_hash else 1)" 2>/dev/null
}
if ! has_pin; then
  echo
  echo "Choose the PIN you will type to unlock."
  "$BIN" set-pin
fi

systemctl daemon-reload
systemctl enable nopaws.service >/dev/null
systemctl restart nopaws.service

cat <<DONE

nopaws is running. Press Ctrl+Alt+Shift+L to freeze keyboard and mouse.
Type your PIN and press Enter to unlock. Every lock ends by itself after
the timeout (default 30 minutes, set timeout_minutes in /etc/nopaws/config.toml).

  sudo nopaws status     is it frozen?
  sudo nopaws unlock     unfreeze, e.g. over SSH
  sudo nopaws set-pin    change the PIN
  sudo nopaws photos     photos taken of touches while frozen

The watch cat starts at your next login. Log out and in, or run: nopaws cat &
DONE
