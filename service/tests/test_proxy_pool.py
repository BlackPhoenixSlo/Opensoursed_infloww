#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import random  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import proxies as proxy_registry  # noqa: E402
import proxy_failover  # noqa: E402
import proxy_health  # noqa: E402

proxy_registry.REGISTRY_PATH = Path(tempfile.mkdtemp(prefix="proxy_pool_")) / "proxies.json"

IDS = fx.seed_two_agencies()
CREATOR_A, CREATOR_B = IDS["creator_a"], IDS["creator_b"]
account_registry.upsert_account(CREATOR_A, nickname="Pool Creator Alpha")
account_registry.upsert_account(CREATOR_B, nickname="Pool Creator Beta")
OWNER_A = fx.login_owner("agency_a_owner")
OWNER_B = fx.login_owner("agency_b_owner")

import server  # noqa: E402

proxy_health.verify_pick = lambda p, **_: True

server._invalidate_client = lambda aid=None: None
server._kick_db_sync = lambda reason: None

PW = "pool-secret-pw"
L1 = f"pool-1.invalid:8001:pooluser1:{PW}"
L2 = f"u2:{PW}@pool-2.invalid:8002"
L3 = "socks5://pool-3.invalid:8003"
CUSTOM = {"label": "mine", "host": "custom.invalid", "port": 9000, "user_id": IDS["agency_a_owner"]}


def _reset(text: str | None = None) -> None:
    proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": []}))
    proxy_registry.upsert(dict(CUSTOM))
    if text is not None:
        proxy_registry.sync_pool(text)


def _labels(text: str) -> list[str]:
    return [e["label"] for e in proxy_registry.parse_pool(text)[0]]


def case_parse_zero_to_three_lines():
    for empty in (None, "", "  \n , \n# comment"):
        assert proxy_registry.parse_pool(empty) == ([], []), empty
    one = proxy_registry.parse_pool(L1)[0]
    assert len(one) == 1 and one[0]["host"] == "pool-1.invalid" and one[0]["password"] == PW
    three = _labels(f"{L1}\n{L2},{L3}")
    assert len(three) == 3 and len(set(three)) == 3, three
    assert all(lbl.startswith("infloww-") for lbl in three), three
    assert _labels(f"{L3},{L1}") == [three[2], three[0]]
    assert _labels(L1.replace(PW, "rotated")) == [three[0]]


def case_parse_bad_and_repeated_lines():
    entries, errors = proxy_registry.parse_pool(f"{L1},pool-x.invalid:notaport:u:{PW},{L2},{L1},{L3}")
    assert len(entries) == 3, entries
    assert len(errors) == 1 and "port must be a number" in errors[0], errors
    assert PW not in " ".join(errors), "a password leaked into a pool parse message"


def case_pool_has_no_cap():
    five = [f"pool-{i}.invalid:12323:sameuser:{PW}" for i in range(1, 6)]
    labels = _labels("\n".join(five))
    assert len(labels) == 5 and len(set(labels)) == 5, labels
    _reset()
    r = proxy_registry.sync_pool(",".join(five))
    assert r["skipped"] is None and r["size"] == 5 and r["errors"] == [], r
    assert sorted(p["host"] for p in proxy_registry.pool_entries()) == [f"pool-{i}.invalid" for i in range(1, 6)]


def case_sync_seeds_and_keeps_custom():
    _reset(f"{L1},{L2}")
    pool = proxy_registry.pool_entries()
    assert len(pool) == 2 and all(p["pool"] is True and p["user_id"] is None for p in pool), pool
    assert proxy_registry.get_by_label("mine")["host"] == "custom.invalid"
    label = pool[0]["label"]
    proxy_registry.assign_account(label, CREATOR_A)
    r = proxy_registry.sync_pool(f"{L1.replace(PW, 'rotated')},{L2}")
    assert (r["size"], r["errors"], r["rebound"], r["dropped"], r["skipped"]) == (2, [], 0, 0, None), r
    p = proxy_registry.get_by_label(label)
    assert p["password"] == "rotated" and p["assigned_account_ids"] == [CREATOR_A], p
    before = proxy_registry.REGISTRY_PATH.read_bytes()
    proxy_registry.sync_pool(f"{L1.replace(PW, 'rotated')},{L2}")
    assert proxy_registry.REGISTRY_PATH.read_bytes() == before


def case_least_used_pick_then_sticky():
    _reset(f"{L1},{L2},{L3}")
    labels = {p["label"] for p in proxy_registry.pool_entries()}
    picks = set()
    for seed in range(40):
        proxy_registry.unbind_pool(CREATOR_A)
        p, kept = proxy_health.assign_pool(CREATOR_A, random.Random(seed))
        assert not kept and p["label"] in labels
        picks.add(p["label"])
    assert picks == labels, f"40 seeded picks never hit every pool proxy: {picks}"
    first = proxy_registry.get_for_account(CREATOR_A)["label"]
    for seed in range(10):
        p, kept = proxy_health.assign_pool(CREATOR_A, random.Random(seed))
        assert kept and p["label"] == first, "a held pool proxy must be kept"
    for seed in range(10):
        for aid in ("acct-c", "acct-d"):
            proxy_registry.unbind_pool(aid)
        got = {first}
        for aid in ("acct-c", "acct-d"):
            got.add(proxy_health.assign_pool(aid, random.Random(seed))[0]["label"])
        assert got == labels, f"seed {seed}: a free proxy was skipped: {got}"
    before = proxy_registry.REGISTRY_PATH.read_bytes()
    try:
        proxy_health.assign_pool("acct-e")
    except LookupError:
        pass
    else:
        raise AssertionError("an exhausted platform cannot share an occupied slot")
    assert proxy_registry.REGISTRY_PATH.read_bytes() == before
    freed = proxy_registry.get_for_account("acct-c")["label"]
    for seed in range(10):
        proxy_registry.unbind_pool("acct-c")
        assert proxy_health.assign_pool("acct-c", random.Random(seed))[0]["label"] == freed
    for aid in ("acct-c", "acct-d"):
        proxy_registry.unbind_pool(aid)
    a, b, c = sorted(labels)
    for lbl in (a, b):
        proxy_registry.record_verification(lbl, ip="203.0.113.9", geo=None, ok=True)
    proxy_registry.unbind_pool(CREATOR_A)
    proxy_registry.assign_account(a, CREATOR_A)
    for seed in range(10):
        proxy_registry.unbind_pool("acct-c")
        assert proxy_health.assign_pool("acct-c", random.Random(seed))[0]["label"] == c
    proxy_registry.unbind_pool("acct-c")
    proxy_registry.assign_account("mine", CREATOR_B)
    p, kept = proxy_health.assign_pool(CREATOR_B)
    assert not kept and proxy_registry.is_pool(proxy_registry.get_for_account(CREATOR_B))
    assert CREATOR_B not in proxy_registry.get_by_label("mine")["assigned_account_ids"]
    assert proxy_registry.unbind_pool(CREATOR_B) and proxy_registry.get_for_account(CREATOR_B) is None
    assert not proxy_registry.unbind_pool(CREATOR_B)


def case_switch_reconnects_the_pump():
    _reset(f"{L1},{L2}")
    evicted: list = []
    started: list[str] = []

    async def fake_pump(aid: str) -> None:
        started.append(aid)
        await asyncio.sleep(3600)

    async def run() -> None:
        old_task = asyncio.create_task(fake_pump(CREATOR_A))
        server._account_pumps[CREATOR_A] = old_task
        await asyncio.sleep(0.01)
        started.clear()

        proxy_health.assign_pool(CREATOR_A)
        await asyncio.sleep(0.01)
        assert old_task.cancelled(), "the old socket must be torn down"
        assert started == [CREATOR_A], started
        assert evicted == [CREATOR_A], evicted

        started.clear()
        evicted.clear()
        _, kept = proxy_health.assign_pool(CREATOR_A)
        await asyncio.sleep(0.01)
        assert kept and started == [] and evicted == []

        assert proxy_registry.unbind_pool(CREATOR_A)
        await asyncio.sleep(0.01)
        assert started == [CREATOR_A] and evicted == [CREATOR_A], (started, evicted)

        started.clear()
        evicted.clear()
        proxy_health.assign_pool(CREATOR_B)
        await asyncio.sleep(0.01)
        assert started == [] and evicted == [CREATOR_B], (started, evicted)
        assert CREATOR_B not in server._account_pumps

    real_pump, real_evict = server._ws_pump_for_account, server._invalidate_client
    server._ws_pump_for_account = fake_pump
    server._invalidate_client = lambda aid=None: evicted.append(aid)
    try:
        asyncio.run(run())
    finally:
        server._ws_pump_for_account, server._invalidate_client = real_pump, real_evict
        server._account_pumps.clear()
        proxy_registry.unbind_pool(CREATOR_B)


def case_evict_waits_for_inflight_build():
    import threading
    import client_pool
    reading, release = threading.Event(), threading.Event()

    built = []

    class _Slow:
        user_id = x_of_rev = None
        closed = False

        @classmethod
        def from_account(cls, aid):
            reading.set()
            release.wait(5)
            built.append(cls())
            return built[-1]

        def close_signed_sessions(self):
            self.closed = True

    real, client_pool.OFClient = client_pool.OFClient, _Slow  # type: ignore[assignment]
    try:
        client_pool.evict()
        builder = threading.Thread(target=client_pool.get, args=("acc_race",))
        builder.start()
        assert reading.wait(5)
        evictor = threading.Thread(target=client_pool.evict, args=("acc_race",))
        evictor.start()
        evictor.join(0.05)
        release.set()
        builder.join(5)
        evictor.join(5)
        assert not builder.is_alive()
        assert built[0].closed and client_pool._POOL.get("acc_race") is not built[0], \
            "a client built on the old route outlived the evict"
        assert client_pool._POOL.get("acc_race") is built[-1] and len(built) == 2, "rebuilt once on the new route"
    finally:
        release.set()
        client_pool.OFClient = real  # type: ignore[assignment]
        client_pool.evict()


def case_log_lines_hide_proxy_credentials():
    import logging
    from of_client import OFClient
    from of_ws import OFWebSocket
    secret = "p@ss/w#rd"
    c = OFClient.__new__(OFClient)
    c.account_id, c.proxy_label = "acc_log", "mine"
    c.proxy_url = f"http://user:{secret}@custom.invalid:9000"
    c.me = lambda: {"wsUrl": "wss://ws.invalid/ws3/1", "wsAuthToken": "t"}
    c.user_agent = "ua"
    assert c._proxy_ip() == "custom.invalid:9000", c._proxy_ip()

    ws = OFWebSocket(lambda: c)
    lines: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
            ws.stop()

    h = _H(level=logging.WARNING)
    logging.getLogger("of-ws").addHandler(h)

    async def go():
        async for _ in ws.events():
            pass
    try:
        asyncio.run(asyncio.wait_for(go(), 10))
    finally:
        logging.getLogger("of-ws").removeHandler(h)
    assert lines and "ws error account=acc_log" in lines[0], lines
    assert "mine(custom.invalid:9000)" in lines[0], lines
    for leak in (secret, "w#rd", "user:"):
        assert leak not in lines[0], lines[0]


def case_removed_proxy_is_repicked():
    _reset(f"{L1},{L2}")
    gone, stay = (e["label"] for e in proxy_registry.parse_pool(f"{L1},{L2}")[0])
    proxy_registry.assign_account(gone, CREATOR_A)
    r = proxy_registry.sync_pool(L2)
    assert r["rebound"] == 1 and r["dropped"] == 0, r
    assert proxy_registry.get_by_label(gone) is None
    assert proxy_registry.get_for_account(CREATOR_A)["label"] == stay
    r = proxy_registry.sync_pool("none")
    assert (r["size"], r["rebound"], r["dropped"], r["changed"]) == (0, 0, 1, True), r
    assert proxy_registry.get_for_account(CREATOR_A) is None
    assert proxy_registry.get_by_label("mine") is not None, "an empty pool must not touch custom proxies"
    try:
        proxy_health.assign_pool(CREATOR_A)
    except LookupError:
        pass
    else:
        raise AssertionError("an empty pool must raise")


def case_park_pool_table():
    _reset(f"{L1}\n{L2}\n{L3}")
    a, b, c = (e["label"] for e in proxy_registry.pool_entries())
    proxy_registry.assign_account(a, CREATOR_A)
    account_registry.upsert_account("park-busy", platform="fansly")
    proxy_registry.assign_account(b, "park-busy")
    park = proxy_registry.park_pool
    assert park(CREATOR_A, slow={b, c}, bad=set(), rng=random.Random(0))[0]["label"] == c
    assert park(CREATOR_A, slow={b, c}, bad=set()) == (proxy_registry.get_by_label(c), True)
    assert park(CREATOR_A, slow={b, c}, bad={c})[0]["label"] == b
    proxy_registry.assign_account(a, CREATOR_A)
    assert park(CREATOR_A, slow={b, c}, bad=set(), foreign={c})[0]["label"] == b
    assert park(CREATOR_A, slow={a}, bad={a}) == (None, False)
    assert proxy_registry.get_for_account(CREATOR_A) is None
    assert park(CREATOR_A, slow=set(), bad=set()) == (None, True)
    proxy_registry.assign_account("mine", CREATOR_B)
    assert park(CREATOR_B, slow=set(), bad=set()) == (None, True)
    assert proxy_registry.get_for_account(CREATOR_B)["label"] == "mine"
    assert park(CREATOR_B, slow={a, b, c}, bad=set()) == (None, True)
    assert proxy_registry.get_for_account(CREATOR_B)["label"] == "mine", "parking stripped a custom binding"
    assert park(CREATOR_B, slow={c}, bad=set(), keep_custom=False)[0]["label"] == c
    assert proxy_registry.get_for_account(CREATOR_B)["label"] == c


def case_list_hides_pool():
    _reset(f"{L1},{L2},{L3}")
    proxy_health.assign_pool(CREATOR_A)
    proxy_health.assign_pool(CREATOR_B)
    pool_labels = [p["label"] for p in proxy_registry.pool_entries()]
    for client, mine in ((OWNER_A, CREATOR_A), (OWNER_B, CREATOR_B)):
        r = client.get("/admin/proxies")
        assert r.status_code == 200, r.text
        body = r.json()
        for needle in [*pool_labels, "pool-1.invalid", "pool-2.invalid", "pool-3.invalid", PW]:
            assert needle not in r.text, f"pool field {needle!r} leaked into GET /admin/proxies"
        rows = body["pool"].pop("proxies")
        assert body["pool"] == {"size": 3, "account_ids": [mine], "bad": 0}, body["pool"]
        assert len(rows) == 1 and rows[0]["slot"] in (1, 2, 3), rows
        assert set(rows[0]["health"]) == {"state", "down", "refusals"}, rows
    assert "mine" in {p["label"] for p in OWNER_A.get("/admin/proxies").json()["proxies"]}


def case_make_default_is_the_owners_own_creator_only():
    account_registry.set_active_account_id(CREATOR_A)
    for client, aid, want, active in ((OWNER_A, CREATOR_B, 403, CREATOR_A), (OWNER_A, "999999999", 403, CREATOR_A),
                                      (OWNER_B, CREATOR_A, 403, CREATOR_A), (OWNER_B, CREATOR_B, 200, CREATOR_B)):
        r = client.post("/admin/accounts/active", json={"account_id": aid})
        assert (r.status_code, account_registry._read_active_unlocked()) == (want, active), (aid, r.status_code, r.text)
    master = fx.login_owner("agency_master")
    assert master.post("/admin/accounts/active", json={"account_id": CREATOR_A}).status_code == 200
    assert account_registry._read_active_unlocked() == CREATOR_A


def case_only_the_defaults_owner_can_clear_it():
    account_registry.account_dir(CREATOR_A).joinpath("latest.json").write_text('{"session":"fake.json"}')
    account_registry.set_active_account_id(CREATOR_A)
    denied = OWNER_B.post("/admin/accounts/active", json={"account_id": None})
    assert denied.status_code == 403, denied.text
    assert account_registry._read_active_unlocked() == CREATOR_A
    cleared = OWNER_A.post("/admin/accounts/active", json={"account_id": None})
    assert cleared.status_code == 200, cleared.text
    assert account_registry._read_active_unlocked() is None


def case_owner_clears_sessionless_stored_default_without_fallback():
    a_session = account_registry.account_dir(CREATOR_A) / "latest.json"
    b_session = account_registry.account_dir(CREATOR_B) / "latest.json"
    a_session.unlink(missing_ok=True)
    b_session.write_text('{"session":"fake.json"}')
    account_registry.set_active_account_id(CREATOR_A)
    assert account_registry.get_stored_active_account_id() == CREATOR_A
    cleared = OWNER_A.post("/admin/accounts/active", json={"account_id": None})
    assert cleared.status_code == 200, cleared.text
    assert account_registry.get_stored_active_account_id() is None


def case_reload_session_is_the_owners_own_creator_only():
    class _C:
        user_id, x_of_rev = "of-user", "rev"
    loaded: list[str] = []
    real = server._load_client
    server._load_client = lambda aid: loaded.append(aid) or _C()
    session = account_registry._account_path(CREATOR_B, "latest.json")
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_text("{}")
    try:
        account_registry.set_active_account_id(CREATOR_B)
        for client, query, want in ((OWNER_A, "", 403), (OWNER_A, f"?account_id={CREATOR_B}", 403),
                                    (OWNER_B, "", 200), (fx.login_owner("agency_master"), "", 200)):
            r = client.post(f"/admin/reload-session{query}")
            assert r.status_code == want, (query, r.status_code, r.text)
        assert loaded == [CREATOR_B, CREATOR_B], loaded
    finally:
        server._load_client = real
        session.unlink()
        account_registry.set_active_account_id(CREATOR_A)


def case_generic_routes_refuse_pool():
    _reset(L1)
    label = proxy_registry.pool_entries()[0]["label"]
    before = proxy_registry.REGISTRY_PATH.read_bytes()
    for client in (OWNER_A,):
        assert client.post("/admin/proxies/assign", json={"label": label, "account_id": CREATOR_A}).status_code == 404
        assert client.post(f"/admin/proxies/{label}/unbind", json={"account_id": CREATOR_A}).status_code == 404
        assert client.post(f"/admin/proxies/{label}/test").status_code == 404
        assert client.delete(f"/admin/proxies/{label}").status_code == 404
        r = client.post("/admin/proxies", json={"label": label, "host": "evil.invalid", "port": 1})
        assert r.status_code == 403, r.text
        r = client.post("/admin/proxies/bulk", json={"text": f"evil.invalid:1 {label}"})
        assert r.status_code == 200 and r.json()["added"] == [], r.text
        assert r.json()["errors"][0]["reason"] == "Inflowwww proxy is read-only", r.text
    assert proxy_registry.REGISTRY_PATH.read_bytes() == before, "a generic route wrote a pool entry"


def case_bulk_paste_audit_row_keeps_no_password():
    from sqlalchemy import select
    from db.engine import get_session
    from db.models import Action
    import proxy_probe
    _reset()
    saved = proxy_probe.probe_of, proxy_probe.probe
    proxy_probe.probe_of = lambda p, timeout_s=15: {"ok": True, "ttfb_ms": 7}
    proxy_probe.probe = lambda p, timeout_s=15: {"ok": True, "ip": "203.0.113.9", "geo": "HU"}
    try:
        r = OWNER_A.post("/admin/proxies/bulk", json={"text": f"bulk.invalid:7001:bulkuser:{PW} bulk-audit"})
    finally:
        proxy_probe.probe_of, proxy_probe.probe = saved
    assert r.status_code == 200 and r.json()["added"], r.text

    async def _rows():
        async with get_session() as s:
            return (await s.execute(select(Action.payload_json).where(
                Action.action == "POST /admin/proxies/bulk"))).scalars().all()
    rows = asyncio.run(_rows())
    assert rows and all(PW not in (p or "") for p in rows), rows
    assert json.loads(rows[-1]) == {"text": "set"}, rows


def case_pool_routes():
    _reset(f"{L1},{L2}")
    r = OWNER_A.post("/admin/proxy-pool/assign", json={"account_id": CREATOR_A})
    assert r.status_code == 200 and r.json() == {"ok": True, "kept": False}, r.text
    assert PW not in r.text and "invalid" not in r.text
    held = proxy_registry.get_for_account(CREATOR_A)["label"]
    r = OWNER_A.post("/admin/proxy-pool/assign", json={"account_id": CREATOR_A})
    assert r.json() == {"ok": True, "kept": True} and proxy_registry.get_for_account(CREATOR_A)["label"] == held
    before = proxy_registry.REGISTRY_PATH.read_bytes()
    for path in ("/admin/proxy-pool/assign", "/admin/proxy-pool/unbind"):
        r = OWNER_B.post(path, json={"account_id": CREATOR_A})
        assert r.status_code in (403, 404), f"{path}: {r.status_code} {r.text}"
    assert proxy_registry.REGISTRY_PATH.read_bytes() == before
    from fastapi.testclient import TestClient
    anon = TestClient(server.app)
    assert anon.post("/admin/proxy-pool/assign", json={"account_id": CREATOR_A}).status_code == 401
    chatter = fx.login_chatter("chatter_a")
    for path in ("/admin/proxy-pool/assign", "/admin/proxy-pool/unbind"):
        r = chatter.post(path, json={"account_id": CREATOR_A})
        assert r.status_code in (401, 403), f"chatter on {path}: {r.status_code} {r.text}"
    assert proxy_registry.REGISTRY_PATH.read_bytes() == before
    r = OWNER_A.post("/admin/proxy-pool/unbind", json={"account_id": CREATOR_A})
    assert r.json() == {"ok": True, "removed": True} and proxy_registry.get_for_account(CREATOR_A) is None
    from unittest.mock import patch
    with patch.object(proxy_health.account_health, "write_gate_snapshot", return_value=frozenset({CREATOR_A})):
        r = OWNER_A.post("/admin/proxy-pool/assign", json={"account_id": CREATOR_A})
    assert r.status_code == 409 and r.json()["detail"] == {"error": "no_slow_proxy"}, r.text
    proxy_registry.sync_pool("none")
    r = OWNER_A.post("/admin/proxy-pool/assign", json={"account_id": CREATOR_A})
    assert r.status_code == 409, r.text


def case_sync_fails_closed():
    _reset(f"{L1},{L2}")
    proxy_health.assign_pool(CREATOR_A)
    held = proxy_registry.get_for_account(CREATOR_A)["label"]
    before = proxy_registry.REGISTRY_PATH.read_bytes()
    for text in (None, "", "   ", "  \n , \n# comment", f"{L1},pool-x.invalid:notaport:u:{PW}"):
        r = proxy_registry.sync_pool(text)
        assert r["skipped"] and r["size"] == 2 and not r["changed"], (text, r)
        assert proxy_registry.REGISTRY_PATH.read_bytes() == before, f"sync rewrote the registry for {text!r}"
        assert proxy_registry.get_for_account(CREATOR_A)["label"] == held
    assert PW not in " ".join(r["errors"])
    r = proxy_registry.sync_pool(" NONE ")
    assert r["skipped"] is None and r["size"] == 0 and r["dropped"] == 1, r
    assert proxy_registry.pool_entries() == [] and proxy_registry.get_for_account(CREATOR_A) is None
    assert proxy_registry.get_by_label("mine") is not None
    assert proxy_registry.sync_pool("")["changed"] is False
    r = proxy_registry.sync_pool(f"{L1},pool-x.invalid:notaport")
    assert r["size"] == 1 and len(r["errors"]) == 1 and r["skipped"] is None, r


def case_sync_skips_unreadable_registry():
    for junk in ("{not json", "[]", '{"other": 1}'):
        proxy_registry.REGISTRY_PATH.write_text(junk)
        r = proxy_registry.sync_pool(L1)
        assert r["skipped"] == "registry unreadable", r
        assert proxy_registry.REGISTRY_PATH.read_text() == junk, f"sync overwrote an unreadable registry ({junk!r})"


def case_reserved_labels():
    _reset()
    generated = "infloww-deadbeef"
    try:
        proxy_registry.upsert_from_line(f"evil.invalid:1 {generated}")
    except ValueError as e:
        assert "reserved" in str(e), e
    else:
        raise AssertionError("a new infloww-<8 hex> label was accepted")
    r = OWNER_A.post("/admin/proxies", json={"label": generated, "host": "evil.invalid", "port": 1})
    assert r.status_code == 400, r.text
    assert proxy_registry.get_by_label(generated) is None
    for label in ("pool", "infloww-mine", "Infloww-DEADBEEF"):
        assert proxy_registry.upsert_from_line(f"ok.invalid:1 {label}")["label"] == label
    r = OWNER_A.post("/admin/proxies", json={"label": "pool2", "host": "ok.invalid", "port": 2})
    assert r.status_code == 200, r.text
    assert proxy_registry.upsert_from_line("infloww-host.invalid:1")["label"] == "infloww-host.invalid:1"
    data = proxy_registry.load()
    data["proxies"].append({"label": generated, "host": "old.invalid", "port": 1, "user_id": IDS["agency_a_owner"]})
    proxy_registry.save(data)
    assert proxy_registry.upsert_from_line(f"new.invalid:2 {generated}")["host"] == "new.invalid"
    r = OWNER_A.post("/admin/proxies", json={"label": generated, "host": "newer.invalid", "port": 3})
    assert r.status_code == 200 and proxy_registry.get_by_label(generated)["host"] == "newer.invalid", r.text
    label = _labels(L1)[0]
    data = proxy_registry.load()
    data["proxies"].append({"label": label, "host": "theirs.invalid", "port": 1, "user_id": IDS["agency_a_owner"],
                            "assigned_account_ids": [CREATOR_B]})
    proxy_registry.save(data)
    r = proxy_registry.sync_pool(L1)
    held = proxy_registry.get_by_label(label)
    assert not proxy_registry.is_pool(held) and held["host"] == "theirs.invalid", held
    assert r["size"] == 0 and proxy_registry.pool_entries() == [], r


def case_save_is_in_place():
    _reset(L1)
    path = proxy_registry.REGISTRY_PATH
    inode = path.stat().st_ino
    import errno
    import os

    def _exdev(*a, **k):
        raise OSError(errno.EXDEV, "Invalid cross-device link")
    old_replace, old_rename = os.replace, os.rename
    os.replace = os.rename = _exdev
    try:
        proxy_registry.upsert({"label": "after", "host": "after.invalid", "port": 1})
        proxy_registry.sync_pool(f"{L1},{L2}")
    finally:
        os.replace, os.rename = old_replace, old_rename
    assert path.stat().st_ino == inode, "save replaced the file instead of writing it in place"
    assert proxy_registry.get_by_label("after") is not None and len(proxy_registry.pool_entries()) == 2
    assert {f.name for f in path.parent.iterdir()} == {"proxies.json", "proxies.json.lock"}


def case_pool_errors_are_scrubbed():
    _reset(L1)
    proxy_health.assign_pool(CREATOR_A)
    proxy_registry.assign_account("mine", CREATOR_B)
    label = proxy_registry.get_for_account(CREATOR_A)["label"]
    host = proxy_registry.get_for_account(CREATOR_A)["host"]
    raw = f"Failed to connect to {host} port 8001"
    assert server._pool_safe_error(CREATOR_A, raw) == server.POOL_PROXY_ERROR
    assert server._pool_safe_error(None, raw, label=label) == server.POOL_PROXY_ERROR
    custom = "Failed to connect to custom.invalid port 9000"
    assert server._pool_safe_error(CREATOR_B, custom) == custom, "custom-proxy text must be unchanged"
    assert server._pool_safe_error(None, custom) == custom
    assert "pool-1.invalid" not in server._pool_safe_error(None, raw)

    class _C:
        def __init__(self, aid, fail):
            self.account_id, self.fail = aid, fail
            p = proxy_registry.get_for_account(aid)
            self.proxy_label, self.proxy_url = p["label"], proxy_registry.proxy_url(p)

        def me(self):
            if self.fail:
                raise OSError(raw if proxy_registry.is_pool(proxy_registry.get_for_account(self.account_id)) else custom)
            return {"id": 1, "name": "x"}

    old = server._load_client
    try:
        server._load_client = lambda aid: _C(aid, fail=False)
        row = server._probe_account_blocking(CREATOR_A)
        assert row["proxy"] == {"pool": True}, row
        assert server._probe_account_blocking(CREATOR_B)["proxy"]["label"] == "mine"
        server._load_client = lambda aid: _C(aid, fail=True)
        row = server._probe_account_blocking(CREATOR_A)
        assert row["error"] == server.POOL_PROXY_ERROR and host not in json.dumps(row), row
        assert server._probe_account_blocking(CREATOR_B)["error"] == f"OSError: {custom}", "custom text kept"
    finally:
        server._load_client = old


def case_scrub_pool_secrets():
    _reset("none")
    text = f"proxy http://pooluser1:{PW}@pool-1.invalid:8001 failed"
    assert proxy_registry.scrub_pool_secrets(text) is text, "no pool: text must come back unchanged"
    assert proxy_registry.scrub_pool_secrets(None) is None
    _reset(L1)
    out = proxy_registry.scrub_pool_secrets(text)
    for secret in ("pool-1.invalid", "pooluser1", PW, "8001"):
        assert secret not in out, (secret, out)
    assert proxy_registry.POOL_PLACEHOLDER in out and "custom.invalid" == proxy_registry.scrub_pool_secrets("custom.invalid")

    r = OWNER_A.post("/admin/errors", json={"message": text, "stack": text, "url": "http://x/", "context": {"e": text}})
    assert r.status_code == 200 and r.json()["ok"], r.text

    @server.app.get("/api/test-pool-boom")
    def _boom():
        raise RuntimeError(text)
    from fastapi.testclient import TestClient
    boom = TestClient(server.app, raise_server_exceptions=False, cookies=OWNER_A.cookies)
    boom.get("/api/test-pool-boom")
    listed = OWNER_A.get("/admin/errors", params={"limit": 50}).text
    assert "test-pool-boom" in listed and "/x/" in listed, listed[:500]
    big = OWNER_A.post("/admin/errors", json={"message": "big-context", "context": {"stack": "y" * 40000}})
    assert big.status_code == 200 and big.json()["ok"], big.text
    import asyncio
    from db.engine import get_session
    from db.models import AppError as _AE
    import employees
    from types import SimpleNamespace
    async def _legacy_row():
        emp = await employees.get_owner_employee_id(SimpleNamespace(id=IDS["agency_a_owner"], username="a"))
        async with get_session() as s:
            s.add(_AE(source="browser", kind="error", message="legacy-cut-context", account_id=CREATOR_A,
                      employee_id=emp, context_json=json.dumps({"stack": "z" * 100})[:40]))
    asyncio.run(_legacy_row())
    got = OWNER_A.get("/admin/errors", params={"limit": 50})
    assert got.status_code == 200, got.text[:500]
    rows = {r["message"]: r for r in got.json()["list"]}
    assert set(rows["big-context"]["context"]) == {"truncated"}, rows["big-context"]["context"].keys()
    assert rows["legacy-cut-context"]["context"] == {"unparsed": json.dumps({"stack": "z" * 100})[:40]}

    for secret in ("pool-1.invalid", PW):
        assert secret not in listed, f"{secret!r} served by /admin/errors"

    import asyncio
    import automation_executor as ax
    from db.engine import get_session
    from db.models import AutomationRun, ScheduledJob

    async def _go():
        rid = await ax._open_run(CREATOR_A, "send_mass_message")
        await ax._finalize_run(rid, "ok", {"skipped": "error", "error": repr(OSError(text))}, text)
        jid = await ax.enqueue_job(CREATOR_A, "send_mass_message", payload={})
        await ax._mark_job_failure(jid, text)
        async with get_session() as s:
            run = await s.get(AutomationRun, rid)
            job = await s.get(ScheduledJob, jid)
            return run.stats_json + run.error_text + job.last_error
    stored = asyncio.run(_go())
    assert proxy_registry.POOL_PLACEHOLDER in stored
    for secret in ("pool-1.invalid", PW):
        assert secret not in stored, f"{secret!r} persisted in an automation record"



def case_sql_mirror_skips_pool():
    import os
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from service.db import import_legacy as il
    _reset(L1)
    pool_label = proxy_registry.pool_entries()[0]["label"]
    il.PROXIES_FILE = proxy_registry.REGISTRY_PATH
    eng = create_engine(os.environ["CHATTERLY_DB_URL"])
    try:
        with Session(eng) as s:
            s.add(il.Proxy(label=pool_label, scheme="http", host="pool-1.invalid", port=8001, password_encrypted=PW))
            s.commit()
            n = il.import_proxies(s, dry_run=False)
            s.commit()
            labels = set(s.scalars(select(il.Proxy.label)).all())
    finally:
        eng.dispose()
    assert n == 1 and "mine" in labels and pool_label not in labels, (n, labels)


def case_parse_proxy_line_table():
    for line, want in [
        ("1.2.3.4:8080", ("1.2.3.4", 8080, "http", None, None, "1.2.3.4:8080")),
        ("h.invalid:8080:u:p", ("h.invalid", 8080, "http", "u", "p", "h.invalid:8080")),
        ("h.invalid:8080:u:p:with:colons", ("h.invalid", 8080, "http", "u", "p:with:colons", "h.invalid:8080")),
        ("u:p@h.invalid:8080", ("h.invalid", 8080, "http", "u", "p", "h.invalid:8080")),
        ("u:p@w@h.invalid:8080", ("h.invalid", 8080, "http", "u", "p@w", "h.invalid:8080")),
        ("h.invalid:8080@u:p", ("h.invalid", 8080, "http", "u", "p", "h.invalid:8080")),
        ("1.2.3.4:8080@user:1234", ("1.2.3.4", 8080, "http", "user", "1234", "1.2.3.4:8080")),
        ("SOCKS5://h.invalid:1080 my-label", ("h.invalid", 1080, "socks5", None, None, "my-label")),
        ("https://u:p@h.invalid:443", ("h.invalid", 443, "https", "u", "p", "h.invalid:443")),
    ]:
        e = proxy_registry.parse_proxy_line(line)
        got = (e["host"], e["port"], e["scheme"], e.get("username"), e.get("password"), e["label"])
        assert got == want, (line, got)
    assert proxy_registry.parse_proxy_line("h.invalid:1", default_scheme="socks5")["scheme"] == "socks5"
    for line, why in [
        ("", "empty line"), ("   ", "empty line"), ("ftp://h.invalid:21", "unsupported scheme"),
        ("h.invalid", "unrecognised format"), ("h.invalid:1:u", "unrecognised format"),
        (":8080", "no host"), ("h.invalid:port", "port must be a number"),
        ("h.invalid:0", "port out of range"), ("h.invalid:65536", "port out of range"),
        ("h.invalid:8080:u:", "auth must be user:pass"), (":p@h.invalid:8080", "auth must be user:pass"),
    ]:
        try:
            proxy_registry.parse_proxy_line(line)
            raise AssertionError(f"{line!r} parsed")
        except ValueError as e:
            assert why in str(e), (line, str(e))


def case_parse_pool_table():
    for text, n, n_err in [
        (None, 0, 0), ("", 0, 0), ("# a.invalid:1\n\n , ", 0, 0),
        ("a.invalid:1", 1, 0), ("a.invalid:1\nb.invalid:2", 2, 0), ("a.invalid:1,b.invalid:2", 2, 0),
        ("a.invalid:1,a.invalid:1", 1, 0), ("a.invalid:1,u:x@a.invalid:1", 2, 0),
        ("a.invalid:1:u:p1,a.invalid:1:u:p2", 1, 0),
        ("a.invalid:1,bad,b.invalid:x", 1, 2), ("  a.invalid:1  ,\t# c\n", 1, 0),
    ]:
        entries, errors = proxy_registry.parse_pool(text)
        assert (len(entries), len(errors)) == (n, n_err), (text, entries, errors)
        assert all(proxy_registry.is_reserved_label(e["label"]) for e in entries), entries
    for text, tiers in [("a.invalid:1,b.invalid:2", [0, 0]), ("a.invalid:1,|,b.invalid:2", [0, 1]),
                        ("a.invalid:1\n | \nb.invalid:2,|,|,c.invalid:3", [0, 1, 3]), ("|,a.invalid:1", [1]),
                        ("a.invalid:1,|,a.invalid:1,b.invalid:2", [0, 1])]:
        assert [e["tier"] for e in proxy_registry.parse_pool(text)[0]] == tiers, text
    _reset("a.invalid:1,b.invalid:2")
    proxy_registry.sync_pool("a.invalid:1,|,b.invalid:2")
    assert [p["tier"] for p in proxy_registry.pool_entries()] == [0, 1], "a kept entry takes its new tier"
    assert [len(g) for g in proxy_registry._tiers([{"label": "x"}, {"label": "y", "tier": 1}])] == [1, 1]
    errors = proxy_registry.parse_pool("bad.invalid:x:u:secretpw")[1]
    assert len(errors) == 1 and "secretpw" not in errors[0], errors
    for text in ["a.invalid:1:u:secretpw|b.invalid:2:u:p2", "a.invalid:1:u:secretpw |", "| a.invalid:1",
                 "a.invalid:1,b.invalid:2:u:p|,c.invalid:3", "u:secret|pw@a.invalid:1"]:
        entries, errors = proxy_registry.parse_pool(text)
        assert len(errors) == 1 and "tier break" in errors[0] and "secret" not in errors[0], (text, errors)
        assert not any("|" in (e.get("password") or "") + e["host"] for e in entries), (text, entries)
    _reset("a.invalid:1,b.invalid:2")
    out = proxy_registry.sync_pool("a.invalid:1:u:p|b.invalid:2:u:p")
    assert out["errors"] and not out["changed"] and len(proxy_registry.pool_entries()) == 2, out


def _e(label, host, port=1, ids=(), ip=None, geo=None):
    p = {"label": label, "host": host, "port": port, "assigned_account_ids": list(ids)}
    if ip:
        p["verified_ip"] = ip
    if geo:
        p["verified_geo"] = geo
    return p


class _FirstRng:
    def choice(self, xs):
        return xs[0]


def case_pick_pool_table():
    nogeo = lambda p: None  # noqa: E731
    A, B, C = _e("a", "a.invalid", ids=["1", "2"]), _e("b", "b.invalid", ids=["3"]), _e("c", "c.invalid")
    rows = [
        ([A, B, C], "abc", "9", None, nogeo, "c"),
        ([A, B], "ab", "9", None, nogeo, "b"),
        ([A, B], "ab", "3", None, nogeo, "b"),
        ([_e("a", "a.invalid", ids=["1"]), _e("b", "b.invalid", ids=["2"])], "ab", "9", None, nogeo, "a"),
        ([_e("x", "h.invalid", 1, ["1"], ip="9.9.9.9"), _e("y", "h.invalid", 2, ["2"], ip="9.9.9.9"),
          _e("z", "z.invalid", 1, ["3"])], ["x", "z"], "9", None, nogeo, "z"),
        ([_e("custom", "h.invalid", 7, ["1", "2"]), _e("p", "h.invalid", 7), _e("q", "q.invalid", 7, ["3"])],
         ["p", "q"], "9", None, nogeo, "q"),
        ([_e("de", "de.invalid", 1, ["1", "2"], geo="Berlin, DE"), _e("fr", "fr.invalid", 1, geo="Paris, FR")],
         ["de", "fr"], "9", _e("old", "old.invalid", geo="Berlin, DE"), nogeo, "de"),
        ([_e("de", "de.invalid", 1, ["1"], geo="Berlin, DE"), _e("fr", "fr.invalid", 1)],
         ["de", "fr"], "9", _e("old", "old.invalid"), nogeo, "fr"),
        ([_e("de", "de.invalid", 1, ["1"], geo="Berlin, DE"), _e("xx", "xx.invalid", 1)],
         ["de", "xx"], "9", _e("old", "old.invalid", geo="Berlin, DE"), nogeo, "xx"),
        ([_e("a", "a.invalid", 1, ["1"], geo="X, DE"), _e("b", "b.invalid", 1, geo="Y, DE")],
         "ab", "9", _e("old", "old.invalid", geo="Z, FR"), lambda p: "Z, FR" if p["label"] in ("a", "old") else None, "a"),
    ]
    for entries, labels, aid, like, geo, want in rows:
        cands = [e for e in entries if e["label"] in labels]
        assert len(cands) == len(labels), (labels, entries)
        got = proxy_registry._pick_pool(cands, {"proxies": entries}, aid, _FirstRng(), like=like, geo=geo,
                                       deactivated=frozenset())
        assert got["label"] == want, (want, got)


def case_pick_pool_speed_breaks_ties_only():
    nogeo = lambda p: None  # noqa: E731
    A, B, C, D = (_e(x, f"{x}.invalid") for x in "abcd")
    for entries, ms, want in [
        ([A, B, C], {"a": 900, "b": 250, "c": 600}, ["b"]),
        ([A, B, C], {"a": 900, "b": 250}, ["b", "c"]),
        ([A, B, C], {"a": 900, "c": 250}, ["b", "c"]),
        ([A, B, C, D], {"a": 1000, "b": 300, "c": 250}, ["b", "c"]),
        ([A, B, C, D], {"a": 1000, "b": 300, "d": 280}, ["b", "d"]),
        ([A, B, C, D], {"a": 1000, "b": 700, "c": 500, "d": 900}, ["c"]),
        ([A, B, C], {"a": 1000, "b": 700, "c": 900}, ["a", "b", "c"]),
        ([A, B, C], {"a": 1000, "b": 300}, ["b", "c"]),
        ([A, B], {"a": 900}, ["b"]),
        ([_e("a", "a.invalid", ids=["1"]), B, C], {"a": 100, "b": 900}, ["c"]),
        ([A, B, C], {}, ["a", "b", "c"]),
        ([A, B, C, D], {"a": 200}, ["a", "b", "c", "d"]),
        ([A, B, C, D], {"a": 200, "b": 2000, "c": 450}, ["a", "d"]),
        ([A, B, C, D], {"a": 200, "b": 250}, ["a", "b"]),
        ([A, B, C, D], {"a": 200, "b": 250, "c": 2000}, ["a", "b"]),
        ([A, B, C, D], {"a": 200, "b": 1500, "c": 1500}, ["a", "d"]),
        ([A, B, C], {"a": 700, "b": 900}, ["c"]),
        ([_e("a", "a.invalid", ids=["1"]), B], {"a": 100, "b": 900}, ["b"]),
        ([_e("x", "h.invalid", 1, ["1"], ip="9.9.9.9"), _e("y", "h.invalid", 2, ip="9.9.9.9"), C],
         {"y": 100, "c": 900}, ["c"]),
        ([_e("de", "de.invalid", geo="Berlin, DE"), _e("fr", "fr.invalid", geo="Paris, FR")],
         {"fr": 100, "de": 900}, ["de"]),
    ]:
        seen: list[list[str]] = []

        class Rng:
            def choice(self, xs):
                seen.append(sorted(p["label"] for p in xs))
                return xs[0]
        like = _e("old", "old.invalid", geo="Berlin, DE")
        proxy_registry._pick_pool(entries, {"proxies": entries}, "9", Rng(), like=like, geo=nogeo,
                                  deactivated=frozenset(), speed=lambda p, ms=ms: ms.get(p["label"]))
        assert seen == [want], (ms, want, seen)


def case_speed_never_moves_a_kept_creator_or_crosses_a_tier():
    def pool(label, tier, ids=()):
        return {**_e(label, f"{label}.invalid", ids=ids), "pool": True, "tier": tier}
    ms = {"cur": 1500, "fast": 200, "slow": 900, "t1fast": 50}
    speed = lambda p: ms.get(p["label"])  # noqa: E731
    nogeo = lambda p: None  # noqa: E731
    proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": [
        pool("cur", 0, ["9"]), pool("fast", 0), pool("slow", 0), pool("t1fast", 1)]}))
    for _ in range(5):
        got, kept = proxy_registry.assign_pool("9", bad=set(), dead=set(), due=set(), geo=nogeo, verify=lambda p: True,
                                               deactivated=frozenset(), speed=speed)
        assert (got["label"], kept) == ("cur", True), "healthy and not due: stays, though a faster peer is idle"
        assert proxy_registry.rebalance_step(bad=set(), due=set(), geo=nogeo, verify=lambda p: True,
                                             deactivated=frozenset(), speed=speed) is None, "one Creator: no move"
    got, kept = proxy_registry.assign_pool("9", bad=set(), dead=set(), due={"cur"}, geo=nogeo, verify=lambda p: True,
                                           deactivated=frozenset(), speed=speed)
    assert (got["label"], kept) == ("fast", False), "due: the fastest of the same tier, not tier 1's faster one"
    assert proxy_failover.failover_pool("fast", bad={"fast"}, geo=nogeo, verify=lambda p: True,
                                        deactivated=frozenset(), speed=speed) == {"9": "slow"}
    assert proxy_registry.get_for_account("9")["label"] == "slow", "failover stays in tier 0 over a faster tier 1"
    assert [p["label"] for p in proxy_registry.pool_entries() if "9" in proxy_registry.ids_on(p)] == ["slow"], \
        "one IP per Creator"


def case_pick_pool_prefers_empty_over_deactivated_only():
    nogeo = lambda p: None  # noqa: E731
    for entries, off, want in [
        ([_e("a", "a.invalid", ids=["1"]), _e("b", "b.invalid")], {"1"}, "b"),
        ([_e("a", "a.invalid", ids=["1", "2"]), _e("b", "b.invalid", ids=["3"])], {"1", "2"}, "a"),
        ([_e("a", "a.invalid", ids=["1"]), _e("b", "b.invalid", ids=["2"])], {"1"}, "a"),
        ([_e("a", "a.invalid", ids=["1"]), _e("b", "b.invalid", ids=["2", "3"])], {"2", "3"}, "b"),
    ]:
        got = proxy_registry._pick_pool(entries, {"proxies": entries}, "9", _FirstRng(), like=None, geo=nogeo,
                                       deactivated=frozenset(off))
        assert got["label"] == want, (entries, off, got)


def case_every_auto_path_prefers_a_free_proxy():
    nogeo = lambda p: None  # noqa: E731

    def pool(label, ids=()):
        return {**_e(label, f"{label}.invalid", ids=ids), "pool": True}

    def write(*entries):
        proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": list(entries)}))
    for seed in range(20):
        rng = random.Random(seed)
        write(pool("used", ["1"]), pool("free"))
        got, kept = proxy_registry.assign_pool("9", bad=set(), dead=set(), due=set(), geo=nogeo,
                                               verify=lambda p: True, deactivated=frozenset(), rng=rng)
        assert (got["label"], kept) == ("free", False), ("assign", seed, got)
        write(pool("src", ["9"]), pool("used", ["1"]), pool("free"))
        assert proxy_failover.failover_pool("src", bad={"src"}, geo=nogeo, verify=lambda p: True,
                                            deactivated=frozenset(), rng=rng) == {"9": "free"}
        assert proxy_registry.get_for_account("9")["label"] == "free", ("failover", seed)
        write(pool("used", ["1", "2"]), pool("free"))
        assert proxy_registry.rebalance_step(bad=set(), due=set(), geo=nogeo, verify=lambda p: True,
                                             deactivated=frozenset(), rng=rng) == ("2", "used", "free")
        _reset(f"{L1},{L2},{L3}")
        gone, used, free = _labels(f"{L1},{L2},{L3}")
        proxy_registry.assign_account(gone, CREATOR_A)
        proxy_registry.assign_account(used, CREATOR_B)
        r = proxy_registry.sync_pool(f"{L2},{L3}", rng=rng)
        assert r["rebound"] == 1, r
        assert proxy_registry.get_for_account(CREATOR_A)["label"] == free, ("sync", seed)


def case_pick_answering_table():
    nogeo = lambda p: None  # noqa: E731
    a, b, c = _e("a", "a.invalid"), _e("b", "b.invalid", ids=["1"]), _e("c", "c.invalid", ids=["1", "2"])
    data = {"proxies": [a, b, c]}
    for answers, before, probes, want, probed in [
        ({"a": True}, {}, None, "a", ["a"]),
        ({"a": False, "b": True}, {}, None, "b", ["a", "b"]),
        ({"a": False, "b": False, "c": True}, {}, None, "c", ["a", "b", "c"]),
        ({"a": False, "b": False, "c": False}, {}, None, None, ["a", "b", "c"]),
        ({"b": True}, {"a": False}, None, "b", ["b"]),
        ({}, {"a": True}, None, "a", []),
        ({"a": False, "b": False, "c": True}, {}, 2, None, ["a", "b"]),
        ({"b": True}, {"a": False}, 1, "b", ["b"]),
        ({}, {}, 0, None, []),
    ]:
        seen: list[str] = []

        def verify(p, answers=answers, seen=seen):
            seen.append(p["label"])
            return answers[p["label"]]
        checked = dict(before)
        got = proxy_registry.pick_answering([a, b, c], data, "9", _FirstRng(), like=None, geo=nogeo,
                                            verify=verify, checked=checked, deactivated=frozenset(), probes=probes)
        assert (got["label"] if got else None, seen) == (want, probed), (answers, before, probes, got, seen)
        assert all(checked[k] == answers[k] for k in seen), checked


def case_pick_answering_drops_a_country_learned_by_its_probe():
    a, b = _e("a", "a.invalid"), _e("b", "b.invalid", ids=["1"])
    like = _e("old", "old.invalid", geo="Berlin, DE")
    for b_ok, want, probed in [(True, "b", ["a", "b"]), (False, "a", ["a", "b"])]:
        learned: dict[str, str] = {}
        seen: list[str] = []

        def verify(p, b_ok=b_ok, seen=seen, learned=learned):
            seen.append(p["label"])
            learned[p["label"]] = "Paris, FR" if p["label"] == "a" else "Berlin, DE"
            return p["label"] == "a" or b_ok
        got = proxy_registry.pick_answering([a, b], {"proxies": [a, b]}, "9", _FirstRng(), like=like,
                                            geo=lambda p, learned=learned: learned.get(p["label"]), verify=verify,
                                            checked={}, deactivated=frozenset())
        assert (got["label"], seen) == (want, probed), (b_ok, got, seen)


def _rebalance_registry(*entries):
    proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": [
        {**_e(label, f"{label}.invalid", ids=ids, geo=geo), "pool": True, "tier": tier}
        for label, tier, ids, geo in entries]}))
    proxy_registry.seed_external()


def _step(bad=(), due=(), answers=None, deactivated=(), tiers=(0,), geo=None, seen=None):
    seen = [] if seen is None else seen

    def verify(p):
        seen.append(p["label"])
        return (answers or {}).get(p["label"], True)
    return proxy_registry.rebalance_step(bad=set(bad), due=set(due), geo=lambda p: (geo or {}).get(p["label"]),
                                         verify=verify, deactivated=frozenset(deactivated), tiers=tiers,
                                         rng=_FirstRng())


def _loads_by_label():
    return {p["label"]: proxy_registry.ids_on(p) for p in proxy_registry.list_proxies()}


def case_rebalance_spreads_a_stack_one_move_per_step():
    _rebalance_registry(("a", 0, ["1", "2", "3", "4"], None), ("b", 0, [], None), ("c", 0, [], None),
                        ("d", 0, [], None), ("t2", 2, ["8", "9"], None), ("t2b", 2, [], None))
    switched: list[list[str]] = []
    proxy_registry._switch_listeners.append(switched.append)
    try:
        steps = [_step() for _ in range(4)]
    finally:
        proxy_registry._switch_listeners.remove(switched.append)
    assert steps == [("4", "a", "b"), ("3", "a", "c"), ("2", "a", "d"), None], steps
    assert switched == [["4"], ["3"], ["2"]], switched
    assert _loads_by_label() == {"a": ["1"], "b": ["4"], "c": ["3"], "d": ["2"], "t2": ["8", "9"], "t2b": []}
    assert _step(tiers=(0, 2)) == ("9", "t2", "t2b"), "another tier only when asked for"


def case_rebalance_leaves_a_tier_alone_table():
    rows = [
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None), ("c", 0, [], None)], {"bad": ["c"]}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None)], {"due": ["a"]}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None), ("c", 1, [], None)], {"bad": ["c"]}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None), ("c", 1, [], None)], {"due": ["c"]}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, ["3"], None)], {}, []),
        ([("a", 0, ["1"], None), ("b", 0, [], None)], {}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None)], {"deactivated": ["2"]}, []),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None)], {"answers": {"b": False}}, ["b"]),
        ([("a", 0, ["1", "2"], None), ("b", 0, [], None), ("c", 0, [], None), ("d", 0, [], None)],
         {"answers": {"b": False, "c": False, "d": False}}, ["b", "c"]),
        ([("a", 0, ["1", "2"], "Berlin, DE"), ("b", 0, [], "Paris, FR")], {}, []),
        ([("a", 0, ["1", "2"], "Berlin, DE"), ("b", 0, [], None)], {"geo": {"b": "Paris, FR"}}, []),
    ]
    for entries, kw, probed in rows:
        _rebalance_registry(*entries)
        before, seen = _loads_by_label(), []
        assert _step(seen=seen, **kw) is None, (entries, kw)
        assert _loads_by_label() == before and seen == probed, (entries, kw, seen)


def case_rebalance_rejects_wrong_country_learned_by_probe():
    _rebalance_registry(("a", 0, ["1", "2"], "Berlin, DE"), ("b", 0, [], None))
    geo = {}

    def verify(p):
        geo[p["label"]] = "Paris, FR"
        return True

    step = proxy_registry.rebalance_step(bad=set(), due=set(), geo=lambda p: geo.get(p["label"]),
                                         verify=verify, deactivated=frozenset(), rng=_FirstRng())
    assert geo == {"b": "Paris, FR"}
    assert step is None
    assert _loads_by_label() == {"a": ["1", "2"], "b": []}


def case_rebalance_picks_an_answering_same_country_target():
    _rebalance_registry(("a", 0, ["1", "2", "3"], "Berlin, DE"), ("b", 0, [], None), ("c", 0, [], "Paris, FR"),
                        ("d", 0, [], None))
    seen: list[str] = []
    assert _step(answers={"b": False}, deactivated=["3"], seen=seen) == ("2", "a", "d"), "skips b, never the FR c"
    assert seen == ["b", "d"], seen
    _rebalance_registry(("a", 0, ["1", "2"], None), ("b", 0, [], "Paris, FR"))
    assert _step() == ("2", "a", "b"), "an unknown source country takes any idle peer"


def case_rebalance_skips_an_unfixable_stack():
    _rebalance_registry(("us", 0, ["1", "2", "3"], "US"), ("eu", 0, ["4", "5"], "DE"),
                        ("idle", 0, [], "DE"))
    seen = []
    assert _step(seen=seen) == ("5", "eu", "idle")
    assert seen == ["idle"] and _loads_by_label() == {"us": ["1", "2", "3"], "eu": ["4"], "idle": ["5"]}


def case_rebalance_loses_a_race_to_a_concurrent_bind():
    _rebalance_registry(("a", 0, ["1", "2"], None), ("b", 0, [], None))

    def verify(p):
        proxy_registry.assign_account("b", "7")
        return True
    got = proxy_registry.rebalance_step(bad=set(), due=set(), geo=lambda p: None, verify=verify,
                                        deactivated=frozenset(), rng=_FirstRng())
    assert got is None and _loads_by_label() == {"a": ["1", "2"], "b": ["7"]}, (got, _loads_by_label())


def case_rebalance_leaves_the_last_creator_in_place():
    _rebalance_registry(("a", 0, ["1", "2"], None), ("b", 0, [], None), ("c", 1, [], None))

    def verify(p):
        proxy_registry.assign_account("c", "1")
        return True

    got = proxy_registry.rebalance_step(bad=set(), due=set(), geo=lambda p: None, verify=verify,
                                        deactivated=frozenset(), rng=_FirstRng())
    assert got is None and _loads_by_label() == {"a": ["2"], "b": [], "c": ["1"]}


def case_assign_fallback_table():
    nogeo = lambda p: None  # noqa: E731

    def pool(label, tier, ids):
        return {**_e(label, f"{label}.invalid", ids=ids), "pool": True, "tier": tier}
    fansly, fanvue, privacy = ("fallback-fansly", "fallback-fanvue", "fallback-privacy")
    for aid, platform in ((fansly, "fansly"), (fanvue, "fanvue"), (privacy, "privacy")):
        account_registry.upsert_account(aid, platform=platform)
    rows = [
        ([("d", 0, []), ("f", 0, [fansly, fanvue, privacy])], "df", "d", {}, "f", []),
        ([("d", 0, []), ("f", 0, []), ("u", 0, [fansly, fanvue])], "df", "d", {"u": False}, "u", ["u"]),
        ([("d", 0, []), ("f", 1, [fansly])], "df", "d", {}, "f", []),
        ([("f", 0, [fansly]), ("g", 1, [])], "fg", "", {}, "f", []),
        ([("d", 0, ["1"]), ("e", 0, [])], "de", "de", {}, "e", []),
    ]
    for entries, bad, dead, answers, want, probed in rows:
        proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": [pool(*e) for e in entries]}))
        seen: list[str] = []

        def verify(p, answers=answers, seen=seen):
            seen.append(p["label"])
            return answers[p["label"]]
        got, kept = proxy_registry.assign_pool("9", bad=set(bad), dead=set(dead), due=set(), geo=nogeo,
                                               verify=verify, deactivated=frozenset(), rng=_FirstRng())
        assert (got["label"], seen, kept) == (want, probed, False), (entries, bad, dead, got, seen)
        assert proxy_registry.get_for_account("9")["label"] == want


def case_tier_order_table():
    text = "t-a.invalid:1,t-b.invalid:1,|,t-c.invalid:1,t-d.invalid:1,|,t-e.invalid:1,t-f.invalid:1"
    name_of = dict(zip(_labels(text), "abcdef"))
    nogeo = lambda p: None  # noqa: E731
    for name, platform in (("a", "fansly"), ("b", "fanvue"), ("c", "privacy"), ("e", "onlyfans")):
        account_registry.upsert_account(f"tier-{name}", platform=platform)

    def setup():
        _reset(text)
        by = {v: k for k, v in name_of.items()}
        for n in "abce":
            proxy_registry.assign_account(by[n], f"tier-{n}")
        assert [p["tier"] for p in proxy_registry.pool_entries()] == [0, 0, 1, 1, 2, 2]
        return by

    def verify_of(dead, seen):
        return lambda p: seen.append(name_of[p["label"]]) or name_of[p["label"]] not in dead

    for aid, due, dead, want, probed in [
        ("7", "", "", "a", "a"),
        ("7", "", "a", "b", "ab"),
        ("7", "", "ab", "d", "ab"),
        ("tier-e", "e", "", "f", "f"),
        ("tier-e", "e", "f", "a", "fa"),
    ]:
        by, seen = setup(), []
        p, kept = proxy_registry.assign_pool(aid, bad=set(), dead=set(), due={by[n] for n in due}, geo=nogeo,
                                             verify=verify_of(dead, seen), deactivated=frozenset(), rng=_FirstRng())
        assert (name_of[p["label"]], "".join(seen), kept) == (want, probed, False), (aid, due, dead, p, seen)
    for src, dead, want, probed in [
        ("e", "", "f", "f"),
        ("e", "f", "a", "fa"),
        ("a", "", "b", "b"),
        ("a", "b", "d", "bd"),
        ("c", "", "d", "d"),
    ]:
        by, seen = setup(), []
        moved = proxy_failover.failover_pool(by[src], bad=set(), geo=nogeo, verify=verify_of(dead, seen),
                                             deactivated=frozenset(), rng=_FirstRng())
        assert len(moved) == 1, moved
        got = name_of[proxy_registry.get_for_account(next(iter(moved)))["label"]]
        assert (got, "".join(seen)) == (want, probed), (src, dead, got, seen)

def case_sync_prefers_idle_later_tier_to_sharing():
    _reset(f"{L1},{L2},|,{L3}")
    first, second, spare = _labels(f"{L1},{L2},|,{L3}")
    proxy_registry.assign_account(first, CREATOR_A)
    proxy_registry.assign_account(second, CREATOR_B)
    proxy_registry.sync_pool(f"{L2},|,{L3}")
    assert proxy_registry.get_for_account(CREATOR_A)["label"] == spare
    assert proxy_registry.get_for_account(CREATOR_B)["label"] == second

def case_pool_rows_carry_speed_and_creator_count_never_the_proxy():
    import proxy_health_decide
    _reset(f"{L1},{L2},{L3}")
    first = proxy_registry.pool_entries()[0]["label"]
    account_registry.upsert_account(CREATOR_A, platform="fansly")
    account_registry.upsert_account(CREATOR_B, platform="fanvue")
    account_registry.upsert_account("pool-watcher-1", platform="privacy", role=account_registry.ROLE_WATCHER)
    try:
        for aid in (CREATOR_A, CREATOR_B, "pool-watcher-1", "deleted-creator-9"):
            proxy_registry.assign_account(first, aid)
        proxy_health._state[first] = {**proxy_health_decide.blank(), "probe": {"ok": True, "ttfb_ms": 321},
                                      "probed_at": proxy_health._now()}
        for client, mine in ((OWNER_A, CREATOR_A), (OWNER_B, CREATOR_B)):
            r = client.get("/admin/proxies")
            rows = r.json()["pool"]["proxies"]
            assert len(rows) == 1 and set(rows[0]) == {"slot", "health", "ttfb_ms", "creators", "account_ids"}, rows
            assert (rows[0]["ttfb_ms"], rows[0]["creators"], rows[0]["account_ids"]) == (321, 1, [mine]), rows
            for needle in (first, "pool-1.invalid", "pooluser1", PW, "8001"):
                assert needle not in r.text, f"pool field {needle!r} leaked"
        rows = fx.login_owner("agency_master").get("/admin/proxies").json()["pool"]["proxies"]
        row = next(x for x in rows if x["slot"] == 1)
        assert row["creators"] == 2 and row["ttfb_ms"] == 321, f"live Creators only, no Watcher or stale id: {rows}"
    finally:
        proxy_health._state.pop(first, None)
        _reset()
        account_registry.upsert_account(CREATOR_A, platform="onlyfans")
        account_registry.upsert_account(CREATOR_B, platform="onlyfans")


def _down(label: str) -> list[str]:
    import proxy_health_decide
    proxy_health._moves.clear()
    proxy_health._state[label] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "down"}
    return proxy_health._failover(label)


def _last_failover(client, label: str):
    r = client.get("/admin/proxies")
    for p in proxy_registry.pool_entries():
        assert p["label"] not in r.text, "a pool label leaked through last_failover"
    return next(p for p in r.json()["proxies"] if p["label"] == label)["health"].get("last_failover")


def case_custom_row_shows_last_failover_clamped_to_the_viewer():
    import proxy_health_decide
    _reset(L1)
    pool_label = proxy_registry.pool_entries()[0]["label"]
    proxy_registry.upsert({"label": "mine-2", "host": "custom2.invalid", "port": 9001, "user_id": IDS["agency_a_owner"]})
    proxy_registry.upsert({"label": "shared-1", "host": "shared1.invalid", "port": 9002})
    proxy_registry.upsert({"label": "shared-2", "host": "shared2.invalid", "port": 9003})
    account_registry.upsert_account(CREATOR_B, platform="fansly")
    try:
        proxy_registry.assign_account("mine", CREATOR_A)
        proxy_registry.assign_account("mine", CREATOR_B)
        assert sorted(_down("mine")) == sorted([CREATOR_A, CREATOR_B])
        assert _last_failover(OWNER_A, "mine")["moved"] == [{"account_id": CREATOR_A, "to": "mine-2"}]
        proxy_registry.assign_account("shared-1", CREATOR_A)
        assert _down("shared-1") == [CREATOR_A]
        assert _last_failover(OWNER_A, "shared-1")["moved"] == [{"account_id": CREATOR_A, "to": "shared-2"}]
        assert _last_failover(OWNER_B, "shared-1") is None, "no visible move: no failover shown"
        proxy_health._step("mine", lambda: proxy_health_decide.FailedOver(5.0, ((CREATOR_A, pool_label),)))
        assert _last_failover(OWNER_A, "mine") == {"at": 5.0, "moved": [{"account_id": CREATOR_A, "to": None}]}
        assert OWNER_A.delete("/admin/proxies/mine").status_code == 200
        proxy_registry.upsert(dict(CUSTOM))
        assert _last_failover(OWNER_A, "mine") is None, "a new proxy under a deleted label starts clean"
    finally:
        _reset()
        account_registry.upsert_account(CREATOR_B, platform="onlyfans")
        for label in ("mine", "mine-2", "shared-1", "shared-2"):
            proxy_health._state.pop(label, None)


_harness.run()
