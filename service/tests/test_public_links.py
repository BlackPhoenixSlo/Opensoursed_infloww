#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import actor_token  # noqa: E402
import link_share_api  # noqa: E402
import public_links  # noqa: E402
import tracking_links_api  # noqa: E402
from db.engine import get_session, sync_database_url  # noqa: E402
from db.models import Account, LinkShare, TrackingLink  # noqa: E402

A2, A3, A1 = "9100002", "9100003", "9100001"
KEYS = {"s02": "k2" * 24, "s03": "k3" * 24}
_dir = Path(tempfile.mkdtemp(prefix="public_links_"))
PLACEMENT = _dir / "placement.json"
PLACEMENT.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "min_cell_proto": 1,
    "cells": {"s01": {"role": "control", "relay": "10.0.0.1:8801", "epoch": 1},
              "s02": {"role": "data", "relay": "10.0.0.2:8802", "epoch": 4},
              "s03": {"role": "data", "relay": "10.0.0.3:8803", "epoch": 2, "state": "live"}},
    "accounts": {f"onlyfans:{A2}": "s02", f"onlyfans:{A3}": "s03", f"onlyfans:{A1}": "s01"}}))
ACTOR_PUB = actor_token.new_key(_dir)
CONTROL = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "control", "OI_CELL_ID": "s01", "OI_ACCOUNTS": f"onlyfans:{A1}",
           "OI_CELL_COPY_KEYS": ",".join(f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in KEYS.items()),
           "OI_CELL_ACTOR_KEY_FILE": str(_dir / "actor_ed25519.pem"), "OI_CELL_ACTOR_PUBKEY": ACTOR_PUB}
DATA = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "data", "OI_CELL_ID": "s02",
        "OI_ACCOUNTS": f"onlyfans:{A2}", "OI_CELL_CONTROL_URL": "http://control.cells.test/",
        "OI_CELL_COPY_KEY": KEYS["s02"], "OI_CELL_ACTOR_PUBKEY": ACTOR_PUB}
DB = public_links._db_path()
public_links.install(sync_database_url())


@contextmanager
def _env(values: dict):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextmanager
def _http(answer):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        got = answer(request)
        if isinstance(got, Exception):
            raise got
        return got
    public_links._http = None
    public_links.httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    try:
        yield seen
    finally:
        public_links.httpx.AsyncClient = real
        public_links._http = None


def _client() -> TestClient:
    app = FastAPI()
    for r in (tracking_links_api.router, link_share_api.router, public_links.router, public_links.cell_router):
        app.include_router(r)
    return TestClient(app)


def _reset() -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(TrackingLink))
            await s.execute(delete(LinkShare))
            for aid in (A1, A2, A3):
                if await s.get(Account, aid) is None:
                    s.add(Account(id=aid))
    asyncio.run(go())
    public_links._scanned.clear()
    with public_links._db(DB) as db:
        db.execute("DELETE FROM public_keys")
        db.execute("DELETE FROM public_key_conflicts")


def _held() -> list[tuple]:
    with public_links._db(DB) as db:
        return db.execute("SELECT kind, key, platform, account_id FROM public_keys ORDER BY kind, key").fetchall()


PLACED = json.loads(PLACEMENT.read_text())["accounts"]


def case_take_refuses_another_creators_key_including_an_unplaced_holder():
    _reset()
    assert public_links.take(DB, "slug", "promo", "onlyfans", A2) is public_links.Reservation.CREATED
    assert public_links.take(DB, "slug", "promo", "onlyfans", A3) is public_links.Reservation.TAKEN
    assert public_links.take(DB, "slug", "promo", "onlyfans", A2) is public_links.Reservation.HELD
    with public_links._db(DB) as db:
        db.execute("INSERT INTO public_keys (kind, key, platform, account_id) VALUES ('slug', 'old', 'onlyfans', '777')")
    assert public_links.take(DB, "slug", "old", "onlyfans", A3) is public_links.Reservation.TAKEN
    assert _held() == [("slug", "old", "onlyfans", "777"), ("slug", "promo", "onlyfans", A2)]
    assert public_links.seed(DB, "s03", [{"kind": "slug", "key": "promo", "platform": "onlyfans", "account_id": A3},
                                         {"kind": "slug", "key": "stray", "platform": "onlyfans", "account_id": A2},
                                         {"kind": "slug", "key": "mine", "platform": "onlyfans", "account_id": A3}],
                             PLACED) == (1, 1)
    assert ("slug", "stray", "onlyfans", A2) not in _held() and ("slug", "mine", "onlyfans", A3) in _held()
    public_links.drop(DB, "slug", "promo", "onlyfans", A3)
    assert ("slug", "promo", "onlyfans", A2) in _held(), "a release by another Creator frees nothing"

    with _env(CONTROL):
        assert _client().get("/t/promo", follow_redirects=False).status_code == 503


def case_failed_create_keeps_preexisting_control_claims():
    _reset()
    slug = "reserved"
    public_links.take(DB, "slug", slug, "onlyfans", A1)
    with public_links._db(DB) as db:
        db.execute("CREATE TRIGGER reject_test_tracking_link BEFORE INSERT ON tracking_links"
                   " BEGIN SELECT RAISE(ABORT, 'test insert refused'); END")
    try:
        with _env(CONTROL):
            r = _client().post("/admin/tracking-links", json={
                "account_id": A1, "slug": slug, "name": "Promo", "target_url": "x.com/a"})
            assert r.status_code == 409, r.text
        assert _held() == [("slug", slug, "onlyfans", A1)]
    finally:
        with public_links._db(DB) as db:
            db.execute("DROP TRIGGER reject_test_tracking_link")


def case_control_endpoint_needs_the_cells_copy_key_and_its_placed_creator():
    _reset()
    c = _client()
    body = {"kind": "slug", "key": "promo", "platform": "onlyfans", "account_id": A2}
    with _env(CONTROL):
        assert c.post("/fleet/public-keys", json=body).status_code == 403
        r = c.post("/fleet/public-keys", json=body, headers={"Authorization": f"Bearer {KEYS['s03']}"})
        assert r.status_code == 403 and r.json()["detail"]["error"] == "not_owner", r.text
        assert c.post("/fleet/public-keys", json=body, headers={"Authorization": f"Bearer {KEYS['s02']}"}).json() \
            == {"held": True, "created": True}
        assert c.post("/fleet/public-keys", json=body, headers={"Authorization": f"Bearer {KEYS['s02']}"}) \
            .status_code == 409
        r = c.post("/fleet/public-keys", json={**body, "account_id": A3},
                   headers={"Authorization": f"Bearer {KEYS['s03']}"})
        assert r.status_code == 409 and r.json()["detail"]["error"] == "slug_taken", r.text
        r = c.post("/fleet/public-keys", json={**body, "kind": "other"}, headers={"Authorization": f"Bearer {KEYS['s02']}"})
        assert r.status_code == 422
        c.post("/fleet/public-keys/release", json=body, headers={"Authorization": f"Bearer {KEYS['s02']}"})
    assert _held() == []


def _control_says(status: int):
    def answer(request):
        if request.url.path == "/fleet/public-keys":
            if request.headers["authorization"] != f"Bearer {KEYS['s02']}":
                return httpx.Response(403)
            return httpx.Response(status, json={"held": True, "created": True} if status == 200 else {"detail": {"error": "slug_taken"}})
        return httpx.Response(200, json={"released": True})
    return answer


def case_data_cell_holds_the_slug_on_control_before_insert_and_suffixes_a_taken_one():
    _reset()
    c = _client()
    with _env(DATA), _http(_control_says(200)) as seen:
        r = c.post("/admin/tracking-links", json={"account_id": A2, "name": "Promo", "target_url": "x.com/a",
                                                  "slug": "promo"})
        assert r.status_code == 200 and r.json()["slug"] == "promo", r.text
        assert [json.loads(q.content) for q in seen] == [{"kind": "slug", "key": "promo", "platform": "onlyfans",
                                                           "account_id": A2}]
    with _env(DATA), _http(_control_says(409)) as seen:
        r = c.post("/admin/tracking-links", json={"account_id": A2, "name": "Promo", "target_url": "x.com/a",
                                                  "slug": "taken"})
        assert r.status_code == 409 and len(seen) == 6, (r.status_code, len(seen))
        assert all(json.loads(q.content)["key"].startswith("taken") for q in seen)

    def first_taken(request):
        return httpx.Response(409 if json.loads(request.content)["key"] == "shop" else 200, json={"created": True})
    with _env(DATA), _http(first_taken):
        r = c.post("/admin/tracking-links", json={"account_id": A2, "name": "Shop", "target_url": "x.com/a",
                                                  "slug": "shop"})
        assert r.status_code == 200 and r.json()["slug"].startswith("shop-"), r.text
    with _env(DATA), _http(lambda _r: httpx.ConnectError("down")):
        r = c.post("/admin/tracking-links", json={"account_id": A2, "name": "Down", "target_url": "x.com/a"})
        assert r.status_code == 503 and r.json()["detail"]["error"] == "control_unreachable", r.text

    async def slugs():
        async with get_session() as s:
            return sorted((await s.scalars(select(TrackingLink.slug))).all())
    got = asyncio.run(slugs())
    assert len(got) == 2 and got[0] == "promo" and got[1].startswith("shop-"), got
    link = next(x for x in c.get("/admin/tracking-links", params={"account_id": A2}).json()["links"]
                if x["slug"] == "promo")
    with _env(DATA), _http(_control_says(200)) as seen:
        assert c.delete(f"/admin/tracking-links/{link['id']}").status_code == 200
        assert [q.url.path for q in seen] == ["/fleet/public-keys/release"]
        assert json.loads(seen[0].content)["key"] == "promo"


def case_old_control_claim_response_fails_closed_without_retrying():
    _reset()
    for body in ({"held": True}, {"held": True, "created": False}):
        with _env(DATA), _http(lambda _q: httpx.Response(200, json=body)) as seen:
            r = _client().post("/admin/tracking-links", json={"account_id": A2, "name": "Promo", "target_url": "x.com/a"})
            assert r.status_code == 503 and r.json()["detail"]["error"] == "public_keys_protocol_mismatch", r.text
            assert [q.url.path for q in seen] == ["/fleet/public-keys"]


def case_share_key_is_held_as_a_hash_and_released_on_revoke():
    _reset()
    c = _client()
    with _env(DATA), _http(_control_says(200)) as seen:
        r = c.post("/admin/link-shares", json={"account_id": A2, "kind": "trial", "name": "Week", "of_ids": [5]})
        assert r.status_code == 200, r.text
        secret = r.json()["path"].rsplit(".", 1)[1]
        assert json.loads(seen[0].content) == {"kind": "share", "key": hashlib.sha256(secret.encode()).hexdigest(),
                                               "platform": "onlyfans", "account_id": A2}
        assert secret not in seen[0].content.decode()
        c.delete(f"/admin/link-shares/{r.json()['id']}", params={"account_id": A2})
        assert seen[-1].url.path == "/fleet/public-keys/release"


def _cell_answers(down=()):
    def answer(request):
        if request.url.host in down:
            return httpx.ConnectError("down")
        return httpx.Response(302, headers={"location": "https://onlyfans.com/a2", "x-secret": "no",
                                           "X-Public-Link-Owner-Verified": request.headers["x-public-link-owner"]},
                              content=json.dumps({"seen": dict(request.headers),
                                                  "url": str(request.url)}).encode())
    return answer


def case_control_proxies_the_public_link_to_the_owning_cell():
    _reset()
    public_links.take(DB, "slug", "promo", "onlyfans", A2)
    public_links.take(DB, "slug", "three", "onlyfans", A3)
    c = _client()
    with _env(CONTROL), _http(_cell_answers(down=("10.0.0.3",))) as seen:
        r = c.get("/t/promo?utm=x", headers={"Cookie": "chatterly_session=abc", "User-Agent": "UA/1",
                                             "X-Forwarded-For": "203.0.113.9", "X-Cell-Expect": "s01.1"},
                  follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "https://onlyfans.com/a2", r.text
        assert "x-secret" not in r.headers and "x-public-link-owner-verified" not in r.headers
        sent = seen[0]
        assert str(sent.url) == "http://10.0.0.2:8802/t/promo?utm=x"
        assert sent.headers["x-public-link-owner"] == f"onlyfans:{A2}"
        assert sent.headers["x-cell-expect"] == "s02.4" and sent.headers["x-forwarded-for"] == "203.0.113.9"
        assert sent.headers["user-agent"] == "UA/1" and "cookie" not in sent.headers
        r = c.post("/t/promo/verify", json={"token": "t"}, follow_redirects=False)
        assert r.status_code == 302 and seen[-1].method == "POST" and json.loads(seen[-1].content) == {"token": "t"}
        r = c.get("/t/three", follow_redirects=False)
        assert r.status_code == 503 and r.headers["content-type"].startswith("text/html")
        assert "not available right now" in r.text and "onlyfans" not in r.text
        r = c.post("/t/three/verify", json={"token": "t"})
        assert r.status_code == 503 and r.headers["content-type"] == "application/json"
        n = len(seen)
        assert c.get("/t/unknown", follow_redirects=False).status_code == 503 and len(seen) == n


def case_control_serves_its_own_creators_row_only():
    _reset()

    async def seed():
        async with get_session() as s:
            s.add(TrackingLink(account_id=A1, name="Own", slug="own", target_url="https://a.com/1", click_count=0))
            s.add(TrackingLink(account_id=A2, name="Stale", slug="stale", target_url="https://a.com/2", click_count=0))
    asyncio.run(seed())
    public_links.take(DB, "slug", "own", "onlyfans", A1)
    public_links.take(DB, "slug", "stale", "onlyfans", A1)
    c = _client()
    with _env(CONTROL), _http(lambda _r: AssertionError("no Cell call")) as seen:
        r = c.get("/t/own", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "https://a.com/1"
        assert c.get("/t/stale", follow_redirects=False).status_code == 404, "another Creator's stale row"
        assert seen == []


def case_share_through_control_and_a_revoked_share_404s():
    _reset()
    now = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            s.add(LinkShare(id=7, secret="sec-a2", account_id=A2, kind="trial", name="x", of_ids_json="[]",
                            rows_json="[]", created_at=now, expires_at=now + timedelta(days=1)))
    asyncio.run(seed())
    public_links.take(DB, "share", public_links.share_key("sec-a2"), "onlyfans", A2)
    c = _client()

    with _env(DATA):
        owner = f"onlyfans:{A2}"
        r = c.get("/share/7.sec-a2/data", headers={"X-Public-Link-Owner": owner})
        assert r.status_code == 200 and r.headers["X-Public-Link-Owner-Verified"] == owner
        r = c.get("/share/7.sec-a2/data", headers={"X-Public-Link-Owner": f"onlyfans:{A1}"})
        assert r.status_code == 404 and "X-Public-Link-Owner-Verified" not in r.headers

    def cell(request):
        return httpx.Response(200, json={"name": "from s02"}, headers={"cache-control": "no-store",
                                       "X-Public-Link-Owner-Verified": request.headers["x-public-link-owner"]})
    with _env(CONTROL), _http(cell) as seen:
        r = c.get("/share/7.sec-a2/data")
        assert r.json() == {"name": "from s02"} and r.headers["cache-control"] == "no-store"
        assert str(seen[0].url) == "http://10.0.0.2:8802/share/7.sec-a2/data"
        assert c.get("/share/7.wrong/data").status_code == 503 and len(seen) == 1
    public_links.drop(DB, "share", public_links.share_key("sec-a2"), "onlyfans", A2)
    with _env(CONTROL), _http(cell) as seen:
        assert c.get("/share/7.sec-a2/data").status_code == 503 and seen == []


def case_forwarded_legacy_slug_cannot_resolve_to_a_different_creator():
    from cell_mode import LegacyFront

    _reset()
    async def seed():
        async with get_session() as s:
            s.add(TrackingLink(account_id=A2, name="P", slug="reused", target_url="https://a.com", click_count=0))
    asyncio.run(seed())
    c = _client()
    c.app.add_middleware(LegacyFront)
    with _env({"OI_LEGACY_CELL": "acme", "OI_ACCOUNTS": f"onlyfans:{A1},onlyfans:{A2}"}):
        headers = {"X-Cell-Expect": "s00.1", "X-Public-Link-Owner": f"onlyfans:{A1}"}
        assert c.get("/t/reused", headers=headers, follow_redirects=False).status_code == 404
        assert c.post("/t/reused/verify", headers=headers, json={}).status_code == 404
        headers["X-Public-Link-Owner"] = f"fansly:{A2}"
        assert c.get("/t/reused", headers=headers, follow_redirects=False).status_code == 404
        headers["X-Public-Link-Owner"] = f"onlyfans:{A2}"
        r = c.get("/t/reused", headers=headers, follow_redirects=False)
        assert r.status_code == 302 and r.headers["X-Public-Link-Owner-Verified"] == f"onlyfans:{A2}"


def case_data_cell_lists_its_keys_for_control_only():
    _reset()
    now = datetime.utcnow()

    async def seed():
        async with get_session() as s:
            s.add(TrackingLink(account_id=A2, name="P", slug="p2", target_url="https://a.com", click_count=0))
            s.add(TrackingLink(account_id=A3, name="P", slug="p3", target_url="https://a.com", click_count=0))
            s.add(LinkShare(id=8, secret="live", account_id=A2, kind="trial", name="x", of_ids_json="[]",
                            rows_json="[]", created_at=now, expires_at=now + timedelta(days=1)))
            s.add(LinkShare(id=9, secret="gone", account_id=A2, kind="trial", name="x", of_ids_json="[]",
                            rows_json="[]", created_at=now, expires_at=now + timedelta(days=1), revoked_at=now))
    asyncio.run(seed())
    c = _client()
    with _env(CONTROL):
        actor_token.configure("acme")
        token = actor_token.mint_call(public_links.AUD)
        other = actor_token.mint_call(public_links.VAULT_AUD)
    with _env(DATA):
        actor_token.configure("acme")
        assert c.get("/fleet/public-keys/held").status_code == 403
        assert c.get("/fleet/public-keys/held", headers={"Authorization": f"Bearer {other}"}).status_code == 403
        got = c.get("/fleet/public-keys/held", headers={"Authorization": f"Bearer {token}"}).json()["keys"]
        assert got == [{"kind": "slug", "key": "p2", "platform": "onlyfans", "account_id": A2},
                       {"kind": "share", "key": public_links.share_key("live"), "platform": "onlyfans",
                        "account_id": A2}], got


def case_backfill_seeds_every_cell_and_survives_a_down_one():
    _reset()

    def cells(request):
        if request.url.host == "10.0.0.3":
            return httpx.ConnectError("down")
        assert actor_token.call_ok(request.headers.get("authorization"), public_links.AUD)
        return httpx.Response(200, json={"keys": [
            {"kind": "slug", "key": "b2", "platform": "onlyfans", "account_id": A2},
            {"kind": "slug", "key": "moved", "platform": "onlyfans", "account_id": A3}]})
    with _env(CONTROL), _http(cells):
        actor_token.configure("acme")
        got = asyncio.run(public_links.backfill_once())
    assert got["s02"] == (1, 0) and got["s01"] == (0, 0) and isinstance(got["s03"], str), got
    assert _held() == [("slug", "b2", "onlyfans", A2)]

    with _env(CONTROL), _http(lambda _q: httpx.Response(200, json={"keys": []})):
        asyncio.run(public_links.backfill_once())
        assert _client().get("/t/unknown", follow_redirects=False).status_code == 404


def case_seeded_key_waits_for_clash_checks_and_confirmation_survives_restart():
    _reset()

    def scan(request):
        if request.url.host == "10.0.0.3":
            return httpx.ConnectError("down")
        return httpx.Response(200, json={"keys": [
            {"kind": "slug", "key": "seeded", "platform": "onlyfans", "account_id": A2}]})

    c = _client()
    with _env(CONTROL):
        actor_token.configure("acme")
        with _http(scan):
            asyncio.run(public_links.backfill_once())
        with _http(_cell_answers()) as seen:
            assert c.get("/t/seeded", follow_redirects=False).status_code == 503
            assert seen == []
        with _http(lambda _q: httpx.Response(200, json={"keys": []})):
            asyncio.run(public_links.backfill_once())
        public_links._scanned.clear()
        with _http(_cell_answers()):
            assert c.get("/t/seeded", follow_redirects=False).status_code == 302
        public_links.seed(DB, "s03", [
            {"kind": "slug", "key": "seeded", "platform": "onlyfans", "account_id": A3}], PLACED)
        with _http(_cell_answers()) as seen:
            assert c.get("/t/seeded", follow_redirects=False).status_code == 503
            assert seen == []


def case_control_rejects_success_without_owner_confirmation():
    _reset()
    public_links.take(DB, "slug", "promo", "onlyfans", A2)
    with _env(CONTROL), _http(lambda _q: httpx.Response(302, headers={"location": "https://a.com/wrong"})):
        r = _client().get("/t/promo", follow_redirects=False)
        assert r.status_code == 503 and "location" not in r.headers, r.text


def case_down_cell_blocks_misses_only_while_it_has_assigned_creators():
    _reset()
    placement = json.loads(PLACEMENT.read_text())
    placement["cells"]["s03"]["state"] = "down"
    del placement["accounts"][f"onlyfans:{A3}"]
    path = _dir / "retired.json"

    def cells(request):
        if request.url.host == "10.0.0.3":
            return httpx.ConnectError("down")
        return httpx.Response(200, json={"keys": []})

    path.write_text(json.dumps(placement))
    with _env({**CONTROL, "OI_CELL_MAP": str(path)}), _http(cells):
        actor_token.configure("acme")
        c = _client()
        assert "s03" not in asyncio.run(public_links.backfill_once())
        assert c.get("/t/unknown").status_code == 404
        placement["accounts"][f"onlyfans:{A3}"] = "s03"
        path.write_text(json.dumps(placement))
        assert c.get("/t/unknown").status_code == 503


def case_malformed_inventory_does_not_confirm_a_missing_link():
    _reset()

    def cells(request):
        keys = ["invalid"] if request.url.host == "10.0.0.3" else []
        return httpx.Response(200, json={"keys": keys})

    with _env(CONTROL), _http(cells):
        actor_token.configure("acme")
        answers = asyncio.run(public_links.backfill_once())
        assert isinstance(answers["s03"], str), answers
        assert _client().get("/t/unknown", follow_redirects=False).status_code == 503


def case_vault_still_comes_from_the_owning_cell():
    def cell(request):
        assert actor_token.call_ok(request.headers.get("authorization"), public_links.VAULT_AUD)
        if request.url.path.endswith("/404"):
            return httpx.Response(404, json={"detail": "That vault item is gone."})
        return httpx.Response(200, content=b"JPEGBYTES")
    with _env(CONTROL), _http(cell) as seen:
        actor_token.configure("acme")
        assert asyncio.run(public_links.vault_still(A2, 55)) == b"JPEGBYTES"
        assert str(seen[0].url) == f"http://10.0.0.2:8802/fleet/vault-stills/{A2}/55"
        assert asyncio.run(public_links.vault_still(A1, 55)) is None, "Control's own Creator reads here"
        try:
            asyncio.run(public_links.vault_still(A2, 404))
            raise AssertionError("expected 404")
        except public_links.HTTPException as e:
            assert e.status_code == 404 and e.detail == "That vault item is gone."
    with _env(CONTROL), _http(lambda _r: httpx.ConnectError("down")):
        try:
            asyncio.run(public_links.vault_still(A2, 55))
            raise AssertionError("expected 503")
        except public_links.HTTPException as e:
            assert e.status_code == 503


def case_env_unset_calls_nothing():
    _reset()
    c = _client()
    assert not os.environ.get("OI_CELL_MAP")
    with _http(lambda _r: AssertionError("no call with cells off")) as seen:
        r = c.post("/admin/tracking-links", json={"account_id": A2, "name": "Plain", "target_url": "x.com/a"})
        assert r.status_code == 200
        assert c.get(f"/t/{r.json()['slug']}", follow_redirects=False).status_code == 302
        assert asyncio.run(public_links.vault_still(A2, 1)) is None
        assert seen == []


def case_resolve_reuses_sqlite_conn_and_httpx_client():
    import sqlite3
    _reset()
    public_links.take(DB, "slug", "pool-slug", "onlyfans", A2)
    if hasattr(public_links, "_DB_LOCAL"):
        public_links._DB_LOCAL.__dict__.clear()
    connects, clients = [0], [0]
    real_connect = sqlite3.connect
    real_client = httpx.AsyncClient

    def count_connect(*a, **kw):
        connects[0] += 1
        return real_connect(*a, **kw)

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.com/p",
                                            "X-Public-Link-Owner-Verified": f"onlyfans:{A2}"})

    def count_client(**kw):
        clients[0] += 1
        return real_client(**{**kw, "transport": httpx.MockTransport(handler)})

    async def go():
        app = FastAPI()
        app.include_router(tracking_links_api.router)
        async with real_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            for _ in range(5):
                r = await c.get("/t/pool-slug", follow_redirects=False)
                assert r.status_code == 302, (r.status_code, r.text)

    sqlite3.connect = count_connect
    public_links._http = None
    public_links.httpx.AsyncClient = count_client
    try:
        with _env(CONTROL):
            asyncio.run(go())
    finally:
        sqlite3.connect = real_connect
        public_links.httpx.AsyncClient = real_client
        public_links._http = None
    assert connects[0] <= 2, f"expected reused sqlite conn, got {connects[0]} connects for 5 requests"
    assert clients[0] == 1, f"expected 1 pooled httpx client, got {clients[0]} for 5 requests"


def case_pooled_client_never_replays_a_set_cookie():
    def cell(_request):
        return httpx.Response(200, content=b"JPEG", headers={"set-cookie": "oi_share=visitor1; Path=/"})

    async def twice():
        await public_links.vault_still(A2, 55)
        await public_links.vault_still(A2, 56)

    with _env(CONTROL), _http(cell) as seen:
        actor_token.configure("acme")
        asyncio.run(twice())
    assert len(seen) == 2 and "cookie" not in seen[1].headers, seen[1].headers


if __name__ == "__main__":
    _harness.run()
