from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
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
_tasks: dict[str, asyncio.Task] = {}


@dataclass(frozen=True)
class Page:
    rows: list[dict]
    missing: frozenset[int]


async def stored(account_id: str, rows: list[dict]) -> set[tuple[int, int]]:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import Message
    mids = decide.last_ids(rows)
    if not mids:
        return set()
    async with get_session() as s:
        return {(int(f), int(m)) for f, m in (await s.execute(select(Message.fan_id, Message.message_id).where(
            Message.account_id == str(account_id), Message.message_id.in_(list(mids))))).all()}


async def sync(account_id: str, rows: list[dict], source: str,
               have: set[tuple[int, int]] | None = None) -> set[int]:
    import messages
    import webhook_dispatch
    aid = str(account_id)
    if have is None:
        have = await stored(aid, rows)
    fans = decide.missing(rows, have)
    await messages.reconcile_chats_from_of(aid, rows, keep_newer_unread=True)
    for fan in fans:
        await webhook_dispatch.enqueue_fan_scrape(aid, fan, source)
    return set(fans)


async def _anchor(account_id: str, opened_at: datetime) -> datetime | None:
    from sqlalchemy import select

    from db.engine import get_session
    from db.models import Message
    async with get_session() as s:
        return (await s.execute(select(Message.created_at).where(
            Message.account_id == account_id, Message.direction == "in", Message.ingested_at < opened_at)
            .order_by(Message.created_at.desc()).limit(1))).scalar_one_or_none()


def _read(account_id: str, client: Any) -> list[dict]:
    with of_pacing.read_budget(READ_BUDGET_S), of_call_counter.caller(f"loop:{SOURCE}"):
        r = of_pacing.absorb_429(account_id, lambda: client.list_chats(limit=decide.ROWS, offset=0, order="recent"),
                                 prio=of_pacing.BACKGROUND)
    return list((r or {}).get("list") or (r or {}).get("chats") or [])


def _bump(account_id: str, lm: dict) -> None:
    import event_transcoder
    import events
    event = {"api2_chat_message": lm, "__account_id": account_id}
    events._bump(account_id, event, event_transcoder.patch_inbox_at_receipt(account_id, event))


async def run(account_id: str, client: Any, opened_at: datetime) -> dict:
    import account_health
    import accounts
    import relay_cache
    aid, t0 = str(account_id), time.monotonic()
    why = decide.skip(enabled=ENABLED, deactivated=await account_health.is_deactivated(aid),
                      session_dead=await account_health.is_session_dead(aid))
    if why is not None:
        log.info("open_catchup account=%s skipped=%s", aid, why)
        return {"skipped": why}
    await _sleep(random.uniform(0, JITTER_S))
    rows = await asyncio.to_thread(_read, aid, client)
    anchor = await _anchor(aid, opened_at)
    have = await stored(aid, rows)
    news = decide.bumps(aid, rows, have, anchor, watcher=accounts.is_watcher(aid))
    missing = await sync(aid, rows, SOURCE, have)
    for lm in news:
        _bump(aid, lm)
    if missing:
        relay_cache.invalidate("roster_count", aid)
    out = {"rows": len(rows), "saved": len(missing), "bumped": len(news),
           "ms": int((time.monotonic() - t0) * 1000), "page": Page(rows, frozenset(missing))}
    log.info("open_catchup account=%s rows=%d saved=%d bumped=%d ms=%d",
             aid, out["rows"], out["saved"], out["bumped"], out["ms"])
    return out


async def _run_and_hand_off(account_id: str, client: Any, opened_at: datetime) -> None:
    from automations import full_ai_catchup
    page = None
    try:
        page = (await run(account_id, client, opened_at)).get("page")
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — the next open or a chat-list read recovers
        log.warning("open_catchup_failed account=%s", account_id, exc_info=True)
    full_ai_catchup.consume(account_id, page)


def _start(account_id: str, client: Any, opened_at: datetime) -> None:
    old = _tasks.pop(account_id, None)
    if old is not None:
        old.cancel()
    task = asyncio.get_running_loop().create_task(
        _run_and_hand_off(account_id, client, opened_at), name=f"open-catchup:{account_id}")
    _tasks[account_id] = task
    task.add_done_callback(lambda t: _tasks.pop(account_id, None) if _tasks.get(account_id) is t else None)


def socket_opened(loop: asyncio.AbstractEventLoop, account_id: str, client: Any) -> None:
    if not ENABLED:
        return
    loop.call_soon_threadsafe(_start, str(account_id), client, datetime.utcnow())
