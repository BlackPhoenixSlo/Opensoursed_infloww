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
import of_new_subs  # noqa: E402
import stats_per_model as spm  # noqa: E402
import sub_cohort as sc  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, EventInbox, SubCohort, Transaction  # noqa: E402
from db.repo import insert_events  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 0, 0)
H = timedelta(hours=1)
D = timedelta(days=1)


def _fig(rows, of_subs, first_seen=None, spend=None, since=NOW - D):
    c = sc._Cohort(rows, NOW - 40 * D, first_seen or {}, spend or {})
    return sc.window_figures(c, since, of_subs, "of_chart", False)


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


def case_of_count_is_the_denominator_and_the_gap_is_deleted_fans():
    f = _fig([(1, NOW - 5 * H), (2, NOW - 2 * H)], 5, spend={1: [(NOW - 3 * H, 500)]})
    assert (f["of_subs"], f["seen"], f["deleted"], f["spent"], f["usd"]) == (5, 2, 3, 1, 5.0), f


def case_same_fan_twice_is_one_fan_judged_from_the_latest_subscribe():
    f = _fig([(1, NOW - 5 * H), (1, NOW - 2 * H)], 1, first_seen={1: NOW - 5 * H}, spend={1: [(NOW - 3 * H, 500)]})
    assert (f["seen"], f["spent"], f["returning"], f["new_fans"]) == (1, 0, 1, 0), f


def case_old_fan_resubbing_is_returning_and_prior_spend_ignored():
    rows = [(2, NOW - 40 * D), (2, NOW - 3 * H)]
    f = _fig(rows, 1, first_seen={2: NOW - 40 * D}, spend={2: [(NOW - 10 * H, 900), (NOW - H, 300)]})
    assert (f["seen"], f["returning"], f["spent"], f["usd"]) == (1, 1, 1, 3.0), f


def case_spend_before_subscribe_is_not_spent():
    f = _fig([(3, NOW - 2 * H)], 1, spend={3: [(NOW - 3 * H, 1000)]})
    assert (f["spent"], f["usd"], f["new_fans"]) == (0, 0.0, 1), f


def case_known_from_transactions_is_returning():
    f = _fig([(4, NOW - 2 * H), (5, NOW - 2 * H)], 2, first_seen={4: NOW - 10 * D, 5: NOW - 2 * H + sc.SAME_SUB_SLACK})
    assert (f["returning"], f["new_fans"]) == (1, 1), f


def case_windows_pick_ws_or_of_chart():
    c = sc._Cohort([(1, NOW - 30 * H), (2, NOW - 2 * H), (2, NOW - H)], NOW - 30 * H, {}, {})
    out = sc.summarize(c, NOW, {"7d": 513, "30d": 1415, "24h": 99})
    assert out["covered_since"] == (NOW - 30 * H).isoformat(), out
    assert (out["24h"]["source"], out["24h"]["of_subs"], out["24h"]["seen"]) == ("ws", 2, 1), out["24h"]
    assert out["48h"] is None, out["48h"]
    assert (out["7d"]["source"], out["7d"]["of_subs"], out["7d"]["seen"], out["7d"]["deleted"], out["7d"]["partial"]) \
        == ("of_chart", 513, 2, 511, True), out["7d"]
    assert out["30d"]["of_subs"] == 1415, out["30d"]
    bare = sc.summarize(c, NOW, {})
    assert bare["48h"] is None and bare["7d"] is None and bare["30d"] is None, bare
    assert sc.summarize(sc._Cohort([], None, {}, {}), NOW, {})["24h"] is None


def case_non_usd_creator_keeps_counts_but_no_money():
    c = sc._Cohort([(1, NOW - H)], NOW - 40 * D, {}, {1: [(NOW, 700)]})
    out = sc.without_money(sc.summarize(c, NOW, {"7d": 3, "30d": 4}))
    assert (out["24h"]["spent"], out["24h"]["usd"]) == (1, None), out
    assert out["covered_since"] and all(out[k]["usd"] is None for k, _ in sc.WINDOWS), out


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


async def case_epoch_ms_timestamp_is_cut_to_whole_seconds():
    aid = "6101"
    ms = sc.cohort_row(aid, {"subscribed": {"user": {"id": 1}, "timestamp": 1797508800123}}, NOW)
    assert ms["subscribe_at"] == datetime(2026, 12, 17, 12), ms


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


async def case_per_model_uses_the_of_count_only_with_the_ae_flag():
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
    of_new_subs._counts[aid] = {"7d": (40, now), "30d": (60, now)}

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
    assert (d1["source"], d1["of_subs"], d1["seen"], d1["returning"], d1["new_fans"]) == ("ws", 3, 2, 2, 0), d1
    assert (d1["spent"], d1["usd"]) == (1, 3.0), d1
    d7 = got["7d"]
    assert (d7["source"], d7["of_subs"], d7["seen"], d7["deleted"], d7["spent"]) == ("of_chart", 40, 3, 37, 1), d7
    assert got["30d"]["of_subs"] == 60 and not got["30d"]["partial"], got["30d"]


class _Client:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def subscribers_chart(self, *, start, end, by):
        self.calls.append((start, end, by))
        if self.fail:
            raise self.fail
        return {"subscribes": [{"date": "2026-12-16T00:00:00+00:00", "count": 7}, {"date": "x", "count": 5}]}


class _Http429(Exception):
    status_code = 429


async def _tick(client, ids, now):
    metas = [{"id": a, "has_session": True} for a in ids]
    with patch.object(of_new_subs.account_registry, "list_accounts", lambda: metas), \
            patch.object(of_new_subs.platforms, "for_account", lambda _a: of_new_subs.platforms.ONLYFANS), \
            patch.object(of_new_subs.client_pool, "get", lambda _a: client):
        return await of_new_subs.tick(now=now, pause_s=0)


async def case_refresher_sums_the_chart_caches_and_stops_on_429():
    assert of_new_subs.parse_count({"subscribes": [{"count": 3}, {"count": 4}]}) == 7
    assert of_new_subs.parse_count({"subscribes": [{"count": -1}]}) is None and of_new_subs.parse_count([]) is None
    ids = ["7201", "7202"]
    of_new_subs._counts.clear()
    of_new_subs._paused_until = 0.0
    os.environ.pop("REPORTS_SPENDERS_PCT", None)
    off = _Client()
    assert await _tick(off, ids, NOW) == 0 and off.calls == [], "flag off: no OF request"
    os.environ["REPORTS_SPENDERS_PCT"] = "1"
    try:
        c = _Client()
        assert await _tick(c, ids, NOW) == 8, of_new_subs._counts
        assert {by for *_, by in c.calls} == {"new"} and len(c.calls) == 8, c.calls
        assert of_new_subs.counts("7201") == {"24h": 12, "48h": 12, "7d": 12, "30d": 12}
        assert await _tick(c, ids, NOW + timedelta(minutes=29)) == 0 and len(c.calls) == 8, "cached: no new OF call"
        hit = _Client(fail=_Http429())
        assert await _tick(hit, ids, NOW + timedelta(minutes=31)) == 0
        assert len(hit.calls) == 1, "first 429 stops the pass"
        assert await _tick(_Client(), ids, NOW + timedelta(minutes=32)) == 0, "paused after a 429"
    finally:
        os.environ.pop("REPORTS_SPENDERS_PCT", None)
        of_new_subs._paused_until = 0.0
        of_new_subs._counts.clear()


async def case_unparseable_chart_backs_off_instead_of_refetching_every_tick():
    of_new_subs._counts.clear()
    of_new_subs._retry_at.clear()
    of_new_subs._paused_until = 0.0

    class _Junk(_Client):
        def subscribers_chart(self, *, start, end, by):
            self.calls.append((start, end, by))
            return {"subscribes": "nope"}

    os.environ["REPORTS_SPENDERS_PCT"] = "1"
    try:
        c = _Junk()
        assert await _tick(c, ["7301"], NOW) == 0 and len(c.calls) == 1, c.calls
        assert await _tick(c, ["7301"], NOW + timedelta(minutes=1)) == 0 and len(c.calls) == 1, c.calls
    finally:
        os.environ.pop("REPORTS_SPENDERS_PCT", None)
        of_new_subs._retry_at.clear()
        of_new_subs._counts.clear()


with tempfile.TemporaryDirectory() as registry:
    accounts.SESSIONS_DIR = Path(registry)
    accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
    for aid in ("6101",):
        accounts.save_meta(aid, {"id": aid})
    _harness.run()
