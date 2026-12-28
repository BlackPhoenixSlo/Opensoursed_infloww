from __future__ import annotations

import json

import _harness
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

import accounts
import proxy_failover
import proxies
import proxies_admin_api


def test_assignment_route_preserves_winner_and_rejects_alias(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    monkeypatch.setattr(proxies_admin_api, "_get_request_user", lambda: None)
    monkeypatch.setattr(proxies_admin_api, "assert_account_owned", lambda _: None)
    monkeypatch.setattr(proxies_admin_api, "_invalidate_client", lambda: None)
    monkeypatch.setattr(proxies_admin_api, "_kick_db_sync", lambda _: None)
    app = FastAPI()
    app.include_router(proxies_admin_api.router)
    for label, host in [("primary", "proxy.invalid"), ("alias", "PROXY.invalid.")]:
        proxies.upsert({"host": host, "port": 8000, "label": label, "password": "fixture-secret"})
    client = TestClient(app)
    for aid, platform in [("1", "onlyfans"), ("2", "fansly"), ("3", "fanvue"), ("4", "privacy"),
                          ("5", "onlyfans"), ("6", "loyalfans")]:
        accounts.upsert_account(aid, platform=platform)
    for aid in ("1", "2", "3", "4", "6", "1"):
        assert client.post("/admin/proxies/assign", json={"label": "primary", "account_id": aid}).status_code == 200
    before = proxies.REGISTRY_PATH.read_text()
    response = client.post("/admin/proxies/assign", json={"label": "alias", "account_id": "5"})
    assert response.status_code == 409
    assert "fixture-secret" not in response.text
    assert json.loads(before)["proxies"][0]["assigned_account_ids"] == ["1", "2", "3", "4", "6"]
    assert proxies.REGISTRY_PATH.read_text() == before


def test_control_route_serializes_cross_cell_claims(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import sha256
    import sqlite3
    from threading import Barrier

    from importlib import import_module
    import proxy_binding_control as control

    path = str(tmp_path / "control.db")
    monkeypatch.setattr(import_module("db.engine"), "sync_database_url", lambda: f"sqlite:///{path}")
    control.install(path)
    monkeypatch.setenv("OI_CELL_COPY_KEYS", ",".join(
        f"{cell}:{sha256(cell.encode()).hexdigest()}" for cell in ("s01", "s02")
    ))
    monkeypatch.setattr(control, "read_placement", lambda: {
        "generation": 1, "cells": {"s01": {"role": "data"}, "s02": {"role": "data"}},
        "accounts": {"onlyfans:1": "s01", "onlyfans:2": "s02"},
    })
    app = FastAPI()
    app.include_router(control.router)
    identity = proxies.proxy_identity({"host": "proxy.invalid", "port": 8000})

    def post(cell, phase, rows=(), additions=(), revision=None):
        with TestClient(app) as client:
            return client.post("/fleet/proxy-bindings", headers={"Authorization": f"Bearer {cell}"},
                               json={"phase": phase, "current": rows, "added": additions, "revision": revision})

    for cell in ("s01", "s02"):
        revision = post(cell, "prepare").json()["revision"]
        assert post(cell, "commit", revision=revision).status_code == 200
    barrier = Barrier(2)

    def contender(n):
        cell = f"s0{n}"
        claim = (identity, "onlyfans", str(n))
        barrier.wait()
        return cell, claim, post(cell, "prepare", additions=[claim])

    with ThreadPoolExecutor(2) as pool:
        first, second = sorted(pool.map(contender, (1, 2)), key=lambda row: row[2].status_code)
    winner, claim, response = first
    assert response.status_code == 200
    assert second[2].status_code == 409
    loser, losing_claim, _ = second
    assert post(loser, "commit", revision=response.json()["revision"]).status_code == 409
    assert post(loser, "prepare", additions=[claim]).status_code == 403
    assert post(winner, "commit", [claim], revision=response.json()["revision"]).status_code == 200
    repeat = post(winner, "prepare", [claim], [claim])
    assert repeat.status_code == 200
    assert post(winner, "commit", [claim], revision=repeat.json()["revision"]).status_code == 200
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT identity, platform, account_id, cell FROM proxy_binding_inventory").fetchall() == [
            (*claim, winner)
        ]
    assert losing_claim != claim


@pytest.mark.parametrize("legacy", [False, True], ids=["retired", "legacy"])
def test_control_releases_old_binding_after_cell_retires_and_creator_rebinds(tmp_path, monkeypatch, legacy):
    from hashlib import sha256
    from importlib import import_module
    import sqlite3

    import proxy_binding_control as control

    path = str(tmp_path / "control.db")
    source, destination, peer = "s01", "s02", "s03"
    placement = {"generation": 1, "cells": {cell: {"role": "data"} for cell in (source, destination, peer)},
                 "accounts": {"onlyfans:1": source, "onlyfans:2": peer, "onlyfans:3": source}}
    monkeypatch.setattr(control, "read_placement", lambda: placement)
    monkeypatch.setattr(import_module("db.engine"), "sync_database_url", lambda: f"sqlite:///{path}")
    monkeypatch.setenv("OI_CELL_COPY_KEYS", ",".join(
        f"{cell}:{sha256(cell.encode()).hexdigest()}" for cell in (source, destination, peer)
    ))
    control.install(path)
    app = FastAPI()
    app.include_router(control.router)
    client = TestClient(app)

    def post(cell, phase, current=(), added=(), revision=None):
        return client.post("/fleet/proxy-bindings", headers={"Authorization": f"Bearer {cell}"},
                           json={"phase": phase, "current": current, "added": added, "revision": revision})

    def sync(cell, current=()):
        prepared = post(cell, "prepare", current)
        assert prepared.status_code == 200
        assert post(cell, "commit", current, revision=prepared.json()["revision"]).status_code == 200

    old_binding = ("a" * 64, "onlyfans", "1")
    new_binding = ("b" * 64, "onlyfans", "1")
    source_binding = ("c" * 64, "onlyfans", "3")
    reclaimed = (old_binding[0], "onlyfans", "2")
    sync(source, [old_binding, source_binding])
    sync(destination)
    sync(peer)

    placement["generation"] += 1
    placement["accounts"]["onlyfans:1"] = destination
    if legacy:
        placement["cells"][source]["legacy"] = True
    else:
        del placement["cells"][source]
        del placement["accounts"]["onlyfans:3"]
    assert post(source, "prepare").status_code == 403
    sync(peer)
    assert post(peer, "prepare", added=[reclaimed]).status_code == 503
    sync(destination, [old_binding])
    assert post(peer, "prepare", added=[reclaimed]).status_code == 409

    prepared = post(destination, "prepare", [old_binding], [new_binding])
    assert prepared.status_code == 200
    assert post(peer, "prepare", added=[(new_binding[0], "onlyfans", "2")]).status_code == 409
    assert post(destination, "commit", [new_binding], revision=prepared.json()["revision"]).status_code == 200
    if legacy:
        assert post(peer, "prepare", added=[(source_binding[0], "onlyfans", "2")]).status_code == 409
    prepared = post(peer, "prepare", added=[reclaimed])
    assert prepared.status_code == 200, prepared.text
    assert post(peer, "commit", [reclaimed], revision=prepared.json()["revision"]).status_code == 200
    with sqlite3.connect(path) as db:
        assert set(db.execute("SELECT identity, platform, account_id, cell FROM proxy_binding_inventory"
                              " WHERE cell IN (?, ?)", (destination, peer))) == {
            (*new_binding, destination), (*reclaimed, peer),
        }


def test_fanvue_official_http_uses_binding_and_fails_closed(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    import pytest
    import requests

    from fanvue_backend import CreatorHTTP
    import fanvue_client

    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.server.server_port, self.path, self.headers["Authorization"]))
            if self.server.drop:
                self.connection.shutdown(2)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"uuid":"fixture"}')

        def log_message(self, *_):
            pass

    with ExitStack() as stack:
        def serve():
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
            server.drop = False
            thread = Thread(target=server.serve_forever)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            return server

        target, proxy = serve(), serve()
        url = f"http://127.0.0.1:{target.server_port}/v1/users/me"
        monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
        monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
        accounts.upsert_account("8", platform="fanvue")
        headers = {"Authorization": "Bearer synthetic"}
        session = stack.enter_context(CreatorHTTP("8"))
        monkeypatch.setattr(fanvue_client, "API_BASE", f"http://127.0.0.1:{target.server_port}")
        api = fanvue_client.FanvueClient(fanvue_client.StaticGrant("synthetic", "client"), session, creator="8")
        assert api.request("GET", "/v1/users/me") == {"uuid": "fixture"}
        proxies.upsert({"host": "127.0.0.1", "port": proxy.server_port, "label": "loopback"})
        proxies.assign_account("loopback", "8")
        assert api.request("GET", "/v1/users/me") == {"uuid": "fixture"}
        proxy.drop = True
        with pytest.raises(requests.ConnectionError, match="Fanvue egress request failed"):
            session.get(url, headers=headers, timeout=1)
        assert hits == [(target.server_port, "/v1/users/me", "Bearer synthetic"),
                        (proxy.server_port, url, "Bearer synthetic"),
                        (proxy.server_port, url, "Bearer synthetic")]


def test_required_egress_refuses_missing_binding():
    for platform in ("onlyfans", "fansly", "privacy", "loyalfans"):
        assert isinstance(proxies.egress(proxies.Ok({"proxies": []}), "1", platform=platform), proxies.Refuse)
    assert isinstance(proxies.egress(proxies.Ok({"proxies": []}), "1", platform="fanvue"), proxies.Direct)


def test_pool_and_failover_refuse_occupied_platform_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    source = {"label": "source", "host": "source.invalid", "port": 8000, "pool": True}
    target = {"label": "target", "host": "target.invalid", "port": 8000, "pool": True}
    proxies.upsert(source)
    proxies.upsert(target)
    proxies.assign_account("source", "1")
    proxies.assign_account("target", "2")
    before = proxies.REGISTRY_PATH.read_text()
    with pytest.raises(LookupError):
        proxies.assign_pool("3", bad=set(), dead=set(), due=set(), geo=lambda _: None,
                            verify=lambda _: pytest.fail("occupied proxy was probed"), deactivated=frozenset())
    assert proxies.commit_failover(source, {"1": "target"}, {"target": target},
                                   hold=lambda: False, keep=lambda *_: True) == {}
    assert proxies.REGISTRY_PATH.read_text() == before


@pytest.fixture
def proxy_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    monkeypatch.setattr(proxies, "CELLS", False)
    monkeypatch.setattr(proxies, "_pending_bindings", {})
    accounts.upsert_account("3", platform="fansly")
    return proxies.REGISTRY_PATH


def _pool_entry(label, *, host=None, tier=0, ids=()):
    return {"label": label, "host": host or f"{label}.invalid", "port": 8000, "pool": True,
            "tier": tier, "assigned_account_ids": list(ids)}


def _loads_on_disk(path):
    return {p["host"]: proxies.ids_on(p) for p in json.loads(path.read_text())["proxies"]}


def _failover(verify):
    return proxy_failover.failover_pool("source", bad=set(), geo=lambda _: None, verify=verify,
                                        deactivated=frozenset())


def test_failover_skips_occupied_platform_and_reserves_across_aliases(proxy_registry):
    proxy_registry.write_text(json.dumps({"proxies": [
        _pool_entry("source", ids=("1", "2", "3")),
        _pool_entry("occupied", ids=("4",)),
        _pool_entry("first", tier=1),
        _pool_entry("alias", host="FIRST.invalid.", tier=2),
        _pool_entry("second", tier=3),
    ]}))
    probes = []
    assert _failover(lambda p: probes.append(p["label"]) or True) == {
        "1": "first", "2": "second", "3": "occupied",
    }
    assert probes == ["first", "second", "occupied"]
    assert _loads_on_disk(proxy_registry) == {
        "source.invalid": [], "occupied.invalid": ["4", "3"], "first.invalid": ["1"],
        "FIRST.invalid.": [], "second.invalid": ["2"],
    }


def test_failover_keeps_working_after_mover_runs_out_of_capacity(proxy_registry):
    proxy_registry.write_text(json.dumps({"proxies": [
        _pool_entry("source", ids=("1", "2", "3")), _pool_entry("target"),
    ]}))
    assert _failover(lambda _: True) == {"1": "target", "3": "target"}
    assert _loads_on_disk(proxy_registry) == {"source.invalid": ["2"], "target.invalid": ["1", "3"]}


def test_failover_rechecks_a_stale_claim_and_commits_other_move(proxy_registry):
    proxy_registry.write_text(json.dumps({"proxies": [
        _pool_entry("source", ids=("1", "3")), _pool_entry("target"), _pool_entry("spare", tier=1),
    ]}))

    def verify(p):
        assert p["label"] == "target"
        proxies.assign_account("target", "4")
        return True

    assert _failover(verify) == {"3": "target"}
    assert _loads_on_disk(proxy_registry) == {"source.invalid": ["1"], "target.invalid": ["4", "3"],
                                             "spare.invalid": []}


def test_pool_sync_updates_inventory_even_when_an_orphan_has_no_slot(proxy_registry):
    previous = "gone.invalid:8000,occupied.invalid:8000"
    proxies.sync_pool(previous)
    gone, occupied = [p["label"] for p in proxies.pool_entries()]
    for aid in ("1", "3"):
        proxies.assign_account(gone, aid)
    proxies.assign_account(occupied, "4")

    wanted = "occupied.invalid:8000,|,OCCUPIED.invalid.:8000"
    result = proxies.sync_pool(wanted)
    assert (result["size"], result["rebound"], result["dropped"], result["changed"]) == (2, 1, 1, True)
    assert _loads_on_disk(proxy_registry) == {"occupied.invalid": ["4"], "OCCUPIED.invalid.": ["3"]}
    assert proxies.get_for_account("1") is None
    assert proxies.sync_pool(wanted)["changed"] is False


@pytest.mark.parametrize("operation", ["failover", "sync"])
def test_bulk_moves_preserve_another_cells_claim(proxy_registry, monkeypatch, tmp_path, operation):
    from importlib import import_module
    import sqlite3
    import httpx
    import proxy_binding_control as control

    path = str(tmp_path / "control.db")
    control.install(path)
    owner, peer = "s02", "s03"
    placement = {"generation": 1, "cells": {cell: {"role": "data"} for cell in (owner, peer)},
                 "accounts": {"onlyfans:1": owner, "fansly:3": owner, "onlyfans:4": peer}}
    proxies.sync_pool("source.invalid:8000,target.invalid:8000")
    source, target = proxies.pool_entries()
    for aid in ("1", "3"):
        proxies.assign_account(source["label"], aid)
    target_id = proxies.proxy_identity(target)
    source_id = proxies.proxy_identity(source)
    winner = (target_id, "onlyfans", "4")
    app = FastAPI()
    app.include_router(control.router)
    client = TestClient(app)
    monkeypatch.setattr(import_module("db.engine"), "sync_database_url", lambda: f"sqlite:///{path}")
    monkeypatch.setattr(control, "read_placement", lambda: placement)
    monkeypatch.setattr(control, "caller", lambda header: header.removeprefix("Bearer "))
    monkeypatch.setenv("OI_CELL_CONTROL_URL", "http://testserver")
    monkeypatch.setenv("OI_CELL_COPY_KEY", owner)
    monkeypatch.setattr(httpx, "post", client.post)
    revision = control.update(path, peer, control.Update(phase="prepare", current=set(),
                                                         identity_version=control.IDENTITY_VERSION))
    control.update(path, peer, control.Update(phase="commit", current=set(),
                                              identity_version=control.IDENTITY_VERSION, **revision))
    current = {(source_id, "onlyfans", "1"), (source_id, "fansly", "3")}
    revision = control.send("prepare", current)["revision"]
    control.send("commit", current, revision=revision)

    def claim_target(_=None):
        revision = control.update(path, peer, control.Update(phase="prepare", current=set(), added={winner},
                                                             identity_version=control.IDENTITY_VERSION))
        control.update(path, peer, control.Update(phase="commit", current={winner},
                                                  identity_version=control.IDENTITY_VERSION, **revision))
        return True

    monkeypatch.setattr(proxies, "CELLS", True)
    monkeypatch.setenv("OI_ACCOUNTS", "onlyfans:1,fansly:3")
    if operation == "failover":
        assert proxy_failover.failover_pool(source["label"], bad=set(), geo=lambda _: None, verify=claim_target,
                                            deactivated=frozenset()) == {"3": target["label"]}
        assert _loads_on_disk(proxy_registry) == {"source.invalid": ["1"], "target.invalid": ["3"]}
        expected = {(source_id, "onlyfans", "1", owner)}
    else:
        claim_target()
        result = proxies.sync_pool("target.invalid:8000")
        assert (result["rebound"], result["dropped"], result["changed"]) == (1, 1, True)
        assert _loads_on_disk(proxy_registry) == {"target.invalid": ["3"]}
        expected = set()
    with sqlite3.connect(path) as db:
        assert set(db.execute("SELECT identity, platform, account_id, cell FROM proxy_binding_inventory")) == {
            (*winner, peer), (target_id, "fansly", "3", owner), *expected,
        }


def test_existing_binding_collisions_are_preserved(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    fixture = {"label": "legacy", "host": "proxy.invalid", "port": 8000, "assigned_account_ids": ["1", "2"]}
    proxies.REGISTRY_PATH.write_text(json.dumps({"proxies": [fixture]}))
    before = proxies.REGISTRY_PATH.read_text()
    with pytest.raises(proxies.BindingConflict, match="proxy_binding_conflict"):
        proxies.assign_account("legacy", "3")
    assert proxies.REGISTRY_PATH.read_text() == before
    for aid in ("1", "2"):
        assert proxies.get_for_account(aid) == fixture


def test_legacy_session_binding_survives_another_platform_joining(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    accounts.upsert_account("1", platform="onlyfans")
    accounts.upsert_account("2", platform="fanvue")
    session = accounts.account_dir("1") / "session_fixture.json"
    session.write_text("{}")
    accounts.record_session("1", session)
    legacy = {"label": "legacy", "host": "proxy.invalid", "port": 8000, "assigned_session": session.name}
    proxies.REGISTRY_PATH.write_text(json.dumps({"proxies": [legacy]}))
    proxies.assign_account("legacy", "2")
    assert proxies.get_for_account("1")["label"] == "legacy"
    assert proxies.get_for_account("2")["label"] == "legacy"


def test_dropped_pool_orphan_holds_egress_until_rebound(proxy_registry):
    proxies.sync_pool("gone.invalid:8000,occupied.invalid:8000")
    gone, occupied = [p["label"] for p in proxies.pool_entries()]
    proxies.assign_account(gone, "1")
    proxies.assign_account(occupied, "4")
    proxies.sync_pool("occupied.invalid:8000")
    assert isinstance(proxies.egress(proxies.registry(), "1"), proxies.Refuse)
    assert proxies.unbind_pool("1") is True
    assert isinstance(proxies.egress(proxies.registry(), "1"), proxies.Direct)
    proxies.sync_pool("gone.invalid:8000,occupied.invalid:8000")
    gone2 = next(p["label"] for p in proxies.pool_entries() if p["host"] == "gone.invalid")
    proxies.assign_account(gone2, "1")
    proxies.sync_pool("occupied.invalid:8000")
    assert isinstance(proxies.egress(proxies.registry(), "1"), proxies.Refuse)
    proxies.upsert({"label": "replacement", "host": "fresh.invalid", "port": 8000})
    proxies.assign_account("replacement", "1")
    assert isinstance(proxies.egress(proxies.registry(), "1"), proxies.Proxy)


def test_gateway_usernames_have_distinct_identities(proxy_registry):
    proxies.upsert({"label": "gw1", "host": "gate.invalid", "port": 7000, "username": "slot1", "password": "pw"})
    proxies.upsert({"label": "gw2", "host": "gate.invalid", "port": 7000, "username": "slot2", "password": "pw"})
    assert proxies.proxy_identity({"host": "gate.invalid", "port": 7000, "username": "slot1", "password": "pw"}) != (
        proxies.proxy_identity({"host": "gate.invalid", "port": 7000, "username": "slot2", "password": "pw"})
    )
    assert proxies.proxy_identity({"host": "gate.invalid", "port": 7000, "username": "slot1"}) == (
        proxies.proxy_identity({"host": "gate.invalid", "port": 7000})
    )
    proxies.assign_account("gw1", "1")
    proxies.assign_account("gw2", "2")
    assert proxies.get_for_account("1")["label"] == "gw1"
    assert proxies.get_for_account("2")["label"] == "gw2"


def test_failover_warns_when_mover_has_no_target(proxy_registry, caplog):
    proxy_registry.write_text(json.dumps({"proxies": [
        _pool_entry("source", ids=("1", "2")), _pool_entry("target"),
    ]}))
    with caplog.at_level("WARNING"):
        assert _failover(lambda _: True) == {"1": "target"}
    assert "proxy_failover_no_target" in caplog.text and "account=2" in caplog.text


def test_control_refuses_added_binding_when_legacy_cell_has_unreported_inventory(tmp_path, monkeypatch):
    import proxy_binding_control as control
    from fastapi import HTTPException

    path = str(tmp_path / "control.db")
    control.install(path)
    placement = {"generation": 1, "cells": {"s00": {"role": "data", "legacy": True}, "s01": {"role": "data"}},
                 "accounts": {"onlyfans:1": "s00", "onlyfans:2": "s01"}}
    monkeypatch.setattr(control, "read_placement", lambda: placement)
    rev = control.update(path, "s01", control.Update(phase="prepare", current=set()))["revision"]
    control.update(path, "s01", control.Update(phase="commit", current=set(), revision=rev))
    legacy_id, free_id = "a" * 64, "b" * 64
    with pytest.raises(HTTPException) as exc:
        control.update(path, "s01", control.Update(phase="prepare", current=set(), added={(free_id, "onlyfans", "2")}))
    assert exc.value.status_code == 503 and exc.value.detail == "proxy_binding_inventory_pending"

    assert control.seed_legacy(path, "s00", [(legacy_id, "onlyfans", "1"), ("c" * 64, "onlyfans", "")]) == 2
    with pytest.raises(HTTPException) as clash:
        control.update(path, "s01", control.Update(phase="prepare", current=set(), added={(legacy_id, "onlyfans", "2")}))
    assert clash.value.status_code == 409 and clash.value.detail == "proxy_binding_conflict"
    with pytest.raises(HTTPException) as pool_clash:
        control.update(path, "s01", control.Update(phase="prepare", current=set(), added={("c" * 64, "onlyfans", "2")}))
    assert pool_clash.value.status_code == 409 and pool_clash.value.detail == "proxy_binding_conflict"
    ok = control.update(path, "s01", control.Update(phase="prepare", current=set(), added={(free_id, "onlyfans", "2")}))
    assert ok["revision"].startswith("1:")
    control.update(path, "s01", control.Update(phase="commit", current={(free_id, "onlyfans", "2")}, revision=ok["revision"]))
    placement["cells"]["s02"] = {"role": "data"}
    rev2 = control.update(path, "s02", control.Update(phase="prepare", current=set(), identity_version=2))["revision"]
    control.update(path, "s02", control.Update(phase="commit", current=set(), revision=rev2, identity_version=2))
    with pytest.raises(HTTPException) as mixed:
        control.update(path, "s01", control.Update(phase="prepare", current=set(), added={(free_id, "onlyfans", "2")},
                                                   identity_version=1))
    assert mixed.value.status_code == 503 and mixed.value.detail == "proxy_binding_inventory_pending"


def test_fanvue_creator_http_preserves_connect_timeout_for_before_tunnel(tmp_path, monkeypatch):
    import requests
    import fanvue_backend
    from fanvue_backend import CreatorHTTP, FanvueUnreachable

    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    accounts.upsert_account("8", platform="fanvue")
    session = CreatorHTTP("8")
    monkeypatch.setattr(requests.Session, "request",
                        lambda *a, **k: (_ for _ in ()).throw(requests.ConnectTimeout("secret-proxy-url")))
    with pytest.raises(requests.ConnectTimeout) as exc:
        session.get("http://127.0.0.1:9/v1/chats")
    assert "secret-proxy-url" not in str(exc.value)
    err = FanvueUnreachable("POST", "/oauth2/token", None, "fanvue_unreachable")
    err.__cause__ = exc.value
    assert fanvue_backend.pre_send_refused(err) is True
    assert fanvue_backend.pre_send_refused(fanvue_backend.FanvueRateLimited("POST", "/v1/chats", None, "admission_shed")) is True
    monkeypatch.setattr(proxies, "egress", lambda *a, **k: proxies.Refuse("unreadable"))
    with pytest.raises(requests.ConnectTimeout):
        session.get("http://127.0.0.1:9/v1/chats")


def test_bind_clears_orphan_legacy_session_and_unbind_all_survives_control_outage(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import proxy_binding_control as control

    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    monkeypatch.setattr(proxies, "CELLS", False)
    proxies.REGISTRY_PATH.write_text(json.dumps({"proxies": [
        {"label": "orphan", "host": "proxy.invalid", "port": 8000, "assigned_session": "missing.json"},
    ]}))
    proxies.assign_account("orphan", "1")
    assert proxies.get_for_account("1")["assigned_session"] is None

    monkeypatch.setattr(proxies, "CELLS", True)
    monkeypatch.setattr(control, "send", lambda *a, **k: (_ for _ in ()).throw(HTTPException(503, "down")))
    proxies.unbind_all_for_account("1")
    assert proxies.get_for_account("1") is None


def _login_dies_after_bind(monkeypatch, aid, label):
    monkeypatch.setattr(proxies, "_pending_bindings", {})
    with pytest.raises(KeyboardInterrupt), monkeypatch.context() as m:
        m.setattr(proxies, "_finish_provisional_binding", lambda _: None)
        m.setattr(proxies, "_sync_bindings", lambda: None)
        with proxies.provisional_binding(aid, "fansly"):
            with proxies.check_intake_binding(aid):
                proxies.assign_account(label, aid)
            raise KeyboardInterrupt
    monkeypatch.setattr(proxies, "_pending_bindings", {})


def test_boot_frees_proxy_of_login_that_died_before_saving_a_session(proxy_registry, monkeypatch):
    proxies.upsert({"label": "one", "host": "one.invalid", "port": 8000})
    _login_dies_after_bind(monkeypatch, "9", "one")
    assert proxies.get_for_account("9")["label"] == "one"
    assert (proxy_registry.parent / "data" / "proxies.json.pending").is_file()

    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("9") is None
    assert not proxies._pending_sidecar().exists() and proxies._pending_bindings == {}
    assert proxies.recover_interrupted_bindings() == 0
    proxies.assign_account("one", "3")
    assert proxies.get_for_account("3")["label"] == "one"


def test_boot_keeps_proxy_when_the_session_was_saved(proxy_registry, monkeypatch):
    proxies.upsert({"label": "one", "host": "one.invalid", "port": 8000})
    import os
    import time

    _login_dies_after_bind(monkeypatch, "3", "one")
    session = accounts.account_dir("3") / "fansly_session.json"
    session.write_text("{}")
    os.utime(session, (time.time() + 1, time.time() + 1))
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("3")["label"] == "one"
    assert not proxies._pending_sidecar().exists()


def test_boot_puts_a_relogin_back_on_its_old_proxy(proxy_registry, monkeypatch):
    import os

    for label in ("old", "new"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    proxies.assign_account("old", "3")
    session = accounts.account_dir("3") / "fansly_session.json"
    session.write_text("{}")
    os.utime(session, (1, 1))
    _login_dies_after_bind(monkeypatch, "3", "new")
    assert proxies.get_for_account("3")["label"] == "new"
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("3")["label"] == "old"


def test_boot_rolls_back_a_relogin_whose_old_session_shares_the_bind_second(proxy_registry, monkeypatch):
    import os
    import time

    for label in ("old", "new"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    proxies.assign_account("old", "3")
    session = accounts.account_dir("3") / "fansly_session.json"
    session.write_text("{}")
    os.utime(session, (100.2, 100.2))
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: 100.8)
        _login_dies_after_bind(monkeypatch, "3", "new")
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("3")["label"] == "old"


def test_one_bad_recovery_row_does_not_block_the_others(proxy_registry, monkeypatch):
    for label in ("one", "two", "three"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    sidecar, rows = proxies._pending_sidecar(), {}
    for aid, label in (("7", "one"), ("8", "two"), ("9", "three")):
        _login_dies_after_bind(monkeypatch, aid, label)
        rows.update(json.loads(sidecar.read_text()))
    rows["9"]["platform"] = "nope"
    sidecar.write_text(json.dumps(rows))
    real = accounts.session_saved_at

    def stat_fails(aid, platform):
        if aid == "8":
            raise PermissionError
        return real(aid, platform)

    with monkeypatch.context() as m:
        m.setattr(accounts, "session_saved_at", stat_fails)
        assert proxies.recover_interrupted_bindings() == 2
    assert proxies.get_for_account("7") is None and proxies.get_for_account("9") is None
    assert proxies.get_for_account("8")["label"] == "two"
    assert set(proxies._pending_bindings) == {"8"} and set(json.loads(sidecar.read_text())) == {"8"}
    with proxies.provisional_binding("7", "fansly"):
        pass
    assert set(json.loads(sidecar.read_text())) == {"8"}
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("8") is None and not sidecar.exists()


def _relogin_dies(aid):
    with pytest.raises(KeyboardInterrupt):
        with proxies.provisional_binding(aid, "fansly"):
            with proxies.check_intake_binding(aid):
                pass
            raise KeyboardInterrupt


def _park_relogin(monkeypatch, saved_after_bind):
    import os
    import time

    for label in ("old", "new"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    accounts.upsert_account("4", platform="fansly")
    proxies.assign_account("old", "3")
    session = accounts.account_dir("3") / "fansly_session.json"
    session.write_text("{}")
    os.utime(session, (1, 1))
    _login_dies_after_bind(monkeypatch, "3", "new")
    if saved_after_bind:
        os.utime(session, (time.time() + 1, time.time() + 1))
    monkeypatch.setattr(proxies, "_sync_bindings", lambda: None)
    with monkeypatch.context() as m:
        m.setattr(accounts, "session_saved_at", lambda *_: (_ for _ in ()).throw(PermissionError()))
        assert proxies.recover_interrupted_bindings() == 0
    data = proxies._load_for_write()
    old = proxies.by_label(data, "old")
    assert proxies.available_targets(data, [old], "4") == []
    assert (proxies.proxy_identity(old), "fansly", "3") in proxies._binding_rows(data)


def test_a_login_over_a_parked_recovery_waits_until_the_recovery_resolves(proxy_registry, monkeypatch):
    _park_relogin(monkeypatch, saved_after_bind=False)
    with monkeypatch.context() as m:
        m.setattr(accounts, "session_saved_at", lambda *_: (_ for _ in ()).throw(PermissionError()))
        with pytest.raises(proxies.BindingConflict):
            with proxies.provisional_binding("3", "fansly"):
                pass
    assert proxies._pending_bindings["3"].parked
    _relogin_dies("3")
    assert proxies.get_for_account("3")["label"] == "old"
    assert proxies._pending_bindings == {} and not proxies._pending_sidecar().exists()


def test_a_failed_login_over_a_parked_saved_relogin_keeps_the_saved_proxy(proxy_registry, monkeypatch):
    _park_relogin(monkeypatch, saved_after_bind=True)
    _relogin_dies("3")
    assert proxies.get_for_account("3")["label"] == "new"
    assert proxies._pending_bindings == {} and not proxies._pending_sidecar().exists()


def test_one_stuck_rollback_row_does_not_stop_the_inventory_sync(proxy_registry, monkeypatch):
    sent = []
    monkeypatch.setattr("proxy_binding_control.send", lambda op, *_, **__: sent.append(op) or {"revision": 1})
    monkeypatch.setattr(proxies, "_pending_bindings", {
        aid: proxies._PendingBinding("fansly", rollback=True) for aid in ("1", "2")})
    real = proxies._finish_provisional_binding

    def finish(aid):
        if aid == "1":
            raise PermissionError
        real(aid)

    monkeypatch.setattr(proxies, "_finish_provisional_binding", finish)
    proxies._sync_bindings()
    assert set(proxies._pending_bindings) == {"1"} and sent == ["prepare", "commit"]


def test_corrupt_recovery_file_warns_and_boot_goes_on(proxy_registry, caplog):
    sidecar = proxies._pending_sidecar()
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text('{"9": {"platf')
    assert proxies.recover_interrupted_bindings() == 0
    assert "proxy_binding_pending_unreadable" in caplog.text


def test_a_recovery_write_that_dies_halfway_keeps_the_previous_rows(proxy_registry, monkeypatch):
    import pathlib
    import atomic_json

    for label in ("one", "two"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    _login_dies_after_bind(monkeypatch, "9", "one")

    def half(obj, fh, **_):
        text = json.dumps(obj)
        fh.write(text[: len(text) // 2])
        raise KeyboardInterrupt

    def half_text(self, text, *a, **k):
        with open(self, "w") as f:
            f.write(text[: len(text) // 2])
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(atomic_json.json, "dump", half)
        m.setattr(pathlib.Path, "write_text", half_text)
        _login_dies_after_bind(monkeypatch, "8", "two")
    monkeypatch.setattr(proxies, "_pending_bindings", {})
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("9") is None


def test_crash_before_save_of_a_superseding_assignment_still_frees_the_login_proxy(proxy_registry, monkeypatch):
    for label in ("one", "two"):
        proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8000})
    monkeypatch.setattr(proxies, "_pending_bindings", {})

    def crash(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), monkeypatch.context() as m:
        m.setattr(proxies, "_finish_provisional_binding", lambda _: None)
        m.setattr(proxies, "_sync_bindings", lambda: None)
        with proxies.provisional_binding("9", "fansly"):
            with proxies.check_intake_binding("9"):
                proxies.assign_account("one", "9")
            m.setattr(proxies, "save", crash)
            proxies.assign_account("two", "9")
    monkeypatch.setattr(proxies, "_pending_bindings", {})
    assert proxies.get_for_account("9")["label"] == "one"
    assert proxies.recover_interrupted_bindings() == 1
    assert proxies.get_for_account("9") is None


def test_registry_is_never_written_before_the_recovery_row(proxy_registry, monkeypatch):
    proxies.upsert({"label": "one", "host": "one.invalid", "port": 8000})
    seen = []
    real = proxies.save
    monkeypatch.setattr(proxies, "save", lambda data: (seen.append(proxies._pending_sidecar().exists()), real(data)))
    _login_dies_after_bind(monkeypatch, "9", "one")
    assert seen[-1] is True


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__]))
