from __future__ import annotations

import argparse
import collections
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

STAMP = r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) "
LEADER = re.compile(STAMP + r".*relay_leader (acquired|released) .*boot_id=(\S+)")
TICK = re.compile(STAMP + r".*sp_tick boot_id=(\S+) gated=([01]) task=(\S+)")
SENDS = ("send", "held1", "held2", "out1", "out2")
PROTECTED_TASKS = frozenset({
    "pump-supervisor", "automation-exec", "tx-ingest-supervisor", "tx-ingest-fast-poll",
    "vault-sweep", "sqlite-optimize", "wal-trim", "proxy-rebalance",
    "account-purge-resume", "fanvue-webhook-replay",
})
PROTECTED_PREFIXES = ("ws-pump-",)
SERVICE = Path(__file__).resolve().parents[2] / "service"


def op_of(anchor: str) -> str:
    if str(SERVICE) not in sys.path:
        sys.path.insert(0, str(SERVICE))
    import send_ops
    return send_ops.op_id("privacy", "10000001", "composer", "10000002", anchor)


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S,%f").timestamp()


def _lines(log_dir: Path):
    for f in sorted(Path(log_dir).glob("*.log")):
        yield from f.read_text(errors="replace").splitlines()


def leader_intervals(log_dir: Path) -> list[tuple[str, float, float]]:
    out: list[list] = []
    open_: dict[str, list] = {}
    for raw in _lines(log_dir):
        if m := LEADER.match(raw):
            t, what, boot = _ts(m.group(1)), m.group(2), m.group(3)
            if what == "acquired":
                open_[boot] = [boot, t, float("inf")]
                out.append(open_[boot])
            elif boot in open_:
                open_.pop(boot)[2] = t
    return sorted((tuple(x) for x in out), key=lambda x: x[1])


def ticks(log_dir: Path) -> list[tuple[float, str, bool, str]]:
    return [(_ts(m.group(1)), m.group(2), m.group(3) == "1", m.group(4))
            for raw in _lines(log_dir) if (m := TICK.match(raw))]


def double_ticks(intervals: list[tuple[str, float, float]]) -> int:
    iv = sorted(intervals, key=lambda x: x[1])
    return sum(1 for i, (_, _, end) in enumerate(iv) for _, start, _ in iv[i + 1:] if start < end)


def _is_protected(name: str, observed_gated: set[str]) -> bool:
    return name in observed_gated or name in PROTECTED_TASKS or name.startswith(PROTECTED_PREFIXES)


def stray_ticks(intervals, tk) -> int:
    gated = {name for _, _, g, name in tk if g}
    own = collections.defaultdict(list)
    for boot, s, e in intervals:
        own[boot].append((s, e))
    return sum(
        1 for t, boot, g, name in tk
        if _is_protected(name, gated) and (not g or not any(s <= t <= e for s, e in own[boot]))
    )


def gated_ticks(tk) -> dict[str, int]:
    return dict(collections.Counter(boot for _, boot, g, _ in tk if g))


def request_errors(path: Path) -> dict:
    total = errored = paused = routed = 0
    kinds: collections.Counter = collections.Counter()
    ok_ops: list[str] = []
    ok_anchors: list[str] = []
    for raw in Path(path).read_text().splitlines():
        if not raw.strip():
            continue
        r = json.loads(raw)
        total += 1
        kinds[r["kind"]] += 1
        status = r.get("status")
        if r.get("error") or status != 200:
            errored += 1
        elif r.get("anchor") and r["kind"] in SENDS:
            ok_ops.append(op_of(r["anchor"]))
            ok_anchors.append(r["anchor"])
        if status == 503 and "writes_paused" in (r.get("body") or ""):
            paused += 1
            routed += r.get("via") != "direct"
    return {"total": total, "errored": errored, "writes_paused": paused, "routed_writes_paused": routed,
            "kinds": dict(kinds), "ok_ops": ok_ops, "ok_anchors": ok_anchors}


def _ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)


def uncertain_count(db: Path) -> int:
    with _ro(db) as con:
        return con.execute("SELECT COUNT(*) FROM send_ops WHERE state = 'uncertain'").fetchone()[0]


def op_states(db: Path, ops: list[str]) -> dict[str, str | None]:
    got: dict[str, str] = {}
    with _ro(db) as con:
        for i in range(0, len(ops), 500):
            part = ops[i:i + 500]
            got.update(con.execute(f"SELECT op_id, state FROM send_ops WHERE op_id IN ({','.join('?' * len(part))})",
                                   part).fetchall())
    return {op: got.get(op) for op in ops}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--logs", required=True)
    p.add_argument("--requests", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("--uncertain-before", type=int, required=True)
    p.add_argument("--since", type=float, required=True)
    p.add_argument("--handovers", type=int, required=True)
    p.add_argument("--mode", choices=("overlap", "classic", "no-markout"), default="overlap")
    p.add_argument("--held", default="")
    p.add_argument("--expect-held", type=int, default=0)
    p.add_argument("--kinds", default="inbox,page,send")
    p.add_argument("--stub-stats")
    a = p.parse_args(argv)
    req = request_errors(Path(a.requests))
    iv, tk = leader_intervals(Path(a.logs)), ticks(Path(a.logs))
    dt = double_ticks(iv) + stray_ticks(iv, tk)
    per_boot = gated_ticks(tk)
    delta = uncertain_count(Path(a.db)) - a.uncertain_before
    held_anchors = [h for h in a.held.split(",") if h]
    held_ops = [op_of(h) for h in held_anchors]
    held = op_states(Path(a.db), held_ops)
    sends = op_states(Path(a.db), req["ok_ops"])
    not_sent = sorted(op for op, st in sends.items() if st != "sent")
    handovers = sum(1 for _, s, _ in iv if s >= a.since)

    problems = [f"no {k} requests" for k in a.kinds.split(",") if not req["kinds"].get(k)]
    if not iv:
        problems.append("no relay_leader lines in the relay logs")
    if not per_boot:
        problems.append("no leader-gated loop tick observed")
    if a.mode == "overlap":
        missing_boot_ticks = sorted({b for b, _, e in iv if e >= a.since} - set(per_boot))
        if missing_boot_ticks:
            problems.append(f"leader boot(s) without gated ticks: {','.join(b[:8] for b in missing_boot_ticks)}")
    if handovers != a.handovers:
        problems.append(f"{handovers} leader acquisitions since load start, expected {a.handovers}")
    if len(set(held_ops)) != a.expect_held:
        problems.append(f"{len(set(held_ops))} distinct held sends, expected {a.expect_held}")
    problems += [f"held {op} ended {st}" for op, st in held.items() if st != "sent"]
    if not_sent:
        problems.append(f"{len(not_sent)} sends answered 200 but not sent in the ledger: {','.join(not_sent[:3])}")
    if a.stub_stats:
        stub_ops = (json.loads(Path(a.stub_stats).read_text()) or {}).get("ops") or {}
        dupes = sorted(k for k, c in stub_ops.items() if c > 1)
        if dupes:
            problems.append(f"{len(dupes)} duplicate upstream deliveries at stub: {','.join(dupes[:3])}")
        expected_anchors = set(req["ok_anchors"]) | set(held_anchors)
        bad_delivery = sorted(an for an in expected_anchors if stub_ops.get(an, 0) != 1)
        if bad_delivery:
            problems.append(f"{len(bad_delivery)} sends did not deliver once at stub: {','.join(bad_delivery[:3])}")

    print(f"requests={req['total']} kinds={','.join(f'{k}:{n}' for k, n in sorted(req['kinds'].items()))} "
          f"writes_paused={req['writes_paused']} routed_writes_paused={req['routed_writes_paused']} "
          f"leaders={len(iv)} handovers={handovers} gated_ticks={','.join(f'{b[:8]}:{n}' for b, n in per_boot.items())} "
          f"sends_sent={len(sends) - len(not_sent)}/{len(sends)} "
          f"held={','.join(f'{k[:12]}:{v}' for k, v in held.items()) or '-'}")
    for x in problems:
        print(f"problem: {x}")
    print(f"errored={req['errored']} double_ticks={dt} uncertain_delta={delta}")
    if a.mode == "overlap":
        ok = req["errored"] == 0 and dt == 0 and delta == 0
    elif a.mode == "classic":
        ok = req["errored"] > 0
    else:
        ok = req["routed_writes_paused"] > 0
    ok = ok and not problems
    print(f"verdict={'pass' if ok else 'fail'} mode={a.mode}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
