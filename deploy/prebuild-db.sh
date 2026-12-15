#!/usr/bin/env bash
# deploy/prebuild-db.sh <relay container> [image] [db path in the container]
# Before stopping the old relay: new image's missing indexes/columns built beside it (fleet.py prebuild_part for compose hosts). Never fails a deploy.
set -uo pipefail

C="${1:-}"
[ -n "$C" ] || { echo "usage: deploy/prebuild-db.sh <relay container> [image] [db path]" >&2; exit 2; }
PREBUILD_S="${PREBUILD_S:-1200}"
INSPECT_S="${INSPECT_S:-30}"
P="oi-prebuild-$C"
say() { printf 'prebuild %s: %s\n' "$C" "$*"; }
t0=$(date +%s)
done_() { say "$1, prebuild_s=$(( $(date +%s) - t0 ))"; exit 0; }

insp_err="$(timeout -k 10 "$INSPECT_S" docker inspect "$C" 2>&1 >/dev/null)"
irc=$?
if [ "$irc" != 0 ]; then
  case "${insp_err,,}" in
    *"no such object"*|*"no such container"*) done_ "skipped (no such container)" ;;
    *) done_ "skipped (inspect rc $irc${insp_err:+: $(printf %s "$insp_err" | tr '\n' ' ')})" ;;
  esac
fi
img="${2:-$(timeout -k 10 "$INSPECT_S" docker inspect -f '{{.Config.Image}}' "$C" 2>/dev/null)}"
[ -n "$img" ] || done_ "skipped (could not read image)"
db="${3:-$(timeout -k 10 "$INSPECT_S" docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$C" 2>/dev/null | sed -n 's|^DATABASE_URL=sqlite[^:]*:///||p' | head -n1)}"
db="${db:-/app/service/data/chatterly.db}"
src="$(timeout -k 10 "$INSPECT_S" docker inspect -f '{{range .Mounts}}{{if eq .Destination "'"$(dirname "$db")"'"}}{{.Source}}{{end}}{{end}}' "$C" 2>/dev/null || :)"
[ -n "$src" ] || done_ "skipped (db dir $(dirname "$db") not mounted)"
size="$(stat -c %s "$src/$(basename "$db")" 2>/dev/null || echo 0)"
mem=$(( size / 1048576 + 1024 ))

timeout -k 10 30 docker rm -f "$P" >/dev/null 2>&1
timeout -k 10 "$PREBUILD_S" docker run --rm --name "$P" --network none --cpus 1 --memory "${mem}m" \
  --volumes-from "$C" -e "DATABASE_URL=sqlite+aiosqlite:///$db" -e "OI_PREBUILD_TOTAL_S=$(( PREBUILD_S > 30 ? PREBUILD_S - 15 : 1 ))" \
  -w /app/service --entrypoint python3 "$img" -m db.prebuild "$db"
rc=$?
[ "$rc" = 0 ] && done_ "ok"
if ! rm_err="$(timeout -k 10 30 docker rm -f "$P" 2>&1)"; then
  case "$rm_err" in *"No such container"*) ;; *)
    timeout -k 10 15 docker kill "$P" >/dev/null 2>&1 || :
    timeout -k 10 15 docker rm -f "$P" >/dev/null 2>&1 || say "cleanup failed: $(printf %s "$rm_err" | tr '\n' ' ')"
  ;; esac
fi
done_ "failed (rc $rc), startup builds"
