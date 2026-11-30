#!/usr/bin/env bash
set -uo pipefail

BOX="${CELLS_BOX:-root@187.126.20.230}"
BUCKET="${CELLS_BUCKET:-oi-fleet-ae}"
DEST="${CELLS_DEST:-$HOME/ae-cells-backup/$BUCKET}"
DELETED="${CELLS_DELETED:-$HOME/ae-cells-backup/$BUCKET.deleted}"
CREDS="${CELLS_CREDS:-$HOME/relay-state/cells-mirror.env}"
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

"${SSH[@]}" "$BOX" "grep -E '^MINIO_ROOT_(USER|PASSWORD)=' /root/aso-test/minio.env" > "$CREDS.tmp" 2>/dev/null
[ "$(grep -c . "$CREDS.tmp" 2>/dev/null)" = 2 ] || { rm -f "$CREDS.tmp"; fail "could not read MinIO creds from $BOX"; }
mv "$CREDS.tmp" "$CREDS"
set -a
# shellcheck disable=SC1090
. "$CREDS"
set +a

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
export RCLONE_CONFIG_CELLS_ACCESS_KEY_ID="$MINIO_ROOT_USER" RCLONE_CONFIG_CELLS_SECRET_ACCESS_KEY="$MINIO_ROOT_PASSWORD"
unset MINIO_ROOT_USER MINIO_ROOT_PASSWORD

"$RCLONE" sync "cells:$BUCKET" "$DEST" --backup-dir "$DELETED" --retries 3 --log-level NOTICE --log-file "$LOG" \
  || fail "rclone sync cells:$BUCKET -> $DEST"

size() { "$RCLONE" size --json "$1" 2>>"$LOG" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["count"], d["bytes"])'; }
read -r rcount rbytes < <(size "cells:$BUCKET") || fail "rclone size cells:$BUCKET"
read -r lcount lbytes < <(size "$DEST") || fail "rclone size $DEST"
[ "$rcount" = "$lcount" ] && [ "$rbytes" = "$lbytes" ] \
  || fail "mirror differs from bucket: remote $rcount objects/$rbytes B, local $lcount/$lbytes B"

now="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
log "ok bucket=$BUCKET objects=$lcount bytes=$lbytes secs=$(( $(date +%s) - start )) dest=$DEST"
printf '%s objects=%s bytes=%s\n' "$now" "$lcount" "$lbytes" > "$STATE/last-ok"
