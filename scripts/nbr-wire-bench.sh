#!/usr/bin/env bash
set -uo pipefail

LOCK="${NBR_BENCH_LOCK:-$HOME/oi-tmp/nbr-bench.lock}"
mkdir -p "$(dirname "$LOCK")"

BASELINE=""
OUT_JSON=""
while [ $# -gt 0 ]; do
  case "$1" in
    --baseline) BASELINE="$2"; shift 2 ;;
    --out) OUT_JSON="$2"; shift 2 ;;
    *) echo "usage: $0 [--baseline <wire_bench.json>] [--out <wire_bench.json>]" >&2; exit 2 ;;
  esac
done
if [ -n "$BASELINE" ] && [ ! -f "$BASELINE" ]; then
  echo "baseline not found: $BASELINE" >&2
  exit 2
fi

LOG="$(mktemp -t nbr-wire-bench.XXXXXX.log)"
trap 'rm -f "$LOG"' EXIT

exec 9>"$LOCK"
flock 9

timeout 2700 nice -n 10 slop/run 2026-12-10-nbr-wire-bench --scale small --seed 42 > "$LOG" 2>&1
rc=$?
echo "SLOP_EXIT=$rc"
folder=$(grep -o "folder [^ ]*" "$LOG" | head -1 | cut -d" " -f2)
echo "FOLDER=$folder"
grep -E "\[PASS\]|\[FAIL\]" "$LOG" | tail -n 12

if [ -z "$folder" ] || [ ! -f "$folder/wire_bench.json" ]; then
  tail -n 40 "$LOG" >&2
  [ "$rc" -ne 0 ] && exit "$rc"
  exit 1
fi

[ -n "$OUT_JSON" ] && cp "$folder/wire_bench.json" "$OUT_JSON"
cat "$folder/scoreboard.txt"

if [ -n "$BASELINE" ]; then
  python3 - "$BASELINE" "$folder/wire_bench.json" << 'PY' || exit 1
import json, sys
b = json.load(open(sys.argv[1]))
a = json.load(open(sys.argv[2]))
bt, at = b["totals"], a["totals"]
def row(label, bv, av):
    d = av - bv
    pct = 100.0 * d / bv if bv else 0.0
    print(f"  {label:24s} {bv/1024:8.1f} -> {av/1024:8.1f} KB ({d/1024:+7.1f} KB, {pct:+5.1f}%)")
print("\n=== MEASURED DELTA vs BASELINE ===")
row("TOTAL wire (compressed)", bt["wire_bytes"], at["wire_bytes"])
row("TOTAL raw (uncompressed)", bt["raw_bytes"], at["raw_bytes"])
row("TCP s2c wire", bt["tcp_s2c_bytes"], at["tcp_s2c_bytes"])
row("RELAY+API+SSE+HTML wire", bt["data_wire_bytes"], at["data_wire_bytes"])
row("RELAY+API+SSE+HTML raw", bt["data_raw_bytes"], at["data_raw_bytes"])
for s in ("desktop", "phone"):
    bs, as_ = b["by_session"][s], a["by_session"][s]
    row(f"{s} total wire", bs["wire_bytes"], as_["wire_bytes"])
    row(f"{s} data wire", bs["data_wire_bytes"], as_["data_wire_bytes"])
    print(f"  {s:24s} sse_ms: {bs.get('sse_latencies_ms')} -> {as_.get('sse_latencies_ms')} | errs={len(as_.get('page_errors', []))}")
print("\n=== BY KIND DELTA ===")
for k in sorted(set(b["by_kind"]) | set(a["by_kind"])):
    bv = b["by_kind"].get(k, {}).get("wire_bytes", 0)
    av = a["by_kind"].get(k, {}).get("wire_bytes", 0)
    if bv != av:
        row(f"kind:{k}", bv, av)
print("\n=== TOP ROUTE DELTAS (wire) ===")
br = {r["route"]: r for r in b["top_routes_wire"]}
ar = {r["route"]: r for r in a["top_routes_wire"]}
diffs = []
for rt in set(br) | set(ar):
    bv = br.get(rt, {}).get("wire_bytes", 0)
    av = ar.get(rt, {}).get("wire_bytes", 0)
    if abs(av - bv) >= 512:
        diffs.append((av - bv, bv, av, rt, ar.get(rt, {}).get("encodings", [])))
for d, bv, av, rt, encs in sorted(diffs)[:15]:
    pct = 100.0 * d / bv if bv else 0.0
    print(f"  {bv/1024:7.1f} -> {av/1024:7.1f} KB ({d/1024:+7.1f} KB, {pct:+5.1f}%) {encs} {rt}")
PY
fi

exit "$rc"
