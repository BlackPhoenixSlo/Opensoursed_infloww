from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text

import platforms
import tx_rollup
from attribution import _MASS_PLACEHOLDER_BASE, _MASS_PLACEHOLDER_CEIL
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from of_rich_text import of_plain
from stats_window import report_scope_ids, stats_guard

log = logging.getLogger("of-relay.chat_export")
router = APIRouter(dependencies=[Depends(stats_guard)])

# Owner: drop templated/fan-out sends only; 1:1 AI and chatter kinds (full_ai_chat, autoreply, ai_chatter...) stay in.
MASS_LIKE_KINDS: tuple[str, ...] = (
    "send_mass_message", "mass_message", "mass_premade", "priority_mass", "mass_nudge", "online_blast",
    "detected_blast", "ppv_send", "reply_mass_funnel",
    "welcome", "send_welcome", "welcome_new_sub", "followup", "send_followup", "purchase_followup",
    "nudge_online", "promo_reactivate", "reengage_buyers", "birthday_message", "expired_message",
    "expiry_message", "resubscribe_message",
)
DM_KINDS: tuple[str, ...] = ("tip", "ppv_message")
BURST_GAP_S = 180
BURST_MIN_FANS = 5
PULL_RUN_BUDGET_S = 300.0
PULL_RUN_MAX_CHUNKS = 200
PULL_IDLE_RUNS = 2
MAX_PULL_FANS = 200

_TS = "%Y-%m-%d %H:%M:%S.%f"
_KINDS_SQL = ", ".join(f"'{k}'" for k in MASS_LIKE_KINDS)
_TRACKED_SQL = ", ".join(f"'{s}'" for s in TRACKED_STATUSES)
_DM_SQL = ", ".join(f"'{k}'" for k in DM_KINDS)
_REAL_ROW = f"NOT (m.message_id >= {_MASS_PLACEHOLDER_BASE} AND m.message_id < {_MASS_PLACEHOLDER_CEIL})"


def _mass_like(m: str) -> str:
    burst = (f"(SELECT COUNT(*) FROM (SELECT DISTINCT b.fan_id FROM messages b WHERE b.account_id = {m}.account_id "
             f"AND b.direction = 'out' AND b.created_at >= strftime('%Y-%m-%d %H:%M:%f', {m}.created_at, "
             f"'-{BURST_GAP_S} seconds') AND b.created_at <= strftime('%Y-%m-%d %H:%M:%f', {m}.created_at, "
             f"'+{BURST_GAP_S} seconds') || '999' AND b.price_cents = {m}.price_cents AND b.body = {m}.body "
             f"LIMIT {BURST_MIN_FANS})) >= {BURST_MIN_FANS}")
    raw = f"CASE WHEN json_valid({m}.raw_json) THEN {m}.raw_json END"
    qid = f"json_extract({raw}, '$.queueId')"
    shared = (f"EXISTS (SELECT 1 FROM messages o WHERE o.account_id = {m}.account_id AND o.direction = 'out' "
              f"AND o.created_at >= strftime('%Y-%m-%d %H:%M:%f', {m}.created_at, '-1 day') "
              f"AND o.created_at <= strftime('%Y-%m-%d %H:%M:%f', {m}.created_at, '+1 day') "
              f"AND o.fan_id <> {m}.fan_id AND o.raw_json LIKE '%queueId%' "
              f"AND json_extract(CASE WHEN json_valid(o.raw_json) THEN o.raw_json END, '$.queueId') = {qid})")
    queued = (f"({m}.raw_json LIKE '%queueId%' AND {qid} IS NOT NULL AND (json_extract({raw}, '$.isFromQueue') = 1 "
              f"OR EXISTS (SELECT 1 FROM mass_runs q WHERE q.account_id = {m}.account_id AND q.queue_id = {qid}) "
              f"OR {shared}))")
    return (f"CASE WHEN {m}.direction = 'out' AND ({m}.mass_run_id IS NOT NULL OR {m}.funnel_step IS NOT NULL "
            f"OR {m}.automation_kind IN ({_KINDS_SQL}) OR {queued} "
            f"OR ({m}.price_cents > 0 AND {burst})) THEN 1 ELSE 0 END")


EXPORT_SQL = f"""
WITH s AS (
  SELECT t.fan_id, t.id, t.occurred_at, t.amount_cents AS cents,
    CASE WHEN t.kind = 'ppv_message' AND m.message_id IS NULL THEN t.amount_cents ELSE 0 END AS unv,
    CASE WHEN m.automation_kind IS NOT NULL THEN 1 ELSE 0 END AS ai
  FROM transactions t
  LEFT JOIN messages m ON m.account_id = t.account_id AND m.fan_id = t.fan_id AND m.message_id = t.message_id
  WHERE t.account_id = :aid AND t.fan_id IS NOT NULL AND t.kind IN ({_DM_SQL}) AND t.status IN ({_TRACKED_SQL})
    AND (:fids IS NULL OR t.fan_id IN (SELECT value FROM json_each(:fids))) AND {_mass_like('m')} = 0
    AND NOT EXISTS (SELECT 1 FROM fans g WHERE g.account_id = t.account_id AND g.fan_id = t.fan_id
      AND g.of_gone_at IS NOT NULL)
), r AS (
  SELECT fan_id, id, occurred_at, ai,
    SUM(cents) OVER (PARTITION BY fan_id ORDER BY occurred_at, id ROWS UNBOUNDED PRECEDING) AS run,
    SUM(unv) OVER (PARTITION BY fan_id ORDER BY occurred_at, id ROWS UNBOUNDED PRECEDING) AS unv_run,
    SUM(cents) OVER (PARTITION BY fan_id) AS total,
    SUM(unv) OVER (PARTITION BY fan_id) AS unv_total
  FROM s
), c AS (
  SELECT r.*, ROW_NUMBER() OVER (PARTITION BY fan_id, run > :max ORDER BY occurred_at, id) AS nth FROM r
), f AS (
  SELECT fan_id, MAX(total) AS chat_cents,
    MAX(CASE WHEN run > :max AND nth = 1 THEN occurred_at END) AS cut_at,
    MAX(CASE WHEN run > :max AND nth = 1 THEN run END) AS cut_made,
    MAX(CASE WHEN run > :max AND nth = 1 THEN unv_run END) AS cut_unv,
    MAX(unv_total) AS unv_total, MAX(ai) AS ai_sold
  FROM c GROUP BY fan_id HAVING MAX(total) >= :min
), page AS (
  SELECT fan_id, chat_cents, cut_at, COALESCE(cut_made, chat_cents) AS made_cents,
    COALESCE(cut_unv, unv_total) AS unverified_cents, ai_sold, COUNT(*) OVER () AS n_rows
  FROM f ORDER BY cut_at IS NOT NULL, chat_cents DESC, fan_id LIMIT :limit OFFSET :offset
)
SELECT page.*, fans.of_display_name, fans.of_username,
  sh.last_message_id IS NOT NULL AND sh.gap_before_id IS NULL AND sh.history_deferred_at IS NULL AS complete,
  (SELECT COUNT(*) FROM messages m WHERE m.account_id = :aid AND m.fan_id = page.fan_id
     AND (page.cut_at IS NULL OR m.created_at <= page.cut_at) AND {_REAL_ROW}) AS msgs,
  (SELECT MIN(m.created_at) FROM messages m WHERE m.account_id = :aid AND m.fan_id = page.fan_id) AS first_at,
  (SELECT MAX(m.created_at) FROM messages m WHERE m.account_id = :aid AND m.fan_id = page.fan_id
     AND (page.cut_at IS NULL OR m.created_at <= page.cut_at)) AS last_at,
  (SELECT COALESCE(SUM(t.amount_cents), 0) FROM transactions t WHERE t.account_id = :aid
     AND t.fan_id = page.fan_id AND t.status IN ({_TRACKED_SQL})) AS lifetime_cents
FROM page
LEFT JOIN fans ON fans.account_id = :aid AND fans.fan_id = page.fan_id
LEFT JOIN scrape_history sh ON sh.account_id = :aid AND sh.fan_id = page.fan_id
ORDER BY page.cut_at IS NOT NULL, page.chat_cents DESC, page.fan_id
"""



def thread_sql(*, until: bool, after: bool) -> str:
    return (f"SELECT m.message_id, m.direction, m.body, m.created_at, m.price_cents, m.is_paid, m.purchased_at, "
            f"m.is_tip, m.is_unsent, m.automation_kind, m.media_count, {_mass_like('m')} AS mass "
            f"FROM messages m WHERE m.account_id = :aid AND m.fan_id = :fid AND {_REAL_ROW}"
            + (" AND m.created_at <= :until" if until else "")
            + (" AND (m.created_at > :after_at OR (m.created_at = :after_at AND m.message_id > :after_id))"
               if after else "")
            + " ORDER BY m.created_at, m.message_id LIMIT :limit")


_HISTORY_SQL = ("SELECT last_message_id IS NOT NULL AND gap_before_id IS NULL AND history_deferred_at IS NULL "
                "FROM scrape_history WHERE account_id = :aid AND fan_id = :fid")


async def _one_creator(account_id: str) -> str:
    ids, _ = await report_scope_ids(account_id)
    if account_id not in ids:
        raise HTTPException(status_code=404, detail="Creator not found")
    p = platforms.for_account(account_id)
    if p is not platforms.ONLYFANS:
        raise HTTPException(status_code=501, detail=f"Chat export: not available for {p.label}")
    async with get_session() as s:
        return (await tx_rollup.ledger(s, [account_id])).of(account_id) or tx_rollup.USD


def _stamp(raw: Any) -> str | None:
    if raw is None:
        return None
    dt = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
    return dt.strftime(_TS)


def _iso(raw: Any) -> str | None:
    stamp = _stamp(raw)
    return stamp.replace(" ", "T") + "Z" if stamp else None


def _parse_until(raw: str | None, field: str) -> str | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"invalid {field}") from e
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.strftime(_TS)


@dataclass
class _Pulls:
    queue: list[int] = field(default_factory=list)
    running: int | None = None
    last: dict[int, str] = field(default_factory=dict)
    task: asyncio.Task | None = None


_pulls: dict[str, _Pulls] = {}


def _pull_state(account_id: str, fan_id: int) -> tuple[str | None, str | None]:
    p = _pulls.get(account_id)
    if p is None:
        return None, None
    if p.running == fan_id:
        return "running", None
    if fan_id in p.queue:
        return "queued", None
    return None, p.last.get(fan_id)


async def _pull_chat(account_id: str, fan_id: int) -> str:
    from messages import _pull_whole_history

    idle = 0
    while True:
        r = await _pull_whole_history(account_id, fan_id, budget_s=PULL_RUN_BUDGET_S, max_chunks=PULL_RUN_MAX_CHUNKS)
        if r.gone:
            return "gone"
        if r.complete:
            return "complete"
        if r.rate_limited:
            return "rate_limited"
        idle = 0 if r.inserted else idle + 1
        if idle >= PULL_IDLE_RUNS:
            return "stalled"


async def _drain(account_id: str, p: _Pulls) -> None:
    try:
        while p.queue:
            fan_id = p.running = p.queue.pop(0)
            try:
                out = await _pull_chat(account_id, fan_id)
            except Exception:
                log.warning("chat_export_pull_failed account=%s chat=%s", account_id, fan_id, exc_info=True)
                out = "error"
            p.running = None
            p.last[fan_id] = out
            if out == "rate_limited":
                p.last.update({f: "rate_limited" for f in p.queue})
                p.queue.clear()
    finally:
        p.running = None
        p.task = None


class PullBody(BaseModel):
    fan_ids: list[int] = Field(..., min_length=1, max_length=MAX_PULL_FANS)


@router.get("/admin/stats/chat-export")
async def chat_export(
    account_id: str = Query(...),
    min_cents: int = Query(1000, ge=0),
    max_cents: int = Query(50000, ge=0),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    fan_id: list[int] | None = Query(None, description="Only these fans' rows, e.g. to watch a pull"),
) -> dict[str, Any]:
    """Fans whose 1:1 chat spend (chat tips + DM PPV, cleared and pending) falls in [min, max], then the
    fans above max cut at the sale that crossed max. Sales on mass-like sends are left out; a DM PPV the
    ledger never linked to a message still counts, reported apart as `unverified_cents`. Fans OF reported
    deleted are left out; with `fan_id`, `gone` lists the asked ones that are."""
    if max_cents < min_cents:
        raise HTTPException(status_code=400, detail="max_cents below min_cents")
    currency = await _one_creator(account_id)
    fids = json.dumps(fan_id) if fan_id else None
    async with get_session() as s:
        rows = (await s.execute(text(EXPORT_SQL), {
            "aid": account_id, "min": min_cents, "max": max_cents, "limit": limit, "offset": offset,
            "fids": fids,
        })).all()
        gone = [] if fids is None else [int(f) for f in (await s.execute(text(
            "SELECT fan_id FROM fans WHERE account_id = :aid AND of_gone_at IS NOT NULL "
            "AND fan_id IN (SELECT value FROM json_each(:fids))"), {"aid": account_id, "fids": fids})).scalars()]
    out = []
    for r in rows:
        pull, result = _pull_state(account_id, int(r.fan_id))
        out.append({
            "fan_id": int(r.fan_id),
            "name": r.of_display_name,
            "username": r.of_username,
            "first_at": _iso(r.first_at),
            "last_at": _iso(r.last_at),
            "chat_cents": int(r.chat_cents),
            "unverified_cents": int(r.unverified_cents or 0),
            "lifetime_cents": int(r.lifetime_cents or 0),
            "cut_at": _iso(r.cut_at),
            "made_cents": int(r.made_cents),
            "msgs": int(r.msgs or 0),
            "history_complete": bool(r.complete),
            "ai_sold": bool(r.ai_sold),
            "currency": currency,
            "pull": pull,
            "pull_result": result,
        })
    total = int(rows[0].n_rows) if rows else 0
    return {"account_id": account_id, "rows": out, "total": total, "offset": offset,
            "has_more": offset + len(out) < total, "gone": gone,
            "currency": currency}


@router.post("/admin/stats/chat-export/pull")
async def chat_export_pull(body: PullBody, account_id: str = Query(...)) -> dict[str, Any]:
    """Queues full-history pulls for these fans; the Creator's queue pulls one chat at a time in the
    background, each until its start is reached, OF reports the account deleted, OF rate-limits, or two
    runs in a row add nothing. Rate-limited drops the rest of the queue. Watch it on the list's `pull`."""
    await _one_creator(account_id)
    p = _pulls.setdefault(account_id, _Pulls())
    queued = 0
    for fan_id in dict.fromkeys(body.fan_ids):
        if fan_id == p.running or fan_id in p.queue:
            continue
        p.last.pop(fan_id, None)
        p.queue.append(fan_id)
        queued += 1
    if p.queue and p.task is None:
        p.task = asyncio.create_task(_drain(account_id, p), name=f"chat-export-pull-{account_id}")
    return {"account_id": account_id, "queued": queued, "waiting": len(p.queue)}


@router.get("/admin/stats/chat-export/thread")
async def chat_export_thread(
    account_id: str = Query(...),
    fan_id: int = Query(...),
    until: str | None = Query(None),
    after: str | None = Query(None, description="Cursor from the previous page's `next`"),
    limit: int = Query(200, ge=1, le=1000),
) -> dict[str, Any]:
    """One fan's chat, oldest first, from the local DB (never OF). `until` stops at a row's cut_at."""
    currency = await _one_creator(account_id)
    after_at = after_id = None
    if after:
        at, _, mid = after.rpartition("_")
        if not mid.lstrip("-").isdigit():
            raise HTTPException(status_code=400, detail="invalid after")
        after_at, after_id = _parse_until(at, "after"), int(mid)
    cut = _parse_until(until, "until")
    params = {"aid": account_id, "fid": fan_id, "until": cut, "after_at": after_at, "after_id": after_id,
              "limit": limit}
    async with get_session() as s:
        rows = (await s.execute(text(thread_sql(until=cut is not None, after=after_at is not None)), params)).all()
        complete = (await s.execute(text(_HISTORY_SQL), {"aid": account_id, "fid": fan_id})).scalar()
    msgs = [{
        "id": int(r.message_id),
        "dir": r.direction,
        "body": of_plain(r.body),
        "at": _iso(r.created_at),
        "price_cents": int(r.price_cents or 0),
        "bought": bool(r.is_paid) or r.purchased_at is not None,
        "tip": bool(r.is_tip),
        "unsent": bool(r.is_unsent),
        "mass": bool(r.mass),
        "ai": r.automation_kind,
        "n_media": int(r.media_count or 0),
    } for r in rows]
    nxt = f"{_iso(rows[-1].created_at)}_{int(rows[-1].message_id)}" if len(rows) == limit else None
    return {"messages": msgs, "next": nxt, "history_complete": bool(complete), "currency": currency}
