#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import _agency_fixtures as fx  # noqa: E402
import account_page  # noqa: E402
import accounts  # noqa: E402
import automation_executor as ax  # noqa: E402
import of_client  # noqa: E402
import of_origin  # noqa: E402
import of_reads  # noqa: E402
import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import server  # noqa: E402
import unread_total  # noqa: E402
from slop.lib.of_wire import FakeOF  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["creator_a"], IDS["creator_b"]
EXTRA = [str(91000000 + i) for i in range(11)]
ALL_IDS = [A, B, *EXTRA]
for _aid in ALL_IDS:
    accounts.upsert_account(_aid, nickname=f"creator {_aid}")
MASTER = fx.login_owner("agency_master")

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


def _make_client(aid: str, origin: str) -> of_client.OFClient:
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


def _reset(aids: list[str]) -> None:
    relay_coalesce.reset_for_tests()
    for aid in aids:
        relay_cache.invalidate_account(aid)
        account_page.invalidate(aid)
        unread_total._held.pop(aid, None)
        unread_total._shown.pop(aid, None)


def _me_calls(fake: FakeOF, since: int = 0) -> list[dict]:
    with fake.lock:
        return [c for c in fake.calls[since:] if c["route"] == "GET /api2/v2/users/me"]


def _with_fake_of(aids: list[str]):
    fake = FakeOF(latency_s=0.0)
    for aid in aids:
        fake.profiles[aid] = {
            "id": int(aid),
            "username": f"c{aid}",
            "name": f"Creator {aid}",
            "subscribePrice": 9.99,
            "chatMessagesCount": 2,
        }
    return fake


def case_socket_open_primes_users_me_for_13_creators_against_fake_of():
    _reset(ALL_IDS)
    with _with_fake_of(ALL_IDS) as fake:
        base = f"{fake.origin}/api2/v2"
        clients = {aid: _make_client(aid, fake.origin) for aid in ALL_IDS}
        with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "API_BASE", base), \
                patch.object(of_reads, "API_BASE", base), \
                patch.object(server, "_get_client", lambda *_a, **_k: clients[server._resolve_account_id(server._request_ctx.get())]), \
                patch.object(ax, "_make_client", lambda aid: clients[str(aid)]):
            for aid in ALL_IDS:
                unread_total.socket_opened(clients[aid])
            assert len(_me_calls(fake)) == len(ALL_IDS), len(_me_calls(fake))
            since = len(fake.calls)

            for aid in ALL_IDS:
                r1 = MASTER.get("/api/of/v2/users/me?max_age=1800", headers={"X-Account-Id": aid})
                assert r1.status_code == 200 and str(r1.json()["id"]) == aid, r1.text
                r2 = MASTER.get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
                assert r2.status_code == 200 and str(r2.json()["id"]) == aid, r2.text
                price = asyncio.run(account_page.subscribe_price_cents(aid))
                assert price == 999, price

            extra = _me_calls(fake, since)
            assert extra == [], f"expected 0 extra /users/me calls after socket_opened, got {len(extra)}"
            assert all(aid in account_page._cache for aid in ALL_IDS)


def case_identity_max_age_survives_60s_plain_expiry_while_plain_rereads():
    _reset([A])
    with _with_fake_of([A]) as fake:
        base = f"{fake.origin}/api2/v2"
        client = _make_client(A, fake.origin)
        with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "API_BASE", base), \
                patch.object(of_reads, "API_BASE", base), \
                patch.object(server, "_get_client", lambda *_a, **_k: client):
            unread_total.socket_opened(client)
            assert len(_me_calls(fake)) == 1
            since = len(fake.calls)

            plain_key = ("users_me", A, ("users_me",))
            assert plain_key in relay_cache._cache, "plain users_me must be primed"
            relay_cache._cache[plain_key] = (relay_cache._cache[plain_key][0], 0.0)

            r_long = MASTER.get("/api/of/v2/users/me?max_age=1800", headers={"X-Account-Id": A})
            assert r_long.status_code == 200 and str(r_long.json()["id"]) == A
            assert _me_calls(fake, since) == [], "max_age=1800 must stay warm for 30m after socket_opened"

            r_plain = MASTER.get("/api/of/v2/users/me", headers={"X-Account-Id": A})
            assert r_plain.status_code == 200
            assert len(_me_calls(fake, since)) == 1, "plain /users/me still re-reads past 60s"


def case_write_fence_drops_stale_socket_open_and_invalidation_clears_both():
    _reset([A, B])
    with _with_fake_of([A, B]) as fake:
        base = f"{fake.origin}/api2/v2"
        ca, cb = _make_client(A, fake.origin), _make_client(B, fake.origin)
        orig_me = ca.me

        def busting_me():
            out = orig_me()
            relay_cache.invalidate("users_me", A)
            return out

        ca.me = busting_me
        with patch.object(of_origin, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "OF_WEB_ORIGIN", fake.origin), \
                patch.object(of_client, "API_BASE", base), \
                patch.object(of_reads, "API_BASE", base):
            unread_total.socket_opened(ca)
            assert relay_cache.peek("users_me", A, ("users_me",)) is None
            assert relay_cache.peek("users_me", A, ("users_me", "max_age", 1800)) is None
            assert A not in account_page._cache

            unread_total.socket_opened(cb)
            assert relay_cache.peek_fresh("users_me", B, ("users_me",)) is not None
            assert relay_cache.peek_fresh("users_me", A, ("users_me",)) is None, "strict account scoping"
            assert relay_cache.invalidate("users_me", B) >= 2
            assert relay_cache.peek("users_me", B, ("users_me", "max_age", 1800)) is None


_harness.run()
