#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
import httpx  # noqa: E402
from sqlalchemy import delete, event as sa_event, select, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402, F401
import diag_api  # noqa: E402
import employees  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Employee, PerfEventRow  # noqa: E402
_sql: list[tuple[str, tuple]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _write(*stmts):
    async def go():
        async with get_session() as s:
            for st in stmts:
                await s.execute(st)
    asyncio.run(go())


def _add(*rows):
    async def go():
        async with get_session() as s:
            for row in rows:
                s.add(row)
                await s.flush()
    asyncio.run(go())


import _clock_fixtures as clock_fx  # noqa: E402

IDS = clock_fx.IDS
CHATTER_A = fx.login_chatter("chatter_a")
OWNER_A = fx.login_owner("agency_a_owner")
asyncio.run(employees.get_or_create_mirror_employee(
    IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color=None))


def _ingest(body: dict, client) -> tuple[dict, list[str]]:
    _sql.clear()
    r = client.post("/admin/perflog/ingest", json=body)
    assert r.status_code == 200, r.text
    return r.json(), [q for q, _ in _sql if "perf_events" in q or "employees.chatter_id = ?" in q]


def _perf(doc: str, *seqs: int, client=CHATTER_A, principal: str | None = None) -> tuple[dict, list[str]]:
    events = [{"v": 2, "kind": "chat.list", "opId": f"chat.list:{n}:a1", "phase": "requested",
               "ts": 1_765_000_000_000 + n, "seq": n} for n in seqs]
    return _ingest({"tabId": doc, "docId": doc, "principal": principal or f"c:{IDS['chatter_a']}",
                    "sentAt": int(time.time() * 1000), "events": events}, client)


def _perf_legacy(doc: str, *seqs: int) -> tuple[dict, list[str]]:
    return _ingest({"tabId": doc, "events": [
        {"opId": f"chat.list:{n}:a1", "kind": "chat.list", "phase": "requested", "ts": 1_765_000_000_000 + n,
         "tabId": doc, "meta": {"docId": doc, "seq": n}} for n in seqs]}, CHATTER_A)


def _counts(out: dict) -> tuple[int, int, int]:
    return out["accepted"], out["dup"], out["rejected"]


def case_perflog_batch_is_one_insert_and_the_sender_is_looked_up_once():
    doc = str(uuid.uuid4())
    _perf(doc, 0)
    out, seen = _perf(doc, 1, 2)
    assert _counts(out) == (2, 0, 0)
    assert len(seen) == 1 and seen[0].startswith("INSERT INTO perf_events"), seen


def case_resent_perflog_batch_takes_no_write_lock_and_answers_the_same():
    doc = str(uuid.uuid4())
    _perf(doc, 0, 1)
    out, seen = _perf(doc, 0, 1)
    assert _counts(out) == (0, 2, 0)
    assert len(seen) == 1 and seen[0].startswith("SELECT"), seen
    out, seen = _perf(doc, 0, 1, client=OWNER_A, principal=f"u:{IDS['agency_a_owner']}")
    assert _counts(out) == (0, 0, 2)
    assert not any(q.startswith("INSERT") for q in seen), seen
    assert _counts(_perf(doc, 1, 2)[0]) == (1, 1, 0)

    old = str(uuid.uuid4())
    assert _perf_legacy(old, 0, 1)[0] == {"ok": True, "inserted": 2, "dup": 0}
    out, seen = _perf_legacy(old, 0, 1)
    assert out == {"ok": True, "inserted": 0, "dup": 2}
    assert not any(q.startswith("INSERT") for q in seen), seen


def case_the_same_batch_sent_twice_at_once_is_one_insert():
    doc = str(uuid.uuid4())
    body = {"tabId": doc, "docId": doc, "principal": f"c:{IDS['chatter_a']}", "sentAt": int(time.time() * 1000),
            "events": [{"v": 2, "kind": "chat.list", "opId": "chat.list:1:a1", "phase": "requested",
                        "ts": 1_765_000_000_001, "seq": 1}]}

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://testserver",
                                     cookies=dict(CHATTER_A.cookies)) as c:
            return await asyncio.gather(*(c.post("/admin/perflog/ingest", json=body) for _ in range(3)))
    _sql.clear()
    out = [r.json() for r in asyncio.run(go())]
    assert sorted(_counts(o) for o in out) == [(0, 1, 0), (0, 1, 0), (1, 0, 0)], out
    assert sum(q.startswith("INSERT INTO perf_events") for q, _ in _sql) == 1


def case_resent_perflog_rows_that_were_pruned_are_stored_again():
    doc = str(uuid.uuid4())
    _perf(doc, 0, 1)
    _write(delete(PerfEventRow).where(PerfEventRow.doc_id == doc, PerfEventRow.seq == 0))
    assert _counts(_perf(doc, 0, 1)[0]) == (1, 1, 0)


def case_perflog_memory_stays_bounded():
    saved = diag_api._PERFLOG_SENT_MAX
    diag_api._PERFLOG_SENT_MAX = 3
    try:
        _perf(str(uuid.uuid4()), *range(5))
        assert len(diag_api._perflog_sent) == 3, len(diag_api._perflog_sent)
    finally:
        diag_api._PERFLOG_SENT_MAX = saved


def _sender(doc: str) -> int | None:
    async def go():
        async with get_session() as s:
            return (await s.execute(select(PerfEventRow.employee_id).where(PerfEventRow.doc_id == doc))).scalar_one()
    return asyncio.run(go())


def case_perflog_sender_follows_a_replaced_mirror_employee():
    before, after = str(uuid.uuid4()), str(uuid.uuid4())
    _perf(before, 0)
    old = _sender(before)
    assert old is not None
    _write(update(Employee).where(Employee.id == old).values(chatter_id=None))
    _add(Employee(display_name="new", user_id=IDS["agency_a_owner"], chatter_id=IDS["chatter_a"]))
    _perf(after, 0)
    assert _sender(after) not in (None, old)


_harness.run()
