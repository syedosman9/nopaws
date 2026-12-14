#!/bin/sh
# Remove nopaws. Keeps /etc/nopaws (your PIN and settings) unless --purge.
set -eu
if [ "$(id -u)" -ne 0 ]; then
  echo "Run this with sudo: sudo ./uninstall.sh [--purge]" >&2
  exit 1
fi
systemctl disable --now nopaws.service 2>/dev/null || true
rm -f /etc/systemd/system/nopaws.service
rm -rf /etc/systemd/system/nopaws.service.d
systemctl daemon-reload
rm -f /etc/xdg/autostart/nopaws-cat.desktop
pkill -f '^/usr/bin/python3 -I /usr/local/bin/nopaws cat( |$)' || true
rm -f /usr/local/bin/nopaws
rm -rf /usr/local/lib/nopaws
if [ "${1:-}" = "--purge" ]; then
  rm -rf /etc/nopaws /var/lib/nopaws
  echo "nopaws removed, settings deleted."
else
  echo "nopaws removed. Settings kept in /etc/nopaws (use --purge to delete)."
  echo "Photos kept in /var/lib/nopaws/photos (root only; --purge deletes them)."
fi
