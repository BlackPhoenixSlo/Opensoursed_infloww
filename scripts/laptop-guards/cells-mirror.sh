#!/usr/bin/env bash
set -uo pipefail

BOX="${CELLS_BOX:-root@187.126.20.230}"
BUCKET="${CELLS_BUCKET:-oi-fleet-ae}"
DEST="${CELLS_DEST:-$HOME/ae-cells-backup/$BUCKET}"
DELETED="${CELLS_DELETED:-$HOME/ae-cells-backup/$BUCKET.deleted}"
STATE="${CELLS_STATE:-$HOME/relay-state/cells-mirror}"
LOG="${CELLS_LOG:-$HOME/Library/Logs/cells-mirror.log}"
PORT="${CELLS_PORT:-19000}"
RCLONE="${RCLONE:-/opt/homebrew/bin/rclone}"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=30 -o ServerAliveCountMax=3)

umask 077
mkdir -p "$STATE" "$DEST" "$(dirname "$LOG")"
log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >> "$LOG"; }
fail() { log "FAIL $*"; echo "cells-mirror: $*" >&2; exit 1; }
port_open() { (: < "/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }
start=$(date +%s)

[ -x "$RCLONE" ] || fail "rclone is unavailable: $RCLONE"
creds=$("${SSH[@]}" "$BOX" "grep -E '^MINIO_ROOT_(USER|PASSWORD)=' /opt/oi/minio/env" 2>/dev/null) ||
  fail "could not read MinIO creds from $BOX"
user= password=
while IFS= read -r line; do
  value="${line#*=}"
  [ -n "$value" ] || fail "empty MinIO credential"
  case "${line%%=*}" in
    MINIO_ROOT_USER) [ -z "$user" ] || fail "duplicate MinIO user"; user="$value" ;;
    MINIO_ROOT_PASSWORD) [ -z "$password" ] || fail "duplicate MinIO password"; password="$value" ;;
    *) fail "invalid MinIO credential" ;;
  esac
done <<<"$creds"
[ -n "$user" ] && [ -n "$password" ] || fail "missing MinIO credentials"
unset creds value line

port_open && fail "local port $PORT already in use"
"${SSH[@]}" -o ExitOnForwardFailure=yes -N -L "127.0.0.1:$PORT:127.0.0.1:9000" "$BOX" 2>>"$LOG" &
tun=$!
trap 'kill "$tun" 2>/dev/null; wait "$tun" 2>/dev/null' EXIT
for _ in $(seq 1 40); do
  port_open && break
  kill -0 "$tun" 2>/dev/null || fail "ssh tunnel to $BOX exited"
  sleep 0.5
done
port_open || fail "ssh tunnel to $BOX did not open port $PORT"

export RCLONE_CONFIG=/dev/null
export RCLONE_CONFIG_CELLS_TYPE=s3 RCLONE_CONFIG_CELLS_PROVIDER=Minio
export RCLONE_CONFIG_CELLS_ENDPOINT="http://127.0.0.1:$PORT"
export RCLONE_CONFIG_CELLS_ACCESS_KEY_ID="$user" RCLONE_CONFIG_CELLS_SECRET_ACCESS_KEY="$password"
unset user password

size() {
  local raw
  raw=$("$RCLONE" size --json "$1" 2>>"$LOG") || return 1
  python3 -c '
import json, sys
d = json.load(sys.stdin)
n, b = d["count"], d["bytes"]
if type(n) is not int or type(b) is not int or n < 0 or b < 0:
    sys.exit(1)
print(n, b)
' <<<"$raw" 2>>"$LOG"
}
remote_size() {
  local remote
  remote=$(size "cells:$BUCKET") || fail "rclone size cells:$BUCKET"
  [ "${remote%% *}" != 0 ] || fail "bucket cells:$BUCKET has no objects"
  printf '%s\n' "$remote"
}
remote_size >/dev/null

"$RCLONE" sync "cells:$BUCKET" "$DEST" --backup-dir "$DELETED" --retries 3 --log-level NOTICE --log-file "$LOG" \
  || fail "rclone sync cells:$BUCKET -> $DEST"

remote=$(remote_size) || exit 1
local_size=$(size "$DEST") || fail "rclone size $DEST"
read -r rcount rbytes <<<"$remote"
read -r lcount lbytes <<<"$local_size"
[ "$rcount" = "$lcount" ] && [ "$rbytes" = "$lbytes" ] \
  || fail "mirror differs from bucket: remote $rcount objects/$rbytes B, local $lcount/$lbytes B"

now="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
log "ok bucket=$BUCKET objects=$lcount bytes=$lbytes secs=$(( $(date +%s) - start )) dest=$DEST"
printf '%s objects=%s bytes=%s\n' "$now" "$lcount" "$lbytes" > "$STATE/last-ok"
