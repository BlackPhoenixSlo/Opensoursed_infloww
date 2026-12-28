#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "loyalfans"))

import requests  # noqa: E402

import account_health  # noqa: E402
import accounts  # noqa: E402
import cell_mode  # noqa: E402
import client_pool  # noqa: E402
import loyalfans_backend as backend  # noqa: E402
import platforms  # noqa: E402
import proxies  # noqa: E402
from loyalfans_client import LoyalFansNotSent, nothing_sent  # noqa: E402
from loyalfans_poll import LoyalFansPoller  # noqa: E402
from loyalfans_session import LoyalFansAPIError, SessionDeadError, SessionFileError  # noqa: E402
from loyalfans_shim import LoyalFansShimClient  # noqa: E402
from test_loyalfans_client import EXPIRED, IDENTITY, INBOX, INVALID, ME, REFRESH, Site  # noqa: E402
from test_loyalfans_session import HOUR, SLUG, UA, jwt  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID = "SYNTHETIC-creator-uid-000000000000000000000b2"
OTHER = "SYNTHETIC-creator-uid-000000000000000000000c3"
KEY = platforms.LOYALFANS.key
EMPTY_INBOX = (200, {"conversations": []})


def _token(jti: str = "a", hours: float = 24) -> str:
    return jwt({"sub": "synthetic-sub", "exp": int(time.time() + hours * HOUR), "jti": jti})


TOKEN = _token()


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
    with tempfile.TemporaryDirectory(prefix="loyalfans_backend_") as d:
        root = Path(d)
        with _patched(accounts, SESSIONS_DIR=root, ACCOUNTS_DIR=root / "accounts", ACTIVE_FILE=root / "active.json",
                      MIGRATED_MARKER=root / ".migrated"):
            accounts.ACCOUNTS_DIR.mkdir(parents=True)
            backend.drop()
            try:
                yield accounts.ACCOUNTS_DIR
            finally:
                backend.drop()


@contextlib.contextmanager
def _site(**routes):
    site = Site({ME: _identity(AID), INBOX: EMPTY_INBOX, REFRESH: EXPIRED, **routes})
    real = requests.Session

    def session():
        http = real()
        http.mount("https://", site)
        return http

    with _patched(requests, Session=session):
        yield site


def _identity(uid: str, user_type: str = "model"):
    user = {**IDENTITY["response"]["user"], "uid": uid, "user_type": user_type, "display_name": "Synthetic Creator",
            "balance": 12345}
    return 200, {"success": True, "response": {**IDENTITY["response"], "user": user}}


def _blob(aid: str = AID, token: str = TOKEN) -> dict[str, str]:
    return backend.session_blob(token=token, user_agent=UA, uid=aid, slug=SLUG)


def _linked(aid: str = AID, token: str = TOKEN) -> Path:
    return backend.save(_blob(aid, token), {"id": aid, "name": "Synthetic Creator"}, nickname=None, make_active=False)


def _raised(fn) -> BaseException:
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return e
    raise AssertionError("nothing was raised")


def case_a_creator_with_no_session_file_raises_file_not_found():
    with _world():
        accounts.save_meta(AID, {"id": AID, "nickname": AID, "platform": KEY})
        assert type(_raised(lambda: platforms.for_account(AID).backend.get_client(AID))) is FileNotFoundError
        assert AID not in backend._pool


def case_a_broken_file_or_another_creators_file_builds_no_client():
    with _world():
        path = _linked()
        path.write_text("{")
        assert type(_raised(lambda: backend.get_client(AID))) is SessionFileError
        _linked(OTHER)
        path.write_text(backend.session_path(OTHER).read_text())
        assert type(_raised(lambda: backend.get_client(AID))) is SessionFileError
        assert AID not in backend._pool


def case_one_client_per_creator_across_threads():
    built = []

    class Counting(LoyalFansShimClient):
        def __init__(self, session, **kw):
            built.append(1)
            time.sleep(0.05)
            super().__init__(session, **kw)

    with _world(), _patched(backend, LoyalFansShimClient=Counting):
        _linked()
        got, gate = [], threading.Barrier(8)

        def call():
            gate.wait()
            got.append(backend.get_client(AID))

        threads = [threading.Thread(target=call) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(built) == 1 and len(got) == 8 and all(c is got[0] for c in got), built
        assert got[0].account_id == AID


def case_drop_evicts_one_or_all_and_the_shared_pool_reaches_it():
    with _world():
        _linked()
        _linked(OTHER)
        a, b = backend.get_client(AID), backend.get_client(OTHER)
        backend.drop(AID)
        a2 = backend.get_client(AID)
        assert a2 is not a and backend.get_client(OTHER) is b
        assert backend.drop(AID, only=a) is False and backend.get_client(AID) is a2
        client_pool.evict(AID)
        assert backend.get_client(AID) is not a2
        backend.drop()
        assert backend.get_client(OTHER) is not b


def case_cells_refuse_a_creator_without_a_proxy():
    with _world():
        _linked()
        with _patched(cell_mode, cells_on=lambda: True), \
                _patched(proxies, registry=lambda: proxies.Ok({"proxies": []})):
            assert isinstance(_raised(lambda: backend.get_client(AID)), proxies.NoProxyRefused)
        assert AID not in backend._pool


async def case_the_live_connection_is_the_poller_and_a_drop_stops_it():
    with _world():
        _linked()
        client = backend.get_client(AID)
        live = platforms.for_account(AID).backend.ws(client)
        assert isinstance(live, LoyalFansPoller) and live.client is client
        assert not live._stop.is_set()
        backend.drop(AID)
        await asyncio.sleep(0)
        assert live._stop.is_set(), "the poller of a dropped client went on polling"
        late = backend.ws(client)
        assert late._stop.is_set(), "a poller built on a dropped client polls"


async def _ends(live) -> BaseException:
    try:
        async for _ in live.events():
            pass
    except Exception as e:  # noqa: BLE001
        return e
    raise AssertionError("the poller ended quietly")


async def case_a_dead_session_ends_the_poller_as_dead_until_the_creator_is_linked_again():
    from of_ws import SessionDead

    with _world(), _site(**{INBOX: EXPIRED, REFRESH: INVALID}):
        _linked()
        dead = await _ends(backend.ws(backend.get_client(AID)))
        assert isinstance(dead, SessionDead), repr(dead)
        assert dead.current() is True
        time.sleep(0.01)
        _linked(token=_token("relinked"))
        assert dead.current() is False, "a verdict on the old login pauses the new one"


async def _paused(aid: str) -> bool:
    from db.engine import get_session
    from db.models import AccountHealth

    async with get_session() as s:
        row = await s.get(AccountHealth, aid)
        return row is not None and row.session_dead_at is not None


@contextlib.contextmanager
def _relinks_after_the_refusal(relink: bool):
    real = backend.LoyalFansSession.refresh

    def refresh(*a):
        try:
            return real(*a)
        except SessionDeadError:
            if relink:
                time.sleep(0.01)
                _linked(token=_token("relinked"))
                backend.get_client(AID)
            raise

    with _patched(backend.LoyalFansSession, refresh=refresh):
        yield


async def case_a_late_refusal_of_the_old_login_never_pauses_the_new_one():
    from starlette.requests import Request

    request = Request({"type": "http", "path": "/api/of/v2/users/me", "query_string": b"",
                       "headers": [(b"x-account-id", AID.encode())]})
    for relink in (True, False):
        with _world(), _site(**{INBOX: EXPIRED, REFRESH: INVALID}):
            _linked()
            client = backend.get_client(AID)
            with _relinks_after_the_refusal(relink):
                late = _raised(lambda c=client: c.list_chats())
            assert backend.session_dead(late), repr(late)
            fresh = backend._pool.get(AID)
            await server.backend_http_error(request, late)
            assert await _paused(AID) is not relink, f"relinked={relink}: the pause is wrong"
            if relink:
                assert backend._pool.get(AID) is fresh, "the late refusal evicted the relinked client"
            still = account_health.still_current(late)
            assert still is not None and still() is not relink
            status, body, _ = backend.http_error(late)
            assert (status, body["detail"]["error"]) == (
                (409, "session_changed") if relink else (401, "reauth_required")), (relink, status, body)
            assert TOKEN not in repr(vars(late)), "the error carries the token"
        await account_health.clear_session_dead(AID)


async def case_a_pump_that_meets_the_old_refusal_after_a_relink_pauses_nobody():
    for relink in (True, False):
        with _world(), _site(**{INBOX: EXPIRED, REFRESH: INVALID}):
            _linked()
            real = backend._dead
            verdicts = []
            with _patched(backend, _dead=lambda *a: verdicts.append(real(*a)) or verdicts[-1]), \
                    _relinks_after_the_refusal(relink):
                live = backend.ws(backend.get_client(AID))
                with contextlib.suppress(Exception):
                    async for _ in live.events():
                        pass
            dead = [v for v in verdicts if v is not None]
            assert dead and dead[0].current() is not relink, (relink, verdicts)


def case_only_a_refused_session_is_dead():
    dead = SessionDeadError("refresh_rejected")
    assert backend.session_dead(dead) and account_health.is_session_dead_error(dead) == "session_expired"
    assert backend.http_error(dead) == (401, {"detail": {"error": "reauth_required",
                                                         "message": "Reconnect LoyalFans"}}, {})
    for status in (401, 403, 404, 429, 500, 501, 502, 503):
        e = LoyalFansAPIError("synthetic", status_code=status)
        assert not backend.session_dead(e) and account_health.is_session_dead_error(e) is None, status
        assert backend.http_error(e)[0] == (502 if status == 401 else status), status
    for e in (SessionFileError("file", "missing"), proxies.NoProxyRefused(AID, "test"), TimeoutError()):
        assert not backend.session_dead(e) and account_health.is_session_dead_error(e) is None, repr(e)


def case_a_send_refused_by_a_dead_session_is_dead_and_any_other_refused_send_is_not():
    def refused(cause):
        with nothing_sent():
            raise cause

    dead = _raised(lambda: refused(SessionDeadError("refresh_rejected")))
    assert type(dead) is LoyalFansNotSent and backend.session_dead(dead)
    assert account_health.is_session_dead_error(dead) == "session_expired"
    assert backend.http_error(dead)[0] == 401
    for cause in (LoyalFansAPIError("synthetic", status_code=401), SessionFileError("file", "missing"), TimeoutError()):
        e = _raised(lambda c=cause: refused(c))
        assert not backend.session_dead(e) and account_health.is_session_dead_error(e) is None, repr(cause)
        assert backend.http_error(e)[0] == 502, repr(cause)


async def _reconciled(aid: str) -> bool:
    evicted = []
    with _patched(server, _invalidate_client=evicted.append, _do_stop_account_pump=lambda _a: None,
                  _start_account_pump=lambda _a: None, _stop_account_pump=lambda _a: None):
        await server._reconcile_pumps()
    return evicted == [aid]


async def case_our_own_refresh_keeps_the_pump_and_a_relink_restarts_it():
    fresh = _token("fresh")
    with _world(), _site(**{REFRESH: (200, {"success": True, "token": fresh})}):
        path = _linked(token=_token("low", hours=11))
        client = backend.get_client(AID)
        run = type("Run", (), {"session": server._session_stamp(AID), "due": None, "restarts": 0})()
        with _patched(server, _pump_runs={AID: run}):
            client.me()
            assert json.loads(path.read_text())["token"] == fresh
            assert run.session != server._session_stamp(AID), "the refresh did not touch the file"
            assert await _reconciled(AID) is False, "our own refresh restarted the pump"
            assert run.session == server._session_stamp(AID)
            _linked(token=_token("relinked"))
            assert await _reconciled(AID) is True, "a relink left the old client polling"


def case_a_refresh_from_before_a_relink_is_thrown_away():
    relinked = _token("relinked")
    with _world():
        path = _linked(token=_token("low", hours=11))

        def relink_meanwhile(_request):
            _linked(token=relinked)
            return 200, {"success": True, "token": _token("late")}

        with _site(**{REFRESH: relink_meanwhile}) as site:
            backend.get_client(AID).me()
            assert json.loads(path.read_text())["token"] == relinked
            assert site.bearers() == [relinked], "the old login's token was used after the relink"


def case_only_plain_text_may_be_scheduled():
    check = platforms.LOYALFANS.backend.check_sendable
    check(price=0, media_files=[], previews=None)
    for asked in ({"price": 5}, {"media_files": [1]}, {"previews": [1]}):
        e = _raised(lambda a=asked: check(**a))
        assert isinstance(e, backend.APIError) and e.status_code == 501, asked
        assert e.reason == f"platform_lacks:{next(iter(asked))}", e.reason
        assert platforms.pre_send_refused(e)


def case_a_proof_asks_who_it_is_then_reads_the_inbox_and_keeps_no_private_field():
    with _world() as adir, _site() as site:
        me, proven = backend.prove({"token": TOKEN, "user_agent": UA})
        assert site.calls() == [ME, INBOX] and set(site.bearers(ME) + site.bearers(INBOX)) == {TOKEN}
        assert me == {"id": AID, "name": "Synthetic Creator", "username": SLUG, "user_type": "model"}, me
        assert proven == {"token": TOKEN, "user_agent": UA, "uid": AID, "slug": SLUG}, proven
        assert list(adir.iterdir()) == []


def case_a_failed_proof_writes_nothing_refreshes_nothing_and_repeats_no_token():
    lines: list[str] = []
    grab = logging.Handler()
    grab.emit = lambda record: lines.append(record.getMessage())
    logging.getLogger("of-relay").addHandler(grab)
    try:
        for routes in ({ME: EXPIRED}, {ME: INVALID}, {ME: (403, {})}, {ME: (200, {"response": {}})},
                       {ME: _identity(AID, "user")}, {INBOX: (403, {})}, {INBOX: (200, {})}):
            with _world() as adir, _site(**routes) as site:
                e = _raised(lambda: backend.prove({"token": TOKEN, "user_agent": UA}))
                assert type(e) is backend.SessionRefused, (routes, repr(e))
                assert TOKEN not in str(e) and TOKEN not in "".join(lines)
                assert REFRESH not in site.calls(), routes
                assert list(adir.iterdir()) == [], routes
    finally:
        logging.getLogger("of-relay").removeHandler(grab)


def case_the_name_a_site_gives_is_a_short_line_or_nothing():
    for given, kept in (("  Made\nUp ", "Made Up"), ("x" * 5000, "x" * 80), ({"a": 1}, "Fallback"), (None, "Fallback")):
        status, body = _identity(AID)
        body["response"]["user"].update(display_name=given, name="Fallback")
        with _world(), _site(**{ME: (status, body)}):
            assert backend.prove(_blob())[0]["name"] == kept, str(given)[:20]


def case_a_fan_account_is_told_so_and_its_inbox_is_never_read():
    with _world(), _site(**{ME: _identity(AID, "user")}) as site:
        assert "fan account" in str(_raised(lambda: backend.prove({"token": TOKEN, "user_agent": UA})))
        assert site.calls() == [ME]


def case_a_creator_linked_under_another_platform_is_refused_by_proof_and_by_save():
    with _world() as adir, _site():
        accounts.save_meta(AID, {"id": AID, "nickname": "elsewhere", "platform": "fansly"})
        before = accounts.load_meta(AID)
        for fn in (lambda: backend.prove({"token": TOKEN, "user_agent": UA}), _linked):
            assert isinstance(_raised(fn), accounts.PlatformCollision)
        assert accounts.load_meta(AID) == before and not any(adir.rglob(backend.SESSION_FILENAME))


def case_save_refuses_a_proof_of_someone_else():
    with _world() as adir:
        e = _raised(lambda: backend.save(_blob(), {"id": OTHER}, nickname=None, make_active=True))
        assert isinstance(e, backend.SessionRefused) and not any(adir.rglob(backend.SESSION_FILENAME))


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else b"" for p in root.rglob("*")}


def case_an_id_no_creator_has_is_refused_before_anything_is_written():
    admitted = []
    for uid, ok in (("admin", False), ("a" * 39, False), ("a" * 40, True), ("a" * 128, True)):
        with _world() as root, _site(**{ME: _identity(uid)}), \
                _patched(accounts, ensure_platform=lambda aid, _key: admitted.append(aid)):
            blob = _blob(uid)
            for step in (lambda b=blob: backend.creator_of(b, {}), lambda b=blob: backend.prove(b),
                         lambda b=blob, u=uid: backend.save(b, {"id": u, "name": "Made Up"}, nickname=None,
                                                            make_active=False)):
                if ok:
                    step()
                else:
                    assert isinstance(_raised(step), backend.SessionRefused), uid
            assert (uid in admitted) is ok and accounts.is_account(uid) is ok, (uid, admitted)
            assert ok or list(root.iterdir()) == [], uid


def case_a_save_that_fails_leaves_what_was_there():
    def broken(*_a, **_k):
        raise OSError("fixture: disk full")

    failures = ((backend.loyalfans_session, "write_atomic"), (accounts, "upsert_account"))
    for linked in (False, True):
        for obj, name in failures:
            with _world() as root:
                if linked:
                    backend.save(_blob(), {"id": AID, "name": "Synthetic Creator"}, nickname="Kept nick",
                                 make_active=False)
                before = _tree(root)
                with _patched(obj, **{name: broken}):
                    _raised(lambda: backend.save(_blob(token=_token("new")), {"id": AID, "name": "Renamed"},
                                                 nickname="Other nick", make_active=False))
                assert _tree(root) == before, (linked, name, sorted(_tree(root)))
                assert accounts.is_account(AID) is linked


def case_a_failing_save_never_undoes_another_save_of_the_same_creator():
    real, second_done, second = backend.loyalfans_session.write_atomic, threading.Event(), []

    def save(jti: str):
        backend.save(_blob(token=_token(jti)), {"id": AID, "name": jti}, nickname=None, make_active=False)

    def write(*a, **k):
        if second:
            return real(*a, **k)
        second.append(threading.Thread(target=lambda: (save("second"), second_done.set())))
        second[0].start()
        second_done.wait(0.5)
        raise OSError("fixture: disk full")

    with _world() as root, _patched(backend.loyalfans_session, write_atomic=write):
        assert isinstance(_raised(lambda: save("first")), backend.loyalfans_session.LoyalFansAPIError)
        second[0].join(5)
        assert second_done.is_set() and accounts.is_account(AID)
        assert accounts.load_meta(AID)["name"] == "second" and (root / AID / backend.SESSION_FILENAME).exists()


def case_save_writes_a_private_file_the_registry_row_and_the_name():
    with _world() as adir:
        path = backend.save({**_blob(), "password": "synthetic"}, {"id": AID, "name": "Synthetic Creator"},
                            nickname=None, make_active=True)
        assert path == adir / AID / "loyalfans_session.json" and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert "synthetic\"" not in path.read_text() and "password" not in path.read_text()
        meta = accounts.load_meta(AID)
        assert (meta["platform"], meta["nickname"]) == (KEY, "Synthetic Creator"), meta
        assert accounts.get_active_account_id() == AID
        assert not [p for p in path.parent.iterdir() if p.name.startswith(".")]


if __name__ == "__main__":
    os.umask(0o022)
    _harness.run()
