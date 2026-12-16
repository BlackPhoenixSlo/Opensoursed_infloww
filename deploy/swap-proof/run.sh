#!/usr/bin/env bash
# deploy/swap-proof/run.sh [overlap|classic|no-markout]
# Local Traefik + relay + app stack from this tree on the Northstar synthetic DB, steady load through Traefik, then a
# relay+app swap; prints "errored=N double_ticks=N uncertain_delta=N". overlap: exit 0 only when all three are 0;
# classic / no-markout (negative controls): exit 0 only when the probe sees their failure.
set -uo pipefail

MODE="${1:-overlap}"
case "$MODE" in overlap|classic|no-markout) ;; *) sed -n '2,5p' "$0" >&2; exit 2;; esac
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
NAME="${SP_NAME:-sp09-$(od -An -tx4 -N4 /dev/urandom | tr -d ' ')}"
HOST=swap-proof.localhost OFF=100
ports="$(python3 "$HERE/free_ports.py" "$OFF")" || { echo "swap-proof: no free port block" >&2; exit 1; }
read -r p_relay p_app p_stub p_tls <<<"$ports"
export SP_NAME="$NAME" SP_SRC="$ROOT" SP_RELAY_PORT="$p_relay" SP_APP_PORT="$p_app" SP_STUB_PORT="$p_stub" SP_TLS_PORT="$p_tls"
if [ -n "${SP_IMAGES:-}" ]; then IMG="$SP_IMAGES"
elif [ "${SP_SKIP_BUILD:-0}" = 1 ]; then echo "swap-proof: SP_SKIP_BUILD=1 needs SP_IMAGES=<prebuilt tag prefix>" >&2; exit 2
else IMG="$NAME"; fi
export SP_RELAY_IMAGE="$IMG-relay:proof" SP_APP_IMAGE="$IMG-app:proof"
SP_DIR="$(mktemp -d "/tmp/$NAME-XXXXXX")" && [ -d "$SP_DIR" ] || { echo "swap-proof: mktemp failed" >&2; exit 1; }
export SP_DIR
export COMPOSE_PROJECT_NAME="$NAME" COMPOSE_FILE="$HERE/compose.yml"
OUT_DIR="$ROOT/.scratch/seamless-deploys/out"
mkdir -p "$OUT_DIR"
OUTF="${SP_OUT:-$OUT_DIR/swap-proof-$MODE-$(date -u +%Y%m%dT%H%M%SZ).txt}"
exec > >(tee -a "$OUTF") 2>&1
W="$SP_DIR/out" CERT="$SP_DIR/traefik/cert.pem" BASE="https://$HOST:$SP_TLS_PORT"
LP= OWNED=0 BUILT=0

say() { printf 'swap-proof %s: %s\n' "$MODE" "$*"; }
cleanup() {
  : > "$W/stop" 2>/dev/null
  [ -z "$LP" ] || { kill "$LP" 2>/dev/null; wait "$LP" 2>/dev/null; }
  if [ "${SP_KEEP:-0}" = 1 ]; then say "kept $SP_DIR and the $NAME stack"; return; fi
  if [ "$OWNED" = 1 ]; then
    docker rm -f "$NAME-relay-next" "$NAME-app-next" >/dev/null 2>&1
    docker compose down -v --remove-orphans >/dev/null 2>&1
  fi
  case "$SP_DIR" in /tmp/"$NAME"-?*) [ -d "$SP_DIR" ] \
    && docker run --rm -v /tmp:/t --entrypoint rm "$SP_RELAY_IMAGE" -rf "/t/$(basename "$SP_DIR")" 2>/dev/null;; esac
  [ "$BUILT" = 0 ] || docker rmi "$SP_RELAY_IMAGE" "$SP_APP_IMAGE" >/dev/null 2>&1
}
trap cleanup EXIT
die() { say "FAILED: $*"; exit 1; }
ready() { local i; for i in $(seq 1 "${2:-150}"); do curl -fsS --max-time 3 -o /dev/null --cacert "$CERT" "$1" 2>/dev/null && return 0; sleep 2; done; return 1; }
routed() {
  local i c
  for i in $(seq 1 60); do
    c="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --cacert "$CERT" "$BASE/admin/chats/recent")"
    case "$c" in 000|502|503|504) sleep 1;; *) return 0;; esac
  done
  return 1
}
in_img() { docker run --rm -v "$SP_DIR:/w" -v "$ROOT:/src:ro" --entrypoint python3 "$SP_RELAY_IMAGE" "$@"; }

say "stack $NAME in $SP_DIR, output $OUTF"
if [ "${SP_SKIP_BUILD:-0}" != 1 ]; then
  [ -n "${SP_IMAGES:-}" ] || BUILT=1
  nice -n 10 docker build -q -t "$SP_RELAY_IMAGE" "$ROOT" >/dev/null || die "relay image build"
  nice -n 10 docker build -q -t "$SP_APP_IMAGE" --build-arg RELAY_URL=http://openinflowwww-relay:8787 "$ROOT/app" >/dev/null \
    || die "app image build"
fi
mkdir -p "$SP_DIR"/{data,sessions,secrets,logs,tmp,traefik,out}
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$HOST" -addext "subjectAltName=DNS:$HOST" \
  -keyout "$SP_DIR/traefik/key.pem" -out "$CERT" 2>/dev/null || die "self-signed cert"
cat > "$SP_DIR/traefik/tls.yml" <<EOF
tls:
  stores:
    default:
      defaultCertificate:
        certFile: /dyn/cert.pem
        keyFile: /dyn/key.pem
EOF
python3 "$ROOT/deploy/traefik_stack.py" --name "$NAME" --host "$HOST" --relay-port "$SP_RELAY_PORT" \
  --app-port "$SP_APP_PORT" --alt-offset "$OFF" --servers relay,app --out "$SP_DIR/traefik/$NAME.yml" || die "render"

[ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$NAME"; docker ps -aq --filter "name=^$NAME-")" ] \
  || die "containers of $NAME already exist; not touching them"
OWNED=1
nice -n 10 docker compose up -d >/dev/null || die "stack up"
ready "http://127.0.0.1:$SP_RELAY_PORT/readyz" && ready "http://127.0.0.1:$SP_APP_PORT/login" || die "stack never ready"
docker run --rm --network "${NAME}_default" -v "$SP_DIR/data:/app/service/data" -v "$SP_DIR/sessions:/app/service/sessions" \
  -v "$SP_DIR/tmp:/sp/tmp" -v "$ROOT:/src:ro" -e DEMO_SHOTS_TMP=/sp/tmp --entrypoint python3 "$SP_RELAY_IMAGE" \
  /src/deploy/swap-proof/seed_stack.py http://openinflowwww-app:3001 "pw-$(od -An -tx8 -N8 /dev/urandom | tr -d ' ')" \
  /sp/tmp/cookie || die "seed"
cp "$SP_DIR/tmp/cookie" "$W/cookie"
docker compose restart openinflowwww-relay >/dev/null || die "relay restart after seed"
ready "http://127.0.0.1:$SP_RELAY_PORT/readyz" && ready "$BASE/login" && routed || die "stack not ready through traefik"
smoke="$(curl -sS --max-time 30 --cacert "$CERT" -o /dev/null -w '%{http_code}' -H "cookie: $(cat "$W/cookie")" \
  -H 'x-account-id: 10000001' -H "x-op-id: smoke-$$" -H 'content-type: application/json' \
  --data '{"text":"smoke send"}' "$BASE/api/of/v2/chats/10000002/messages")"
[ "$smoke" = 200 ] || die "ledger smoke send through traefik -> $smoke"
before="$(in_img -c 'import sys; sys.path.insert(0, "/src/deploy/swap-proof"); import report; print(report.uncertain_count("/w/data/chatterly.db"))')" \
  || die "uncertain count"
say "seeded, smoke send 200, uncertain before=$before"

held=() expect_held=0 handovers=2
case "$MODE" in
  overlap) held=(--held-out "$W/held.txt"); expect_held=4;;
  classic) handovers=1;;
esac
since="$(date +%s.%N)"
python3 -u "$HERE/load.py" --tls-port "$SP_TLS_PORT" --host "$HOST" --ca "$CERT" --cookie-file "$W/cookie" \
  --out "$W/req.jsonl" --stop-file "$W/stop" --relay-port "$SP_RELAY_PORT" --alt-port $(( SP_RELAY_PORT + OFF )) \
  --stub "$SP_STUB_PORT" --logs "$SP_DIR/logs" --send-every 0.2 --after-every 2 --send-workers 6 "${held[@]}" &
LP=$!
sleep "${SP_WARM_S:-15}"

swap=( "$ROOT/deploy/overlap-swap.sh" --relay "$NAME-relay" --app "$NAME-app" --name "$NAME" --host "$HOST"
       --relay-port "$SP_RELAY_PORT" --app-port "$SP_APP_PORT" --alt-offset "$OFF" --out "$SP_DIR/traefik/$NAME.yml"
       --probe-base "$BASE" )
export CURL_CA_BUNDLE="$CERT" OI_SWAP_LOCK="$SP_DIR/swap.lock"
t0=$(date +%s)
case "$MODE" in
  overlap)
    "${swap[@]}" | tee "$W/swap.txt"; rc=${PIPESTATUS[0]}
    grep -q "overlap: $NAME-relay-next" "$W/swap.txt" || die "overlap-swap did not take the overlap path"
    [ "$rc" = 0 ] || die "overlap-swap rc=$rc";;
  classic)
    printf 'MemAvailable: 1 kB\n' > "$W/meminfo"
    OI_SWAP_MEMINFO="$W/meminfo" "${swap[@]}"; say "overlap-swap (forced classic) rc=$?";;
  no-markout)
    mkdir -p "$SP_DIR/nomark"
    cp "$ROOT"/deploy/*.sh "$ROOT"/deploy/*.py "$SP_DIR/nomark/"
    python3 "$HERE/cut_markout.py" "$ROOT/deploy/overlap-swap.sh" "$SP_DIR/nomark/overlap-swap.sh" \
      || die "could not cut the mark-out"
    swap[0]="$SP_DIR/nomark/overlap-swap.sh"
    say "handover 1 without mark-out: $NAME-relay stays routed beside -next when SIGTERM lands"
    bash "${swap[@]}" | tee "$W/swap.txt"; say "overlap-swap (no mark-out) rc=${PIPESTATUS[0]}"
    grep -q "overlap: $NAME-relay-next" "$W/swap.txt" || die "no-markout swap did not take the overlap path";;
esac
say "swap step took $(( $(date +%s) - t0 )) s"
sleep "${SP_TAIL_S:-15}"
: > "$W/stop"
wait "$LP"; lrc=$?; LP=

python3 - "$W/req.jsonl" <<'EOF'
import collections, json, sys
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
c = collections.Counter((r["kind"], r["status"]) for r in rows)
print("requests by kind/status:", ", ".join(f"{k}/{s}={n}" for (k, s), n in sorted(c.items(), key=str)))
for r in [r for r in rows if r.get("error") or r["status"] != 200][:12]:
    print("  errored:", json.dumps(r)[:300])
EOF
grep -h 'relay_leader \(acquired\|released\)' "$SP_DIR"/logs/*.log | sort
curl -fsS --max-time 5 "http://127.0.0.1:$SP_STUB_PORT/" > "$W/stub.json" || echo '{}' > "$W/stub.json"
hold=()
[ -s "$W/held.txt" ] && hold=(--held "$(sed 's/missing//g; s/,,*/,/g; s/^,//; s/,$//' "$W/held.txt")")
in_img /src/deploy/swap-proof/report.py --mode "$MODE" --logs /w/logs --requests /w/out/req.jsonl \
  --db /w/data/chatterly.db --uncertain-before "$before" --since "$since" --handovers "$handovers" \
  --expect-held "$expect_held" --stub-stats /w/out/stub.json "${hold[@]}"
rc=$?
[ "$lrc" = 0 ] || { say "load driver rc=$lrc"; rc=1; }
say "rc=$rc"
exit "$rc"
