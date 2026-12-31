#!/usr/bin/env bash
#
#
#
#
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NOTIFY="$HERE/notify.sh"
STATE="${WATCHDOG_STATE:-/var/lib/fastt-watchdog}"
CFG="${WATCHDOG_CONFIG:-/root/fastt/watchdog.env}"
# shellcheck disable=SC1090
[ -f "$CFG" ] && . "$CFG"
LOG="${WATCHDOG_LOG:-/var/log/fastt-watchdog.log}"
mkdir -p "$STATE" 2>/dev/null || true

STEAL_WARN="${STEAL_WARN:-25}"
LOAD_MULT="${LOAD_MULT:-4}"
DISK_WARN="${DISK_WARN:-85}"
REPAGE_S="${REPAGE_S:-1800}"
PUBLIC_URL="${PUBLIC_URL:-}"
CONTAINERS="${WATCH_CONTAINERS:-}"

write_state() {
  if ! { printf '%s\n' "$2" > "$1"; } 2>/dev/null; then
    printf 'state write failed: %s\n' "$1" >> "$LOG"
    return 1
  fi
}

# Alert on state changes only: a repeating alerter gets muted. A dead site is the exception: one night page is easy to miss.
transition() {
  local key="$1" bad="$2" sev="$3" title="$4" body="${5:-}" again="${6:-}"
  local f="$STATE/$key" prev="ok" next writable=1 recovery="RECOVERED"
  [ -f "$f" ] && prev="$(cat "$f" 2>/dev/null || echo ok)"
  if [ "$bad" -eq 1 ]; then
    if [ "$prev" = bad ]; then
      [ -n "$again" ] && [ -w "$f" ] || return 0
      [ "$(age_since "$f" 0 "$(date +%s)")" -ge "$again" ] || return 0
      title="STILL DOWN: $title"
    fi
    if [ "$prev" = ok ]; then write_state "$f" pending || writable=0; fi
    "$NOTIFY" "$sev" "$title" "$body" || return 0
    [ "$writable" -eq 1 ] || return 0
    next=bad
  else
    [ "$prev" != pending ] || recovery="RECOVERED (alert was not delivered earlier)"
    case "$prev" in
      bad|pending) "$NOTIFY" ok "$recovery: $title" "" || return 0 ;;
    esac
    next=ok
  fi
  write_state "$f" "$next" || true
}

mtime() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null; }

age_of() { local t; t="$(mtime "$1" || mtime "$2" || echo "$3")"; echo $(( $3 - t )); }

age_since() { local t; t="$(mtime "$1" || echo "$2")"; echo $(( $3 - t )); }

probe() {
  local key code
  key="$1-$(printf '%s' "$2" | tr -c 'A-Za-z0-9.' '_')"
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$2" 2>/dev/null)"
  case "$code" in [0-9][0-9][0-9]) ;; *) code=000 ;; esac
  if [ "$code" != "200" ]; then
    transition "$key" 1 crit "$3: $2" "GET $2 returned $code" "${4:-}"
  else
    transition "$key" 0 ok "$3: $2"
  fi
}

[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

if [ -z "${PUBLIC_URLS:-}$PUBLIC_URL$CONTAINERS${SHARDS:-}" ]; then
  echo "no site/containers configured — not probed" >> "$LOG"
fi

CORES="$(nproc 2>/dev/null || echo 1)"

PREV="$STATE/cpustat"
# Diff /proc/stat against the previous run: top's CPU line is an average since boot.
read -r _ u n s i w irq si st _ < /proc/stat
NOW_TOTAL=$((u+n+s+i+w+irq+si+st)); NOW_STEAL=$st
if [ -f "$PREV" ]; then
  read -r P_TOTAL P_STEAL < "$PREV"
  D_TOTAL=$((NOW_TOTAL-P_TOTAL)); D_STEAL=$((NOW_STEAL-P_STEAL))
  if [ "$D_TOTAL" -gt 0 ]; then
    STEAL_PCT=$(( D_STEAL * 100 / D_TOTAL ))
    if [ "$STEAL_PCT" -ge "$STEAL_WARN" ]; then
      transition steal 1 crit "CPU throttled by the host" \
        "steal=${STEAL_PCT}% over the last interval. The VM is ready to run and the hypervisor is refusing it — this is a provider cap, not app load. No code change clears it."
    else
      transition steal 0 ok "CPU throttled by the host"
    fi
  fi
fi
echo "$NOW_TOTAL $NOW_STEAL" > "$PREV"

LOAD1="$(cut -d' ' -f1 /proc/loadavg)"
LOAD_INT="${LOAD1%%.*}"
if [ "$LOAD_INT" -ge $(( CORES * LOAD_MULT )) ]; then
  transition load 1 crit "Load average runaway" \
    "load1=${LOAD1} on ${CORES} cores (threshold ${LOAD_MULT}x). Something is spinning or everything is blocked."
else
  transition load 0 ok "Load average runaway"
fi

BADC=""
for c in $CONTAINERS; do
  st="$(docker inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$c" 2>/dev/null || echo missing)"
  case "$st" in
    running/healthy|running/none) ;;
    *) BADC="$BADC $c=$st" ;;
  esac
done
if [ -n "$BADC" ]; then
  transition containers 1 crit "Container not healthy" "$BADC"
else
  transition containers 0 ok "Container not healthy"
fi

for u in ${KEEP_UNITS:-}; do
  systemctl is-enabled --quiet "$u" 2>/dev/null || systemctl enable "$u" >/dev/null 2>&1
  if systemctl is-active --quiet "$u"; then
    transition "unit-$u" 0 ok "Service was stopped: $u"
  else
    timeout 30 systemctl start "$u" >/dev/null 2>&1 && how="Started it again." || how="It did not start: journalctl -u $u"
    transition "unit-$u" 1 crit "Service was stopped: $u" "$how"
  fi
done

if [ -n "${PUBLIC_URLS:-}" ]; then
  for url in $PUBLIC_URLS; do probe route "$url" "Site not answering" "$REPAGE_S"; done
elif [ -n "$PUBLIC_URL" ]; then
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 "$PUBLIC_URL" 2>/dev/null)"
case "$CODE" in [0-9][0-9][0-9]) ;; *) CODE=000 ;; esac
if [ "$CODE" != "200" ]; then
  transition route 1 crit "Site not answering" "GET $PUBLIC_URL returned $CODE" "$REPAGE_S"
else
  transition route 0 ok "Site not answering"
fi
fi

DISK="$(df -P / | awk 'NR==2{gsub("%","",$5); print $5}')"
if [ "${DISK:-0}" -ge "$DISK_WARN" ]; then
  transition disk 1 warn "Disk filling" "root at ${DISK}% (threshold ${DISK_WARN}%)"
else
  transition disk 0 ok "Disk filling"
fi

if [ -n "${WITNESS_HEARTBEAT:-}${RING_URLS:-}${SHARDS:-}${VCPUS:-}" ]; then
  FLEET_EXT="${WATCHDOG_BACKUP_EXT:-$HERE/oi-watchdog-backup}"
  if [ -x "$FLEET_EXT" ]; then
    "$FLEET_EXT"; rc=$?
    [ "$rc" -eq 0 ] && why="" || why="$FLEET_EXT exited $rc."
  else why="$FLEET_EXT is missing or not executable."; fi
  if [ -n "$why" ]; then transition backup-checks 1 crit "Backup checks not running" "$why No Witness, ring, CPU credit, shard, Litestream, backup age or restore drill alerts fire until it runs."
  else transition backup-checks 0 ok "Backup checks not running"; fi
fi

exit 0
