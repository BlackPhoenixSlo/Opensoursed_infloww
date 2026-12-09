#!/usr/bin/env python3
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

from test_fanvue_mass_message import (  # noqa: E402
    _http, A, FAKE, FAN, MASS_PATH, _alias, _grant, _harness, _list, _media, _post, _route, _writes,
)

import fanvue_ids  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MASS_RUN_OK, MassRun  # noqa: E402
from fake_fanvue import _uuid  # noqa: E402
from sqlalchemy import select  # noqa: E402

_SCHEDULED = ["scheduled mass", "month edge mass"]
_MASSES = count(0x900)


def _unsend_env(key: str) -> dict:
    return {"PLATFORM_LIVE_CHECK": f"{A}:unsend_mass_message:list={_alias('list', key)},"
                                   f"{A}:unsend_mass_message:fan={_alias('fan', FAN)}"}


def _queue(**params) -> dict:
    r = _http.get("/api/of/v2/messages/queue", headers={"X-Account-Id": A}, params=params)
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


def _all() -> list[dict]:
    return _queue(limit=50)["list"]


async def _sent(text: str, **extra) -> tuple[str, str, int]:
    key = _list(FAN)
    status, out = _post(_route(key, text=text, **extra), _grant(key, FAN), f"op-{text}")
    assert status == 200 and out["success"] is True, out
    async with get_session() as s:
        run = (await s.execute(select(MassRun).where(MassRun.account_id == A).order_by(MassRun.id.desc()))).scalars().first()
    return key, str(run.queue_id), run.id


async def _run_row(text: str, at: datetime, *, account: str = A, queue: bool = True, sent: bool = True) -> str:
    mass = _uuid(0x8, next(_MASSES))
    FAKE.add_mass(A, mass, at, text=text, price_cents=700, media=1)
    alias = fanvue_ids.to_alias(account, "mass", mass)
    async with get_session() as s:
        s.add(MassRun(account_id=account, audience_filter="{}", status=MASS_RUN_OK, body=text,
                      queue_id=alias if queue else None, sent_at=at.replace(tzinfo=None) if sent else None))
    return str(alias)


async def case_a_sent_mass_follows_the_scheduled_ones_with_its_queue_id_and_sent_state():
    key, q, _run = await _sent("hey queue")
    upstream = next(m for m in FAKE.creators[A].masses if m["text"] == "hey queue")
    start = len(FAKE.requests)
    rows = _all()
    assert [r["text"] for r in rows][:2] == _SCHEDULED, rows
    assert [r.get("scheduledDate") is not None for r in rows[:2]] == [True, True], rows
    row = next(r for r in rows if r["text"] == "hey queue")
    assert row["id"] == q and fanvue_ids.to_uuid(A, "mass", int(q)) == upstream["uuid"], row
    assert row["date"] == upstream["publishedAt"] and "scheduledDate" not in row, row
    assert (row["responseType"], row["rawText"], row["isCanceled"], row["canUnsend"]) == (
        "message", "hey queue", False, True), row
    assert (row["sentCount"], row["viewedCount"], row["price"], row["isFree"], row["mediaCount"], row["media"]) == (
        upstream["recipientCount"], 0, 0.0, True, 0, []), row
    assert row["userLists"] == [_alias("list", key)] and row["excludedLists"] == [], row
    assert {(r["method"], r["path"]) for r in FAKE.requests[start:]} == {("GET", MASS_PATH)}, FAKE.requests[start:]


async def case_delete_with_the_listed_id_unsends_and_the_row_shows_unsent():
    key, q, _run = await _sent("hey unsend me", price=5, media_files=[_alias("media", _media())])
    mass = fanvue_ids.to_uuid(A, "mass", int(q))
    kept = ("price", "isFree", "mediaCount", "media", "sentCount")
    before = next(r for r in _all() if r["id"] == q)
    assert [before[k] for k in kept] == [5.0, False, 1, before["media"], 1] and len(before["media"]) == 1, before
    start = len(FAKE.requests)
    with patch.dict(os.environ, _unsend_env(key)):
        r = _http.delete(f"/api/of/v2/messages/queue/{q}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert [(w["method"], w["path"]) for w in _writes(start)] == [("DELETE", f"{MASS_PATH}/{mass}")]
    row = next(r for r in _all() if r["id"] == q)
    assert (row["text"], row["isCanceled"], row["canUnsend"]) == ("hey unsend me", True, False), row
    assert row["userLists"] == [_alias("list", key)], row
    assert {k: row.get(k) for k in kept} == {k: before[k] for k in kept} and "viewedCount" not in row, row


async def case_sent_masses_list_newest_first_and_page_after_the_scheduled_ones():
    base = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    ids = [await _run_row(f"paged {i}", base + timedelta(minutes=i)) for i in range(3)]
    rows = _all()
    paged = [r["id"] for r in rows if r["text"].startswith("paged ")]
    assert paged == ids[::-1], rows
    assert [r["text"] for r in rows if r["text"].startswith("paged ")] == ["paged 2", "paged 1", "paged 0"]
    full = [r["id"] for r in rows]
    n = len(full)
    for limit in (1, 2, 3):
        got = []
        for offset in range(0, n + 1, limit):
            page = _queue(limit=limit, offset=offset)
            got += [r["id"] for r in page["list"]]
            assert page["hasMore"] is (offset + limit < n), (limit, offset, page)
        assert got == full, (limit, got, full)
    one = next(r for r in rows if r["id"] == ids[0])
    assert (one["price"], one["isFree"], one["mediaCount"], len(one["media"])) == (7.0, False, 1, 1), one
    assert _queue(limit=5, offset=n) == {"list": [], "hasMore": False}


async def case_scheduled_unrecorded_failed_and_foreign_runs_stay_out():
    at = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
    before = [r["id"] for r in _all()]
    async with get_session() as s:
        s.add(MassRun(account_id=A, audience_filter="{}", status=MASS_RUN_OK, body="never sent"))
    held = await _run_row("scheduled run", at, sent=False)
    await _run_row("no queue id", at + timedelta(minutes=1), queue=False)
    other = "8803399"
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=other, nickname=other))
    foreign = await _run_row("other account", at + timedelta(minutes=2), account=other)
    after = [r["id"] for r in _all()]
    assert after == before and held not in after and foreign not in after, (before, after)


async def case_ids_delete_cannot_unsend_never_list():
    at = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    before = _all()
    gone = _uuid(0x8, next(_MASSES))
    retired = fanvue_ids.to_alias(A, "mass", gone)
    fanvue_ids.retire(A, "mass", gone)
    for i, q in enumerate((9_999_999_999_999, int(_alias("list", _list(FAN))), retired)):
        async with get_session() as s:
            s.add(MassRun(account_id=A, audience_filter="{}", status=MASS_RUN_OK, body=f"no unsend {i}",
                          queue_id=q, sent_at=(at + timedelta(minutes=i)).replace(tzinfo=None)))
    assert _all() == before
    assert _queue(limit=len(before), offset=0)["hasMore"] is False


async def case_a_mass_fanvue_dropped_still_lists_with_its_stored_audience():
    at = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
    q = await _run_row("dropped", at)
    async with get_session() as s:
        run = (await s.execute(select(MassRun).where(MassRun.queue_id == int(q)))).scalar_one()
        run.audience_filter = "not json"
    import contextlib

    import send_ops
    with contextlib.closing(send_ops._connect()) as db:
        send_ops.record_uncertain(db, "fanvue", A, "mass_job", "list", 0, q, {"price": 9.0, "media": [1]})
    FAKE.creators[A].masses[:] = [m for m in FAKE.creators[A].masses if m["text"] != "dropped"]
    row = next(r for r in _all() if r["text"] == "dropped")
    assert (row["id"], row["userLists"], row["excludedLists"], row["canUnsend"]) == (q, [], [], False), row
    assert row["date"] == "2026-12-04T09:00:00.000Z" and "price" not in row, row


async def case_a_cold_alias_cache_resolves_the_page_without_a_lookup_per_row():
    await _run_row("cold one", datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc))
    await _run_row("cold two", datetime(2026, 12, 4, 10, 1, tzinfo=timezone.utc))
    fanvue_ids.clear_cache()
    real = fanvue_ids.to_uuid
    asked = []
    with patch.object(fanvue_ids, "to_uuid", lambda *a, **k: asked.append(a) or real(*a, **k)):
        rows = _all()
    assert {"cold one", "cold two"} <= {r["text"] for r in rows}
    assert [a for a in asked if a[1] == "mass"] == [], asked



def _op(op: str, kind: str, upstream: str, result: dict, updated: str) -> None:
    import contextlib
    import json

    import send_ops
    with contextlib.closing(send_ops._connect()) as db:
        db.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, upstream_id, result, created_at,"
                   " updated_at) VALUES (?,?,?,'t','d','sent',?,?,?,?)", (A, op, kind, upstream, json.dumps(result),
                                                                          updated, updated))


async def case_can_unsend_is_the_delete_proof_check_so_a_row_delete_refuses_shows_false():
    key, q, _run = await _sent("proved")
    bare = await _run_row("no proof", datetime(2026, 12, 4, 11, 0, tzinfo=timezone.utc))
    import send_ops
    rows = _all()
    for row in (r for r in rows if "scheduledDate" not in r):
        proof = send_ops.sent_mass_audience(A, row["id"]) is not None
        assert row["canUnsend"] is (proof and not row["isCanceled"]), row
    assert {r["id"]: r["canUnsend"] for r in rows if r["id"] in (q, bare)} == {q: True, bare: False}, rows
    with patch.dict(os.environ, _unsend_env(key)):
        r = _http.delete(f"/api/of/v2/messages/queue/{bare}", headers={"X-Account-Id": A})
    assert r.status_code == 501, r.text


async def case_the_ledger_answers_from_the_newest_mass_send_op_in_one_query_per_page():
    import contextlib
    import json

    import send_ops
    _key, q, _run = await _sent("ledger pick", price=5, media_files=[_alias("media", _media())])
    await _sent("ledger other")
    with contextlib.closing(send_ops._connect()) as db:
        real = json.loads(db.execute("SELECT result FROM send_ops WHERE account=? AND upstream_id=?", (A, q)).fetchone()[0])
    _op("older-mass", "mass_job", q, {**real, "price": 42.0}, "2000-01-01 00:00:00.000")
    _op("newer-dm", "composer", q, {"price": 99.0, "media": []}, "2999-01-01 00:00:00.000")
    FAKE.creators[A].masses[:] = [m for m in FAKE.creators[A].masses if not m["text"].startswith("ledger ")]
    calls = []
    real_ledger = send_ops.mass_ledger
    with patch.object(send_ops, "mass_ledger", lambda *a: calls.append(a) or real_ledger(*a)):
        rows = _all()
    row = next(r for r in rows if r["id"] == q)
    assert (row["price"], row["mediaCount"], row["canUnsend"]) == (5.0, 1, True), row
    assert len(calls) == 1 and {"ledger pick", "ledger other"} <= {r["text"] for r in rows}, calls
    with contextlib.closing(send_ops._connect()) as db:
        plan = " ".join(str(r) for r in db.execute(
            "EXPLAIN QUERY PLAN SELECT result FROM send_ops WHERE account=? AND upstream_id=?", (A, q)))
    assert "send_ops_upstream" in plan, plan


if __name__ == "__main__":
    _harness.run()
