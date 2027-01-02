#!/usr/bin/env bash
#
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$ROOT/scripts/demo-shots"
PY="$ROOT/venv/bin/python"

if ! test -x "$PY"; then
  echo "demo-shots: $PY not found (needs the repo's relay venv with uvicorn, FastAPI, Playwright)." >&2
  exit 3
fi
# Importing service/secrets_store.py copies secrets.json into service/secrets/ before the redirect can run; refuse in that state.
if [ -f "$ROOT/service/secrets.json" ] && [ ! -e "$ROOT/service/secrets/secrets.json" ]; then
  echo "demo-shots: service/secrets.json exists and service/secrets/secrets.json does not; see docs/ui-shots.md." >&2
  exit 3
fi
for bin in cwebp magick; do
  command -v "$bin" >/dev/null || { echo "demo-shots: $bin not on PATH (brew install webp imagemagick)" >&2; exit 3; }
done

SLOT="${DEMO_SHOTS_SLOT:-}"
if ! [[ "$SLOT" =~ ^(-[a-z0-9]+)?$ ]]; then
  echo "demo-shots: DEMO_SHOTS_SLOT must be empty or -<lowercase letters/digits>, got $SLOT" >&2
  exit 3
fi
mkdir -p "$ROOT/.scratch"
exec 9>"$ROOT/.scratch/demo-shots$SLOT.lock"
if ! "$PY" -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)' 2>/dev/null; then
  echo "demo-shots: another stack is running in this checkout for slot ${SLOT:-default}" >&2
  exit 3
fi

TMP=""
PIDS=()
PROBE=""
CONFIG="$ROOT/.scratch/demo-shots.config"
JOINED=0
config_lock() { exec 8>"$CONFIG.lock"; "$PY" -c 'import fcntl; fcntl.flock(8, fcntl.LOCK_EX)'; }
config_reap() {
  local h
  for h in "$CONFIG/holders"/*; do
    [ -e "$h" ] || continue
    if ! kill -0 "$(cat "$h")" 2>/dev/null; then rm -f "$h"; fi
  done
}
config_restore() {
  local f
  for f in tsconfig.json next-env.d.ts; do
    if [ -f "$CONFIG/$f.orig" ] && ! cmp -s "$CONFIG/$f.orig" "$ROOT/app/$f"; then
      cp "$CONFIG/$f.orig" "$ROOT/app/$f"
      echo "demo-shots: restored app/$f (next dev had rewritten it)" >&2
    fi
  done
  if [ -f "$CONFIG/next-env.absent" ]; then rm -f "$ROOT/app/next-env.d.ts"; fi
}
config_join() {
  config_lock
  mkdir -p "$CONFIG/holders"
  config_reap
  if ! compgen -G "$CONFIG/holders/*" >/dev/null; then
    config_restore
    rm -f "$CONFIG"/*.orig "$CONFIG/next-env.absent"
    cp "$ROOT/app/tsconfig.json" "$CONFIG/tsconfig.json.orig"
    if [ -f "$ROOT/app/next-env.d.ts" ]; then cp "$ROOT/app/next-env.d.ts" "$CONFIG/next-env.d.ts.orig"; else : >"$CONFIG/next-env.absent"; fi
  fi
  echo $$ >"$CONFIG/holders/slot$SLOT"
  JOINED=1
  exec 8>&-
}
config_leave() {
  config_lock
  rm -f "$CONFIG/holders/slot$SLOT"
  config_reap
  if ! compgen -G "$CONFIG/holders/*" >/dev/null; then
    config_restore
    rm -rf "$CONFIG"
  fi
  exec 8>&-
}
cleanup() {
  local code=$?
  trap - EXIT INT TERM
  local pid alive=0
  if [ -n "$PROBE" ]; then kill -TERM "$PROBE" 2>/dev/null || true; fi
  for pid in "${PIDS[@]+"${PIDS[@]}"}"; do kill -TERM -- "-$pid" 2>/dev/null || true; done
  for _ in $(seq 1 50); do
    alive=0
    for pid in "${PIDS[@]+"${PIDS[@]}"}"; do kill -0 -- "-$pid" 2>/dev/null && alive=1; done
    [ "$alive" = 0 ] && break
    sleep 0.2
  done
  if [ "$alive" != 0 ]; then
    for pid in "${PIDS[@]+"${PIDS[@]}"}"; do kill -KILL -- "-$pid" 2>/dev/null || true; done
  fi
  if [ "$JOINED" = 1 ]; then config_leave; fi
  if [ "$alive" != 0 ]; then
    echo "demo-shots: child groups did not exit after TERM, retaining $TMP" >&2
    if [ "$code" = 0 ]; then code=1; fi
    exit "$code"
  fi
  if [ -n "${DEMO_SHOTS_KEEP_RELAY_LOG:-}" ] && [ -f "$TMP/relay.log" ]; then cp "$TMP/relay.log" "$DEMO_SHOTS_KEEP_RELAY_LOG"; fi
  [ -n "$TMP" ] && rm -rf "$TMP"
  exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

TMP="$(mktemp -d "${TMPDIR:-/tmp}/demo-shots.XXXXXX")"
echo "demo-shots: temp $TMP"
config_join

read -r RELAY_PORT APP_PORT CLOSED_PORT < <("$PY" -c '
import socket
ss = [socket.socket() for _ in range(3)]
for s in ss: s.bind(("127.0.0.1", 0))
print(*[s.getsockname()[1] for s in ss])
for s in ss: s.close()')
APP_PORT="${DEMO_SHOTS_APP_PORT:-$APP_PORT}"
RELAY="http://127.0.0.1:$RELAY_PORT"
APP="http://127.0.0.1:$APP_PORT"
DEAD_PROXY="http://127.0.0.1:$CLOSED_PORT"

TEST_MODE=1
NO_INLINE=1
if [ "${1:-}" = serve ]; then NO_INLINE=""; fi
if [ -n "${VERIFY_APP_FANVUE_FAKE:-}" ]; then TEST_MODE=0; fi

set -m

env -u OPENINFLOWW_LEGACY_AUTOMATIONS \
  DATABASE_URL="sqlite+aiosqlite:///$TMP/relay.db" CHATTERLY_DB_URL="sqlite:///$TMP/relay.db" \
  CHATTERLY_TEST_MODE="$TEST_MODE" SHARE_TOKEN= IMG_CACHE_DIR="$TMP/img-cache" STORYBOARD_DIR="$TMP/storyboard" \
  VAULT_THUMB_DIR="$TMP/vault-thumbs" VAULT_POSTER_DIR="$TMP/vault-posters" VAULT_IMAGE_DIR="$TMP/vault-images" \
  SESSION_SECRET=demo-shots-session-not-for-prod CHATTER_SESSION_SECRET=demo-shots-chatter-not-for-prod \
  ADMIN_PASSWORD=demo-shots-admin-not-for-prod DEEPSEEK_API_KEY=demo-shots-fake \
  DEEPINFRA_API_KEY=demo-shots-fake GOOGLE_DRIVE_API_KEY=demo-shots-fake \
  DEMO_SHOTS_ROOT="$ROOT" DEMO_SHOTS_TMP="$TMP" DEMO_SHOTS_RELAY_PORT="$RELAY_PORT" DEMO_SHOTS_CURL_GUARD=1 \
  "$PY" "$HERE/relay_guarded.py" >"$TMP/relay.log" 2>&1 &
PIDS+=($!); disown $!

(cd "$ROOT/app" && exec env RELAY_URL="$RELAY" NEXT_DIST_DIR=".next/demo-shots$SLOT" NEXT_TELEMETRY_DISABLED=1 \
  HTTP_PROXY="$DEAD_PROXY" HTTPS_PROXY="$DEAD_PROXY" http_proxy="$DEAD_PROXY" https_proxy="$DEAD_PROXY" \
  NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost \
  NODE_OPTIONS="--require $HERE/fetch-guard.cjs" DEMO_SHOTS_TMP="$TMP" DEMO_SHOTS_NO_INLINE="$NO_INLINE" \
  node node_modules/next/dist/bin/next dev --webpack -H 127.0.0.1 -p "$APP_PORT") >"$TMP/next.log" 2>&1 &
PIDS+=($!); disown $!

set +m

wait_for() {
  local i
  for i in $(seq 1 "$3"); do
    curl --noproxy '*' -s -o /dev/null --max-time 60 "$2" &
    PROBE=$!
    if wait "$PROBE"; then PROBE=""; return 0; fi
    PROBE=""
    if ! kill -0 "$4" 2>/dev/null; then
      echo "demo-shots: $1 exited during startup; last log lines:" >&2; tail -n 30 "$5" >&2; exit 4
    fi
    sleep 1
  done
  echo "demo-shots: $1 not ready at $2 after $3s; last log lines:" >&2; tail -n 30 "$5" >&2; exit 4
}
echo "demo-shots: relay $RELAY, app $APP, temp $TMP"
wait_for relay "$RELAY/health" 60 "${PIDS[0]}" "$TMP/relay.log"
wait_for "next dev" "$APP/" 300 "${PIDS[1]}" "$TMP/next.log"

if [ "${1:-}" = serve ]; then
  echo "demo-shots: serving. DEMO_SHOTS_APP=$APP DEMO_SHOTS_RELAY=$RELAY DEMO_SHOTS_TMP=$TMP (Ctrl-C stops)"
  while kill -0 "${PIDS[1]}" 2>/dev/null; do sleep 2; done
  exit 0
fi

DEMO_SHOTS_ROOT="$ROOT" DEMO_SHOTS_TMP="$TMP" DEMO_SHOTS_APP="$APP" DEMO_SHOTS_RELAY="$RELAY" \
  "$PY" -u "$HERE/capture.py" "$@"
