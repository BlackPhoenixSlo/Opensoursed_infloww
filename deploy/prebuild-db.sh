#!/usr/bin/env bash
# deploy/prebuild-db.sh <relay container> [image] [db path in the container]
# Before stopping the old relay: new image's missing indexes/columns built beside it (fleet.py prebuild_part for compose hosts). Never fails a deploy.
set -uo pipefail

C="${1:-}"
[ -n "$C" ] || { echo "usage: deploy/prebuild-db.sh <relay container> [image] [db path]" >&2; exit 2; }
PREBUILD_S="${PREBUILD_S:-1200}"
P="oi-prebuild-$C"
say() { printf 'prebuild %s: %s\n' "$C" "$*"; }
t0=$(date +%s)
done_() { say "$1, prebuild_s=$(( $(date +%s) - t0 ))"; exit 0; }

docker inspect "$C" >/dev/null 2>&1 || done_ "no such container, nothing to prebuild"
img="${2:-$(docker inspect -f '{{.Config.Image}}' "$C")}"
db="${3:-$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$C" | sed -n 's|^DATABASE_URL=sqlite[^:]*:///||p' | head -n1)}"
db="${db:-/app/service/data/chatterly.db}"
src=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "'"$(dirname "$db")"'"}}{{.Source}}{{end}}{{end}}' "$C")
mem=$(( $(stat -c %s "$src/$(basename "$db")" 2>/dev/null || echo 0) / 1048576 + 1024 ))

timeout -k 10 30 docker rm -f "$P" >/dev/null 2>&1
timeout -k 10 "$PREBUILD_S" docker run --rm --name "$P" --network none --cpus 1 --memory "${mem}m" \
  --volumes-from "$C" -e "DATABASE_URL=sqlite+aiosqlite:///$db" -e "OI_PREBUILD_TOTAL_S=$(( PREBUILD_S > 30 ? PREBUILD_S - 15 : 1 ))" \
  -w /app/service --entrypoint python3 "$img" -m db.prebuild "$db"
rc=$?
[ "$rc" = 0 ] && done_ "ok"
timeout -k 10 30 docker rm -f "$P" >/dev/null 2>&1
done_ "failed (rc $rc), startup builds"
