from __future__ import annotations

import asyncio
import collections
import contextlib
import ipaddress
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import urlsplit

import events_decide as ed
import push_decide as pd
import push_fan_names
import push_native
import push_notice as pn
import push_scope
import split_inbox

log = logging.getLogger("of-relay.push")

N_WORKERS = 8
INBOX_MAX = 20000
WORKER_MAX = 2000
RETRY_TASKS = 1000
JWT_CACHE_S = 3600
JWT_EXP_S = 12 * 3600
PLATFORM_TTL_S = 60.0
SENT_PRUNE_S = 3600
FAN_NAME_TIMEOUT_S = 0.2
CURRENCY_TIMEOUT_S = 1.0
FAN_NAME_WARN_S = 60
WARM_START_TIMEOUT_S = 2.0
RESCOPE = frozenset({"assignment_changed", "sessions_revoked"})
_DEFAULT_KEY = Path(__file__).resolve().parent / "secrets" / "vapid_private.pem"


@dataclass(slots=True)
class Sub:
    id: str
    endpoint: str
    p256dh: str
    auth: str
    kind: str
    principal_id: str
    issued_ms: int
    types: frozenset
    platforms: dict
    native: tuple[str, str, str] | None = None
    seen: pd.Seen = field(default_factory=pd.Seen)
    updated_at: str = ""

    @property
    def provider(self) -> str | None:
        return self.native[0] if self.native is not None else None


_subs: dict[str, Sub] = {}
_dead: dict[tuple[str, str], str] = {}
_inbox: asyncio.Queue | None = None
_workers: list[asyncio.Queue] = []
_tasks: set[asyncio.Task] = set()
_retries: set[asyncio.Task] = set()
_client: Any = None
_start_lock: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None
_db_warned = False
_fan_name_warn_at: dict[int, float] = {}
_disabled: str | None = None
_platforms: dict[str, tuple[float, str]] = {}
_currencies: dict[str, tuple[float, str | None]] = {}
_currency_reads: dict[str, asyncio.Task] = {}
_marks: tuple[float, dict[str, str]] | None = None
_lat_ms: collections.deque = collections.deque(maxlen=1000)
_n = collections.Counter()
HOSTS = pd.parse_hosts(os.environ.get("PUSH_ENDPOINT_HOSTS"))



def offer(frame: dict) -> None:
    try:
        k = ed.first_key(frame)
        if k in RESCOPE:
            push_scope.clear()
        elif _inbox is not None and k in pn.TYPES and _subs:
            _put(_inbox, (time.monotonic(), frame))
    except Exception:
        log.debug("push offer failed", exc_info=True)


def _put(q: asyncio.Queue, item: Any, on_drop: Any = None) -> None:
    try:
        q.put_nowait(item)
        return
    except asyncio.QueueFull:
        pass
    _n["dropped"] += 1
    with contextlib.suppress(asyncio.QueueEmpty):
        old = q.get_nowait()
        if on_drop is not None:
            on_drop(old)
    with contextlib.suppress(asyncio.QueueFull):
        q.put_nowait(item)


Binding = tuple[str, str, int]


class _Job(NamedTuple):
    t0: float
    sub_id: str
    notice: pn.Notice
    attempt: int
    durable: bool
    bound: Binding
    seen: pd.Seen
    platform: str
    src_s: float | None = None


def _binding(sub: Sub) -> Binding:
    return sub.kind, sub.principal_id, sub.issued_ms


def _current(sub_id: str, bound: Binding) -> Sub | None:
    sub = _subs.get(sub_id)
    return sub if sub is not None and _binding(sub) == bound else None


def _to_worker(job: _Job) -> None:
    _put(_workers[pd.shard(job.sub_id, N_WORKERS)], job, _release)


def _release(job: _Job) -> None:
    job.seen.discard(job.notice.tag)


def _skip(job: _Job, counter: str = "skipped") -> None:
    _n[counter] += 1
    _release(job)


def _spawn(coro: Any, bag: set) -> asyncio.Task:
    t = asyncio.get_running_loop().create_task(coro)
    bag.add(t)
    t.add_done_callback(bag.discard)
    return t



async def _platform(aid: str) -> str | None:
    hit = _platforms.get(aid)
    now = time.monotonic()
    if hit is None or now - hit[0] > PLATFORM_TTL_S:
        import accounts
        try:
            hit = (now, await asyncio.to_thread(accounts.get_platform, aid, strict=True))
        except Exception:
            log.warning("push platform read failed account=%s", aid, exc_info=True)
            return None
        _platforms[aid] = hit
    return hit[1]


async def _currency(frame: dict) -> str | None:
    import platforms
    row, aid = pn.money_row(frame), str(frame.get("__account_id") or "")
    if row is None or not aid:
        return "USD"
    platform = await _platform(aid)
    if platform is None or platforms.get(platform).usd_ledger:
        return "USD"
    if isinstance(own := row.get("currency"), str) and own:
        return own
    hit = _currencies.get(aid)
    if hit is None or time.monotonic() - hit[0] > PLATFORM_TTL_S:
        task = _currency_reads.get(aid)
        if task is None or task.done():
            task = _currency_reads[aid] = asyncio.create_task(_read_currency(aid))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=CURRENCY_TIMEOUT_S)
        except TimeoutError:
            return hit[1] if hit else None
    return hit[1]


async def _read_currency(aid: str) -> str | None:
    import tx_rollup
    from db.engine import get_session
    try:
        async with get_session() as s:
            cur = (await tx_rollup.ledger(s, [aid])).of(aid)
    except Exception:
        log.warning("push currency read failed account=%s", aid, exc_info=True)
        cur = None
    finally:
        if _currency_reads.get(aid) is asyncio.current_task():
            del _currency_reads[aid]
    _currencies[aid] = (time.monotonic(), cur)
    return cur


async def _creator_marks() -> dict[str, str]:
    global _marks
    now = time.monotonic()
    if _marks is None or now - _marks[0] > PLATFORM_TTL_S:
        import account_health
        import accounts
        import platforms
        try:
            off = await account_health.deactivated_ids()
            rows = await asyncio.to_thread(accounts.list_accounts)
            label = {p.key: "OnlyFans" if p is platforms.ONLYFANS else p.label for p in platforms.ALL}
            _marks = (now, pn.creator_marks([
                (a["id"], a.get("nickname") or a.get("name") or a["id"], label.get(a.get("platform"), a.get("platform")))
                for a in rows if a.get("has_session") and a["id"] not in off]))
        except Exception:
            log.warning("push creator names read failed", exc_info=True)
            _marks = (now, {})
    return _marks[1]


async def _scope(sub: Sub) -> frozenset | None | bool:
    try:
        return await push_scope.accounts_for(sub.kind, sub.principal_id, sub.issued_ms)
    except Exception:
        log.warning("push scope read failed sub=%s", sub.id, exc_info=True)
        return False


def _in_group(sub: Sub, n: pn.Notice) -> bool:
    return n.fan_id is None or sub.kind != "chatter" or split_inbox.allows_cached(
        sub.principal_id, n.account_id, n.fan_id)


def _log_fan_name(level: int, msg: str, *args: Any, exc_info: bool = False) -> None:
    now = time.monotonic()
    if now - _fan_name_warn_at.get(level, float("-inf")) >= FAN_NAME_WARN_S:
        _fan_name_warn_at[level] = now
        log.log(level, msg, *args, exc_info=exc_info)


async def _fan_names(notice: pn.Notice) -> pn.FanNames | None:
    if not pn.is_fan_id(notice.fan_id):
        return None
    try:
        fid = int(notice.fan_id)
    except ValueError:
        return None
    try:
        fan, slow = await push_fan_names.lookup(notice.account_id, fid, timeout_s=FAN_NAME_TIMEOUT_S)
        if slow:
            _n["fan_name_slow"] += 1
            _log_fan_name(logging.INFO, "push fan name refresh exceeded %.2fs; using cached/fallback name",
                          FAN_NAME_TIMEOUT_S)
        return fan
    except Exception:
        _log_fan_name(logging.WARNING, "push fan name read failed", exc_info=True)
        return push_fan_names.peek(notice.account_id, fid)


async def _dispatch() -> None:
    assert _inbox is not None
    while True:
        t0, frame = await _inbox.get()
        try:
            notices = pn.notices_for(frame, await _currency(frame))
            if not notices:
                continue
            is_dm = "api2_chat_message" in frame
            src_s = pd.dm_at(frame) if is_dm else None
            if is_dm and not pd.fresh_at(src_s, time.time()):
                _n["stale"] += 1
                continue
            marks = await _creator_marks()
            notices = [replace(n, creator=marks.get(n.account_id)) for n in notices]
            durable = "purchase_notified" in frame or "toasts" in frame
            plat = {n.account_id: await _platform(n.account_id) for n in notices}
            _n["no_platform"] += sum(plat[n.account_id] is None for n in notices)
            notices = [n for n in notices if plat[n.account_id] is not None]
            if any(n.fan_id is not None for n in notices):
                await split_inbox.warm({n.account_id for n in notices})
            for sub in list(_subs.values()):
                mine = [(i, n) for i, n in enumerate(notices)
                        if pd.wanted(sub, n, plat[n.account_id]) and _in_group(sub, n)]
                if not mine:
                    continue
                bound = _binding(sub)
                accounts = await _scope(sub)
                if _current(sub.id, bound) is None:
                    _n["skipped"] += len(mine)
                    continue
                if accounts is False:
                    continue
                if accounts is None:
                    await prune(sub.id, "dead session", bound)
                    continue
                now = time.monotonic()
                for i, n in mine:
                    if pd.should_push(sub, n, accounts, plat[n.account_id], sub.seen, now):
                        if n.sender is not None:
                            fan = None if n.sender.get("displayName") else await _fan_names(n)
                            n = pn.resolve_sender(n, fan)
                            notices[i] = n
                            if _current(sub.id, bound) is None:
                                _n["skipped"] += 1
                                continue
                        sub.seen.add(n.tag, now)
                        _to_worker(_Job(t0, sub.id, n, 0, durable, bound, sub.seen, plat[n.account_id], src_s))
        except Exception:
            log.exception("push dispatch failed")


async def _work(q: asyncio.Queue) -> None:
    while True:
        job = await q.get()
        sub = _current(job.sub_id, job.bound)
        if sub is None:
            _skip(job)
            continue
        try:
            await _deliver(sub, job)
        except Exception:
            log.exception("push deliver failed sub=%s", job.sub_id)
            _release(job)


async def _deliver(sub: Sub, job: _Job) -> None:
    n = job.notice
    accounts = await _scope(sub)
    if n.fan_id is not None and sub.kind == "chatter":
        await split_inbox.warm({n.account_id})
    if (sub := _current(sub.id, job.bound)) is None:
        return _skip(job)
    if accounts is None:
        await prune(sub.id, "dead session", job.bound)
        return
    if accounts is False or not _in_group(sub, n) or not pd.should_push(sub, n, accounts, job.platform, None):
        return _skip(job)
    if _off(sub):
        return _skip(job, "off_native")
    if not _job_fresh(job):
        return _skip(job, "stale")
    stale = []

    def fence() -> bool:
        if _current(sub.id, job.bound) is None or not _in_group(sub, n) or not _job_fresh(job):
            stale.append(True)
        return not stale
    sent = await _send(sub, n, fence)
    if stale:
        return _skip(job)
    verdict = pd.outcome(sent.status)
    if verdict == "ok":
        _count(sub.provider, "sent")
        _lat_ms.append((time.monotonic() - job.t0) * 1000)
        if job.durable:
            await _record_sent(sub.id, n.tag, job.bound)
    elif verdict == "retry" and len(_retries) < RETRY_TASKS and (delay := pd.retry_delay(
            job.attempt, sent.retry_after,
            budget_s=pd.TTL_S - (time.monotonic() - job.t0) if sub.provider == "fcm" else None,
    )) is not None:
        _n["retries"] += 1
        _spawn(_retry_later(delay, job._replace(attempt=job.attempt + 1)), _retries)
    else:
        _release(job)
        await _settle(sub, sent, verdict)


def _job_fresh(job: _Job) -> bool:
    return job.src_s is None or pd.fresh_at(job.src_s, time.time())


async def _retry_later(delay: float, job: _Job) -> None:
    await asyncio.sleep(delay)
    if _workers:
        _to_worker(job)


async def _settle(sub: Sub, sent: pd.Sent, verdict: str) -> None:
    if verdict == "prune":
        await prune_gone(sub, f"push service {sent.status}", sent.gone_ms)
        return
    _count(sub.provider, "failed")
    if sent.status == 403:
        _n["forbidden"] += 1
    log.warning("push failed sub=%s status=%s", sub.id, sent.status)


def wire(n: pn.Notice) -> bytes:
    """The plaintext push body: compact UTF-8 JSON (a lone surrogate becomes "?")."""
    return json.dumps(pn.payload(n), separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")


def _count(provider: str | None, what: str) -> None:
    _n[what] += 1
    if provider is not None:
        _n[f"{provider}:{what}"] += 1


def _off(sub: Sub) -> bool:
    return sub.provider is not None and not push_native.enabled(sub.provider)


def usable(ep: str) -> bool:
    if push_native.parse(ep) is not None:
        return True
    return _disabled is None and pd.endpoint_allowed(ep, HOSTS)


async def _send(sub: Sub, n: pn.Notice, fence: Callable[[], bool]) -> pd.Sent:
    import httpx
    if sub.native is not None:
        return await push_native.send(*sub.native, {**pn.payload(n), "sid": sub.id}, pn.urgency(n), _client, fence)
    body = encrypt(sub, wire(n))
    headers = {**vapid_headers(sub.endpoint), "TTL": str(pd.TTL_S), "Urgency": pn.urgency(n),
               "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream"}
    try:
        r = await _client.post(sub.endpoint, content=body, headers=headers)
    except httpx.HTTPError:
        return pd.Sent(None)
    note = "push service refused the VAPID key (403); reopen the app to resubscribe" if r.status_code == 403 else None
    return pd.Sent(r.status_code, r.headers.get("retry-after"), None, note)


def encrypt(sub: Sub, data: bytes) -> bytes:
    import http_ece
    from cryptography.hazmat.primitives.asymmetric import ec
    return http_ece.encrypt(data, private_key=ec.generate_private_key(ec.SECP256R1()),
                            dh=b64d(sub.p256dh), auth_secret=b64d(sub.auth), version="aes128gcm")


def b64d(s: str) -> bytes:
    import base64
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))



def _bound_rows(sub_id: str, bound: Binding, cookie: bool = True) -> tuple:
    from db.models import PushSubscription as P
    rows = (P.id == sub_id, P.principal_kind == bound[0], P.principal_id == bound[1])
    return rows + (P.issued_ms == bound[2],) if cookie else rows


async def _record_sent(sub_id: str, tag: str, bound: Binding) -> None:
    global _db_warned
    from sqlalchemy import insert, literal, select
    from sqlalchemy.exc import IntegrityError
    from db.engine import get_session
    from db.models import PushSent, PushSubscription
    try:
        async with get_session() as s:
            await s.execute(insert(PushSent).from_select(
                ["sub_id", "tag", "sent_at"],
                select(PushSubscription.id, literal(tag), literal(datetime.utcnow())).where(
                    *_bound_rows(sub_id, bound, cookie=False))))
    except IntegrityError:
        pass
    except Exception:
        if not _db_warned:
            _db_warned = True
            log.warning("push_sent write failed (logged once): restart dedupe degraded", exc_info=True)


async def _prune_sent() -> int:
    from db.engine import delete_if_any, get_session
    from db.models import PushSent
    async with get_session() as s:
        return await delete_if_any(s, PushSent, PushSent.sent_at < datetime.utcnow() - timedelta(seconds=pd.DEDUPE_TTL_S))


async def _prune_sent_loop() -> None:
    while True:
        await asyncio.sleep(SENT_PRUNE_S)
        with contextlib.suppress(Exception):
            await _prune_sent()



def sub_from_row(r: Any) -> Sub:
    try:
        types = frozenset(json.loads(r.types or "[]"))
    except (ValueError, TypeError):
        types = frozenset()
    try:
        platforms = json.loads(r.platforms or "{}")
    except (ValueError, TypeError):
        platforms = {}
    return Sub(r.id, r.endpoint, r.p256dh, r.auth, r.principal_kind, r.principal_id, int(r.issued_ms),
               types, platforms if isinstance(platforms, dict) else {}, push_native.parse(r.endpoint), updated_at=str(getattr(r, "updated_at", None) or ""))


def upsert(sub: Sub) -> None:
    if _dead.get((sub.id, sub.endpoint)) == sub.updated_at:
        return
    _dead.pop((sub.id, sub.endpoint), None)
    if (old := owned(sub.id, sub.kind, sub.principal_id)) is not None:
        sub.seen = old.seen
    _subs[sub.id] = sub


def owned(sub_id: str, kind: str, principal_id: str) -> Sub | None:
    sub = _subs.get(sub_id)
    return sub if sub is not None and (sub.kind, sub.principal_id) == (kind, principal_id) else None


def rebound(sub_id: str, kind: str, principal_id: str) -> bool:
    return sub_id in _subs and owned(sub_id, kind, principal_id) is None


def forget(sub_id: str) -> None:
    _subs.pop(sub_id, None)


async def prune(sub_id: str, why: str, bound: Binding) -> None:
    sub = _subs.get(sub_id)
    if sub is not None and _binding(sub) != bound:
        return
    await _drop(sub_id, sub, why, _bound_rows(sub_id, bound))


async def prune_gone(sub: Sub, why: str, gone_ms: int | None = None) -> None:
    import cell_mode
    if cell_mode.cells_on() and not cell_mode.is_control():
        with contextlib.suppress(ValueError):
            if gone_ms is not None and sub.updated_at and datetime.fromisoformat(sub.updated_at) > datetime.fromtimestamp(gone_ms / 1000, timezone.utc).replace(tzinfo=None):
                return
        if len(_dead) >= 4096: _dead.clear()
        _dead[(sub.id, sub.endpoint)] = sub.updated_at
        _subs.pop(sub.id, None)
        _count(sub.provider, "pruned")
        log.info("push sub pruned id=%s (%s)", sub.id, why)
        if url := os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/"):
            import httpx
            try:
                async with httpx.AsyncClient(timeout=5.0) as c:
                    (await c.post(f"{url}/fleet/push/prune", json={"id": sub.id, "endpoint": sub.endpoint, "gone_ms": gone_ms, "why": why},
                                  headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"})).raise_for_status()
            except Exception:
                log.warning("push prune on control failed sub=%s", sub.id, exc_info=True)
        return
    from db.models import PushSubscription as P
    where = (P.id == sub.id, P.endpoint == sub.endpoint)
    if gone_ms is not None:
        where += (P.updated_at <= datetime.fromtimestamp(gone_ms / 1000, timezone.utc).replace(tzinfo=None),)
    await _drop(sub.id, sub, why, where)


async def _drop(sub_id: str, sub: Sub | None, why: str, where: tuple) -> None:
    from sqlalchemy import delete
    from db.engine import get_session
    from db.models import PushSubscription as P
    try:
        async with get_session() as s:
            if (await s.execute(delete(P).where(*where).returning(P.id))).first() is None:
                return
    except Exception:
        log.warning("push prune failed sub=%s", sub_id, exc_info=True)
    _subs.pop(sub_id, None)
    _count(sub.provider if sub is not None else None, "pruned")
    log.info("push sub pruned id=%s (%s)", sub_id, why)


_TEST_REASONS = {"ok": "accepted", "prune": "subscription gone at the push service (removed); reopen the app",
                 "retry": "push service unavailable, try again"}


async def send_test(sub_id: str, delay_s: float, kind: str, principal_id: str) -> dict:
    from brand import BRAND_NAME
    await asyncio.sleep(max(0.0, delay_s))
    sub = owned(sub_id, kind, principal_id)
    if sub is None:
        return {"status": None, "reason": "subscription gone"}
    if _client is None:
        _n["skipped"] += 1
        return {"status": None, "reason": "push is stopped"}
    if _off(sub):
        _n["off_native"] += 1
        return {"status": None, "reason": f"{sub.provider} push is not configured on this relay"}
    n = pn.Notice(f"test-{uuid.uuid4().hex[:12]}", "", "test", f"{BRAND_NAME} test",
                  "Push works with the app closed.", "/", "test")
    stale = []

    def fence() -> bool:
        if owned(sub_id, kind, principal_id) is None:
            stale.append(True)
        return not stale
    sent = await _send(sub, n, fence)
    if stale:
        _n["skipped"] += 1
        return {"status": None, "reason": "subscription gone"}
    verdict = pd.outcome(sent.status)
    if verdict == "ok":
        _count(sub.provider, "sent")
    else:
        await _settle(sub, sent, verdict)
    reason = sent.note or ("transport error" if sent.status is None
                           else f"{sub.provider} refused the relay's push credentials; check its key file"
                           if sub.provider is not None and sent.status == 401
                           else _TEST_REASONS.get(verdict, f"push service answered {sent.status}"))
    return {"status": sent.status, "reason": reason}



_vapid: Any = None
_jwt: dict[str, tuple[float, dict]] = {}


def _key_path() -> Path:
    return Path(os.environ.get("VAPID_KEY_FILE", "").strip() or _DEFAULT_KEY)


def vapid() -> Any:
    global _vapid
    if _vapid is not None:
        return _vapid
    from py_vapid import Vapid02
    env = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if env:
        _vapid = Vapid02.from_pem(env.encode()) if "BEGIN" in env else Vapid02.from_raw(env.encode())
        return _vapid
    path = _key_path()
    if path.exists():
        _vapid = Vapid02.from_pem(path.read_bytes())
        return _vapid
    v = Vapid02()
    v.generate_keys()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(v.private_pem())
    log.warning("VAPID key generated at %s: back it up, never rotate or lose it", path)
    _vapid = v
    return v


def public_key() -> str:
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pk = vapid().public_key
    if not isinstance(getattr(pk, "curve", None), ec.SECP256R1):
        raise ValueError("Web Push needs an EC P-256 VAPID key")
    raw = pk.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def subject() -> tuple[str | None, str]:
    # Apple refuses an empty or localhost VAPID subject.
    s = os.environ.get("VAPID_SUBJECT", "").strip()
    try:
        if s:
            host = s.partition("@")[2] if s.startswith("mailto:") else urlsplit(s).hostname or ""
        else:
            host = urlsplit(os.environ.get("SITE_URL", "").strip()).hostname or ""
            s = f"mailto:admin@{host}"
    except ValueError:
        host = ""
    host = host.strip().lower().rstrip(".")
    try:
        loop = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loop = False
    if not host or loop:
        return None, "push is off: set VAPID_SUBJECT (mailto:you@yourdomain) or SITE_URL on the relay"
    return s, ""


def disabled() -> str | None:
    return _disabled


def vapid_headers(endpoint: str) -> dict:
    u = urlsplit(endpoint)
    aud = f"{u.scheme}://{u.netloc}"
    hit = _jwt.get(aud)
    now = time.monotonic()
    if hit is None or now - hit[0] > JWT_CACHE_S:
        hit = (now, vapid().sign({"aud": aud, "sub": subject()[0], "exp": int(time.time()) + JWT_EXP_S}))
        _jwt[aud] = hit
    return hit[1]



def _get_start_lock() -> asyncio.Lock:
    global _start_lock
    loop = asyncio.get_running_loop()
    if _start_lock is None or _start_lock[0] is not loop:
        _start_lock = (loop, asyncio.Lock())
    return _start_lock[1]


async def start() -> None:
    # A row whose endpoint host is rejected stays in the DB: the env replaces the default list, so one added host must not wipe every FCM/Apple sub.
    global _inbox, _workers, _client, _disabled
    async with _get_start_lock():
        if _inbox is not None:
            return
        sub, why = subject()
        if sub is None:
            _disabled = why
            log.error("WEB PUSH DISABLED: %s", why)
        else:
            try:
                vapid()
                public_key()
                _disabled = None
            except Exception as e:
                _disabled = f"push is off: VAPID key unusable ({e.__class__.__name__})"
                log.exception("WEB PUSH DISABLED: VAPID key unusable")
        import httpx
        from sqlalchemy import select
        from db.engine import get_session
        from db.models import PushSent, PushSubscription
        _client = httpx.AsyncClient(timeout=10.0, limits=httpx.Limits(max_connections=32),
                                    follow_redirects=False)
        with contextlib.suppress(Exception):
            await _prune_sent()
        async with get_session() as s:
            rows = (await s.execute(select(PushSubscription))).scalars().all()
            sent = (await s.execute(select(PushSent).order_by(PushSent.sent_at))).scalars().all()
        _subs.clear()
        off = 0
        for r in rows:
            if usable(r.endpoint):
                upsert(sub_from_row(r))
            elif _disabled is None:
                off += 1
        _n["off_hosts"] = off
        if off:
            log.warning("push: %d subscriptions skipped (kept in the DB): endpoint host not in "
                        "PUSH_ENDPOINT_HOSTS", off)
        now, wall = time.monotonic(), datetime.utcnow()
        for r in sent:
            if (sub_ := _subs.get(r.sub_id)) is not None:
                sub_.seen.add(r.tag, now - (wall - r.sent_at).total_seconds())
        _workers = [asyncio.Queue(maxsize=WORKER_MAX) for _ in range(N_WORKERS)]
        _inbox = asyncio.Queue(maxsize=INBOX_MAX)
        _spawn(_dispatch(), _tasks)
        _spawn(_prune_sent_loop(), _tasks)
        for q in _workers:
            _spawn(_work(q), _tasks)
        n_fans = 0
        try:
            n_fans = await asyncio.wait_for(asyncio.shield(push_fan_names.start_warm()), timeout=WARM_START_TIMEOUT_S)
        except TimeoutError:
            log.info("push fan names warm exceeded %.1fs; continuing in background", WARM_START_TIMEOUT_S)
        except Exception:
            log.warning("push fan names warm failed; push stays active with on-demand lookups", exc_info=True)
        log.info("push started subs=%d sent_tags=%d fans=%d", len(_subs), len(sent), n_fans)


async def stop() -> None:
    global _inbox, _client
    _inbox = None
    for t in [*_tasks, *_retries]:
        t.cancel()
    for t in [*_tasks, *_retries]:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await t
    _tasks.clear()
    _retries.clear()
    for t in _currency_reads.values():
        t.cancel()
    _currency_reads.clear()
    _workers.clear()
    _dead.clear()
    await push_fan_names.reset()
    if _client is not None:
        with contextlib.suppress(Exception):
            await _client.aclose()
    _client = None
    await push_native.aclose()


def stats() -> dict:
    lat = sorted(_lat_ms)
    return {"disabled": _disabled, "subs": len(_subs),
            **{k: _n[k] for k in ("sent", "pruned", "dropped", "failed", "forbidden", "retries", "skipped",
                                  "off_hosts", "off_native", "stale", "no_platform", "fan_name_slow")},
            "fan_names_cached": push_fan_names.size(),
            "native": {p: {k: _n[f"{p}:{k}"] for k in ("sent", "failed", "pruned")} for p in push_native.PROVIDERS},
            "inbox": _inbox.qsize() if _inbox is not None else 0,
            "queued": sum(q.qsize() for q in _workers), "retry_pending": len(_retries),
            "p95_ms": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))]) if lat else None}
