#!/usr/bin/env python3
from __future__ import annotations

import _harness

import base64  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue  # noqa: E402
from fanvue_client import P0, P1, P2, P3, FanvueAPIError, FanvueAuthDead, FanvueClient, FanvueRateLimited, FanvueRefused  # noqa: E402
from fanvue_client import IN_FLIGHT, TYPING_FLOOR, WINDOW_S, Admission, StaticGrant, _Bucket, _Plan  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_TMPDIR = tempfile.TemporaryDirectory(prefix="fanvue_client_")
_TMP = Path(_TMPDIR.name)
_ENV = ("FANVUE_TOKEN_KEY", "FANVUE_TOKEN_PREVIOUS_KEYS", "FANVUE_TOKEN_KEY_FILE")
FAKE = FakeFanvue.seeded()
CREATOR = sorted(FAKE.creators)[0]
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"


def _consented_tokens() -> dict:
    verifier = "v" * 43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    basic = base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
    r = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token",
                                 headers={"Authorization": f"Basic {basic}"},
                                 data={"grant_type": "authorization_code", "redirect_uri": _REDIRECT,
                                       "code": FAKE.consent(CREATOR, challenge, _REDIRECT), "code_verifier": verifier})
    assert r.status_code == 200, r.status_code
    return r.json()


_TOKENS = _consented_tokens()


def _key(kid: str, fill: bytes) -> str:
    return f"{kid}:{base64.urlsafe_b64encode(fill * 32).decode().rstrip('=')}"


K0, K1 = _key("k0", b"0"), _key("k1", b"1")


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


def _fresh(name: str) -> tuple[Path, Path]:
    d = _TMP / name
    d.mkdir()
    return d / "creator" / "fanvue_session.json", d / "fanvue_token_key"


def _me(grant: Path) -> str:
    return FanvueClient(GrantStore(grant), FAKE.transport(), creator=CREATOR).request("GET", "/v1/users/me")["uuid"]


def _refused(grant: Path, error: type[Exception]) -> Exception:
    n = len(FAKE.requests)
    try:
        _me(grant)
    except error as e:
        assert len(FAKE.requests) == n, FAKE.requests[n:]
        return e
    raise AssertionError(f"request went through instead of {error.__name__}")


def case_the_primary_key_is_kid_colon_base64_and_its_kid_lands_in_the_envelope():
    grant, keyfile = _fresh("primary")
    with _env(FANVUE_TOKEN_KEY=K1, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
        assert json.loads(grant.read_text())["kid"] == "k1"
        assert _me(grant) == CREATOR
    assert not keyfile.exists()


def case_every_call_carries_the_pinned_version_header():
    grant, keyfile = _fresh("version")
    with _env(FANVUE_TOKEN_KEY=K1, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
        n = len(FAKE.requests)
        _me(grant)
    sent = FAKE.requests[n:]
    assert [r["headers"].get("X-Fanvue-API-Version") for r in sent] == ["2025-06-26"], sent


def case_a_bare_base64_key_is_refused():
    grant, keyfile = _fresh("bare")
    with _env(FANVUE_TOKEN_KEY=K1, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
    with _env(FANVUE_TOKEN_KEY=K1.split(":", 1)[1], FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        _refused(grant, ValueError)


def case_previous_keys_read_old_grants_after_a_rotation():
    grant, keyfile = _fresh("rotated")
    with _env(FANVUE_TOKEN_KEY=K0, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
    with _env(FANVUE_TOKEN_KEY=K1, FANVUE_TOKEN_PREVIOUS_KEYS=f"{_key('kx', b'x')},{K0}",
              FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        assert _me(grant) == CREATOR
    assert not keyfile.exists()


def case_previous_keys_are_consulted_before_any_key_file():
    grant, keyfile = _fresh("previous_only")
    with _env(FANVUE_TOKEN_KEY=K0, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
    with _env(FANVUE_TOKEN_PREVIOUS_KEYS=K0, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        assert _me(grant) == CREATOR
    assert not keyfile.exists(), "a key file was made while a previous key was set"


def case_with_neither_env_the_key_file_is_made_once_at_0600():
    grant, keyfile = _fresh("file")
    other, _ = _fresh("file_other")
    with _env(FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
        first = keyfile.read_text()
        assert stat.S_IMODE(keyfile.stat().st_mode) == 0o600, oct(keyfile.stat().st_mode)
        GrantStore(other).write_new(_TOKENS, FAKE.client_id, 1)
        assert keyfile.read_text() == first
        assert json.loads(grant.read_text())["kid"] == json.loads(other.read_text())["kid"] == first.split(":")[0]
        assert _me(grant) == _me(other) == CREATOR


def case_blank_env_keys_read_as_unset():
    grant, keyfile = _fresh("blank")
    with _env(FANVUE_TOKEN_KEY="", FANVUE_TOKEN_PREVIOUS_KEYS="", FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
        assert keyfile.exists() and json.loads(grant.read_text())["kid"] == keyfile.read_text().split(":")[0]
        assert _me(grant) == CREATOR


def case_an_unknown_kid_reads_as_a_dead_grant():
    grant, keyfile = _fresh("unknown")
    with _env(FANVUE_TOKEN_KEY=K0, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
    with _env(FANVUE_TOKEN_KEY=K1, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        assert _refused(grant, FanvueAuthDead).code == "unknown_key"


def case_a_tampered_ciphertext_reads_as_a_dead_grant():
    grant, keyfile = _fresh("tampered")
    with _env(FANVUE_TOKEN_KEY=K0, FANVUE_TOKEN_KEY_FILE=str(keyfile)):
        GrantStore(grant).write_new(_TOKENS, FAKE.client_id, 1)
        env = json.loads(grant.read_text())
        ct = bytearray(base64.urlsafe_b64decode(env["ct"] + "=" * (-len(env["ct"]) % 4)))
        ct[0] ^= 1
        env["ct"] = base64.urlsafe_b64encode(bytes(ct)).decode().rstrip("=")
        grant.write_text(json.dumps(env))
        assert _refused(grant, FanvueAuthDead).code == "decrypt_failed"



class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


class _Token(StaticGrant):
    def __init__(self) -> None:
        super().__init__(_TOKENS["access_token"], FAKE.client_id)


_N = iter(range(10**6))


def _client(prio: int, clock: _Clock, creator: str | None = None, transport=None) -> FanvueClient:
    return FanvueClient(_Token(), transport or FAKE.transport(), creator=creator or f"admission-{next(_N)}",
                        clock=clock.now, sleep=clock.sleep, priority=lambda: prio)


def case_delivery_cannot_share_the_deadline_transport():
    clock = _Clock()
    client = _client(P0, clock)
    before = len(FAKE.calls)
    try:
        client.request("POST", "/test", delivery=True, deadline=clock.now() + 1)
    except ValueError as exc:
        assert str(exc) == "delivery and deadline cannot be combined"
    else:
        raise AssertionError("both transport options were accepted")
    assert len(FAKE.calls) == before


def case_a_platform_refusal_has_the_standard_api_error_fields():
    error = FanvueRefused("sample")
    assert (error.status, error.code, error.retry_after, str(error)) == (
        501, "platform_lacks:sample", None, "platform_lacks:sample")


def _free_calls(client: FanvueClient, clock: _Clock, limit: int = 300) -> int:
    for n in range(limit):
        client.request("GET", "/v1/users/me")
        if clock.slept:
            return n
    return limit


def _spend(client: FanvueClient, clock: _Clock, n: int) -> None:
    for _ in range(n):
        client.request("GET", "/v1/users/me")
    assert not clock.slept, clock.slept


def case_each_priority_spends_its_own_share_plus_only_lower_unused_shares():
    for prio, free in ((P3, 30), (P2, 70), (P1, 130), (P0, 200)):
        clock = _Clock()
        assert _free_calls(_client(prio, clock), clock) == free, (prio, clock.slept)
        assert clock.slept == [60.0], (prio, clock.slept)


def case_borrowing_takes_only_unused_lower_shares():
    clock = _Clock()
    creator = f"admission-borrow-{next(_N)}"
    _spend(_client(P3, clock, creator), clock, 30)
    assert _free_calls(_client(P1, clock, creator), clock) == 100, clock.slept


def case_p1_never_takes_p0s_share():
    clock = _Clock()
    creator = f"admission-p1-{next(_N)}"
    _spend(_client(P1, clock, creator), clock, 130)
    assert _free_calls(_client(P0, clock, creator), clock) == 70, clock.slept


class _Held:
    def __init__(self) -> None:
        self.inner = FAKE.transport()
        self.release = threading.Event()
        self.entered = threading.Semaphore(0)

    def request(self, method: str, url: str, **kw):
        if url.endswith("/v1/chats"):
            self.entered.release()
            assert self.release.wait(30), "held call never released"
        return self.inner.request(method, url, **kw)


def _in_background(fn) -> threading.Thread:
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


def case_one_in_flight_slot_is_held_for_p0():
    clock, held = _Clock(), _Held()
    creator = f"admission-slots-{next(_N)}"
    low = [_in_background(lambda: _client(P3, clock, creator, held).request("GET", "/v1/chats")) for _ in range(5)]
    for _ in low:
        assert held.entered.acquire(timeout=10), "a P3 call never reached the transport"
    seen = len(FAKE.requests)
    p1 = _in_background(lambda: _client(P1, clock, creator, held).request("GET", "/v1/users/me"))
    assert _client(P0, clock, creator, held).request("GET", "/v1/users/me")["uuid"] == CREATOR
    p1.join(0.5)
    assert p1.is_alive() and len(FAKE.requests) == seen + 1, FAKE.requests[seen:]
    held.release.set()
    for t in (*low, p1):
        t.join(10)
        assert not t.is_alive()
    assert len(FAKE.requests) == seen + 7, len(FAKE.requests) - seen
    assert not clock.slept, clock.slept


def case_a_batch_read_costs_a_point_per_10_chats_capped_at_20():
    chats = [f"00000000-0000-4000-8000-{i:012d}" for i in range(450)]
    batch, agency = "/v1/chats/messages/batch", "/v1/agencies/chats/messages/batch"
    for path, body, cost in ((batch, {"chatUuids": chats[:7]}, 1), (batch, {"chatUuids": chats[:50]}, 5),
                             (batch, {"chatUuids": chats[:191]}, 20), (batch, {"chatUuids": chats}, 20),
                             (batch, {"chatUuids": chats[:10], "pad": "x" * 16_384}, 20),
                             (batch, {"sinceMessageUuid": chats[0]}, 20),
                             (agency, {"creators": [{"creatorUserUuid": CREATOR, "chatUuids": chats[:15]},
                                                    {"creatorUserUuid": CREATOR, "chatUuids": chats[15:41]}]}, 5)):
        clock = _Clock()
        client = _client(P3, clock)
        FAKE.fail(200, {"data": []}, path=path)
        client.request("POST", path, json=body)
        assert FAKE.calls[-1][2] == body, FAKE.calls[-1]
        assert _free_calls(client, clock) == 30 - cost, (path, len(body.get("chatUuids", ())), clock.slept)


def _free_on(client: FanvueClient, clock: _Clock, path: str, limit: int = 300, **path_params: str) -> int:
    for n in range(limit):
        FAKE.fail(200, {"data": []}, path=path.format(**path_params))
        client.request("GET", path, path_params=path_params)
        if clock.slept:
            return n
    return limit


def case_creator_routes_draw_on_their_own_200_point_key():
    clock = _Clock()
    creator = f"admission-creator-{next(_N)}"
    _spend(_client(P0, clock, creator), clock, 200)
    assert _free_on(_client(P0, clock, creator), clock, "/v1/creators/{c}/chats", c=CREATOR) == 200, clock.slept


def case_a_dynamic_list_route_spends_its_own_key_shared_with_its_creator_twin_and_the_default():
    clock = _Clock()
    creator = f"admission-dynamic-{next(_N)}"
    client = _client(P0, clock, creator)
    for _ in range(15):
        client.request("GET", "/v1/chats/lists/dynamic")
    assert _free_on(client, clock, "/v1/creators/{c}/chats/lists/dynamic", c=CREATOR) == 15, clock.slept
    assert clock.slept == [60.0], clock.slept
    clock = _Clock()
    client = _client(P0, clock)
    for _ in range(15):
        client.request("GET", "/v1/chats/lists/dynamic")
    assert _free_calls(client, clock) == 185, clock.slept


def case_a_route_only_key_spends_nothing_from_the_default_key():
    clock = _Clock()
    client = _client(P3, clock)
    online = "/v1/creators/{c}/subscribers/online"
    assert _free_on(client, clock, online, 79, c=CREATOR) == 79
    assert _free_on(client, clock, "/v1/creators/{c}/chats", 30, c=CREATOR) == 30 and _free_calls(client, clock, 30) == 30
    assert _free_on(client, clock, online, c=CREATOR) == 1 and clock.slept == [60.0], clock.slept


_TOO_MANY = {"error": "Too many requests"}


def _limited(client: FanvueClient, path: str = "/v1/users/me") -> FanvueRateLimited:
    try:
        client.request("GET", path)
    except FanvueRateLimited as e:
        return e
    raise AssertionError("no FanvueRateLimited")


def case_a_429_is_waited_out_once_and_resent_when_retry_after_is_at_most_120_s():
    for after in ("45", "120", "0"):
        clock, seen = _Clock(), len(FAKE.requests)
        FAKE.fail(429, _TOO_MANY, path="/v1/users/me", headers={"Retry-After": after})
        assert _client(P0, clock).request("GET", "/v1/users/me")["uuid"] == CREATOR
        assert (clock.slept, len(FAKE.requests) - seen) == ([float(after)] if after != "0" else [], 2), \
            (after, clock.slept)


def case_a_second_429_on_the_same_key_is_refused_after_one_wait():
    clock, seen = _Clock(), len(FAKE.requests)
    FAKE.fail(429, _TOO_MANY, path="/v1/users/me", headers={"Retry-After": "45"}, times=2)
    assert _limited(_client(P0, clock)).retry_after == "45"
    assert (clock.slept, len(FAKE.requests) - seen) == ([45.0], 2), clock.slept


def case_a_429_over_120_s_is_refused_at_once_and_holds_its_key_shut():
    clock, seen = _Clock(), len(FAKE.requests)
    creator = f"admission-long-{next(_N)}"
    FAKE.fail(429, _TOO_MANY, path="/v1/users/me", headers={"Retry-After": "121"})
    assert _limited(_client(P0, clock, creator)).retry_after == "121"
    assert _limited(_client(P0, clock, creator)).code == "admission"
    assert (clock.slept, len(FAKE.requests) - seen) == ([], 1), clock.slept
    assert _free_on(_client(P0, clock, creator), clock, "/v1/creators/{c}/subscribers/online", 1, c=CREATOR) == 1
    clock.t += 121
    assert _client(P0, clock, creator).request("GET", "/v1/users/me")["uuid"] == CREATOR


def case_a_429_on_another_key_gets_its_own_single_wait():
    clock, seen = _Clock(), len(FAKE.requests)
    lists = "/v1/chats/lists/dynamic"
    FAKE.fail(429, _TOO_MANY, path=lists, headers={"Retry-After": "5", "X-RateLimit-Scope": "actor"})
    FAKE.fail(429, _TOO_MANY, path=lists, headers={"Retry-After": "7", "X-RateLimit-Scope": "route"})
    FAKE.fail(429, _TOO_MANY, path=lists, headers={"Retry-After": "9", "X-RateLimit-Scope": "actor"})
    assert _limited(_client(P0, clock), lists).retry_after == "9"
    assert (clock.slept, len(FAKE.requests) - seen) == ([5.0, 7.0], 3), clock.slept


def case_actor_scope_headers_resync_the_default_key_from_either_reset_form():
    for headers in ({"X-RateLimit-Scope": "actor", "RateLimit-Limit": "200", "RateLimit-Remaining": "3",
                     "RateLimit-Reset": "20"},
                    {"X-RateLimit-Scope": "actor", "X-RateLimit-Limit": "200", "X-RateLimit-Remaining": "3",
                     "X-RateLimit-Reset": str(int(time.time()) + 20)}):
        clock = _Clock()
        client = _client(P0, clock)
        FAKE.fail(200, {"uuid": CREATOR}, path="/v1/users/me", headers=headers)
        client.request("GET", "/v1/users/me")
        assert _free_calls(client, clock) == 3, clock.slept
        assert len(clock.slept) == 1 and 18.5 < clock.slept[0] <= 20.0, clock.slept


def _limits(scope: str, remaining: int, reset: int = 30, limit: int = 200) -> dict:
    return {"X-RateLimit-Scope": scope, "RateLimit-Limit": str(limit), "RateLimit-Remaining": str(remaining),
            "RateLimit-Reset": str(reset)}


def case_within_a_window_headers_only_lower_the_budget_and_a_new_window_raises_it():
    clock = _Clock()
    client = _client(P0, clock)
    FAKE.fail(200, {"uuid": CREATOR}, path="/v1/users/me", headers=_limits("actor", 5))
    FAKE.fail(200, {"uuid": CREATOR}, path="/v1/users/me", headers=_limits("actor", 8))
    client.request("GET", "/v1/users/me")
    client.request("GET", "/v1/users/me")
    assert _free_calls(client, clock) == 4, clock.slept
    FAKE.fail(200, {"uuid": CREATOR}, path="/v1/users/me", headers=_limits("actor", 10, 60))
    client.request("GET", "/v1/users/me")
    clock.slept.clear()
    assert _free_calls(client, clock) == 10, clock.slept


def case_a_header_learned_route_key_is_debited_by_every_call_on_its_route():
    clock = _Clock()
    client = _client(P0, clock)
    FAKE.fail(200, {"uuid": CREATOR}, path="/v1/users/me", headers=_limits("route", 1, limit=30))
    client.request("GET", "/v1/users/me")
    client.request("GET", "/v1/users/me")
    assert clock.slept == [], clock.slept
    assert _free_calls(client, clock) == 0 and clock.slept == [30.0], clock.slept


def case_a_refused_creator_call_never_resyncs_the_permitted_budget():
    for status in (401, 403, 404):
        clock = _Clock()
        client = _client(P0, clock)
        FAKE.fail(status, {"error": "Forbidden"}, path=f"/v1/creators/{CREATOR}/chats", headers=_limits("actor", 0, 60))
        try:
            client.request("GET", "/v1/creators/{c}/chats", path_params={"c": CREATOR})
            raise AssertionError(f"{status} went through")
        except FanvueAPIError as e:
            assert e.status == status, e
        assert _free_on(client, clock, "/v1/creators/{c}/chats", 5, c=CREATOR) == 5, (status, clock.slept)


class _LateHeaders:
    status_code, content = 429, b""

    def __init__(self, dispatched: threading.Event) -> None:
        self.dispatched = dispatched

    @property
    def headers(self) -> dict:
        self.dispatched.wait(1)
        return {"Retry-After": "121", "X-RateLimit-Scope": "actor"}

    def json(self) -> dict:
        return _TOO_MANY


class _Gated(_Held):
    def __init__(self) -> None:
        super().__init__()
        self.go, self.dispatched, self.first = threading.Event(), threading.Event(), True

    def request(self, method: str, url: str, **kw):
        if url.endswith("/v1/chats"):
            return super().request(method, url, **kw)
        if self.first:
            self.first = False
            self.entered.release()
            assert self.go.wait(30), "429 call never released"
            return _LateHeaders(self.dispatched)
        self.dispatched.set()
        return self.inner.request(method, url, **kw)


class _ParkClock(_Clock):
    def __init__(self) -> None:
        super().__init__()
        self.calls, self.parked = 0, threading.Event()

    def now(self) -> float:
        self.calls += 1
        if self.calls == 3:
            self.parked.set()
        return super().now()


def case_a_429_shuts_its_key_before_its_slot_wakes_a_waiter():
    gated = _Gated()
    creator = f"admission-settle-{next(_N)}"
    held = [_in_background(lambda: _client(P3, _Clock(), creator, gated).request("GET", "/v1/chats"))
            for _ in range(4)]
    first = _in_background(lambda: _limited(_client(P3, _Clock(), creator, gated)))
    for _ in range(5):
        assert gated.entered.acquire(timeout=10), "a call never reached the transport"
    outcome: list = []
    park = _ParkClock()

    def waiter() -> None:
        try:
            outcome.append(_client(P3, park, creator, gated).request("GET", "/v1/users/me"))
        except FanvueRateLimited as e:
            outcome.append(e)

    late = _in_background(waiter)
    assert park.parked.wait(10), "the waiter never parked on a full slot"
    gated.go.set()
    late.join(10)
    gated.release.set()
    for t in (*held, first):
        t.join(10)
        assert not t.is_alive()
    assert not gated.dispatched.is_set(), "the waiter was sent against a key the 429 had shut"
    assert isinstance(outcome[0], FanvueRateLimited) and outcome[0].code == "admission", outcome


def case_route_scope_headers_shut_only_the_route_key():
    clock = _Clock()
    client = _client(P0, clock)
    lists = "/v1/chats/lists/dynamic"
    FAKE.fail(200, {"data": []}, path=lists, headers={"X-RateLimit-Scope": "route", "RateLimit-Limit": "30",
                                                      "RateLimit-Remaining": "0", "RateLimit-Reset": "30"})
    client.request("GET", lists)
    client.request("GET", "/v1/users/me")
    assert clock.slept == [], clock.slept
    assert _free_on(client, clock, lists) == 0 and clock.slept == [30.0], clock.slept


def case_a_mass_history_page_costs_a_point_per_25_rows_rounded_up():
    for size, cost in ((1, 1), (15, 1), (25, 1), (26, 2), (50, 2)):
        clock = _Clock()
        client = _client(P3, clock)
        client.request("GET", "/v1/chats/mass-messages", query={"size": size})
        assert _free_calls(client, clock) == 30 - cost, (size, clock.slept)


def case_a_200_point_window_splits_70_60_40_30_and_p1_borrows_only_unused_p2_and_p3():
    bucket = _Bucket(200, True)
    assert bucket._caps() == [70, 60, 40, 30]
    assert [bucket.room(p) for p in (P0, P1, P2, P3)] == [200, 130, 70, 30]
    assert bucket.room(P1, borrow=False) == 60
    bucket.debit(P2, 70, 0.0)
    assert [bucket.room(p) for p in (P0, P1, P2, P3)] == [130, 60, 0, 0]
    bucket.debit(P1, 41, 0.0)
    assert bucket.room(P1) == TYPING_FLOOR - 1 and bucket.room(P0) == 89


_TYPING = "/v1/chats/{user_uuid}/typing"
_FAN = sorted(FAKE.creators[CREATOR].fans)[0]


def _typing_plan() -> _Plan:
    return _Plan("POST", _TYPING, None, {}, 2)


def _send_plan() -> _Plan:
    return _Plan("POST", "/v1/chats/{user_uuid}/message", None, {"text": "hi"}, 14)


def _typing(client: FanvueClient) -> None:
    client.request("POST", _TYPING, path_params={"user_uuid": _FAN}, json={}, shed=True)


def _typed(since: int) -> int:
    return sum(r["path"] == f"/v1/chats/{_FAN}/typing" for r in FAKE.requests[since:])


def _shed(client: FanvueClient) -> bool:
    try:
        _typing(client)
    except FanvueRateLimited as e:
        return e.code == "admission_shed"
    return False


def case_typing_keeps_p1s_own_last_20_points_even_while_p2_and_p3_lie_unspent():
    clock = _Clock()
    p1 = _client(P1, clock)
    _spend(p1, clock, 60 - TYPING_FLOOR)
    seen = len(FAKE.requests)
    _typing(p1)
    assert _typed(seen) == 1
    assert _shed(p1) and _typed(seen) == 1 and not clock.slept, clock.slept
    _spend(p1, clock, 70 + TYPING_FLOOR - 1)
    assert _free_calls(p1, clock) == 0 and clock.slept == [60.0], clock.slept


def case_typing_is_refused_while_a_p1_send_waits_out_a_route_cooldown():
    admission, send = Admission(), _send_plan()
    admission._block(send, "route", 5.0)
    seen: list[bool] = []

    def sleep(s: float) -> None:
        seen.append(admission.try_admit(P1, _typing_plan(), 0.0, TYPING_FLOOR) is None)
        raise _Deferred(s)
    with contextlib.suppress(_Deferred):
        admission.admit(P1, send, lambda: 0.0, sleep)
    assert seen == [True], "typing was admitted while a P1 send waited"
    assert admission.try_admit(P1, _typing_plan(), 0.0, TYPING_FLOOR) is not None


def case_typing_leaves_one_non_p0_slot_free_while_requests_stay_in_flight():
    clock, held = _Clock(), _Held()
    creator = f"admission-spare-{next(_N)}"
    lows = []
    for n in range(IN_FLIGHT - 2):
        lows.append(_in_background(lambda: _client(P3, clock, creator, held).request("GET", "/v1/chats")))
        assert held.entered.acquire(timeout=10), "a P3 call never reached the transport"
        if n == IN_FLIGHT - 4:
            seen = len(FAKE.requests)
            _typing(_client(P1, clock, creator, held))
            assert _typed(seen) == 1
    seen = len(FAKE.requests)
    assert _shed(_client(P1, clock, creator, held)) and _typed(seen) == 0
    assert _client(P1, clock, creator, held).request("GET", "/v1/users/me")["uuid"] == CREATOR
    held.release.set()
    for t in lows:
        t.join(10)
        assert not t.is_alive()
    assert not clock.slept, clock.slept


def case_a_typing_429_posts_once_and_never_sleeps_for_a_retry():
    clock = _Clock()
    p1 = _client(P1, clock)
    FAKE.fail(429, {"error": "rate_limited"}, path=f"/v1/chats/{_FAN}/typing", headers={"Retry-After": "0"})
    seen = len(FAKE.requests)
    with contextlib.suppress(FanvueRateLimited):
        _typing(p1)
        raise AssertionError("a 429 typing call answered as sent")
    assert _typed(seen) == 1 and not clock.slept, (FAKE.requests[seen:], clock.slept)


class _NoToken(StaticGrant):
    def __init__(self) -> None:
        super().__init__("", FAKE.client_id)

    def lease(self):
        raise RuntimeError("grant unreadable")


def case_a_call_that_fails_before_http_gives_back_its_point_and_slot():
    clock = _Clock()
    client = FanvueClient(_NoToken(), FAKE.transport(), creator=f"admission-refund-{next(_N)}",
                          clock=clock.now, sleep=clock.sleep, priority=lambda: P1)
    seen = len(FAKE.requests)
    for call in (lambda: client.request("GET", "/v1/users/me"), lambda: _typing(client)):
        with contextlib.suppress(RuntimeError):
            call()
            raise AssertionError("the call went out without a token")
    bucket = client.admission()._buckets["actor"]
    assert (client.admission().in_flight, bucket.used, len(FAKE.requests)) == (0, [0, 0, 0, 0], seen), bucket.used


class _Deferred(Exception):
    pass


def _defer(s: float) -> None:
    raise _Deferred(s)


def case_a_mixed_load_trace_admits_every_send_in_its_window_and_sheds_typing_first():
    admission = Admission()
    sweep = _Plan("GET", "/v1/chats/{user_uuid}/messages", None, None, 0)
    batch = _Plan("POST", "/v1/chats/messages/batch", None, {"chatUuids": [_FAN] * 50}, 100)
    load: list[tuple[float, int, str, _Plan]] = []
    for minute in range(3):
        at = minute * WINDOW_S
        load.append((at, P2, "poll", _Plan("GET", "/v1/chats/unread", None, None, 0)))
        for tick in range(6):
            load += [(at + tick * 10, P2, "poll", _Plan("GET", "/v1/chats", None, None, 0)),
                     (at + tick * 10, P2, "poll", batch)]
            load += [(at + tick * 10 + 0.5, P2, "sweep", sweep)] * 6
        for reply in range(12):
            for part in range(3):
                load += [(at + 2 + reply * 5 + part, P1, "typing", _typing_plan()),
                         (at + 2 + reply * 5 + part + 0.1, P1, "send", _send_plan())]
        load += [(at + 1 + click * 3, P0, "send", _send_plan()) for click in range(20)]
    load.append((30.2, P1, "send", _Plan("POST", "/v1/chats/mass-messages", None, {"text": "hi"}, 14)))
    load.sort(key=lambda e: e[0])
    assert [e[2] for e in load].count("send") == 3 * (12 * 3 + 20) + 1
    asked: dict[tuple[int, str], int] = {}
    got: dict[tuple[int, str], int] = {}
    for at, prio, kind, plan in load:
        window = int(at // WINDOW_S)
        asked[window, kind] = asked.get((window, kind), 0) + 1
        if kind == "typing":
            admitted = admission.try_admit(prio, plan, at, TYPING_FLOOR) is not None
        else:
            try:
                admission.admit(prio, plan, lambda at=at: at, _defer)
                admitted = True
            except _Deferred:
                admitted = False
        if admitted:
            got[window, kind] = got.get((window, kind), 0) + 1
            admission.settle(plan, 200, {}, at, 0.0)
    for window in range(3):
        assert got[window, "send"] == asked[window, "send"], (window, got, asked)
        assert 0 < got[window, "typing"] < asked[window, "typing"], (window, got, asked)
        assert got[window, "sweep"] < asked[window, "sweep"], (window, got, asked)


if __name__ == "__main__":
    _harness.run()
