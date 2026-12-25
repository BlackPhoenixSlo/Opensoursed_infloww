from __future__ import annotations

import asyncio
import base64
import json
import os
import select
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit

import pytest

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))

from service.tests import _harness
import requests
from curl_cffi import Curl, CurlOpt
from curl_cffi.requests import Session as CurlSession
from fastapi import FastAPI
from fastapi.testclient import TestClient

import server
import accounts
import accounts_admin_api
import cell_mode
import creator_reservations
import fansly_backend
import privacy_backend
import proxies
import proxies_admin_api
import proxy_binding_control
import remote_login
import remote_login_api
import send_tripwire

AID = "900539700124344320"
BOUND_URL = "http://fixture:password@first.invalid:8080"


@pytest.fixture(params=[fansly_backend, privacy_backend], ids=["fansly", "privacy"])
def creator(request, tmp_path, monkeypatch):
    backend = request.param
    platform = "fansly" if backend is fansly_backend else "privacy"
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setattr(accounts, "ACTIVE_FILE", tmp_path / "active.json")
    monkeypatch.setattr(proxies, "REGISTRY_PATH", tmp_path / "proxies.json")
    monkeypatch.setattr(proxies, "_last_egress", None)
    monkeypatch.setattr(proxies, "_last_good_text", None)
    monkeypatch.setattr(proxies, "_switch_listeners", [server._on_proxy_switched])
    monkeypatch.setattr(server, "_on_main_loop", Mock())
    monkeypatch.setattr(proxies, "CELLS", True)
    monkeypatch.setenv("OI_CELL_MAP", str(tmp_path / "placement.json"))
    monkeypatch.setattr(creator_reservations, "admit", Mock())
    monkeypatch.setattr("proxy_binding_control.send", Mock(return_value={"revision": 1}))
    monkeypatch.setattr(cell_mode, "is_intake", lambda: True)
    monkeypatch.setattr("db.account_purge.check_write", Mock())
    monkeypatch.setattr(accounts_admin_api, "post_bootstrap_hooks", Mock())
    monkeypatch.setattr(server, "post_bootstrap_hooks", Mock())
    monkeypatch.setattr(remote_login_api, "_require_playwright", Mock())
    monkeypatch.setenv("HTTPS_PROXY", "http://wrong.invalid:1")
    monkeypatch.setenv("NO_PROXY", "*" if backend is privacy_backend else "wrong.invalid")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    accounts.upsert_account(AID, platform=platform)

    if backend is fansly_backend:
        blob = {"accountId": AID, "token": "fixture", "device_id": "fixture-device", "user_agent": "fixture"}
    else:
        payload = base64.urlsafe_b64encode(json.dumps({"uid": AID}).encode()).decode().rstrip("=")
        blob = {"token": f"fixture.{payload}.signature"}

    requests_seen = []

    def fansly_send(adapter, request, **kwargs):
        requests_seen.append((request.url, kwargs["proxies"], None))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({
            "success": True, "response": {"account": {"id": AID, "username": "Fixture"}},
        }).encode()
        return response

    def privacy_request(session, method, url, **kwargs):
        requests_seen.append((url, session.proxies, (session.curl_options or {}).get(CurlOpt.NOPROXY)))
        return SimpleNamespace(status_code=200, json=lambda: {"id": AID, "name": "Fixture"})

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fansly_send)
    monkeypatch.setattr(Curl, "perform", Mock(side_effect=AssertionError("unexpected curl transfer")))
    monkeypatch.setattr(CurlSession, "_request_once", privacy_request)
    app = FastAPI()
    app.add_middleware(cell_mode.LegacyFront)
    app.add_exception_handler(proxies.NoProxyRefused, cell_mode.no_proxy_refused)
    app.include_router(accounts_admin_api.router)
    app.include_router(remote_login_api.router)
    app.include_router(proxies_admin_api.router)
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(backend=backend, platform=platform, blob=blob, api=client, requests=requests_seen)
    finally:
        backend.drop(AID)


def _add_proxy(label):
    proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8080,
                    "username": "fixture", "password": "password"})


def _bind(label="first"):
    _add_proxy(label)
    proxies.assign_account(label, AID)


def _store(creator):
    path = creator.backend.session_path(AID)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(creator.blob))
    return path


def _privacy_token(iat, name):
    data = {"uid": AID, "iat": iat, "exp": iat + 3600, "jti": name}
    payload = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"fixture.{payload}.signature"


def _assert_http_proxy(creator, url=BOUND_URL):
    endpoint, actual, no_proxy = creator.requests[-1]
    assert endpoint.startswith("https://")
    assert actual == {"http": url, "https": url}
    if creator.backend is privacy_backend:
        assert no_proxy == ""


def test_cell_http_ws_and_proxy_switch(creator, monkeypatch):
    _bind()
    _store(creator)
    proxies.seed_external()
    backend = creator.backend
    seen = []

    @asynccontextmanager
    async def connect(url, **kwargs):
        seen.append(kwargs["proxy"])
        raise asyncio.CancelledError
        yield

    async def socket_attempt(client):
        sock = backend.ws(client)
        if backend is privacy_backend:
            sock._connect = connect
        with pytest.raises(asyncio.CancelledError):
            await anext(sock.events())

    monkeypatch.setattr("fansly_ws.websockets.connect", connect)
    first = backend.get_client(AID)
    with monkeypatch.context() as patch:
        patch.setattr(proxies, "registry", Mock(side_effect=AssertionError("warm pool read proxies.json")))
        assert backend.get_client(AID) is first
    assert first.me()["id"] == AID
    _assert_http_proxy(creator)
    asyncio.run(socket_attempt(first))

    _bind("second")
    second_url = BOUND_URL.replace("first.invalid", "second.invalid")
    second = backend.get_client(AID)
    assert second is not first
    if backend is privacy_backend:
        assert second.session is first.session
    calls = len(creator.requests)
    with pytest.raises((fansly_backend.APIError, privacy_backend.APIError), match="[Rr]etired|SessionClosed"):
        first.me()
    assert len(creator.requests) == calls
    assert second.me()["id"] == AID
    _assert_http_proxy(creator, second_url)
    asyncio.run(socket_attempt(second))
    assert seen == [BOUND_URL, second_url]

    registry = json.loads(proxies.REGISTRY_PATH.read_text())
    registry["proxies"][-1]["host"] = "external.invalid"
    proxies.REGISTRY_PATH.write_text(json.dumps(registry))
    assert backend.get_client(AID) is second
    proxies.poll_external()
    external = backend.get_client(AID)
    assert external is not second
    assert external.me()["id"] == AID
    _assert_http_proxy(creator, BOUND_URL.replace("first.invalid", "external.invalid"))


@pytest.mark.parametrize("creator", [privacy_backend], ids=["privacy"], indirect=True)
@pytest.mark.parametrize("bound", [True, False], ids=["bound", "unbound"])
def test_privacy_cell_text_dm_uses_bound_socket_or_refuses(creator, monkeypatch, bound):
    from test_ws import FakeConnect, HANDSHAKE, PrivacyWebSocket, echo_from_wire

    conn = FakeConnect([HANDSHAKE + [lambda: echo_from_wire(conn)]])
    monkeypatch.setattr("privacy_ws.PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    _store(creator)
    if not bound:
        with pytest.raises(proxies.NoProxyRefused):
            creator.backend.get_client(AID).send_message(42, "olá")
        assert conn.urls == [] and creator.requests == []
        return

    _bind()
    client = creator.backend.get_client(AID)
    client._room_of["42"] = ("6b0de05800000000a0000001", "42")
    budget = send_tripwire.Budget("fixture", lambda: None)
    with pytest.raises(send_tripwire.UnclaimedSend):
        client.send_message(42, "olá")
    assert conn.urls == []
    token = send_tripwire.claim.set(budget)
    try:
        assert client.send_message(42, "olá")["text"] == "olá"
    finally:
        send_tripwire.claim.reset(token)
    assert budget.sent == 1
    assert [kw["proxy"] for kw in conn.kwargs] == [BOUND_URL]
    assert creator.requests == []


def _paste(creator):
    return creator.api.post(f"/admin/session/{creator.platform}", headers={"X-Account-Id": AID},
                            json={**creator.blob, "accountId": AID, "user_agent": "fixture", "make_active": False})


def _start(creator, **body):
    return creator.api.post("/admin/login/remote/start", json={
        "platform": creator.platform, "backend": "browserbase", "email": "fixture@example.test",
        "password": "fixture", "make_active": False, **body,
    })


def test_unbound_cell_refuses_before_provider_calls(creator, monkeypatch):
    monkeypatch.setattr(proxies, "CELLS", False)
    _store(creator)
    start = Mock(side_effect=AssertionError("Browserbase started"))
    monkeypatch.setattr(remote_login, "start_login", start)
    with pytest.raises(proxies.NoProxyRefused):
        creator.backend.get_client(AID)
    with pytest.raises(proxies.NoProxyRefused):
        creator.backend.prove(creator.blob)
    for response in (_paste(creator), _start(creator, expected_account_id=AID)):
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == {"error": "no_proxy_refused", "account_id": AID, "message": cell_mode.NO_PROXY_MESSAGE}
    start.assert_not_called()
    assert creator.requests == []


def test_cell_paste_proves_over_bound_proxy(creator):
    _bind()
    response = _paste(creator)
    assert response.status_code == 200, response.text
    assert response.json()["account_id"] == AID
    _assert_http_proxy(creator)
    assert json.loads(creator.backend.session_path(AID).read_text())["token"] == creator.blob["token"]


@pytest.mark.parametrize("creator", [fansly_backend], ids=["fansly"], indirect=True)
def test_fansly_proxy_credentials_are_encoded_and_transport_errors_stay_private(creator, monkeypatch, caplog):
    user, password = "test user@", "test:/?#%@password"
    entry = {"label": "first", "host": "first.invalid", "port": 8080, "username": user, "password": password}
    proxies.upsert(entry)
    proxies.assign_account("first", AID)

    response = _paste(creator)
    assert response.status_code == 200, response.text
    url = creator.requests[-1][1]["https"]
    parsed = urlsplit(url)
    assert (parsed.hostname, parsed.port, parsed.path, parsed.query, parsed.fragment) == ("first.invalid", 8080, "", "", "")
    assert (unquote(parsed.username), unquote(parsed.password)) == (user, password)

    def fail(*args, **kwargs):
        raise requests.exceptions.ProxyError(f"CONNECT failed through {url} ({user}:{password})")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fail)
    response = _paste(creator)
    assert response.status_code == 400, response.text
    assert "ProxyError" in response.json()["detail"]
    assert "ProxyError" in caplog.text
    for secret in (user, password, parsed.username, parsed.password):
        assert secret not in response.text and secret not in caplog.text


def test_legacy_front_paste_refuses_unbound_creator(creator, monkeypatch):
    monkeypatch.delenv("OI_CELL_MAP")
    monkeypatch.setattr(proxies, "CELLS", False)
    response = creator.api.post(f"/admin/session/{creator.platform}", headers={"X-Cell-Expect": "s00.1"},
                                json={**creator.blob, "accountId": AID, "user_agent": "fixture", "make_active": False})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"error": "no_proxy_refused", "account_id": AID, "message": cell_mode.NO_PROXY_MESSAGE}
    assert creator.requests == []


def test_legacy_front_does_not_reuse_warm_direct_client(creator, monkeypatch):
    monkeypatch.delenv("OI_CELL_MAP")
    monkeypatch.setattr(proxies, "CELLS", False)
    _store(creator)
    assert creator.backend.get_client(AID).proxy_url is None
    token = cell_mode._front.set(True)
    try:
        with pytest.raises(proxies.NoProxyRefused):
            creator.backend.get_client(AID)
    finally:
        cell_mode._front.reset(token)
    assert creator.requests == []


@pytest.mark.parametrize("flow", ["relink", "bound-intake", "first-intake"])
def test_cell_remote_login_proves_over_bound_proxy(creator, monkeypatch, flow):
    named = flow == "relink"
    first = flow == "first-intake"
    if first:
        accounts.delete_account(AID)
        assert not accounts.is_account(AID)
        assert proxies.get_for_account(AID) is None
        proxies.sync_pool(BOUND_URL)
        monkeypatch.setattr("proxy_health.verify_pick", Mock(return_value=True))
        monkeypatch.setattr(accounts, "_CELLS", True)

        def claim_binding(phase, current, added=frozenset(), **kwargs):
            creator_reservations.admit.assert_called_with(AID, creator.platform)
            rows = added if phase == "prepare" else current
            assert {(platform, aid) for _, platform, aid in rows} == {(creator.platform, AID)}
            assert creator.requests == []
            return {"revision": 1}

        monkeypatch.setattr("proxy_binding_control.send", Mock(side_effect=claim_binding))
    else:
        _bind()
        if not named:
            proxies.sync_pool("pool.invalid:8080")
    jobs = []
    require = Mock(wraps=proxies.require_proxy)
    monkeypatch.setattr(proxies, "require_proxy", require)

    def start(email, password, **kwargs):
        now = time.time()
        job = remote_login.RemoteLoginJob(id="fixture", email=email, created_at=now, expires_at=now + 60, **kwargs)
        jobs.append(job)
        return job

    monkeypatch.setattr(remote_login, "start_login", start)
    response = _start(creator, make_active=True, **({"expected_account_id": AID, "proxy": "none"} if named else {}))
    assert response.status_code == 200, response.text
    job, = jobs
    captured = (job, creator.blob) if creator.backend is privacy_backend else creator.blob
    monkeypatch.setattr(job.login, "capture", lambda *_: (AID, captured))
    remote_login._capture_and_persist(job, None, None)
    assert job.state == remote_login.STATE_DONE
    assert (job.proxy, job.proxy_label) == (
        (remote_login.PROXY_INFLOWWW, "") if first else (remote_login.PROXY_CUSTOM, "first")
    )
    assert accounts.get_platform(AID) == creator.platform
    assert accounts.get_stored_active_account_id() == AID
    assert proxies.proxy_url(proxies.get_for_account(AID)) == BOUND_URL
    _assert_http_proxy(creator)
    assert json.loads(creator.backend.session_path(AID).read_text())["token"] == creator.blob["token"]
    platform = creator.platform.title()
    assert [call.args[1] for call in require.call_args_list] == (
        (["remote login"] if named else []) + [f"{platform} session proof", f"{platform} session ingest"]
    )


def _intake_capture(creator, monkeypatch, *, proxy="infloww", label=""):
    monkeypatch.setattr(accounts, "_CELLS", True)
    now = time.time()
    job = remote_login.RemoteLoginJob(id="intake", email="intake@example.test", created_at=now,
                                     expires_at=now + 60, proxy=proxy, proxy_label=label,
                                     platform=creator.platform, principal=None, make_active=False,
                                     backend=remote_login.BACKEND_BROWSERBASE)
    captured = (job, creator.blob) if creator.backend is privacy_backend else creator.blob
    monkeypatch.setattr(job.login, "capture", lambda *_: (AID, captured))
    return job


def _install_intake_pool(monkeypatch):
    proxies.sync_pool(BOUND_URL)
    monkeypatch.setattr("proxy_health.verify_pick", Mock(return_value=True))


def test_intake_takes_login_guard_before_single_admission(creator, monkeypatch):
    job = _intake_capture(creator, monkeypatch)
    accounts.delete_account(AID)
    _install_intake_pool(monkeypatch)
    with remote_login.hold_proven(AID), pytest.raises(remote_login.RemoteLoginConflict):
        remote_login._capture_and_persist(job, None, None)
    creator_reservations.admit.assert_not_called()
    assert proxies.get_for_account(AID) is None

    remote_login._capture_and_persist(job, None, None)
    creator_reservations.admit.assert_called_once_with(AID, creator.platform)
    assert job.state == remote_login.STATE_DONE


@pytest.fixture
def binding_control(creator, monkeypatch, tmp_path):
    other = "1234"
    path = str(tmp_path / "control.db")
    creator_reservations.install(f"sqlite:///{path}")
    proxy_binding_control.install(path)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE left_creators (account_id TEXT, platform TEXT, link_gen INTEGER, by_user_id TEXT)")
    monkeypatch.setattr(proxy_binding_control, "read_placement", lambda: {
        "generation": 1, "intake": "intake", "cells": {"intake": {"role": "data"}, "peer": {"role": "data"}},
        "accounts": {f"{creator.platform}:{other}": "peer"},
    })
    monkeypatch.setattr(creator_reservations, "admit", lambda aid, key: creator_reservations.reserve(
        path, "intake", key, aid, "pending"))

    def send(phase, current, added=frozenset(), revision=None, **options):
        return proxy_binding_control.update(path, "intake", proxy_binding_control.Update(
            phase=phase, current=current, added=added, revision=revision, **options))

    monkeypatch.setattr(proxy_binding_control, "send", send)
    ready = proxy_binding_control.update(path, "peer", proxy_binding_control.Update(phase="prepare", current=set()))
    proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
        phase="commit", current=set(), **ready))
    return path, other


def test_intake_inventory_sync_keeps_pending_platform(creator, monkeypatch, binding_control):
    from fastapi import HTTPException

    path, other = binding_control
    job = _intake_capture(creator, monkeypatch)
    accounts.delete_account(AID)
    _install_intake_pool(monkeypatch)
    identify = creator.backend.identify

    def sync_during_proof(blob):
        assert accounts.load_meta(AID) is None
        with ThreadPoolExecutor(1) as executor:
            executor.submit(proxies._sync_bindings).result()
        identity = proxies.proxy_identity(proxies.get_for_account(AID))
        with pytest.raises(HTTPException, match="proxy_binding_conflict"):
            proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
                phase="prepare", current=set(), added={(identity, creator.platform, other)}))
        return identify(blob)

    monkeypatch.setattr(creator.backend, "identify", sync_during_proof)
    remote_login._capture_and_persist(job, None, None)
    assert job.state == remote_login.STATE_DONE
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT platform, account_id, cell FROM proxy_binding_inventory").fetchall() == [
            (creator.platform, AID, "intake"),
        ]
    _assert_http_proxy(creator)


@pytest.mark.parametrize("mode", ["custom", "pool"])
@pytest.mark.parametrize("occupied", [False, True])
def test_intake_checks_retained_unclassified_binding(creator, monkeypatch, binding_control, mode, occupied):
    path, other = binding_control
    with monkeypatch.context() as setup:
        setup.setattr(proxies, "CELLS", False)
        if mode == "custom":
            _bind()
        else:
            _install_intake_pool(monkeypatch)
            label = proxies.load()["proxies"][0]["label"]
            proxies.assign_account(label, AID)
    accounts.delete_account(AID)
    proxies._sync_bindings()
    identity = proxies.proxy_identity(proxies.get_for_account(AID))
    peer_rows = {(identity, creator.platform, other)} if occupied else set()
    ready = proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
        phase="prepare", current=set(), added=peer_rows))
    proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
        phase="commit", current=peer_rows, **ready))

    bind = remote_login.bind_proxy

    def sync_before_binding(job, aid):
        proxies._sync_bindings()
        return bind(job, aid)

    monkeypatch.setattr(remote_login, "bind_proxy", sync_before_binding)
    job = _intake_capture(creator, monkeypatch)
    job.proxy_defaulted = True
    if occupied:
        with pytest.raises(RuntimeError, match="proxy binding failed"):
            remote_login._capture_and_persist(job, None, None)
        assert accounts.load_meta(AID) is None
        assert not creator.backend.session_path(AID).exists()
        assert creator.requests == []
    else:
        remote_login._capture_and_persist(job, None, None)
        assert job.state == remote_login.STATE_DONE
        _assert_http_proxy(creator)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT account_id, cell FROM proxy_binding_inventory WHERE platform = ?",
                          (creator.platform,)).fetchall() == ([(other, "peer")] if occupied else [(AID, "intake")])


@pytest.mark.parametrize("classification", ["metadata", "placement"])
def test_intake_checks_retained_classified_binding(creator, monkeypatch, binding_control, classification):
    path, other = binding_control
    proxies._sync_bindings()
    with monkeypatch.context() as setup:
        setup.setattr(proxies, "CELLS", False)
        _bind()
    if classification == "placement":
        accounts.delete_account(AID)
        monkeypatch.setenv("OI_ACCOUNTS", f"{creator.platform}:{AID}")
    identity = proxies.proxy_identity(proxies.get_for_account(AID))
    peer_rows = {(identity, creator.platform, other)}
    ready = proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
        phase="prepare", current=set(), added=peer_rows))
    proxy_binding_control.update(path, "peer", proxy_binding_control.Update(
        phase="commit", current=peer_rows, **ready))
    job = _intake_capture(creator, monkeypatch)
    job.proxy_defaulted = True

    with pytest.raises(RuntimeError, match="proxy binding failed"):
        remote_login._capture_and_persist(job, None, None)

    assert not creator.backend.session_path(AID).exists()
    assert creator.requests == []
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT account_id, cell FROM proxy_binding_inventory").fetchall() == [(other, "peer")]


def test_intake_saves_retained_binding(creator, monkeypatch):
    _bind()
    job = _intake_capture(creator, monkeypatch)
    job.proxy_defaulted = True
    save = Mock(wraps=proxies.save)
    monkeypatch.setattr(proxies, "save", save)

    remote_login._capture_and_persist(job, None, None)

    save.assert_called_once()
    assert job.state == remote_login.STATE_DONE


def test_intake_refuses_reassigned_binding_after_successful_proof(creator, monkeypatch):
    _add_proxy("first")
    _add_proxy("second")
    job = _intake_capture(creator, monkeypatch, proxy="custom", label="first")
    claim = job.login.claim

    def claim_then_reassign(captured):
        claimed = claim(captured)
        proxies.assign_account("second", AID)
        proxies.assign_account("first", AID)
        return claimed

    monkeypatch.setattr(job.login, "claim", claim_then_reassign)

    with pytest.raises(proxies.BindingConflict, match="proxy binding changed"):
        remote_login._capture_and_persist(job, None, None)

    assert job.state != remote_login.STATE_DONE
    assert not creator.backend.session_path(AID).exists()
    assert proxies.get_for_account(AID)["label"] == "first"


def test_intake_fences_concurrent_unbind_until_session_is_written(creator, monkeypatch):
    _add_proxy("first")
    monkeypatch.setattr(proxies, "_switch_listeners", [])
    job = _intake_capture(creator, monkeypatch, proxy="custom", label="first")
    write = creator.backend.write_atomic

    def try_unbind():
        if proxies._lock.acquire(blocking=False):
            proxies._lock.release()
            proxies.unbind_account("first", AID)

    def write_during_unbind(path, session):
        with ThreadPoolExecutor(1) as executor:
            executor.submit(try_unbind).result()
        write(path, session)

    monkeypatch.setattr(creator.backend, "write_atomic", write_during_unbind)
    remote_login._capture_and_persist(job, None, None)

    assert job.state == remote_login.STATE_DONE
    assert proxies.get_for_account(AID) is not None
    assert json.loads(creator.backend.session_path(AID).read_text())["token"] == creator.blob["token"]


@pytest.mark.parametrize("existing", [False, True], ids=["first", "existing"])
@pytest.mark.parametrize("failure", ["metadata", "session", "active"])
def test_intake_save_failure_keeps_session_and_proxy_aligned(creator, monkeypatch, existing, failure):
    path = creator.backend.session_path(AID)
    if existing:
        creator.blob["token"] = (_privacy_token(int(time.time()), "old")
                                 if creator.backend is privacy_backend else "old")
        _store(creator)
        _bind()
        creator.blob["token"] = (_privacy_token(int(time.time()), "new")
                                 if creator.backend is privacy_backend else "new")
    else:
        accounts.delete_account(AID)
    old_session = path.read_bytes() if existing else None
    old_meta = accounts.load_meta(AID)
    _add_proxy("second")
    job = _intake_capture(creator, monkeypatch, proxy="custom", label="second")
    job.make_active = True
    errors = {
        "metadata": (accounts, "upsert_account"),
        "session": (creator.backend, "write_atomic"),
        "active": (accounts, "set_active_account_id"),
    }
    monkeypatch.setattr(*errors[failure], Mock(side_effect=OSError("fixture save failure")))

    with pytest.raises(OSError, match="fixture save failure"):
        remote_login._capture_and_persist(job, None, None)

    bound = proxies.get_for_account(AID)
    if failure == "active":
        assert json.loads(path.read_text())["token"] == creator.blob["token"]
        assert accounts.load_meta(AID)["name"] == "Fixture"
        assert bound is not None and bound["label"] == "second"
    else:
        assert (path.read_bytes() if path.exists() else None) == old_session
        assert accounts.load_meta(AID) == old_meta
        assert (bound["label"] if bound else None) == ("first" if existing else None)


@pytest.mark.parametrize("failure", ["_load_for_write", "save"], ids=["read", "write"])
def test_intake_inventory_sync_retries_failed_rollback(creator, monkeypatch, failure):
    job = _intake_capture(creator, monkeypatch)
    accounts.delete_account(AID)
    _install_intake_pool(monkeypatch)
    identify = creator.backend.identify

    def fail_proof(blob):
        _, session = identify(blob)
        monkeypatch.setattr(proxies, failure, Mock(side_effect=OSError("fixture registry failure")))
        return {"id": "1234"}, session

    with monkeypatch.context() as monkeypatch:
        monkeypatch.setattr(creator.backend, "identify", fail_proof)
        with pytest.raises(creator.backend.SessionRefused):
            remote_login._capture_and_persist(job, None, None)
    assert proxies.get_for_account(AID) is not None
    proxies._sync_bindings()
    assert proxies.get_for_account(AID) is None
    assert not creator.backend.session_path(AID).exists()


def test_intake_rollback_preserves_concurrent_registry_move(creator, monkeypatch):
    _bind()
    _add_proxy("second")
    proxies.sync_pool("http://fixture:password@source.invalid:8080,http://fixture:password@spare.invalid:8080")
    source = next(p for p in proxies.pool_entries() if p["host"] == "source.invalid")
    proxies.assign_account(source["label"], "1234")
    job = _intake_capture(creator, monkeypatch, proxy="custom", label="second")
    identify = creator.backend.identify
    save = proxies.save
    root = Path(proxies.__file__).resolve().parents[1]
    script = """
import sys
from pathlib import Path

import accounts
import proxies
import relay_assign

proxies.REGISTRY_PATH = Path(sys.argv.pop(1))
proxies.CELLS = False
accounts.ACCOUNTS_DIR = proxies.REGISTRY_PATH.parent / "accounts"

def verify(*args, **kwargs):
    print("probed", flush=True)
    return {"ok": True}

relay_assign.probe_of = verify
sys.stdin.readline()
relay_assign.main()
"""
    command = [sys.executable, "-c", script, str(proxies.REGISTRY_PATH),
               json.dumps(["1234", "source.invalid:8080", [], True])]
    env = {**os.environ, "PYTHONPATH": f"{root / 'service'}{os.pathsep}{root / 'scripts/proxy-health'}"}

    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as mover:
        def save_during_move(data):
            mover.stdin.write("\n")
            mover.stdin.flush()
            assert select.select([mover.stdout], [], [], 10)[0], "mover did not probe the destination"
            assert mover.stdout.readline().strip() == "probed"
            try:
                mover.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            save(data)

        def fail_proof(blob):
            _, session = identify(blob)
            monkeypatch.setattr(proxies, "save", save_during_move)
            return {"id": "4567"}, session

        monkeypatch.setattr(creator.backend, "identify", fail_proof)
        try:
            with pytest.raises(creator.backend.SessionRefused):
                remote_login._capture_and_persist(job, None, None)
            assert mover.wait(timeout=10) == 0
            output = mover.stdout.read()
        finally:
            if mover.poll() is None:
                mover.kill()

    assert json.loads(output) == {"picked": "spare.invalid:8080", "live": True}
    assert proxies.get_for_account(AID)["label"] == "first"
    assert proxies.get_for_account("1234")["host"] == "spare.invalid"


def test_intake_rolls_back_before_sync_and_claim_release(creator, monkeypatch):
    _bind()
    _add_proxy("second")
    job = _intake_capture(creator, monkeypatch, proxy="custom", label="second")
    identify = creator.backend.identify
    observed = []
    released = []

    def release(platform, aid):
        released.append((platform, aid, proxies.get_for_account(aid)["label"]))

    def offline(phase, current, added=frozenset(), **options):
        observed.append((phase, added, proxies.get_for_account(AID)["label"]))
        raise OSError("fixture Control failure")

    def fail_proof(blob):
        _, session = identify(blob)
        monkeypatch.setattr(proxy_binding_control, "send", offline)
        return {"id": "1234"}, session

    monkeypatch.setattr(creator.backend, "identify", fail_proof)
    monkeypatch.setattr(creator_reservations, "release_on_control", release)
    with pytest.raises(creator.backend.SessionRefused):
        remote_login._capture_and_persist(job, None, None)
    assert proxies.get_for_account(AID)["label"] == "first"
    assert observed == [("prepare", frozenset(), "first")]
    assert released == [(creator.platform, AID, "first")]


@pytest.mark.parametrize("outcome", ["proof", "cancel", "replaced", "reassigned"])
def test_intake_failed_binding_rolls_back_only_while_owned(creator, monkeypatch, outcome):
    if outcome == "proof":
        _install_intake_pool(monkeypatch)
        job = _intake_capture(creator, monkeypatch)
        accounts.delete_account(AID)
    else:
        _bind()
        _add_proxy("second")
        _add_proxy("third")
        job = _intake_capture(creator, monkeypatch, proxy="custom", label="second")
    identify = creator.backend.identify

    def interrupt_proof(blob):
        assert proxies.proxy_url(proxies.get_for_account(AID)) == (
            BOUND_URL if outcome == "proof" else BOUND_URL.replace("first.invalid", "second.invalid"))
        me, session = identify(blob)
        if outcome == "cancel":
            accounts.upsert_account("1234", platform=creator.platform)
            with pytest.raises(proxies.BindingConflict, match="proxy_binding_conflict"):
                proxies.assign_account("first", "1234")
            remote_login.cancel(job)
            return me, session
        if outcome == "replaced":
            proxies.assign_account("third", AID)
        if outcome == "reassigned":
            proxies.assign_account("third", AID)
            proxies.assign_account("second", AID)
        return {"id": "1234"}, session

    monkeypatch.setattr(creator.backend, "identify", interrupt_proof)
    error = remote_login._Cancelled if outcome == "cancel" else creator.backend.SessionRefused
    with pytest.raises(error):
        remote_login._capture_and_persist(job, None, None)
    bound = proxies.get_for_account(AID)
    assert (bound["label"] if bound else None) == {
        "proof": None, "cancel": "first", "replaced": "third", "reassigned": "second",
    }[outcome]
    assert not creator.backend.session_path(AID).exists()


def test_intake_without_pool_refuses_before_browserbase_start(creator, monkeypatch):
    accounts.delete_account(AID)
    start = Mock(side_effect=RuntimeError("Browserbase started"))
    monkeypatch.setattr(remote_login, "start_login", start)
    response = _start(creator)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "proxy_binding_required"
    start.assert_not_called()


@pytest.mark.parametrize("creator", [privacy_backend], ids=["privacy"], indirect=True)
def test_privacy_owned_refresh_updates_token_without_session_reread(creator, monkeypatch):
    from privacy_client import REFRESH_PATH

    _bind()
    now = int(time.time())
    original = _privacy_token(now - 2000, "original")
    fresh = _privacy_token(now, "refreshed")
    creator.blob["token"] = original
    path = _store(creator)
    client = creator.backend.get_client(AID)
    client._now = lambda: now
    read = Mock(wraps=privacy_backend.PrivacySession.load)
    monkeypatch.setattr(privacy_backend.PrivacySession, "load", read)

    def refresh(session, method, url, **kwargs):
        assert url.endswith(REFRESH_PATH)
        assert kwargs["headers"]["Authorization"] == f"Bearer {original}"
        return SimpleNamespace(status_code=200, json=lambda: {"token": fresh})

    monkeypatch.setattr(CurlSession, "_request_once", refresh)
    client.refresh_if_due()

    read.assert_not_called()
    assert client.session.token == fresh
    assert json.loads(path.read_text())["token"] == fresh


@pytest.mark.parametrize("creator", [privacy_backend], ids=["privacy"], indirect=True)
@pytest.mark.parametrize("repaste", [False, True], ids=["swap", "repaste"])
def test_privacy_refresh_finishes_after_proxy_assignment_route(creator, monkeypatch, repaste):
    from privacy_client import REFRESH_PATH

    _bind()
    _add_proxy("second")
    proxies.seed_external()
    monkeypatch.setenv("ALLOW_ANONYMOUS_ADMIN", "1")
    monkeypatch.setattr(server, "_kick_db_sync", Mock())
    invalidate = Mock(wraps=server._invalidate_client)
    monkeypatch.setattr(server, "_invalidate_client", invalidate)
    now = int(time.time())
    original = _privacy_token(now - 2000, "original")
    fresh = _privacy_token(now, "fresh")
    pasted = _privacy_token(now, "pasted")
    creator.blob["token"] = original
    path = _store(creator)
    old = creator.backend.get_client(AID)
    old._now = lambda: now
    replacement = []
    request = CurlSession._request_once

    def swap_during_refresh(session, method, url, **kwargs):
        if not url.endswith(REFRESH_PATH):
            return request(session, method, url, **kwargs)
        assert session is old.http
        assert kwargs["headers"]["Authorization"] == f"Bearer {original}"
        response = creator.api.post("/admin/proxies/assign", json={"label": "second", "account_id": AID})
        assert response.status_code == 200, response.text
        assert [call.args for call in invalidate.call_args_list] == [(AID,), (None,)]
        if repaste:
            creator.blob["token"] = pasted
            response = _paste(creator)
            assert response.status_code == 200, response.text
        replacement.append(creator.backend.get_client(AID))
        return SimpleNamespace(status_code=200, json=lambda: {"token": fresh})

    monkeypatch.setattr(CurlSession, "_request_once", swap_during_refresh)
    old.refresh_if_due()
    new, = replacement
    expected = pasted if repaste else fresh
    assert old.session.token == fresh
    assert new is not old and new.proxy_url == BOUND_URL.replace("first.invalid", "second.invalid")
    assert new.session.token == expected
    assert json.loads(path.read_text())["token"] == expected


@pytest.mark.parametrize("bound", [True, False], ids=["bound", "direct"])
def test_outside_cells_uses_optional_proxy(creator, monkeypatch, bound):
    monkeypatch.delenv("OI_CELL_MAP")
    monkeypatch.setattr(proxies, "CELLS", False)
    monkeypatch.setenv("NO_PROXY", "*")
    if bound:
        _bind()
    _store(creator)
    client = creator.backend.get_client(AID)
    assert client.proxy_url == (BOUND_URL if bound else None)
    assert client.me()["id"] == AID
    if bound:
        _assert_http_proxy(creator)
    else:
        assert creator.requests[-1][1] == {}


def test_repaste_after_a_first_login_died_before_its_session_still_takes_intake(creator, monkeypatch, binding_control):
    _install_intake_pool(monkeypatch)
    assert accounts.is_account(AID) and proxies.get_for_account(AID) is None
    response = _paste(creator)
    assert response.status_code == 200, response.text
    assert proxies.get_for_account(AID) is not None
    assert creator.backend.session_path(AID).exists()


def test_of_repaste_after_a_first_login_died_before_its_session_still_takes_intake(creator, monkeypatch):
    import session_bootstrap

    of_aid = "4242"
    accounts.account_dir(of_aid).mkdir(parents=True)
    _install_intake_pool(monkeypatch)
    accounts_admin_api.post_bootstrap_hooks.return_value = SimpleNamespace(user_id=of_aid, x_of_rev="rev1")
    monkeypatch.setattr(session_bootstrap, "from_request", lambda *_, **__: (
        proxies.require_proxy(of_aid, "fixture"), accounts.account_dir(of_aid) / "session_1.json")[1])
    curl = (f"curl 'https://onlyfans.com/api2/v2/users/me' -H 'user-id: {of_aid}' -H 'x-bc: bc1' "
            f"-H 'x-of-rev: rev1' -H 'sign: 1:abc:ff:2' -H 'time: 1700000000000' -H 'user-agent: UA/1' "
            f"-b 'sess=s1; auth_id={of_aid}'")
    response = creator.api.post("/admin/session/bootstrap", json={"mode": "paste-curl", "curl": curl,
                                                                   "make_active": False})
    assert response.status_code == 200, response.text
    creator_reservations.admit.assert_called_once_with(of_aid, "onlyfans")
    assert proxies.get_for_account(of_aid) is not None


def test_paste_of_another_platforms_creator_id_never_takes_intake(creator, monkeypatch):
    _install_intake_pool(monkeypatch)
    accounts.upsert_account(AID, platform="onlyfans")
    assert _paste(creator).status_code != 200
    creator_reservations.admit.assert_not_called()
    assert proxies.get_for_account(AID) is None


@pytest.mark.parametrize("proof_ok", [True, False], ids=["ok", "bad-proof"])
def test_fresh_intake_paste_provisions_binding_and_rolls_back_on_bad_proof(creator, monkeypatch, binding_control, proof_ok):
    path, _ = binding_control
    accounts.delete_account(AID)
    _install_intake_pool(monkeypatch)
    released = []
    monkeypatch.setattr(creator_reservations, "release_on_control", lambda p, a: released.append((p, a)))
    if not proof_ok:
        monkeypatch.setattr(creator.backend, "identify", lambda _: ({"id": "9999"}, creator.blob))
    response = _paste(creator)
    if proof_ok:
        assert response.status_code == 200, response.text
        assert proxies.get_for_account(AID) is not None
        assert creator.backend.session_path(AID).exists()
        assert released == []
    else:
        assert response.status_code == 400, response.text
        assert proxies.get_for_account(AID) is None
        assert not creator.backend.session_path(AID).exists()
        assert released == [(creator.platform, AID)]
