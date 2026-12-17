#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select, text  # noqa: E402

import accounts  # noqa: E402
import stats_per_model as spm  # noqa: E402
import sub_cohort as sc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, EventInbox, SubCohort, Transaction  # noqa: E402
from db.repo import insert_events  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 0, 0)
H = timedelta(hours=1)
D = timedelta(days=1)


def _parts(rows, first_seen=None, spend=None, since=NOW - D):
    return sc.window_parts(rows, since, first_seen or {}, spend or {})


def case_cohort_row_reads_ws_frames():
    seen = NOW
    cases = [
        ({"subscribed": {"user": {"id": 7}, "timestamp": "2026-12-17T10:00:00+01:00"}}, (7, datetime(2026, 12, 17, 9))),
        ({"subscribed": {"user": {"id": "8"}, "timestamp": 1797508800}}, (8, datetime(2026, 12, 17, 12))),
        ({"subscribed": {"user": {"id": 9}, "timestamp": 1797508800000}}, (9, datetime(2026, 12, 17, 12))),
        ({"subscribed": {"user": {"id": 10}}}, (10, seen)),
        ({"subscribed": {"user": {"id": 11}, "timestamp": "junk"}}, (11, seen)),
        ({"subscribed": {"user": {"id": True}}}, None),
        ({"subscribed": {"user": {"id": "x"}}}, None),
        ({"subscribed": {"user": {}}}, None),
        ({"other": {}}, None),
    ]
    for payload, want in cases:
        got = sc.cohort_row("a1", payload, seen)
        assert (got and (got["fan_id"], got["subscribe_at"])) == (want or None), (payload, got)
    assert sc.inbox_rows([{"event_type": "subscribed", "account_id": "a1", "payload_json": "{bad"},
                          {"event_type": "message", "account_id": "a1", "payload_json": "{}"}]) == []


def case_same_fan_twice_is_two_subs_one_fan():
    p = _parts([(1, NOW - 5 * H), (1, NOW - 2 * H)], spend={1: [(NOW - 3 * H, 500)]})
    assert (p["subs"]["n"], p["subs"]["spent"], p["subs"]["usd"]) == (2, 1, 5.0), p
    assert (p["fans"]["n"], p["fans"]["spent"], p["fans"]["usd"]) == (1, 1, 5.0), p
    assert (p["repeat"]["n"], p["repeat"]["spent"], p["repeat"]["usd"]) == (1, 0, 0.0), p
    assert p["new_fans"]["n"] == 1 and p["returning"]["n"] == 0, p


def case_old_fan_resubbing_is_counted_as_returning_and_prior_spend_ignored():
    rows = [(2, NOW - 40 * D), (2, NOW - 3 * H)]
    spend = {2: [(NOW - 10 * H, 900), (NOW - 1 * H, 300)]}
    p = _parts(rows, first_seen={2: NOW - 40 * D}, spend=spend)
    assert (p["subs"]["n"], p["subs"]["spent"], p["subs"]["usd"]) == (1, 1, 3.0), p
    assert (p["returning"]["n"], p["returning"]["spent"]) == (1, 1), p
    assert p["new_fans"]["n"] == 0 and p["repeat"]["n"] == 0, p


def case_spend_before_subscribe_is_not_spent():
    p = _parts([(3, NOW - 2 * H)], spend={3: [(NOW - 3 * H, 1000)]})
    assert (p["subs"]["n"], p["subs"]["spent"], p["subs"]["usd"]) == (1, 0, 0.0), p
    assert (p["new_fans"]["n"], p["new_fans"]["spent"]) == (1, 0), p


def case_known_from_transactions_is_returning():
    p = _parts([(4, NOW - 2 * H), (5, NOW - 2 * H)], first_seen={4: NOW - 10 * D, 5: NOW - 2 * H + sc.SAME_SUB_SLACK})
    assert (p["returning"]["n"], p["new_fans"]["n"]) == (1, 1), p


def case_window_is_null_until_covered():
    rows = [(1, NOW - 30 * H)]
    out = sc.summarize(rows, NOW - 30 * H, NOW, {}, {})
    assert out["covered_since"] == (NOW - 30 * H).isoformat(), out
    assert out["24h"]["subs"]["n"] == 0, out
    assert out["48h"] is None and out["7d"] is None and out["30d"] is None, out
    empty = sc.summarize([], None, NOW, {}, {})
    assert all(empty[k] is None for k, _ in sc.WINDOWS) and empty["covered_since"] is None, empty


def case_non_usd_creator_keeps_counts_but_no_money():
    out = sc.without_money(sc.summarize([(1, NOW - H)], NOW - 40 * D, NOW, {}, {1: [(NOW, 700)]}))
    assert out["24h"]["subs"] == {"n": 1, "spent": 1, "usd": None}, out
    assert out["covered_since"] and all(out[k]["fans"]["usd"] is None for k, _ in sc.WINDOWS), out


async def _cohort(aid):
    async with get_session() as s:
        return sorted((int(f), at) for f, at in (await s.execute(
            select(SubCohort.fan_id, SubCohort.subscribe_at).where(SubCohort.account_id == aid))).all())


async def case_ws_subscribed_events_land_once_per_event():
    aid = "6101"
    ev = {"subscribed": {"user": {"id": 77}, "timestamp": "2026-12-17T10:00:00Z"}}
    row = {"account_id": aid, "source": "of_ws", "event_type": "subscribed", "payload": ev, "provider_event_id": None}
    await insert_events([row, dict(row)])
    await insert_events([dict(row)])
    later = {"subscribed": {"user": {"id": 77}, "timestamp": "2026-12-17T11:00:00Z"}}
    await insert_events([{**row, "payload": later}])
    assert await _cohort(aid) == [(77, datetime(2026, 12, 17, 10)), (77, datetime(2026, 12, 17, 11))], await _cohort(aid)


async def case_migration_seeds_from_event_inbox():
    aid = "6102"
    async with get_session() as s:
        s.add(Account(id=aid))
        await s.flush()
        for payload, at in [
            ({"subscribed": {"user": {"id": 5}, "timestamp": "2026-12-16T08:00:00+00:00"}}, datetime(2026, 12, 16, 8, 0, 3)),
            ({"subscribed": {"user": {"id": 6}}}, datetime(2026, 12, 16, 9, 30)),
            ({"subscribed": {"user": {"id": 0}}}, datetime(2026, 12, 16, 9, 30)),
        ]:
            s.add(EventInbox(account_id=aid, source="of_ws", event_type="subscribed",
                             payload_json=json.dumps(payload), received_at=at))
        s.add(EventInbox(account_id=aid, source="of_ws", event_type="subscribed", payload_json="{oops",
                         received_at=datetime(2026, 12, 16, 9)))
        await s.commit()
    path = Path(__file__).resolve().parents[1] / "db/migrations/versions/20261217_1700_sub_cohort.py"
    spec = importlib.util.spec_from_file_location("mig_sub_cohort", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    for _ in range(2):
        async with get_session() as s:
            await s.execute(text(mig._SEED))
            await s.commit()
    assert await _cohort(aid) == [(5, datetime(2026, 12, 16, 8)), (6, datetime(2026, 12, 16, 9, 30))], await _cohort(aid)


async def case_per_model_carries_parts_only_with_the_ae_flag():
    aid = "6103"
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid, nickname="Cohort"))
        await s.flush()
        for fan, at in [(1, now - 40 * D), (1, now - 3 * H), (2, now - 5 * H), (2, now - 2 * H), (3, now - 30 * H)]:
            s.add(SubCohort(account_id=aid, fan_id=fan, subscribe_at=at))
        s.add(Transaction(account_id=aid, fan_id=1, kind="tip", status="cleared", amount_cents=900, occurred_at=now - 10 * H))
        s.add(Transaction(account_id=aid, fan_id=1, kind="ppv_message", status="cleared", amount_cents=300, occurred_at=now - H))
        s.add(Transaction(account_id=aid, fan_id=2, kind="subscription", status="cleared", amount_cents=999, occurred_at=now - 4 * H))
        s.add(Transaction(account_id=aid, fan_id=3, kind="ppv_message", status="refunded", amount_cents=500, occurred_at=now - H))
        await s.commit()

    async def _scope(_aid):
        return [aid], None

    async def _row():
        with patch.object(spm, "report_scope_ids", _scope):
            body = await spm.per_model(from_=None, to=None, account_id=None, engagement=True)
        return next(r for r in body["per_model"] if r["account_id"] == aid)

    os.environ.pop("REPORTS_SPENDERS_PCT", None)
    assert "new_subs_spent" not in await _row()
    os.environ["REPORTS_SPENDERS_PCT"] = "1"
    try:
        got = (await _row())["new_subs_spent"]
    finally:
        os.environ.pop("REPORTS_SPENDERS_PCT", None)
    d1 = got["24h"]
    assert {k: v["n"] for k, v in d1.items()} == {"subs": 3, "fans": 2, "new_fans": 1, "returning": 1, "repeat": 1}, d1
    assert (d1["subs"]["spent"], d1["subs"]["usd"]) == (1, 3.0), d1
    assert (d1["returning"]["spent"], d1["new_fans"]["spent"]) == (1, 0), d1
    assert got["48h"]["subs"]["n"] == 4 and got["48h"]["new_fans"]["n"] == 2, got["48h"]
    assert got["30d"]["subs"]["n"] == 4, got["30d"]


with tempfile.TemporaryDirectory() as registry:
    accounts.SESSIONS_DIR = Path(registry)
    accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
    for aid in ("6101",):
        accounts.save_meta(aid, {"id": aid})
    _harness.run()
