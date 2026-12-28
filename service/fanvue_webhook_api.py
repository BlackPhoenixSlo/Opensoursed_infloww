from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from datetime import datetime, timedelta
from hashlib import sha256
from weakref import WeakValueDictionary

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from starlette.requests import ClientDisconnect

import accounts
import actor_token
import cell_mode
import events
import events_persist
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
FORWARD_TIMEOUT_S = 5.0
PLATFORM = platforms.FANVUE.key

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
    return bool(accounts.UUID_SHAPE.fullmatch(creator)) and accounts.get_platform(creator) == PLATFORM


def _in_cells() -> bool:
    return cell_mode.cells_on() or bool(os.environ.get("OI_LEGACY_CELL"))


def _owns(creator: str, *, intake: bool | None = None) -> bool:
    if os.environ.get("OI_LEGACY_CELL"):
        return intake is not True and cell_mode.live_legacy_owner(PLATFORM, creator)
    if cell_mode.cells_on():
        if intake is None and not _linked(creator):
            intake = False
        return cell_mode.role() == "data" and cell_mode.live_owner(PLATFORM, creator, intake=intake)
    return True


def _writable(creator: str, *, intake: bool | None = None) -> bool:
    return _owns(creator, intake=intake) and not cell_mode.writes_paused()


def _audience(cell: str, epoch: str, raw: bytes, *, intake: bool) -> str:
    purpose = "fanvue-webhook-intake" if intake else "fanvue-webhook"
    return f"{purpose}:{cell}:{epoch}:{sha256(raw).hexdigest()}"


def _unavailable(creator: str, reason: str) -> Response:
    log.warning("fanvue_webhook_unavailable account=%s reason=%s", creator, reason)
    return JSONResponse({"error": reason}, status_code=503, headers={"Retry-After": "30"})


async def _forward(creator: str, raw: bytes) -> Response:
    try:
        if cell_mode.writes_paused():
            return _unavailable(creator, "cell_held")
        placement = cell_mode.read_placement()
        cell, intake = cell_mode.placement_owner(placement, f"{PLATFORM}:{creator}")
        control = os.environ["OI_CELL_ID"]
        if placement["cells"][control]["role"] != "control":
            return _unavailable(creator, "placement_unavailable")
        if cell is None:
            return _ok()
        target = placement["cells"][cell]
        if target["role"] != "data" or target["state"] != "live" or (intake and target.get("legacy")):
            return _unavailable(creator, "owner_unavailable")
        relay, epoch = target.get("webhook_relay", target["relay"]), str(target["epoch"])
        base = relay if "://" in relay else f"http://{relay}"
        token = actor_token.mint_call(_audience(cell, epoch, raw, intake=intake))
        async with httpx.AsyncClient(timeout=FORWARD_TIMEOUT_S, trust_env=False) as client:
            response = await client.post(base.rstrip("/") + PATH, content=raw, headers={
                "Authorization": f"Bearer {token}", "X-Cell-Expect": f"{cell}.{epoch}",
                "X-Fanvue-Intake": "1" if intake else "0",
                "Content-Type": "application/json",
            })
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, httpx.HTTPError, httpx.InvalidURL):
        return _unavailable(creator, "owner_unavailable")
    if response.status_code != 200:
        return _unavailable(creator, "owner_refused")
    return _ok()


@router.post(PATH)
async def receive(request: Request) -> Response:
    try:
        raw = await capped_body(request, BODY_MAX)
    except ClientDisconnect:
        return Response(status_code=400)
    if raw is None:
        return Response(status_code=413)
    from_control = _in_cells() and not cell_mode.is_control()
    intake = False
    if from_control:
        intake = request.headers.get("x-fanvue-intake") == "1"
        audience = _audience(os.environ.get("OI_CELL_ID", ""), os.environ.get("OI_EPOCH", ""), raw, intake=intake)
        if not actor_token.call_ok(request.headers.get("authorization"), audience):
            return _refuse("bad_control_call")
    else:
        if fw.is_probe(raw):
            return _ok()
        secrets = _secrets()
        if not fw.verify(raw, request.headers.get("x-fanvue-signature"), secrets, time.time()):
            return _refuse("bad_signature" if secrets else "no_secret")
    d = fw.envelope(raw)
    if isinstance(d, str) or not accounts.UUID_SHAPE.fullmatch(d.creator):
        log.info("fanvue_webhook_dropped reason=%s", d if isinstance(d, str) else "invalid_creator")
        return _ok()
    if cell_mode.is_control():
        return await _forward(d.creator, raw)
    if not from_control and not _linked(d.creator):
        log.info("fanvue_webhook_dropped reason=foreign_creator type=%s", d.type)
        return _ok()
    with cell_mode.track_writes():
        return await _accept(d, raw, intake=intake)


async def _accept(d: fw.Delivery, raw: bytes, *, intake: bool) -> Response:
    creator = d.creator
    async with _deliveries.setdefault(d.event_id, asyncio.Lock()):
        if not _writable(creator, intake=intake):
            return Response(status_code=409)
        if _in_cells() and (response := _unlinked(d)) is not None:
            return response
        fresh = await _store(d, raw)
        if not fresh:
            event_id = d.event_id
            stored = await _unapplied(event_id, owner=creator) if _in_cells() else await _unapplied(event_id)
            if event_id in _inflight or stored is None:
                log.info("fanvue_webhook_duplicate type=%s", d.type)
                return _ok()
            d = fw.envelope(stored)
            if isinstance(d, str) or (d.creator, d.event_id) != (creator, event_id) or not _linked(d.creator):
                return _ok()
        with contextlib.suppress(Exception):
            await apply(d, retry=not fresh)
    return _ok() if _writable(creator, intake=intake) else Response(status_code=409)


def _unlinked(d: fw.Delivery) -> Response | None:
    try:
        meta = accounts.load_meta(d.creator, strict=True)
        if meta is not None and meta.get("platform") == PLATFORM:
            return None
        if meta is None and (not accounts.ACCOUNTS_DIR.is_dir() or accounts.is_account(d.creator)):
            return _unavailable(d.creator, "creator_registry_unavailable")
        if (accounts.account_dir(d.creator) / fanvue_backend.SESSION_FILENAME).is_file():
            return _unavailable(d.creator, "creator_registry_unavailable")
    except (OSError, ValueError):
        return _unavailable(d.creator, "creator_registry_unavailable")
    log.info("fanvue_webhook_dropped reason=foreign_creator type=%s", d.type)
    return _ok()


async def _store(d: fw.Delivery, raw: bytes) -> bool:
    async with get_session() as s:
        res = await s.execute(sqlite_insert(FanvueWebhookEvent).values(
            event_id=d.event_id, account_id=d.creator, type=d.type, raw=raw, received_at=datetime.utcnow(),
        ).on_conflict_do_nothing(index_elements=["event_id"]))
        return bool(res.rowcount)


async def _unapplied(event_id: str, *, owner: str | None = None) -> bytes | None:
    async with get_session() as s:
        if owner is not None:
            row = await s.get(FanvueWebhookEvent, event_id)
            if row is None:
                return None
            if row.account_id != owner:
                raise cell_mode.refusal(409, "not_owner")
            return row.raw if row.applied_at is None else None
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
    with cell_mode.track_writes():
        if _writable(d.creator):
            await _apply_owned(d, retry)


async def _apply_owned(d: fw.Delivery, retry: bool) -> None:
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
            if not _writable(aid):
                return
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
    if alias not in await events_persist.committed(aid, [alias]):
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
    if cell_mode.is_control():
        return 0
    async with get_session() as s:
        rows = (await s.execute(select(FanvueWebhookEvent.event_id, FanvueWebhookEvent.account_id).where(
            FanvueWebhookEvent.applied_at.is_(None), FanvueWebhookEvent.received_at < before,
        ).order_by(FanvueWebhookEvent.received_at, FanvueWebhookEvent.event_id))).all()
    done = 0
    for event_id, aid in rows:
        if not _owns(aid):
            continue
        async with _deliveries.setdefault(event_id, asyncio.Lock()):
            if event_id in _inflight or (raw := await _unapplied(event_id)) is None:
                continue
            with cell_mode.track_writes():
                if not _writable(aid):
                    continue
                try:
                    d = fw.envelope(raw)
                    if not _matches_row(d, aid, event_id):
                        continue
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


def _matches_row(d: fw.Delivery | str, aid: str, event_id: str) -> bool:
    if not _in_cells() or isinstance(d, str) or (d.creator, d.event_id) == (aid, event_id):
        return True
    log.warning("fanvue_webhook_row_mismatch account=%s event=%s", aid, event_id)
    return False


async def retry_unapplied(aid: str) -> int:
    if not _writable(aid):
        return 0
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
                with cell_mode.track_writes():
                    if not _writable(aid):
                        break
                    d = fw.envelope(raw)
                    if not _matches_row(d, aid, event_id):
                        continue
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
