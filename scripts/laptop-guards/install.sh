#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${GUARDS_BIN:-$HOME/relay-state/bin}"
AGENTS="$HOME/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"
JOBS=(frontdoor-watch cells-mirror)

usage() { echo "usage: $0 --install|--uninstall [job...]  (jobs: ${JOBS[*]})" >&2; exit 2; }
[ $# -ge 1 ] || usage
mode="$1"; shift
[ $# -gt 0 ] && JOBS=("$@")

case "$mode" in
  --install)
    mkdir -p "$BIN" "$AGENTS"
    install -m 0755 "$HERE/../notify.sh" "$BIN/notify.sh"
    for j in "${JOBS[@]}"; do
      install -m 0755 "$HERE/$j.sh" "$BIN/$j.sh"
      plist="$AGENTS/com.founder.$j.plist"
      sed -e "s|@BIN@|$BIN|g" -e "s|@HOME@|$HOME|g" "$HERE/com.founder.$j.plist.in" > "$plist"
      plutil -lint -s "$plist"
      launchctl bootout "$DOMAIN/com.founder.$j" 2>/dev/null || true
      launchctl bootstrap "$DOMAIN" "$plist"
      echo "installed com.founder.$j -> $BIN/$j.sh"
    done
    ;;
  --uninstall)
    for j in "${JOBS[@]}"; do
      launchctl bootout "$DOMAIN/com.founder.$j" 2>/dev/null || true
      rm -f "$AGENTS/com.founder.$j.plist" "$BIN/$j.sh"
      echo "removed com.founder.$j"
    done
    ;;
  *) usage ;;
esac
