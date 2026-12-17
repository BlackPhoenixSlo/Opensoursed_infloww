#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402

from sqlalchemy import delete, event, func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import cell_activity  # noqa: E402
import cell_mode  # noqa: E402
import diag_api  # noqa: E402
import server  # noqa: E402,F401 — mounts the routes
from db.engine import engine, get_session  # noqa: E402
from db.models import Action, PerfEventRow  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
CHATTER_A = fx.login_chatter("chatter_a")
OWNER_A = fx.login_owner("agency_a_owner")
P_CHATTER = f"c:{IDS['chatter_a']}"
P_OWNER = f"u:{IDS['agency_a_owner']}"
TAB = "0f8e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
db_engine = sys.modules["db.engine"]
asyncio.run(db_engine.init_db())


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


CLOCK = Clock()
diag_api._perflog_clock = CLOCK
cell_activity.placement_data_cells = lambda: ["s01", "s02"]


def _reset() -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(PerfEventRow))
            await s.execute(delete(Action))
            await s.commit()
    asyncio.run(go())
    diag_api._perflog_buckets.reset()
    CLOCK.t += 10_000


def _count() -> int:
    async def go():
        async with get_session() as s:
            return (await s.execute(select(func.count()).select_from(PerfEventRow))).scalar_one()
    return asyncio.run(go())


def _rows() -> list[PerfEventRow]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(PerfEventRow).order_by(PerfEventRow.id))).scalars())
    return asyncio.run(go())


def _b36(n: int) -> str:
    out = ""
    while n:
        n, d = divmod(n, 36)
        out = "0123456789abcdefghijklmnopqrstuvwxyz"[d] + out
    return out


BUILD = _b36(int(time.time() * 1000) - 86_400_000)


def _ev(seq: int, kind: str = "chat.list", phase: str = "requested", **kw) -> dict:
    return {"v": 2, "kind": kind, "opId": f"{kind}:{seq}:a1", "phase": phase, "ts": 1_765_000_000_000 + seq,
            "seq": seq, **kw}


def _batch(*events: dict, doc: str | None = None, **body) -> dict:
    return {"tabId": TAB, "docId": doc or str(uuid.uuid4()), "parentTabId": None, "appVersion": BUILD,
            "principal": P_CHATTER, "sentAt": int(time.time() * 1000), "events": list(events), **body}


def _post(batch: dict, client=CHATTER_A):
    return client.post("/admin/perflog/ingest", json=batch)


def _ok(accepted=0, dup=0, rejected=0, unscoped=0, capture=True) -> dict:
    return {"ok": True, "v": 2, "accepted": accepted, "dup": dup, "rejected": rejected, "unscoped": unscoped,
            "capture": capture}


def case_batch_is_one_insert_one_commit_and_resend_is_dup():
    _reset()
    trace = []

    def on_exec(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            trace.append((statement.split("(")[0].strip(), executemany))

    def on_commit(conn):
        trace.append("commit")
    sync = engine.sync_engine
    event.listen(sync, "before_cursor_execute", on_exec)
    event.listen(sync, "commit", on_commit)
    doc = str(uuid.uuid4())
    batch = _batch(*[_ev(i, meta={"count": i}) for i in range(200)], doc=doc)
    try:
        r = _post(batch)
    finally:
        event.remove(sync, "before_cursor_execute", on_exec)
        event.remove(sync, "commit", on_commit)
    assert r.status_code == 200 and r.json() == _ok(accepted=200), r.text
    first = next(i for i, t in enumerate(trace) if t != "commit")
    assert trace[first:] == [("INSERT INTO perf_events", True), "commit"], trace
    assert _count() == 200
    r = _post(batch)
    assert r.status_code == 200 and r.json() == _ok(dup=200), r.text
    assert _count() == 200


def case_v2_envelope_lands_in_its_columns():
    _reset()
    doc = str(uuid.uuid4())
    sent = int(time.time() * 1000) - 5000
    r = _post(_batch(_ev(7, kind="inbox.creator", phase="done", fgMs=812.4, startMs=1_765_000_000_000,
                         trigger="click", cell="s02", rid="a1b2c3d4e5", accountId=A, meta={"outcome": "rows"}),
                     doc=doc, sentAt=sent))
    assert r.status_code == 200 and r.json() == _ok(accepted=1), r.text
    (row,) = _rows()
    got = (row.v, row.doc_id, row.seq, row.fg_ms, row.start_ms, row.trigger, row.cell, row.app_version, row.rid,
           row.account_id, row.chatter_id, row.tab_id, row.client_ts_ms)
    assert got == (2, doc, 7, 812, 1_765_000_000_000, "click", "s02", BUILD, "a1b2c3d4e5", A, IDS["chatter_a"],
                   TAB, 1_765_000_000_007), got
    assert 5000 <= row.skew_ms < 65_000, row.skew_ms
    assert json.loads(row.meta_json) == {"outcome": "rows"}, row.meta_json


def case_commit_failure_and_missing_index_answer_503_retry_after():
    _reset()
    saved_exec, saved_commit, wrote, hit = AsyncSession.execute, AsyncSession.commit, set(), []

    async def tracking(self, stmt, *a, **kw):
        if getattr(getattr(stmt, "table", None), "name", None) == "perf_events":
            wrote.add(id(self))
        return await saved_exec(self, stmt, *a, **kw)

    async def failing(self):
        if id(self) in wrote:
            hit.append(1)
            raise RuntimeError("db down")
        return await saved_commit(self)
    AsyncSession.execute, AsyncSession.commit = tracking, failing
    try:
        r = _post(_batch(_ev(1)))
    finally:
        AsyncSession.execute, AsyncSession.commit = saved_exec, saved_commit
    assert hit and r.status_code == 503 and r.headers.get("retry-after") == "30", (r.status_code, r.headers, r.text)
    assert _count() == 0
    db_engine.perf_doc_seq_index = False
    try:
        r = _post(_batch(_ev(1)))
    finally:
        db_engine.perf_doc_seq_index = True
    assert r.status_code == 503 and r.headers.get("retry-after") == "30", (r.status_code, r.headers, r.text)
    assert _count() == 0
    assert _post(_batch(_ev(1))).json() == _ok(accepted=1)


def case_oversize_is_413_before_parse():
    _reset()
    limits = {"maxEvents": 500, "maxBytes": 256 * 1024}
    r = _post(_batch(*[_ev(i) for i in range(501)]))
    assert r.status_code == 413 and r.json() == {"ok": False, **limits}, (r.status_code, r.text)
    r = CHATTER_A.post("/admin/perflog/ingest", json={"tabId": TAB, "events": [
        {"opId": f"chat.list:{i}:a1", "kind": "chat.list", "phase": "requested", "ts": 1} for i in range(501)]})
    assert r.status_code == 413 and r.json() == {"ok": False, **limits}, (r.status_code, r.text)
    junk = b"{" + b"x" * (257 * 1024)
    r = CHATTER_A.post("/admin/perflog/ingest", content=junk, headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json() == {"ok": False, **limits}, (r.status_code, r.text)
    assert _count() == 0


def case_poisoned_meta_and_envelope_are_rejected_and_counted():
    _reset()
    good = [_ev(0, meta={"count": 1}), _ev(1, kind="tab.vis", phase="open", meta={"state": "hidden"}),
            _ev(2, kind="capture.stats", phase="open", meta={"drops": 0, "storage": "idb"})]
    bad = [
        {**_ev(10), "opId": "Sentinel_Q7 typed"}, _ev(11, kind="Sentinel Q7"), _ev(12, kind="old.kind"),
        _ev(13, phase="Sentinel_Q7"), {**_ev(14), "seq": "14"}, {**_ev(15), "seq": -1}, {**_ev(16), "seq": 2 ** 31},
        {**_ev(17), "v": 1}, {**_ev(18), "ts": "Sentinel_Q7"}, _ev(19, cell="Sentinel Q7"),
        _ev(22, trigger="Sentinel"), _ev(23, fgMs="Sentinel_Q7"), _ev(24, fgMs=-5),
        _ev(25, accountId=4242), _ev(26, meta={"count": "Sentinel_Q7 typed"}),
        _ev(27, kind="tab.vis", phase="open", meta={"state": "Sentinel_Q7"}), _ev(28, meta=["Sentinel_Q7"]),
        "Sentinel_Q7", None,
        {**_ev(32), "opId": "hello.world:1:a1"}, {**_ev(33), "opId": "chat.list:1:passwd"},
    ]
    r = _post(_batch(*good, *bad))
    assert r.status_code == 200 and r.json() == _ok(accepted=3, rejected=len(bad)), r.text
    assert [row.seq for row in _rows()] == [0, 1, 2], [row.seq for row in _rows()]
    for poison in ({"tabId": "Sentinel_Q7"}, {"docId": "Sentinel_Q7"}, {"appVersion": "Sentinel Q7 typed"},
                   {"appVersion": "password"}, {"appVersion": "12345678"}, {"appVersion": "b-2026.12.10"}):
        r = _post(_batch(_ev(0), _ev(1), **poison))
        assert r.status_code == 200 and r.json() == _ok(rejected=2), (poison, r.text)
    blob = json.dumps([[getattr(x, c.key) for c in PerfEventRow.__table__.columns if c.key != "received_at"]
                       for x in _rows()])
    assert "Sentinel" not in blob and _count() == 3, blob


def case_off_shape_rid_keeps_event_with_rid_null():
    _reset()
    r = _post(_batch(_ev(0, rid="1234567890"), _ev(1, rid="1234567890123456"), _ev(2, rid="abc123"),
                     _ev(3, rid="Sentinel_Q7"), _ev(4, rid="a1b2c3d4e5f60718"),
                     _ev(5, kind="scripts.step", meta={"rid": "1234567890"}),
                     _ev(6, kind="scripts.step", meta={"rid": "a1b2c3d4e5"})))
    assert r.status_code == 200 and r.json() == _ok(accepted=7), r.text
    rows = _rows()
    assert [x.rid for x in rows] == [None, None, None, None, "a1b2c3d4e5f60718", None, None], [x.rid for x in rows]
    assert [json.loads(x.meta_json) for x in rows[5:]] == [{}, {"rid": "a1b2c3d4e5"}], [x.meta_json for x in rows]
    assert "Sentinel" not in json.dumps([x.rid for x in rows])


def case_other_agency_creator_is_stored_unscoped():
    _reset()
    r = _post(_batch(_ev(0, accountId=A), _ev(1, accountId=B), _ev(2, accountId="Sentinel_Q7"), _ev(3),
                     _ev(4, kind="chat.messages", meta={"accountId": B, "count": 2})))
    assert r.status_code == 200 and r.json() == _ok(accepted=5, unscoped=3), r.text
    assert [row.account_id for row in _rows()] == [A, None, None, None, None], [row.account_id for row in _rows()]
    assert json.loads(_rows()[4].meta_json) == {"count": 2}


def case_principal_mismatch_is_stored_nowhere():
    _reset()
    for principal in (f"c:{IDS['chatter_b']}", P_OWNER, "Sentinel_Q7", None):
        r = _post(_batch(_ev(0), _ev(1), principal=principal))
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "v": 2, "dropped": "principal", "droppedPrincipal": 2, "capture": True}, r.text
    assert _count() == 0
    r = _post(_batch(_ev(0), principal=P_OWNER), client=OWNER_A)
    assert r.status_code == 200 and r.json() == _ok(accepted=1), r.text
    anon = _harness.make_client()
    assert _post(_batch(_ev(1)), client=anon).status_code == 401
    assert _count() == 1


def case_buckets_answer_429_per_actor_and_503_for_all():
    _reset()
    codes = [_post(_batch({"v": 0})).status_code for _ in range(121)]
    assert codes[:120] == [200] * 120 and codes[120] == 429, codes[-3:]
    r = _post(_batch({"v": 0}))
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1, r.headers
    _reset()
    junk = [{"v": 0}] * 500
    codes = []
    for _ in range(40):
        codes.append(_post(_batch(*junk)).status_code)
        CLOCK.t += 10
    assert codes == [200] * 39 + [429], codes
    _reset()
    codes = [_post(_batch(*junk)).status_code for _ in range(7)]
    assert codes[:6] == [200] * 6 and codes[6] == 503, codes
    r = _post(_batch(*junk))
    assert r.status_code == 503 and int(r.headers["retry-after"]) >= 1, r.headers


def case_four_tab_chatter_cadence_never_gets_429():
    _reset()
    docs = [str(uuid.uuid4()) for _ in range(4)]
    seqs = [0] * 4
    codes = []

    def send(tab: int, n: int) -> None:
        evs = [_ev(seqs[tab] + i) for i in range(n)]
        seqs[tab] += n
        codes.append(_post(_batch(*evs, doc=docs[tab])).status_code)
    for tab in range(4):
        for _ in range(5):
            send(tab, 200)
            CLOCK.t += 2
    start = CLOCK.t
    for sec in range(600):
        CLOCK.t = start + sec
        for tab in range(4):
            if sec % 10 == tab:
                send(tab, 2)
        if sec % 2 == 0:
            send((sec // 2) % 4, 1)
        if sec % 60 in (5, 12, 19, 26, 33, 40, 47, 54):
            send(sec % 4, 50)
        if sec % 60 == 30:
            for tab in range(4):
                send(tab, 1)
    assert 429 not in codes and set(codes) == {200}, sorted(set(codes))
    assert len(codes) >= 640 and sum(seqs) >= 8000, (len(codes), sum(seqs))


def case_capture_off_answers_capture_false_and_flush_writes_no_action():
    _reset()
    os.environ["PERF_CAPTURE_OFF"] = "1"
    try:
        r = _post(_batch(_ev(0), _ev(1)))
    finally:
        del os.environ["PERF_CAPTURE_OFF"]
    assert r.status_code == 200 and r.json() == _ok(capture=False), r.text
    assert _count() == 0
    assert _post(_batch(_ev(0, accountId=A))).json() == _ok(accepted=1)

    async def go():
        async with get_session() as s:
            return (await s.execute(select(func.count()).select_from(Action))).scalar_one()
    assert asyncio.run(go()) == 0


def case_v2_marker_without_identity_never_reaches_legacy_parser():
    _reset()
    for batch in ({"tabId": TAB, "v": 2, "events": [_ev(0)]}, {"tabId": TAB, "sentAt": 1, "events": [_ev(0)]},
                  {"tabId": TAB, "events": [_ev(0)]}, {"tabId": TAB, "principal": P_CHATTER, "events": [_ev(0)]}):
        r = _post(batch)
        assert r.status_code == 200 and r.json().get("v") == 2, (batch, r.text)
        assert r.json().get("accepted", 0) == 0, (batch, r.text)
    assert _count() == 0


def case_cell_guard_leaves_perflog_body_to_capped_read():
    from types import SimpleNamespace

    from starlette.requests import Request

    def req(path: str, pulls: list) -> Request:
        async def receive():
            pulls.append(1)
            return {"type": "http.request", "body": b'{"account_id": "x"}', "more_body": False}
        return Request({"type": "http", "method": "POST", "path": path, "query_string": b"",
                        "headers": [(b"content-type", b"application/json")],
                        "route": SimpleNamespace(path=path)}, receive)
    pulls: list = []
    assert asyncio.run(cell_mode._body_account(req("/admin/perflog/ingest", pulls))) is None and not pulls
    assert asyncio.run(cell_mode._body_account(req("/admin/other", pulls))) == "x" and pulls


def case_same_doc_seq_from_other_principal_is_rejected_not_dup():
    _reset()
    doc = str(uuid.uuid4())
    assert _post(_batch(_ev(0), doc=doc)).json() == _ok(accepted=1)
    r = _post(_batch(_ev(0), _ev(1), doc=doc, principal=P_OWNER), client=OWNER_A)
    assert r.status_code == 200 and r.json() == _ok(accepted=1, rejected=1), r.text
    assert _post(_batch(_ev(0), doc=doc)).json() == _ok(dup=1)


def case_one_commit_per_batch():
    _reset()
    saved = AsyncSession.commit

    async def once(self):
        self.oi_commits = getattr(self, "oi_commits", 0) + 1
        if self.oi_commits > 1:
            raise RuntimeError("second commit")
        return await saved(self)
    AsyncSession.commit = once
    try:
        r = _post(_batch(_ev(0)))
    finally:
        AsyncSession.commit = saved
    assert r.status_code == 200 and r.json() == _ok(accepted=1), (r.status_code, r.text)


def case_principal_mismatch_is_not_charged_to_event_buckets():
    _reset()
    junk = [{"v": 0}] * 500
    while _post(_batch(*junk)).status_code == 200:
        pass
    r = _post(_batch(*junk, principal=P_OWNER))
    assert r.status_code == 200 and r.json().get("dropped") == "principal", (r.status_code, r.text)


def case_placement_read_failure_is_503_and_unknown_cell_kept_unscoped():
    _reset()
    saved = cell_activity.placement_data_cells

    def broken():
        raise OSError("map unreadable")
    cell_activity.placement_data_cells = broken
    try:
        r = _post(_batch(_ev(0, cell="s01")))
    finally:
        cell_activity.placement_data_cells = saved
    assert r.status_code == 503 and r.headers.get("retry-after") == "30", (r.status_code, r.text)
    assert _count() == 0
    r = _post(_batch(_ev(0, cell="s99"), _ev(1, cell="s01")))
    assert r.status_code == 200 and r.json() == _ok(accepted=2, unscoped=1), r.text
    assert [row.cell for row in _rows()] == [None, "s01"]


def _lev(seq: int, doc: str, meta: dict | None = None) -> dict:
    return {"opId": f"chat.list:{seq}:a1", "kind": "chat.list", "phase": "requested", "ts": 1_765_000_000_000 + seq,
            "tabId": TAB, "meta": meta if meta is not None else {"docId": doc, "seq": seq}}


def _legacy(*events: dict, client=CHATTER_A):
    return client.post("/admin/perflog/ingest", json={"tabId": TAB, "parentTabId": None, "events": list(events)})


def case_legacy_then_v2_of_the_same_doc_seq_is_one_row():
    _reset()
    doc = str(uuid.uuid4())
    r = _legacy(_lev(0, doc), _lev(1, doc))
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 2, "dup": 0}, r.text
    assert _post(_batch(_ev(0), _ev(1), _ev(2), doc=doc)).json() == _ok(accepted=1, dup=2)
    assert sorted((row.doc_id, row.seq) for row in _rows()) == [(doc, 0), (doc, 1), (doc, 2)]


def case_v2_then_legacy_of_the_same_doc_seq_is_one_row_whoever_resends():
    _reset()
    doc = str(uuid.uuid4())
    assert _post(_batch(_ev(0), doc=doc)).json() == _ok(accepted=1)
    r = _legacy(_lev(0, doc), _lev(1, doc))
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 1, "dup": 1}, r.text
    assert _legacy(_lev(0, doc), _lev(1, doc), client=OWNER_A).json() == {"ok": True, "inserted": 0, "dup": 2}
    assert sorted((row.doc_id, row.seq, row.chatter_id) for row in _rows()) == [
        (doc, 0, IDS["chatter_a"]), (doc, 1, IDS["chatter_a"])]


def case_legacy_off_shape_doc_seq_or_missing_index_stores_null():
    _reset()
    doc = str(uuid.uuid4())
    odd = [_lev(0, doc, {"docId": "not a doc id!", "seq": 0}), _lev(1, doc, {"docId": doc, "seq": -1}),
           _lev(2, doc, {"docId": doc, "seq": "2"}), _lev(3, doc, {"seq": 3})]
    r = _legacy(*odd, *odd)
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 8, "dup": 0}, r.text
    db_engine.perf_doc_seq_index = False
    try:
        r = _legacy(_lev(4, doc), _lev(4, doc))
    finally:
        db_engine.perf_doc_seq_index = True
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 2, "dup": 0}, r.text
    assert {(row.doc_id, row.seq) for row in _rows()} == {(None, None)}


def case_nru_ranking_fields_ingest_and_redact_routes():
    _reset()
    doc = str(uuid.uuid4())
    r = _post(_batch(
        _ev(1, kind="tab", phase="open", startMs=1_765_000_000_000,
            meta={"route": "/messages-pro/acct1/fan999?q=secret", "tabAgeS": 0}),
        _ev(2, kind="interaction.slow", phase="done",
            meta={"name": "creator-tab", "count": 2, "maxMs": 640.5, "maxInputMs": 32.1, "maxProcMs": 480.2,
                  "route": "/messages-pro/acct1/fan999", "tabAgeS": 1800}),
        _ev(3, kind="frame", phase="done",
            meta={"blockingMs": 220, "durationMs": 270, "renderMs": 90.4, "styleMs": 45.2, "hadInput": True,
                  "route": "/messages-pro/acct1/fan999", "tabAgeS": 1805}),
        _ev(4, kind="route.change", phase="done",
            meta={"from": "/messages-pro/acct1/fan999", "to": "/analytics/acct1", "ms": 72, "tabAgeS": 1810}),
        _ev(5, kind="tab.machine", phase="done",
            meta={"cores": 4, "memGb": 4, "os": "windows", "deviceClass": "desktop"}),
        _ev(6, kind="chat.open", phase="done",
            meta={"fgMs": 140, "route": "/messages-pro/acct1/fan999", "tabAgeS": 1820}),
        _ev(7, kind="wait.inbox.grey", phase="done",
            meta={"fgMs": 320, "route": "/messages-pro/acct1", "tabAgeS": 1825}),
        _ev(8, kind="model.switch", phase="done",
            meta={"fgMs": 60, "route": "/messages-pro/acct1", "tabAgeS": 1830}),
        doc=doc,
    ))
    assert r.status_code == 200 and r.json() == _ok(accepted=8), r.text
    rows = {row.kind: row for row in _rows()}
    assert rows["tab"].start_ms == 1_765_000_000_000
    assert json.loads(rows["interaction.slow"].meta_json) == {
        "name": "creator-tab", "count": 2, "maxMs": 640.5, "maxInputMs": 32.1, "maxProcMs": 480.2,
        "route": "/messages-pro/{id}/{id}", "tabAgeS": 1800,
    }
    assert json.loads(rows["frame"].meta_json) == {
        "blockingMs": 220, "durationMs": 270, "renderMs": 90.4, "styleMs": 45.2, "hadInput": True,
        "route": "/messages-pro/{id}/{id}", "tabAgeS": 1805,
    }
    assert json.loads(rows["route.change"].meta_json) == {
        "from": "/messages-pro/{id}/{id}", "to": "/analytics/{id}", "ms": 72, "tabAgeS": 1810,
    }
    assert json.loads(rows["tab.machine"].meta_json)["deviceClass"] == "desktop"
    assert json.loads(rows["chat.open"].meta_json) == {"fgMs": 140, "route": "/messages-pro/{id}/{id}", "tabAgeS": 1820}
    assert json.loads(rows["wait.inbox.grey"].meta_json) == {"fgMs": 320, "route": "/messages-pro/{id}", "tabAgeS": 1825}
    assert json.loads(rows["model.switch"].meta_json) == {"fgMs": 60, "route": "/messages-pro/{id}", "tabAgeS": 1830}
    assert "fan999" not in "".join(row.meta_json or "" for row in rows.values())


if __name__ == "__main__":
    _harness.run()
