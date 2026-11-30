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
  if [ "$rc" -ne 0 ] && grep -Eq '(^|[[:space:]])msg=[0-9]+[[:space:]]+telegram ok' "$status"; then
    return 0
  fi
  return "$rc"
}

fetch() { curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 15 "$1" 2>/dev/null; }

check() {
  local url="$1" want="$2" got code loc
  if ! got="$(fetch "$url")"; then
    if [[ "$got" =~ ^[1-5][0-9]{2}[[:space:]] ]]; then echo "bad ${got%% *} (curl failed)"
    else echo "bad 000"
    fi
    return
  fi
  code="${got%% *}"; loc="${got#* }"
  case "$code" in [0-9][0-9][0-9]) ;; *) code=000; loc="" ;; esac
  if [ "$code" = 200 ]; then echo "ok 200"; return; fi
  if [ "$want" = redirect ] && [[ "$code" = 3?? ]] && [[ "$loc" = "$APP_URL"* || "$loc" = "${APP_URL%/}" ]]; then
    echo "ok $code->$loc"; return
  fi
  echo "bad $code${loc:+->$loc}"
}

step() {
  local key="$1" url="$2" res="$3" f="$STATE/$1" n=0 paged=0 pending_recovered=0
  [ -f "$f" ] && read -r n paged pending_recovered < "$f"
  [[ "$n" =~ ^[0-9]+$ ]] || n=0
  [[ "$paged" =~ ^[01]$ ]] || paged=0
  [[ "$pending_recovered" =~ ^[01]$ ]] || pending_recovered=0
  if [ "${res%% *}" = bad ]; then
    n=$((n + 1))
    log "fail $key n=$n $url ${res#bad }"
    if [ "$paged" = 0 ] && [ "$n" -ge "$FAILS_TO_PAGE" ]; then
      page crit "Front door down (outside check): $url" "GET $url -> ${res#bad } for $n checks in a row, seen from the owner laptop." && paged=1
    fi
  else
    if [ "$paged" = 1 ]; then
      pending_recovered=1
    elif [ "$n" -gt 0 ]; then
      log "ok $key after n=$n (no page sent)"
    fi
    if [ "$pending_recovered" = 1 ] &&
      page ok "RECOVERED (outside check): $url" "GET $url -> ${res#ok }."; then
      pending_recovered=0
    fi
    n=0 paged=0
  fi
  printf '%s %s %s\n' "$n" "$paged" "$pending_recovered" > "$f"
}

if [ "${1:-}" = --test-page ]; then
  page warn "${2:-test page}" "Outside front-door check on the owner laptop: delivery test, no outage."
  exit $?
fi

APP_RES="$(check "$APP_URL" 200)"
ROOT_RES="$(check "$ROOT_URL" redirect)"
if [[ "$APP_RES" = "bad 000"* && "$ROOT_RES" = "bad 000"* ]]; then
  ctl="$(fetch "$CONTROL_URL")"
  case "${ctl%% *}" in
    [1-5][0-9][0-9]) ;;
    *) log "skip: laptop offline (control $CONTROL_URL -> ${ctl:-none}); app=$APP_RES root=$ROOT_RES"; exit 0 ;;
  esac
fi
step app "$APP_URL" "$APP_RES"
step root "$ROOT_URL" "$ROOT_RES"
printf '%s app=%s root=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$APP_RES" "$ROOT_RES" > "$STATE/last"
