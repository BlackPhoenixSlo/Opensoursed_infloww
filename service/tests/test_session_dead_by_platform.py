#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import base64  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

import requests  # noqa: E402
from curl_cffi import requests as curl  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="session_dead_by_platform_")
ROOT = Path(_TMP.name)
account_registry.SESSIONS_DIR = ROOT
account_registry.ACCOUNTS_DIR = ROOT / "accounts"
account_registry.ACTIVE_FILE = ROOT / "active.json"
account_registry.MIGRATED_MARKER = ROOT / ".migrated"
account_registry.ACCOUNTS_DIR.mkdir()

_harness.make_client()
import account_health  # noqa: E402
import automation_executor as ax  # noqa: E402
import fansly_backend  # noqa: E402
import fanvue_backend  # noqa: E402
import mass_broadcast_cache  # noqa: E402
import of_ws  # noqa: E402
import privacy_backend  # noqa: E402
import purchase_poll  # noqa: E402
import server  # noqa: E402
import transaction_ingest  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402
from fanvue_client import FanvueAuthDead  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from of_ws import SessionDead  # noqa: E402

FAN, GROUP = "900000000000000002", "900000000000000101"
ME = "/api/v1/account/me"
SEND = "/api/v1/message"
RECONNECT = {"detail": {"error": "reauth_required", "message": "Reconnect Fansly"}}
REFUSED = b'{"success":false,"error":{"code":1,"details":"unauthorized"}}'
OWNER_ID = uuid.uuid4().hex
_ids = iter(range(900000000000000001, 900000000000001000))


async def _seed_owner() -> None:
    async with get_session() as s:
        s.add(User(id=OWNER_ID, username="owner_dead", password="pw"))


asyncio.run(_seed_owner())
C = TestClient(server.app)
assert C.post("/auth/login", json={"username": "owner_dead", "password": "pw"}).status_code == 200


def _response(status: int, body: bytes = REFUSED) -> requests.Response:
    r = requests.Response()
    r.status_code, r._content = status, body
    return r


def _me_ok(aid: str) -> requests.Response:
    return _response(200, json.dumps({"success": True, "response": {"account": {
        "id": aid, "username": "fixture", "displayName": "Fixture"}}}).encode())


class _Wire:
    def __init__(self, answer):
        self.answer, self.calls, self.lock = answer, [], threading.Lock()

    def __call__(self, http, request, **_kw):
        path = urlsplit(request.url).path
        with self.lock:
            self.calls.append((request.method, path))
        out = self.answer(http, path)
        if isinstance(out, Exception):
            raise out
        return out

    def count(self, path: str, method: str = "GET") -> int:
        return self.calls.count((method, path))


@contextmanager
def _fansly(answer):
    wire = _Wire(answer)
    with patch.object(requests.Session, "send", lambda http, request, **kw: wire(http, request, **kw)):
        yield wire


def _link(aid: str) -> None:
    async def go():
        async with get_session() as s:
            await s.merge(Account(id=aid))
        async with get_session() as s:
            await s.merge(UserAccount(user_id=OWNER_ID, account_id=aid))
    asyncio.run(go())


def _save_fansly(aid: str, token: str) -> None:
    fansly_backend.save(fansly_backend.session_blob(
        token=token, session_id="s", account_id=aid, device_id="d", user_agent="UA"),
        {"id": aid, "name": "Fixture"}, nickname=None, make_active=False)
    server._invalidate_client(aid)


def _new_fansly() -> str:
    aid = str(next(_ids))
    _save_fansly(aid, "first")
    _link(aid)
    fansly_backend.get_client(aid)._remember_group(FAN, GROUP)
    return aid


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def _save_privacy(aid: str, sig: str) -> None:
    now = int(time.time())
    token = f"{_b64({'alg': 'HS256'})}.{_b64({'uid': int(aid), 'iat': now, 'exp': now + 21600})}.{sig}"
    privacy_backend.save({"token": token}, {"id": int(aid), "name": "Fixture"}, nickname=None, make_active=False)
    server._invalidate_client(aid)


def _dead(aid: str) -> str | None:
    async def go():
        row = (await account_health.dead_session_map()).get(aid)
        return row.reason if row else None
    return asyncio.run(go())


def _read(aid: str):
    return C.get("/api/of/v2/chats?limit=7", headers={"X-Account-Id": aid})


def _send(aid: str):
    return C.post(f"/api/of/v2/chats/{FAN}/messages", json={"text": "hi"},
                  headers={"X-Account-Id": aid, "X-Op-Id": uuid.uuid4().hex})


def _tick(aid: str) -> dict:
    return asyncio.run(ax.run_once(aid, "scheduled_send", payload={
        "fan_id": int(FAN), "text": "hi", "send_purpose": "manual", "send_anchor": uuid.uuid4().hex}))


def _all_401(_http, _path):
    return _response(401)


def case_a_confirmed_401_on_a_read_marks_dead_and_says_reconnect():
    aid = _new_fansly()
    with _fansly(_all_401) as wire:
        r = _read(aid)
    assert (r.status_code, r.json()) == (401, RECONNECT), (r.status_code, r.text)
    assert wire.count(ME) == 1, wire.calls
    assert _dead(aid) == "session_expired", _dead(aid)


def case_a_confirmed_401_on_a_send_marks_dead_and_posts_once():
    aid = _new_fansly()
    with _fansly(_all_401) as wire:
        r = _send(aid)
    assert (r.status_code, r.json()) == (401, RECONNECT), (r.status_code, r.text)
    assert wire.count(SEND, "POST") == 1 and wire.count(ME) == 1, wire.calls
    assert _dead(aid) == "session_expired", _dead(aid)


def case_a_confirmed_401_in_an_automation_pauses_the_next_run():
    aid = _new_fansly()
    with _fansly(_all_401) as wire:
        first = _tick(aid)
        assert wire.count(SEND, "POST") == 1, (first, wire.calls)
        assert first["status"] == "error" and wire.count(ME) == 1, (first, wire.calls)
        assert "Reconnect Fansly" in first["error"] and "FanslyAPIError" not in first["error"], first
        assert _dead(aid) == "session_expired", _dead(aid)
        assert _tick(aid) == {"status": "skipped", "reason": "session_unlinked"}
        assert wire.count(SEND, "POST") == 1, wire.calls


def case_an_identity_read_that_is_not_refused_marks_nothing():
    for answer in (_me_ok, lambda _aid: requests.exceptions.ReadTimeout("slow"), lambda _aid: _response(503),
                   lambda _aid: _response(403, b"<html>Forbidden</html>"), lambda _aid: _response(429)):
        for call in (_read, _send):
            aid = _new_fansly()
            with _fansly(lambda _http, path, aid=aid, answer=answer: answer(aid) if path == ME else _response(401)) as wire:
                r = call(aid)
            assert wire.count(ME) == 1, wire.calls
            assert r.status_code == 502 and "reauth_required" not in r.text, (r.status_code, r.text)
            assert wire.count(SEND, "POST") == (call is _send), wire.calls
            assert _dead(aid) is None, _dead(aid)


def case_a_403_envelope_on_the_identity_read_confirms():
    aid = _new_fansly()
    with _fansly(lambda _http, path: _response(403 if path == ME else 401)):
        r = _read(aid)
    assert r.status_code == 401 and _dead(aid) == "session_expired", (r.status_code, r.text, _dead(aid))


def case_other_refusals_never_ask_who_we_are():
    for status in (403, 429, 500, 503):
        aid = _new_fansly()
        with _fansly(lambda _http, _path, status=status: _response(status)) as wire:
            r = _read(aid)
        assert wire.calls and wire.count(ME) == 0, wire.calls
        assert r.status_code == 502 and _dead(aid) is None, (status, r.status_code, r.text)


def case_mass_history_keeps_the_upstream_status_unless_the_session_is_dead():
    for status, code in ((403, 502), (401, 401)):
        aid = _new_fansly()
        with _fansly(lambda _http, _path, status=status: _response(status)):
            r = C.post(f"/admin/mass-messages/refresh?account_id={aid}", headers={"X-Account-Id": aid})
        assert r.status_code == code, (status, r.status_code, r.text)
        if status == 403:
            assert r.json()["detail"]["upstream_status"] == 403, r.text
            assert _dead(aid) is None
        else:
            assert r.json() == RECONNECT and _dead(aid) == "session_expired", (r.text, _dead(aid))


def _refresh_mass(aid: str, header: str | None = None):
    return C.post(f"/admin/mass-messages/refresh?account_id={aid}", headers={"X-Account-Id": header or aid})


def case_a_reconnect_while_the_answer_is_shaped_keeps_the_reconnect_answer():
    shape = fansly_backend.http_error
    for call in (_read, _refresh_mass):
        aid = _new_fansly()

        def then_reconnect(exc, aid=aid):
            hit = shape(exc)
            _save_fansly(aid, "second")
            return hit

        with _fansly(_all_401), patch.object(fansly_backend, "http_error", then_reconnect):
            r = call(aid)
        assert (r.status_code, r.json()) == (401, RECONNECT), (call.__name__, r.status_code, r.text)
        assert _dead(aid) is None, _dead(aid)


def case_the_creator_whose_client_was_refused_is_the_one_paused():
    refused, bystander = _new_fansly(), _new_fansly()
    server._invalidate_client(bystander)
    with _fansly(_all_401):
        r = _refresh_mass(refused, header=bystander)
    assert (r.status_code, r.json()) == (401, RECONNECT), (r.status_code, r.text)
    assert (_dead(refused), _dead(bystander)) == ("session_expired", None), (_dead(refused), _dead(bystander))


def case_saved_mass_history_does_not_hide_a_dead_session():
    for status, reason in ((403, None), (401, "session_expired")):
        aid = _new_fansly()
        mass_broadcast_cache.note_walk(aid, 30, 100, walked_at=datetime.utcnow(), has_more=False, incomplete=False)
        with _fansly(lambda _http, _path, status=status: _response(status)):
            r = _refresh_mass(aid)
        assert r.status_code == 200 and r.json()["incomplete"] is True, (r.status_code, r.text)
        assert _dead(aid) == reason, (status, _dead(aid))


def _rescrape(aid: str) -> str:
    r = C.post(f"/admin/messages/{aid}/{FAN}/rescrape-now", headers={"X-Account-Id": aid})
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()["status"]


def case_a_chat_refresh_says_expired_only_for_a_confirmed_401():
    aid = _new_fansly()
    with _fansly(_all_401) as wire:
        assert _rescrape(aid) == "session_expired", wire.calls
    assert wire.count(ME) and _dead(aid) == "session_expired", (wire.calls, _dead(aid))

    aid = _new_fansly()
    with _fansly(lambda _http, path: _me_ok(aid) if path == ME else _response(401)) as wire:
        assert _rescrape(aid) == "partial", wire.calls
    assert wire.count(ME) and _dead(aid) is None, (wire.calls, _dead(aid))

    aid = _new_fansly()

    def reconnect_first(_http, _path):
        _save_fansly(aid, "second")
        return _response(401)

    with _fansly(reconnect_first) as wire:
        assert _rescrape(aid) == "partial", wire.calls
    assert wire.calls and wire.count(ME) == 0 and _dead(aid) is None, (wire.calls, _dead(aid))


def case_an_onlyfans_chat_refresh_still_says_expired_on_a_plain_401():
    class Client:
        user_id = "10950009"

        def get_messages(self, *_a, **_kw):
            raise OFAPIError("401 nope", response=_response(401))

    _link("10950009")
    with patch.object(ax, "_make_client", lambda _aid: Client()):
        assert _rescrape("10950009") == "session_expired"
    assert _dead("10950009") is None


def case_the_revenue_lane_keeps_the_verdict_on_its_bare_error():
    import fansly_revenue

    for answer, reason in ((_all_401, "session_expired"), (lambda _http, _path: _response(403), None)):
        aid = _new_fansly()
        client = fansly_backend.get_client(aid)
        with _fansly(answer):
            try:
                asyncio.run(fansly_revenue.run_one_tick(aid))
                raise AssertionError("a refused feed did not raise")
            except fansly_backend.APIError as e:
                exc = e
        assert str(exc) in ("status=401", "status=403") and exc.response is None, exc
        assert exc.of_client is client and account_health.is_session_dead_error(exc) == reason, (exc, reason)


def case_ten_401s_at_once_make_one_identity_read():
    aid = _new_fansly()
    client = fansly_backend.get_client(aid)
    together = threading.Barrier(10)

    def answer(_http, path):
        if path == ME:
            time.sleep(0.2)
        else:
            together.wait(10)
        return _response(401)

    def one(_n):
        try:
            client.groups()
        except fansly_backend.APIError as e:
            return account_health.is_session_dead_error(e)

    with _fansly(answer) as wire, ThreadPoolExecutor(10) as pool:
        assert list(pool.map(one, range(10))) == ["session_expired"] * 10
    assert wire.count(ME) == 1, wire.calls


def case_a_replaced_fansly_client_cannot_kill_the_fresh_session():
    for reconnect_on in ("/api/v1/messaging/groups", ME):
        aid = _new_fansly()
        old = fansly_backend.get_client(aid)
        fresh = []

        def answer(_http, path, aid=aid, reconnect_on=reconnect_on, fresh=fresh):
            if path == reconnect_on and not fresh:
                _save_fansly(aid, "second")
                fresh.append(fansly_backend.get_client(aid))
            return _response(401)

        with _fansly(answer) as wire:
            r = _read(aid)
            assert fresh and fresh[0] is not old, wire.calls
            assert wire.count(ME) == (reconnect_on == ME), wire.calls
            assert "reauth_required" not in r.text and _dead(aid) is None, (r.status_code, r.text, _dead(aid))
            assert r.status_code == 409 and "session_changed" in r.text, (r.status_code, r.text)
            assert fansly_backend.get_client(aid) is fresh[0], "the old client's 401 evicted the fresh one"
            r = _read(aid)
        assert r.status_code == 401 and _dead(aid) == "session_expired", (r.status_code, r.text, _dead(aid))


def case_a_session_replaced_on_disk_outside_save_cannot_be_killed_by_the_old_client():
    aid = _new_fansly()
    client = fansly_backend.get_client(aid)
    with _fansly(_all_401):
        try:
            client.groups()
        except fansly_backend.APIError as e:
            exc = e
    assert fansly_backend.session_dead_reason(exc) == "session_expired"
    path = fansly_backend.session_path(aid)
    path.write_text(json.dumps({**json.loads(path.read_text()), "token": "second"}))
    assert fansly_backend.session_dead_reason(exc) is None
    assert fansly_backend.http_error(exc)[0] == 409, fansly_backend.http_error(exc)
    assert asyncio.run(account_health.mark_session_dead(
        aid, "session_expired", current=account_health.still_current(exc))) is False
    assert _dead(aid) is None, _dead(aid)


def case_an_odd_401_body_still_reaches_the_identity_check():
    for body in (b'{"error":"Unauthorized"}', b'[]'):
        client = fansly_backend.get_client(_new_fansly())
        with _fansly(lambda _http, _path, body=body: _response(401, body)) as wire:
            try:
                client.groups()
                raise AssertionError("a 401 returned cleanly")
            except fansly_backend.APIError as e:
                assert e.session_refused and wire.count(ME) == 1, (body, e, wire.calls)


def case_a_401_without_a_client_never_raises_in_the_verdict():
    exc = fansly_backend.APIError("GET /x: 401", _response(401))
    exc.session_refused = True
    assert fansly_backend.session_dead_reason(exc) == "session_expired"


def case_a_reconnect_before_the_mark_is_written_wins():
    aid = _new_fansly()
    client = fansly_backend.get_client(aid)
    with _fansly(_all_401):
        try:
            client.groups()
        except fansly_backend.APIError as e:
            exc = e
    reason, current = account_health.is_session_dead_error(exc), account_health.still_current(exc)
    assert reason == "session_expired", reason
    _save_fansly(aid, "second")
    assert asyncio.run(account_health.mark_session_dead(aid, reason, current=current)) is False
    assert _dead(aid) is None, _dead(aid)


def case_a_replaced_privacy_client_cannot_kill_the_fresh_session():
    aid = "10950001"
    _save_privacy(aid, "first")
    _link(aid)
    old = privacy_backend.get_client(aid)
    fresh = []

    class Unauthorized:
        status_code, text, headers = 401, "", {}

    def answer(_http, _method, _url, *_a, **_kw):
        if not fresh:
            _save_privacy(aid, "second")
            fresh.append(privacy_backend.get_client(aid))
        return Unauthorized()

    with patch.object(curl.Session, "request", answer):
        r = C.get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
        assert fresh and fresh[0] is not old
        assert "reauth_required" not in r.text and _dead(aid) is None, (r.status_code, r.text, _dead(aid))
        assert privacy_backend.get_client(aid) is fresh[0], "the old client's 401 evicted the fresh one"
        r = C.get("/api/of/v2/users/me", headers={"X-Account-Id": aid})
    assert r.status_code == 401 and _dead(aid) == "session_expired", (r.status_code, r.text, _dead(aid))


def case_the_socket_asks_through_the_same_function():
    import fansly_client
    import fansly_ws

    assert fansly_ws.session_refused is fansly_client.session_refused
    aid = _new_fansly()

    async def refused():
        client = fansly_backend.get_client(aid)
        try:
            await fansly_backend.ws(client)._confirm_auth_failure()
        except SessionDead as e:
            return e

    with _fansly(_all_401) as wire:
        dead = asyncio.run(refused())
    assert dead is not None and dead.reason == "session_expired" and dead.current(), dead
    assert wire.count(ME) == 1, wire.calls
    _save_fansly(aid, "second")
    assert not dead.current(), "a socket on the old session may still kill the fresh one"


def case_a_socket_on_a_session_replaced_on_disk_cannot_kill_it():
    aid = _new_fansly()
    client = fansly_backend.get_client(aid)

    async def refused():
        try:
            await fansly_backend.ws(client)._confirm_auth_failure()
        except SessionDead as e:
            return e

    with _fansly(_all_401):
        dead = asyncio.run(refused())
    assert dead is not None and dead.current(), dead
    path = fansly_backend.session_path(aid)
    path.write_text(json.dumps({**json.loads(path.read_text()), "token": "second"}))
    assert not dead.current(), "a socket on the old token may still kill the session on disk"

    class Socket:
        def __init__(self, _client):
            pass

        async def events(self):
            raise dead
            yield

    with patch.object(fansly_backend, "ws", Socket):
        asyncio.run(server._ws_pump_for_account(aid))
    assert _dead(aid) is None, _dead(aid)


def case_a_retired_sockets_verdict_does_not_evict_the_fresh_client():
    aid = _new_fansly()
    old, fresh = fansly_backend.get_client(aid), []

    class Socket:
        def __init__(self, client):
            self.client = client

        async def events(self):
            _save_fansly(aid, "second")
            fresh.append(fansly_backend.get_client(aid))
            raise SessionDead("session_expired", lambda: fansly_backend._current(self.client))
            yield

    with patch.object(fansly_backend, "ws", Socket):
        asyncio.run(server._ws_pump_for_account(aid))
    assert fresh[0] is not old
    assert fansly_backend.get_client(aid) is fresh[0], "the old socket's verdict evicted the fresh client"
    assert _dead(aid) is None, _dead(aid)


class _Login:
    def __init__(self):
        self.refuse = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        pass

    async def send(self, _raw):
        pass

    async def recv(self):
        await self.refuse.wait()
        return '{"t":0,"d":"{}"}'


async def _until(what: str, ready) -> None:
    for _ in range(500):
        if ready():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(what)


@contextmanager
def _logins():
    sockets = []

    def connect(*_a, **_kw):
        sockets.append(_Login())
        return sockets[-1]

    with patch("fansly_ws.websockets.connect", connect), patch("fansly_ws.RECONNECT_MIN_S", 0.01), \
            patch.object(server.pump_reconcile, "normal_end_pause", lambda *_a: 0.01):
        yield sockets


async def _rest_death(aid: str) -> None:
    try:
        await asyncio.to_thread(fansly_backend.get_client(aid).purchases)
    except fansly_backend.APIError as e:
        assert await server.flag_dead_session(aid, e, via="test", client=None)
    assert await account_health.is_session_dead(aid)


def case_a_death_seen_by_rest_first_still_parks_the_pump():
    aid = _new_fansly()

    async def go():
        with _logins() as sockets, _fansly(_all_401):
            pump = asyncio.create_task(server._ws_pump_for_account(aid))
            try:
                await _until("the first login", lambda: sockets)
                await _rest_death(aid)
                sockets[0].refuse.set()
                await _until("the pump to log in on a fresh client", lambda: len(sockets) == 2)
                sockets[1].refuse.set()
                done, _ = await asyncio.wait({pump}, timeout=3)
                assert done and pump.result() is True, f"the pump never parked ({len(sockets)} logins)"
                assert len(sockets) == 2, len(sockets)
            finally:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)

    asyncio.run(go())
    assert _dead(aid) == "session_expired", _dead(aid)


def case_a_cleared_flag_leaves_the_pump_on_a_client_that_works():
    aid = _new_fansly()
    old = fansly_backend.get_client(aid)
    alive = []

    async def go():
        with _logins() as sockets, _fansly(lambda _http, _path: _me_ok(aid) if alive else _response(401)):
            pump = asyncio.create_task(server._ws_pump_for_account(aid))
            try:
                await _until("the first login", lambda: sockets)
                await _rest_death(aid)
                alive.append(True)
                assert await account_health.clear_session_dead(aid)
                await _until("the pump to leave the evicted client", lambda: len(sockets) == 2)
                live = of_ws._LIVE_PUMPS[aid].client
                assert live is fansly_backend.get_client(aid) is not old, live
                live._remember_group(FAN, GROUP)
                assert await of_ws.emit_typing(aid, int(FAN)), "typing failed on the live socket"
            finally:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)

    asyncio.run(go())


def case_a_scheduled_revenue_tick_flags_a_confirmed_death_and_the_next_one_stays_home():
    real = account_registry.list_accounts
    for tick in (transaction_ingest.supervisor_cycle, purchase_poll.poll_now):
        for answer, reason in (
            (lambda _aid, _path: _response(401), "session_expired"),
            (lambda aid, path: _me_ok(aid) if path == ME else _response(401), None),
            (lambda aid, _path: _save_fansly(aid, "second") or _response(401), None),
        ):
            aid = _new_fansly()

            async def go(aid=aid, tick=tick):
                await (tick(aid) if tick is purchase_poll.poll_now else tick())

            with patch.object(account_registry, "list_accounts", lambda aid=aid: [m for m in real() if m["id"] == aid]), \
                    _fansly(lambda _http, path, aid=aid, answer=answer: answer(aid, path)) as wire:
                asyncio.run(go())
                assert wire.calls, "the tick read nothing"
                assert _dead(aid) == reason, (tick.__name__, wire.calls, _dead(aid))
                if reason:
                    before = len(wire.calls)
                    asyncio.run(go())
                    assert len(wire.calls) == before, wire.calls[before:]


def case_a_privacy_socket_hands_on_its_freshness_check():
    from privacy_ws import PrivacyWebSocket

    aid = "10950002"
    _save_privacy(aid, "first")
    client = privacy_backend.get_client(aid)
    fresh = [True]

    class Refused(Exception):
        status_code = 401

    def connect(*_a, **_kw):
        raise Refused

    async def no_wait(_delay):
        pass

    async def dead():
        try:
            async for _ in PrivacyWebSocket(client, connect=connect, sleep=no_wait, is_current=lambda: fresh[0]).events():
                pass
        except SessionDead as e:
            return e

    e = asyncio.run(dead())
    assert e is not None and e.reason == "session_expired" and e.current is not None, repr(e)
    assert e.current()
    fresh[0] = False
    assert not e.current()
    client.session.token, fresh[0] = "", True
    e = asyncio.run(dead())
    assert e.reason == "no_token" and e.current is not None and e.current(), repr(e)


def case_fanvue_and_onlyfans_verdicts_are_unchanged():
    reason = account_health.is_session_dead_error
    assert reason(FanvueAuthDead("GET", "/users/me", 401, "invalid_grant")) == "invalid_grant"
    assert reason(FanvueAuthDead("GET", "/users/me", 401)) == "reauth_required"
    assert reason(fanvue_backend.APIError("GET", "/users/me", 401)) is None
    assert reason(OFAPIError("400 Wrong user")) == "wrong_user"
    assert reason(OFAPIError("401 nope")) is None
    assert reason(FileNotFoundError("no captured session")) == "no_session"


if __name__ == "__main__":
    _harness.run()
