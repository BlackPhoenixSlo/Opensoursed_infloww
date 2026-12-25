#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import base64  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="privacy_session_route_")
ROOT = Path(_TMP.name)
account_registry.SESSIONS_DIR = ROOT
account_registry.ACCOUNTS_DIR = ROOT / "accounts"
account_registry.ACTIVE_FILE = ROOT / "active.json"
account_registry.MIGRATED_MARKER = ROOT / ".migrated"
account_registry.ACCOUNTS_DIR.mkdir()


def _no_requests(self, method, url, *a, **k):
    raise AssertionError(f"the test reached the network: {method} {url}")


requests.Session.request = _no_requests
try:
    import curl_cffi.requests as _cc
    _cc.Session.request = _no_requests
except ImportError:
    pass

_harness.bootstrap()
_harness.make_client()
import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import remote_login as rl  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import User  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

assert account_registry.ACCOUNTS_DIR == ROOT / "accounts", "server import moved the accounts dir"

ROUTE = "/admin/session/privacy"
OWNER = "privacy_route_owner"
OWNER_ID = uuid.uuid4().hex
SENTINEL = "SENTINEL-privacy-token-sig-7f3a9c"
UA = "Mozilla/5.0 (FixtureBrowser) privacy-session-route-test"


async def _seed_owner() -> None:
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username=OWNER, password="pw"))


asyncio.run(_seed_owner())


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def _jwt(uid) -> str:
    now = int(time.time())
    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'uid': uid, 'iat': now, 'exp': now + 21600})}.{SENTINEL}"


def _blob(aid: str, token: str | None = None, **kw) -> dict:
    return {"platform": "privacy", "accountId": aid, "token": token or _jwt(int(aid)), "user_agent": UA, **kw}


def _owner() -> TestClient:
    c = TestClient(server.app)
    r = c.post("/auth/login", json={"username": OWNER, "password": "pw"})
    assert r.status_code == 200, r.text
    return c


@contextlib.contextmanager
def _patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


class _Logs(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(logging.Formatter("%(message)s").format(record)
                          + (logging.Formatter().formatException(record.exc_info) if record.exc_info else ""))


@contextlib.contextmanager
def _captured_logs():
    h, root = _Logs(), logging.getLogger()
    old = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    try:
        yield h
    finally:
        root.removeHandler(h)
        root.setLevel(old)


def _wipe() -> None:
    for p in ROOT.iterdir():
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    account_registry.ACCOUNTS_DIR.mkdir()
    privacy_backend.drop(None)
    rl._jobs.clear()
    rl._held.clear()


def _tree() -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(ROOT)): (p.read_bytes(), p.stat().st_mode & 0o777)
            for p in sorted(ROOT.rglob("*")) if p.is_file()}


def _of_creator(aid: str) -> None:
    adir = account_registry.ACCOUNTS_DIR / aid
    adir.mkdir()
    (adir / "meta.json").write_text(json.dumps({"id": aid, "nickname": "Old", "platform": "onlyfans"}))
    (adir / "latest.json").write_text(json.dumps({"session": "session_20260101T000000Z.json"}))
    (adir / "session_20260101T000000Z.json").write_text('{"old": true}')


def _identify_ok(session):
    uid = privacy_backend.PrivacySession(session).account_id
    return {"id": int(uid), "name": "Fixture Creator", "username": "fixture"}, {"token": session["token"]}


def _no_identify(session):
    raise AssertionError("identify must not run")


def _no_hooks(aid):
    raise AssertionError("post_bootstrap_hooks must not run")


def _post(blob: dict, identify=_identify_ok, hooks=_no_hooks):
    with _patched(privacy_backend, identify=identify), _patched(server, post_bootstrap_hooks=hooks):
        return _owner().post(ROUTE, json=blob)


def _job(aid: str) -> rl.RemoteLoginJob:
    now = time.time()
    job = rl.RemoteLoginJob(id=uuid.uuid4().hex, email="creator@example.test", principal=None, created_at=now,
                            expires_at=now + rl.JOB_WINDOW_S, proxy=rl.PROXY_NONE, platform=platforms.PRIVACY.key)
    rl._register(job)
    rl.reserve_proven(aid, job)
    return job


def _audit_rows() -> list[str]:
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        return [p or "" for (p,) in con.execute("SELECT payload_json FROM actions WHERE action = ?",
                                                (f"POST {ROUTE}",))]
    finally:
        con.close()


def case_bad_id_is_400_before_identify_nothing_on_disk():
    _wipe()
    for aid in ("..", "abc", "12/34", ""):
        r = _post(_blob(aid, token=_jwt(10100001)), identify=_no_identify)
        assert r.status_code == 400 and r.json()["detail"], (aid, r.text)
    assert _tree() == {}, _tree()


def case_token_for_another_creator_is_400_before_identify():
    _wipe()
    r = _post(_blob("10200001", token=_jwt(10200009)), identify=_no_identify)
    assert r.status_code == 400 and "10200009" in r.json()["detail"], (r.status_code, r.text)
    assert SENTINEL not in r.text
    r = _post(_blob("10200001", token="not-a-jwt"), identify=_no_identify)
    assert r.status_code == 400, (r.status_code, r.text)
    assert _tree() == {}, _tree()


def case_unproven_identity_is_400_nothing_on_disk_token_never_echoed():
    _wipe()
    aid = "10300001"

    def _boom(session):
        raise RuntimeError(f"GET /me -> 401 authorization={session['token']}")

    with _captured_logs() as logs:
        r = _post(_blob(aid), identify=_boom)
    assert r.status_code == 400, (r.status_code, r.text)
    assert "did not accept" in r.json()["detail"], r.text
    assert SENTINEL not in r.text, "the 400 echoed the token"
    assert any("not proven" in line for line in logs.lines), logs.lines
    assert not any(SENTINEL in line for line in logs.lines), "a log line carried the token"
    assert _tree() == {}, _tree()


def case_identity_for_another_creator_or_none_is_400_nothing_on_disk():
    _wipe()
    aid = "10400001"
    for got in ("10499999", "", None):
        r = _post(_blob(aid), identify=lambda s, got=got: ({"id": got, "name": "X"}, {"token": s["token"]}))
        assert r.status_code == 400, (got, r.status_code, r.text)
        assert SENTINEL not in r.text
    assert _tree() == {}, _tree()


def case_onlyfans_creator_is_409_before_identify_untouched():
    _wipe()
    aid = "10500001"
    _of_creator(aid)
    before = _tree()
    r = _post(_blob(aid), identify=_no_identify)
    assert r.status_code == 409 and r.json()["detail"], (r.status_code, r.text)
    assert _tree() == before, "the OnlyFans Creator's files changed"


def case_collision_appearing_mid_prove_is_409_untouched():
    _wipe()
    aid = "10500002"
    raced: dict = {}

    def _raced(session):
        _of_creator(aid)
        raced["tree"] = _tree()
        return _identify_ok(session)

    r = _post(_blob(aid), identify=_raced)
    assert r.status_code == 409, (r.status_code, r.text)
    assert _tree() == raced["tree"], "the raced OnlyFans Creator's files or the active pick changed"


def case_live_driver_job_proving_the_id_is_409_then_free_once_it_ends():
    _wipe()
    aid = "10600001"
    job = _job(aid)
    r = _post(_blob(aid))
    assert r.status_code == 409 and "already linking" in r.json()["detail"], (r.status_code, r.text)
    assert _tree() == {}, _tree()
    job.set_state(rl.STATE_ERROR)
    hooks: list[str] = []
    r = _post(_blob(aid), hooks=hooks.append)
    assert r.status_code == 200 and hooks == [aid], (r.status_code, r.text, hooks)
    assert rl._held == set(), rl._held


def case_write_runs_under_the_reservation_a_driver_uses():
    _wipe()
    aid = "10600002"
    seen: list[str] = []
    real_save = privacy_backend.save

    def _save(session, me, **kw):
        racer = rl.RemoteLoginJob(id=uuid.uuid4().hex, email="alias@example.test", principal=None,
                                  created_at=time.time(), expires_at=time.time() + rl.JOB_WINDOW_S,
                                  platform=platforms.PRIVACY.key)
        try:
            rl.reserve_proven(aid, racer)
        except rl.RemoteLoginConflict:
            seen.append("conflict")
        return real_save(session, me, **kw)

    with _patched(privacy_backend, save=_save):
        r = _post(_blob(aid), hooks=lambda a: None)
    assert r.status_code == 200, (r.status_code, r.text)
    assert seen == ["conflict"], "a driver could reserve the id while the paste route was writing"
    assert rl._held == set(), rl._held


def case_save_failing_inside_the_hold_is_409_and_releases_it():
    _wipe()
    aid = "10600003"

    def _collide(session, me, **kw):
        assert aid in rl._held, rl._held
        raise account_registry.PlatformCollision(f"{aid} became an OnlyFans Creator")

    with _patched(privacy_backend, save=_collide):
        r = _post(_blob(aid))
    assert r.status_code == 409, (r.status_code, r.text)
    assert rl._held == set(), rl._held
    r = _post(_blob(aid), hooks=lambda a: None)
    assert r.status_code == 200, (r.status_code, r.text)


def case_fansly_paste_holds_the_id_against_a_privacy_driver():
    import fansly_backend

    _wipe()
    aid = "10600004"
    seen: list[str] = []
    real_save = fansly_backend.save

    def _save(session, me, **kw):
        racer = rl.RemoteLoginJob(id=uuid.uuid4().hex, email="alias@example.test", principal=None,
                                  created_at=time.time(), expires_at=time.time() + rl.JOB_WINDOW_S,
                                  platform=platforms.PRIVACY.key)
        try:
            rl.reserve_proven(aid, racer)
        except rl.RemoteLoginConflict:
            seen.append("conflict")
        return real_save(session, me, **kw)

    blob = {"token": SENTINEL, "id": "sess-1", "accountId": aid, "user_agent": UA}
    with _patched(fansly_backend, identify=lambda s: ({"id": aid, "name": "Fan"}, s), save=_save), \
            _patched(server, post_bootstrap_hooks=lambda a: None):
        r = _owner().post("/admin/session/fansly", json=blob)
    assert r.status_code == 200, (r.status_code, r.text)
    assert seen == ["conflict"], "a privacy driver could reserve the id while a Fansly paste was writing"
    assert rl._held == set(), rl._held


def case_fansly_save_refuses_an_id_privacy_claimed_after_its_proof():
    import fansly_backend

    _wipe()
    aid = "10600005"
    account_registry.upsert_account(aid, platform=platforms.PRIVACY.key, name="Pri")
    before = _tree()
    try:
        fansly_backend.save({"token": SENTINEL, "id": "s", "accountId": aid, "user_agent": UA}, {"id": aid},
                            nickname=None, make_active=False)
    except account_registry.PlatformCollision:
        pass
    else:
        raise AssertionError("Fansly wrote over a privacy.com.br Creator")
    assert _tree() == before


def case_422_never_echoes_the_token():
    _wipe()
    for blob in ({"token": _jwt(10900001), "user_agent": UA},
                 {"token": _jwt(10900001), "accountId": "10900001", "user_agent": UA, "make_active": "maybe"},
                 {"token": _jwt(10900001), "accountId": ["10900001", SENTINEL], "user_agent": UA}):
        r = _post(blob, identify=_no_identify)
        assert r.status_code == 422 and r.json()["detail"], (r.status_code, r.text)
        assert SENTINEL not in r.text, r.text
    assert _tree() == {}, _tree()


def case_success_writes_0600_meta_and_runs_hooks_once():
    _wipe()
    aid = "10700001"
    token = _jwt(int(aid))
    hooks: list[str] = []
    r = _post(_blob(aid, token=token, nickname="Pri"), hooks=hooks.append)
    assert r.status_code == 200, (r.status_code, r.text)
    assert r.json() == {"ok": True, "account_id": aid, "platform": "privacy", "name": "Fixture Creator"}, r.json()
    f = account_registry.ACCOUNTS_DIR / aid / privacy_backend.SESSION_FILENAME
    assert f.stat().st_mode & 0o777 == 0o600, oct(f.stat().st_mode)
    assert json.loads(f.read_text()) == {"token": token}
    meta = account_registry.load_meta(aid)
    assert meta["platform"] == "privacy" and meta["name"] == "Fixture Creator" and meta["nickname"] == "Pri", meta
    assert hooks == [aid], hooks
    assert account_registry.get_stored_active_account_id() == aid
    assert sorted(_tree()) == sorted([f"accounts/{aid}/meta.json", f"accounts/{aid}/{privacy_backend.SESSION_FILENAME}",
                                      "active.json"]), _tree()


def _fansly_driver_meets(aid: str, taken) -> None:
    import fansly_backend
    import remote_login_fansly

    _wipe()
    binds: list[str] = []
    saves: list[str] = []
    now = time.time()
    job = rl.RemoteLoginJob(id=uuid.uuid4().hex, email="fan@example.test", principal=None, created_at=now,
                            expires_at=now + rl.JOB_WINDOW_S, proxy="pool", platform=platforms.FANSLY.key)
    rl._register(job)
    session = {"token": SENTINEL, "id": "s", "accountId": aid, "user_agent": UA}
    with taken(), _patched(remote_login_fansly, capture=lambda j, page, ctx: (aid, session)), \
            _patched(fansly_backend, identify=lambda s: ({"id": aid, "name": "Fan"}, s),
                     save=lambda *a, **k: saves.append(aid)), \
            _patched(rl, bind_proxy=lambda j, uid: binds.append(uid)):
        try:
            rl._capture_and_persist(job, None, None)
        except rl.RemoteLoginConflict:
            pass
        else:
            raise AssertionError("the Fansly driver linked an id another writer holds")
    assert binds == [] and saves == [] and _tree() == {}, (binds, saves, _tree())
    assert job.proven_id is None and rl._held == set(), (job.proven_id, rl._held)


def case_fansly_driver_refuses_an_id_a_paste_holds_before_any_proxy_or_write():
    aid = "10600006"
    _fansly_driver_meets(aid, lambda: rl.hold_proven(aid))


def case_fansly_driver_refuses_an_id_a_privacy_job_reserved_before_any_proxy_or_write():
    aid = "10600007"
    jobs: list[rl.RemoteLoginJob] = []

    @contextlib.contextmanager
    def _reserved():
        jobs.append(_job(aid))
        yield

    _fansly_driver_meets(aid, _reserved)
    jobs[0].set_state(rl.STATE_ERROR)


class _Unauthorized:
    status_code, text = 401, '{"message":"Unauthorized"}'

    def json(self):
        return json.loads(self.text)


def case_a_401_on_a_relay_read_flags_the_session_dead_and_says_reconnect():
    import account_health
    from db.models import Account, AccountHealth, UserAccount
    _wipe()
    aid = "10900001"
    assert _post(_blob(aid), hooks=lambda a: None).status_code == 200

    async def _link():
        async with get_session() as s:
            await s.merge(Account(id=aid))
        async with get_session() as s:
            await s.merge(UserAccount(user_id=OWNER_ID, account_id=aid))
    asyncio.run(_link())
    calls: list[str] = []

    def _unauthorized(self, method, url, *a, **k):
        calls.append(f"{method} {url}")
        return _Unauthorized()

    with _patched(_cc.Session, request=_unauthorized):
        r = _owner().get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
    assert calls, "the read never reached privacy.com.br"
    assert (r.status_code, r.json()) == (401, {"detail": {"error": "reauth_required",
                                                          "message": "Reconnect privacy.com.br"}}), r.text

    async def _row():
        async with get_session() as s:
            return await s.get(AccountHealth, aid)
    row = asyncio.run(_row())
    try:
        assert row is not None and row.session_dead_at is not None and row.session_dead_reason == "session_expired", \
            row and (row.session_dead_at, row.session_dead_reason)
    finally:
        asyncio.run(account_health.clear_session_dead(aid))
    busy = privacy_backend.PrivacyAPIError("GET /profile/Users: HTTP 503", status_code=503)
    assert account_health.is_session_dead_error(busy) is None
    assert privacy_backend.http_error(busy) == (503, {"ok": False, "error": "privacy", "detail": str(busy)}, {})


def case_a_late_401_from_the_old_token_leaves_a_relinked_session_alone():
    import account_health
    from db.models import Account, AccountHealth, UserAccount
    _wipe()
    aid = "10900002"
    assert _post(_blob(aid), hooks=lambda a: None).status_code == 200

    async def _link():
        async with get_session() as s:
            await s.merge(Account(id=aid))
        async with get_session() as s:
            await s.merge(UserAccount(user_id=OWNER_ID, account_id=aid))
    asyncio.run(_link())
    old = privacy_backend.get_client(aid)
    fresh: list = []

    def _relinked_mid_read(self, method, url, *a, **k):
        if not fresh:
            me, session = _identify_ok(_blob(aid))
            privacy_backend.save(session, me, nickname=None, make_active=False)
            fresh.append(privacy_backend.get_client(aid))
        return _Unauthorized()

    with _patched(_cc.Session, request=_relinked_mid_read):
        _owner().get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
    assert fresh, "the read never reached privacy.com.br"
    assert privacy_backend._pool.get(aid) is fresh[0], "the late 401 evicted the relinked client"
    late = privacy_backend.PrivacyAPIError("GET /profile/Users: HTTP 401", status_code=401)
    late.of_client = old
    assert account_health.is_session_dead_error(late) is None and not account_health.still_current(late)()
    from privacy_ws import PrivacySendRefused
    on_send = PrivacySendRefused(str(late), status_code=401)
    on_send.__cause__ = late
    assert account_health.is_session_dead_error(on_send) is None

    async def _row():
        async with get_session() as s:
            return await s.get(AccountHealth, aid)
    row = asyncio.run(_row())
    try:
        assert row is None or row.session_dead_at is None, (row.session_dead_at, row.session_dead_reason)
    finally:
        asyncio.run(account_health.clear_session_dead(aid))


def case_a_late_401_on_a_token_the_client_refreshed_since_asks_for_a_retry_not_a_reconnect():
    import account_health
    from db.models import Account, AccountHealth, UserAccount
    _wipe()
    aid = "10900003"
    assert _post(_blob(aid), hooks=lambda a: None).status_code == 200

    async def _link():
        async with get_session() as s:
            await s.merge(Account(id=aid))
        async with get_session() as s:
            await s.merge(UserAccount(user_id=OWNER_ID, account_id=aid))
    asyncio.run(_link())
    client = privacy_backend.get_client(aid)

    def _refreshed_mid_read(self, method, url, *a, **k):
        client.session.token += "-refreshed"
        return _Unauthorized()

    with _patched(_cc.Session, request=_refreshed_mid_read):
        r = _owner().get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "session_changed", r.text
    assert privacy_backend._pool.get(aid) is client, "the late 401 evicted the refreshed client"

    async def _row():
        async with get_session() as s:
            return await s.get(AccountHealth, aid)
    row = asyncio.run(_row())
    try:
        assert row is None or row.session_dead_at is None, (row.session_dead_at, row.session_dead_reason)
    finally:
        asyncio.run(account_health.clear_session_dead(aid))


def case_token_scrubbed_from_audit_logs_and_every_body():
    _wipe()
    bodies: list[str] = []

    def _boom(session):
        raise RuntimeError(f"401 {session['token']}")

    with _captured_logs() as logs:
        bodies.append(_post(_blob("10800001"), hooks=lambda a: None).text)
        bodies.append(_post(_blob("10800002"), identify=_boom).text)
        bodies.append(_post(_blob("10800003", token=_jwt(10800009))).text)
        _of_creator("10800004")
        bodies.append(_post(_blob("10800004"), identify=_no_identify).text)
        bodies.append(_post(_blob("10800005"), identify=lambda s: ({"id": 1, "name": "X"}, s)).text)
    rows = _audit_rows()
    assert rows and json.loads(rows[-1]) == {"platform": "set", "accountId": "set", "token": "set",
                                             "user_agent": "set"}, rows
    blob = "\n".join(bodies + logs.lines + rows)
    assert SENTINEL not in blob, "the token reached a body, a log line or the audit row"


try:
    _harness.run()
finally:
    _TMP.cleanup()
