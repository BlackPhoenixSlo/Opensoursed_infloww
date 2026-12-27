#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio
import random
import sqlite3
from datetime import datetime, timedelta

from sqlalchemy import event, insert

import messages_query
from attribution import mass_placeholder_message_id
from db.engine import engine, get_session, init_db, optimize
from db.models import Account, Employee, Fan, MassRun, Message

ACCTS = [f"ndb2_page_{i}" for i in range(3)]
RUNS, FANS = 240, 40
NOW = datetime.utcnow().replace(microsecond=0)
START = NOW - timedelta(days=365)
FILTERS = {"status": "all", "type_": "all", "direction": "out", "fan_query": None, "fan_id": None, "employee_id": None}
rows: list[dict] = []


async def _fill() -> None:
    rnd = random.Random(7)
    await init_db()
    runs = []
    for i in range(RUNS):
        run = {"id": i + 1, "account_id": ACCTS[i % 3], "status": "ok", "started_at": NOW - timedelta(hours=30 * i)}
        runs.append(run)
        steps = [None] if i % 4 else [None, 1, 2] if i % 8 else [1, 2]
        for fan in range(FANS):
            for step in steps:
                rows.append({
                    "account_id": run["account_id"], "fan_id": fan + 1, "message_id": len(rows) + 1,
                    "direction": "out", "mass_run_id": run["id"], "funnel_step": step, "body": f"run {i}",
                    "price_cents": 900 if step or i % 3 == 0 else 0, "sent_by_employee_id": 1 if i % 40 == 5 else None,
                    "created_at": run["started_at"] + timedelta(seconds=fan, days=(step or 0) * rnd.choice((1, 9))),
                })
    for i in range(12_000):
        rows.append({
            "account_id": ACCTS[i % 3], "fan_id": i % 37 + 1, "message_id": len(rows) + 1,
            "direction": "in" if i % 5 else "out", "mass_run_id": None, "funnel_step": None, "body": f"line {i}",
            "price_cents": 0 if i % 7 else 500, "sent_by_employee_id": 1 if i % 10 == 0 else None,
            "created_at": NOW - timedelta(minutes=40 * (i // 4)),
        })
    async with get_session() as s:
        s.add_all(Account(id=a, nickname=a) for a in ACCTS)
        s.add(Employee(id=1, display_name="Kim"))
        await s.flush()
        s.add_all(Fan(account_id=a, fan_id=f + 1, of_username=f"u{f}", of_display_name=f"U{f}") for a in ACCTS for f in range(FANS))
        await s.execute(insert(MassRun), runs)
        await s.execute(insert(Message), rows)
        await s.commit()
    await optimize()


def _steps(call):
    seen: list[tuple[str, tuple]] = []

    def grab(_c, _cur, sql, params, _ctx, _many):
        if "messages" in sql:
            seen.append((sql, params))

    event.listen(engine.sync_engine, "before_cursor_execute", grab)
    try:
        got = asyncio.run(call())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", grab)
    steps = 0

    def tick():
        nonlocal steps
        steps += 100

    c = sqlite3.connect(str(_harness.DB_PATH))
    c.set_progress_handler(tick, 100)
    for sql, params in seen:
        c.execute(sql, params).fetchall()
    c.close()
    return got, steps


async def _mass(limit: int, before=None, type_: str = "all", employee_id=None, accts=None, end=None):
    async with get_session() as s:
        got = await messages_query._collapsed_mass_rows(
            s=s, start=START, end=end or NOW, account_ids=accts, employee_id=employee_id, type_=type_,
            before=before, limit=limit)
    return [(r["sent_at"], r["message_id"]) for r in got]


def _mass_expected(limit: int, before=None, type_: str = "all", employee_id=None, accts=None, end=None):
    runs: dict[int, list[dict]] = {}
    for r in rows:
        if r["mass_run_id"] is not None and (accts is None or r["account_id"] in accts):
            runs.setdefault(r["mass_run_id"], []).append(r)
    out = []
    for rid, sent in runs.items():
        if not any(START <= r["created_at"] <= (end or NOW) and (employee_id is None or r["sent_by_employee_id"] == employee_id)
                   and (type_ == "all" or (r["price_cents"] > 0) == (type_ == "paid")) for r in sent):
            continue
        main = [r["created_at"] for r in sent if r["funnel_step"] is None] or [r["created_at"] for r in sent]
        key = max(main), mass_placeholder_message_id(rid)
        if before is None or key < before:
            out.append(key)
    return [(at.isoformat(), mid) for at, mid in sorted(out, reverse=True)[:limit]]


def case_mass_pages_equal_brute_force() -> None:
    walk = messages_query._WALK_ROWS_PER_RUN
    checked = 0
    try:
        for rows_per_run in (1, walk):
            messages_query._WALK_ROWS_PER_RUN = rows_per_run
            for want in ({}, {"type_": "paid"}, {"type_": "free"}, {"employee_id": 1}, {"employee_id": 99},
                         {"accts": ACCTS[:1]}, {"accts": ACCTS[1:], "type_": "paid"},
                         {"end": NOW - timedelta(days=40)}):
                before = None
                for _ in range(4):
                    got = asyncio.run(_mass(17, before, **want))
                    assert got == _mass_expected(17, before, **want), (rows_per_run, want, before)
                    checked += len(got)
                    if len(got) < 17:
                        break
                    before = datetime.fromisoformat(got[-1][0]), got[-1][1]
    finally:
        messages_query._WALK_ROWS_PER_RUN = walk
    assert checked > 500, checked


async def _list(accounts, limit=50, before=None, **over):
    q = messages_query._page_query(
        accounts=accounts, start=START, end=NOW, limit=limit, skip_mass=True, before=before, before_id=None,
        **{**FILTERS, **over})
    async with get_session() as s:
        return [(r.created_at, r.message_id, r.of_username, r.employee_name) for r in (await s.execute(q)).all()]


def case_list_pages_equal_brute_force() -> None:
    for want, keep in (
        ({}, lambda r: r["direction"] == "out"),
        ({"direction": "any"}, lambda r: True),
        ({"direction": "in", "type_": "paid"}, lambda r: r["direction"] == "in" and r["price_cents"] > 0),
        ({"fan_query": "U7"}, lambda r: r["direction"] == "out" and r["fan_id"] == 8),
        ({"employee_id": 1}, lambda r: r["direction"] == "out" and r["sent_by_employee_id"] == 1),
    ):
        full = sorted(((r["created_at"], r["message_id"], f"u{r['fan_id'] - 1}", "Kim" if r["sent_by_employee_id"] else None)
                       for r in rows if r["mass_run_id"] is None and r["created_at"] >= START and keep(r)), reverse=True)
        assert len(full) > 60, (want, len(full))
        first = asyncio.run(_list(ACCTS, **want))
        assert first == full[:50], (want, first[:3], full[:3])
        assert asyncio.run(_list(ACCTS, before=first[-1][:2], **want)) == full[50:100], want


def case_pages_work_with_700_creators() -> None:
    many = [a for real in ACCTS for a in (real, *(f"{real}_{i:03d}" for i in range(233)))]
    for direction in ("out", "any"):
        got = asyncio.run(_list(many, direction=direction))
        assert len(got) == 50 and got == asyncio.run(_list(ACCTS, direction=direction)), direction
    for want in ({}, {"employee_id": 1}):
        assert asyncio.run(_mass(17, accts=many, **want)) == _mass_expected(17, **want), want


async def _first_list_page():
    return await _list(ACCTS)


async def _first_mass_page():
    return await _mass(20)


def case_first_pages_stop_early() -> None:
    page, steps = _steps(_first_list_page)
    print("list", steps, "VM steps")
    assert len(page) == 50 and steps < 25_000, steps
    page, steps = _steps(_first_mass_page)
    print("mass", steps, "VM steps")
    assert len(page) == 20 and steps < 600_000, steps


def main() -> int:
    asyncio.run(_fill())
    for case in (case_mass_pages_equal_brute_force, case_list_pages_equal_brute_force, case_pages_work_with_700_creators,
                 case_first_pages_stop_early):
        case()
        print(f"[ok] {case.__name__}")
    print("all cases passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
