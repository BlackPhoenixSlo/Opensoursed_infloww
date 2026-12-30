#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import re  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import _agency_fixtures as fx  # noqa: E402
import accounts  # noqa: E402
import of_client  # noqa: E402
import of_origin  # noqa: E402
import of_reads  # noqa: E402
import of_ws  # noqa: E402
import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import server  # noqa: E402
from slop.lib.of_wire import FakeOF  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
for _aid in (A, B):
    accounts.upsert_account(_aid, nickname=f"creator {_aid}")
MASTER = fx.login_owner("agency_master")

_CHAT_ONE = re.compile(r"^/api2/v2/chats/(\d+)$")
_SIGN_RULES = {
    "static_param": "slop",
    "start": "0",
    "end": "0",
    "checksum_constant": 0,
    "checksum_indexes": [0],
    "format": "{}:{:x}:{:x}:{:x}",
    "prefix": "0",
    "suffix": "0",
}


def _make_client(aid: str) -> of_client.OFClient:
    c = of_client.OFClient({
        "headers": {
            "user_id": aid,
            "x_bc": "0" * 40,
            "x_of_rev": "slop-rev",
            "user_agent": "Mozilla/5.0",
        },
        "cookies": [
            {"name": "auth_id", "value": aid, "domain": ".onlyfans.com", "path": "/"},
            {"name": "sess", "value": f"s-{aid}", "domain": ".onlyfans.com", "path": "/"},
        ],
        "signing": {"rules": _SIGN_RULES},
    })
    c.account_id = aid
    c._x_hash = "0" * 40
    return c


def _chat_row(aid: str, fan_id: int, *, outbound: bool, seen: bool = True, msg_id: int | None = None,
              unread: int = 0) -> dict:
    mid = msg_id or (500_000 + fan_id)
    from_id = int(aid) if outbound else fan_id
    return {
        "withUser": {"id": fan_id, "_view": "s"},
        "lastMessage": {
            "id": mid,
            "text": f"msg-{fan_id}",
            "fromUser": {"id": from_id},
            "isFree": True,
            "price": 0,
            "createdAt": "2026-12-29T18:00:00+00:00",
        },
        "lastReadMessageId": mid if (outbound and seen) else (mid - 10 if outbound else 0),
        "unreadMessagesCount": unread,
        "hasUnread": unread > 0,
        "isMutedNotifications": False,
        "canSendMessage": True,
        "countPinnedMessages": 0,
    }


def _install_get_chat_route(fake: FakeOF, full_rows: dict[tuple[str, int], dict]) -> None:
    def _route(handler, method, u, uid, route, _raw):
        if method != "GET":
            return False
        m = _CHAT_ONE.fullmatch(u.path)
        if not m:
            return False
        fid = int(m.group(1))
        row = full_rows.get((uid, fid)) or _chat_row(uid, fid, outbound=False)
        enriched = {
            **row,
            "withUser": {"id": fid, "name": f"Full Name {fid}", "username": f"u{fid}", "_view": "t"},
        }
        handler._record(uid, route, 200, enriched)
        return True

    fake.extra_routes.append(_route)


def _get_chat_calls(fake: FakeOF, since: int = 0) -> list[dict]:
    with fake.lock:
        return [c for c in fake.calls[since:] if c["route"] == "GET /api2/v2/chats/{id}"]


def _reset(aids: list[str]) -> None:
    relay_coalesce.reset_for_tests()
    for aid in aids:
        relay_cache.invalidate_account(aid)
        server._chats_window_fetched_at.pop(aid, None)
        of_ws.unregister_pump(aid)


def _warm_window(aid: str) -> None:
    r = MASTER.get("/api/of/v2/chats?limit=25&offset=0&order=recent", headers={"X-Account-Id": aid})
    assert r.status_code == 200, r.text


def case_money_rail_12_payers_reuses_live_window_zero_of_calls():
    _reset([A])
    fans = [501 + i for i in range(12)]
    rows = [_chat_row(A, fid, outbound=(i >= 6), seen=True, unread=(1 if i < 3 else 0)) for i, fid in enumerate(fans)]
    with FakeOF(latency_s=0.0) as fake:
        fake.chats[A] = rows
        _install_get_chat_route(fake, {(A, r["withUser"]["id"]): r for r in rows})
        base = f"{fake.origin}/api2/v2"
        ca = _make_client(A)
        of_ws.register_pump(A, SimpleNamespace(connected_at=time.monotonic() - 10.0))
        try:
            with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "API_BASE", base), \
                    patch.object(of_reads, "API_BASE", base), \
                    patch.object(server, "_get_client", lambda *_a, **_k: ca):
                _warm_window(A)
                since = len(fake.calls)
                for cycle in range(2):
                    for i, fid in enumerate(fans):
                        r = MASTER.get(f"/api/of/v2/chats/{fid}",
                                       headers={"X-Account-Id": A, "X-Priority": "background"})
                        assert r.status_code == 200, (cycle, fid, r.text)
                        body = r.json()
                        assert body["lastMessage"]["id"] == 500_000 + fid, body
                        if i >= 6:
                            assert body["lastReadMessageId"] == 500_000 + fid, body
                got = _get_chat_calls(fake, since)
                assert got == [], f"expected 0 background get_chat OF calls for 12 payers, got {len(got)}"
        finally:
            of_ws.unregister_pump(A)


def case_outbound_unseen_and_user_priority_always_hit_of():
    _reset([A])
    seen_fan, unseen_fan, missing_read_fan = 601, 602, 603
    missing_row = _chat_row(A, missing_read_fan, outbound=True, seen=False)
    missing_row.pop("lastReadMessageId", None)
    rows = [
        _chat_row(A, seen_fan, outbound=True, seen=True),
        _chat_row(A, unseen_fan, outbound=True, seen=False),
        missing_row,
    ]
    with FakeOF(latency_s=0.0) as fake:
        fake.chats[A] = rows
        _install_get_chat_route(fake, {(A, r["withUser"]["id"]): r for r in rows})
        base = f"{fake.origin}/api2/v2"
        ca = _make_client(A)
        of_ws.register_pump(A, SimpleNamespace(connected_at=time.monotonic() - 10.0))
        try:
            with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "API_BASE", base), \
                    patch.object(of_reads, "API_BASE", base), \
                    patch.object(server, "_get_client", lambda *_a, **_k: ca):
                _warm_window(A)
                since = len(fake.calls)

                r_bg = MASTER.get(f"/api/of/v2/chats/{seen_fan}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"})
                assert r_bg.status_code == 200
                assert len(_get_chat_calls(fake, since)) == 0

                r_user = MASTER.get(f"/api/of/v2/chats/{seen_fan}", headers={"X-Account-Id": A})
                assert r_user.status_code == 200
                assert r_user.json()["withUser"]["name"] == f"Full Name {seen_fan}", r_user.json()
                assert len(_get_chat_calls(fake, since)) == 1, "user priority must never be poisoned by window reuse"

                for fid in (unseen_fan, missing_read_fan):
                    r = MASTER.get(f"/api/of/v2/chats/{fid}",
                                   headers={"X-Account-Id": A, "X-Priority": "background"})
                    assert r.status_code == 200
                assert len(_get_chat_calls(fake, since)) == 3, "unseen outbound chats must always hit OF"
        finally:
            of_ws.unregister_pump(A)


def case_invalidation_keeps_fan_dirty_until_fresh_window_write():
    _reset([A])
    fan0, fan1 = 701, 702
    rows = [_chat_row(A, fan0, outbound=False), _chat_row(A, fan1, outbound=False)]
    with FakeOF(latency_s=0.0) as fake:
        fake.chats[A] = rows
        _install_get_chat_route(fake, {(A, r["withUser"]["id"]): r for r in rows})
        base = f"{fake.origin}/api2/v2"
        ca = _make_client(A)
        of_ws.register_pump(A, SimpleNamespace(connected_at=time.monotonic() - 10.0))
        try:
            with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "API_BASE", base), \
                    patch.object(of_reads, "API_BASE", base), \
                    patch.object(server, "_get_client", lambda *_a, **_k: ca):
                _warm_window(A)
                relay_cache.invalidate("get_chat", A, match=lambda ex: ex == (fan0,))
                since = len(fake.calls)

                assert MASTER.get(f"/api/of/v2/chats/{fan1}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since)) == 0, "untouched fan stays on live window"

                assert MASTER.get(f"/api/of/v2/chats/{fan0}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since)) == 1, "invalidated fan hits OF"

                k0 = ("get_chat", A, (fan0,))
                relay_cache._cache[k0] = (relay_cache._cache[k0][0], 0.0)
                assert MASTER.get(f"/api/of/v2/chats/{fan0}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since)) == 2, "dirty fan stays dirty past get_chat 30s TTL"

                with relay_cache.write_fence("list_chats", A, WINDOW_KEY) as old_fence:
                    relay_cache.invalidate("get_chat", A, match=lambda ex: ex == (fan1,))
                    assert relay_cache.put("list_chats", A, WINDOW_KEY, {"list": rows}, 60.0, fence=old_fence)
                assert relay_cache.is_get_chat_dirty(A, fan1), "pre-invalidation list_chats write must not clear dirty"

                relay_cache.invalidate("list_chats", A)
                relay_cache.invalidate("get_chat", A, match=lambda ex: ex == (fan0,))
                _warm_window(A)
                since2 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan0}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert MASTER.get(f"/api/of/v2/chats/{fan1}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since2)) == 0, "fresh window write clears dirty marks"

                relay_cache.invalidate("get_chat", A)
                since3 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan0}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since3)) == 1, "account-wide invalidation marks all fans dirty"
        finally:
            of_ws.unregister_pump(A)


def case_mark_landing_during_the_clear_is_kept():
    _reset([A])
    fan0, fan1 = 711, 712
    window = {"list": [_chat_row(A, fan0, outbound=False), _chat_row(A, fan1, outbound=False)]}
    assert relay_cache.put("list_chats", A, WINDOW_KEY, window, 60.0)
    relay_cache.invalidate("get_chat", A, match=lambda ex: ex == (fan0,))
    assert relay_cache.is_get_chat_dirty(A, fan0)

    class _MarkMidClear(dict):
        def items(self):
            read = list(super().items())
            relay_cache.invalidate("get_chat", A, match=lambda ex: ex == (fan1,))
            return read

    relay_cache._get_chat_dirty[A] = _MarkMidClear(relay_cache._get_chat_dirty[A])
    assert relay_cache.put("list_chats", A, WINDOW_KEY, window, 60.0)
    assert not relay_cache.is_get_chat_dirty(A, fan0), "the fresh window clears the older mark"
    assert relay_cache.is_get_chat_dirty(A, fan1), "a mark landing during the clear was lost"
    relay_cache._get_chat_dirty.pop(A, None)


def case_ws_down_stale_unconfirmed_out_of_window_and_account_isolation():
    _reset([A, B])
    fan_in, fan_out = 801, 802
    rows_a = [_chat_row(A, fan_in, outbound=False)]
    with FakeOF(latency_s=0.0) as fake:
        fake.chats[A] = rows_a
        fake.chats[B] = []
        _install_get_chat_route(fake, {(A, fan_in): rows_a[0]})
        base = f"{fake.origin}/api2/v2"
        ca, cb = _make_client(A), _make_client(B)
        try:
            with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                    patch.object(of_client, "API_BASE", base), \
                    patch.object(of_reads, "API_BASE", base), \
                    patch.object(server, "_get_client",
                                 lambda *_a, **_k: ca if server._resolve_account_id(server._request_ctx.get()) == A else cb):
                _warm_window(A)
                since = len(fake.calls)

                assert MASTER.get(f"/api/of/v2/chats/{fan_in}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since)) == 1, "WS down must hit OF"
                relay_cache.invalidate("get_chat", A)
                _warm_window(A)

                of_ws.register_pump(A, SimpleNamespace(connected_at=time.monotonic() + 5.0))
                since2 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan_in}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since2)) == 1, "WS reconnect after window fetch must hit OF"

                of_ws.register_pump(A, SimpleNamespace(connected_at=time.monotonic() - 10.0))
                relay_cache.invalidate("list_chats", A)
                relay_cache.invalidate("get_chat", A)
                _warm_window(A)

                since3 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan_out}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since3)) == 1, "fan outside top-25 window must hit OF"

                of_ws.register_pump(B, SimpleNamespace(connected_at=time.monotonic() - 10.0))
                since4 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan_in}",
                                  headers={"X-Account-Id": B, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since4)) == 1, "strict account isolation"

                relay_cache._unconfirmed.add(("list_chats", A, WINDOW_KEY))
                since5 = len(fake.calls)
                assert MASTER.get(f"/api/of/v2/chats/{fan_in}",
                                  headers={"X-Account-Id": A, "X-Priority": "background"}).status_code == 200
                assert len(_get_chat_calls(fake, since5)) == 1, "unconfirmed restored window must hit OF"
        finally:
            of_ws.unregister_pump(A)
            of_ws.unregister_pump(B)


_harness.run()
