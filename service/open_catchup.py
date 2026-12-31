from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime
from typing import Any

import of_call_counter
import of_pacing
import open_catchup_decide as decide
from env_knob import env_float

log = logging.getLogger("of-relay.open_catchup")

ENABLED = env_float("OPEN_CATCHUP", 1.0, 0.0) != 0.0
JITTER_S = 3.0
READ_BUDGET_S = 30.0
SOURCE = "open_catchup"

_sleep = asyncio.sleep
_clock = time.monotonic
_tasks: dict[str, asyncio.Task] = {}
_pending: dict[str, tuple[Any, datetime]] = {}


async def stored(account_id: str, rows: list[dict]) -> set[tuple[int, int]]:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import Message
    pairs = {(fan, mid) for fan, mid, _ in filter(None, map(decide._last, rows))}
    if not pairs:
        return set()
    fan_ids = sorted({f for f, _ in pairs})
    msg_ids = sorted({m for _, m in pairs})
    async with get_session() as s:
        return {(int(f), int(m)) for f, m in (await s.execute(select(Message.fan_id, Message.message_id).where(
            Message.account_id == str(account_id),
            Message.fan_id.in_(fan_ids),
            Message.message_id.in_(msg_ids)))).all() if (int(f), int(m)) in pairs}


async def _gaps(account_id: str, heads: dict[int, int], anchor: datetime, opened_at: datetime) -> set[int]:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import Message
    if not heads:
        return set()
    async with get_session() as s:
        late = {int(f) for f, m, at in (await s.execute(select(
            Message.fan_id, Message.message_id, Message.ingested_at).where(
            Message.account_id == account_id,
            Message.fan_id.in_(list(heads)),
            Message.message_id.in_(list(heads.values()))))).all()
            if heads.get(int(f)) == int(m) and at is not None and at >= opened_at}
        if not late:
            return set()
        covered = {int(f) for (f,) in (await s.execute(select(Message.fan_id).where(
            Message.account_id == account_id, Message.direction == "in", Message.fan_id.in_(list(late)),
            Message.created_at > anchor, Message.created_at <= opened_at,
            Message.message_id.notin_(list(heads.values()))).distinct())).all()}
    return late - covered


async def _anchor(account_id: str, opened_at: datetime) -> datetime | None:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import Message
    async with get_session() as s:
        return (await s.execute(select(Message.created_at).where(
            Message.account_id == account_id, Message.direction == "in", Message.ingested_at < opened_at)
            .order_by(Message.created_at.desc()).limit(1))).scalar_one_or_none()


def _read(account_id: str, client: Any, offset: int, budget: float) -> dict:
    with of_pacing.read_budget(budget), of_call_counter.caller(f"loop:{SOURCE}"):
        return of_pacing.absorb_429(
            account_id, lambda: client.list_chats(limit=decide.ROWS, offset=offset, order="recent"),
            prio=of_pacing.BACKGROUND)


async def _scan(aid: str, client: Any, anchor: datetime | None) -> list[dict]:
    rows: dict[Any, dict] = {}
    offset, end = 0, _clock() + READ_BUDGET_S
    for n in range(decide.MAX_PAGES):
        left = end - _clock()
        if n and left <= 0:
            break
        try:
            r = await asyncio.to_thread(_read, aid, client, offset, left)
        except Exception:
            if not n:
                raise
            log.info("open_catchup account=%s scan stopped at offset=%d", aid, offset, exc_info=True)
            break
        page = r.get("list") or r.get("chats") or []
        fresh = [ch for ch in page if (ch.get("withUser") or {}).get("id") not in rows]
        for ch in fresh:
            rows[(ch.get("withUser") or {}).get("id")] = ch
        if not fresh or not r.get("hasMore") or not decide.more(page, anchor):
            break
        offset = decide.next_offset(offset, len(page))
    else:
        log.warning("open_catchup account=%s page_cap pages=%d next_offset=%d", aid, decide.MAX_PAGES, offset)
    return list(rows.values())


async def sync(
    aid: str, rows: list[dict], source: str, *, fence: Any = None, keep_newer_unread: bool = False,
    anchor: datetime | None = None, opened_at: datetime | None = None,
) -> tuple[set[tuple[int, int]], list[int], int, set[int]]:
    import messages
    import webhook_dispatch

    gaps: set[int] = set()
    have = await stored(aid, rows)
    missing = picks = decide.missing(rows, have)
    if opened_at is not None:
        gaps = set() if anchor is None else await _gaps(
            aid, decide.gap_heads(rows, have, anchor), anchor, opened_at)
        picks, dropped = decide.peeks(rows, have, gaps)
        if dropped:
            log.warning("open_catchup account=%s peek_cap kept=%d dropped=%d", aid, len(picks), dropped)
    if rows:
        await messages.reconcile_chats_from_of(aid, rows, fence, keep_newer_unread=keep_newer_unread)
    saved = 0
    for fan in picks:
        saved += await webhook_dispatch.enqueue_fan_scrape(aid, fan, source, peek_only=True)
    return have, missing, saved, gaps


async def run(account_id: str, client: Any, opened_at: datetime) -> dict:
    import account_health
    import accounts
    import event_transcoder
    import events
    import relay_cache
    aid, t0 = str(account_id), time.monotonic()
    why = decide.skip(enabled=ENABLED, deactivated=await account_health.is_deactivated(aid),
                      session_dead=await account_health.is_session_dead(aid))
    if why is not None:
        log.info("open_catchup account=%s skipped=%s", aid, why)
        return {"skipped": why}
    await _sleep(random.uniform(0, JITTER_S))
    anchor = await _anchor(aid, opened_at)
    rows = await _scan(aid, client, anchor)
    have, missing, saved, gaps = await sync(aid, rows, SOURCE, keep_newer_unread=True, anchor=anchor, opened_at=opened_at)
    news = decide.bumps(rows, have, anchor, watcher=accounts.is_watcher(aid))
    for lm in news:
        events.bump_head(aid, lm)
    late = {*missing, *gaps}
    for fan, _, lm in filter(None, map(decide._last, rows)):
        if fan not in late:
            continue
        relay_cache.patch("list_chats", aid, event_transcoder._inbox_patcher(fan, lm, outbound=True))
        await events.broadcast({"chat_gap_filled": {"fan_id": events.js_safe_id(fan)}, "__account_id": aid})
    if missing:
        relay_cache.invalidate("roster_count", aid)
    out = {"rows": len(rows), "saved": saved, "bumped": len(news),
           "ms": int((time.monotonic() - t0) * 1000)}
    log.info("open_catchup account=%s rows=%d saved=%d bumped=%d ms=%d",
             aid, out["rows"], out["saved"], out["bumped"], out["ms"])
    return out


async def _run(account_id: str, client: Any, opened_at: datetime) -> None:
    try:
        while True:
            try:
                await run(account_id, client, opened_at)
            except Exception:  # noqa: BLE001 — the next open or a chat-list read recovers
                log.warning("open_catchup_failed account=%s", account_id, exc_info=True)
            pending = _pending.pop(account_id, None)
            if pending is None:
                return
            client, opened_at = pending
    finally:
        _tasks.pop(account_id, None)
        _pending.pop(account_id, None)


def _start(account_id: str, client: Any, opened_at: datetime) -> None:
    if account_id in _tasks:
        _, pending_opened_at = _pending.get(account_id, (None, opened_at))
        _pending[account_id] = (client, min(opened_at, pending_opened_at))
        return
    task = asyncio.get_running_loop().create_task(
        _run(account_id, client, opened_at), name=f"open-catchup:{account_id}")
    _tasks[account_id] = task


def socket_opened(loop: asyncio.AbstractEventLoop, account_id: str, client: Any) -> None:
    if not ENABLED:
        return
    loop.call_soon_threadsafe(_start, str(account_id), client, datetime.utcnow())
