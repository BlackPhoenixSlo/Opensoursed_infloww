from __future__ import annotations

from pathlib import Path

from slop.lib import heavy_session as hs
from slop.lib.cli import load


def _row(act, long=(), event=None, **kw):
    return {"split": "low-end", "act": act, "long": [{"ms": m, "blocking": max(0, m - 50), "scripts": []} for m in long],
            "event": {"ms": event} if event else None, "err": None, **kw}


def test_board_ranks_by_the_worst_frame_or_press():
    rows = [_row("type", event=300), _row("load", long=(120, 260)), _row("load", long=(140,)), _row("idle")]
    got = hs.board(rows)
    assert [(b["act"], b["worst"], b["event"], b["frames"], b["n"]) for b in got] == [
        ("type", 0, 300, 0, 1), ("load", 260, 0, 3, 2), ("idle", 0, 0, 0, 1)]


def test_calls_add_up_and_costs_are_medians():
    rows = [_row("open", calls={"find": 2}), _row("open", calls={"find": 3}), _row("type", calls={"hashKey": 7})]
    text = "\n".join(hs.calls_table(rows))
    assert [ln.split() for ln in text.splitlines() if ln.endswith("  open")][0][0] == "5"
    cost = lambda ms: {"layouts": 1, "layout_s": ms / 1000, "style_s": 0, "script_s": 0, "task_s": 0}  # noqa: E731
    line = hs.cost_table([_row("open", cost=cost(m)) for m in (1, 9, 4)])[1].split()
    assert (line[1], line[5], line[-1]) == ("4.0", "3", "open")


def test_the_scenario_loads():
    assert load(Path(__file__).parents[1] / "scenarios" / "2026-12-30-heavy-session-bench.py").UI
