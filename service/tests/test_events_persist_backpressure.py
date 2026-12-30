#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import time  # noqa: E402
from unittest import mock  # noqa: E402

import accounts as account_registry  # noqa: E402
import event_transcoder  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import server  # noqa: E402
from db import of_writer, repo  # noqa: E402
from db.engine import engine  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event as sa_event  # noqa: E402

_ACCT = "6101"
_FAN = 771001


def _dm(mid: int) -> dict:
    return {
        "__account_id": _ACCT,
        "api2_chat_message": {"id": mid, "text": "hello", "fromUser": {"id": _FAN}},
    }


def _typing(n: int) -> dict:
    return {"__account_id": _ACCT, "typing": {"id": _FAN, "n": n}}


def _toast(n: int) -> dict:
    return {
        "__account_id": _ACCT,
        "toasts": [{"id": f"t-{n}", "type": "like", "fromUser": {"id": _FAN, "name": "Fan"}}],
    }


def _enq(ev: dict) -> None:
    events_persist.enqueue(
        ev["__account_id"],
        events.ed.first_key(ev),
        {k: v for k, v in ev.items() if not k.startswith("__")},
        ev,
    )


def _assert_scalar_stats(d: dict, label: str) -> None:
    for k, v in d.items():
        assert isinstance(v, (bool, int, float)), f"{label}[{k!r}] must be scalar count/age, got {type(v).__name__}"
        assert _ACCT not in str(k) and str(_FAN) not in str(k)


async def case_persist_stats_tracks_depth_oldest_age_and_no_pii():
    assert hasattr(events_persist, "stats"), "events_persist.stats() missing"
    orig_q = events_persist._persist_queue
    events_persist._persist_queue = events_persist._Lanes(100)
    try:
        _enq(_dm(1))
        await asyncio.sleep(0.03)
        _enq(_typing(1))
        _enq(_toast(1))
        st = events_persist.stats()
        _assert_scalar_stats(st, "persist")
        assert st["queued"] == 3 and st["queued_dms"] == 1 and st["queued_rest"] == 2, st
        assert st["oldest_age_ms"] >= 20.0, f"expected oldest_age_ms >= 20ms, got {st['oldest_age_ms']}"
    finally:
        events_persist._persist_queue = orig_q


async def case_burst_2400_zero_displaced_and_dm_overflow_triggers_poll_recovery():
    orig_q = events_persist._persist_queue
    before_drops = events_persist._persist_drops
    before_dm = events_persist._persist_dm_drops
    events_persist._persist_queue = events_persist._Lanes(events_persist._PERSIST_QUEUE_MAX)
    try:
        for i in range(1600):
            _enq(_typing(i))
        for i in range(500):
            _enq(_toast(i))
        for i in range(300):
            _enq(_dm(10_000 + i))
        displaced = events_persist._persist_drops - before_drops
        assert displaced == 0, f"2400-frame burst displaced {displaced} frames"
        assert hasattr(events_persist, "stats"), "events_persist.stats() missing"
        st = events_persist.stats()
        assert st["dm_drops"] - before_dm == 0, st
        assert st["queued"] == 2400 and st["queued_dms"] == 300 and st["queued_rest"] == 2100, st
    finally:
        events_persist._persist_queue = orig_q

    import webhook_dispatch
    scrapes: list[tuple] = []

    async def _fake_scrape(account_id, fan_id, source, *, peek_only=False):
        scrapes.append((account_id, fan_id, source, peek_only))
        return True

    real_scrape = webhook_dispatch.enqueue_fan_scrape
    webhook_dispatch.enqueue_fan_scrape = _fake_scrape
    events_persist._persist_queue = events_persist._Lanes(3)
    before_dropped = events_persist.stats()["dropped"]
    before_dm2 = events_persist.stats()["dm_drops"]
    try:
        for mid in (1, 2, 3, 4):
            _enq(_dm(mid))
        await asyncio.sleep(0)
        st2 = events_persist.stats()
        assert st2["dropped"] - before_dropped == 1, st2
        assert st2["dm_drops"] - before_dm2 == 1, st2
        assert scrapes == [(_ACCT, _FAN, events_persist.DM_DROPPED_SOURCE, True)], scrapes
    finally:
        webhook_dispatch.enqueue_fan_scrape = real_scrape
        events_persist._persist_queue = orig_q


async def case_touch_fan_caps_db_pool_concurrency():
    active = 0
    peak = 0

    class _FakeRes:
        def first(self):
            return None

    class _FakeSess:
        async def execute(self, *_a, **_kw):
            await asyncio.sleep(0.03)
            return _FakeRes()

    @contextlib.asynccontextmanager
    async def _fake_get_session():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            yield _FakeSess()
        finally:
            active -= 1

    real_gs = event_transcoder.get_session
    event_transcoder.get_session = _fake_get_session
    try:
        payloads = [{"fromUser": {"id": 9000 + i, "name": f"Fan {i}", "username": f"f{i}"}} for i in range(24)]
        await asyncio.gather(*(event_transcoder._touch_fan_from_event(_ACCT, p) for p in payloads))
    finally:
        event_transcoder.get_session = real_gs

    assert peak <= 2, f"_touch_fan_from_event checked out {peak} concurrent DB sessions (cap <= 2)"


async def case_claim_events_batches_sql_and_preserves_first_winner_and_blocked():
    account_registry.upsert_account(_ACCT, nickname=f"n{_ACCT}")
    inserts: list[str] = []

    def _on_sql(_conn, _cur, statement, *_a):
        if "INSERT INTO event_inbox" in statement:
            inserts.append(statement)

    def _row(acct: str, pid: str, *, event_type: str | None = "toasts") -> dict:
        return {
            "account_id": acct,
            "source": "of_ws",
            "provider_event_id": pid,
            "event_type": event_type,
            "payload": {},
        }

    of_writer.start()
    sa_event.listen(engine.sync_engine, "before_cursor_execute", _on_sql)
    try:
        items = [
            [_row(_ACCT, "dup:1")],
            [_row(_ACCT, "dup:1")],
            [_row("blocked-acct", "blk:1")],
            *([_row(_ACCT, f"u:{i}")] for i in range(22)),
        ]
        out = await asyncio.gather(*(repo.claim_events(it) for it in items))
        assert len(inserts) == 1, f"expected 1 batched INSERT INTO event_inbox for 24 writable claims, got {len(inserts)}"
        assert out[0] == {"dup:1"} and out[1] == set(), (out[0], out[1])
        assert out[2] is None, out[2]
        assert all(out[3 + i] == {f"u:{i}"} for i in range(22)), out[3:]

        bad_res = await asyncio.gather(
            repo.claim_events([_row(_ACCT, "good:before")]),
            repo.claim_events([_row(_ACCT, "bad:null-type", event_type=None)]),
            repo.claim_events([_row(_ACCT, "good:after")]),
            return_exceptions=True,
        )
        assert bad_res[0] == {"good:before"}, bad_res[0]
        assert isinstance(bad_res[1], Exception), bad_res[1]
        assert bad_res[2] == {"good:after"}, bad_res[2]
    finally:
        sa_event.remove(engine.sync_engine, "before_cursor_execute", _on_sql)
        await of_writer.stop()


async def case_sse_displacement_and_admin_events_stats_auth_gate():
    assert hasattr(events, "ring_stats"), "events.ring_stats() missing"
    before_disp = events.sse_stats().get("displaced", 0)
    q = await events.subscribe("all")
    try:
        for i in range(events._QUEUE_MAX + 5):
            events._put(events._subs[q], events.ew.Frame({"typing": {"id": i}}))
        st = events.sse_stats()
        assert st["displaced"] - before_disp == 5, st
        assert any(s.get("displaced") == 5 for s in st["streams"]), st["streams"]
    finally:
        await events.unsubscribe("all", q)

    with mock.patch.object(server, "_effective_share_token", return_value="guard-secret-token"):
        client = TestClient(server.app)
        unauth = client.get("/admin/events/stats")
        assert unauth.status_code == 401, f"expected 401 without auth/share token, got {unauth.status_code}"
        share_only = client.get("/admin/events/stats", cookies={server._SHARE_COOKIE: "guard-secret-token"})
        assert share_only.status_code == 401, f"expected 401 without signed-in session, got {share_only.status_code}"
        reg = client.post("/auth/register", json={"username": "persist_guard_owner", "password": "guard-password-123"})
        assert reg.status_code == 200, (reg.status_code, reg.text[:200])
        authed = client.get("/admin/events/stats")
        assert authed.status_code == 200, (authed.status_code, authed.text[:200])
        body = authed.json()
        assert "persist" not in body and "ring" not in body, list(body.keys())
        assert "persist" in body["sse"] and "ring" in body["sse"], list(body["sse"].keys())
        _assert_scalar_stats(body["sse"]["persist"], "admin.sse.persist")
        _assert_scalar_stats(body["sse"]["ring"], "admin.sse.ring")


_harness.run(
    case_persist_stats_tracks_depth_oldest_age_and_no_pii,
    case_burst_2400_zero_displaced_and_dm_overflow_triggers_poll_recovery,
    case_touch_fan_caps_db_pool_concurrency,
    case_claim_events_batches_sql_and_preserves_first_winner_and_blocked,
    case_sse_displacement_and_admin_events_stats_auth_gate,
)
