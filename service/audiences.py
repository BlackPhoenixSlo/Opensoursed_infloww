from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import func, literal_column, select

from db.engine import get_session
from db.models import (
    Blacklist, Fan, FunnelResponder, FunnelState, List as ListModel, ListMember,
    MassRun, Message, NudgeState, ScheduledJob, SubscriberSnapshot, Transaction,
)
import mass_excludes
import of_paging
import platforms
from relay_shim import ListGone
from fans import _NON_REVENUE_STATUSES
from side_effect_gate import PLATFORM_LACKS_PREFIX, REFUSAL_PREFIXES

log = logging.getLogger("of-relay.audiences")

BROADCAST_DEFAULT_OUTBOUND_H = 6.0
BROADCAST_DEFAULT_INBOUND_H = 2.0
_WINDOW_READ_MAX_H = 14 * 24

# BOTH always: "fans" alone is only active paid subs, a fraction of the reachable list on a free page; a tuple so callers can't mutate the default.
BROADCAST_LISTS: tuple[str, ...] = ("fans", "following")

# One lock per account: concurrent broadcasts rewriting the same OF list would attach each other's exclude sets; process-wide (relay runs executor and API).
class _BroadcastLock:
    __slots__ = ("_aid", "_lock", "_fd")

    def __init__(self, aid: str) -> None:
        self._aid = aid
        self._lock = asyncio.Lock()
        self._fd: int | None = None

    def locked(self) -> bool:
        return self._lock.locked()

    async def __aenter__(self):
        from db.engine import sidecar_path
        await self._lock.acquire()
        try:
            side = sidecar_path(".broadcast-locks")
            if side is not None:
                os.makedirs(side, exist_ok=True)
                path = str(side / f"{hashlib.sha256(self._aid.encode()).hexdigest()[:32]}.lock")
                fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
                try:
                    while True:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            self._fd = fd
                            break
                        except BlockingIOError:
                            await asyncio.sleep(0.05)
                except BaseException:
                    os.close(fd)
                    raise
        except BaseException:
            self._lock.release()
            raise
        return self

    async def __aexit__(self, *exc):
        fd, self._fd = self._fd, None
        try:
            if fd is not None:
                os.close(fd)
        finally:
            self._lock.release()


_broadcast_locks: dict[str, _BroadcastLock] = {}


def broadcast_lock(account_id: str) -> _BroadcastLock:
    aid = str(account_id)
    return _broadcast_locks.setdefault(aid, _BroadcastLock(aid))


async def recent_chat_fan_ids(
    account_id: str,
    *,
    hours: float = 2.0,
    direction: str | None = None,
    limit: int | None = None,
    exclude_bots: bool = True,
    exclude_blacklisted: bool = True,
) -> list[int]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    async with get_session() as s:
        # The + picks the index: up to two weeks read the window (ix_messages_dir_created_fan), longer walks ix_messages_chat_seq, which needs no sort.
        wide = hours > _WINDOW_READ_MAX_H
        fan = literal_column("messages.fan_id" if wide else "+messages.fan_id")
        way = literal_column("+messages.direction" if wide else "messages.direction")
        q = (
            select(fan)
            .select_from(Message)
            .where(Message.account_id == account_id, Message.created_at >= since)
        )
        if direction in ("in", "out"):
            q = q.where(way == direction)
        elif not wide:
            q = q.where(way.in_(["in", "out"]))
        q = (
            q.group_by(fan)
            .order_by(func.max(Message.created_at).desc())
        )
        if limit:
            q = q.limit(int(limit))
        ids = [int(r) for r in (await s.execute(q)).scalars().all() if r]
        if not ids:
            return []

        drop: set[int] = set()
        if exclude_bots:
            bots = (await s.execute(
                select(Fan.fan_id).where(
                    Fan.account_id == account_id,
                    Fan.fan_id.in_(ids),
                    Fan.is_bot.is_(True),
                )
            )).scalars().all()
            drop.update(int(b) for b in bots)
        if exclude_blacklisted:
            bl = (await s.execute(
                select(Blacklist.fan_id).where(Blacklist.fan_id.in_(ids))
            )).scalars().all()
            drop.update(int(b) for b in bl)

        return [i for i in ids if i not in drop]


def resolve_window_hours(value, default: float) -> float:
    if value is None:
        return float(default)
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return float(default)


async def _recent_nudged_ids(account_id: str, hours: float) -> set[int]:
    if not hours or hours <= 0:
        return set()
    cutoff = datetime.utcnow() - timedelta(hours=float(hours))
    async with get_session() as s:
        nudged = (await s.execute(
            select(NudgeState.fan_id).where(
                NudgeState.account_id == str(account_id),
                NudgeState.last_nudged_at.is_not(None),
                NudgeState.last_nudged_at >= cutoff,
            )
        )).scalars().all()
    return {int(n) for n in nudged}


async def contact_guard_excludes(
    account_id: str,
    *,
    outbound_hours: float | None = None,
    inbound_hours: float | None = None,
    either_hours: float | None = None,
    extra_ids: Iterable[int] | None = None,
) -> set[int]:
    # Bots/blacklisted are NOT filtered: this is an EXCLUDE set, dropping a blacklisted fan would let a broadcast reach them. nudge_online stamps NudgeState instead of messages.
    out: set[int] = {int(x) for x in (extra_ids or [])}
    for hours, direction, nudges_too in (
        (outbound_hours, "out", True),
        (inbound_hours, "in", False),
        (either_hours, None, True),
    ):
        if hours and hours > 0:
            out |= set(await recent_chat_fan_ids(
                account_id, hours=float(hours), direction=direction,
                exclude_bots=False, exclude_blacklisted=False,
            ))
            if nudges_too:
                out |= await _recent_nudged_ids(account_id, float(hours))
    return out


# A fan on this list is skipped from EVERY mass send; mirrored to a same-named pinned OF list by service/lists.py.
MASSDMEXCLUDE_LIST = "MASSdmEXCLUDE"


async def exclude_list_fan_ids(account_id: str, name: str) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(
            select(ListMember.fan_id).where(
                ListMember.list_id.in_(
                    select(ListModel.id).where(
                        ListModel.account_id == str(account_id),
                        ListModel.kind == "exclude",
                        ListModel.name == name,
                    )
                )
            )
        )).scalars().all()
    return {int(x) for x in rows if x is not None}


# Queued jobs write no `messages` row until they fire, so the time-window contact guard is blind to them.
_PENDING_SEND_KINDS = ("scheduled_send", "send_mass_message", "mass_premade")


def _payload_recipient_ids(payload: dict) -> set[int]:
    ids: set[int] = set()

    def add(v: object) -> None:
        try:
            ids.add(int(v))
        except (TypeError, ValueError):
            pass

    add(payload.get("fan_id"))
    for key in ("included_users", "fan_ids"):
        for v in payload.get(key) or []:
            add(v)
    for m in payload.get("messages") or []:
        if isinstance(m, dict):
            ids |= _payload_recipient_ids(m)
    return ids


async def pending_send_fan_ids(account_id: str) -> set[int]:
    out: set[int] = set()
    async with get_session() as s:
        rows = (await s.execute(
            select(ScheduledJob.payload_json).where(
                ScheduledJob.account_id == str(account_id),
                ScheduledJob.status == "pending",
                ScheduledJob.kind.in_(_PENDING_SEND_KINDS),
            )
        )).scalars().all()
    for payload_json in rows:
        try:
            payload = json.loads(payload_json or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            out |= _payload_recipient_ids(payload)
    return out


async def funnel_responder_ids(account_id: str, funnel_id: int) -> set[int]:
    out: set[int] = set()
    async with get_session() as s:
        led = (await s.execute(
            select(FunnelResponder.fan_id).where(
                FunnelResponder.account_id == str(account_id),
                FunnelResponder.funnel_id == int(funnel_id),
            )
        )).scalars().all()
        out |= {int(x) for x in led}
        st = (await s.execute(
            select(FunnelState.fan_id)
            .join(MassRun, FunnelState.mass_run_id == MassRun.id)
            .where(
                MassRun.account_id == str(account_id),
                MassRun.funnel_id == int(funnel_id),
            )
        )).scalars().all()
        out |= {int(x) for x in st}
    return out


async def close_funnel_discovery_for_queue(
    account_id: str, queue_id: int | None = None, mass_run_id: int | None = None,
) -> int | None:
    async with get_session() as s:
        run = None
        if mass_run_id is not None:
            run = await s.get(MassRun, int(mass_run_id))
            if run is not None and run.account_id != str(account_id):
                run = None
        if run is None and queue_id is not None:
            run = (await s.execute(
                select(MassRun).where(
                    MassRun.account_id == str(account_id),
                    MassRun.queue_id == int(queue_id),
                    MassRun.funnel_id.is_not(None),
                ).order_by(MassRun.id.desc())
            )).scalars().first()
        if run is None:
            log.info("close_funnel_discovery unresolved account=%s queue=%s run=%s",
                     account_id, queue_id, mass_run_id)
            return None
        if run.funnel_id is None:
            return None
        if run.discovery_closed_at is None:
            run.discovery_closed_at = datetime.utcnow()
        return int(run.id)


# No OF limit is captured for userIds, so a bigger audience is refused rather than split across POSTs.
ONLINE_ROSTER_MAX = 1000
THRESHOLD_IDS_MAX = 1000


class AudienceUnknown(ValueError):
    # Refused: sending to every qualifying fan instead would widen the audience.
    pass


class AudienceRefusal(AudienceUnknown):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"This platform can't read that audience in full ({reason}). Nothing was sent.")


def audience_refusal(account_id: str, user_lists, excluded) -> str | None:
    names = {str(n).strip().lower() for g in (user_lists, excluded) for n in (g or ())}
    if "following" not in names:
        return None
    return platforms.lacks_reason(account_id, "following")


async def _read_list_members(
    client, names: list[str], what: str, *, account_id: str,
    rows_out: list[dict] | None = None,
) -> set[int]:
    got = await asyncio.to_thread(
        roster_audience_blocking, client, user_lists=names, account_id=account_id,
        rows_out=rows_out,
    )
    if got is None:
        raise AudienceUnknown(f"Couldn't read who is on {what} {', '.join(names)}, so the "
                              "send's audience can't be resolved. Nothing was sent.")
    return set(got)


async def drop_exclude_list_members(client, ids: Iterable, excluded_lists, *, account_id: str) -> list[int]:
    # OF's `excludedLists` is verified on list audiences only, not explicit `userIds`, so exclude lists are subtracted here.
    ids = [int(i) for i in ids]
    excl = [str(n).strip() for n in (excluded_lists or []) if str(n).strip()]
    if not excl or not ids:
        return ids
    drop = await _read_list_members(client, excl, "the excluded list", account_id=account_id)
    return [i for i in ids if i not in drop]


def split_builtin_excludes(user_lists, excluded_lists) -> tuple[list, list, list[str]]:
    # OF silently drops built-in names inside excludedLists, so callers resolve them to member ids.
    builtins = list(dict.fromkeys(
        n for n in (str(x).strip().lower() for x in excluded_lists or ()) if n in BROADCAST_LISTS))
    custom = [x for x in excluded_lists or () if str(x).strip().lower() not in BROADCAST_LISTS]
    kept = [u for u in user_lists or () if str(u).strip().lower() not in builtins]
    return kept, custom, builtins


async def builtin_exclude_ids(client, builtins: list[str], *, account_id: str) -> set[int]:
    return await _read_list_members(client, builtins, "the excluded list", account_id=account_id)


async def _threshold_base(
    account_id: str, *, user_lists: list | None, excluded_lists: list | None,
    included: list, roster: list[dict] | None, expired_over_days: float | None,
    client, now: datetime, rows_out: list[dict] | None = None,
) -> set[int]:
    from automations.lifecycle_messages import expired_fans
    names = [str(n).strip() for n in (user_lists or []) if str(n).strip()]
    online = None if roster is None else {
        int(u["id"]) for u in roster if isinstance(u, dict) and u.get("id") is not None}
    gone = None
    if expired_over_days:
        gone = await expired_fans(account_id, ended_by=now - timedelta(days=float(expired_over_days)))
        if gone is None:
            raise AudienceUnknown(
                "Expired fans aren't known yet: no complete subscriber crawl has run "
                "for this creator (the Smart Lists sync and the lifecycle Triggers run it).")
    built_in = [n for n in names if n.lower() in BROADCAST_LISTS]
    if online is not None and any(n.lower() == "fans" for n in names):
        base = set(online)
    elif gone is not None and built_in:
        base = set(gone)
    else:
        base = {int(i) for i in included}
        if names:
            base |= await _read_list_members(
                client, names, "the picked list", account_id=account_id, rows_out=rows_out,
            )
        if online is not None:
            base &= online
    if gone is not None:
        base &= set(gone)
    return set(await drop_exclude_list_members(client, base, excluded_lists, account_id=account_id))


async def threshold_fan_ids(
    account_id: str,
    candidates: set[int],
    *,
    min_spent_cents: int | None = None,
    min_tips_cents: int | None = None,
    subscribed_over_days: float | None = None,
    roster: list[dict] | None = None,
    now: datetime | None = None,
) -> set[int]:
    # Fail closed: a fan with no data for a threshold fails it, so a threshold can only shrink the audience.
    from automations.lifecycle_messages import _sub_data
    if (min_spent_cents is not None or min_tips_cents is not None) and not platforms.usd_ledger(account_id):
        return set()
    now = now or datetime.utcnow()
    roster_since: dict[int, datetime] = {}
    for u in roster or []:
        try:
            fid = int(u["id"])
        except (KeyError, TypeError, ValueError):
            continue
        at = _sub_data(u)[0]
        roster_since[fid] = at if at is not None else roster_since.get(fid)
    async with get_session() as s:
        fans = {int(fid): (int(spent or 0), sub_at, bool(bot))
                for fid, spent, sub_at, bot in (await s.execute(
                    select(Fan.fan_id, Fan.lifetime_spend_cents, Fan.subscribed_at, Fan.is_bot)
                    .where(Fan.account_id == str(account_id)))).all()}
        pool = {int(f) for f in candidates} - {f for f, (_, _, bot) in fans.items() if bot}
        if min_spent_cents:
            pool = {f for f in pool if f in fans and fans[f][0] >= int(min_spent_cents)}
        if min_tips_cents and pool:
            pool &= {int(f) for f in (await s.execute(
                select(Transaction.fan_id)
                .where(Transaction.account_id == str(account_id),
                       Transaction.kind == "tip",
                       Transaction.fan_id.is_not(None),
                       Transaction.status.notin_(_NON_REVENUE_STATUSES))
                .group_by(Transaction.fan_id)
                .having(func.sum(Transaction.amount_cents) >= int(min_tips_cents)))).scalars()}
        if subscribed_over_days and pool:
            since: dict[int, datetime] = {f: at for f, at in roster_since.items() if at}
            def _keep(fid, at):
                if at is not None and (fid not in since or at < since[fid]):
                    since[fid] = at
            for f, (_, sub_at, _) in fans.items():
                _keep(f, sub_at)
            for f, at in (await s.execute(
                select(SubscriberSnapshot.fan_id, SubscriberSnapshot.subscribe_at)
                .where(SubscriberSnapshot.account_id == str(account_id)))).all():
                _keep(int(f), at)
            for f, at in (await s.execute(
                select(Transaction.fan_id, func.min(Transaction.occurred_at))
                .where(Transaction.account_id == str(account_id),
                       Transaction.kind.in_(("subscription", "rebill")),
                       Transaction.fan_id.is_not(None))
                .group_by(Transaction.fan_id))).all():
                _keep(int(f), at)
            cutoff = now - timedelta(days=float(subscribed_over_days))
            pool = {f for f in pool if f in since and since[f] <= cutoff}
        if pool:
            pool -= {int(b) for b in (await s.execute(select(Blacklist.fan_id))).scalars()}
    return pool


async def resolve_mass_audience(
    account_id: str,
    *,
    included_users: list[int] | None = None,
    excluded_users: list[int] | None = None,
    recent_chat_hours: float | None = None,
    recent_chat_limit: int | None = None,
    exclude_replied_hours: float | None = None,
    exclude_inbound_hours: float | None = None,
    exclude_last_chat_hours: float | None = None,
    exclude_funnel_responders: int | None = None,
    exclude_viewed_media_ids: Iterable[object] | None = None,
    exclude_unread: bool = False,
    exclude_creators: bool = False,
    open_audience: bool = False,
    unread_limit: int | None = None,
    exclude_pending_sends: bool = True,
    exclude_list_name: str | None = None,
    min_spent_cents: int | None = None,
    min_tips_cents: int | None = None,
    subscribed_over_days: float | None = None,
    expired_over_days: float | None = None,
    online_now: bool = False,
    user_lists: list | None = None,
    excluded_user_lists: list | None = None,
    client=None,
) -> dict:
    included = list(included_users or [])
    excluded = list(excluded_users or [])

    if recent_chat_hours:
        recent_ids = await recent_chat_fan_ids(
            account_id, hours=recent_chat_hours, limit=recent_chat_limit,
        )
        included = list(dict.fromkeys([*included, *recent_ids]))

    if unread_limit:
        c = client
        if c is None:
            import automation_executor as ax
            c = await asyncio.to_thread(ax._make_client, account_id)
        unread_ids = await asyncio.to_thread(
            lambda: c.unread_chat_fan_ids(max_fans=int(unread_limit))
        )
        included = list(dict.fromkeys([*included, *unread_ids]))

    roster = None
    fresh_rows: list[dict] = []
    if (min_spent_cents is not None or min_tips_cents is not None) and not platforms.usd_ledger(account_id):
        included = []
    elif min_spent_cents or min_tips_cents or subscribed_over_days or expired_over_days:
        c = client
        if c is None and (online_now or user_lists or excluded_user_lists):
            import automation_executor as ax
            c = await asyncio.to_thread(ax._make_client, account_id)
        if online_now:
            roster = await asyncio.to_thread(
                lambda: c.iter_online_subscribers(max_fans=ONLINE_ROSTER_MAX + 1))
            if len(roster) > ONLINE_ROSTER_MAX:
                raise AudienceUnknown(
                    f"More than {ONLINE_ROSTER_MAX} fans are online right now, more than a "
                    "thresholded online send reads. Turn off online-only to narrow a list "
                    "instead. Nothing was sent.")
            if exclude_creators:
                fresh_rows.extend(roster)
        now = datetime.utcnow()
        base = await _threshold_base(
            account_id, user_lists=user_lists, excluded_lists=excluded_user_lists,
            included=included, roster=roster, expired_over_days=expired_over_days,
            client=c, now=now, rows_out=fresh_rows if exclude_creators else None,
        )
        included = sorted(await threshold_fan_ids(
            account_id, base, min_spent_cents=min_spent_cents, min_tips_cents=min_tips_cents,
            subscribed_over_days=subscribed_over_days, roster=roster, now=now,
        ))

    excludes: list[Iterable] = [excluded]
    if exclude_replied_hours or exclude_inbound_hours or exclude_last_chat_hours:
        guard = await contact_guard_excludes(
            account_id,
            outbound_hours=exclude_replied_hours,
            inbound_hours=exclude_inbound_hours,
            either_hours=exclude_last_chat_hours,
        )
        excludes.append(sorted(guard))

    if exclude_list_name:
        excludes.append(sorted(await exclude_list_fan_ids(account_id, exclude_list_name)))

    if exclude_pending_sends:
        excludes.append(sorted(await pending_send_fan_ids(account_id)))

    if (exclude_viewed_media_ids or exclude_unread or exclude_creators) and (open_audience or included):
        excludes.extend(await mass_excludes.mass_flag_excludes(
            account_id,
            scope_fan_ids=None if open_audience else included,
            viewed_media_ids=exclude_viewed_media_ids,
            exclude_unread=exclude_unread,
            exclude_creators=exclude_creators,
            fresh_rows=fresh_rows,
        ))

    resp: set[int] = set()
    if exclude_funnel_responders:
        resp = await funnel_responder_ids(account_id, int(exclude_funnel_responders))

    out = final_audience(included, excludes, responders=resp)
    return {
        "included_users": out.included,
        "excluded_users": out.excluded,
        "skipped_funnel_responders": out.skipped_responders,
        "funnel_responders_total": out.responders_total,
    }


@dataclass(frozen=True)
class Fail:
    reason: str


@dataclass(frozen=True)
class Audience:
    included: list
    skipped_responders: list[int]
    responders_total: int
    sources: tuple = ()

    @property
    def excluded(self) -> list:
        return list(dict.fromkeys(x for src in self.sources for x in src))


def final_audience(
    base: Iterable,
    excludes: Iterable[Iterable] = (),
    *,
    responders: Iterable[int] = (),
    truncated: Iterable[str] = (),
) -> Audience | Fail:
    cut = [str(t) for t in truncated]
    if cut:
        return Fail("truncated:" + ",".join(cut))
    base = list(base)
    resp = {int(r) for r in responders}
    skipped = sorted({int(i) for i in base} & resp) if resp else []
    sources = (*excludes, sorted(resp))
    excl = {int(x) for src in sources for x in src}
    return Audience(included=[i for i in base if int(i) not in excl],
                    skipped_responders=skipped, responders_total=len(resp), sources=sources)


_LIST_PAGE = of_paging.LIST_PAGE
_ROSTER_PAGE = of_paging.ROSTER_PAGE
_page_all_checked = of_paging.page_all_checked
_page_all = of_paging.page_all
_ids_from_pages = of_paging.ids_from_pages


LIST_INCOMPLETE = f"{PLATFORM_LACKS_PREFIX}list_users_in:incomplete"


def lacks_reason(e: Exception) -> str | None:
    if isinstance(e, ListGone):
        return f"{PLATFORM_LACKS_PREFIX}list_users_in:unknown_list"
    reason = getattr(e, "reason", None)
    return reason if isinstance(reason, str) and reason.startswith(REFUSAL_PREFIXES) else None


def _crawl_until_cut(crawls, one_page: bool) -> tuple[list[set[int]], list[str]]:
    got: list[set[int]] = []
    for label, crawl, why in crawls:
        try:
            ids, cut = crawl()
        except Exception as e:
            if reason := lacks_reason(e):
                raise AudienceRefusal(reason) from e
            if one_page:
                raise AudienceRefusal(why) from e
            raise
        if cut:
            if one_page:
                raise AudienceRefusal(why)
            return got, [label]
        got.append(ids)
    return got, []


def roster_audience_blocking(
    client,
    *,
    user_lists: Iterable | None = None,
    excluded_user_lists: Iterable | None = None,
    account_id: str,
    rows_out: list[dict] | None = None,
) -> list[int] | None:
    list_page = platforms.for_account(account_id).list_page
    try:
        def roster(page, *, collect_rows: bool):
            return lambda: of_paging.ids_from_pages(
                lambda off: page(type="active", limit=of_paging.ROSTER_PAGE, offset=off),
                rows_out=rows_out if collect_rows else None,
            )

        def custom(lid, *, collect_rows: bool = False):
            return lambda: of_paging.list_member_ids(
                client, lid, list_page=list_page,
                rows_out=rows_out if collect_rows else None,
            )

        inc = list(user_lists or [])
        n_inc = len(inc)
        crawls = []
        for i, raw in enumerate([*inc, *(excluded_user_lists or [])]):
            is_excl = i >= n_inc
            name = str(raw).strip().lower()
            label = f"exclude list {raw!r}" if is_excl else repr(raw)
            if name == "fans":
                crawls.append((label, roster(client.subscribers, collect_rows=not is_excl),
                               f"{PLATFORM_LACKS_PREFIX}subscribers:incomplete"))
            elif name == "following":
                crawls.append((label, roster(client.following, collect_rows=not is_excl),
                               f"{PLATFORM_LACKS_PREFIX}following"))
            elif name.isdigit():
                crawls.append((label, custom(int(name), collect_rows=not is_excl), LIST_INCOMPLETE))
            else:
                log.warning("roster_audience: unknown %s %r",
                            "excluded_user_list" if is_excl else "user_list", raw)
                return None
        sets, cut = _crawl_until_cut(crawls, list_page is not None)

        ids = set().union(*sets[:n_inc])
        out = final_audience(sorted(ids), sets[n_inc:], truncated=cut)
        if isinstance(out, Fail):
            log.warning("roster_audience: crawl hit the paging backstop (%s)", out.reason)
            return None
        return out.included
    except AudienceRefusal as e:
        log.warning("roster_audience refused — %s", e.reason, exc_info=e.__cause__)
        raise
    except Exception:
        log.warning("roster_audience failed — audience unknown", exc_info=True)
        return None
