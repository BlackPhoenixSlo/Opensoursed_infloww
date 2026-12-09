from __future__ import annotations

import base64
import contextvars
import json as jsonlib
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Literal, Protocol, overload
from urllib.parse import quote

import requests


class FanvueUnwanted(Exception):
    pass


class FanvueAPIError(Exception):
    status_code = 502

    def __init__(self, method: str = "", path_template: str = "", status: int | None = None,
                 code: str | None = None, retry_after: str | None = None) -> None:
        self.method, self.path_template, self.status, self.code = method, path_template, status, code
        self.retry_after = retry_after
        super().__init__(f"{method} {path_template} answered {status} {code or ''}".strip())


class FanvueAuthDead(FanvueAPIError):
    def __init__(self, method: str = "", path_template: str = "", status: int | None = None,
                 code: str | None = None, retry_after: str | None = None, *, grant_path: str | None = None,
                 grant_id: str | None = None, generation: int | None = None, revision: int | None = None) -> None:
        super().__init__(method, path_template, status, code, retry_after)
        self.grant_path, self.grant_id, self.generation, self.revision = grant_path, grant_id, generation, revision


class FanvueAppConfigError(FanvueAPIError):
    pass


class FanvueRateLimited(FanvueAPIError):
    pass


class FanvueNotFound(FanvueAPIError):
    pass


class FanvueUnavailable(FanvueAPIError):
    pass


class FanvueUnreachable(FanvueAPIError):
    pass


class FanvueInProgress(FanvueAPIError):
    pass


class FanvueGrantBusy(FanvueUnavailable):
    pass


class FanvueConflict(FanvueAPIError):
    status_code = 409
    error = "conflict"

    def __init__(self, path_template: str, message: str, method: str = "GET") -> None:
        super().__init__(method, path_template)
        self.message = message


class FanvueCursorLost(FanvueConflict):
    error = "cursor_lost"


class FanvueNoteConflict(FanvueConflict):
    error = "note_block_twice"


class FanvueBadRequest(FanvueConflict):
    status_code = 400
    error = "bad_date"


class FanvueRefused(FanvueAPIError):
    status_code = 501
    prefix = "platform_lacks:"

    def __init__(self, name: str, why: str = "") -> None:
        self.name, self.why = name, why
        self.reason = f"{self.prefix}{name}"
        super().__init__(status=501, code=self.reason)
        self.args = (self.reason,)


class FanvueUnsupported(FanvueRefused):
    pass


class FanvueBlocked(FanvueRefused):
    prefix = "not_built:"


API_BASE = "https://api.fanvue.com"
API_VERSION = "2025-06-26"
AUTHORIZE_URL = "https://auth.fanvue.com/oauth2/auth"
TOKEN_URL = "https://auth.fanvue.com/oauth2/token"
SYSTEM_SCOPES = ("openid", "offline_access", "offline")
SCOPES = (*SYSTEM_SCOPES, "read:self", "read:chat", "write:chat", "read:fan", "read:insights", "read:media",
          "write:media", "read:post", "write:post", "read:creator", "write:creator", "read:tracking_links",
          "write:tracking_links", "read:experience", "write:experience")
_STATUS_ERRORS: dict[int, type[FanvueAPIError]] = {401: FanvueAuthDead, 404: FanvueNotFound, 429: FanvueRateLimited}


MASS_HISTORY_ROWS_PER_POINT = 25
BATCH_CHATS_PER_POINT = 10
BATCH_CAP = 20
BATCH_BODY_MAX = 16_384
_PARAM = re.compile(r"\{[^}]*\}")
_CREATOR_ROUTE = re.compile(r"^/creators/[^/]+/")


def mass_history_charge(page_size: int) -> int:
    return -(-int(page_size) // MASS_HISTORY_ROWS_PER_POINT)


def batch_charge(chats: Any, size: int) -> int:
    # Fanvue rate-limit doc: a batch body over 16,384 bytes costs the full 20.
    if not isinstance(chats, list) or size > BATCH_BODY_MAX:
        return BATCH_CAP
    return min(BATCH_CAP, max(1, -(-len(chats) // BATCH_CHATS_PER_POINT)))


def _agency_chats(body: Any) -> list | None:
    creators = body.get("creators") if isinstance(body, dict) else None
    if not isinstance(creators, list) or not all(isinstance(c, dict) for c in creators):
        return None
    chats = [c.get("chatUuids") for c in creators]
    return None if not all(isinstance(c, list) for c in chats) else [u for c in chats for u in c]


def _route(path_template: str) -> str:
    path = _PARAM.sub("{}", path_template)
    path = path[3:] if path.startswith("/v1/") else path
    return _CREATOR_ROUTE.sub("/creators/{}/", path)


def charge(method: str, route: str, query: Mapping[str, Any] | None, body: Any, size: int) -> int:
    if method == "POST" and route.removeprefix("/creators/{}") == "/chats/messages/batch":
        return batch_charge(body.get("chatUuids") if isinstance(body, dict) else None, size)
    if method == "POST" and route == "/agencies/chats/messages/batch":
        return batch_charge(_agency_chats(body), size)
    if method == "GET" and route == "/chats/mass-messages":
        return mass_history_charge((query or {}).get("size") or 1)
    return 1


ROUTE_LIMITS: dict[tuple[str, str], tuple[int, bool]] = {
    ("POST", "/onboarding/creators"): (10, False),
    ("POST", "/chats/statuses"): (80, False),
    ("POST", "/creators/{}/chats/statuses"): (80, False),
    ("GET", "/creators/{}/subscribers/online"): (80, False),
    ("GET", "/creators/{}/media/uploads/{}/parts/{}/url"): (1000, False),
    ("POST", "/webhooks/test"): (30, True),
    ("GET", "/chats/lists/dynamic/dimensions"): (30, True),
    ("GET", "/chats/lists/dynamic/memory-topics"): (30, True),
    ("POST", "/chats/lists/dynamic/preview/count"): (60, True),
    ("POST", "/chats/lists/dynamic/preview/members"): (60, True),
    ("POST", "/chats/lists/dynamic/translate"): (10, True),
    ("POST", "/chats/lists/dynamic"): (20, True),
    ("GET", "/chats/lists/dynamic"): (30, True),
    ("GET", "/chats/lists/dynamic/{}"): (30, True),
    ("PATCH", "/chats/lists/dynamic/{}"): (20, True),
    ("DELETE", "/chats/lists/dynamic/{}"): (20, True),
    ("GET", "/chats/lists/dynamic/{}/members"): (60, True),
}


class _Plan:
    def __init__(self, method: str, path_template: str, query: Mapping[str, Any] | None, body: Any,
                 size: int) -> None:
        self.method, self.path_template = method, path_template
        route = _route(path_template)
        twin = route.removeprefix("/creators/{}")
        hit = next(((m, r) for m, r in ((method, route), (method, twin)) if (m, r) in ROUTE_LIMITS), None)
        self.route = f"route:{' '.join(hit or (method, route))}"
        self.route_limit, also_default = ROUTE_LIMITS[hit] if hit else (None, True)
        self.default = ("creator" if twin != route else "actor") if also_default else None
        self.cost = charge(method, route, query, body, size)
        self.keys = tuple(k for k in (self.default, self.route if hit else None) if k)


P0, P1, P2, P3 = 0, 1, 2, 3
SHARES = (70, 60, 40, 30)
WINDOW_S = 60.0
DEFAULT_LIMIT = 200
WAIT_MAX_S = 120.0
IN_FLIGHT = 6
SLOT_POLL_S = 0.1
TYPING_FLOOR = 20
RECHECK_FRESH_S = 1.0
RECHECK_ROUNDS = 3


@dataclass
class Purse:
    left: int
    reserve: int
    blocking: int = 0


PURSE: contextvars.ContextVar[Purse | None] = contextvars.ContextVar("fanvue_purse", default=None)


class _Bucket:
    def __init__(self, limit: int, shared: bool) -> None:
        self.limit, self.shared = limit, shared
        self.ends: float | None = None
        self.blocked_until = 0.0
        self.external = 0
        self.used = [0, 0, 0, 0]

    def _roll(self, now: float) -> None:
        if self.ends is not None and now >= self.ends:
            self.ends, self.external, self.used = None, 0, [0, 0, 0, 0]

    def _caps(self) -> list[int]:
        caps = [self.limit * s // sum(SHARES) for s in SHARES]
        caps[P0] += self.limit - sum(caps)
        return caps

    def _free(self) -> list[int]:
        return [max(0, c - u) for c, u in zip(self._caps(), self.used)]

    def room(self, prio: int, borrow: bool = True) -> int:
        total = self.limit - sum(self.used) - self.external
        if not self.shared:
            return total
        free = self._free()
        return min(total, free[prio] + (0 if prio == P3 or not borrow else sum(free[prio + 1:])))

    def wait(self, prio: int, cost: int, now: float) -> float:
        self._roll(now)
        blocked = max(0.0, self.blocked_until - now)
        if self.room(prio) >= cost:
            return blocked
        return max(blocked, math.inf if self.ends is None else self.ends - now)

    def resync(self, limit: int | None, remaining: int, reset_in: float, now: float) -> None:
        self._roll(now)
        self.limit = limit if limit and limit > 0 else self.limit
        ends = now + max(0.0, reset_in)
        if self.ends is None or ends > self.ends + 1:
            self.used, self.external = [0, 0, 0, 0], 0
        self.ends = ends
        self.external = max(self.external, self.limit - remaining - sum(self.used))

    def debit(self, prio: int, cost: int, now: float) -> list[int]:
        if self.ends is None:
            self.ends = now + WINDOW_S
        took = [0, 0, 0, 0]
        if self.shared:
            free = self._free()
            for share in (prio, *(() if prio == P3 else range(P3, prio, -1))):
                took[share] = min(cost, free[share])
                cost -= took[share]
        took[prio if self.shared else P0] += cost
        self.used = [u + t for u, t in zip(self.used, took)]
        return took

    def refund(self, ends: float | None, took: list[int]) -> None:
        if self.ends == ends:
            self.used = [max(0, u - t) for u, t in zip(self.used, took)]


Reservation = list[tuple[_Bucket, float | None, list[int]]]


class Admission:
    def __init__(self) -> None:
        self._lock = threading.Condition()
        self._buckets: dict[str, _Bucket] = {}
        self.in_flight = 0
        self.slots_blocked_until = 0.0
        self.waiters = [0, 0, 0, 0]

    def _bucket(self, key: str, plan: _Plan) -> _Bucket:
        if key not in self._buckets:
            shared = key in ("actor", "creator")
            self._buckets[key] = _Bucket(DEFAULT_LIMIT if shared else plan.route_limit or DEFAULT_LIMIT, shared)
        return self._buckets[key]

    def _ready(self, prio: int, plan: _Plan, now: float) -> tuple[list[_Bucket], float]:
        buckets = [self._bucket(k, plan) for k in plan.keys]
        if plan.route not in plan.keys and plan.route in self._buckets:
            buckets.append(self._buckets[plan.route])
        return buckets, max([b.wait(prio, plan.cost, now) for b in buckets] + [self.slots_blocked_until - now, 0.0])

    def _take(self, prio: int, plan: _Plan, buckets: list[_Bucket], now: float,
              spare: int = 0) -> Reservation | None:
        if self.in_flight + spare >= IN_FLIGHT - (prio != P0):
            return None
        self.in_flight += 1
        held: Reservation = []
        for b in buckets:
            took = b.debit(prio, plan.cost, now)
            held.append((b, b.ends, took))
        return held

    def admit(self, prio: int, plan: _Plan, clock: Callable[[], float],
              sleep: Callable[[float], None], max_wait: float | None = None) -> Reservation:
        deadline = clock() + (WAIT_MAX_S if max_wait is None else min(WAIT_MAX_S, max_wait))
        queued = False
        try:
            while True:
                with self._lock:
                    now = clock()
                    buckets, wait = self._ready(prio, plan, now)
                    if wait <= 0 and (held := self._take(prio, plan, buckets, now)) is not None:
                        return held
                    if not queued:
                        queued = True
                        self.waiters[prio] += 1
                    if wait <= 0:
                        if now >= deadline:
                            raise FanvueRateLimited(plan.method, plan.path_template, None, "admission",
                                                    retry_after="1")
                        self._lock.wait(min(SLOT_POLL_S, deadline - now))
                        continue
                if now + wait > deadline:
                    raise FanvueRateLimited(plan.method, plan.path_template, None, "admission",
                                            retry_after=str(math.ceil(wait) if math.isfinite(wait) else int(WINDOW_S)))
                sleep(wait)
        finally:
            if queued:
                with self._lock:
                    self.waiters[prio] -= 1

    def _open(self, prio: int, plan: _Plan, now: float, floor: int, borrow: bool) -> list[_Bucket] | None:
        buckets, wait = self._ready(prio, plan, now)
        if wait > 0 or any(self.waiters[:prio + 1]) or any(b.room(prio, borrow) < floor for b in buckets):
            return None
        return buckets

    def try_admit(self, prio: int, plan: _Plan, now: float, floor: int, borrow: bool = False) -> Reservation | None:
        with self._lock:
            buckets = self._open(prio, plan, now, floor, borrow)
            return None if buckets is None else self._take(prio, plan, buckets, now, spare=1)

    def roomy(self, prio: int, plan: _Plan, now: float, floor: int) -> bool:
        with self._lock:
            return self._open(prio, plan, now, floor, False) is not None \
                and self.in_flight + 1 < IN_FLIGHT - (prio != P0)

    def spare(self, prio: int, plan: _Plan, now: float) -> int:
        with self._lock:
            buckets, wait = self._ready(prio, plan, now)
            return 0 if wait > 0 else min(b.room(prio) for b in buckets)

    def cancel(self, held: Reservation) -> None:
        with self._lock:
            for bucket, ends, took in held:
                bucket.refund(ends, took)
            self.in_flight -= 1
            self._lock.notify_all()

    def _scoped(self, plan: _Plan, scope: str) -> tuple[str, _Bucket]:
        key = plan.route if scope == "route" or plan.default is None else plan.default
        return key, self._bucket(key, plan)

    def _block(self, plan: _Plan, scope: str, until: float) -> str:
        if scope == "concurrency":
            self.slots_blocked_until = max(self.slots_blocked_until, until)
            return scope
        key, bucket = self._scoped(plan, scope)
        bucket.blocked_until = max(bucket.blocked_until, until)
        return key

    def _resync(self, plan: _Plan, scope: str, headers: Mapping[str, str], now: float) -> None:
        remaining = _int(headers.get("ratelimit-remaining") or headers.get("x-ratelimit-remaining"))
        reset_in = _int(headers.get("ratelimit-reset"))
        if reset_in is None and (absolute := _int(headers.get("x-ratelimit-reset"))) is not None:
            reset_in = absolute - time.time()
        if scope == "concurrency" or (scope != "route" and plan.default is None) or None in (remaining, reset_in):
            return
        self._scoped(plan, scope)[1].resync(
            _int(headers.get("ratelimit-limit") or headers.get("x-ratelimit-limit")), remaining, reset_in, now)

    def settle(self, plan: _Plan, status: int | None, headers: Mapping[str, str], now: float,
               wait: float) -> str | None:
        scope = str(headers.get("x-ratelimit-scope") or "").lower()
        with self._lock:
            try:
                # Fanvue rate-limit doc: a 403/404 refusal reports the separate refused-calls budget.
                if status is not None and (200 <= status < 300 or status == 429):
                    self._resync(plan, scope, headers, now)
                return self._block(plan, scope, now + wait) if status == 429 else None
            finally:
                self.in_flight -= 1
                self._lock.notify_all()


_admissions: dict[tuple[str, str], Admission] = {}
_admissions_lock = threading.Lock()


def admission_for(client_id: str, creator: str) -> Admission:
    with _admissions_lock:
        return _admissions.setdefault((client_id, creator), Admission())


@dataclass(frozen=True)
class Lease:
    token: str = field(repr=False)
    grant_id: str | None = None
    generation: int | None = None
    revision: int | None = None


class GrantSource(Protocol):
    def client_id(self) -> str: ...

    def lease(self) -> Lease: ...

    def force_refresh(self, used: Lease) -> Lease | None: ...

    def dead(self, err: FanvueAuthDead, used: Lease) -> FanvueAuthDead: ...


class StaticGrant:
    def __init__(self, access_token: str, client_id: str) -> None:
        self._token, self._client_id = access_token, client_id

    def client_id(self) -> str:
        return self._client_id

    def lease(self) -> Lease:
        return Lease(self._token)

    def force_refresh(self, used: Lease) -> Lease | None:
        return None

    def dead(self, err: FanvueAuthDead, used: Lease) -> FanvueAuthDead:
        return err


class FanvueClient:
    timeout_s = 30

    def __init__(self, grant_store: GrantSource, transport: Any, *, creator: str,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 priority: Callable[[], int] = lambda: P1) -> None:
        self.grant_store, self.transport, self.creator = grant_store, transport, creator
        self.clock, self.sleep, self.priority = clock, sleep, priority
        self._admission: Admission | None = None

    def admission(self) -> Admission:
        if self._admission is None:
            self._admission = admission_for(self.grant_store.client_id(), self.creator)
        return self._admission

    def spare(self, prio: int, method: str, path_template: str) -> int:
        return self.admission().spare(prio, _Plan(method, path_template, None, None, 0), self.clock())

    def roomy(self, prio: int, method: str, path_template: str, reserve: int) -> bool:
        plan = _Plan(method, path_template, None, None, 0)
        return self.admission().roomy(prio, plan, self.clock(), plan.cost + reserve)

    @overload
    def request(self, method: str, path_template: str, *, path_params: Mapping[str, str] | None = None,
                query: Mapping[str, Any] | None = None, json: Any = None, delivery: bool = False,
                shed: bool = False, prio: int | None = None, go: Callable[[], bool] | None = None,
                idempotency_key: str | None = None, before_attempt: Callable[[], None] | None = None,
                raw: bytes | None = None, deadline: float | None = None, optional_scope: bool = False,
                plain: Literal[True]) -> str: ...

    @overload
    def request(self, method: str, path_template: str, *, path_params: Mapping[str, str] | None = None,
                query: Mapping[str, Any] | None = None, json: Any = None, delivery: bool = False,
                shed: bool = False, prio: int | None = None, go: Callable[[], bool] | None = None,
                idempotency_key: str | None = None, before_attempt: Callable[[], None] | None = None,
                raw: bytes | None = None, deadline: float | None = None, optional_scope: bool = False,
                plain: Literal[False] = False) -> dict: ...

    def request(self, method: str, path_template: str, *, path_params: Mapping[str, str] | None = None,
                query: Mapping[str, Any] | None = None, json: Any = None, delivery: bool = False,
                shed: bool = False, prio: int | None = None, go: Callable[[], bool] | None = None,
                idempotency_key: str | None = None, before_attempt: Callable[[], None] | None = None,
                raw: bytes | None = None, deadline: float | None = None, optional_scope: bool = False,
                plain: bool = False) -> Any:
        if delivery and deadline is not None:
            raise ValueError("delivery and deadline cannot be combined")
        path = path_template.format(**{k: quote(str(v), safe="") for k, v in (path_params or {}).items()})
        if raw is not None:
            payload, json = raw, jsonlib.loads(raw)
        else:
            payload = None if json is None else jsonlib.dumps(json).encode()
        admission, waited = self.admission(), set()
        plan = _Plan(method, path_template, query, json, len(payload or b""))
        renewed: set[tuple[str | None, int | None, int | None]] = set()
        level = self.priority() if prio is None else max(self.priority(), prio)
        stale = 0
        purse = PURSE.get()
        optional = purse is not None and not purse.blocking
        if purse is not None and not optional:
            purse.blocking -= 1
        while True:
            if before_attempt is not None:
                before_attempt()
                checked = self.clock()
            slept: list[float] = []
            if optional:
                floor = plan.cost if plan.cost <= purse.left else plan.cost + purse.reserve
                if (held := admission.try_admit(level, plan, self.clock(), floor, borrow=True)) is None:
                    raise FanvueRateLimited(method, path_template, None, "admission_shed")
            elif not shed:
                held = admission.admit(level, plan, self.clock, lambda s: (slept.append(s), self.sleep(s)),
                                       None if deadline is None else deadline - self.clock())
            elif (held := admission.try_admit(level, plan, self.clock(), TYPING_FLOOR)) is None:
                raise FanvueRateLimited(method, path_template, None, "admission_shed")
            if before_attempt is not None and (slept or self.clock() - checked > RECHECK_FRESH_S):
                admission.cancel(held)
                if (stale := stale + 1) > RECHECK_ROUNDS:
                    raise FanvueRateLimited(method, path_template, None, "admission", retry_after="1")
                continue
            r, sent, abandoned = None, False, False

            def settle(answer: Any) -> tuple[float, str | None]:
                seen = {k.lower(): v for k, v in (getattr(answer, "headers", None) or {}).items()}
                status = getattr(answer, "status_code", None)
                wait = retry_after(seen.get("retry-after")) if status == 429 else 0.0
                return wait, admission.settle(plan, status, seen, self.clock(), wait)

            def release_late(answer: Any, held: Reservation = held) -> None:
                if sent:
                    settle(answer)
                else:
                    admission.cancel(held)
            try:
                if go is not None and not go():
                    raise FanvueUnwanted
                lease = self.grant_store.lease()
                left = math.inf if deadline is None else deadline - self.clock()
                if left <= 0:
                    raise FanvueUnwanted
                timeout = min(self.timeout_s, left)
                headers = {"Authorization": f"Bearer {lease.token}",
                           "X-Fanvue-API-Version": API_VERSION,
                           **({"Content-Type": "application/json"} if payload is not None else {}),
                           **({"Idempotency-Key": idempotency_key} if idempotency_key else {})}
                def call() -> Any:
                    nonlocal sent
                    sent = True
                    answer = _send(self.transport, method, f"{API_BASE}{path}", params=dict(query or {}) or None,
                                   data=payload, headers=headers, timeout=timeout)
                    # 409 on a keyed POST may follow a delivered first attempt: uncertain, never a 4xx refusal.
                    if idempotency_key and answer.status_code == 409:
                        raise FanvueInProgress(method, path_template, 409, _api_code(_raw_code(answer)))
                    return answer
                if delivery:
                    from send_tripwire import leave
                    r = leave(call, delivery=True, before_tunnel=lambda e: isinstance(e, requests.ConnectTimeout))
                elif deadline is not None:
                    r = _within_wall_clock(call, left, release_late)
                else:
                    r = call()
            except (requests.Timeout, requests.ConnectionError) as e:
                abandoned = isinstance(e, _Abandoned)
                raise FanvueUnreachable(method, path_template, None, "fanvue_unreachable") from e
            finally:
                if abandoned:
                    pass
                elif not sent:
                    admission.cancel(held)
                else:
                    wait, key = settle(r)
                if sent and purse is not None:
                    purse.left = max(0, purse.left - plan.cost)
            if not (shed or optional) and r.status_code == 429 and wait <= WAIT_MAX_S and key not in waited \
                    and (purse is None or purse.left >= plan.cost):
                waited.add(key)
                continue
            if r.status_code < 400:
                if plain:
                    return r.content.decode()
                return r.json() if r.content else {}
            err = _error_for(method, path_template, r)
            if optional_scope and err.code == "missing_scope":
                raise FanvueAPIError(method, path_template, r.status_code, err.code)
            if not isinstance(err, FanvueAuthDead):
                raise err
            used = (lease.grant_id, lease.generation, lease.revision)
            if r.status_code == 401 and used not in renewed:
                fresh = self.grant_store.force_refresh(lease)
                if fresh is not None:
                    if (fresh.grant_id, fresh.generation) == used[:2]:
                        renewed.add((fresh.grant_id, fresh.generation, fresh.revision))
                    continue
            raise self.grant_store.dead(err, lease)


class _Abandoned(requests.Timeout):
    pass


def _within_wall_clock(call: Callable[[], Any], left: float, release_late: Callable[[Any], None]) -> Any:
    box: dict[str, Any] = {}
    guard = threading.Lock()

    def run() -> None:
        try:
            box["r"] = call()
        except BaseException as e:
            box["e"] = e
        finally:
            with guard:
                box["done"] = True
                late = "abandoned" in box
            if late:
                release_late(box.get("r"))
    worker = threading.Thread(target=run, daemon=True, name="fanvue-deadline-call")
    worker.start()
    worker.join(left)
    with guard:
        if "done" not in box:
            box["abandoned"] = True
            raise _Abandoned("Fanvue call overran its deadline")
    if "e" in box:
        raise box["e"]
    return box["r"]


def _int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def retry_after(value: object) -> float:
    try:
        return max(0, int(str(value).strip()))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(str(value)).timestamp() - time.time())
    except (TypeError, ValueError, IndexError, OverflowError):
        return 1.0


def _error_for(method: str, path_template: str, r: Any) -> FanvueAPIError:
    raw = _raw_code(r)
    if r.status_code == 403 and raw == "Insufficient scopes":
        return FanvueAuthDead(method, path_template, r.status_code, "missing_scope")
    code = _api_code(raw)
    cls = FanvueAppConfigError if code == "invalid_client" else _STATUS_ERRORS.get(r.status_code, FanvueAPIError)
    return cls(method, path_template, r.status_code, code, retry_after=(r.headers or {}).get("Retry-After"))


def _api_code(raw: str | None) -> str | None:
    return raw if raw in API_ERRORS else None


def _raw_code(r: Any) -> str | None:
    try:
        body = r.json()
    except ValueError:
        return None
    code = body.get("error") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


_B64TOKEN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")


def token_shaped(token: object) -> bool:
    return isinstance(token, str) and _B64TOKEN.fullmatch(token) is not None


def _send(transport: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return transport.request(*args, **kwargs)
    except (requests.Timeout, requests.ConnectionError):
        raise
    except requests.RequestException as e:
        text = f"Fanvue request failed before an answer ({type(e).__name__})"
        try:
            scrubbed = type(e)(text)
        except Exception:
            scrubbed = requests.RequestException(text)
        raise scrubbed from None


MEDIA_STATUSES = frozenset({"created", "processing", "ready", "error"})


def media_status(raw: object) -> str:
    return raw if isinstance(raw, str) and raw in MEDIA_STATUSES else "unknown"


_CODE = re.compile(r"[a-z0-9_]{1,40}")
_HEX_RUN = re.compile(r"[0-9a-f]{12}")


def safe_code(code: object) -> str | None:
    c = str(code or "").lower()
    return c if _CODE.fullmatch(c) and not _HEX_RUN.search(c) else None


API_ERRORS = frozenset({"not_found", "unauthorized", "FORBIDDEN", "invalid_client", "missing_api_version",
                        "invalid_uuid", "invalid_size", "invalid_text", "invalid_limit", "invalid_body", "invalid_since",
                        "invalid_media_uuids", "rate_limited"})
OAUTH_ERRORS = frozenset({"invalid_request", "invalid_client", "invalid_grant", "unauthorized_client",
                          "unsupported_grant_type", "invalid_scope", "access_denied", "server_error",
                          "temporarily_unavailable"})


@dataclass(frozen=True)
class TokenReply:
    status: int
    body: dict | None = field(repr=False)
    code: str | None


_NO_ENV_PROXY = {"http": None, "https": None, "all": None}


def token_post(transport: Any, keys: tuple[str, str], data: Mapping[str, str], timeout: float) -> TokenReply:
    basic = base64.b64encode(f"{keys[0]}:{keys[1]}".encode()).decode()
    r = _send(transport, "POST", TOKEN_URL, headers={"Authorization": f"Basic {basic}"}, data=dict(data),
              timeout=timeout, allow_redirects=False, proxies=_NO_ENV_PROXY)
    try:
        body = r.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else None
    code = body.get("error") if body is not None else None
    return TokenReply(r.status_code, body, code if isinstance(code, str) and code in OAUTH_ERRORS else None)


def expires_in(body: Mapping[str, Any]) -> float | None:
    v = body.get("expires_in")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        return None
    return float(v)
