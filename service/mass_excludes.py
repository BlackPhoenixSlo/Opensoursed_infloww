from __future__ import annotations

import json
from typing import Iterable

from sqlalchemy import and_, or_, select, text

from db.engine import get_session
from db.models import Chat, Fan, MassBroadcastCache, MassRun, Message, VaultSend, queue_id_text


def vault_media_ids(media_files: Iterable[object] | None) -> list[int]:
    out: list[int] = []
    seen: set[int] = set()
    for item in media_files or ():
        if isinstance(item, dict):
            val = item.get("id")
            if isinstance(val, int) and not isinstance(val, bool) and val > 0 and val not in seen:
                seen.add(val)
                out.append(val)
        elif isinstance(item, int) and not isinstance(item, bool):
            if item > 0 and item not in seen:
                seen.add(item)
                out.append(item)
    return out


def _parse_media_ids_json(raw: str | None) -> set[int]:
    if not raw or raw == "[]":
        return set()
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    return set(vault_media_ids(parsed))


def _fan_scope_chunks(fan_ids: Iterable[int] | None) -> tuple[list[int] | None, list[list[int] | None]]:
    if fan_ids is None:
        return None, [None]
    fids = sorted({int(x) for x in fan_ids if x is not None and not isinstance(x, bool)})
    return fids, [fids[i:i + 400] for i in range(0, len(fids), 400)]


async def viewed_media_fan_ids(
    account_id: str,
    media_ids: Iterable[object],
    *,
    fan_ids: Iterable[int] | None = None,
) -> set[int]:
    mids = vault_media_ids(media_ids)
    if not mids:
        return set()
    fids, fan_chunks = _fan_scope_chunks(fan_ids)
    if not fan_chunks:
        return set()
    aid = str(account_id)
    target = set(mids)
    import ownership
    out = await ownership.owners_of_media(aid, mids, fan_ids=fids)
    async with get_session() as s:
        for fchunk in fan_chunks:
            for j in range(0, len(mids), 400):
                q = select(VaultSend.fan_id).where(
                    VaultSend.account_id == aid,
                    VaultSend.media_id.in_(mids[j:j + 400]),
                    VaultSend.price_cents == 0,
                )
                if fchunk is not None:
                    q = q.where(VaultSend.fan_id.in_(fchunk))
                out.update(int(x) for x in (await s.execute(q)).scalars().all() if x is not None)

            for j in range(0, len(mids), 50):
                mchunk = mids[j:j + 50]
                mq = select(Message.fan_id, Message.media_ids).where(
                    Message.account_id == aid,
                    Message.direction == "out",
                    Message.media_ids != "[]",
                    or_(
                        and_(Message.is_unsent.is_(False), Message.price_cents == 0),
                        Message.purchased_at.is_not(None),
                    ),
                    or_(*(Message.media_ids.like(f"%{m}%") for m in mchunk)),
                )
                if fchunk is not None:
                    mq = mq.where(Message.fan_id.in_(fchunk))
                for fid, raw in (await s.execute(mq)).all():
                    if fid is not None and (_parse_media_ids_json(raw) & target):
                        out.add(int(fid))

        seen_mb: set[tuple[int, int | None]] = set()
        preview_runs: set[int] = set()
        preview_queues: set[int] = set()
        free_runs: set[int] = set()
        free_queues: set[int] = set()
        paid_runs: set[int] = set()
        paid_queues: set[int] = set()
        for j in range(0, len(mids), 50):
            mchunk = mids[j:j + 50]
            mb_rows = (await s.execute(
                select(
                    MassBroadcastCache.queue_id,
                    MassRun.id,
                    MassBroadcastCache.is_free,
                    MassBroadcastCache.is_canceled,
                    MassBroadcastCache.media_json,
                    MassBroadcastCache.previews_json,
                )
                .outerjoin(
                    MassRun,
                    (MassRun.account_id == MassBroadcastCache.account_id)
                    & (MassRun.queue_id == MassBroadcastCache.queue_id),
                )
                .where(
                    MassBroadcastCache.account_id == aid,
                    or_(
                        *(MassBroadcastCache.media_json.like(f"%{m}%") for m in mchunk),
                        *(MassBroadcastCache.previews_json.like(f"%{m}%") for m in mchunk),
                    ),
                )
            )).all()
            for qid, rid, is_free, is_canceled, media_blob, prev_blob in mb_rows:
                key = (int(qid), int(rid) if rid is not None else None)
                if key in seen_mb:
                    continue
                seen_mb.add(key)
                hit_prev = bool(_parse_media_ids_json(prev_blob) & target)
                hit_media = bool(_parse_media_ids_json(media_blob) & target)
                if not hit_prev and not hit_media:
                    continue
                if not is_canceled and hit_prev:
                    rset, qset = preview_runs, preview_queues
                elif not is_canceled and is_free and hit_media:
                    rset, qset = free_runs, free_queues
                else:
                    rset, qset = paid_runs, paid_queues
                qset.add(int(qid))
                if rid is not None:
                    rset.add(int(rid))

        is_sqlite = s.get_bind().dialect.name == "sqlite"
        queue_pred = (
            text("messages.raw_json GLOB '*queueId*'")
            if is_sqlite
            else Message.raw_json.like("%queueId%")
        )
        paid_pred = or_(Message.is_paid.is_(True), Message.purchased_at.is_not(None))
        run_buckets = (
            (sorted(preview_runs), or_(Message.is_unsent.is_(False), paid_pred)),
            (
                sorted(free_runs),
                or_(and_(Message.is_unsent.is_(False), Message.price_cents == 0), paid_pred),
            ),
            (sorted(paid_runs), paid_pred),
        )
        for runs, access_pred in run_buckets:
            if not runs:
                continue
            for fchunk in fan_chunks:
                for j in range(0, len(runs), 400):
                    rq = select(Message.fan_id).where(
                        Message.account_id == aid,
                        Message.direction == "out",
                        Message.funnel_step.is_(None),
                        Message.mass_run_id.is_not(None),
                        Message.mass_run_id.in_(runs[j:j + 400]),
                        access_pred,
                    )
                    if fchunk is not None:
                        rq = rq.where(Message.fan_id.in_(fchunk))
                    out.update(int(x) for x in (await s.execute(rq)).scalars().all() if x is not None)

        all_queues = sorted(preview_queues | free_queues | paid_queues)
        queue_buckets = (
            (all_queues, (paid_pred,)),
            (sorted(preview_queues), (Message.purchased_at.is_(None), Message.is_unsent.is_(False))),
            (
                sorted(free_queues),
                (Message.purchased_at.is_(None), Message.is_unsent.is_(False), Message.price_cents == 0),
            ),
        )
        for queues, extra_preds in queue_buckets:
            if not queues:
                continue
            for fchunk in fan_chunks:
                for j in range(0, len(queues), 400):
                    qq = select(Message.fan_id).where(
                        Message.account_id == aid,
                        Message.direction == "out",
                        Message.funnel_step.is_(None),
                        Message.mass_run_id.is_(None),
                        queue_pred,
                        *extra_preds,
                        queue_id_text(Message.raw_json).in_([str(q) for q in queues[j:j + 400]]),
                    )
                    if fchunk is not None:
                        qq = qq.where(Message.fan_id.in_(fchunk))
                    out.update(int(x) for x in (await s.execute(qq)).scalars().all() if x is not None)
    return out


async def unread_chat_db_fan_ids(
    account_id: str,
    *,
    fan_ids: Iterable[int] | None = None,
) -> set[int]:
    _, fan_chunks = _fan_scope_chunks(fan_ids)
    if not fan_chunks:
        return set()
    aid = str(account_id)
    out: set[int] = set()
    async with get_session() as s:
        for fchunk in fan_chunks:
            q = select(Chat.fan_id).where(
                Chat.account_id == aid,
                Chat.unread_count > 0,
            )
            if fchunk is not None:
                q = q.where(Chat.fan_id.in_(fchunk))
            out.update(int(x) for x in (await s.execute(q)).scalars().all() if x is not None)
    return out


async def creator_fan_ids(
    account_id: str,
    *,
    fan_ids: Iterable[int] | None = None,
) -> set[int]:
    _, fan_chunks = _fan_scope_chunks(fan_ids)
    if not fan_chunks:
        return set()
    aid = str(account_id)
    out: set[int] = set()
    async with get_session() as s:
        for fchunk in fan_chunks:
            q = select(Fan.fan_id).where(
                Fan.account_id == aid,
                or_(Fan.is_performer.is_(True), Fan.source == text("'creator_we_follow'")),
            )
            if fchunk is not None:
                q = q.where(Fan.fan_id.in_(fchunk))
            out.update(int(x) for x in (await s.execute(q)).scalars().all() if x is not None)
    return out


async def mass_flag_excludes(
    account_id: str,
    *,
    scope_fan_ids: list[int] | None,
    viewed_media_ids: Iterable[object] | None,
    exclude_unread: bool,
    exclude_creators: bool,
    fresh_rows: Iterable[object],
) -> list[list[int]]:
    out: list[list[int]] = []
    if viewed_media_ids:
        out.append(sorted(await viewed_media_fan_ids(
            account_id, viewed_media_ids, fan_ids=scope_fan_ids,
        )))
    if exclude_unread:
        out.append(sorted(await unread_chat_db_fan_ids(account_id, fan_ids=scope_fan_ids)))
    if exclude_creators:
        creator_ids = await creator_fan_ids(account_id, fan_ids=scope_fan_ids)
        for u in fresh_rows:
            if isinstance(u, dict) and u.get("isPerformer") is True:
                uid = u.get("id")
                if uid is not None and not isinstance(uid, bool):
                    try:
                        fid = int(uid)
                    except (TypeError, ValueError):
                        continue
                    if str(fid) != str(account_id):
                        creator_ids.add(fid)
        out.append(sorted(creator_ids))
    return out
