from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime, timedelta
from weakref import WeakValueDictionary

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from starlette.requests import ClientDisconnect

import accounts
import events
import fanvue_backend
import fanvue_ids
import fanvue_revenue
import fanvue_webhook as fw
import platforms
import read_flip
import secrets_store
from capped_body import capped_body
from db.engine import get_session
from db.models import FanvueWebhookEvent
from db_retention import _FANVUE_WEBHOOK_RETAIN_S
from fanvue_poll import frame_of

PATH = "/webhooks/fanvue"
BODY_MAX = 64 * 1024
REFUSAL_LOG_EVERY_S = 60.0
BADGE_KEPT = 10_000
UNSENT_REASON = "fanvue:deleted"
WAKE_SPACING_S = 15.0
RETRY_CAP = 6
RETRY_BASE_S = 30.0
RETRY_GRACE_S = 15.0
RETRY_BATCH = 50

log = logging.getLogger("of-relay.fanvue-webhook")
router = APIRouter()
_deliveries: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_inflight: set[str] = set()


class _Refusals:
    count = 0
    logged_at = float("-inf")


def _refuse(reason: str) -> Response:
    _Refusals.count += 1
    now = time.monotonic()
    if now - _Refusals.logged_at >= REFUSAL_LOG_EVERY_S:
        log.warning("fanvue_webhook_refused reason=%s count=%d", reason, _Refusals.count)
        _Refusals.count, _Refusals.logged_at = 0, now
    return Response(status_code=401)


def _ok() -> Response:
    return JSONResponse({})


def _secrets() -> list[str]:
    return [s.strip() for s in secrets_store.get("FANVUE_WEBHOOK_SECRET").split(",") if s.strip()]


def _linked(creator: str) -> bool:
    return bool(accounts.UUID_SHAPE.fullmatch(creator)) and accounts.get_platform(creator) == platforms.FANVUE.key


@router.post(PATH)
async def receive(request: Request) -> Response:
    try:
        raw = await capped_body(request, BODY_MAX)
    except ClientDisconnect:
        return Response(status_code=400)
    if raw is None:
        return Response(status_code=413)
    if fw.is_probe(raw):
        return _ok()
    secrets = _secrets()
    if not fw.verify(raw, request.headers.get("x-fanvue-signature"), secrets, time.time()):
        return _refuse("bad_signature" if secrets else "no_secret")
    d = fw.envelope(raw)
    if isinstance(d, str):
        log.info("fanvue_webhook_dropped reason=%s", d)
        return _ok()
    if not _linked(d.creator):
        log.info("fanvue_webhook_dropped reason=foreign_creator type=%s", d.type)
        return _ok()
    async with _deliveries.setdefault(d.event_id, asyncio.Lock()):
        fresh = await _store(d, raw)
        if not fresh:
            if d.event_id in _inflight or (stored := await _unapplied(d.event_id)) is None:
                log.info("fanvue_webhook_duplicate type=%s", d.type)
                return _ok()
            d = fw.envelope(stored)
            if isinstance(d, str) or not _linked(d.creator):
                return _ok()
        with contextlib.suppress(Exception):
            await apply(d, retry=not fresh)
    return _ok()


async def _store(d: fw.Delivery, raw: bytes) -> bool:
    async with get_session() as s:
        res = await s.execute(sqlite_insert(FanvueWebhookEvent).values(
            event_id=d.event_id, account_id=d.creator, type=d.type, raw=raw, received_at=datetime.utcnow(),
        ).on_conflict_do_nothing(index_elements=["event_id"]))
        return bool(res.rowcount)


async def _unapplied(event_id: str) -> bytes | None:
    async with get_session() as s:
        return await s.scalar(select(FanvueWebhookEvent.raw).where(
            FanvueWebhookEvent.event_id == event_id, FanvueWebhookEvent.applied_at.is_(None)))


async def _mark_applied(event_id: str) -> None:
    async with get_session() as s:
        await s.execute(update(FanvueWebhookEvent).where(
            FanvueWebhookEvent.event_id == event_id, FanvueWebhookEvent.applied_at.is_(None),
        ).values(applied_at=datetime.utcnow()))


async def forget(account_id: str) -> int:
    async with get_session() as s:
        res = await s.execute(delete(FanvueWebhookEvent).where(FanvueWebhookEvent.account_id == account_id))
        return int(res.rowcount or 0)


def _settled(task: asyncio.Task, d: fw.Delivery) -> None:
    _inflight.discard(d.event_id)
    if not task.cancelled() and (e := task.exception()) is not None:
        log.error("fanvue_webhook_apply_failed account=%s type=%s event=%s", d.creator, d.type, d.event_id,
                  exc_info=e)


async def apply(d: fw.Delivery, *, retry: bool = False) -> None:
    task = asyncio.ensure_future(_apply(d, retry))
    _inflight.add(d.event_id)
    task.add_done_callback(lambda t: _settled(t, d))
    await asyncio.shield(task)


async def _apply(d: fw.Delivery, retry: bool) -> None:
    if d.type in fw.MESSAGE_TYPES and (placed := await _place(d)) is not None:
        m, fan, alias = placed
        aid = d.creator
        if await asyncio.to_thread(fanvue_ids.tombstoned, aid, [alias]):
            await _history(aid, fan, alias, m)
            await unsend_gone(aid, {alias: fan})
        else:
            meta = accounts.get_account(aid) or {}
            user = {"id": fan, "name": m.name, "username": m.username, "avatar": m.avatar}
            frame = {"__account_id": aid, "__account_name": meta.get("nickname") or aid,
                     "__account_color": meta.get("color"),
                     **frame_of(aid, fan, user, fw.rest_row(aid, fan, alias, m))}
            await _publish(aid, fan, alias, frame, fanvue_ids.iso_ms(m.created_at), retry=retry)
    elif d.type not in fw.MESSAGE_TYPES:
        await _effect(d)
    await _mark_applied(d.event_id)


async def _publish(aid: str, fan: int, alias: int, frame: dict, at: int, *, retry: bool) -> None:
    claimed = False
    poller = fanvue_backend.poller(aid)

    def claim() -> bool:
        nonlocal claimed
        claimed = poller is None or poller.claim(alias, fan, at)
        return claimed

    try:
        await events.handle_strict(frame, claim, retry=retry)
    except Exception:
        if claimed and poller is not None:
            poller.release_claim(alias)
        raise
    # A delete can land while this row is queued: it tombstones first, so a check after the commit always sees it.
    await unsend_gone(aid, {alias: fan})


async def _effect(d: fw.Delivery) -> None:
    aid = d.creator
    if (gone := fw.deleted(d)) is not None:
        await _deleted(aid, *gone)
    elif (badge := fw.read_state(d)) is not None:
        await _read_state(aid, *badge)
    elif d.type == fw.MASS_SENT:
        if (p := fanvue_backend.poller(aid)) is not None:
            p.nudge_sweep()
    elif d.type in fw.WAKE_TYPES:
        wake_revenue(aid, fw.wake_ids(d))


async def _deleted(aid: str, uuid: str, fan_uuid: str, at_iso: str | None) -> None:
    # A delete can beat its create; Fanvue sends it without created_at, so the alias takes the delete's time.
    alias = (await asyncio.to_thread(fanvue_ids.lookup, aid, "message", uuid) if at_iso is None else
             await asyncio.to_thread(fanvue_ids.to_alias, aid, "message", uuid, sent_at_ms=fanvue_ids.iso_ms(at_iso)))
    if alias is None:
        log.info("fanvue_webhook_dropped reason=delete_without_time account=%s", aid)
        return
    fan = await asyncio.to_thread(fanvue_ids.to_alias, aid, "fan", fan_uuid)
    await asyncio.to_thread(fanvue_ids.tombstone, aid, "message", uuid)
    await unsend_gone(aid, {alias: fan})


async def unsend_gone(aid: str, fans: dict[int, int]) -> None:
    from messages_unsent import mark_unsent  # noqa: PLC0415
    for alias in await asyncio.to_thread(fanvue_ids.tombstoned, aid, fans):
        if await mark_unsent(aid, alias, fan_id=fans[alias], reason=UNSENT_REASON, keep_earlier=True):
            await events.handle_event({"__account_id": aid, "chat_message_deleted": {"id": alias, "fan_id": fans[alias]}})


_badge_at: dict[tuple[str, int], int] = {}


async def _read_state(aid: str, fan_uuid: str, unread: int, at_iso: str) -> None:
    fan = await asyncio.to_thread(fanvue_ids.lookup, aid, "fan", fan_uuid)
    at = fanvue_ids.iso_ms(at_iso)
    key = (aid, fan)
    if fan is None or (prev := _badge_at.get(key, -1)) >= at:
        return
    _badge_at[key] = at
    if len(_badge_at) > BADGE_KEPT:
        del _badge_at[next(iter(_badge_at))]
    landed = False
    try:
        landed = await read_flip.follow_pushed(aid, fan, unread, at)
    finally:
        if not landed and _badge_at.get(key) == at:
            _badge_at[key] = prev


_waking: dict[str, asyncio.Task] = {}
_rewake: set[str] = set()
_woke_at: dict[str, float] = {}


def wake_revenue(aid: str, ids: tuple[str, ...]) -> None:
    log.info("fanvue_revenue_woken account=%s ids=%s", aid, ",".join(ids))
    if ids:
        fanvue_revenue.note_order_ids(aid, ids)
    if (t := _waking.get(aid)) is not None and not t.done():
        _rewake.add(aid)
        return
    _waking[aid] = asyncio.create_task(_wake(aid))


async def _wake(aid: str) -> None:
    import purchase_poll  # noqa: PLC0415
    try:
        while True:
            if (wait := _woke_at.get(aid, float("-inf")) + WAKE_SPACING_S - fanvue_backend.clock()) > 0:
                await fanvue_backend.poll_sleep(wait)
            _rewake.discard(aid)
            _woke_at[aid] = fanvue_backend.clock()
            await purchase_poll.poll_now(aid)
            if aid not in _rewake:
                return
    finally:
        _waking.pop(aid, None)


def _aliases(aid: str, m: fw.Msg) -> tuple[int, int]:
    return (fanvue_ids.to_alias(aid, "fan", m.fan),
            fanvue_ids.to_alias(aid, "message", m.uuid, sent_at_ms=fanvue_ids.iso_ms(m.created_at)))


async def _place(d: fw.Delivery) -> tuple[fw.Msg, int, int] | None:
    m = fw.message(d)
    if m is None:
        log.info("fanvue_webhook_dropped reason=malformed_message type=%s", d.type)
        return None
    if m.has_media:
        return None
    return m, *await asyncio.to_thread(_aliases, d.creator, m)


async def _history(aid: str, fan: int, alias: int, m: fw.Msg) -> None:
    await fanvue_backend.save_history(aid, fan, [fw.rest_row(aid, fan, alias, m)])
    if alias not in await fanvue_backend.committed(aid, [alias]):
        raise RuntimeError("history write lost")


async def _replay(d: fw.Delivery) -> None:
    if d.type in fw.MESSAGE_TYPES and (placed := await _place(d)) is not None:
        m, fan, alias = placed
        await _history(d.creator, fan, alias, m)
        await unsend_gone(d.creator, {alias: fan})
    elif d.type not in fw.MESSAGE_TYPES:
        await _effect(d)
    await _mark_applied(d.event_id)


async def replay_unapplied(before: datetime) -> int:
    async with get_session() as s:
        rows = (await s.scalars(select(FanvueWebhookEvent.event_id).where(
            FanvueWebhookEvent.applied_at.is_(None), FanvueWebhookEvent.received_at < before,
        ).order_by(FanvueWebhookEvent.received_at, FanvueWebhookEvent.event_id))).all()
    done = 0
    for event_id in rows:
        async with _deliveries.setdefault(event_id, asyncio.Lock()):
            if event_id in _inflight or (raw := await _unapplied(event_id)) is None:
                continue
            d = fw.envelope(raw)
            try:
                if isinstance(d, str) or not _linked(d.creator):
                    log.info("fanvue_webhook_dropped reason=%s event=%s", d if isinstance(d, str) else "unlinked", event_id)
                    await _mark_applied(event_id)
                    continue
                await _replay(d)
                done += 1
            except Exception:
                log.exception("fanvue_webhook_replay_failed event=%s", event_id)
    if rows:
        log.info("fanvue_webhook_replayed applied=%d of=%d", done, len(rows))
    return done


_retries: dict[str, dict[str, tuple[int, float]]] = {}


async def retry_unapplied(aid: str) -> int:
    now = fanvue_backend.clock()
    mine = _retries.setdefault(aid, {})
    waiting = _inflight | {e for e, (_tries, due) in mine.items() if due > now}
    async with get_session() as s:
        rows = (await s.scalars(select(FanvueWebhookEvent.event_id).where(
            FanvueWebhookEvent.account_id == aid, FanvueWebhookEvent.applied_at.is_(None),
            FanvueWebhookEvent.received_at <= datetime.utcnow() - timedelta(seconds=RETRY_GRACE_S),
            FanvueWebhookEvent.event_id.not_in(waiting),
        ).order_by(FanvueWebhookEvent.received_at, FanvueWebhookEvent.event_id).limit(RETRY_BATCH))).all()
    done = 0
    for event_id in rows:
        tries, _due = mine.get(event_id, (0, float("-inf")))
        if (lock := _deliveries.setdefault(event_id, asyncio.Lock())).locked():
            continue
        try:
            async with lock:
                if event_id in _inflight:
                    continue
                if (raw := await _unapplied(event_id)) is None:
                    mine.pop(event_id, None)
                    continue
                d = fw.envelope(raw)
                if isinstance(d, str) or not _linked(d.creator):
                    await _mark_applied(event_id)
                else:
                    await apply(d, retry=True)
                    done += 1
                mine.pop(event_id, None)
        except Exception:
            tries += 1
            mine[event_id] = (tries, fanvue_backend.clock() + (
                _FANVUE_WEBHOOK_RETAIN_S if tries >= RETRY_CAP else RETRY_BASE_S * 2 ** (tries - 1)))
            log.log(logging.ERROR if tries >= RETRY_CAP else logging.WARNING,
                    "fanvue_webhook_retry_failed account=%s event=%s attempt=%d of %d", aid, event_id, tries,
                    RETRY_CAP, exc_info=True)
    return done
