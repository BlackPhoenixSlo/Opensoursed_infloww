#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
install -m 755 "$here/oi-host-backup" /usr/local/bin/oi-host-backup
install -m 644 "$here"/oi-host-backup@.service "$here"/oi-host-backup@.timer \
  "$here"/oi-host-backup-drive@.service "$here"/oi-host-backup-drive@.timer /etc/systemd/system/
systemctl daemon-reload
command -v rclone >/dev/null || echo "oi-host-backup: rclone missing, the daily Drive copy will fail" >&2
for env in /etc/oi-host-backup/*.env; do
  [ -e "$env" ] || continue
  n=$(basename "$env" .env)
  systemctl enable --now "oi-host-backup@$n.timer" "oi-host-backup-drive@$n.timer" >/dev/null
  echo "oi-host-backup: $n timers on"
done
