#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import base64  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts  # noqa: E402
import atomic_json  # noqa: E402
import client_pool  # noqa: E402
import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import privacy_revenue  # noqa: E402
import transaction_ingest  # noqa: E402
from curl_cffi import requests as curl_requests  # noqa: E402
from privacy_client import PrivacyAPIError, PrivacySession  # noqa: E402
from privacy_shim import PrivacyBlocked, PrivacyShimClient  # noqa: E402
from privacy_ws import PrivacyWebSocket  # noqa: E402

AID = "10000001"
OTHER = "10000002"
IAT, LIFE = 1_800_000_000, 21600


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _jwt(uid: str, iat: int = IAT, jti: str = "synthetic-a") -> str:
    claims = {"uid": int(uid), "iat": iat, "exp": iat + LIFE, "jti": jti}
    return ".".join([_b64(b'{"alg":"HS256","typ":"JWT"}'), _b64(json.dumps(claims).encode()), _b64(b"synthetic-sig")])


TOKEN = _jwt(AID)

PRIVACY = platforms.PRIVACY


@contextlib.contextmanager
def _patched(obj, **attrs):
    saved = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in saved.items():
            setattr(obj, k, v)


@contextlib.contextmanager
def _world():
    with tempfile.TemporaryDirectory(prefix="privacy_backend_") as d:
        root = Path(d)
        with _patched(accounts, SESSIONS_DIR=root, ACCOUNTS_DIR=root / "accounts",
                      ACTIVE_FILE=root / "active.json", MIGRATED_MARKER=root / ".migrated"):
            accounts.ACCOUNTS_DIR.mkdir(parents=True)
            privacy_backend.drop()
            try:
                yield accounts.ACCOUNTS_DIR
            finally:
                privacy_backend.drop()


def _linked(aid: str = AID, token: str = TOKEN) -> Path:
    accounts.save_meta(aid, {"id": aid, "nickname": aid, "platform": PRIVACY.key})
    path = accounts.account_dir(aid) / privacy_backend.SESSION_FILENAME
    path.write_text(json.dumps({"token": token}))
    return path


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _leftovers(adir: Path) -> list[str]:
    return sorted(p.name for p in adir.iterdir() if p.name.startswith("."))


def case_constants_and_error_type():
    assert privacy_backend.SESSION_FILENAME == "privacy_session.json"
    assert privacy_backend.Shim is PrivacyShimClient
    assert privacy_backend.APIError is PrivacyAPIError
    assert privacy_backend.APIError("x").status_code == 502
    assert PrivacyBlocked("x").status_code == 501


def case_registered_platform_dispatches_to_the_backend():
    with _world():
        _linked()
        p = platforms.require_account(AID)
        assert p is PRIVACY and p.backend is privacy_backend
        assert privacy_backend in platforms.backends()
        assert platforms.refusal_for_account(AID, "send_message"), "Shim refusal not read through the registry"


def case_missing_session_raises_file_not_found():
    with _world():
        accounts.save_meta(AID, {"id": AID, "nickname": AID, "platform": PRIVACY.key})
        try:
            platforms.for_account(AID).backend.get_client(AID)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("get_client built a client with no session")
        assert AID not in privacy_backend._pool


def case_get_client_builds_the_shim_on_the_impersonated_session():
    with _world():
        _linked()
        client = privacy_backend.get_client(AID)
        assert isinstance(client, PrivacyShimClient)
        assert client.account_id == AID and client.session.token == TOKEN
        assert isinstance(client.http, curl_requests.Session), type(client.http)


def case_one_client_per_account_across_repeated_and_concurrent_calls():
    built: list[str] = []

    class Counting(PrivacyShimClient):
        def __init__(self, session, **kw):
            built.append(session.account_id)
            time.sleep(0.05)
            super().__init__(session, **kw)

    with _world(), _patched(privacy_backend, PrivacyShimClient=Counting):
        _linked()
        _linked(OTHER, _jwt(OTHER))
        got: list = []
        errors: list = []
        gate = threading.Barrier(8)

        def call():
            try:
                gate.wait()
                got.append(privacy_backend.get_client(AID))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=call) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == [], errors
        assert built == [AID], built
        first = got[0]
        assert all(c is first for c in got) and len(got) == 8
        assert privacy_backend.get_client(AID) is first
        other = privacy_backend.get_client(OTHER)
        assert other is not first and other.account_id == OTHER


def case_drop_evicts_one_or_all_and_client_pool_evict_reaches_it():
    with _world():
        _linked()
        _linked(OTHER, _jwt(OTHER))
        a, b = privacy_backend.get_client(AID), privacy_backend.get_client(OTHER)
        privacy_backend.drop(AID)
        a2 = privacy_backend.get_client(AID)
        assert a2 is not a and privacy_backend.get_client(OTHER) is b
        privacy_backend.drop()
        assert privacy_backend.get_client(AID) is not a2 and privacy_backend.get_client(OTHER) is not b
        c = privacy_backend.get_client(AID)
        client_pool.evict(AID)
        assert privacy_backend.get_client(AID) is not c


async def case_ws_returns_the_live_poller_over_the_client():
    with _world():
        _linked()
        client = privacy_backend.get_client(AID)
        live = platforms.for_account(AID).backend.ws(client)
        assert isinstance(live, PrivacyWebSocket) and live.client is client


def case_check_sendable_follows_the_shim():
    backend = PRIVACY.backend
    backend.check_sendable(text="hi", price=0, media_files=[])
    for asked in ({"price": 5}, {"media_files": [1]}, {"previews": [1]}):
        try:
            backend.check_sendable(**asked)
        except backend.APIError as e:
            assert e.status_code == 501 and e.reason.startswith("platform_lacks:"), (asked, e.reason)
        else:
            raise AssertionError(f"check_sendable let {asked} through")


async def case_revenue_tick_delegates_to_the_revenue_lane():
    want = privacy_revenue.TickResult(rows_inserted=2)
    asked: list[str] = []

    async def lane(aid):
        asked.append(aid)
        return want

    with _world():
        _linked()
        with _patched(privacy_revenue, run_one_tick=lane):
            direct = await privacy_backend.revenue_tick(AID)
            tick = await transaction_ingest.run_one_tick(AID)
    assert direct is want and asked == [AID, AID], (direct, asked)
    tick.pop("duration_ms")
    assert tick == {"rows_inserted": 2, "rows_patched": 0, "pages": 0, "error": None}, tick


def case_session_blob_keeps_only_the_proven_credential_fields():
    blob = privacy_backend.session_blob(token=TOKEN, password="hunter2", accountId=AID, user_agent="UA",
                                        email="a@b.c", cookie="x=y")
    assert blob == {"token": TOKEN}, blob
    try:
        privacy_backend.session_blob(password="hunter2")
    except TypeError:
        pass
    else:
        raise AssertionError("session_blob built a blob with no token")


def case_identify_returns_the_token_me_refreshed():
    fresh = _jwt(AID, iat=IAT + LIFE // 2 + 60, jti="synthetic-b")

    def me(self):
        self.session.token = fresh
        return {"id": AID}

    with patch.object(PrivacyShimClient, "me", me):
        got, session = privacy_backend.identify({"token": TOKEN})
    assert got == {"id": AID} and session == {"token": fresh}, session


def _identify(me_id: str, order: list | None = None):
    def identify(session):
        if order is not None:
            order.append("identify")
        return {"id": me_id, "name": "Creator", "username": "creator"}, session
    return identify


def case_prove_checks_platform_before_and_after_identity():
    order: list[str] = []
    real = accounts.ensure_platform

    def ensure(aid, key):
        order.append(("ensure", aid, key))
        return real(aid, key)

    with _world(), _patched(accounts, ensure_platform=ensure), \
            _patched(privacy_backend, identify=_identify(AID, order)):
        me, session = privacy_backend.prove({"token": TOKEN})
    assert me["id"] == AID and session == {"token": TOKEN}
    assert order == [("ensure", AID, "privacy"), "identify", ("ensure", AID, "privacy")], order


def case_prove_collision_refuses_before_identity():
    order: list[str] = []
    with _world() as adir:
        (adir / AID).mkdir()
        (adir / AID / "latest.json").write_text("{}")
        with _patched(privacy_backend, identify=_identify(AID, order)):
            try:
                privacy_backend.prove({"token": TOKEN})
            except accounts.PlatformCollision:
                pass
            else:
                raise AssertionError("an OnlyFans Creator was proven as privacy.com.br")
    assert order == [], order


def case_failed_proof_writes_nothing():
    def boom(session):
        raise PrivacyAPIError(f"GET /profile/Users: HTTP 401 {session['token']}", status_code=401)

    with _world() as adir:
        for identify in (boom, _identify(OTHER), _identify("")):
            with _patched(privacy_backend, identify=identify):
                try:
                    privacy_backend.prove({"token": TOKEN})
                except privacy_backend.SessionRefused as e:
                    assert TOKEN not in str(e), "token echoed"
                    assert "HTTP 401" not in str(e), str(e)
                else:
                    raise AssertionError(f"{identify} proved")
        for bad in ({}, {"token": "not-a-jwt"}, {"token": _jwt(AID)[:-40]}):
            try:
                privacy_backend.prove(bad)
            except privacy_backend.SessionRefused:
                pass
            else:
                raise AssertionError(f"{bad} proved")
        try:
            privacy_backend.save({"token": TOKEN}, {"id": OTHER}, nickname=None, make_active=True)
        except privacy_backend.SessionRefused:
            pass
        else:
            raise AssertionError("save wrote a session the proof did not return")
        assert not any(adir.rglob(privacy_backend.SESSION_FILENAME)), list(adir.rglob("*"))
        assert not list(adir.rglob(".*")), list(adir.rglob("*"))


def case_save_writes_0600_only_proven_fields_and_meta():
    with _world() as adir, _patched(privacy_backend, identify=_identify(AID)):
        me, session = privacy_backend.prove({**privacy_backend.session_blob(token=TOKEN, password="pw")})
        path = privacy_backend.save({**session, "password": "pw"}, me, nickname=None, make_active=True)
        assert path == adir / AID / privacy_backend.SESSION_FILENAME
        assert _mode(path) == 0o600, oct(_mode(path))
        assert json.loads(path.read_text()) == {"token": TOKEN}
        assert accounts.load_meta(AID)["platform"] == "privacy"
        assert accounts.load_meta(AID)["nickname"] == "Creator"
        assert _leftovers(adir / AID) == []


def case_save_refuses_a_row_another_platform_owns():
    with _world() as adir:
        accounts.save_meta(AID, {"id": AID, "nickname": "fansly creator", "platform": "fansly"})
        before = accounts.load_meta(AID)
        try:
            privacy_backend.save({"token": TOKEN}, {"id": AID, "name": "X"}, nickname=None, make_active=True)
        except accounts.PlatformCollision:
            pass
        else:
            raise AssertionError("save overwrote a Fansly Creator's row")
        assert accounts.load_meta(AID) == before
        assert not any(adir.rglob(privacy_backend.SESSION_FILENAME))
        assert accounts.get_active_account_id() != AID


def case_save_over_a_wider_file_lands_0600():
    with _world() as adir:
        path = _linked()
        path.chmod(0o644)
        privacy_backend.save({"token": TOKEN}, {"id": AID}, nickname="n", make_active=False)
        assert _mode(path) == 0o600, oct(_mode(path))


def case_a_write_that_dies_midway_leaves_the_prior_file_whole():
    real_dump = json.dump

    def half_then_die(obj, fh, **kw):
        fh.write('{"token": "')
        fh.flush()
        raise OSError("disk full")

    with _world() as adir:
        path = _linked()
        before = path.read_text()
        with patch.object(atomic_json.json, "dump", half_then_die):
            try:
                privacy_backend.save({"token": _jwt(AID, jti="synthetic-b")}, {"id": AID}, nickname=None,
                                     make_active=False)
            except OSError:
                pass
            else:
                raise AssertionError("save swallowed a failed write")
        assert path.read_text() == before
        assert _leftovers(adir / AID) == [], _leftovers(adir / AID)
        assert atomic_json.json.dump is real_dump


def case_racing_writes_never_expose_a_half_written_file():
    tokens = [_jwt(AID, jti=f"synthetic-{i}") for i in range(6)]
    stop = threading.Event()
    seen: list = []
    bad: list = []

    def reader(path: Path):
        while not stop.is_set():
            try:
                raw = path.read_text()
            except FileNotFoundError:
                continue
            try:
                seen.append(json.loads(raw)["token"])
            except (ValueError, KeyError) as e:
                bad.append(type(e).__name__)
            if _mode(path) != 0o600:
                bad.append("mode")

    done: list[str] = []
    failed: list = []

    def writer(token: str):
        try:
            for _ in range(25):
                privacy_backend.save({"token": token}, {"id": AID}, nickname=None, make_active=False)
        except Exception as e:  # noqa: BLE001
            failed.append(e)
        else:
            done.append(token)

    with _world() as adir:
        path = adir / AID / privacy_backend.SESSION_FILENAME
        readers = [threading.Thread(target=reader, args=(path,)) for _ in range(2)]
        writers = [threading.Thread(target=writer, args=(t,)) for t in tokens]
        for t in readers + writers:
            t.start()
        for t in writers:
            t.join()
        stop.set()
        for t in readers:
            t.join()
        assert failed == [], failed[:3]
        assert sorted(done) == sorted(tokens), done
        assert bad == [], bad[:5]
        assert seen and set(seen) <= set(tokens)
        assert json.loads(path.read_text())["token"] in tokens
        assert _leftovers(adir / AID) == [], _leftovers(adir / AID)


class _Resp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def _due_client(fresh: str):
    client = privacy_backend.get_client(AID)
    client._now = lambda: IAT + LIFE // 2 + 60
    client.http = type("Http", (), {"request": lambda self, *a, **k: _Resp(200, {"token": fresh})})()
    return client


def case_on_refresh_persists_the_new_token_at_0600():
    fresh = _jwt(AID, iat=IAT + LIFE // 2 + 60, jti="synthetic-b")
    with _world():
        path = _linked()
        path.chmod(0o644)
        client = _due_client(fresh)
        client.refresh_if_due()
        assert client.session.token == fresh
        assert json.loads(path.read_text()) == {"token": fresh}
        assert _mode(path) == 0o600, oct(_mode(path))
        assert privacy_backend.get_client(AID) is client
        assert PrivacySession.load(path).token == fresh


def case_on_refresh_persists_only_the_token():
    fresh = _jwt(AID, iat=IAT + LIFE // 2 + 60, jti="synthetic-b")
    with _world():
        path = _linked()
        path.write_text(json.dumps({"token": TOKEN, "password": "pw", "cookie": "x=y"}))
        _due_client(fresh).refresh_if_due()
        assert json.loads(path.read_text()) == {"token": fresh}


def case_refresh_from_a_superseded_client_writes_nothing():
    fresh = _jwt(AID, iat=IAT + LIFE // 2 + 60, jti="synthetic-b")
    relinked = _jwt(AID, jti="synthetic-c")
    with _world():
        path = _linked()
        old = _due_client(fresh)
        privacy_backend.save({"token": relinked}, {"id": AID}, nickname=None, make_active=False)
        assert privacy_backend.get_client(AID) is not old, "save left the old client cached"
        old.refresh_if_due()
        assert old.session.token == fresh
        assert json.loads(path.read_text()) == {"token": relinked}

        privacy_backend.drop()
        gone = _due_client(fresh)
        privacy_backend.drop(AID)
        path.unlink()
        gone.refresh_if_due()
        assert not path.exists(), "a dropped client recreated a deleted session"

        path.write_text(json.dumps({"token": relinked}))
        pooled = _due_client(fresh)
        assert privacy_backend.get_client(AID) is pooled
        path.unlink()
        pooled.refresh_if_due()
        assert not path.exists(), "a still-pooled client recreated a session deleted under it"


def case_on_refresh_hook_failure_logs_the_type_only():
    fresh = _jwt(AID, iat=IAT + LIFE // 2 + 60, jti="synthetic-b")
    records: list[logging.LogRecord] = []

    class Grab(logging.Handler):
        def emit(self, record):
            records.append(record)

    def broken(path, data):
        raise OSError(f"cannot write {data['token']}")

    grab = Grab()
    logging.getLogger("of-relay").addHandler(grab)
    try:
        with _world():
            path = _linked()
            before = path.read_text()
            client = _due_client(fresh)
            with _patched(privacy_backend, write_atomic=broken):
                client.refresh_if_due()
            assert client.session.token == fresh
            assert path.read_text() == before
    finally:
        logging.getLogger("of-relay").removeHandler(grab)
    text = " ".join(r.getMessage() for r in records)
    assert "refresh hook failed: OSError" in text, text
    assert fresh not in text and TOKEN not in text, text


if __name__ == "__main__":
    os.umask(0o022)
    _harness.run()
