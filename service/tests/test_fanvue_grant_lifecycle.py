#!/usr/bin/env python3
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_grant_lifecycle_")
_K1 = "test-k1:" + base64.urlsafe_b64encode(b"g" * 32).decode().rstrip("=")
os.environ["FANVUE_TOKEN_KEY"] = _K1

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import account_health  # noqa: E402
import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import notifications_api  # noqa: E402
import secrets_store  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountHealth, User, UserAccount  # noqa: E402

_FANVUE_DIR = Path(__file__).resolve().parents[2] / "fanvue"
sys.path.insert(0, str(_FANVUE_DIR))
import fanvue_grant  # noqa: E402
import fanvue_client  # noqa: E402
from fake_fanvue import FakeFanvue  # noqa: E402
from fanvue_client import (FanvueAppConfigError, FanvueAuthDead, FanvueClient, FanvueGrantBusy,  # noqa: E402
                           FanvueRateLimited, FanvueUnavailable, FanvueUnreachable)
from fanvue_grant import GrantStore, TokenKeyLost  # noqa: E402

FAKE = FakeFanvue.seeded()
A = sorted(FAKE.creators)[0]
X, Y, Z, W, U, V = (f"00000000-0000-4000-8000-0000000026{x}" for x in ("0a", "0b", "0c", "0d", "0e", "0f"))
for _aid, _handle in ((X, "del_dee"), (Y, "rest_ray"), (Z, "probe_pia"), (W, "health_hal"), (U, "kept_kai"),
                      (V, "first_fay")):
    FAKE.add_creator(_aid, _handle, _handle, f"{_handle}@example.invalid")
_REDIRECT = "https://relay.example.invalid/admin/fanvue/oauth/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
KEYS = (FAKE.client_id, FAKE.client_secret)
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})


def _consented(creator: str = A, **extra) -> dict:
    verifier = "v" * 43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    r = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                 data={"grant_type": "authorization_code", "redirect_uri": _REDIRECT,
                                       "code": FAKE.consent(creator, challenge, _REDIRECT), "code_verifier": verifier})
    assert r.status_code == 200, r.status_code
    return {**r.json(), **extra}


def _link(creator: str) -> Path:
    me = {"uuid": creator, "handle": FAKE.creators[creator].handle}
    return fanvue_backend.save(_consented(creator), me, client_id=FAKE.client_id, make_active=False)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_grant_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in (X, Y, Z, W, U))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in (X, Y, Z, W, U)])

asyncio.run(_seed())
for _aid in (X, Y, Z, W, U):
    _link(_aid)
HTTP = _harness.make_client().__enter__()
assert HTTP.post("/auth/login", json={"username": "fanvue_grant_owner", "password": "pw"}).status_code == 200


class _Wall:
    def __init__(self) -> None:
        self.t = time.time()

    def __call__(self) -> float:
        return self.t


class _Wire:
    def __init__(self, on_token=None, on_api=None) -> None:
        self.inner, self.on_token, self.on_api = FAKE.transport(), on_token, on_api
        self.presented: list[str] = []
        self.redirects: list[object] = []

    def request(self, method: str, url: str, **kw):
        if url.endswith("/oauth2/token"):
            self.presented.append((kw.get("data") or {}).get("refresh_token"))
            self.redirects.append(kw.get("allow_redirects"))
            if self.on_token is not None:
                return self.on_token(lambda: self.inner.request(method, url, **kw))
        elif self.on_api is not None:
            self.on_api(kw)
        return self.inner.request(method, url, **kw)


_N = iter(range(10**6))


def _grant(tokens: dict | None = None, wall: _Wall | None = None) -> Path:
    path = Path(_TMP.name) / f"g{next(_N)}" / "fanvue_session.json"
    GrantStore(path, clock=wall or time.time).write_new(tokens or _consented(), FAKE.client_id, 1)
    return path


def _store(path: Path, wire=None, wall: _Wall | None = None, keys=KEYS, sleeps: list | None = None) -> GrantStore:
    return GrantStore(path, clock=wall or time.time, transport=wire or FAKE.transport(), app_keys=lambda: keys,
                      sleep=sleeps.append if sleeps is not None else lambda _s: None)


def _client(store: GrantStore, wire=None) -> FanvueClient:
    return FanvueClient(store, wire or FAKE.transport(), creator=f"lifecycle-{next(_N)}")


def _refreshes(rt: str) -> int:
    return sum(1 for m, p, body, _q in FAKE.calls
               if p == "/oauth2/token" and (body or {}).get("grant_type") == "refresh_token"
               and body.get("refresh_token") == rt)


def _on_disk(path: Path):
    return GrantStore(path).load()


def _raises(fn, error: type[Exception]) -> Exception:
    try:
        fn()
    except error as e:
        return e
    raise AssertionError(f"no {error.__name__}")


_CHILD = r"""
import hashlib, sys, requests
sys.path.insert(0, sys.argv[1])
from fanvue_grant import GrantStore

class Reply:
    def __init__(self, status, body):
        self.status_code, self._body, self.headers, self.content = status, body, {}, b"x"
    def json(self):
        return self._body

class Loop:
    def request(self, method, url, *, data=None, headers=None, timeout=None, **_kw):
        r = requests.post(sys.argv[3], json={"method": method, "url": url, "data": data, "headers": headers},
                          timeout=60)
        return Reply(r.status_code, r.json())

store = GrantStore(sys.argv[2], transport=Loop(), app_keys=lambda: (sys.argv[4], sys.argv[5]))
print(hashlib.sha256(store.lease().token.encode()).hexdigest(), flush=True)
"""


@contextlib.contextmanager
def _loopback(arrived: threading.Event, release: threading.Event):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            arrived.set()
            release.wait(30)
            r = FAKE.transport().request(call["method"], call["url"], data=call["data"], headers=call["headers"])
            body = json.dumps(r.json()).encode()
            self.send_response(r.status_code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()


_OBSERVER = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from fanvue_grant import GrantStore

class Spy:
    def request(self, *_a, **_kw):
        print("PRESENTED", flush=True)
        os._exit(0)

store = GrantStore(sys.argv[2], clock=lambda: float(sys.argv[3]), transport=Spy(),
                   app_keys=lambda: (sys.argv[4], sys.argv[5]))
try:
    store.lease()
    print("LEASED", flush=True)
except Exception as e:
    print(type(e).__name__, getattr(e, "code", None), flush=True)
"""


def _observe(path: Path, now: float) -> str:
    r = subprocess.run([sys.executable, "-c", _OBSERVER, str(_FANVUE_DIR), str(path), repr(now), *KEYS],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def case_two_threads_and_a_second_process_refresh_once_and_never_reuse_a_refresh_token():
    tokens = _consented(expires_in=0)
    path = _grant(tokens)
    arrived, release = threading.Event(), threading.Event()
    with _loopback(arrived, release) as url:
        child = subprocess.Popen([sys.executable, "-c", _CHILD, str(_FANVUE_DIR), str(path), url, *KEYS],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            assert arrived.wait(30), child.stderr.read() if child.poll() is not None else "child never refreshed"
            store, got = _store(path), []
            threads = [threading.Thread(target=lambda: got.append(store.lease().token)) for _ in range(2)]
            for t in threads:
                t.start()
            time.sleep(0.5)
            assert all(t.is_alive() for t in threads) and got == [], "a thread got past the child's file lock"
        finally:
            release.set()
            out, err = child.communicate(timeout=60)
        for t in threads:
            t.join(30)
    assert child.returncode == 0, err
    assert _refreshes(tokens["refresh_token"]) == 1, _refreshes(tokens["refresh_token"])
    disk = _on_disk(path).tokens
    assert {_sha(t) for t in got} == {out.strip()} == {_sha(disk.access_token)}, (len(got), out)
    assert disk.refresh_token != tokens["refresh_token"]
    reuse = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                     data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
    assert (reuse.status_code, reuse.json()) == (400, {"error": "invalid_grant"})
    assert _refreshes(tokens["refresh_token"]) == 2, "the probe above is the only second presentation"
    assert "inflight" not in json.loads(path.read_text()), "the committed grant kept its in-flight marker"


def case_a_second_thread_waits_on_the_first_threads_refresh_instead_of_posting():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    arrived, release = threading.Event(), threading.Event()

    def gate(forward):
        arrived.set()
        release.wait(30)
        return forward()

    wire = _Wire(on_token=gate)
    store, got = _store(path, wire, wall), []
    wall.t += 3600
    first = threading.Thread(target=lambda: got.append(store.lease().token))
    first.start()
    assert arrived.wait(10)
    second = threading.Thread(target=lambda: got.append(_store(path, wire, wall).lease().token))
    second.start()
    time.sleep(0.3)
    assert second.is_alive(), "the second thread did not wait on the grant lock"
    release.set()
    first.join(10), second.join(10)
    assert wire.presented == [tokens["refresh_token"]], len(wire.presented)
    assert wire.redirects == [False], wire.redirects
    assert len(set(got)) == 1 and got[0] == _on_disk(path).tokens.access_token


def _lose(after_fake: bool, times: int, error: Exception | None = None):
    lost = {"n": 0}

    def on_token(forward):
        if lost["n"] < times:
            lost["n"] += 1
            if after_fake:
                forward()
            raise error or requests.ReadTimeout("reply lost")
        return forward()
    return on_token


def case_a_lost_refresh_reply_re_presents_the_same_token_once():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    wire, sleeps = _Wire(on_token=_lose(after_fake=False, times=1)), []
    store = _store(path, wire, wall, sleeps=sleeps)
    wall.t += 3600
    assert _client(store).request("GET", "/v1/users/me")["uuid"] == A
    assert wire.presented == [tokens["refresh_token"]] * 2, len(wire.presented)
    assert sleeps == [fanvue_grant.RESEND_PAUSE_S], "the re-present did not wait for a late first request to settle"
    assert _refreshes(tokens["refresh_token"]) == 1
    assert _on_disk(path).tokens.refresh_token != tokens["refresh_token"]


def case_invalid_grant_on_the_re_presented_token_is_a_dead_grant():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    wire = _Wire(on_token=_lose(after_fake=True, times=1))
    store = _store(path, wire, wall)
    wall.t += 3600
    dead = _raises(store.lease, FanvueAuthDead)
    assert dead.code == "invalid_grant", dead.code
    assert wire.presented == [tokens["refresh_token"]] * 2, len(wire.presented)
    assert _on_disk(path).dead_at is not None and "inflight" in json.loads(path.read_text())
    assert account_health.is_session_dead_error(dead) == "invalid_grant"
    n = len(wire.presented)
    assert _raises(_store(path, wire, wall).lease, FanvueAuthDead).code == "grant_dead"
    assert len(wire.presented) == n, "a dead grant presented its refresh token again"


def case_a_second_lost_reply_backs_off_and_never_kills_the_grant():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    wire = _Wire(on_token=_lose(after_fake=False, times=2))
    wall.t += 3600
    busy = _raises(_store(path, wire, wall).lease, FanvueGrantBusy)
    assert busy.code == "refresh_retrying" and account_health.is_session_dead_error(busy) is None, busy.code
    assert wire.presented == [tokens["refresh_token"]] * 2 and _on_disk(path).dead_at is None
    mark = json.loads(path.read_text())["inflight"]
    assert mark["sent"] == 2 and mark["due"] == wall.t + 20, mark
    assert _raises(_store(path, wire, wall).lease, FanvueGrantBusy).code == "refresh_retrying"
    assert len(wire.presented) == 2, "a store presented before the backoff was due"
    wall.t += 20
    assert _store(path, wire, wall).lease().token and len(wire.presented) == 3
    assert "inflight" not in json.loads(path.read_text()) and _refreshes(tokens["refresh_token"]) == 1


def _ssl(err: Exception) -> Exception:
    import urllib3.exceptions
    return requests.exceptions.SSLError(urllib3.exceptions.MaxRetryError(
        None, "https://auth.fanvue.com/oauth2/token", urllib3.exceptions.SSLError(err)))


def case_a_request_that_never_left_spends_nothing_and_the_next_call_refreshes():
    import ssl
    for error in (requests.ConnectTimeout("never reached"), requests.exceptions.ProxyError("CONNECT refused"),
                  _ssl(ssl.SSLCertVerificationError(1, "certificate verify failed")),
                  _ssl(ssl.SSLError(1, "[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] sslv3 alert handshake failure"))):
        tokens, wall = _consented(), _Wall()
        path = _grant(tokens, wall)
        wire = _Wire(on_token=_lose(after_fake=False, times=1, error=error))
        store = _store(path, wire, wall)
        wall.t += 3600
        assert _raises(store.lease, FanvueUnreachable).code == "fanvue_unreachable", repr(error)
        assert wire.presented == [tokens["refresh_token"]] and _on_disk(path).dead_at is None
        assert "inflight" not in json.loads(path.read_text()), f"{error!r} kept its marker"
        assert store.lease().token != tokens["access_token"] and _refreshes(tokens["refresh_token"]) == 1
    for error in (requests.exceptions.ChunkedEncodingError("cut mid-reply"), _ssl(ssl.SSLError(1, "EOF in reply")),
                  requests.RequestException("anything else")):
        tokens, wall = _consented(), _Wall()
        path = _grant(tokens, wall)
        wire = _Wire(on_token=_lose(after_fake=False, times=1, error=error))
        wall.t += 3600
        assert _store(path, wire, wall).lease().token, repr(error)
        assert len(wire.presented) == 2, f"{error!r} was not treated as a lost reply"


class _Reply:
    def __init__(self, body: dict, status: int = 200) -> None:
        self.status_code, self._body, self.headers, self.content = status, body, {}, b"x"

    def json(self) -> dict:
        return self._body


def case_a_malformed_refresh_answer_is_never_saved_and_counts_as_a_lost_reply():
    for name, bad in (("no access token", lambda rt: {"refresh_token": "fresh-rt", "expires_in": 3600}),
                      ("no expiry", lambda rt: {"access_token": "bad-at", "refresh_token": "fresh-rt"}),
                      ("empty refresh token", lambda rt: {"access_token": "bad-at", "refresh_token": "",
                                                          "expires_in": 3600}),
                      ("non-string refresh token", lambda rt: {"access_token": "bad-at", "refresh_token": 7,
                                                               "expires_in": 3600})):
        tokens, wall = _consented(), _Wall()
        path = _grant(tokens, wall)
        sent = {"n": 0}

        def on_token(forward, bad=bad, rt=tokens["refresh_token"]):
            sent["n"] += 1
            return _Reply(bad(rt)) if sent["n"] == 1 else forward()

        wire = _Wire(on_token=on_token)
        wall.t += 3600
        got = _store(path, wire, wall).lease().token
        disk = _on_disk(path).tokens
        assert got != "bad-at" and disk.access_token == got, name
        assert disk.refresh_token not in (tokens["refresh_token"], "", "fresh-rt"), name
        assert wire.presented == [tokens["refresh_token"]] * 2, (name, len(wire.presented))


def case_a_refresh_answer_without_a_new_refresh_token_keeps_the_old_one():
    for name, extra in (("absent", lambda rt: {}), ("null", lambda rt: {"refresh_token": None}),
                        ("unchanged", lambda rt: {"refresh_token": rt})):
        tokens, wall = _consented(), _Wall()
        path = _grant(tokens, wall)
        wire = _Wire(on_token=lambda _forward, extra=extra, rt=tokens["refresh_token"]: _Reply(
            {"access_token": "kept-at", "expires_in": 3600, **extra(rt)}))
        wall.t += 3600
        assert _store(path, wire, wall).lease().token == "kept-at", name
        disk = _on_disk(path).tokens
        assert (disk.access_token, disk.refresh_token) == ("kept-at", tokens["refresh_token"]), name
        assert len(wire.presented) == 1 and "inflight" not in json.loads(path.read_text()), name


def case_an_ambiguous_refusal_keeps_its_marker_retries_with_backoff_and_dies_only_on_invalid_grant():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    wire = _Wire(on_token=lambda _forward: _Reply({}, 502))
    wall.t += 3600
    for sent, wait in ((1, 10), (2, 20), (3, 40)):
        _raises(_store(path, wire, wall).lease, FanvueUnavailable)
        mark = json.loads(path.read_text()).get("inflight")
        assert mark and (mark["sent"], mark["due"]) == (sent, wall.t + wait), ("a 502 erased the marker", mark)
        assert _raises(_store(path, wire, wall).lease, FanvueGrantBusy).code == "refresh_retrying"
        assert len(wire.presented) == sent and _on_disk(path).dead_at is None, "a 502 killed the grant"
        wall.t += wait
    FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                             data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
    wire.on_token = None
    assert _raises(_store(path, wire, wall).lease, FanvueAuthDead).code == "invalid_grant"
    assert _on_disk(path).dead_at is not None and json.loads(path.read_text())["inflight"]["sent"] == 4

    for status, body, error, kept in ((429, {}, FanvueRateLimited, False),
                                      (400, {"error": "invalid_request"}, fanvue_client.FanvueAPIError, False),
                                      (400, {"error": "unauthorized_client"}, fanvue_client.FanvueAPIError, False),
                                      (502, {"error": "invalid_request"}, FanvueUnavailable, True),
                                      (502, {"error": "unauthorized_client"}, FanvueUnavailable, True)):
        refused = _grant(wall=wall)
        wire = _Wire(on_token=lambda _forward, status=status, body=body: _Reply(body, status))
        wall.t += 3600
        _raises(_store(refused, wire, wall).lease, error)
        assert ("inflight" in json.loads(refused.read_text())) == kept, (status, body, kept)


def _marked(path: Path, rt: str, sent: int, boot: str, pid: int = 1) -> None:
    env = json.loads(path.read_text())
    env["inflight"] = {"rt": hashlib.sha256(rt.encode()).hexdigest()[:32], "at": 0, "boot": boot, "pid": pid,
                       "sent": sent}
    path.write_text(json.dumps(env))


def case_a_crashed_holders_marker_is_taken_over_and_only_a_live_holder_blocks():
    wall = _Wall()
    crashed, spent, own, forked = (_grant(_consented(), wall) for _ in range(4))
    wall.t += 3600
    rt = _on_disk(crashed).tokens.refresh_token
    assert _observe(crashed, wall.t) == "PRESENTED"
    mark = json.loads(crashed.read_text())["inflight"]
    assert mark["boot"] != fanvue_grant._BOOT and mark["sent"] == 1 and mark["pid"] != os.getpid()
    assert mark["due"] == wall.t + 10, mark
    wire = _Wire()
    assert _raises(_store(crashed, wire, wall).lease, FanvueGrantBusy).code == "refresh_retrying"
    assert wire.presented == [], "a takeover after a crash did not wait for the crashed attempt's backoff"
    wall.t += 10
    assert _store(crashed, wire, wall).lease().token, "a crashed holder's marker was not taken over"
    assert wire.presented == [rt] and _on_disk(crashed).dead_at is None
    assert "inflight" not in json.loads(crashed.read_text())
    assert not list(Path(_TMP.name).glob(f".fanvue-boot-{mark['boot']}.lock")), "the crashed holder's boot lock leaked"

    rt = _on_disk(spent).tokens.refresh_token
    FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                             data={"grant_type": "refresh_token", "refresh_token": rt})
    _marked(spent, rt, 1, "gone")
    assert _raises(_store(spent, wire, wall).lease, FanvueAuthDead).code == "invalid_grant"

    rt = _on_disk(own).tokens.refresh_token
    _marked(own, rt, 2, fanvue_grant._BOOT, os.getpid())
    assert _store(own, wire, wall).lease().token and wire.presented[-1] == rt
    assert "inflight" not in json.loads(own.read_text())

    n = len(wire.presented)
    _marked(forked, _on_disk(forked).tokens.refresh_token, 1, fanvue_grant._BOOT, os.getpid() + 1)
    assert _raises(_store(forked, wire, wall).lease, FanvueGrantBusy).code == "grant_busy"
    assert len(wire.presented) == n, "a marker from another pid with this boot id counted as ours"

    boot = fanvue_grant._BOOT
    pid = os.fork()
    if pid == 0:
        os._exit(0 if fanvue_grant._BOOT != boot and not fanvue_grant._BOOT_FDS else 1)
    assert os.waitpid(pid, 0)[1] == 0, "a forked child kept its parent's boot id"


def case_the_marker_is_on_disk_before_the_refresh_token_leaves():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    seen: list[object] = []

    def on_token(forward):
        seen.append(json.loads(path.read_text()).get("inflight"))
        return forward()

    wall.t += 3600
    _store(path, _Wire(on_token=on_token), wall).lease()
    mark = seen[0]
    assert mark and mark["rt"] == hashlib.sha256(tokens["refresh_token"].encode()).hexdigest()[:32], seen
    assert (mark["sent"], mark["due"]) == (1, wall.t + 10) and tokens["refresh_token"] not in path.read_text()


def case_new_tokens_are_on_disk_before_the_new_access_token_is_used():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    seen: list[bool] = []
    wire = _Wire(on_api=lambda kw: seen.append(
        kw["headers"]["Authorization"] == f"Bearer {_on_disk(path).tokens.access_token}"))
    store = _store(path, wire, wall)
    wall.t += 3600
    assert _client(store, wire).request("GET", "/v1/users/me")["uuid"] == A
    assert seen == [True], seen
    restarted = _on_disk(path).tokens
    assert restarted.refresh_token != tokens["refresh_token"] and restarted.refreshed_at == wall.t


def case_a_newer_generation_on_disk_is_adopted_by_lease_and_by_a_held_refresh():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    store = _store(path, wall=wall)
    assert (store.lease().token, store.lease().generation) == (tokens["access_token"], 1)
    relinked = _consented()
    GrantStore(path, clock=wall).write_next(relinked, FAKE.client_id)
    assert (store.lease().token, store.lease().generation) == (relinked["access_token"], 2)
    stale = _store(path, wall=wall)
    held = stale.lease()
    assert (held.token, held.generation) == (relinked["access_token"], 2)
    again = _consented()
    GrantStore(path, clock=wall).write_next(again, FAKE.client_id)
    assert stale.force_refresh(held) and stale.lease().token == again["access_token"]
    assert _refreshes(relinked["refresh_token"]) == _refreshes(again["refresh_token"]) == 0


def case_an_older_generation_health_update_after_a_relink_is_discarded():
    path = _grant()
    before = _store(path).lease()
    FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me", times=2)
    calls = {"n": 0}

    def relink_before_the_retry(_kw) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            GrantStore(path).write_next(_consented(), FAKE.client_id)

    wire = _Wire(on_api=relink_before_the_retry)
    dead = _raises(lambda: _client(_store(path), wire).request("GET", "/v1/users/me"), FanvueAuthDead)
    assert (dead.code, dead.generation) == ("unauthorized", 1), (dead.code, dead.generation)
    assert account_health.is_session_dead_error(dead) is None, "a gen-1 dead grant flagged the gen-2 relink"
    assert _on_disk(path).generation == 2 and _on_disk(path).dead_at is None
    assert not _store(path).mark_dead("unauthorized", before) and _on_disk(path).dead_at is None
    assert _client(_store(path)).request("GET", "/v1/users/me")["uuid"] == A


@contextlib.contextmanager
def _published():
    import events as events_mod
    told: list[str] = []
    seen: list[tuple[str, object]] = []
    real_notify, real_commit = notifications_api.notify_session_dead, events_mod.on_commit

    async def notify(account_id, *_a, **_kw):
        told.append(account_id)

    def on_commit(s, event_type, **fields):
        if event_type == "session_dead":
            seen.append((fields["account_id"], fields["dead"]))
        return real_commit(s, event_type, **fields)

    notifications_api.notify_session_dead, events_mod.on_commit = notify, on_commit
    try:
        yield told, seen
    finally:
        notifications_api.notify_session_dead, events_mod.on_commit = real_notify, real_commit


def case_a_relink_between_classifying_a_dead_grant_and_the_health_write_flags_nothing():
    path = fanvue_backend.session_path(W)
    dead = _dead_via(path, fail=(401, {"error": "unauthorized"}, 2))
    reason, current = account_health.is_session_dead_error(dead), account_health.still_current(dead)
    assert reason == "unauthorized" and current(), reason
    _link(W)
    assert not current()
    with _published() as (told, events):
        assert not asyncio.run(account_health.mark_session_dead(W, reason, current=current))
    assert not asyncio.run(account_health.is_session_dead(W)), "a gen-1 dead grant flagged the relinked creator"
    assert told == [] and events == [], (told, events)

    flips = iter((True, False))
    with _published() as (told, events):
        assert asyncio.run(account_health.mark_session_dead(W, reason, current=lambda: next(flips)))
    assert told == [] and events == [(W, True)], "a notice went out after a Relink"
    assert asyncio.run(account_health.clear_session_dead(W)) and not asyncio.run(account_health.clear_session_dead(W))

    with _published() as (told, events):
        assert asyncio.run(account_health.mark_session_dead(W, reason, current=lambda: True))
        assert not asyncio.run(account_health.mark_session_dead(W, reason, current=lambda: True))
    assert told == [W] and events == [(W, True)], (told, events)
    assert asyncio.run(account_health.clear_session_dead(W))


def case_a_relink_between_attempts_gets_its_own_401_retry_and_is_not_marked_dead():
    path = _grant()
    FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me", times=2)
    calls = {"n": 0}

    def relink_during_the_first_call(_kw) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            GrantStore(path).write_next(_consented(), FAKE.client_id)

    wire = _Wire(on_api=relink_during_the_first_call)
    assert _client(_store(path, wire), wire).request("GET", "/v1/users/me")["uuid"] == A
    assert _on_disk(path).generation == 2 and _on_disk(path).dead_at is None


def case_a_401_on_a_token_already_rotated_marks_nothing_dead():
    path = _grant()
    store = _store(path)
    old = store.lease()
    assert store.force_refresh(old)
    assert store.lease().revision == old.revision + 1
    late = FanvueAuthDead("GET", "/v1/users/me", 401, "unauthorized")
    stale = store.dead(late, old)
    assert (stale.code, stale.revision) == ("unauthorized", old.revision), (stale.code, stale.revision)
    assert account_health.is_session_dead_error(stale) is None, "a pre-rotation 401 read as the rotated grant's death"
    assert _on_disk(path).dead_at is None, "a delayed 401 on the pre-rotation token killed the rotated grant"
    assert store.mark_dead("unauthorized", store.lease()) and _on_disk(path).dead_at is not None


def case_an_older_generation_delete_after_a_relink_is_discarded():
    path = fanvue_backend.session_path(Z)
    held = fanvue_backend.grant_fence(Z)
    _link(Z)
    assert not fanvue_backend.delete(Z, held), "a delete holding the pre-relink generation went through"
    assert path.exists() and account_registry.get_account(Z) is not None
    assert fanvue_backend.delete(Z, fanvue_backend.grant_fence(Z)) and not path.parent.exists()
    _link(Z)
    first = fanvue_backend.grant_fence(Z)
    assert fanvue_backend.delete(Z, first)
    _link(Z)
    assert fanvue_backend.grant_fence(Z)[1] == first[1] == 1 and fanvue_backend.grant_fence(Z) != first
    assert not fanvue_backend.delete(Z, first), "a delete from before a delete+recreate went through"
    assert path.exists()
    gone = "00000000-0000-4000-8000-0000000026ee"
    assert fanvue_backend.delete(gone, None), "deleting an account whose dir is gone did not succeed"
    assert not account_registry.account_dir(gone).exists()


def case_a_relink_save_waits_on_a_second_process_holding_the_grant_file_lock():
    path = fanvue_backend.session_path(Z)
    holder = subprocess.Popen([sys.executable, "-c", (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "sys.stdin.readline()\n"), str(fanvue_grant.lock_file(path))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    done = threading.Event()
    saver = threading.Thread(target=lambda: (_link(Z), done.set()))
    try:
        assert holder.stdout.readline().strip() == "held"
        before = fanvue_backend.grant_fence(Z)
        meta = path.parent / "meta.json"
        stamp = meta.stat().st_mtime_ns
        saver.start()
        assert not done.wait(0.5) and fanvue_backend.grant_fence(Z) == before, "a relink ran under another lock"
        assert meta.stat().st_mtime_ns == stamp, "a relink wrote meta outside the grant file lock"
    finally:
        holder.communicate("go\n", timeout=30)
        saver.join(30)
    assert done.is_set() and fanvue_backend.grant_fence(Z) != before


def _dead_via(path: Path, fail: tuple | None = None, keys=KEYS, expire: bool = False) -> Exception:
    wall = _Wall()
    if expire:
        wall.t += 3600
    if fail:
        FAKE.fail(*fail[:2], path="/v1/users/me", times=fail[2])
    try:
        _client(_store(path, wall=wall, keys=keys)).request("GET", "/v1/users/me")
    except Exception as e:
        return e
    raise AssertionError("the read went through")


def _reauth(e: Exception) -> None:
    status, body, _ = fanvue_backend.http_error(e)
    assert (status, body) == (502, {"detail": fanvue_backend.REAUTH_REQUIRED}), (status, body)
    assert account_health.is_session_dead_error(e), e


def _app_config(e: Exception, path: Path) -> None:
    assert isinstance(e, FanvueAppConfigError), repr(e)
    assert fanvue_backend.http_error(e)[0] == 503
    assert account_health.is_session_dead_error(e) is None
    assert _on_disk(path).dead_at is None, "an app config error marked the grant dead"


def case_each_dead_cause_reads_reauth_required_and_app_config_errors_mark_nothing_dead():
    second_401 = _grant()
    e = _dead_via(second_401, fail=(401, {"error": "unauthorized"}, 2))
    _reauth(e)
    assert _on_disk(second_401).dead_at is not None

    spent = _consented()
    used = _grant(spent)
    FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                             data={"grant_type": "refresh_token", "refresh_token": spent["refresh_token"]})
    e = _dead_via(used, expire=True)
    assert e.code == "invalid_grant", e.code
    _reauth(e)

    scoped = _grant()
    e = _dead_via(scoped, fail=(403, {"error": "Insufficient scopes"}, 1))
    assert e.code == "missing_scope" and _on_disk(scoped).dead_at is not None
    _reauth(e)

    for kid, corrupt in (("unknown", lambda env: {**env, "kid": "gone"}),
                         ("decrypt", lambda env: {**env, "ct": env["ct"][:-4] + "AAAA"})):
        broken = _grant()
        broken.write_text(json.dumps(corrupt(json.loads(broken.read_text()))))
        e = _dead_via(broken)
        assert e.code == {"unknown": "unknown_key", "decrypt": "decrypt_failed"}[kid], e.code
        _reauth(e)
        assert json.loads(broken.read_text())["dead_at"] is None, "a key error wrote dead_at"

    wrong_secret = _grant()
    _app_config(_dead_via(wrong_secret, keys=(FAKE.client_id, "rotated"), expire=True), wrong_secret)
    other_app = _grant()
    n = len(FAKE.calls)
    e = _dead_via(other_app, keys=("another-client", FAKE.client_secret), expire=True)
    assert e.code == "client_id_mismatch", e.code
    _app_config(e, other_app)
    assert not any(c[1] == "/oauth2/token" for c in FAKE.calls[n:]), "a mismatched client id reached Fanvue"
    unconfigured = _grant()
    _app_config(_dead_via(unconfigured, keys=None, fail=(401, {"error": "unauthorized"}, 1)), unconfigured)


async def _health(aid: str) -> AccountHealth | None:
    async with get_session() as s:
        return await s.get(AccountHealth, aid)


def case_the_recovery_probe_leaves_a_dead_grant_dead():
    path = fanvue_backend.session_path(Z)
    FAKE.revoke(Z)
    r = HTTP.get("/api/of/v2/users/me", headers={"X-Account-Id": Z})
    assert (r.status_code, r.json()) == (502, {"detail": fanvue_backend.REAUTH_REQUIRED}), r.text
    assert asyncio.run(account_health.is_session_dead(Z)) and _on_disk(path).dead_at is not None
    asyncio.run(ax._probe_dead_sessions())
    n = len(FAKE.calls)
    fanvue_backend.drop(Z)
    assert _raises(fanvue_backend.get_client(Z).me, FanvueAuthDead).code == "grant_dead"
    assert FAKE.calls[n:] == [], FAKE.calls[n:]
    row = asyncio.run(_health(Z))
    assert row.session_dead_at is not None and row.last_probe_at is None, (row.session_dead_at, row.last_probe_at)
    assert _on_disk(path).dead_at is not None
    asyncio.run(account_health.clear_session_dead(Z))
    _link(Z)
    fanvue_backend.drop(Z)
    assert _on_disk(path).dead_at is None and fanvue_backend.get_client(Z).me()


def case_a_dead_fanvue_grant_files_a_fanvue_notice_and_onlyfans_keeps_its_own():
    from datetime import datetime
    fanvue = notifications_api._session_dead_notice(Z, "Pia", "invalid_grant", datetime(2026, 12, 3))
    assert fanvue.text == "Pia lost its Fanvue connection: reconnect Fanvue to resume", fanvue.text
    of = notifications_api._session_dead_notice("8802626", "Olga", "wrong_user", datetime(2026, 12, 3))
    assert of.text == "Olga was logged out of OnlyFans: relink the creator to resume", of.text


_ENV = ("FANVUE_TOKEN_KEY", "FANVUE_TOKEN_PREVIOUS_KEYS", "FANVUE_TOKEN_KEY_FILE")


@contextlib.contextmanager
def _env(**values: str):
    saved = {k: os.environ.get(k) for k in _ENV}
    for k in _ENV:
        os.environ.pop(k, None)
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def case_the_key_file_is_never_regenerated_while_a_grant_exists_and_a_previous_key_still_decrypts():
    keyfile = Path(_TMP.name) / "keys" / "fanvue_token_key"
    aid = "00000000-0000-4000-8000-0000000026ff"
    path = fanvue_backend.session_path(aid)
    first = "kf:" + base64.urlsafe_b64encode(b"f" * 32).decode().rstrip("=")
    keyfile.parent.mkdir()
    keyfile.write_text(first)
    with _env(FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(path).write_new(_consented(), FAKE.client_id, 1)
        assert json.loads(path.read_text())["kid"] == "kf"
        keyfile.unlink()
        assert _raises(GrantStore(path).load, FanvueAuthDead).code == "unknown_key"
        assert not keyfile.exists(), "reading a grant regenerated the key file"
        other = Path(_TMP.name) / "elsewhere" / "fanvue_session.json"
        _raises(lambda: GrantStore(other).write_new(_consented(), FAKE.client_id, 1), TokenKeyLost)
        _raises(lambda: GrantStore(path).write_next(_consented(), FAKE.client_id), TokenKeyLost)
        assert not keyfile.exists() and not other.exists(), "a write regenerated the key file"
        rotated = "k2:" + base64.urlsafe_b64encode(b"2" * 32).decode().rstrip("=")
        keyfile.write_text(f"{rotated}\n{first}\n")
        assert _on_disk(path).tokens.access_token
        GrantStore(path).write_next(_consented(), FAKE.client_id)
        assert json.loads(path.read_text())["kid"] == "k2"
        assert _client(_store(path)).request("GET", "/v1/users/me")["uuid"] == A
    with _env(FANVUE_TOKEN_KEY=_K1, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        assert _on_disk(path).tokens.access_token, "an env primary key hid the key file's keys"
    assert fanvue_backend.delete(aid, fanvue_backend.grant_fence(aid))


class _Alerts(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.n = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.n += record.getMessage().startswith("ALERT")


@contextlib.contextmanager
def _alerts():
    alerts = _Alerts()
    logging.getLogger("of-relay.fanvue.grant").addHandler(alerts)
    try:
        yield alerts
    finally:
        logging.getLogger("of-relay.fanvue.grant").removeHandler(alerts)


def case_a_persist_failure_after_a_refresh_alerts_keeps_serving_retries_and_no_one_replays_the_spent_token():
    tokens, wall = _consented(), _Wall()
    path = _grant(tokens, wall)
    store = _store(path, wall=wall)
    client = _client(store)
    assert client.request("GET", "/v1/users/me")["uuid"] == A
    wall.t += 3600
    real = GrantStore._encrypt

    def unwritable(self, grant):
        raise OSError("disk full")

    with _alerts() as alerts:
        GrantStore._encrypt = unwritable
        try:
            assert client.request("GET", "/v1/users/me")["uuid"] == A
            assert alerts.n == 1, alerts.n
            assert _on_disk(path).tokens.refresh_token == tokens["refresh_token"]
            assert client.request("GET", "/v1/users/me")["uuid"] == A
            assert alerts.n == 2, "the write was not retried on the next call"
            evicted = _store(path, wall=wall)
            assert evicted.lease().token == store.lease().token, "an evicted client lost the unsaved pair"
            assert json.loads(path.read_text())["inflight"]["boot"] == fanvue_grant._BOOT
            seen = _observe(path, wall.t)
            assert seen == "FanvueGrantBusy grant_busy", f"a second process saw {seen!r}, not busy"
        finally:
            GrantStore._encrypt = real
        assert client.request("GET", "/v1/users/me")["uuid"] == A
    saved = _on_disk(path).tokens
    assert saved.refresh_token != tokens["refresh_token"] and saved.access_token == store.lease().token
    assert _refreshes(tokens["refresh_token"]) == 1 and "inflight" not in json.loads(path.read_text())


def case_a_grant_lock_that_cannot_be_created_alerts_and_answers_retryable():
    tokens, wall = _consented(), _Wall()
    path = Path(_TMP.name) / f"locked{next(_N)}" / "acct" / "fanvue_session.json"
    GrantStore(path, clock=wall).write_new(tokens, FAKE.client_id, 1)
    os.chmod(path.parent.parent, 0o500)
    wall.t += 3600
    wire = _Wire()
    try:
        with _alerts() as alerts:
            busy = _raises(_store(path, wire, wall).lease, FanvueGrantBusy)
        assert busy.code == "grant_unwritable" and alerts.n == 1, (busy.code, alerts.n)
        assert fanvue_backend.http_error(busy)[0] == 503 and account_health.is_session_dead_error(busy) is None
        assert wire.presented == []
    finally:
        os.chmod(path.parent.parent, 0o700)
    assert _on_disk(path).dead_at is None and _store(path, wire, wall).lease().token != tokens["access_token"]


def _gated() -> tuple[threading.Event, threading.Event, _Wire]:
    arrived, release = threading.Event(), threading.Event()

    def gate(forward):
        arrived.set()
        release.wait(30)
        return forward()
    return arrived, release, _Wire(on_token=gate)


def case_delete_during_a_refresh_waits_for_it_and_leaves_no_dir():
    path = fanvue_backend.session_path(X)
    arrived, release, wire = _gated()
    store = _store(path, wire)
    lease = store.lease()
    before = _on_disk(path).tokens.refresh_token
    held = fanvue_backend.grant_fence(X)
    rotated: list[bool] = []
    real = account_registry.delete_account

    def deleting(aid: str) -> bool:
        rotated.append(_on_disk(path).tokens.refresh_token != before)
        return real(aid)

    refresher = threading.Thread(target=lambda: store.force_refresh(lease))
    deleter = threading.Thread(target=lambda: fanvue_backend.delete(X, held))
    account_registry.delete_account = deleting
    try:
        refresher.start()
        assert arrived.wait(30)
        deleter.start()
        time.sleep(0.5)
        assert deleter.is_alive() and path.exists(), "the delete ran while a refresh held the grant lock"
    finally:
        release.set()
        refresher.join(30), deleter.join(30)
        account_registry.delete_account = real
    assert rotated == [True], "the delete did not wait for the refresh to commit"
    assert not path.parent.exists(), "the account dir survived the delete"
    _raises(lambda: store.force_refresh(lease), FanvueAuthDead)
    assert not path.parent.exists(), "a late refresh recreated the account dir"


def case_the_delete_route_during_a_relay_read_refresh_leaves_no_dir():
    _link(X)
    path = fanvue_backend.session_path(X)
    arrived, release, wire = _gated()
    fanvue_backend.drop(X)
    fanvue_backend.transport = wire
    FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me")
    out: dict[str, object] = {}
    try:
        reader = threading.Thread(target=lambda: out.setdefault(
            "read", HTTP.get("/api/of/v2/users/me", headers={"X-Account-Id": X})))
        reader.start()
        assert arrived.wait(30), "the 401 did not force a refresh"
        store = fanvue_backend.get_client(X).api.grant_store
        deleter = threading.Thread(target=lambda: out.setdefault("delete", HTTP.delete(f"/admin/accounts/{X}")))
        deleter.start()
        time.sleep(0.3)
        assert deleter.is_alive() and path.exists(), "the delete route ran while a refresh held the grant lock"
    finally:
        release.set()
        reader.join(30), deleter.join(30)
        fanvue_backend.transport = FAKE.transport()
    assert out["delete"].status_code == 200 and out["delete"].json() == {"ok": True}, out["delete"].text
    assert not path.parent.exists(), "the account dir survived the delete"
    _raises(lambda: store.force_refresh(fanvue_client.Lease("whatever")), FanvueAuthDead)
    assert not path.parent.exists(), "a late refresh recreated the account dir"


def case_a_delete_refused_by_a_relink_tears_nothing_down():
    import accounts_admin_api as admin
    import leak_tracker
    path = fanvue_backend.session_path(U)
    touched: list[str] = []
    real = (fanvue_backend.delete, admin._stop_account_pump, admin._invalidate_client, leak_tracker.removing_watches)

    def relinked_first(aid, held):
        _link(U)
        return real[0](aid, held)

    fanvue_backend.delete = relinked_first
    admin._stop_account_pump = lambda aid: touched.append("pump")
    admin._invalidate_client = lambda aid, **_kw: touched.append("client")
    leak_tracker.removing_watches = lambda aid, **_kw: touched.append("watches")
    try:
        r = HTTP.delete(f"/admin/accounts/{U}")
    finally:
        (fanvue_backend.delete, admin._stop_account_pump, admin._invalidate_client,
         leak_tracker.removing_watches) = real
    assert (r.status_code, r.json()) == (200, {"ok": False}), r.text
    assert touched == [], f"a refused delete still tore down {touched}"
    assert path.exists() and account_registry.get_account(U) is not None and _on_disk(path).generation == 2


def case_a_first_link_loser_never_removes_the_winners_dir_and_a_relink_carries_its_fence():
    path = fanvue_backend.session_path(V)
    me = {"uuid": V, "handle": "first_fay"}
    real = GrantStore.write_next
    out: dict[str, BaseException] = {}

    def failing(self, tokens, client_id):
        if threading.current_thread() is loser:
            raise OSError("disk full")
        return real(self, tokens, client_id)

    def lose() -> None:
        try:
            fanvue_backend.save(_consented(V), me, client_id=FAKE.client_id, make_active=False)
        except BaseException as e:  # noqa: BLE001
            out["e"] = e

    loser = threading.Thread(target=lose)
    GrantStore.write_next = failing
    try:
        with fanvue_grant.grant_lock(path):
            loser.start()
            time.sleep(0.3)
            assert loser.is_alive() and not path.parent.exists(), "the first-link loser did not wait on the grant lock"
            _link(V)
        loser.join(30)
    finally:
        GrantStore.write_next = real
    assert isinstance(out.get("e"), OSError), out
    assert path.exists() and _on_disk(path).generation == 1, "the first-link loser removed the winner's dir"
    assert account_registry.get_account(V) is not None

    held = fanvue_backend.grant_fence(V)
    _link(V)
    _raises(lambda: fanvue_backend.save(_consented(V), me, client_id=FAKE.client_id, make_active=False, expect=held),
            fanvue_backend.RelinkRaced)
    assert _on_disk(path).generation == 2, "a relink with a stale fence overwrote the newer grant"
    fanvue_backend.save(_consented(V), me, client_id=FAKE.client_id, make_active=False,
                        expect=fanvue_backend.grant_fence(V))
    assert _on_disk(path).generation == 3


def case_a_key_loss_flag_clears_once_the_key_is_back():
    path = fanvue_backend.session_path(Y)
    good = path.read_text()
    path.write_text(json.dumps({**json.loads(good), "kid": "gone"}))
    fanvue_backend.drop(Y)
    try:
        e = _raises(fanvue_backend.get_client(Y).me, FanvueAuthDead)
        reason = account_health.is_session_dead_error(e)
        assert reason == "unknown_key", reason
        assert asyncio.run(account_health.mark_session_dead(Y, reason, current=account_health.still_current(e)))
        asyncio.run(ax._probe_dead_sessions())
        assert asyncio.run(account_health.is_session_dead(Y)), "the probe cleared a still-missing key"
    finally:
        path.write_text(good)
        fanvue_backend.drop(Y)
    asyncio.run(ax._probe_dead_sessions())
    assert not asyncio.run(account_health.is_session_dead(Y)), "a restored key left the creator flagged"

    assert asyncio.run(account_health.mark_session_dead(Y, "unknown_key"))
    real, order = fanvue_backend.key_restored, []
    writer = threading.Thread(target=lambda: order.append(
        ("dead", GrantStore(path).mark_dead("invalid_grant", _on_disk(path)))))

    def read_then_race(aid: str) -> bool:
        ok = real(aid)
        writer.start()
        time.sleep(0.3)
        order.append(("cleared_after_read", writer.is_alive()))
        return ok

    fanvue_backend.key_restored = read_then_race
    try:
        asyncio.run(ax._probe_dead_sessions())
    finally:
        fanvue_backend.key_restored = real
        writer.join(30)
    assert order == [("cleared_after_read", True), ("dead", True)], f"a Dead write slipped between read and clear: {order}"
    assert not asyncio.run(account_health.is_session_dead(Y)) and _on_disk(path).dead_at is not None
    _link(Y)
    fanvue_backend.drop(Y)


def case_after_a_client_drop_the_creator_reads_from_disk_and_a_forced_refresh_keeps_it_readable():
    path = fanvue_backend.session_path(Y)
    def me() -> None:
        assert fanvue_backend.get_client(Y).me()

    r = HTTP.get("/api/of/v2/users/me", headers={"X-Account-Id": Y})
    assert r.status_code == 200, (r.status_code, r.text)
    before = _on_disk(path).tokens.refresh_token
    fanvue_backend.drop()
    FAKE.fail(401, {"error": "unauthorized"}, path="/v1/users/me")
    me()
    assert _refreshes(before) == 1, _refreshes(before)
    after = _on_disk(path).tokens.refresh_token
    assert after != before
    fanvue_backend.drop()
    me()
    assert _refreshes(after) == 0
    assert not asyncio.run(account_health.is_session_dead(Y))


if __name__ == "__main__":
    _harness.run()
