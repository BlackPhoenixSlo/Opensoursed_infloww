#!/usr/bin/env python3
from __future__ import annotations

import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

_harness.bootstrap()

import agency_copy as ac  # noqa: E402
import _agency_fixtures as fx  # noqa: E402
import accounts as registry  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
import push_decide as pd  # noqa: E402
import push_native  # noqa: E402
import push_scope  # noqa: E402
import push_send  # noqa: E402
from db.engine import get_session, sync_database_url  # noqa: E402
from db.models import PushSubscription  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
(registry.ACCOUNTS_DIR / A / "latest.json").write_text("{}")
OWNER_A = fx.login_owner("agency_a_owner")
OWNER_ID, OWNER_ISSUED = auth.parse_cookie_issued(OWNER_A.cookies.get(auth.COOKIE_NAME))

DEAD_FCM_EP = "native:fcm:com.inflowwww.app:" + "f" * 40
DEAD_APNS_EP = "native:apns:tech.rawfocus.app:" + "a" * 64
LIVE_FCM_EP = "native:fcm:com.inflowwww.app:" + "b" * 40

_PLACEMENT_DIR = Path(tempfile.mkdtemp())
_PLACEMENT = _PLACEMENT_DIR / "placement.json"
_PLACEMENT.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-16T00:00:00Z", "by": "test",
    "min_cell_proto": 1,
    "cells": {
        "s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
        "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"},
    },
    "accounts": {f"onlyfans:{A}": "s02"},
}))


def _seed_subs_under_gate(db_path: str, rows: list[tuple[str, str, str]]) -> None:
    with contextlib.closing(sqlite3.connect(db_path)) as db, db:
        db.execute("UPDATE agency_copy_gate SET open = 1")
        db.execute("DELETE FROM push_subscriptions")
        for sid, ep, updated_at in rows:
            db.execute(
                "INSERT INTO push_subscriptions (id, endpoint, p256dh, auth, principal_kind, principal_id,"
                " issued_ms, types, platforms, created_at, updated_at)"
                " VALUES (?, ?, '', '', 'user', ?, ?, '[\"purchases\"]', '{}', ?, ?)",
                (sid, ep, OWNER_ID, OWNER_ISSUED, updated_at, updated_at),
            )
        db.execute("UPDATE agency_copy_gate SET open = 0")


def _purchase_frame(pid: int) -> dict:
    return {"purchase_notified": {"notif_id": str(pid), "fan_id": 4242, "message_id": pid, "amount_cents": 1500,
                                  "created_at": None, "name": "Tom"}, "__account_id": A}


async def _wait_for(pred, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while not pred() and time.monotonic() < end:
        await asyncio.sleep(0.01)
    return pred()


async def case_data_cell_410_not_resent_across_events_and_reloads() -> None:
    db_path = ac.db_path(sync_database_url())
    ac.install(sync_database_url(), "data")
    ts = "2026-12-16 08:00:00"
    _seed_subs_under_gate(db_path, [
        ("dead-fcm", DEAD_FCM_EP, ts),
        ("dead-apns", DEAD_APNS_EP, ts),
        ("live-fcm", LIVE_FCM_EP, ts),
    ])

    sends: dict[str, int] = {"dead-fcm": 0, "dead-apns": 0, "live-fcm": 0}
    ep_to_id = {DEAD_FCM_EP: "dead-fcm", DEAD_APNS_EP: "dead-apns", LIVE_FCM_EP: "live-fcm"}
    control_posts: list[dict] = []
    gone_ms = int(datetime(2026, 12, 16, 8, 5, 0, tzinfo=timezone.utc).timestamp() * 1000)

    async def fake_native_send(provider, topic, token, payload, urgency, client, fence):
        ep = push_native.endpoint(provider, topic, token)
        sid = ep_to_id[ep]
        sends[sid] += 1
        if sid == "dead-fcm":
            return pd.Sent(410)
        if sid == "dead-apns":
            return pd.Sent(410, gone_ms=gone_ms)
        return pd.Sent(200)

    async def fake_control(req: httpx.Request) -> httpx.Response:
        control_posts.append({
            "method": req.method,
            "url": str(req.url),
            "auth": req.headers.get("authorization"),
            "body": json.loads(req.content),
        })
        return httpx.Response(200, json={"ok": True})

    real_client = httpx.AsyncClient

    def make_client(**kw):
        return real_client(transport=httpx.MockTransport(fake_control), **kw)

    env = {
        "OI_CELL_MAP": str(_PLACEMENT),
        "OI_CELL_ID": "s02",
        "OI_CELL_ROLE": "data",
        "OI_ACCOUNTS": f"onlyfans:{A}",
        "OI_EPOCH": "1",
        "OI_CELL_CONTROL_URL": "http://control.cells.test",
        "OI_CELL_COPY_KEY": "cell-copy-secret",
    }
    try:
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(push_native, "enabled", return_value=True), \
             mock.patch.object(push_native, "send", side_effect=fake_native_send), \
             mock.patch.object(httpx, "AsyncClient", side_effect=make_client):
            await push_send.stop()
            push_scope.clear()
            push_send._platforms.clear()
            push_send._marks = None
            push_send._n.clear()
            await push_send.start()

            for i in range(1, 4):
                push_send.offer(_purchase_frame(1000 + i))
                assert await _wait_for(lambda n=i: sends["live-fcm"] >= n), sends
                await asyncio.sleep(0.05)
                if i < 3:
                    await ac._reload_push(db_path)
    finally:
        await push_send.stop()
        ac.install(sync_database_url(), "control")

    print(f"MEASURED sends across 3 events: {sends}, control_posts={len(control_posts)}")
    assert sends["dead-fcm"] == 1, f"dead FCM resent: {sends}"
    assert sends["dead-apns"] == 1, f"dead APNs resent: {sends}"
    assert sends["live-fcm"] == 3, f"live FCM missed sends: {sends}"
    assert len(control_posts) == 2, f"expected 2 prune calls to Control, got {control_posts}"
    by_id = {p["body"]["id"]: p for p in control_posts}
    assert by_id["dead-fcm"]["url"] == "http://control.cells.test/fleet/push/prune"
    assert by_id["dead-fcm"]["auth"] == "Bearer cell-copy-secret"
    assert by_id["dead-fcm"]["body"]["endpoint"] == DEAD_FCM_EP
    assert by_id["dead-apns"]["body"]["gone_ms"] == gone_ms


async def case_data_cell_control_unreachable_still_skips_dead_token_and_reregister_re_enables() -> None:
    db_path = ac.db_path(sync_database_url())
    ac.install(sync_database_url(), "data")
    ts1 = "2026-12-16 08:00:00"
    ts2 = "2026-12-16 09:00:00"
    _seed_subs_under_gate(db_path, [("dead-fcm", DEAD_FCM_EP, ts1), ("live-fcm", LIVE_FCM_EP, ts1)])

    sends: dict[str, int] = {"dead-fcm": 0, "live-fcm": 0}
    fail_dead = [True]

    async def fake_native_send(provider, topic, token, payload, urgency, client, fence):
        ep = push_native.endpoint(provider, topic, token)
        sid = "dead-fcm" if ep == DEAD_FCM_EP else "live-fcm"
        sends[sid] += 1
        if sid == "dead-fcm" and fail_dead[0]:
            return pd.Sent(410)
        return pd.Sent(200)

    async def down_control(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("control down")

    real_client = httpx.AsyncClient
    env = {
        "OI_CELL_MAP": str(_PLACEMENT),
        "OI_CELL_ID": "s02",
        "OI_CELL_ROLE": "data",
        "OI_ACCOUNTS": f"onlyfans:{A}",
        "OI_EPOCH": "1",
        "OI_CELL_CONTROL_URL": "http://control.cells.test",
        "OI_CELL_COPY_KEY": "cell-copy-secret",
    }
    try:
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(push_native, "enabled", return_value=True), \
             mock.patch.object(push_native, "send", side_effect=fake_native_send), \
             mock.patch.object(httpx, "AsyncClient", side_effect=lambda **kw: real_client(
                 transport=httpx.MockTransport(down_control), **kw)):
            await push_send.stop()
            push_scope.clear()
            await push_send.start()

            push_send.offer(_purchase_frame(2001))
            assert await _wait_for(lambda: sends["live-fcm"] >= 1), sends
            await asyncio.sleep(0.05)
            await ac._reload_push(db_path)

            push_send.offer(_purchase_frame(2002))
            assert await _wait_for(lambda: sends["live-fcm"] >= 2), sends
            await asyncio.sleep(0.05)
            assert sends["dead-fcm"] == 1, f"dead token resent while control down: {sends}"

            fail_dead[0] = False
            _seed_subs_under_gate(db_path, [("dead-fcm", DEAD_FCM_EP, ts2), ("live-fcm", LIVE_FCM_EP, ts1)])
            await ac._reload_push(db_path)
            push_send.offer(_purchase_frame(2003))
            assert await _wait_for(lambda: sends["dead-fcm"] >= 2 and sends["live-fcm"] >= 3), sends
    finally:
        await push_send.stop()
        ac.install(sync_database_url(), "control")


async def case_control_fleet_push_prune_auth_delete_and_gone_ms_fence() -> None:
    ac.install(sync_database_url(), "control")
    old_ts = datetime(2026, 12, 16, 8, 0, 0)
    new_ts = datetime(2026, 12, 16, 8, 10, 0)
    gone_ms = int(datetime(2026, 12, 16, 8, 5, 0, tzinfo=timezone.utc).timestamp() * 1000)

    from sqlalchemy import delete
    async with get_session() as s:
        await s.execute(delete(PushSubscription))
        s.add_all([
            PushSubscription(id="ctl-dead", endpoint=DEAD_FCM_EP, p256dh="", auth="",
                             principal_kind="user", principal_id=OWNER_ID, issued_ms=OWNER_ISSUED,
                             types='["purchases"]', platforms="{}", created_at=old_ts, updated_at=old_ts),
            PushSubscription(id="ctl-fresh", endpoint=DEAD_APNS_EP, p256dh="", auth="",
                             principal_kind="user", principal_id=OWNER_ID, issued_ms=OWNER_ISSUED,
                             types='["purchases"]', platforms="{}", created_at=old_ts, updated_at=new_ts),
        ])

    with mock.patch.object(ac, "caller", side_effect=lambda h: "s02" if h == "Bearer good" else None):
        r_bad = await ac.take_push_prune({"id": "ctl-dead", "endpoint": DEAD_FCM_EP}, authorization="Bearer bad")
        assert r_bad.status_code == 403

        r_ok = await ac.take_push_prune({"id": "ctl-dead", "endpoint": DEAD_FCM_EP, "why": "push service 410"},
                                        authorization="Bearer good")
        assert r_ok == {"ok": True}

        r_fenced = await ac.take_push_prune(
            {"id": "ctl-fresh", "endpoint": DEAD_APNS_EP, "gone_ms": gone_ms, "why": "push service 410"},
            authorization="Bearer good",
        )
        assert r_fenced == {"ok": True}

    async with get_session() as s:
        left = set((await s.execute(select(PushSubscription.id))).scalars().all())
    assert "ctl-dead" not in left, f"dead row not deleted on control: {left}"
    assert "ctl-fresh" in left, f"re-registered row deleted despite gone_ms fence: {left}"


def main() -> None:
    for fn in (
        case_data_cell_410_not_resent_across_events_and_reloads,
        case_data_cell_control_unreachable_still_skips_dead_token_and_reregister_re_enables,
        case_control_fleet_push_prune_auth_delete_and_gone_ms_fence,
    ):
        asyncio.run(fn())
        print(f"ok   {fn.__name__}")


if __name__ == "__main__":
    main()
