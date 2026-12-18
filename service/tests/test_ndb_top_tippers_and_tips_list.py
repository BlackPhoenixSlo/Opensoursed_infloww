#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os
import sqlite3

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import read_cache  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Fan, Transaction  # noqa: E402

ACCOUNTS = [f"ndb_tip_a{i}" for i in range(1, 13)]
A1 = ACCOUNTS[0]


def _seed() -> None:
    now = datetime(2026, 12, 16, 12, 0, 0)

    async def go():
        async with get_session() as s:
            s.add_all([Account(id=a, nickname=a) for a in ACCOUNTS])
            for a in ACCOUNTS:
                for fid in range(1, 10):
                    s.add(Fan(account_id=a, fan_id=fid, of_username=f"{a}_u{fid}", of_display_name=f"{a}_F{fid}"))
                for i in range(80):
                    s.add(Transaction(
                        account_id=a, fan_id=(i % 9) + 1, kind="ppv_message", status="cleared",
                        amount_cents=1000, net_cents=800, occurred_at=now - timedelta(hours=i),
                        currency="USD", source="ledger",
                    ))
                for i in range(8):
                    s.add(Transaction(
                        account_id=a, fan_id=(i % 5) + 1, kind="tip", status="cleared",
                        amount_cents=500 + i * 100, net_cents=400, occurred_at=now - timedelta(hours=i),
                        currency="USD", source="ledger",
                    ))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()


_seed()


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_top_tippers_and_tips_list_use_covering_kind_index_and_postjoin():
    read_cache.invalidate_all()
    client = _harness.make_client()
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM transactions" in stmt:
            captured.append((stmt, params))

    url = "/admin/top-tippers?from=2026-12-01&to=2026-12-17"
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r1 = client.get(url)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert r1.status_code == 200 and r1.json()["rows"], r1.text
    assert len(captured) == 2, captured
    for stmt, params in captured:
        plan = _plan(stmt, params)
        assert not any("ix_tx_status_occurred" in l for l in plan), plan
        assert any("ix_tx_kind_occ_cov" in l and "COVERING" in l for l in plan), plan
    main_plan = _plan(captured[0][0], captured[0][1])
    fan_idx = next((i for i, l in enumerate(main_plan) if "fans" in l), None)
    gb_idx = next(i for i, l in enumerate(main_plan) if "GROUP BY" in l)
    assert fan_idx is None or fan_idx > gb_idx, f"fans joined before GROUP BY: {main_plan}"

    captured.clear()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        r2 = client.get(url)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert not captured, f"warm top-tippers re-queried transactions: {captured}"

    async def _add_tip():
        async with get_session() as s:
            s.add(Transaction(
                account_id=A1, fan_id=19, kind="tip", status="cleared",
                amount_cents=999_900, net_cents=800_000, occurred_at=datetime(2026, 12, 16, 15, 0, 0),
                currency="USD", source="ledger",
            ))
            await s.commit()

    asyncio.run(_add_tip())
    r3 = client.get(url)
    assert r3.status_code == 200 and r3.json()["rows"][0]["fan_id"] == 19

    captured.clear()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        rt = client.get("/admin/tips-list?from=2026-12-01&to=2026-12-17")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert rt.status_code == 200 and rt.json()["rows"]
    assert len(captured) == 1, captured
    tplan = _plan(captured[0][0], captured[0][1])
    assert not any("ix_tx_status_occurred" in l for l in tplan), tplan
    assert any("ix_tx_kind_occ_cov" in l and "COVERING" in l for l in tplan), tplan
    assert not any("messages" in l or "fans" in l for l in tplan), f"unfiltered tips page joined before LIMIT: {tplan}"

    captured.clear()
    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        rf = client.get(f"/admin/tips-list?from=2026-12-01&to=2026-12-17&fan_query={A1}_F")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert rf.status_code == 200 and rf.json()["rows"], rf.text
    assert all(r["account_id"] == A1 for r in rf.json()["rows"]), rf.json()["rows"]
    assert len(captured) == 1, captured
    fplan = _plan(captured[0][0], captured[0][1])
    assert any("ix_tx_kind_occ_cov" in l and "COVERING" in l for l in fplan), fplan
    m_line = next(l for l in fplan if "messages" in l)
    f_line = next(l for l in fplan if "fans" in l)
    assert m_line.startswith("SEARCH") and "account_id=? AND fan_id=? AND message_id=?" in m_line, fplan
    assert f_line.startswith("SEARCH") and "account_id=? AND fan_id=?" in f_line, fplan
    ob_idx = next(i for i, l in enumerate(fplan) if "ORDER BY" in l)
    assert ob_idx > fplan.index(m_line) and ob_idx > fplan.index(f_line), f"filtered tips sorted before join: {fplan}"


def case_top_tippers_cache_ignores_non_identity_fan_writes():
    read_cache.invalidate_all()
    client = _harness.make_client()
    url = "/admin/top-tippers?from=2026-12-01&to=2026-12-17"
    assert client.get(url).status_code == 200

    async def _touch(**vals):
        async with get_session() as s:
            fan = await s.get(Fan, (A1, 1))
            for k, v in vals.items():
                setattr(fan, k, v)
            await s.commit()

    def _queries() -> int:
        n = []
        cap = lambda _c, _cu, stmt, *_a: n.append(stmt) if "FROM transactions" in stmt else None
        event.listen(engine.sync_engine, "before_cursor_execute", cap)
        try:
            r = client.get(url)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", cap)
        assert r.status_code == 200, r.text
        return len(n)

    asyncio.run(_touch(notes="inbound dm", last_message_at=datetime(2026, 12, 16, 16, 0, 0)))
    assert _queries() == 0
    asyncio.run(_touch(of_display_name="Renamed"))
    assert _queries() == 0


_harness.run(
    case_top_tippers_and_tips_list_use_covering_kind_index_and_postjoin,
    case_top_tippers_cache_ignores_non_identity_fan_writes,
)
