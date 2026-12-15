from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, or_, select, update

import account_health
import accounts as account_registry
import cell_mode
from of_client import err_class
import platforms
import read_flip
import relay_hooks
import settings_schema
from automation_registry import kind_family, register
from db.engine import get_session
from db.models import Account, AutoMute, Fan, Message, ScheduledJob, ScrapeHistory, Transaction, UserAccount
from manual_ppv import automation_emp, bought_clause, levels_enabled, manual_ppv_stats, never_bought_stmt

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
_LIST_USERS_CHUNK = 20
_MAX_LIST_USERS_CALLS = 5
_MAX_CHAT_READS = 20
_LIVE_SPEND_TTL_S = 30.0
_SPEND_SUB_KEYS = ("subscribesSumm", "tipsSumm", "messagesSumm", "postsSumm", "streamsSumm")

_tasks: set[asyncio.Task] = set()
_hand_tasks: dict[tuple[str, int], set[asyncio.Task]] = {}
_self_fired: set[tuple[str, int]] = set()


def _cell_owns(aid: str) -> bool:
    owned = cell_mode.owned_set()
    return owned is None or str(aid) in owned


async def _drain_hand(aid: str, fid: int) -> None:
    pending = list(_hand_tasks.get((str(aid), int(fid))) or ())
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _summ_cents(raw) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return int(round(raw * 100))


def _entry_spend_verdict(entry) -> str:
    if not isinstance(entry, dict):
        return "unknown"
    sub = entry.get("subscribedOnData")
    if not isinstance(sub, dict):
        return "unknown"
    total = _summ_cents(sub.get("totalSumm"))
    if total is None:
        return "unknown"
    if total > 0:
        return "spender"
    if total < 0:
        return "unknown"
    for k in _SPEND_SUB_KEYS:
        if sub.get(k) is not None:
            v = _summ_cents(sub.get(k))
            if v is None or v < 0:
                return "unknown"
            if v > 0:
                return "spender"
    return "zero"


async def _live_zero_spend(client, fan_ids: list[int], stats: dict) -> tuple[set[int], set[int]] | None:
    try:
        resp = await asyncio.to_thread(client.list_users, fan_ids, view="x")
    except Exception as e:  # noqa: BLE001
        if account_health.is_session_dead_error(e):
            raise
        log.warning("auto_mute list_users failed count=%d err=%s", len(fan_ids), err_class(e))
        stats["failed"] += 1
        return None
    if not isinstance(resp, dict):
        return set(), set()
    zero: set[int] = set()
    spenders: set[int] = set()
    for fid in fan_ids:
        entry = resp.get(str(fid))
        if entry is None:
            entry = resp.get(fid)
        verdict = _entry_spend_verdict(entry)
        if verdict == "zero":
            zero.add(fid)
        elif verdict == "spender":
            spenders.add(fid)
    return zero, spenders


async def _mark_spenders(aid: str, spenders: set[int], cands: dict[int, int]) -> None:
    if not spenders:
        return
    now = datetime.utcnow()
    async with get_session() as s:
        for fid in sorted(spenders):
            row = await s.get(AutoMute, (aid, fid))
            if row is None:
                s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=cands.get(fid, 0), bought=0,
                               state="spender", strikes=0, attempts=0, changed_at=now))
            elif row.state == "failed":
                row.state = "spender"
                row.changed_at = now


async def _pick_zero_mutes(
    aid: str, client, mutes: list[tuple[int, int, bool, str]], cands: dict[int, int], need: int, stats: dict
) -> tuple[list[tuple[int, int, bool, str]], int, float]:
    window = _MAX_LIST_USERS_CALLS * _LIST_USERS_CHUNK
    ordered = mutes
    if len(mutes) > window:
        start = (int(datetime.utcnow().timestamp() // SWEEP_EVERY_S) * window) % len(mutes)
        ordered = mutes[start:] + mutes[:start]
    confirmed: list[tuple[int, int, bool, str]] = []
    spenders: set[int] = set()
    inspected = 0
    calls = 0
    checked_at = time.monotonic()
    for i in range(0, len(ordered), _LIST_USERS_CHUNK):
        if len(confirmed) >= need or calls >= _MAX_LIST_USERS_CALLS:
            break
        chunk = ordered[i:i + _LIST_USERS_CHUNK]
        calls += 1
        res = await _live_zero_spend(client, [fid for _, fid, _, _ in chunk], stats)
        if res is None:
            break
        zero, chunk_spenders = res
        inspected += len(chunk)
        spenders.update(chunk_spenders)
        confirmed.extend(item for item in chunk if item[1] in zero)
    await _mark_spenders(aid, spenders, cands)
    picked = confirmed[:need]
    remaining = (len(confirmed) - len(picked)) + (len(ordered) - inspected)
    return picked, remaining, checked_at


def _is_transient_rate_limit(exc: BaseException) -> bool:
    import of_write
    if of_write.is_rate_limited(exc):
        return True
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("upstream_status") == 429:
        return True
    return getattr(getattr(exc, "response", None), "status_code", None) == 429


async def _release_transient(aid: str, fid: int, mute: bool) -> None:
    if not mute:
        return
    async with get_session() as s:
        row = await s.get(AutoMute, (aid, fid))
        if row is None or row.state != "pending":
            return
        if int(row.attempts or 0) <= 1:
            await s.delete(row)
        else:
            row.state = "failed"
            row.attempts = int(row.attempts) - 1
            row.changed_at = datetime.utcnow()


async def _live_chat_muted(client, fid: int, stats: dict, read_budget: list[int] | None = None) -> bool | None:
    if read_budget is not None:
        if read_budget[0] <= 0 or stats["failed"] >= _MAX_FAILURES:
            return None
        read_budget[0] -= 1
    try:
        chat = await asyncio.to_thread(client.get_chat, fid)
    except Exception as e:  # noqa: BLE001
        if account_health.is_session_dead_error(e):
            raise
        stats["failed"] += 1
        log.warning("auto_mute get_chat failed err=%s", err_class(e))
        return None
    if isinstance(chat, dict) and isinstance(chat.get("isMutedNotifications"), bool):
        return chat["isMutedNotifications"]
    return None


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
            select(Message.fan_id).where(Message.account_id == aid, Message.fan_id.in_(part),
                                         or_(bought_clause(), Message.is_tip.is_(True)))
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


async def _claim_mute(
    aid: str, fid: int, emp: int | None, client, checked_at: float,
    cands: dict[int, int], stats: dict, claimed_sent: dict[int, int],
) -> None:
    await _drain_hand(aid, fid)
    if not _cell_owns(aid):
        raise _Stale
    if time.monotonic() - checked_at > _LIVE_SPEND_TTL_S:
        res = await _live_zero_spend(client, [fid], stats)
        if res is None:
            raise _Stale
        zero, spenders = res
        await _mark_spenders(aid, spenders, cands)
        if fid not in zero:
            raise _Stale
    live_muted = await _live_chat_muted(client, fid, stats, None)
    if live_muted is True:
        now = datetime.utcnow()
        async with get_session() as s:
            row = await s.get(AutoMute, (aid, fid))
            if row is None:
                s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=0, bought=0,
                               state="chatter", strikes=0, attempts=0, changed_at=now))
            elif row.state in ("pending", "failed"):
                row.state, row.changed_at = "chatter", now
            await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=True))
        raise _Stale
    if live_muted is not False:
        raise _Stale
    now = datetime.utcnow()
    async with get_session() as s:
        on, min_sent = await _settings(s, aid)
        if not on:
            raise _Stale
        row = await s.get(AutoMute, (aid, fid))
        fans, paid, bought = await _facts(s, aid, [fid])
        if not _retryable(row) or not _never_buyer(fans.get(fid), fid, paid, bought):
            raise _Stale
        st = (await manual_ppv_stats(s, aid, [fid], emp)).get(fid)
        if st is None or st.sent < min_sent or st.bought > 0:
            raise _Stale
        claimed_sent[fid] = st.sent
        if row is None:
            s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=st.sent, bought=0, state="pending",
                           strikes=0, attempts=1, changed_at=now))
        else:
            row.state, row.sent, row.muted_at, row.changed_at = "pending", st.sent, now, now
            row.attempts = int(row.attempts or 0) + 1


async def _check_unmute(aid: str, fid: int) -> None:
    await _drain_hand(aid, fid)
    if not _cell_owns(aid):
        raise _Stale
    async with get_session() as s:
        on, _min = await _settings(s, aid)
        if not on:
            raise _Stale
        row = await s.get(AutoMute, (aid, fid))
        if row is None or row.state != "muted" or row.strikes or int(row.attempts or 0) >= _MAX_ATTEMPTS:
            raise _Stale


async def _check_state(aid: str, fid: int, expected: str) -> None:
    await _drain_hand(aid, fid)
    if not _cell_owns(aid):
        raise _Stale
    async with get_session() as s:
        row = await s.get(AutoMute, (aid, fid))
        if row is None or row.state != expected:
            raise _Stale


async def _mark_repair(aid: str, fid: int, repair_state: str) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        await s.execute(update(AutoMute).where(
            AutoMute.account_id == aid, AutoMute.fan_id == fid,
            AutoMute.state.in_(("unmuted_by_hand", "chatter", "repair_unmute", "repair_mute")))
            .values(state=repair_state, changed_at=now))


async def _write(aid: str, client, fan: int, mute: bool, before) -> bool:
    import automation_executor as ax
    method = client.mute_chat if mute else client.unmute_chat

    async def call():
        return await read_flip.write(aid, fan, lambda: method(fan))

    r, _at = await ax.of_write_paced(aid, call, tries=1, send_purpose=_SEND_PURPOSE, before_write=before)
    return read_flip.landed(r)


async def _compensate(aid: str, client, fid: int, want_muted: bool, stats: dict) -> None:
    repair_state = "repair_mute" if want_muted else "repair_unmute"
    done_state = "chatter" if want_muted else "unmuted_by_hand"
    if stats["writes"] >= _MAX_WRITES_PER_RUN or stats["failed"] >= _MAX_FAILURES:
        await _mark_repair(aid, fid, repair_state)
        return
    stats["writes"] += 1
    try:
        ok = await _write(aid, client, fid, want_muted, lambda: _check_state(aid, fid, done_state))
    except _Stale:
        stats["writes"] -= 1
        return
    except Exception as e:  # noqa: BLE001
        log.warning("auto_mute account=%s compensate mute=%s failed err=%s", aid, want_muted, err_class(e))
        stats["failed"] += 1
        await _mark_repair(aid, fid, repair_state)
        if account_health.is_session_dead_error(e):
            raise
        return
    if not ok:
        stats["failed"] += 1
        await _mark_repair(aid, fid, repair_state)
        return
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=want_muted))
    _after_write(aid, fid, want_muted)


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
    now = datetime.utcnow()
    async with get_session() as s:
        if mute:
            await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "pending")
                .values(state="failed", changed_at=now))
        else:
            row = await s.get(AutoMute, (aid, fid))
            if row is not None and row.state == "muted":
                attempts = int(row.attempts or 0) + 1
                row.attempts = attempts
                if attempts >= _MAX_ATTEMPTS:
                    row.state = "unmute_failed"
                    row.changed_at = now


async def _reconcile(aid: str, rows: dict[int, AutoMute], get_client, stats: dict, read_budget: list[int]) -> None:
    pending = [fid for fid, r in rows.items() if r.state == "pending"]
    if not pending:
        return
    now = datetime.utcnow()
    async with get_session() as s:
        seen = set((await s.execute(select(Fan.fan_id).where(
            Fan.account_id == aid, Fan.fan_id.in_(pending), Fan.is_muted.is_(True)))).scalars())
        scraped = await _scraped_at(s, aid, pending)
    to_settle: list[tuple[int, str, bool]] = []
    for fid in pending:
        if fid in seen:
            to_settle.append((fid, "muted", False))
            continue
        if not (scraped.get(fid) and scraped[fid] > rows[fid].changed_at):
            continue
        live = await _live_chat_muted(await get_client(), fid, stats, read_budget)
        if live is None:
            continue
        to_settle.append((fid, "muted" if live else "failed", live))
    if not to_settle:
        return
    async with get_session() as s:
        for fid, state, set_fan_muted in to_settle:
            hit = (await s.execute(update(AutoMute).where(
                AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "pending")
                .values(state=state, changed_at=now, **({"attempts": 0} if state == "muted" else {})))).rowcount
            if hit:
                rows[fid].state = state
                if set_fan_muted:
                    await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=True))


async def _collect_repairs(
    aid: str, rows: dict[int, AutoMute], get_client, stats: dict, read_budget: list[int]
) -> list[tuple[int, int, bool, str]]:
    repairs: list[tuple[int, int, bool, str]] = []
    now = datetime.utcnow()
    for fid in sorted(rows):
        r = rows[fid]
        if r.state not in ("repair_unmute", "repair_mute"):
            continue
        want_muted = r.state == "repair_mute"
        done_state = "chatter" if want_muted else "unmuted_by_hand"
        live = await _live_chat_muted(await get_client(), fid, stats, read_budget)
        if live is None:
            continue
        if live is want_muted:
            async with get_session() as s:
                hit = (await s.execute(update(AutoMute).where(
                    AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == r.state)
                    .values(state=done_state, changed_at=now))).rowcount
                if hit:
                    await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=want_muted))
            r.state = done_state
            continue
        repairs.append((0, fid, want_muted, r.state))
    return repairs


async def _scraped_at(s, aid: str, ids: list[int]) -> dict[int, datetime]:
    if not ids:
        return {}
    return {int(f): at for f, at in (await s.execute(select(ScrapeHistory.fan_id, ScrapeHistory.last_scrape_at)
                                                     .where(ScrapeHistory.account_id == aid,
                                                            ScrapeHistory.fan_id.in_(ids)))).all()}


@register(KIND)
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    if not levels_enabled():
        return {"status": "skipped", "reason": "levels_off"}
    aid = str(account_id)
    stats = {"status": "ok", "candidates": 0, "muted": 0, "unmuted": 0, "by_hand": 0, "strikes": 0,
             "writes": 0, "failed": 0, "stale": 0}
    crashed = False
    try:
        return await _sweep(aid, stats)
    except Exception:
        crashed = True
        raise
    finally:
        failed = max(stats["failed"], 1) if crashed else stats["failed"]
        log.info("auto_mute_run account=%s muted=%d unmuted=%d by_hand=%d failed=%d writes=%d",
                 aid, stats["muted"], stats["unmuted"], stats["by_hand"], failed, stats["writes"])


async def _sweep(aid: str, stats: dict) -> dict:
    if not _cell_owns(aid):
        return {"status": "skipped", "reason": "not_owned"}
    async with get_session() as s:
        on, min_sent = await _settings(s, aid)
    if not on:
        return {"status": "skipped", "reason": "auto_mute_off"}
    client_box: list = []

    async def get_client():
        if not client_box:
            import automation_executor as ax
            client_box.append(await asyncio.to_thread(ax._make_client, aid))
        return client_box[0]

    read_budget = [_MAX_CHAT_READS]
    emp = await automation_emp()
    async with get_session() as s:
        rows = {int(r.fan_id): r for r in (await s.execute(
            select(AutoMute).where(AutoMute.account_id == aid))).scalars()}
    await _reconcile(aid, rows, get_client, stats, read_budget)
    repairs = await _collect_repairs(aid, rows, get_client, stats, read_budget)
    async with get_session() as s:
        dialect = s.get_bind().dialect.name
        cands = {int(r.fan_id): int(r.sent) for r in (await s.execute(
            never_bought_stmt(aid, dialect, emp, min_sent))).all() if _retryable(rows.get(int(r.fan_id)))}
        muted_rows = [r for r in rows.values() if r.state == "muted"]
        fans, paid, bought = await _facts(s, aid, sorted(set(cands) | {int(r.fan_id) for r in muted_rows}))
        scraped = await _scraped_at(s, aid, [int(r.fan_id) for r in muted_rows if r.strikes])
    stats["candidates"] = len(cands)

    unmutes: list[tuple[int, int, bool, str]] = []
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
                live = await _live_chat_muted(await get_client(), fid, stats, read_budget)
                if live is True:
                    async with get_session() as s:
                        await s.execute(update(AutoMute).where(
                            AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == "muted")
                            .values(strikes=0))
                elif live is False:
                    await _strike(aid, fid, int(r.strikes or 0), stats)
                    async with get_session() as s:
                        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=False))
        elif _is_buyer(fan, fid, paid, bought) and int(r.attempts or 0) < _MAX_ATTEMPTS:
            unmutes.append((int(r.attempts or 0), fid, False, "unmute"))
    mutes: list[tuple[int, int, bool, str]] = [
        (int(getattr(rows.get(fid), "attempts", 0) or 0), fid, True, "mute")
        for fid in sorted(cands) if _never_buyer(fans.get(fid), fid, paid, bought)
    ]
    unmutes.sort(key=lambda w: (w[0], w[1]))
    mutes.sort(key=lambda w: (w[0], w[1]))
    if not repairs and not unmutes and not mutes:
        return stats
    client = await get_client()
    batch: list[tuple[int, int, bool, str]] = repairs[:_MAX_WRITES_PER_RUN]
    remaining = max(0, len(repairs) - len(batch))
    room = _MAX_WRITES_PER_RUN - len(batch)
    batch.extend(unmutes[:room])
    remaining += max(0, len(unmutes) - room)
    need_mutes = _MAX_WRITES_PER_RUN - len(batch)
    checked_at = time.monotonic()
    if need_mutes > 0 and mutes:
        picked, mute_rem, checked_at = await _pick_zero_mutes(aid, client, mutes, cands, need_mutes, stats)
        batch.extend(picked)
        remaining += mute_rem
    else:
        remaining += len(mutes)
    claimed_sent: dict[int, int] = {}
    for _attempts, fid, mute, kind in batch:
        if stats["failed"] >= _MAX_FAILURES or stats["writes"] >= _MAX_WRITES_PER_RUN:
            break
        if kind == "mute":
            before = lambda f=fid: _claim_mute(aid, f, emp, client, checked_at, cands, stats, claimed_sent)
        elif kind == "unmute":
            before = lambda f=fid: _check_unmute(aid, f)
        else:
            before = lambda f=fid, k=kind: _check_state(aid, f, k)
        stats["writes"] += 1
        settled_refuse = False
        try:
            ok = await _write(aid, client, fid, mute, before)
        except _Stale:
            stats["writes"] -= 1
            stats["stale"] += 1
            continue
        except Exception as e:  # noqa: BLE001 — one fan's failure never stops the rest
            import of_write
            dead = account_health.is_session_dead_error(e)
            log.warning("auto_mute account=%s kind=%s failed err=%s", aid, kind, err_class(e))
            stats["failed"] += 1
            if kind in ("mute", "unmute"):
                if _is_transient_rate_limit(e):
                    try:
                        await _release_transient(aid, fid, mute)
                        settled_refuse = True
                    except Exception:  # noqa: BLE001
                        log.warning("auto_mute account=%s transient release failed", aid, exc_info=True)
                elif not of_write._may_have_sent(e):
                    try:
                        await _refused(aid, fid, mute)
                        settled_refuse = True
                    except Exception:  # noqa: BLE001
                        log.warning("auto_mute account=%s refuse record failed", aid, exc_info=True)
            if dead:
                raise
            ok = None
        if kind in ("repair_unmute", "repair_mute"):
            if ok is True:
                done_state = "chatter" if mute else "unmuted_by_hand"
                await _drain_hand(aid, fid)
                async with get_session() as s:
                    hit = (await s.execute(update(AutoMute).where(
                        AutoMute.account_id == aid, AutoMute.fan_id == fid, AutoMute.state == kind)
                        .values(state=done_state, changed_at=datetime.utcnow()))).rowcount
                    if hit:
                        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=mute))
                if hit:
                    _after_write(aid, fid, mute)
            elif ok is False:
                stats["failed"] += 1
            continue
        compensate_to: bool | None = None
        try:
            if ok is None:
                if not settled_refuse:
                    await _drain_hand(aid, fid)
                    async with get_session() as s:
                        cur = await s.get(AutoMute, (aid, fid))
                    if kind == "mute" and cur is not None and cur.state == "unmuted_by_hand":
                        compensate_to = False
                    elif kind == "unmute" and cur is not None and cur.state == "chatter":
                        compensate_to = True
                    elif not mute:
                        await _refused(aid, fid, mute)
                if compensate_to is None:
                    continue
            elif not ok:
                stats["failed"] += 1
                await _refused(aid, fid, mute)
                continue
            else:
                await _drain_hand(aid, fid)
                if not await _landed(aid, fid, mute):
                    async with get_session() as s:
                        cur = await s.get(AutoMute, (aid, fid))
                    if kind == "mute" and cur is not None and cur.state == "unmuted_by_hand":
                        compensate_to = False
                    elif kind == "unmute" and cur is not None and cur.state == "chatter":
                        compensate_to = True
                    if compensate_to is None:
                        continue
        except Exception:  # noqa: BLE001 — a pending row is settled by the next sweep
            log.warning("auto_mute account=%s record failed", aid, exc_info=True)
            continue
        if compensate_to is not None:
            await _compensate(aid, client, fid, compensate_to, stats)
            continue
        _after_write(aid, fid, mute)
        stats["muted" if mute else "unmuted"] += 1
        sent_n = claimed_sent.get(fid, cands.get(fid, 0))
        log.info("auto_mute account=%s fan=%s %s", aid, fid,
                 f"muted sent={sent_n} bought=0 spend=0" if mute else "unmuted: bought")
    if remaining > 0:
        stats["pending"] = remaining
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
            target = "chatter" if muted else "unmuted_by_hand"
            row = await s.get(AutoMute, (aid, fid))
            if row is None:
                s.add(AutoMute(account_id=aid, fan_id=fid, muted_at=now, sent=0, bought=0,
                               state=target, strikes=0, attempts=0, changed_at=now))
            elif row.state != target:
                row.state = target
                row.changed_at = now
            await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid).values(is_muted=muted))
    except Exception:  # noqa: BLE001
        log.warning("auto_mute hand mark failed account=%s fan=%s", aid, fid, exc_info=True)


def on_mute(aid: str, chat_id: int, muted: bool) -> None:
    key = (str(aid), int(chat_id))
    if not levels_enabled() or not aid or key in _self_fired:
        return
    try:
        task = asyncio.get_running_loop().create_task(_on_mute_db(key[0], key[1], bool(muted)))
    except RuntimeError:
        return
    _tasks.add(task)
    bucket = _hand_tasks.setdefault(key, set())
    bucket.add(task)

    def _done(t: asyncio.Task) -> None:
        _tasks.discard(t)
        bucket.discard(t)
        if not bucket:
            _hand_tasks.pop(key, None)

    task.add_done_callback(_done)


async def _live_ids() -> list[str]:
    off = await account_health.deactivated_ids()
    dead = await account_health.dead_session_map()
    ids = [m["id"] for m in account_registry.list_accounts()
           if m.get("has_session") and m["id"] not in off and m["id"] not in dead
           and platforms.kind_refusal(m["id"], KIND) is None]
    owned = cell_mode.owned_set()
    return ids if owned is None else [a for a in ids if str(a) in owned]


async def tick() -> dict:
    if not levels_enabled():
        return {"live": 0, "enqueued": 0}
    live = await _live_ids()
    if not live:
        return {"live": 0, "enqueued": 0}
    cutoff = datetime.utcnow() - timedelta(seconds=SWEEP_EVERY_S)
    async with get_session() as s:
        existing = set((await s.execute(
            select(Account.id).where(Account.id.in_(live)))).scalars().all())
        live = [a for a in live if a in existing]
        if not live:
            return {"live": 0, "enqueued": 0}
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
