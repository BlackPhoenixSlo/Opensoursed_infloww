from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "swap-proof"))
import report  # noqa: E402


def line(ts: str, what: str, boot: str) -> str:
    return f"2026-12-15 {ts},000 INFO relay-leader: relay_leader {what} pid=7 host=h boot_id={boot}"


def logs(tmp_path, files: dict[str, list[str]]) -> Path:
    d = tmp_path / "logs"
    d.mkdir(parents=True)
    for name, rows in files.items():
        (d / name).write_text("\n".join(["2026-12-15 04:00:00,000 INFO uvicorn: noise"] + rows) + "\n")
    return d


def test_seamless_overlapping_leaders_count_double_ticks(tmp_path):
    d = logs(tmp_path, {
        "a.log": [line("04:00:01", "acquired", "A"), line("04:00:10", "released", "A")],
        "b.log": [line("04:00:05", "waiting for /x", "B"), line("04:00:06", "acquired", "B")],
    })
    assert report.double_ticks(report.leader_intervals(d)) > 0


def test_seamless_leader_without_release_stays_open_to_end(tmp_path):
    d = logs(tmp_path, {
        "a.log": [line("04:00:01", "acquired", "A")],
        "b.log": [line("04:00:20", "acquired", "B"), line("04:00:30", "released", "B")],
    })
    assert report.double_ticks(report.leader_intervals(d)) == 1


def test_seamless_clean_handover_has_no_double_ticks(tmp_path):
    d = logs(tmp_path, {
        "a.log": [line("04:00:01", "acquired", "A"), line("04:00:10", "released", "A")],
        "b.log": [line("04:00:05", "waiting for /x", "B"), line("04:00:10", "acquired", "B"),
                  line("04:00:40", "released", "B")],
        "c.log": [line("04:00:41", "acquired", "C")],
    })
    iv = report.leader_intervals(d)
    assert len(iv) == 3
    assert report.double_ticks(iv) == 0


def test_seamless_failed_requests_and_503s_are_errored(tmp_path):
    p = tmp_path / "req.jsonl"
    rows = [
        {"kind": "inbox", "status": 200},
        {"kind": "page", "status": 307},
        {"kind": "send", "status": 503, "body": "writes_paused", "via": "traefik"},
        {"kind": "term", "status": 503, "body": "writes_paused", "via": "direct"},
        {"kind": "inbox", "status": 502},
        {"kind": "page", "status": None, "error": "ConnectionResetError"},
        {"kind": "inbox", "status": 401},
        {"kind": "send", "status": 200, "anchor": "s1"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = report.request_errors(p)
    assert got["errored"] == 6
    assert got["writes_paused"] == 2
    assert got["routed_writes_paused"] == 1
    assert got["total"] == 8
    assert got["kinds"] == {"inbox": 3, "page": 2, "send": 2, "term": 1}
    assert got["ok_ops"] == [report.op_of("s1")]


def test_seamless_repeat_acquire_keeps_every_interval(tmp_path):
    d = logs(tmp_path, {"a.log": [line("04:00:01", "acquired", "A"), line("04:00:05", "released", "A"),
                                  line("04:00:09", "acquired", "A"), line("04:00:12", "released", "A")]})
    assert [(b, e - s) for b, s, e in report.leader_intervals(d)] == [("A", 4.0), ("A", 3.0)]


def tick(ts: str, boot: str, task: str, gated: int) -> str:
    return f"2026-12-15 {ts},000 INFO sp: sp_tick boot_id={boot} gated={gated} task={task}"


def test_seamless_gated_loop_tick_outside_its_leader_interval_is_double(tmp_path):
    d = logs(tmp_path, {
        "a.log": [line("04:00:01", "acquired", "A"), tick("04:00:02", "A", "pump-supervisor", 1),
                  line("04:00:10", "released", "A")],
        "b.log": [tick("04:00:04", "B", "pump-supervisor", 0), tick("04:00:05", "B", "uvicorn-ish", 0),
                  line("04:00:10", "acquired", "B"), tick("04:00:11", "B", "pump-supervisor", 1)],
    })
    iv, tk = report.leader_intervals(d), report.ticks(d)
    assert report.double_ticks(iv) == 0
    assert report.stray_ticks(iv, tk) == 1
    assert report.gated_ticks(tk) == {"A": 1, "B": 1}


def test_seamless_uncertain_delta_from_readonly_db(tmp_path):
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE send_ops (op_id TEXT, state TEXT)")
    con.executemany("INSERT INTO send_ops VALUES (?, ?)", [("a", "uncertain"), ("b", "sent")])
    con.commit()
    before = report.uncertain_count(db)
    con.execute("INSERT INTO send_ops VALUES ('c', 'uncertain')")
    con.commit()
    con.close()
    assert before == 1
    assert report.uncertain_count(db) - before == 1
    assert report.op_states(db, ["b", "c", "zz"]) == {"b": "sent", "c": "uncertain", "zz": None}


def stack(tmp_path, rows, sent=("h1", "h2", "s1")):
    d = logs(tmp_path, {
        "a.log": [line("04:00:01", "acquired", "A"), tick("04:00:02", "A", "pump-supervisor", 1),
                  line("04:00:10", "released", "A")],
        "b.log": [line("04:00:10", "acquired", "B"), tick("04:00:12", "B", "pump-supervisor", 1)],
    })
    req = tmp_path / "req.jsonl"
    req.write_text("".join(json.dumps(r) + "\n" for r in rows))
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE send_ops (op_id TEXT, state TEXT)")
    con.executemany("INSERT INTO send_ops VALUES (?, 'sent')", [(report.op_of(o),) for o in sent])
    con.commit()
    con.close()
    since = str(report._ts("2026-12-15 04:00:05,000"))
    return ["--logs", str(d), "--requests", str(req), "--db", str(db), "--uncertain-before", "0", "--since", since]


GOOD = [{"kind": "inbox", "status": 200}, {"kind": "page", "status": 200}, {"kind": "send", "status": 200, "anchor": "s1"}]


def test_seamless_summary_line_and_exit(tmp_path, capsys):
    a = stack(tmp_path, GOOD)
    rc = report.main(a + ["--handovers", "1", "--held", "h1,h2", "--expect-held", "2"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "errored=0 double_ticks=0 uncertain_delta=0" in out
    assert report.main(a + ["--handovers", "1", "--held", "h1,h3", "--expect-held", "2"]) != 0
    assert report.main(a + ["--handovers", "1", "--held", "h1", "--expect-held", "2"]) != 0
    assert report.main(a + ["--handovers", "2", "--held", "h1,h2", "--expect-held", "2"]) != 0


def test_seamless_empty_or_partial_load_fails(tmp_path):
    assert report.main(stack(tmp_path / "a", []) + ["--handovers", "1"]) != 0
    assert report.main(stack(tmp_path / "b", GOOD[:2]) + ["--handovers", "1"]) != 0


def test_seamless_ok_send_not_sent_in_ledger_fails(tmp_path):
    rows = GOOD + [{"kind": "send", "status": 200, "anchor": "s2"}]
    assert report.main(stack(tmp_path, rows) + ["--handovers", "1"]) != 0


def test_seamless_controls_pass_only_on_their_failure(tmp_path):
    paused = {"kind": "send", "status": 503, "body": "writes_paused", "via": "traefik"}
    direct = {**paused, "via": "direct"}
    bad = {"kind": "inbox", "status": 502}
    assert report.main(stack(tmp_path / "a", GOOD + [bad]) + ["--mode", "classic", "--handovers", "1"]) == 0
    assert report.main(stack(tmp_path / "b", GOOD) + ["--mode", "classic", "--handovers", "1"]) != 0
    assert report.main(stack(tmp_path / "c", GOOD + [paused]) + ["--mode", "no-markout", "--handovers", "1"]) == 0
    assert report.main(stack(tmp_path / "d", GOOD + [direct, bad]) + ["--mode", "no-markout", "--handovers", "1"]) != 0


def test_seamless_ungated_protected_loop_and_duplicate_stub_delivery_fail(tmp_path):
    d = logs(tmp_path / "u", {
        "a.log": [line("04:00:01", "acquired", "A"), tick("04:00:02", "A", "pump-supervisor", 1),
                  tick("04:00:03", "A", "automation-exec", 0), line("04:00:10", "released", "A")],
        "b.log": [line("04:00:10", "acquired", "B"), tick("04:00:12", "B", "pump-supervisor", 1),
                  tick("04:00:13", "B", "automation-exec", 0)],
    })
    iv, tk = report.leader_intervals(d), report.ticks(d)
    assert report.stray_ticks(iv, tk) == 2

    a = stack(tmp_path / "s", GOOD)
    stub = tmp_path / "stub.json"
    stub.write_text(json.dumps({"sends": 3, "ops": {"s1": 1, "h1": 1, "h2": 1}}))
    assert report.main(a + ["--handovers", "1", "--held", "h1,h2", "--expect-held", "2", "--stub-stats", str(stub)]) == 0
    stub.write_text(json.dumps({"sends": 4, "ops": {"s1": 2, "h1": 1, "h2": 1}}))
    assert report.main(a + ["--handovers", "1", "--held", "h1,h2", "--expect-held", "2", "--stub-stats", str(stub)]) != 0
    stub.write_text(json.dumps({"sends": 2, "ops": {"s1": 1, "h1": 1}}))
    assert report.main(a + ["--handovers", "1", "--held", "h1,h2", "--expect-held", "2", "--stub-stats", str(stub)]) != 0


def test_seamless_cut_markout_patches_real_overlap_swap(tmp_path):
    import subprocess
    out = tmp_path / "overlap-swap.sh"
    p = subprocess.run([sys.executable, str(ROOT / "deploy/swap-proof/cut_markout.py"),
                        str(ROOT / "deploy/overlap-swap.sh"), str(out)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    text = out.read_text()
    assert 'render relay-alt,app-alt || drop_temp "mark-out of $RELAY/$APP failed" 1' not in text
    assert 'predrain "$RELAY" || keep_temp "predrain of $RELAY did not finish"' in text


def test_seamless_tickless_leader_boot_counts_only_inside_the_load_window(tmp_path, capsys):
    def run(at: str, gone: str, sub: str) -> str:
        a = stack(tmp_path / sub, GOOD)
        (Path(a[1]) / "z.log").write_text("\n".join([line(at, "acquired", "Z"), line(gone, "released", "Z")]) + "\n")
        report.main(a + ["--handovers", "1"])
        return capsys.readouterr().out
    assert "verdict=pass" in run("04:00:00", "04:00:01", "pre")
    assert "leader boot(s) without gated ticks: Z" in run("04:00:06", "04:00:07", "in")
