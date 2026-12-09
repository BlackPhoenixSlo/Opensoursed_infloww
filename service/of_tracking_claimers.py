from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import select

import automation_executor as ax
import platforms
from db.engine import get_session
from db.models import LinkClaimer, LinkMeta
from of_promos import safe_int

log = logging.getLogger("of-relay.of_tracking_api")

_KIND = "campaign"
# Fanvue's claimers carry no count to compare, so its links are re-read on this clock instead.
_CLAIMERS_TTL = 2 * 3600.0
_CLAIMERS_HELD_FAIL_TTL = 6 * 3600.0
_CLAIMERS_PAGE = 100
_CLAIMERS_PAGE_SLEEP_S = 0.4
_CLAIMERS_MAX_PAGES = 400
_CLAIMERS_REWALK_MIN_S = 10 * 60.0
_AUDIT_AFTER = timedelta(days=7)
_CLAIM_BACK = timedelta(days=400)
_LIFETIME_TTL = 3600.0
_LIFETIME_CHUNK = 20
_LIFETIME_KEEP = 20_000

_Mode = Literal["full", "topup"]


class _Claimers:
    __slots__ = ("count", "fans", "walked_at", "checked_at")

    def __init__(self, count: int, fans: list[dict], walked_at: datetime, checked_at: datetime) -> None:
        self.count = count
        self.fans = fans
        self.walked_at = walked_at
        self.checked_at = checked_at


_CLAIMERS_CACHE: dict[str, dict[int, _Claimers]] = {}
_CLAIMERS_FAILED: dict[tuple[str, int], float] = {}
_AUDIT_DUE: set[tuple[str, int]] = set()
_LIFETIME_AT: dict[tuple[str, int], tuple[float, datetime]] = {}
_LIFETIME_MISS: dict[tuple[str, int], float] = {}

_LOCKS: dict[str, asyncio.Lock] = {}
# One background OF walk per account at a time; Growth routes never take it (no paced page or sleep holds _LOCKS).
_WALK_LOCKS: dict[str, asyncio.Lock] = {}


def lock(account_id: str) -> asyncio.Lock:
    return _LOCKS.setdefault(account_id, asyncio.Lock())


def walk_lock(account_id: str) -> asyncio.Lock:
    return _WALK_LOCKS.setdefault(account_id, asyncio.Lock())


def parse_of_time(v: Any) -> datetime | None:
    if not v or not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    # OF endDate comes zoneless but is UTC (measured on a UTC+2 creator).
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


# OF dates no claim; subscribedByExpireDate is the fan's first subscribe + 10 years (UTC, measured within 1 s).
def _claim_time(u: dict, created: datetime | None) -> datetime | None:
    exp = parse_of_time(u.get("subscribedByExpireDate"))
    if exp is None or created is None:
        return None
    try:
        at = exp.replace(year=exp.year - 10)
    except ValueError:
        at = exp.replace(year=exp.year - 10, day=28)
    return at if created - _CLAIM_BACK <= at <= datetime.utcnow() + timedelta(days=1) else None


def _claimer_page(client, campaign_id: int, limit: int, offset: int) -> tuple[list, bool]:
    raw = client.campaign_claimers(campaign_id, limit=limit, offset=offset)
    rows = raw.get("list") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"claimers {campaign_id}: unexpected payload")
    return rows, bool(raw.get("hasMore"))


def _claimer(u: Any, created: datetime | None) -> dict | None:
    from link_metrics import parse_claimer
    return parse_claimer(u, _claim_time(u, created) if isinstance(u, dict) else None)


def _fetch_claimers(client, campaign_id: int, created: datetime | None = None) -> tuple[list[dict], bool]:
    fans: list[dict] = []
    seen: set[int] = set()
    offset = 0
    for page in range(_CLAIMERS_MAX_PAGES):
        if page:
            time.sleep(_CLAIMERS_PAGE_SLEEP_S)
        rows, more = _claimer_page(client, campaign_id, _CLAIMERS_PAGE, offset)
        fresh = 0
        for u in rows:
            f = _claimer(u, created)
            if f is None or f["fan_id"] in seen:
                continue
            seen.add(f["fan_id"])
            fans.append(f)
            fresh += 1
        if not more or (not rows and fans):
            return fans, True
        if not rows or fresh == 0:
            break
        offset += len(rows)
    return fans, False


# Claimers come newest claim first: Δ new subscribers are Δ unseen ids at the top. Anything else → None (full walk).
def _top_up(client, campaign_id: int, created: datetime | None, known: set[int], delta: int) -> list[dict] | None:
    new: list[dict] = []
    seen: set[int] = set()
    offset = 0
    past_head = gap = False
    for page in range(-(-delta // _CLAIMERS_PAGE) + 2):
        if page:
            time.sleep(_CLAIMERS_PAGE_SLEEP_S)
        rows, more = _claimer_page(client, campaign_id, min(_CLAIMERS_PAGE, delta + 5), offset)
        for u in rows:
            f = _claimer(u, created)
            if f is None or f["fan_id"] in seen:
                continue
            seen.add(f["fan_id"])
            if f["fan_id"] in known:
                past_head = True
            else:
                gap = gap or past_head
                new.append(f)
        if len(new) == delta:
            return new
        if len(new) > delta and (gap or past_head):
            return None if gap else new
        if not more or not rows:
            return None
        offset += len(rows)
    return None


def has_claimers(account_id: str, c: dict) -> bool:
    return not platforms.for_account(account_id).claimers_gated_by_count or safe_int(c.get("countSubscribers")) > 0


def backed_off(key: tuple[str, int]) -> bool:
    return _CLAIMERS_FAILED.get(key, 0.0) > time.monotonic()


def view(account_id: str) -> dict[int, _Claimers]:
    return _CLAIMERS_CACHE.get(account_id) or {}


def walk_mode(account_id: str, c: dict, now: datetime, forced: bool = False) -> _Mode | None:
    cid, subs = safe_int(c.get("id")), safe_int(c.get("countSubscribers"))
    key = (account_id, cid)
    if not cid or backed_off(key) or not has_claimers(account_id, c):
        return None
    e = view(account_id).get(cid)
    if e is None:
        return "full"
    if c.get("isDeleted"):
        return None
    if key in _AUDIT_DUE and now - e.walked_at >= _AUDIT_AFTER:
        return "full"
    since = (now - e.checked_at).total_seconds()
    if since < _CLAIMERS_REWALK_MIN_S and not forced:
        return None
    if subs < e.count:
        return "full"
    if subs > e.count:
        return "topup"
    if not platforms.for_account(account_id).claimers_gated_by_count and since >= _CLAIMERS_TTL:
        return "full"
    return None


def _fan_of(r: LinkClaimer) -> dict:
    return {"fan_id": int(r.fan_id), "name": r.name or "", "username": r.username or "",
            "subscribe_at": r.subscribe_at, "lifetime_net_cents": r.lifetime_total_cents}


async def _read_view(account_id: str, cid: int | None = None) -> dict[int, _Claimers]:
    mq = select(LinkMeta).where(LinkMeta.account_id == account_id, LinkMeta.kind == _KIND,
                                LinkMeta.walked_at.is_not(None))
    cq = select(LinkClaimer).where(LinkClaimer.account_id == account_id, LinkClaimer.kind == _KIND)
    if cid is not None:
        mq, cq = mq.where(LinkMeta.of_id == cid), cq.where(LinkClaimer.of_id == cid)
    async with get_session() as s:
        metas = (await s.execute(mq)).scalars().all()
        rows = (await s.execute(cq.order_by(LinkClaimer.id))).scalars().all()
    out = {int(m.of_id): _Claimers(m.claim_count or 0, [], m.walked_at, m.checked_at or m.walked_at)
           for m in metas}
    for r in rows:
        e = out.get(int(r.of_id))
        if e is not None:
            e.fans.append(_fan_of(r))
    return out


# A link never walked whose last walk failed: checked_at is set, walked_at not (a success sets both).
async def _restore_failures(account_id: str) -> None:
    async with get_session() as s:
        rows = (await s.execute(select(LinkMeta.of_id, LinkMeta.checked_at).where(
            LinkMeta.account_id == account_id, LinkMeta.kind == _KIND,
            LinkMeta.walked_at.is_(None), LinkMeta.checked_at.is_not(None)))).all()
    mono, now = time.monotonic(), datetime.utcnow()
    for cid, at in rows:
        until = mono + _CLAIMERS_HELD_FAIL_TTL - (now - at).total_seconds()
        key = (account_id, int(cid))
        if until > _CLAIMERS_FAILED.get(key, 0.0):
            _CLAIMERS_FAILED[key] = until


# Callers hold lock(account_id): loads and per-link reloads never interleave.
async def load(account_id: str) -> dict[int, _Claimers]:
    cached = _CLAIMERS_CACHE.get(account_id)
    if cached is None:
        cached = _CLAIMERS_CACHE[account_id] = await _read_view(account_id)
        await _restore_failures(account_id)
    return cached


async def walk_failed(account_id: str, cid: int) -> None:
    from link_metrics import meta_row
    _CLAIMERS_FAILED[(account_id, cid)] = time.monotonic() + _CLAIMERS_HELD_FAIL_TTL
    async with get_session() as s:
        (await meta_row(s, account_id, _KIND, cid)).checked_at = datetime.utcnow()


async def reconcile(account_id: str, client, c: dict, mode: _Mode) -> None:
    from link_metrics import mark_checked, mark_walked, upsert_claimers
    cid, subs = safe_int(c.get("id")), safe_int(c.get("countSubscribers"))
    created = parse_of_time(c.get("createdAt"))
    key = (account_id, cid)
    e = view(account_id).get(cid)
    known = {f["fan_id"] for f in e.fans} if e else set()
    fans = None
    if mode == "topup" and e is not None:
        try:
            fans = await asyncio.to_thread(_top_up, client, cid, created, known, subs - e.count)
        except Exception:
            log.info("of-tracking claimers top-up failed account=%s id=%s", account_id, cid, exc_info=True)
            await walk_failed(account_id, cid)
            return
        if fans is None:
            log.info("of-tracking claimers top-up → full walk account=%s id=%s", account_id, cid)
    complete = True
    if fans is None:
        mode = "full"
        try:
            fans, complete = await asyncio.to_thread(_fetch_claimers, client, cid, created)
        except Exception:
            log.info("of-tracking claimers failed account=%s id=%s", account_id, cid, exc_info=True)
            await walk_failed(account_id, cid)
            return
        if not complete:
            log.info("of-tracking claimers walk cut short account=%s id=%s got=%s", account_id, cid, len(fans))
        else:
            missing = sum(1 for f in fans if f["fan_id"] not in known) - max(0, subs - e.count) if e else 0
            if missing > 0:
                log.info("tracking_audit_diff account=%s id=%s missing=%s", account_id, cid, missing)
            _AUDIT_DUE.discard(key)
    async with lock(account_id):
        async with get_session() as s:
            await upsert_claimers(s, account_id, _KIND, cid, fans)
            if complete:
                await (mark_walked if mode == "full" else mark_checked)(s, account_id, _KIND, cid, subs)
        if not complete:
            await walk_failed(account_id, cid)
        cache = await load(account_id)
        cache.update(await _read_view(account_id, cid))
    if complete:
        _CLAIMERS_FAILED.pop(key, None)


async def flag_audit(account_id: str, cid: int) -> None:
    async with lock(account_id):
        e = (await load(account_id)).get(cid)
    if e is not None and datetime.utcnow() - e.walked_at >= _AUDIT_AFTER:
        _AUDIT_DUE.add((account_id, cid))


def audit_due(account_id: str, cid: int) -> bool:
    return (account_id, cid) in _AUDIT_DUE


def _remember(d: dict, key: Any, v: Any) -> None:
    d.pop(key, None)
    d[key] = v
    while len(d) > _LIFETIME_KEEP:
        del d[next(iter(d))]


async def read_lifetime(account_id: str, campaign_id: int,
                        ids: list[int]) -> tuple[dict[int, int | None], datetime | None]:
    from fans import ledger_net_by_fan
    from link_metrics import lifetime_cents, store_lifetime
    async with get_session() as s:
        stored = {int(r.fan_id): r.lifetime_total_cents for r in (await s.execute(select(LinkClaimer).where(
            LinkClaimer.account_id == account_id, LinkClaimer.kind == _KIND, LinkClaimer.of_id == campaign_id,
            LinkClaimer.fan_id.in_(ids)))).scalars().all()} if ids else {}
    mono = time.monotonic()

    def fresh(fid: int) -> bool:
        hit = _LIFETIME_AT.get((account_id, fid))
        return (hit is not None and mono - hit[0] < _LIFETIME_TTL) or \
            mono - _LIFETIME_MISS.get((account_id, fid), -_LIFETIME_TTL) < _LIFETIME_TTL

    stale = [f for f in stored if not fresh(f)]
    read: dict[int, dict[str, int | None]] = {}
    client = None
    for at in range(0, len(stale), _LIFETIME_CHUNK):
        chunk = stale[at:at + _LIFETIME_CHUNK]
        try:
            client = client or await asyncio.to_thread(ax._make_client, account_id)
            got = await asyncio.to_thread(client.list_users, chunk, view="x")
        except Exception:
            log.info("of-tracking lifetime read failed account=%s id=%s", account_id, campaign_id, exc_info=True)
            continue
        if not isinstance(got, dict):
            continue
        for fid in chunk:
            u = got.get(str(fid))
            if not isinstance(u, dict):
                _remember(_LIFETIME_MISS, (account_id, fid), mono)
                continue
            figs = lifetime_cents(u)
            if figs is not None and figs["total"] is not None:
                read[fid] = figs
    async with get_session() as s:
        if read:
            for r in (await s.execute(select(LinkClaimer).where(
                    LinkClaimer.account_id == account_id, LinkClaimer.kind == _KIND,
                    LinkClaimer.fan_id.in_(list(read))))).scalars().all():
                store_lifetime(r, read[int(r.fan_id)])
        ledger = await ledger_net_by_fan(s, account_id, list(stored))
    if read:
        for e in view(account_id).values():
            for f in e.fans:
                if f["fan_id"] in read:
                    f["lifetime_net_cents"] = read[f["fan_id"]]["total"]
        wall = datetime.utcnow()
        for fid in read:
            _remember(_LIFETIME_AT, (account_id, fid), (mono, wall))
            stored[fid] = read[fid]["total"]
    seen = [hit[1] for f in stored if (hit := _LIFETIME_AT.get((account_id, f))) is not None]
    out = {f: max((v for v in (stored.get(f), ledger.get(f)) if v is not None), default=None) for f in ids}
    return out, min(seen) if seen else None
