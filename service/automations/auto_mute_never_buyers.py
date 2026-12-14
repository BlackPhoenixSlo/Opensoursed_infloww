from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, select, update

import account_health
import accounts as account_registry
import platforms
import read_flip
import relay_hooks
import settings_schema
from automation_registry import kind_family, register
from db.engine import get_session
from db.models import AutoMute, Fan, Message, ScheduledJob, ScrapeHistory, Transaction, UserAccount
from manual_ppv import automation_emp, bought_clause, levels_enabled, never_bought_stmt

log = logging.getLogger("of-relay.automation.auto_mute_never_buyers")

KIND = "auto_mute_never_buyers"
_SEND_PURPOSE = "not_fan_dm"
_MAX_WRITES_PER_RUN = 20
_MAX_FAILURES = 3
_MAX_ATTEMPTS = 3
DEFAULT_MIN_PPVS = 50
SWEEP_EVERY_S = 6 * 3600
TICK_S = 600
FIRST_AFTER_S = 300
_CHUNK = 500

_tasks: set[asyncio.Task] = set()
_self_fired: set[tuple[str, int]] = set()


async def _settings(s, aid: str) -> tuple[bool, int]:
    owners = (await s.execute(select(UserAccount.user_id).where(UserAccount.account_id == aid))).scalars().all()
    on, floor = True, None
    for uid in owners:
        blob = await settings_schema.applied_blob(s, uid, "messaging")
        on = on and bool(blob.get("auto_mute_never_buyers", True))
        floor = max(floor or 0, int(blob.get("auto_mute_min_ppvs", DEFAULT_MIN_PPVS)))
    return on, floor or DEFAULT_MIN_PPVS


async def _facts(s, aid: str, ids: list[int]):
    fans: dict[int, Fan] = {}
    paid: set[int] = set()
    bought: set[int] = set()
    positive = and_(Transaction.amount_cents > 0, Transaction.status != "failed")
    for i in range(0, len(ids), _CHUNK):
        part = ids[i:i + _CHUNK]
        for row in (await s.execute(select(Fan).where(Fan.account_id == aid, Fan.fan_id.in_(part)))).scalars():
            fans[int(row.fan_id)] = row
        for fid, has_paid in (await s.execute(
                select(Transaction.fan_id, func.max(case((positive, 1), else_=0)))
                .where(Transaction.account_id == aid, Transaction.fan_id.in_(part))
                .group_by(Transaction.fan_id))).all():
            if has_paid:
                paid.add(int(fid))
        bought.update(int(f) for f in (await s.execute(
            select(Message.fan_id).where(Message.account_id == aid, Message.fan_id.in_(part), bought_clause())
            .distinct())).scalars())
    return fans, paid, bought


def _is_buyer(fan: Fan | None, fid: int, paid: set[int], bought: set[int]) -> bool:
    if fid in paid or fid in bought:
        return True
    return fan is not None and (fan.lifetime_spend_cents or 0) > 0


def _never_buyer(fan: Fan | None, fid: int, paid: set[int], bought: set[int]) -> bool:
    return False


def _retryable(row: AutoMute | None) -> bool:
    return row is None or (row.state == "failed" and int(row.attempts or 0) < _MAX_ATTEMPTS)


class _Stale(Exception):
    pass


async def _claim_mute(aid: str, fid: int, sent: int) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        row = await s.get(AutoMute, (aid, fid))
        fans, paid, bought = await _facts(s, aid, [fid])
        if not _retryable(row) or not _never_buyer(fans.get(fid), fid, paid, bought):
            raise _Stale
        if row is None:
            s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=sent, bought=0, state="pending",
                           strikes=0, attempts=1, changed_at=now))
        else:
            row.state, row.sent, row.muted_at, row.changed_at = "pending", sent, now, now
            row.attempts = int(row.attempts or 0) + 1


async def _check_unmute(aid: str, fid: int) -> None:
    async with get_session() as s:
        row = await s.get(AutoMute, (aid, fid))
        if row is None or row.state != "muted" or row.strikes:
            raise _Stale


async def _write(aid: str, client, fan: int, mute: bool, before) -> bool:
    import automation_executor as ax
    method = client.mute_chat if mute else client.unmute_chat

    async def call():
        return await read_flip.write(aid, fan, lambda: method(fan))

    r, _at = await ax.of_write_paced(aid, call, send_purpose=_SEND_PURPOSE, before_write=before)
    return read_flip.landed(r)


def _after_write(aid: str, fan: int, muted: bool) -> None:
    key = (aid, int(fan))
    _self_fired.add(key)
    try:
        relay_hooks.fire_mute(fan, muted, account_id=aid)
    finally:
        _self_fired.discard(key)
    read_flip.bust_chat_list_and_badges(aid, fan)


async def _landed(aid: str, fid: int, mute: bool) -> bool:
    now = datetime.utcnow()
    async with get_session() as s:
        if mute:
            hit = (await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "pending")
                .values(state="muted", attempts=0, changed_at=now))).rowcount
        else:
            hit = (await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "muted")
                .values(state="unmuted_bought", changed_at=now))).rowcount
        if hit:
            await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=mute))
    return bool(hit)


async def _refused(aid: str, fid: int, mute: bool) -> None:
    async with get_session() as s:
        if mute:
            await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "pending")
                .values(state="failed", changed_at=datetime.utcnow()))
        else:
            await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "muted")
                .values(attempts=AutoMute.attempts + 1))


async def _reconcile(aid: str, rows: dict[int, AutoMute]) -> None:
    pending = [fid for fid, r in rows.items() if r.state == "pending"]
    if not pending:
        return
    now = datetime.utcnow()
    async with get_session() as s:
        seen = set((await s.execute(select(Fan.fan_id).where(
            Fan.account_id == aid, Fan.fan_id.in_(pending), Fan.is_muted.is_(True)))).scalars())
        scraped = await _scraped_at(s, aid, pending)
        for fid in pending:
            if fid not in seen and not (scraped.get(fid) and scraped[fid] > rows[fid].changed_at):
                continue
            state = "muted" if fid in seen else "failed"
            await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "pending")
                .values(state=state, changed_at=now, **({"attempts": 0} if state == "muted" else {})))
            rows[fid].state = state


async def _scraped_at(s, aid: str, ids: list[int]) -> dict[int, datetime]:
    if not ids:
        return {}
    return {int(f): at for f, at in (await s.execute(select(ScrapeHistory.fan_id, ScrapeHistory.last_scrape_at)
                                                     .where(ScrapeHistory.account_id == aid,
                                                            ScrapeHistory.fan_id.in_(ids)))).all()}


@register(KIND)
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    aid = str(account_id)
    stats = {"status": "ok", "candidates": 0, "muted": 0, "unmuted": 0, "by_hand": 0, "strikes": 0,
             "writes": 0, "failed": 0, "stale": 0}
    try:
        return await _sweep(aid, stats)
    finally:
        log.info("auto_mute_run account=%s muted=%d unmuted=%d by_hand=%d failed=%d",
                 aid, stats["muted"], stats["unmuted"], stats["by_hand"], stats["failed"])


async def _sweep(aid: str, stats: dict) -> dict:
    async with get_session() as s:
        on, min_sent = await _settings(s, aid)
    if not on:
        return {"status": "skipped", "reason": "auto_mute_off"}
    emp = await automation_emp()
    async with get_session() as s:
        rows = {int(r.fan_id): r for r in (await s.execute(
            select(AutoMute).where(AutoMute.account_id == aid))).scalars()}
    await _reconcile(aid, rows)
    async with get_session() as s:
        dialect = s.get_bind().dialect.name
        cands = {int(r.fan_id): int(r.sent) for r in (await s.execute(
            never_bought_stmt(aid, dialect, emp, min_sent))).all() if _retryable(rows.get(int(r.fan_id)))}
        muted_rows = [r for r in rows.values() if r.state == "muted"]
        fans, paid, bought = await _facts(s, aid, sorted(set(cands) | {int(r.fan_id) for r in muted_rows}))
        scraped = await _scraped_at(s, aid, [int(r.fan_id) for r in muted_rows if r.strikes])
    stats["candidates"] = len(cands)

    work: list[tuple[int, int, bool]] = []
    for r in muted_rows:
        fid = int(r.fan_id)
        fan = fans.get(fid)
        if fan is None:
            continue
        if not fan.is_muted:
            await _strike(aid, fid, int(r.strikes or 0), stats)
        elif r.strikes:
            at = scraped.get(fid)
            if at is not None and at > r.changed_at:
                async with get_session() as s:
                    await s.execute(update(AutoMute).where(
                        AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "muted")
                        .values(strikes=0))
        elif _is_buyer(fan, fid, paid, bought):
            work.append((int(r.attempts or 0), fid, False))
    work += [(int(getattr(rows.get(fid), "attempts", 0) or 0), fid, True)
             for fid in sorted(cands) if _never_buyer(fans.get(fid), fid, paid, bought)]
    work.sort(key=lambda w: (w[2], w[0], w[1]))
    if not work:
        return stats
    import automation_executor as ax
    client = await asyncio.to_thread(ax._make_client, aid)
    for _attempts, fid, mute in work[:_MAX_WRITES_PER_RUN]:
        if stats["failed"] >= _MAX_FAILURES:
            break
        before = (lambda f=fid: _claim_mute(aid, f, cands[f])) if mute else (lambda f=fid: _check_unmute(aid, f))
        stats["writes"] += 1
        try:
            ok = await _write(aid, client, fid, mute, before)
        except _Stale:
            stats["writes"] -= 1
            stats["stale"] += 1
            continue
        except Exception as e:  # noqa: BLE001 — one fan's failure never stops the rest
            log.warning("auto_mute account=%s fan=%s mute=%s failed: %s", aid, fid, mute, e)
            stats["failed"] += 1
            ok = None
        try:
            if ok is None:
                if not mute:
                    await _refused(aid, fid, mute)
                continue
            if not ok:
                stats["failed"] += 1
                await _refused(aid, fid, mute)
                continue
            if not await _landed(aid, fid, mute):
                continue
        except Exception:  # noqa: BLE001 — a pending row is settled by the next sweep
            log.warning("auto_mute account=%s fan=%s record failed", aid, fid, exc_info=True)
            continue
        _after_write(aid, fid, mute)
        stats["muted" if mute else "unmuted"] += 1
        log.info("auto_mute account=%s fan=%s %s", aid, fid,
                 f"muted sent={cands[fid]} bought=0 spend=0" if mute else "unmuted: bought")
    if len(work) > _MAX_WRITES_PER_RUN:
        stats["pending"] = len(work) - _MAX_WRITES_PER_RUN
    return stats


async def _strike(aid: str, fid: int, strikes: int, stats: dict) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        if strikes >= 1:
            await s.execute(update(AutoMute).where(AutoMute.account_id == aid, AutoMute.fan_id == fid)
                            .values(state="unmuted_by_hand", strikes=strikes + 1, changed_at=now))
            stats["by_hand"] += 1
            return
        # A scrape snapshot taken before our mute landed can read False once; restore and wait for a scrape-stamped read.
        await s.execute(update(AutoMute).where(AutoMute.account_id == aid, AutoMute.fan_id == fid)
                        .values(strikes=1, changed_at=now))
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=True))
        stats["strikes"] += 1


async def _on_mute_db(aid: str, fid: int, muted: bool) -> None:
    try:
        async with get_session() as s:
            now = datetime.utcnow()
            await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid,
                AutoMute.state.in_(("pending", "muted", "failed")))
                .values(state="chatter" if muted else "unmuted_by_hand", changed_at=now))
            if not muted and await s.get(AutoMute, (aid, fid)) is None:
                s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=0, bought=0,
                               state="unmuted_by_hand", changed_at=now))
            if muted:
                await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=True))
    except Exception:  # noqa: BLE001
        log.warning("auto_mute hand mark failed account=%s fan=%s", aid, fid, exc_info=True)


def on_mute(aid: str, chat_id: int, muted: bool) -> None:
    if not aid or (str(aid), int(chat_id)) in _self_fired:
        return
    try:
        task = asyncio.get_running_loop().create_task(_on_mute_db(str(aid), int(chat_id), bool(muted)))
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _live_ids() -> list[str]:
    off = await account_health.deactivated_ids()
    dead = await account_health.dead_session_map()
    return [m["id"] for m in account_registry.list_accounts()
            if m.get("has_session") and m["id"] not in off and m["id"] not in dead
            and platforms.kind_refusal(m["id"], KIND) is None]


async def tick() -> dict:
    if not levels_enabled():
        return {"live": 0, "enqueued": 0}
    live = await _live_ids()
    if not live:
        return {"live": 0, "enqueued": 0}
    cutoff = datetime.utcnow() - timedelta(seconds=SWEEP_EVERY_S)
    async with get_session() as s:
        busy = set((await s.execute(
            select(ScheduledJob.account_id)
            .where(ScheduledJob.kind.in_(kind_family(KIND)), ScheduledJob.account_id.in_(live),
                   ScheduledJob.status.in_(("pending", "running")) | (ScheduledJob.run_at >= cutoff))
            .group_by(ScheduledJob.account_id))).scalars().all())
    due = [a for a in live if a not in busy]
    if due:
        from automation_executor import enqueue_job, wake_supervisor
        async with get_session() as s:
            for aid in due:
                await enqueue_job(aid, KIND, payload={}, session=s)
        wake_supervisor()
        log.info("auto_mute_cadence live=%d enqueued=%d", len(live), len(due))
    return {"live": len(live), "enqueued": len(due)}
