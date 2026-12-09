from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

import automation_executor as ax
import fanvue_backend
import link_share_api
import of_pacing
import platforms
import tx_rollup
from attribution_backfill import TRACKED_STATUSES
from auth import assert_account_owned
from db.engine import get_session
from db.models import Transaction
from of_promos import safe_int

log = logging.getLogger("of-relay.of_tracking_api")

router = APIRouter()

_URL_VERIFIED = True


def _campaign_url(username: str | None, code: Any) -> str | None:
    if not username or code is None:
        return None
    return f"https://onlyfans.com/{username}/c{code}"


def _serialize(c: dict, username: str | None) -> dict:
    code = c.get("campaignCode")
    return {
        "id": c.get("id"),
        "code": code,
        "name": c.get("campaignName") or "",
        "url": c.get("url") or _campaign_url(username, code),
        "url_verified": _URL_VERIFIED,
        "clicks": safe_int(c.get("countTransitions")),
        "subscribers": safe_int(c.get("countSubscribers")),
        "created_at": c.get("createdAt"),
        "end_date": c.get("endDate"),
        "is_deleted": bool(c.get("isDeleted")),
        "source": c.get("source") or "onlyfans",
    }


async def _client_and_username(account_id: str):
    client = await asyncio.to_thread(ax._make_client, account_id)
    username = None
    try:
        me = await asyncio.to_thread(client.me)
        username = (me or {}).get("username")
    except Exception:
        log.info("of-tracking: me() failed account=%s — url will be null", account_id, exc_info=True)
    return client, username


# /campaigns pages ({list, hasMore}); a bare read returns only the first page.
_PAGE = 100
_MAX_PAGES = 50
# Outlasts the Creator gate's first cooldown: one OF 429 costs a wait, not the read.
_LIST_BUDGET_S = of_pacing.COOLDOWNS_S[0] + of_pacing.PAGE_GAP_S


def _list_page(client, account_id: str, offset: int):
    read = lambda: client.tracking_links(limit=_PAGE, offset=offset, with_deleted=True)
    if of_pacing.in_walk():
        return read()
    with of_pacing.read_budget(_LIST_BUDGET_S):
        return of_pacing.absorb_429(account_id, read, prio=of_pacing.USER_READ)


def _read_all(client, account_id: str) -> list[dict] | None:
    out: list[dict] = []
    seen: set = set()
    offset = 0
    for _ in range(_MAX_PAGES):
        raw = _list_page(client, account_id, offset)
        rows = raw.get("list", raw) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return None
        fresh = 0
        for c in rows:
            if not isinstance(c, dict):
                continue
            key = c.get("id") if c.get("id") is not None else ("code", c.get("campaignCode"))
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
            fresh += 1
        has_more = isinstance(raw, dict) and bool(raw.get("hasMore"))
        if not has_more or not rows or fresh == 0:
            break
        offset += len(rows)
    return out


_READING: dict[tuple[str, bool], asyncio.Future] = {}


async def _read_campaigns(account_id: str) -> list[dict] | None:
    client = await asyncio.to_thread(ax._make_client, account_id)
    return await asyncio.to_thread(_read_all, client, account_id)


def _read_done(key: tuple[str, bool], fut: asyncio.Future) -> None:
    if _READING.get(key) is fut:
        del _READING[key]
    if not fut.cancelled():
        fut.exception()


async def _campaigns(account_id: str) -> list[dict] | None:
    key = (account_id, of_pacing.in_walk())
    fut = _READING.get(key)
    if fut is None:
        fut = _READING[key] = asyncio.ensure_future(_read_campaigns(account_id))
        fut.add_done_callback(lambda f: _read_done(key, f))
    return await asyncio.shield(fut)


@router.get("/admin/of-tracking-links")
async def list_of_tracking_links(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    try:
        _client, username = await _client_and_username(account_id)
        rows = await _campaigns(account_id)
    except fanvue_backend.ERRORS:
        raise
    except Exception:
        log.info("of-tracking list failed account=%s", account_id, exc_info=True)
        return {"links": [], "username": None, "url_verified": _URL_VERIFIED,
                "of_available": False}
    if rows is None:
        return {"links": [], "username": username, "url_verified": _URL_VERIFIED,
                "of_available": False}
    # Deleted rows ride along with is_deleted:true; the UI hides them unless asked.
    links = [_serialize(c, username) for c in rows]
    from link_metrics import meta_fields, meta_for
    meta, sources, tags = await meta_for(account_id, "campaign")
    for r in links:
        r.update(meta.get(safe_int(r["id"])) or meta_fields(None))
    return {"links": links, "username": username, "url_verified": _URL_VERIFIED,
            "of_available": True, "sources": sources, "tags": tags}



# A kind not listed lands in "other" so Total still holds every cent the fan spent.
_BUCKET = {
    "subscription": "subs", "rebill": "subs",
    "ppv_post": "posts",
    "ppv_message": "messages", "custom": "messages",
    "ppv_stream": "streams",
    "tip": "tips", "tip_post": "tips", "tip_stream": "tips",
}
_BUCKETS = ("subs", "posts", "messages", "streams", "tips", "other")

_CLAIMERS_TTL = 2 * 3600.0
_CLAIMERS_FAIL_TTL = 5 * 60.0
_CLAIMERS_PAGE = 50
_CLAIMERS_PAGE_SLEEP_S = 0.4
_CLAIMERS_MAX_PAGES = 400
_CLAIMERS_REWALK_MIN_S = 10 * 60.0
_CLAIMERS_CACHE: dict[tuple[str, int], tuple[int, float, list[dict]]] = {}
_CLAIMERS_FAILED: dict[tuple[str, int], float] = {}
_POP_EVERY = 5

_COMPUTED_TTL = 60.0
_COMPUTED: dict[str, tuple[float, int, "_Computed"]] = {}
_GEN: dict[str, int] = {}
_LOCKS: dict[str, asyncio.Lock] = {}
# One background OF walk per account at a time; Growth routes never take it (no paced page or sleep holds _LOCKS).
_WALK_LOCKS: dict[str, asyncio.Lock] = {}
_TASKS: set[asyncio.Task] = set()


class _Walk:

    def __init__(self) -> None:
        self.queue: list[dict] = []
        self.campaigns: list[dict] = []
        self.urgent: int | None = None
        self.forced: set[int] = set()
        self.forced_done = asyncio.Event()

    def release(self, cid: int) -> None:
        self.forced.discard(cid)
        if not self.forced:
            self.forced_done.set()


_WALKS: dict[str, _Walk] = {}


def _progress(account_id: str) -> None:
    _GEN[account_id] = _GEN.get(account_id, 0) + 1


def _invalidate(account_id: str) -> None:
    _progress(account_id)
    _COMPUTED.pop(account_id, None)
    for walking in (False, True):
        _READING.pop((account_id, walking), None)


def walk_lock(account_id: str) -> asyncio.Lock:
    return _WALK_LOCKS.setdefault(account_id, asyncio.Lock())


def _parse_of_time(v: Any) -> datetime | None:
    if not v or not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    # OF endDate comes zoneless but is UTC (measured on a UTC+2 creator).
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _fetch_claimers(client, campaign_id: int) -> list[dict]:
    fans: list[dict] = []
    seen: set[int] = set()
    offset = 0
    for page in range(_CLAIMERS_MAX_PAGES):
        if page:
            time.sleep(_CLAIMERS_PAGE_SLEEP_S)
        raw = client.campaign_claimers(campaign_id, limit=_CLAIMERS_PAGE, offset=offset)
        rows = raw.get("list") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f"claimers {campaign_id}: unexpected payload")
        fresh = 0
        for u in rows:
            fid = safe_int(u.get("id")) if isinstance(u, dict) else 0
            if not fid or fid in seen:
                continue
            seen.add(fid)
            fans.append({"fan_id": fid, "name": u.get("name") or u.get("displayName") or "",
                         "username": u.get("username") or ""})
            fresh += 1
        if not raw.get("hasMore") or not rows or fresh == 0:
            break
        offset += len(rows)
    return fans


def _has_claimers(account_id: str, c: dict) -> bool:
    return not platforms.for_account(account_id).claimers_gated_by_count or safe_int(c.get("countSubscribers")) > 0


def _claim_due(key: tuple[str, int], c: dict) -> bool:
    failed_at = _CLAIMERS_FAILED.get(key)
    return _has_claimers(key[0], c) and (failed_at is None or time.monotonic() - failed_at >= _CLAIMERS_FAIL_TTL)


def _claim_record(key: tuple[str, int], subs: int, fans: list[dict] | None, now: float) -> None:
    if fans is None:
        _CLAIMERS_FAILED[key] = now
    else:
        _CLAIMERS_FAILED.pop(key, None)
        _CLAIMERS_CACHE[key] = (subs, now, fans)


def _walk_due(account_id: str, c: dict, now: float) -> bool:
    cid, subs = safe_int(c.get("id")), safe_int(c.get("countSubscribers"))
    key = (account_id, cid)
    if not cid or not _claim_due(key, c):
        return False
    hit = _CLAIMERS_CACHE.get(key)
    if hit is None:
        return True
    stale = hit[0] != subs or now - hit[1] >= _CLAIMERS_TTL
    return stale and now - hit[1] >= _CLAIMERS_REWALK_MIN_S


def _spawn(coro) -> None:
    t = asyncio.get_running_loop().create_task(coro, context=contextvars.Context())
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


def _schedule(account_id: str, due: list[dict], campaigns: list[dict], first: int | None, *,
              forced: bool = False) -> _Walk | None:
    w = _WALKS.get(account_id)
    fresh = w is None
    if fresh:
        if not due:
            return None
        w = _WALKS[account_id] = _Walk()
    w.campaigns = campaigns
    ids = {safe_int(c.get("id")) for c in due}
    if forced and ids:
        w.forced |= ids
        w.forced_done.clear()
        rest = [c for c in w.queue if safe_int(c.get("id")) not in ids]
        head = 1 if rest and w.urgent is not None and safe_int(rest[0].get("id")) == w.urgent else 0
        w.queue = rest[:head] + due + rest[head:]
    else:
        queued = {safe_int(c.get("id")) for c in w.queue}
        w.queue += [c for c in due if safe_int(c.get("id")) not in queued]
    at = next((i for i, c in enumerate(w.queue) if safe_int(c.get("id")) == first), None)
    if at:
        w.queue.insert(0, w.queue.pop(at))
    if at is not None:
        w.urgent = first
    if fresh:
        _spawn(_walk_task(account_id))
    return w


async def _walk_task(account_id: str) -> None:
    w = _WALKS[account_id]
    settle = 0
    try:
        settle = await of_pacing.walk(account_id, "tracking_claimers", lambda: _walk_claimers(account_id))
    except Exception:
        log.info("of-tracking claimers walk failed account=%s", account_id, exc_info=True)
    finally:
        if _WALKS.get(account_id) is w:
            del _WALKS[account_id]
        w.forced_done.set()
        _progress(account_id)
    if settle:
        await of_pacing.walk(account_id, "tracking_claimers", lambda: _settle_shares(account_id))


def _next_due(account_id: str, w: _Walk) -> dict | None:
    now = time.monotonic()
    while w.queue:
        c = w.queue.pop(0)
        cid = safe_int(c.get("id"))
        if cid in w.forced:
            if _claim_due((account_id, cid), c):
                return c
            w.release(cid)
        elif _walk_due(account_id, c, now):
            return c
    return None


async def _walk_claimers(account_id: str) -> int:
    w = _WALKS[account_id]
    client = None
    walked = unforced = unsynced = 0
    while w.queue or unsynced:
        if not w.queue:
            unsynced = 0
            async with walk_lock(account_id):
                await _sync_lists(account_id, client, w.campaigns)
            continue
        async with walk_lock(account_id):
            c = _next_due(account_id, w)
            if c is None:
                continue
            cid, subs = safe_int(c.get("id")), safe_int(c.get("countSubscribers"))
            forced = cid in w.forced
            try:
                if client is None:
                    client = await asyncio.to_thread(ax._make_client, account_id)
                fans = await asyncio.to_thread(_fetch_claimers, client, cid)
            except Exception:
                log.info("of-tracking claimers failed account=%s id=%s", account_id, cid, exc_info=True)
                fans = None
            _claim_record((account_id, cid), subs, fans, time.monotonic())
            if forced:
                w.release(cid)
        walked += 1
        unforced += not forced
        unsynced += 1
        if w.urgent == cid or walked % _POP_EVERY == 0:
            w.urgent = None
            _progress(account_id)
    return unforced


async def _settle_shares(account_id: str) -> None:
    try:
        got = await _compute(account_id)
        if got is not None and not got.pending:
            await _refresh_shares(account_id, got, link_figures(got))
    except Exception:
        log.info("of-tracking share refresh after walk failed account=%s", account_id, exc_info=True)


class _Computed:

    def __init__(self, campaigns: list[dict], fans_by: dict[int, list[dict]], unknown: set[int], pending: set[int],
                 ended: set[int], ledger_since: datetime | None, currency: str | None):
        self.campaigns = campaigns
        self.fans_by = fans_by
        self.unknown = unknown
        self.pending = pending
        self.ended = ended
        self.spend: dict[tuple[int, int], dict] = {}
        self.ledger_since: datetime | None = ledger_since
        self.currency: str | None = currency
        self.claimed_by: dict[int, list[int]] = {}
        for cid, fans in fans_by.items():
            if cid in ended:
                continue
            for f in fans:
                self.claimed_by.setdefault(f["fan_id"], []).append(cid)


def _blank() -> dict[str, Any]:
    return {**{f"{b}_cents": 0 for b in _BUCKETS}, **{f"{b}_net_cents": 0 for b in _BUCKETS},
            "total_cents": 0, "total_net_cents": 0, "net_missing_count": 0}


def _ended_before_ledger(c: dict, ledger_since: datetime | None) -> bool:
    end = _parse_of_time(c.get("endDate"))
    return end is not None and ledger_since is not None and end < ledger_since


def _gather(account_id: str, campaigns: list[dict], ledger_since: datetime | None,
            currency: str | None) -> tuple[_Computed, list[dict]]:
    fans_by: dict[int, list[dict]] = {}
    unknown: set[int] = set()
    pending: set[int] = set()
    ended: set[int] = set()
    due: list[dict] = []
    now = time.monotonic()
    for c in campaigns:
        cid = safe_int(c.get("id"))
        if not cid:
            continue
        if _parse_of_time(c.get("createdAt")) is None:
            unknown.add(cid)
            continue
        if _ended_before_ledger(c, ledger_since):
            ended.add(cid)
            hit = _CLAIMERS_CACHE.get((account_id, cid))
            if hit is not None:
                fans_by[cid] = hit[2]
            continue
        if not _has_claimers(account_id, c):
            fans_by[cid] = []
            continue
        key = (account_id, cid)
        hit = _CLAIMERS_CACHE.get(key)
        if hit is not None:
            fans_by[cid] = hit[2]
        elif _claim_due(key, c):
            pending.add(cid)
        else:
            unknown.add(cid)
        if _walk_due(account_id, c, now):
            due.append(c)
    due.sort(key=lambda c: ((account_id, safe_int(c.get("id"))) in _CLAIMERS_CACHE, bool(c.get("isDeleted")),
                            -_parse_of_time(c.get("createdAt")).timestamp()))
    return _Computed(campaigns, fans_by, unknown, pending, ended, ledger_since, currency), due


async def _ledger_head(account_id: str) -> tuple[str | None, datetime | None]:
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        since = (await s.execute(select(func.min(Transaction.occurred_at))
                                 .where(Transaction.account_id == account_id))).scalar()
    return currency, since


async def _spend(account_id: str, campaigns: list[dict], fans_by: dict[int, list[dict]]):
    window = {safe_int(c.get("id")): (_parse_of_time(c.get("createdAt")), _parse_of_time(c.get("endDate")))
              for c in campaigns}
    claims: dict[int, list[tuple[datetime, int, datetime | None]]] = {}
    for cid, fans in fans_by.items():
        start, end = window[cid]
        for f in fans:
            claims.setdefault(f["fan_id"], []).append((start, cid, end))
    for lst in claims.values():
        lst.sort(reverse=True)

    out: dict[tuple[int, int], dict] = {}
    if not claims:
        return out
    async with get_session() as s:
        floor = min(st for lst in claims.values() for st, _c, _e in lst)
        rows = (await s.execute(
            select(Transaction.fan_id, Transaction.kind, Transaction.occurred_at,
                   Transaction.amount_cents, Transaction.net_cents)
            .where(Transaction.account_id == account_id,
                   Transaction.status.in_(TRACKED_STATUSES),
                   Transaction.fan_id.is_not(None),
                   Transaction.occurred_at >= floor)
        )).all()
    for fid, kind, at, gross, net in rows:
        lst = claims.get(int(fid))
        if not lst:
            continue
        cid = next((c for st, c, end in lst if st <= at and (end is None or at < end)), None)
        if cid is None:
            continue
        row = out.setdefault((cid, int(fid)), _blank())
        b = _BUCKET.get(kind, "other")
        row[f"{b}_cents"] += int(gross or 0)
        row["total_cents"] += int(gross or 0)
        if net is None:
            row["net_missing_count"] += 1
        else:
            row[f"{b}_net_cents"] += int(net)
            row["total_net_cents"] += int(net)
    return out


def _is_spender(row: dict | None) -> bool:
    return bool(row) and row["total_cents"] - row["subs_cents"] > 0


async def _compute(account_id: str, first: int | None = None) -> _Computed | None:
    gen = _GEN.get(account_id, 0)
    hit = _COMPUTED.get(account_id)
    if hit and time.monotonic() - hit[0] >= _COMPUTED_TTL:
        hit = None
    due: list[dict] = []
    if hit and hit[1] == gen:
        got = hit[2]
    else:
        listed_at = hit[0] if hit else time.monotonic()
        campaigns = hit[2].campaigns if hit else await _campaigns(account_id)
        if campaigns is None:
            return None
        async with _LOCKS.setdefault(account_id, asyncio.Lock()):
            currency, since = await _ledger_head(account_id)
            got, due = _gather(account_id, campaigns, since, currency)
            got.spend = await _spend(account_id, campaigns, got.fans_by)
        if _GEN.get(account_id, 0) == gen:
            _COMPUTED[account_id] = (listed_at, gen, got)
    _schedule(account_id, due, got.campaigns, first)
    return got


async def _sync_lists(account_id: str, client, campaigns: list[dict]) -> None:
    from link_metrics import sync_lists
    try:
        await sync_lists(account_id, "campaign", client,
                         {safe_int(c.get("id")): safe_int(c.get("countSubscribers")) for c in campaigns})
    except Exception:
        log.info("of-tracking list add failed account=%s", account_id, exc_info=True)


async def prewarm(account_id: str, lists: set[int] | None) -> bool:
    async with walk_lock(account_id):
        campaigns = await _campaigns(account_id)
        if campaigns is None:
            return False
        now = time.monotonic()
        moved: list[dict] = []
        for c in campaigns:
            key = (account_id, safe_int(c.get("id")))
            hit = _CLAIMERS_CACHE.get(key)
            if hit is None:
                continue
            if hit[0] == safe_int(c.get("countSubscribers")):
                _CLAIMERS_CACHE[key] = (hit[0], now, hit[2])
            elif lists is None or key[1] in lists:
                moved.append(c)
    if moved:
        w = _schedule(account_id, moved, campaigns, None, forced=True)
        if w is not None:
            await w.forced_done.wait()
    async with walk_lock(account_id):
        await _sync_lists(account_id, None, campaigns)
    return True


@router.get("/admin/of-tracking-links/earnings")
async def of_tracking_links_earnings(account_id: str = Query(...)) -> dict[str, Any]:
    """Per link: earnings (gross and net), fans who spent, fans counted (the
    link's claimers). A link with no figure (OF failed on it, no createdAt, or
    its claimers not counted yet: `pending` links, walked in the background)
    comes back with earnings null (the UI's "—"). A link that ended before the
    ledger's first row can own no sale (_spend: at < end): 0, its claimers
    never walked. OF down altogether is available:false, never a 500."""
    assert_account_owned(account_id)
    try:
        got = await _compute(account_id)
    except fanvue_backend.ERRORS:
        raise
    except Exception:
        log.info("of-tracking earnings failed account=%s", account_id, exc_info=True)
        got = None
    if got is None:
        return {"available": False, "links": [], "pending": 0}
    links = link_figures(got)
    if not got.pending:
        await _refresh_shares(account_id, got, links)
    return {"available": True, "links": links, "currency": got.currency, "pending": len(got.pending)}


async def _refresh_shares(account_id: str, got: _Computed, links: list[dict]) -> None:
    await link_share_api.refresh_shares(account_id, "campaign", {
        r["id"]: {**_serialize(c, None), **r} for c, r in zip(_dated(got), links)})


def _dated(got: _Computed) -> list[dict]:
    return [c for c in got.campaigns if safe_int(c.get("id"))]


def link_figures(got: _Computed) -> list[dict[str, Any]]:
    links = []
    for c in _dated(got):
        cid = safe_int(c.get("id"))
        if cid in got.unknown or cid in got.pending:
            links.append({"id": cid, "earnings_cents": None, "earnings_net_cents": None,
                          "fans_who_spent": None, "fans_counted": None, "net_missing_count": 0})
            continue
        priced = got.currency == tx_rollup.USD
        if cid in got.ended:
            walked = got.fans_by.get(cid)
            links.append({"id": cid, "earnings_cents": 0 if priced else None,
                          "earnings_net_cents": 0 if priced else None, "fans_who_spent": 0,
                          "fans_counted": None if walked is None else len(walked), "net_missing_count": 0})
            continue
        fans = got.fans_by.get(cid, [])
        rows = [got.spend.get((cid, f["fan_id"])) for f in fans]
        links.append({
            "id": cid,
            "earnings_cents": sum(r["total_cents"] for r in rows if r) if priced else None,
            "earnings_net_cents": sum(r["total_net_cents"] for r in rows if r) if priced else None,
            "fans_who_spent": sum(1 for r in rows if _is_spender(r)),
            "fans_counted": len(fans),
            "net_missing_count": sum(r["net_missing_count"] for r in rows if r),
        })
    return links


@router.get("/admin/of-tracking-links/{campaign_id}/fans")
async def of_tracking_link_fans(campaign_id: int, account_id: str = Query(...)) -> dict[str, Any]:
    """The Details overlay: every fan OF lists under the link, with the spend
    attributed to this link by kind (gross and net), most spent first; the rows
    sum to the link's Earnings. `also_claimed_by` names the fan's other links
    (their spend is split by time between them). `counted_from` is when the
    figures can start: the later of the link's creation and the account's
    earliest ledger row (the ledger backfills about 90 days). `pending` links
    are still being counted in the background (this one first): until this
    link is, `fans` is empty; until all are, the split may still move. Search
    and paging are client-side."""
    assert_account_owned(account_id)
    try:
        got = await _compute(account_id, first=campaign_id)
    except fanvue_backend.ERRORS:
        raise
    except Exception:
        log.info("of-tracking fans failed account=%s id=%s", account_id, campaign_id, exc_info=True)
        got = None
    if got is None:
        raise HTTPException(502, "Unable to load page. Try again later")
    link = next((c for c in got.campaigns if safe_int(c.get("id")) == campaign_id), None)
    if link is None:
        raise HTTPException(404, "tracking link not found")
    if campaign_id in got.fans_by:
        claimers = got.fans_by[campaign_id]
    elif campaign_id in got.pending or campaign_id in got.ended:
        claimers = []
    else:
        raise HTTPException(502, "Unable to load page. Try again later")
    fans = []
    for f in claimers:
        row = got.spend.get((campaign_id, f["fan_id"])) or _blank()
        others = [c for c in got.claimed_by.get(f["fan_id"], []) if c != campaign_id]
        fans.append({**f, **row, "also_claimed_by": others})
    fans.sort(key=lambda r: (-r["total_cents"], r["fan_id"]))
    created = _parse_of_time(link.get("createdAt"))
    since = max(created, got.ledger_since) if created and got.ledger_since else created
    return {"fans": fans, "counted_from": since.isoformat() + "Z" if since else None, "currency": got.currency,
            "pending": len(got.pending), "counting": campaign_id in got.pending}


class _MetaFields(BaseModel):
    """The Edit dialog's fields, kept locally (link_metrics): PUT /admin/link-meta
    and the create below take the same ones."""
    promo_cost: float | None = Field(None, ge=0, le=99_999_999.99)
    source: str | None = Field(None, max_length=100)
    tags: list[str] = Field(default_factory=list, max_length=20)
    list_id: str | None = Field(None, pattern=r"^\d{1,20}$")
    list_name: str | None = Field(None, max_length=64)


class _CreateBody(_MetaFields):
    account_id: str
    name: str


@router.post("/admin/of-tracking-links")
async def create_of_tracking_link(body: _CreateBody = Body(...)) -> dict[str, Any]:
    """Create on OF by name; Source, Promo cost, Tag and List are stored for the
    new id as the Edit dialog's save stores them. OF's reply without an id:
    the link is created, the fields are not (`meta_saved:false`), never lost
    silently."""
    assert_account_owned(body.account_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(422, "name is required")
    from link_metrics import clean_meta, meta_fields, store_meta
    meta = clean_meta(body)

    try:
        client, username = await _client_and_username(body.account_id)
        res = await asyncio.to_thread(lambda: client.create_tracking_link(name=name))
    except Exception as e:
        log.warning("of-tracking create failed account=%s", body.account_id, exc_info=True)
        raise HTTPException(502, f"OnlyFans tracking-link create failed (session/API): {repr(e)[:200]}")

    # OF's create returns the campaign (bare dict) or a list holding it.
    created = res
    if isinstance(res, list) and res:
        created = res[0]
    if not isinstance(created, dict):
        try:
            rows = await asyncio.to_thread(_read_all, client, body.account_id) or []
            created = next((c for c in rows
                            if c.get("campaignName") == name and not c.get("isDeleted")), {})
        except Exception:
            created = {}
    _invalidate(body.account_id)
    out = _serialize(created, username)
    cid = safe_int(out["id"])
    wanted = meta["promo_cost_cents"] is not None or meta["source"] or meta["tags"] or meta["list_id"]
    out.update(meta_fields(None))
    out["meta_saved"] = True
    if wanted:
        if cid:
            # A new link has no claimers: count 0 is "added", so the List's first add runs once one claims.
            out.update(await store_meta(body.account_id, "campaign", cid, meta, claim_count=0))
        else:
            out["meta_saved"] = False
    log.info("of_tracking_created account=%s id=%s code=%s meta_saved=%s", body.account_id, out["id"], out["code"],
             out["meta_saved"])
    return out


@router.delete("/admin/of-tracking-links/{campaign_id}")
async def delete_of_tracking_link(campaign_id: int, account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    try:
        client = await asyncio.to_thread(ax._make_client, account_id)
        await asyncio.to_thread(client.delete_tracking_link, int(campaign_id))
    except Exception as e:
        log.warning("of-tracking delete failed account=%s id=%s", account_id, campaign_id, exc_info=True)
        raise HTTPException(502, f"OnlyFans tracking-link delete failed: {repr(e)[:200]}")
    _invalidate(account_id)
    log.info("of_tracking_deleted account=%s id=%s", account_id, campaign_id)
    return {"deleted": campaign_id}
