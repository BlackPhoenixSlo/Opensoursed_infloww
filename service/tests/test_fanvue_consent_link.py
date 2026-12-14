#!/usr/bin/env python3
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import os
import sqlite3
import stat
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_consent_link_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")
os.environ["FANVUE_REDIRECT_URIS"] = "https://relay.example.invalid/admin/fanvue/oauth/callback, https://x.invalid/cb"
os.environ.pop("APP_PUBLIC_URL", None)
os.environ.pop("OI_CELL_MAP", None)

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

from db import import_legacy  # noqa: E402

import_legacy.SESSIONS_DIR = account_registry.SESSIONS_DIR
import_legacy.ACCOUNTS_DIR = account_registry.ACCOUNTS_DIR
import_legacy.ACTIVE_FILE = account_registry.ACTIVE_FILE
import_legacy.PROXIES_FILE = Path(_TMP.name) / "proxies.json"

import fanvue_backend  # noqa: E402
import fanvue_link_api  # noqa: E402
import secrets_store  # noqa: E402
from db.engine import get_session  # noqa: E402
from datetime import datetime  # noqa: E402

import server  # noqa: E402
from db.models import Chatter, ChatterUser, User  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue  # noqa: E402
import fanvue_grant  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A, B = sorted(FAKE.creators)
C, D, E = (f"00000000-0000-4000-8000-0000000000{x}" for x in ("cc", "dd", "ee"))
FAKE.add_creator(C, "cleo_c", "Cleo C", "cleo@example.invalid")
FAKE.add_creator(D, "dara_d", "Dara D", "dara@example.invalid")
FAKE.add_creator(E, "edie_e", "Edie E", "edie@example.invalid")
fanvue_backend.transport = FAKE.transport()

PINNED_SCOPES = ["openid", "offline_access", "offline", "read:self", "read:chat", "write:chat", "read:fan",
                 "read:insights", "read:media", "write:media", "read:post", "write:post", "read:creator",
                 "write:creator", "read:tracking_links", "write:tracking_links", "read:experience",
                 "write:experience"]
HOST = {"x-forwarded-host": "relay.example.invalid", "x-forwarded-proto": "https"}
REDIRECT = "https://relay.example.invalid/admin/fanvue/oauth/callback"


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


CLOCK = _Clock()
fanvue_link_api.clock = CLOCK


def _keys(cid: str | None = FAKE.client_id, secret: str | None = FAKE.client_secret) -> None:
    secrets_store.set_many({"FANVUE_CLIENT_ID": cid or "", "FANVUE_CLIENT_SECRET": secret or ""})


_keys()


async def _seed() -> None:
    owner = uuid.uuid4().hex
    chatters = {"fv_chatter_1": uuid.uuid4().hex}
    now = datetime.utcnow()
    async with get_session() as s:
        s.add_all([User(id=owner, username="fv_link_a", password="pw"),
                   User(id=uuid.uuid4().hex, username="fv_link_b", password="pw"),
                   *(Chatter(id=i, username=n, password="pw", display_name=n, color="#bbbbbb", created_at=now,
                             last_seen_at=now) for n, i in chatters.items())])
    async with get_session() as s:
        s.add_all([ChatterUser(chatter_id=i, user_id=owner, created_at=now) for i in chatters.values()])

asyncio.run(_seed())


def _login(name: str, path: str = "/auth/login"):
    http = _harness.make_client().__enter__()
    r = http.post(path, json={"username": name, "password": "pw"})
    assert r.status_code == 200, (path, name, r.status_code, r.text)
    return http


HTTP_A, HTTP_B = _login("fv_link_a"), _login("fv_link_b")
CHATTER_1 = _login("fv_chatter_1", "/chatter/login")
NO_SESSION = _harness.make_client().__enter__()


def _start(http=HTTP_A, headers: dict | None = None, **body):
    return http.post("/admin/fanvue/link/start", headers=HOST if headers is None else headers, json=body or None)


def _begin(http=HTTP_A) -> tuple[str, dict[str, str]]:
    r = _start(http)
    assert r.status_code == 200, r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.json()["authorize_url"]).query).items()}
    return r.json()["link_id"], q


def _callback(http=HTTP_A, **params):
    r = http.get("/admin/fanvue/oauth/callback", params=params, follow_redirects=False)
    assert r.status_code == 303, (r.status_code, r.text)
    assert r.headers.get("referrer-policy") == "no-referrer", r.headers
    return r


def _poll(link_id: str, http=HTTP_A):
    return http.get(f"/admin/fanvue/link/{link_id}")


def _consent(q: dict[str, str], creator: str, *, challenge: str | None = None, redirect: str | None = None,
             **granted) -> str:
    return FAKE.consent(creator, challenge or q["code_challenge"], redirect or q["redirect_uri"], granted or None)


def _refused(creator: str, expect: str, **consent_kw) -> None:
    link_id, q = _begin()
    _callback(state=q["state"], code=_consent(q, creator, **consent_kw))
    got = _poll(link_id).json()
    assert got == {"state": "error", "error": expect}, got
    _nothing_saved(creator)


def _nothing_saved(creator: str) -> None:
    assert account_registry.load_meta(creator) is None, account_registry.load_meta(creator)
    assert not fanvue_backend.session_path(creator).exists()


def case_link_happy_path_saves_0600_and_owner_reads_me() -> None:
    link_id, q = _begin()
    assert _poll(link_id).json() == {"state": "pending"}
    r = _callback(state=q["state"], code=_consent(q, A))
    assert r.headers["location"] == f"/creators?fanvue_link={link_id}", r.headers["location"]
    assert _poll(link_id).json() == {"state": "linked", "account_id": A}
    meta = account_registry.account_dir(A) / "meta.json"
    grant = fanvue_backend.session_path(A)
    for p in (meta, grant):
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, (p, oct(p.stat().st_mode))
    assert json.loads(meta.read_text())["platform"] == "fanvue"
    saved = GrantStore(grant).load()
    assert saved.generation == 1 and saved.tokens.refresh_token
    me = HTTP_A.get("/api/of/v2/users/me", headers={"X-Account-Id": A})
    assert me.status_code == 200, me.text
    assert FAKE.creators[A].handle in me.text, me.text


def case_stored_grant_and_meta_hold_no_email() -> None:
    email = FAKE.creators[A].email
    meta = (account_registry.account_dir(A) / "meta.json").read_text()
    saved = GrantStore(fanvue_backend.session_path(A)).load()
    assert email not in meta and "@" not in meta, meta
    plain = json.dumps(dataclasses.asdict(saved)) + fanvue_backend.session_path(A).read_text()
    assert email not in plain and "email" not in plain, plain


def case_scope_request_equals_pinned_list() -> None:
    _, q = _begin()
    assert q["scope"].split() == PINNED_SCOPES, q["scope"]
    assert q["client_id"] == FAKE.client_id and q["redirect_uri"] == REDIRECT
    assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
    assert len(q["state"]) >= 43


def case_link_id_is_not_uuid_shaped() -> None:
    link_id, _ = _begin()
    assert not account_registry.UUID_SHAPE.fullmatch(link_id), link_id


def case_wrong_pkce_verifier_refused() -> None:
    other = base64.urlsafe_b64encode(hashlib.sha256(b"not-the-relay-verifier").digest()).decode().rstrip("=")
    _refused(B, "token_exchange:invalid_grant", challenge=other)


def case_expired_state_refused() -> None:
    link_id, q = _begin()
    CLOCK.now += 601
    try:
        r = _callback(state=q["state"], code=_consent(q, B))
    finally:
        CLOCK.now += 1
    assert r.headers["location"] == "/creators?fanvue_link_error=expired", r.headers["location"]
    assert _poll(link_id).json() == {"state": "error", "error": "expired"}
    _nothing_saved(B)


def case_error_param_pops_state_and_replay_refused() -> None:
    link_id, q = _begin()
    _callback(state=q["state"], error="access_denied")
    assert _poll(link_id).json() == {"state": "error", "error": "consent:access_denied"}
    r = _callback(state=q["state"], code=_consent(q, B))
    assert r.headers["location"] == "/creators?fanvue_link_error=expired", r.headers["location"]
    assert _poll(link_id).json() == {"state": "error", "error": "consent:access_denied"}
    _nothing_saved(B)


def case_replayed_state_after_link_refused() -> None:
    _, q = _begin()
    code = _consent(q, B, scope="openid")
    _callback(state=q["state"], code=code)
    r = _callback(state=q["state"], code=_consent(q, B))
    assert r.headers["location"] == "/creators?fanvue_link_error=expired", r.headers["location"]
    _nothing_saved(B)


def case_poll_other_principal_refused() -> None:
    link_id, _ = _begin()
    assert _poll(link_id, HTTP_B).status_code == 403
    assert _poll("no-such-link", HTTP_A).status_code == 404


def case_callback_under_other_principal_refused() -> None:
    link_id, q = _begin()
    r = _callback(HTTP_B, state=q["state"], code=_consent(q, B))
    assert r.headers["location"] == "/creators?fanvue_link_error=principal_mismatch", r.headers["location"]
    assert _poll(link_id).json() == {"state": "error", "error": "principal_mismatch"}
    _nothing_saved(B)


def case_unlisted_host_refused() -> None:
    r = _start(headers={"x-forwarded-host": "evil.example.invalid", "x-forwarded-proto": "https"})
    assert r.status_code == 400 and r.json()["detail"]["error"] == "redirect_not_allowed", r.text


def case_unset_keys_answer_not_configured() -> None:
    for cid, secret in ((None, FAKE.client_secret), (FAKE.client_id, None)):
        _keys(cid, secret)
        try:
            r = _start()
        finally:
            _keys()
        assert r.status_code == 503, r.text
        d = r.json()["detail"]
        assert d["error"] == "fanvue_app_not_configured" and d["state"] == "not_configured", d


def case_no_host_answers_503() -> None:
    r = _start(headers={"x-forwarded-host": "bad host!", "x-forwarded-proto": "https"})
    assert r.status_code == 503 and r.json()["detail"]["error"] == "no_public_host", r.text


def case_dropped_scopes_refused() -> None:
    _refused(B, "missing_scope", scope="openid offline_access read:self read:chat")


def case_missing_refresh_token_refused() -> None:
    _refused(B, "no_refresh_token", refresh_token=None)


class _NoBasic:
    def __init__(self, inner) -> None:
        self._inner = inner

    def request(self, method, url, *, headers=None, **kw):
        return self._inner.request(method, url, headers={k: v for k, v in (headers or {}).items()
                                                         if k.lower() != "authorization"}, **kw)


def case_token_exchange_without_client_secret_basic_refused() -> None:
    fanvue_backend.transport = _NoBasic(FAKE.transport())
    try:
        _refused(B, "token_exchange:invalid_client")
    finally:
        fanvue_backend.transport = FAKE.transport()


def case_token_exchange_wrong_client_secret_refused() -> None:
    _keys(FAKE.client_id, "wrong-secret")
    try:
        _refused(B, "token_exchange:invalid_client")
    finally:
        _keys()


def case_token_exchange_redirect_uri_mismatch_refused() -> None:
    _refused(B, "token_exchange:invalid_grant", redirect="https://x.invalid/cb")


def case_grant_write_next_counts_generations_and_refuses_corrupt() -> None:
    path = Path(_TMP.name) / "unit" / "grant.json"
    tokens = {"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "scope": "read:self"}
    assert GrantStore(path).write_next(tokens, "c").generation == 1
    assert GrantStore(path).write_next(tokens, "c").generation == 2
    for junk in (b"{not json", b'{"generation": "x"}', b"[]"):
        path.write_bytes(junk)
        try:
            GrantStore(path).write_next(tokens, "c")
        except fanvue_grant.GrantCorrupt:
            pass
        else:
            raise AssertionError(f"wrote over a corrupt grant {junk!r}")
        assert path.read_bytes() == junk


def case_corrupt_grant_on_relink_saves_nothing() -> None:
    grant = fanvue_backend.session_path(A)
    before = grant.read_bytes()
    grant.write_bytes(b"{corrupt")
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, A))
        assert _poll(link_id).json() == {"state": "error", "error": "save_failed"}
        assert grant.read_bytes() == b"{corrupt"
    finally:
        grant.write_bytes(before)


def case_save_waits_on_the_grant_path_lock() -> None:
    tokens = {"access_token": "at", "refresh_token": "rt-lock", "expires_in": 3600, "scope": "read:self"}
    me = {"uuid": A, "handle": FAKE.creators[A].handle}
    done = threading.Event()
    lock = fanvue_grant.path_lock(fanvue_backend.session_path(A))
    with lock:
        t = threading.Thread(target=lambda: (fanvue_backend.save(tokens, me, client_id="c"), done.set()))
        t.start()
        assert not done.wait(0.5), "save ran while the grant path lock was held"
    t.join(10)
    assert done.is_set() and GrantStore(fanvue_backend.session_path(A)).load().tokens.refresh_token == "rt-lock"


def case_hook_failure_after_save_still_reports_linked() -> None:
    def boom(_aid: str) -> None:
        raise RuntimeError("pump would not start")

    real, fanvue_link_api.post_bootstrap_hooks = fanvue_link_api.post_bootstrap_hooks, boom
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, B))
    finally:
        fanvue_link_api.post_bootstrap_hooks = real
    got = _poll(link_id).json()
    assert got == {"state": "linked", "account_id": B, "warning": "post_link_hooks_failed"}, got
    assert GrantStore(fanvue_backend.session_path(B)).load().tokens.refresh_token


def case_chatters_are_refused() -> None:
    r = _start(CHATTER_1)
    assert r.status_code == 403, f"{r.status_code} {r.text}"
    link_id, q = _begin()
    assert _poll(link_id, CHATTER_1).status_code == 403
    r = CHATTER_1.get("/admin/fanvue/oauth/callback", params={"state": q["state"], "code": _consent(q, C)},
                      follow_redirects=False)
    assert r.status_code == 403, f"{r.status_code} {r.text}"
    assert _poll(link_id).json() == {"state": "pending"}
    _nothing_saved(C)


def case_expired_session_callback_records_session_expired() -> None:
    link_id, q = _begin()
    r = _callback(NO_SESSION, state=q["state"], code=_consent(q, C))
    assert r.headers["location"] == "/creators?fanvue_link_error=session_expired", r.headers["location"]
    assert _poll(link_id).json() == {"state": "error", "error": "session_expired"}
    r = _callback(state=q["state"], code=_consent(q, C))
    assert r.headers["location"] == "/creators?fanvue_link_error=expired", r.headers["location"]
    _nothing_saved(C)
    assert NO_SESSION.get("/admin/fanvue/link/" + link_id).status_code == 401


def _failing_write(*_a, **_k):
    raise OSError("disk full")


def case_first_link_grant_failure_removes_new_meta() -> None:
    real = fanvue_backend.GrantStore.write_next
    fanvue_backend.GrantStore.write_next = _failing_write
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, C))
    finally:
        fanvue_backend.GrantStore.write_next = real
    assert _poll(link_id).json() == {"state": "error", "error": "save_failed"}
    _nothing_saved(C)
    assert not account_registry.account_dir(C).exists()


def case_relink_grant_failure_keeps_meta_and_old_grant() -> None:
    meta, grant = account_registry.account_dir(A) / "meta.json", fanvue_backend.session_path(A)
    before = meta.read_bytes(), grant.read_bytes()
    real = fanvue_backend.GrantStore.write_next
    fanvue_backend.GrantStore.write_next = _failing_write
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, A))
    finally:
        fanvue_backend.GrantStore.write_next = real
    assert _poll(link_id).json() == {"state": "error", "error": "save_failed"}
    assert (meta.read_bytes(), grant.read_bytes()) == before


def case_meta_is_never_wider_than_0600() -> None:
    modes: list[int] = []
    real = account_registry.save_meta

    def spy(aid, meta):
        real(aid, meta)
        modes.append(stat.S_IMODE((account_registry.account_dir(aid) / "meta.json").stat().st_mode))

    old_umask = os.umask(0o022)
    account_registry.save_meta = spy
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, D))
    finally:
        account_registry.save_meta = real
        os.umask(old_umask)
    assert _poll(link_id).json()["state"] == "linked"
    assert modes and all(m == 0o600 for m in modes), [oct(m) for m in modes]


def case_missing_agency_link_warns() -> None:
    async def no_link(_uid: str, _aid: str) -> None:
        raise RuntimeError("FOREIGN KEY constraint failed")

    real, server.ensure_user_account_link = server.ensure_user_account_link, no_link
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, C))
    finally:
        server.ensure_user_account_link = real
    got = _poll(link_id).json()
    assert got == {"state": "linked", "account_id": C, "warning": "agency_link_missing"}, got


def case_agency_check_failure_still_reports_linked() -> None:
    async def broken(*_a):
        raise RuntimeError("database is locked")

    real, fanvue_link_api._agency_sees = fanvue_link_api._agency_sees, broken
    try:
        link_id, q = _begin()
        r = _callback(state=q["state"], code=_consent(q, D))
    finally:
        fanvue_link_api._agency_sees = real
    assert r.status_code == 303, r.status_code
    got = _poll(link_id).json()
    assert got == {"state": "linked", "account_id": D, "warning": "agency_link_missing"}, got


def case_corrupt_meta_survives_a_failed_link() -> None:
    meta = account_registry.account_dir(E) / "meta.json"
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_bytes(b"{not json")
    real = fanvue_backend.GrantStore.write_next
    fanvue_backend.GrantStore.write_next = _failing_write
    try:
        link_id, q = _begin()
        _callback(state=q["state"], code=_consent(q, E))
    finally:
        fanvue_backend.GrantStore.write_next = real
    assert _poll(link_id).json() == {"state": "error", "error": "save_failed"}
    assert meta.read_bytes() == b"{not json"


def case_http_reuses_one_session() -> None:
    saved, fanvue_backend.transport = fanvue_backend.transport, None
    try:
        assert fanvue_backend.http() is fanvue_backend.http()
    finally:
        fanvue_backend.transport = saved


def case_cell_move_and_restore_fence_rotating_refresh() -> None:
    import cell_hold
    import pytest
    from fanvue_client import FanvueAuthDead, FanvueGrantBusy

    creator = "00000000-0000-4000-8000-0000000000ff"
    FAKE.add_creator(creator, "cell_fixture", "Cell Fixture", "cell@example.invalid")
    _keys()
    link_id, query = _begin()
    _callback(state=query["state"], code=_consent(query, creator))
    linked = _poll(link_id).json()
    assert (linked["state"], linked["account_id"]) == ("linked", creator), linked
    assert account_registry.get_platform(creator) == "fanvue"
    path = fanvue_backend.session_path(creator)
    original = path.read_bytes()
    aid = f"fanvue:{creator}"
    placement = Path(_TMP.name) / "fanvue-placement.json"
    cells = {"s01": {"role": "data", "state": "live", "epoch": 1, "box": "b1"},
             "s02": {"role": "data", "state": "live", "epoch": 2, "box": "b2"}}

    def place(sid):
        placement.write_text(json.dumps({"schema": 1, "accounts": {aid: sid}, "cells": cells}))

    def calls():
        return [body["refresh_token"] for _, route, body, _ in FAKE.calls
                if route == "/oauth2/token" and body["grant_type"] == "refresh_token"]

    def me():
        return fanvue_backend.get_client(creator).api.request("GET", "/v1/users/me")

    db_path = Path(_TMP.name) / "fanvue-restored.db"
    with sqlite3.connect(db_path) as db:
        db.execute(cell_hold.DDL)
        db.execute("INSERT INTO cell_holds (scope, platform, account, why, blocks, set_by, set_at)"
                   " VALUES ('creator', 'fanvue', ?, 'restore', 'automations', 'boot', 'now')", (creator,))
    token = GrantStore(path).load().tokens.refresh_token
    before = len(calls())
    first_key = os.environ["FANVUE_TOKEN_KEY"]
    source_keyring = Path(_TMP.name) / "source-keyring"
    source_keyring.write_text(f"{first_key}\n")
    restored_keyring = Path(_TMP.name) / "restored-keyring"
    next_key = "test-k2:" + base64.urlsafe_b64encode(b"z" * 32).decode()
    restored_keyring.write_text(f"{next_key}\n{first_key}\n")
    place("s01")
    secrets_store.set_many({"FANVUE_CLIENT_ID": "local-fixture-app", "FANVUE_WEBHOOK_SECRET": "local-fixture-hook"})
    try:
        with patch.dict(os.environ, {"OI_CELL_MAP": str(placement), "OI_CELL_ID": "s01", "OI_CELL_ROLE": "data",
                                     "OI_ACCOUNTS": aid, "OI_EPOCH": "1", "OI_CELL_INSTANCE": "b1:1",
                                     "FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret,
                                     "FANVUE_WEBHOOK_SECRET": "shared-fixture-hook", "FANVUE_TOKEN_KEY": "",
                                     "FANVUE_TOKEN_PREVIOUS_KEYS": "", "FANVUE_TOKEN_KEY_FILE": str(source_keyring)}):
            assert secrets_store.get("FANVUE_WEBHOOK_SECRET") == "shared-fixture-hook"
            assert secrets_store.status()["FANVUE_CLIENT_ID"]["source"] == "env"
            FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me")
            assert me()["uuid"] == creator
            assert calls()[before:] == [token]
            assert GrantStore(path).load().tokens.refresh_token != token

            cells["s01"].update(box="b2", epoch=2)
            for sid in ("s01", "s02"):
                place(sid)
                FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me")
                with pytest.raises(FanvueGrantBusy, match="not_owner"):
                    me()
            assert calls()[before:] == [token]

            path.write_bytes(original)
            fanvue_backend.drop(creator)
            with patch.dict(os.environ, {"OI_CELL_ID": "s02", "OI_EPOCH": "2", "OI_CELL_INSTANCE": "b2:1",
                                         "FANVUE_TOKEN_KEY_FILE": str(restored_keyring)}), \
                    patch.object(cell_hold, "_path", str(db_path)):
                assert GrantStore(path).load().tokens.refresh_token == token
                FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me")
                with pytest.raises(FanvueAuthDead, match="invalid_grant"):
                    me()
                with pytest.raises(FanvueAuthDead, match="grant_dead"):
                    me()
                assert calls()[before:] == [token, token]
                assert GrantStore(path).load().dead_at is not None
                assert cell_hold.restore_holds("fanvue", creator)
    finally:
        fanvue_backend.drop(creator)
        path.write_bytes(original)
        _keys()
        secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": None})


if __name__ == "__main__":
    _harness.run()
