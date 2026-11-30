#!/usr/bin/env bash
#
#
set -euo pipefail

# real Chrome, not Playwright's Chromium: Fansly fingerprints the client (Cloudflare + its client-check header)
# separate --user-data-dir: since Chrome 136 --remote-debugging-port is refused on the default profile
SITE_INFO="$(python3 "$(dirname "$0")/sites.py")"
SITE_PROFILE="$(sed -n 1p <<<"$SITE_INFO")"
START_URL="$(sed -n 2p <<<"$SITE_INFO")"
SITE_PORT="$(sed -n 3p <<<"$SITE_INFO")"
if [ -z "${PORT:-}" ] && [ -z "$SITE_PORT" ]; then
  echo "CAPTURE_SITE=${CAPTURE_SITE:-} needs an explicit PORT (a free rig port, never 9222)" >&2
  exit 2
fi
if [ -z "$SITE_PORT" ] && [ "$PORT" = 9222 ]; then
  echo "PORT 9222 is the unrelated Chrome; pick a free rig port" >&2
  exit 2
fi
PORT="${PORT:-$SITE_PORT}"
PROFILE="${PROFILE:-$SITE_PROFILE}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Chrome already listening on :$PORT — reusing it."
  curl -s "http://127.0.0.1:$PORT/json/version" | sed -n 's/.*"Browser": *"\([^"]*\)".*/  \1/p'
  exit 0
fi

mkdir -p "$PROFILE"
echo "profile : $PROFILE"
echo "cdp     : http://127.0.0.1:$PORT"

"$CHROME" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE" \
  --no-first-run \
  --no-default-browser-check \
  --disable-features=Translate,MediaRouter \
  --restore-last-session=false \
  "$START_URL" \
  >/dev/null 2>&1 &

for _ in $(seq 1 40); do
  if curl -s "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
    echo "ready. Log into $START_URL in THIS window, then start the recorder."
    exit 0
  fi
  sleep 0.25
done
echo "Chrome did not open the CDP port in 10s" >&2
exit 1
