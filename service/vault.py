from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import case, func, or_, select

from db.engine import get_session
from db.models import Message, VaultItem, VaultSend
from auth import assert_account_owned
from chatters import allowed_folder_ids_for_chatter
from of_coerce import json_list
from vault_mirror import in_of_folders

log = logging.getLogger("of-relay.vault")
router = APIRouter()

_MEDIA_STATS_PAGE = 200
_MEDIA_STATS_INFLIGHT: dict[Any, asyncio.Task[dict[str, dict[str, Any]]]] = {}


async def _query_media_stats(account_id: str) -> dict[str, dict[str, Any]]:
    fan = VaultSend.fan_id
    base = (
        select(
            VaultSend.media_id,
            func.count(func.distinct(fan)),
            func.count(func.distinct(case((VaultSend.price_cents > 0, fan)))),
            func.count(func.distinct(case((VaultSend.was_purchased.is_(True), fan)))),
            func.max(VaultSend.sent_at),
        )
        .outerjoin(
            Message,
            (Message.account_id == VaultSend.account_id)
            & (Message.fan_id == VaultSend.fan_id)
            & (Message.message_id == VaultSend.message_id)
            & Message.mass_run_id.is_not(None),
        )
        .where(
            VaultSend.account_id == account_id,
            Message.message_id.is_(None),
            or_(VaultSend.message_id.is_not(None), VaultSend.was_purchased.is_not(True)),
        )
    )
    by_media: dict[str, dict[str, Any]] = {}
    cursor: int | None = None
    while True:
        q = base if cursor is None else base.where(VaultSend.media_id > cursor)
        q = q.group_by(VaultSend.media_id).order_by(VaultSend.media_id.asc()).limit(_MEDIA_STATS_PAGE)
        async with get_session() as s:
            rows = (await s.execute(q)).all()
        if not rows:
            break
        for mid, sent, priced, unlocks, last in rows:
            by_media[str(mid)] = {
                "sent": int(sent),
                "priced": int(priced),
                "unlocks": int(unlocks),
                "unlock_rate": round(unlocks / priced, 4) if priced else None,
                "last_sent_at": last.isoformat() if last else None,
            }
        if len(rows) < _MEDIA_STATS_PAGE:
            break
        cursor = int(rows[-1][0])
        await asyncio.sleep(0)
    return by_media


async def _load_media_stats(account_id: str, tables: tuple[str, ...], key: tuple) -> dict[str, dict[str, Any]]:
    import read_cache

    st = read_cache.stamp(tables, account_id=account_id)
    flight_key = (read_cache.db_engine.engine.url, tables, key, account_id, st)
    task = _MEDIA_STATS_INFLIGHT.get(flight_key)
    if task is None:
        async def _run() -> dict[str, dict[str, Any]]:
            by_media = await _query_media_stats(account_id)
            read_cache.store(tables, key, {k: dict(v) for k, v in by_media.items()}, st, account_id=account_id)
            return by_media

        task = asyncio.create_task(_run())
        _MEDIA_STATS_INFLIGHT[flight_key] = task

        def _done(t: asyncio.Task[dict[str, dict[str, Any]]], k=flight_key) -> None:
            if _MEDIA_STATS_INFLIGHT.get(k) is t:
                _MEDIA_STATS_INFLIGHT.pop(k, None)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(_done)
    return {k: dict(v) for k, v in (await asyncio.shield(task)).items()}


def fresh_filter_enabled() -> bool:
    return os.environ.get("VAULT_FRESH_FILTER", "").strip().lower() in ("1", "true", "on", "yes")  ##ae_only


@router.get("/admin/vault/media-stats")
async def vault_media_stats(account_id: str = Query(...)) -> dict[str, Any]:
    """Per-media sales stats for the vault picker, account-wide (Infloww's
    Sent count / Unlock count / Unlock rate, plus "Recently used"), over 1:1
    chat sends only. One GROUP BY over `vault_sends` on `ix_vault_sends_media`.

    by_media: { "<media_id>": { sent, priced, unlocks, unlock_rate, last_sent_at } },
      sent    — distinct fans a 1:1 send reached,
      priced  — of those, fans it reached with a price,
      unlocks — fans who bought it (`was_purchased`),
      unlock_rate — unlocks / priced, None with no priced send.

    Left out, because they are not 1:1 sends and would read as ~100% unlocks:
    rows on a mass message (`messages.mass_run_id`: the ownership stamp after
    a mass PPV was bought, or a history backfill of one) and purchase stamps
    with no message (a wall-post purchase). The mass check is a PK lookup per
    row. A 1:1 row recorded without its message id that a purchase later
    flipped drops out too: an undercount, never an inflation."""
    assert_account_owned(account_id)
    # A restricted chatter gets media in its folders only; a media the mirror has no row for is out too.
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and not allowed:
        return {"by_media": {}}
    import read_cache
    tables = ("vault_sends", "messages.mass")
    key = ("vault_media_stats", account_id)
    hit, cached = read_cache.get(tables, key, account_id=account_id)
    if hit:
        by_media = {k: dict(v) for k, v in cached.items()}
    else:
        by_media = await _load_media_stats(account_id, tables, key)
    if allowed is not None:
        if not by_media:
            return {"by_media": {}}
        async with get_session() as s:
            vis = (await s.execute(
                select(VaultItem.media_id).where(
                    VaultItem.account_id == account_id,
                    in_of_folders(allowed),
                )
            )).scalars().all()
        vis_ids = {str(mid) for mid in vis}
        by_media = {k: v for k, v in by_media.items() if k in vis_ids}
    return {"by_media": by_media}


def _media_id(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


@router.get("/admin/vault/used-media")
async def vault_used_media(account_id: str = Query(...)) -> dict[str, list[int]]:
    """Account-wide media the mass picker's "Fresh only" switch hides: `bought` by any fan
    and `sent_free` to any fan, mass included (unsent messages left out). Wall posts come
    from the client's wall set."""
    if not fresh_filter_enabled():
        raise HTTPException(status_code=404)
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and not allowed:
        return {"bought": [], "sent_free": []}
    unsent = select(Message.message_id).where(
        Message.account_id == VaultSend.account_id,
        Message.fan_id == VaultSend.fan_id,
        Message.message_id == VaultSend.message_id,
        Message.is_unsent.is_(True),
    ).exists()
    bought: set[int] = set()
    free: set[int] = set()
    async with get_session() as s:
        sends = await s.execute(
            select(VaultSend.media_id, VaultSend.was_purchased.is_(True))
            .where(VaultSend.account_id == account_id, ~unsent,
                   or_(VaultSend.was_purchased.is_(True), VaultSend.price_cents == 0))
            .distinct())
        for mid, paid in sends.all():
            (bought if paid else free).add(int(mid))
        paid_msg = or_(Message.is_paid.is_(True), Message.purchased_at.is_not(None))
        msgs = await s.execute(
            select(Message.media_ids, paid_msg)
            .where(Message.account_id == account_id, Message.direction == "out",
                   Message.media_count > 0, Message.is_unsent.is_(False),
                   or_(Message.price_cents == 0, paid_msg))
            .distinct())
        for raw, paid in msgs.all():
            (bought if paid else free).update(i for i in json_list(raw, _media_id) if i is not None)
        if allowed is not None:
            visible = set(await s.scalars(select(VaultItem.media_id).where(
                VaultItem.account_id == account_id, in_of_folders(allowed))))
            bought &= visible
            free &= visible
    return {"bought": sorted(bought), "sent_free": sorted(free - bought)}
