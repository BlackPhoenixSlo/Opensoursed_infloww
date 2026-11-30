#!/usr/bin/env bash
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NOTIFY="${NOTIFY:-$HERE/notify.sh}"
[ -x "$NOTIFY" ] || NOTIFY="$HERE/../notify.sh"
export WATCHDOG_CONFIG="${FRONTDOOR_CONFIG:-$HOME/relay-state/frontdoor-watch.env}"
export WATCHDOG_LOG="${FRONTDOOR_LOG:-$HOME/Library/Logs/frontdoor-watch.log}"
STATE="${FRONTDOOR_STATE:-$HOME/relay-state/frontdoor-watch}"
APP_URL="${APP_URL:-https://app.agency.example/}"
ROOT_URL="${ROOT_URL:-https://agency.example/}"
CONTROL_URL="${CONTROL_URL:-https://api.telegram.org/}"
FAILS_TO_PAGE="${FAILS_TO_PAGE:-2}"
mkdir -p "$STATE" "$(dirname "$WATCHDOG_LOG")"

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >> "$WATCHDOG_LOG"; }

page() {
  local status="$STATE/notify.status" rc
  : > "$status"
  NOTIFY_STATUS="$status" "$NOTIFY" "$@"; rc=$?
  log "page sev=$1 title=\"$2\" rc=$rc $(tr '\n' ' ' < "$status")"
  return "$rc"
}

fetch() { curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 15 "$1" 2>/dev/null; }

check() {
  local url="$1" want="$2" got code loc
  got="$(fetch "$url")"
  code="${got%% *}"; loc="${got#* }"
  case "$code" in [0-9][0-9][0-9]) ;; *) code=000; loc="" ;; esac
  if [ "$code" = 200 ]; then echo "ok 200"; return; fi
  if [ "$want" = redirect ] && [[ "$code" = 3?? ]] && [[ "$loc" = "$APP_URL"* || "$loc" = "${APP_URL%/}" ]]; then
    echo "ok $code->$loc"; return
  fi
  echo "bad $code${loc:+->$loc}"
}

step() {
  local key="$1" url="$2" res="$3" f="$STATE/$1" n=0 paged=0
  [ -f "$f" ] && read -r n paged < "$f"
  [[ "$n" =~ ^[0-9]+$ ]] || n=0
  [[ "$paged" =~ ^[01]$ ]] || paged=0
  if [ "${res%% *}" = bad ]; then
    n=$((n + 1))
    log "fail $key n=$n $url ${res#bad }"
    if [ "$paged" = 0 ] && [ "$n" -ge "$FAILS_TO_PAGE" ]; then
      page crit "Front door down (outside check): $url" "GET $url -> ${res#bad } for $n checks in a row, seen from the owner laptop." && paged=1
    fi
  else
    if [ "$paged" = 1 ]; then
      page ok "RECOVERED (outside check): $url" "GET $url -> ${res#ok } after $n failed checks." && paged=0
    elif [ "$n" -gt 0 ]; then
      log "ok $key after n=$n (no page sent)"
    fi
    n=0
  fi
  printf '%s %s\n' "$n" "$paged" > "$f"
}

if [ "${1:-}" = --test-page ]; then
  page warn "${2:-test page}" "Outside front-door check on the owner laptop: delivery test, no outage."
  exit $?
fi

APP_RES="$(check "$APP_URL" 200)"
ROOT_RES="$(check "$ROOT_URL" redirect)"
if [ "${APP_RES%% *}" = bad ] || [ "${ROOT_RES%% *}" = bad ]; then
  ctl="$(fetch "$CONTROL_URL")"
  case "${ctl%% *}" in
    [1-5][0-9][0-9]) ;;
    *) log "skip: laptop offline (control $CONTROL_URL -> ${ctl:-none}); app=$APP_RES root=$ROOT_RES"; exit 0 ;;
  esac
fi
step app "$APP_URL" "$APP_RES"
step root "$ROOT_URL" "$ROOT_RES"
printf '%s app=%s root=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$APP_RES" "$ROOT_RES" > "$STATE/last"
