from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime

from sqlalchemy import select

import cadence
import of_pacing
import of_ws
import platforms
import read_cache
from db.engine import get_session
from db.models import Chat
from owed_chats import OWED_TABLES, OWED_WINDOW, owed_filter

log = logging.getLogger("of-relay.owe_verify")

ENABLED = os.environ.get("OWE_VERIFY", "1").strip().lower() not in ("0", "off", "false", "no")
SUSPECTS = 10
PEEK_GAP_S = 5.0
IDLE_GAP_S = 30.0
TICK_S = 1.0
READ_BUDGET_S = 2.0
RETRY_S = 300.0

_confirmed: dict[str, dict[int, tuple[float, int]]] = {}
_retry_at: dict[str, dict[int, float]] = {}
_next_at: dict[str, float] = {}
_task: asyncio.Task | None = None


async def _suspects(aid: str) -> list[tuple[int, int]]:
    now = datetime.utcnow()
    hit, held = read_cache.get(OWED_TABLES, "suspects", account_id=aid)
    if hit and now < held[0]:
        return held[1]
    before = read_cache.stamp(OWED_TABLES, account_id=aid)
    stmt = owed_filter(select(Chat.fan_id, Chat.last_message_id, Chat.last_message_at).where(Chat.account_id == aid), now)
    async with get_session() as s:
        rows = (await s.execute(stmt.order_by(Chat.last_message_at.desc()).limit(SUSPECTS))).all()
    suspects = [(int(r.fan_id), int(r.last_message_id)) for r in rows]
    first_leaves_window = min((r.last_message_at + OWED_WINDOW for r in rows), default=datetime.max)
    read_cache.store(OWED_TABLES, "suspects", (first_leaves_window, suspects), before, account_id=aid)
    return suspects


async def _still_owed(aid: str, fan: int) -> int | None:
    stmt = owed_filter(select(Chat.last_message_id).where(Chat.account_id == aid, Chat.fan_id == fan),
                       datetime.utcnow())
    async with get_session() as s:
        return (await s.execute(stmt)).scalar_one_or_none()


class _Yield(Exception):
    pass


class _Peek:
    def __init__(self, client, admit):
        self._client, self._admit, self.user_id, self.head = client, admit, client.user_id, None

    def get_messages(self, chat_id, **kw):
        if not self._admit():
            raise _Yield()
        kw.pop("peek", None)
        page = self._client.get_messages(chat_id, peek=True, **kw)
        self.head = max((int(m["id"]) for m in page.get("list") or [] if m.get("id") is not None), default=None)
        return page


def _idle(aid: str, epoch: float | None) -> bool:
    return (epoch is not None and of_ws.connected_since(aid) == epoch
            and not of_pacing.user_active(aid) and not of_pacing.cooling(aid))


async def _verify_one(aid: str) -> float | None:
    epoch = of_ws.connected_since(aid)
    if not _idle(aid, epoch) or platforms.Lack.THREAD_PEEK in platforms.for_account(aid).lacks:
        return None
    suspects = await _suspects(aid)
    seen = {f: v for f, v in _confirmed.get(aid, {}).items() if v[0] == epoch}
    _confirmed[aid] = seen
    now = time.monotonic()
    backoff = {f: t for f, t in _retry_at.get(aid, {}).items() if t > now}
    _retry_at[aid] = backoff
    fan, was = next(((f, h) for f, h in suspects if seen.get(f) != (epoch, h) and f not in backoff), (None, None))
    if fan is None:
        return IDLE_GAP_S
    if not _idle(aid, epoch):
        return PEEK_GAP_S
    import automation_executor as ax
    from automations.scrape_chats import _scrape_one_chat
    from messages import _of_user_gone, mark_fan_gone
    try:
        client = _Peek(await asyncio.to_thread(ax._make_client, aid), lambda: _idle(aid, epoch))
        with of_pacing.read_budget(READ_BUDGET_S):
            await of_pacing.walk(aid, "owe_verify", lambda: _scrape_one_chat(
                aid, client.user_id, client, fan, None, page_size=10, max_pages=1, mode="peek", fill_gap=False))
    except asyncio.CancelledError:
        raise
    except _Yield:
        return PEEK_GAP_S
    except Exception as exc:  # noqa: BLE001 — a failed peek backs off this fan only; the other suspects keep moving
        gone = _of_user_gone(exc)
        if gone:
            seen[fan] = (epoch, was)
            await mark_fan_gone(aid, fan)
        else:
            backoff[fan] = time.monotonic() + RETRY_S
        log.info("owe_verify_failed account=%s fan=%s error=%s gone=%d", aid, fan, type(exc).__name__, int(gone))
        return PEEK_GAP_S
    head = await _still_owed(aid, fan)
    seen.pop(fan, None)
    verdict = "dropped"
    if head is not None and head == client.head:
        seen[fan] = (epoch, int(head))
        verdict = "confirmed"
    elif head is not None:
        backoff[fan] = time.monotonic() + RETRY_S
        verdict = "unverified"
    log.info("owe_verify account=%s fan=%s verdict=%s", aid, fan, verdict)
    return PEEK_GAP_S


async def tick() -> None:
    for aid in list(of_ws._LIVE_PUMPS):
        if time.monotonic() < _next_at.get(aid, 0.0):
            continue
        try:
            gap = await _verify_one(aid)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — one Creator's failed peek never stops the others
            log.info("owe_verify_failed account=%s error=%s", aid, type(exc).__name__)
            gap = PEEK_GAP_S
        if gap is not None:
            _next_at[aid] = time.monotonic() + gap


async def _loop() -> None:
    await cadence.run_periodic(lambda: tick(), TICK_S, logger=log, error_msg="owe_verify_tick_failed", wait_ready=True)


def start() -> asyncio.Task | None:
    global _task
    if not ENABLED:
        return None
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="owe-verify")
    return _task
