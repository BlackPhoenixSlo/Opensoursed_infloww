from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import and_, case, delete as sa_delete, func, literal_column, or_, select, update
from sqlalchemy.exc import IntegrityError

from attribution_backfill import PPV_KINDS, REVENUE_KINDS, TIP_KINDS, TRACKED_STATUSES
from audit_log import AUDIT_ACCOUNT
from auth import assert_account_owned
from db.engine import get_session
from db.models import (
    Fan, Message, ScheduledJob, SmartList, SubscriberCrawl, SubscriberSnapshot, Transaction,
    User, UserAccount,
)
from isotime import iso_plain
import platforms
from side_effect_gate import delete_list_ungranted, raise_if_refused
from smart_list_rules import (  # noqa: F401
    _LEDGER_MONEY, _SCOPED_DATES, _SUM_FIELDS, _validate_rules, _windows_in_rules, resolve,
    rules_refusal, uses_ignored_ppvs, uses_subscription_facts,
)

log = logging.getLogger("of-relay.smart_lists_api")

router = APIRouter()

SYNC_KIND = "smart_list_sync"
# Each active list costs OF writes on the account's shared pacing slot, so the cap is per creator.
def _max_active() -> int:
    import runtime_switches
    return int(runtime_switches.value("SMART_LIST_MAX_ACTIVE"))

_PREVIEW_SAMPLE = 25



def _days_ago(dt: datetime | None, now: datetime) -> float | None:
    return None if dt is None else (now - dt).total_seconds() / 86400.0


def _normalise_fan(row: Fan, now: datetime, recent_spend: dict[int, int],
                   facts: dict[str, Any] | None = None,
                   sub: tuple[str | None, str | None] = (None, None)) -> dict:
    try:
        tags = json.loads(row.tags) if row.tags else []
    except Exception:
        tags = []
    la: float | None = None
    if row.last_message_received_at is not None:
        la = max(0.0, (now - row.last_message_received_at).total_seconds() / 86400.0)
    recv, sent = row.last_message_received_at, row.last_message_sent_at
    unreplied = "yes" if recv is not None and (sent is None or recv > sent) else "no"
    status, renew = sub
    return {
        "fan_id": int(row.fan_id),
        "lifetime_spend": int(row.lifetime_spend_cents or 0),
        "last_active_days": la,
        "has_messaged_us": "yes" if row.last_message_received_at is not None else "no",
        "status": status or row.subscription_status,
        "renew": renew,
        "unreplied": unreplied,
        "tags": tags if isinstance(tags, list) else [],
        "recent_spend": recent_spend,
        "facts": facts or {},
        "_name": row.custom_nickname or row.generated_nickname or row.of_display_name
                 or row.of_username or str(row.fan_id),
    }


def _timeframe_start_end(tf: str, now: datetime) -> tuple[datetime | None, datetime | None]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if tf == "today":
        return midnight, None
    if tf == "yesterday":
        return midnight - timedelta(days=1), midnight
    if tf == "this_week":
        return midnight - timedelta(days=midnight.weekday()), None
    if tf in ("7d", "30d", "90d"):
        return now - timedelta(days=int(tf[:-1])), None
    return None, None


async def org_account_ids(s, account_id: str) -> list[str]:
    from tenant_keys import billable_owners, owners_of
    owners = await owners_of(account_id)
    if len(owners) != 1:
        return [str(account_id)]
    siblings = select(UserAccount.account_id).where(UserAccount.user_id == owners[0])
    links: dict[str, list[tuple[str, bool]]] = {}
    for aid, uid, is_admin in (await s.execute(
        select(UserAccount.account_id, UserAccount.user_id, User.is_admin)
        .join(User, User.id == UserAccount.user_id)
        .where(UserAccount.account_id.in_(siblings))
    )).all():
        links.setdefault(str(aid), []).append((uid, bool(is_admin)))
    ids = {aid for aid, ls in links.items() if billable_owners(ls) == owners}
    ids.add(str(account_id))
    return sorted(ids)


_LAST_REVENUE = "_last_revenue_at"
_FACT_KINDS: dict[str, tuple | None] = {
    **_SUM_FIELDS, "highest_spend": None, "last_purchase_at": None,
    "last_ppv_purchased_at": PPV_KINDS, "last_tip_at": TIP_KINDS, _LAST_REVENUE: REVENUE_KINDS,
}


def _fact_col(field: str) -> Any:
    T, kinds = Transaction, _FACT_KINDS[field]
    if field in _SUM_FIELDS:
        return func.sum(T.amount_cents if kinds is None else case((T.kind.in_(kinds), T.amount_cents), else_=0))
    if field == "highest_spend":
        return func.max(T.amount_cents)
    return func.max(T.occurred_at if kinds is None else case((T.kind.in_(kinds), T.occurred_at)))


async def _ledger_facts(s, account_id: str, rules: list[dict],
                        now: datetime) -> dict[int, dict[str, Any]]:
    # Spend counts cleared + pending ledger rows, so a chargeback or refund drops out.
    wanted: dict[tuple[str, str], set[str]] = {}
    last_scopes: set[str] = set()
    for r in rules:
        f = r.get("field")
        if f == "last_spend_amount":
            last_scopes.add(r.get("scope") or "creator")
        elif f in _SCOPED_DATES:
            wanted.setdefault((r.get("scope") or "creator", "all"), set()).add(f)
        elif f == "idle_days":
            wanted.setdefault(("creator", "all"), set()).add(_LAST_REVENUE)
        elif f in _LEDGER_MONEY:
            wanted.setdefault((r.get("scope") or "creator", r.get("timeframe") or "all"), set()).add(f)
    out: dict[int, dict[str, Any]] = {}
    if not wanted and not last_scopes:
        return out
    T = Transaction
    # The + rules out the (account, fan) index: it walks fans in order but reads every row from the table.
    by_fan = literal_column("+transactions.fan_id")
    org_ids = None
    if any(sc == "org" for sc, _ in wanted) or "org" in last_scopes:
        org_ids = await org_account_ids(s, account_id)

    def _base(scope: str):
        ids = org_ids if scope == "org" else [str(account_id)]
        return (T.account_id.in_(ids), T.fan_id.isnot(None),
                T.status.in_(TRACKED_STATUSES))

    for (scope, tf), need in sorted(wanted.items()):
        start, end = _timeframe_start_end(tf, now)
        fields = sorted(need)
        q = select(T.fan_id, *map(_fact_col, fields)).where(*_base(scope))
        if start is not None:
            q = q.where(T.occurred_at >= start)
        if end is not None:
            q = q.where(T.occurred_at < end)
        for fid, *vals in (await s.execute(q.group_by(by_fan))).all():
            facts = out.setdefault(int(fid), {})
            for field, v in zip(fields, vals):
                if field == _LAST_REVENUE:
                    facts[field] = v
                elif field in _SCOPED_DATES:
                    facts[f"{field}:{scope}"] = _days_ago(v, now)
                else:
                    facts[f"{field}:{scope}:{tf}"] = int(v or 0)

    for scope in sorted(last_scopes):
        newest = func.max(func.printf("%s%020d", T.occurred_at, T.id))
        for fid, amt, _ in (await s.execute(
                select(T.fan_id, T.amount_cents, newest).where(*_base(scope)).group_by(by_fan))).all():
            out.setdefault(int(fid), {})[f"last_spend_amount:{scope}"] = int(amt or 0)
    return out


_IGNORED_PPV_WINDOW_DAYS = 30


async def _ignored_ppv_counts(s, account_id: str, now: datetime) -> dict[int, int]:
    M = Message
    cutoff = now - timedelta(days=_IGNORED_PPV_WINDOW_DAYS)
    base = (
        M.account_id == str(account_id),
        M.direction == "out",
        M.price_cents > 0,
        M.is_unsent.is_(False),
        M.created_at >= cutoff,
    )
    paid = or_(M.is_paid.is_(True), M.purchased_at.is_not(None))
    last_paid = (
        select(M.fan_id.label("fan_id"), func.max(M.created_at).label("last_paid_at"))
        .where(*base, paid)
        .group_by(M.fan_id)
        .subquery()
    )
    q = (
        select(M.fan_id, func.count())
        .outerjoin(last_paid, M.fan_id == last_paid.c.fan_id)
        .where(
            *base,
            or_(M.is_paid.is_(None), M.is_paid.is_(False)),
            M.purchased_at.is_(None),
            or_(last_paid.c.last_paid_at.is_(None), M.created_at > last_paid.c.last_paid_at),
        )
        .group_by(M.fan_id)
    )
    return {int(fid): int(cnt or 0) for fid, cnt in (await s.execute(q)).all()}


# Only a fresh roster snapshot speaks for status/renew/dates: a stale one would call every fan who subscribed since "expired", so those fall back to the fan row.
_SNAPSHOT_MAX_AGE_S = 30 * 60


_FAN_CHUNK = 1000
_SNAP_CHUNK = 2000


async def _keyset(s, base: Any, key: Any, chunk: int) -> list[Any]:
    rows: list[Any] = []
    last: int | None = None
    while True:
        q = base.order_by(key.asc()).limit(chunk)
        if last is not None:
            q = q.where(key > last)
        part = (await s.execute(q)).all()
        rows.extend(part)
        if len(part) < chunk:
            return rows
        last = int(part[-1][0])
        await asyncio.sleep(0)


async def _snapshot(s, account_id: str, now: datetime, *,
                    roster_fresh: bool = False,
                    fan_ids: list[int] | None = None) -> dict[int, tuple]:
    crawl = await s.get(SubscriberCrawl, str(account_id))
    S = SubscriberSnapshot
    rows: list[Any] = []
    if fan_ids is not None and crawl is not None:
        if not fan_ids:
            return {}
        rows = list((await s.execute(
            select(S.fan_id, S.seen_at, S.renew_on, S.subscribe_at, S.expired_at,
                   S.resubscribed_at)
            .where(S.account_id == str(account_id), S.fan_id.in_(fan_ids))
        )).all())
    else:
        rows = await _keyset(s, select(S.fan_id, S.seen_at, S.renew_on, S.subscribe_at, S.expired_at,
                                       S.resubscribed_at).where(S.account_id == str(account_id)),
                             S.fan_id, _SNAP_CHUNK)
    last = crawl.crawled_at if crawl else max((r.seen_at for r in rows), default=None)
    fresh = last is not None and (
        roster_fresh or (now - last).total_seconds() < _SNAPSHOT_MAX_AGE_S)
    out: dict[int, tuple] = {}
    for fid, seen, renew_on, sub_at, exp_at, back_at in rows:
        if not fresh:
            out[int(fid)] = (None, None, None, None, back_at)
            continue
        active = seen == last
        renew = None if not active or renew_on is None else ("on" if renew_on else "off")
        out[int(fid)] = ("active" if active else "expired", renew, sub_at, exp_at, back_at)
    return out


# Core rows skip hydrating ~50-column ORM Fans per call, which starved every route under concurrent previews.
_FAN_COLS = (Fan.fan_id, Fan.tags, Fan.lifetime_spend_cents, Fan.last_message_received_at,
             Fan.last_message_sent_at, Fan.last_online_at, Fan.subscription_status, Fan.subscribed_at,
             Fan.subscription_expires_at, Fan.custom_nickname, Fan.generated_nickname,
             Fan.of_display_name, Fan.of_username)

_DATE_COL = {
    "last_message_sent_at": Fan.last_message_sent_at,
    "last_message_received_at": Fan.last_message_received_at,
    "last_online_at": Fan.last_online_at,
}


def _fan_pushdown(rules_obj: dict, now: datetime) -> list[Any]:
    rules = rules_obj.get("rules") or []
    if not rules or str(rules_obj.get("match") or "all").lower() == "any":
        return []
    conds: list[Any] = []
    for r in rules:
        field = r.get("field")
        op = r.get("op")
        val = r.get("value")
        if field == "lifetime_spend":
            if op == ">" and float(val) >= 0:
                conds.append(Fan.lifetime_spend_cents > float(val))
            elif op == ">=" and float(val) > 0:
                conds.append(Fan.lifetime_spend_cents >= float(val))
            elif op == "==" and float(val) > 0:
                conds.append(Fan.lifetime_spend_cents == float(val))
            elif op == "between" and float(val[0]) > 0:
                conds.append(Fan.lifetime_spend_cents.between(float(val[0]), float(val[1])))
        elif field == "last_active_days":
            conds.append(Fan.last_message_received_at.is_not(None))
            if op in ("<", "<=", "==", "between"):
                hi = float(val[1]) if op == "between" else float(val)
                conds.append(Fan.last_message_received_at >= now - timedelta(days=hi, seconds=1))
        elif field in _DATE_COL:
            col = _DATE_COL[field]
            conds.append(col.is_not(None))
            if op in ("within_last", "between"):
                hi = float(val[1]) if op == "between" else float(val)
                conds.append(col >= now - timedelta(days=hi, seconds=1))
        elif field == "has_messaged_us":
            want_yes = (op == "==" and val == "yes") or (op == "!=" and val == "no")
            want_no = (op == "==" and val == "no") or (op == "!=" and val == "yes")
            if want_yes:
                conds.append(Fan.last_message_received_at.is_not(None))
            elif want_no:
                conds.append(Fan.last_message_received_at.is_(None))
        elif field == "unreplied":
            want = str(val or "").lower()
            if (op == "==" and want == "yes") or (op == "!=" and want == "no"):
                conds.append(Fan.last_message_received_at.is_not(None))
                conds.append(or_(Fan.last_message_sent_at.is_(None),
                                 Fan.last_message_received_at > Fan.last_message_sent_at))
            elif (op == "==" and want == "no") or (op == "!=" and want == "yes"):
                conds.append(or_(Fan.last_message_received_at.is_(None),
                                 and_(Fan.last_message_sent_at.is_not(None),
                                      Fan.last_message_received_at <= Fan.last_message_sent_at)))
        elif field == "tag" and op == "has":
            conds.extend((Fan.tags.is_not(None), Fan.tags != "", Fan.tags != "[]"))
    return conds


async def _fetch_fan_rows(s, account_id: str, pushdown: list[Any]) -> list[Any]:
    if pushdown:
        return list((await s.execute(
            select(*_FAN_COLS).where(Fan.account_id == str(account_id), *pushdown)
        )).all())
    return await _keyset(s, select(*_FAN_COLS).where(Fan.account_id == str(account_id)), Fan.fan_id, _FAN_CHUNK)


async def _load_normalised_fans(account_id: str, rules_obj: dict, *,
                                roster_fresh: bool = False) -> tuple[list[dict], bool]:
    now = datetime.utcnow()
    rules = rules_obj.get("rules") or []
    windows = _windows_in_rules(rules_obj)
    conds = _fan_pushdown(rules_obj, now)
    need_snap = uses_subscription_facts(rules_obj)
    need_ignored_ppvs = uses_ignored_ppvs(rules_obj)
    need_manual = any(r.get("field") == "last_manual_message_at" for r in rules)
    async with get_session() as s:
        fan_rows = await _fetch_fan_rows(s, account_id, conds)

        spend_by_window: dict[int, dict[int, int]] = {}
        for days in windows:
            cutoff = now - timedelta(days=days)
            rows = (await s.execute(
                select(Transaction.fan_id, func.sum(Transaction.amount_cents))
                .where(Transaction.account_id == str(account_id),
                       Transaction.fan_id.isnot(None),
                       Transaction.occurred_at >= cutoff)
                .group_by(Transaction.fan_id)
            )).all()
            spend_by_window[days] = {int(fid): int(total or 0) for fid, total in rows}
        manual_sent: dict[int, datetime | None] = {}
        if need_manual and fan_rows:
            mrows = (await s.execute(
                select(Message.fan_id, func.max(Message.created_at))
                .where(Message.account_id == str(account_id),
                       Message.direction == "out",
                       Message.mass_run_id.is_(None),
                       Message.automation_kind.is_(None),
                       Message.is_unsent.is_(False))
                .group_by(Message.fan_id)
            )).all()
            manual_sent = {int(fid): ts for fid, ts in mrows}
        ledger = await _ledger_facts(s, account_id, rules, now)
        snap = await _snapshot(s, account_id, now, roster_fresh=roster_fresh) if need_snap else {}
        ignored_ppvs = await _ignored_ppv_counts(s, account_id, now) if need_ignored_ppvs else {}

    out: list[dict] = []
    for i, row in enumerate(fan_rows):
        if i and i % _FAN_CHUNK == 0:
            await asyncio.sleep(0)
        fid = int(row.fan_id)
        rs = {days: spend_by_window.get(days, {}).get(fid, 0) for days in windows}
        status, renew, sub_at, exp_at, back_at = snap.get(fid, (None, None, None, None, None))
        facts = dict(ledger.get(fid, {}))
        if need_ignored_ppvs:
            facts["ignored_ppvs"] = ignored_ppvs.get(fid, 0)
        facts["last_message_sent_at"] = _days_ago(row.last_message_sent_at, now)
        facts["last_message_received_at"] = _days_ago(row.last_message_received_at, now)
        facts["last_online_at"] = _days_ago(row.last_online_at, now)
        if need_manual:
            facts["last_manual_message_at"] = _days_ago(manual_sent.get(fid), now)
        facts["sub_start"] = _days_ago(sub_at or row.subscribed_at, now)
        facts["expires_at"] = _days_ago(exp_at or row.subscription_expires_at, now)
        facts["resubscribed_at"] = _days_ago(back_at, now)
        touched = [d for d in (facts.pop(_LAST_REVENUE, None), row.last_message_received_at,
                               sub_at or row.subscribed_at) if d is not None]
        facts["idle_days"] = _days_ago(max(touched), now) if touched else None
        out.append(_normalise_fan(row, now, rs, facts, (status, renew)))
    return out, bool(conds)


async def resolve_fan_ids(account_id: str, rules_obj: dict, *,
                          roster_fresh: bool = False,
                          cap: int | None = None) -> tuple[list[int], bool, int]:
    rules = (rules_obj or {}).get("rules") or []
    if not rules:
        async with get_session() as s:
            total = int((await s.execute(
                select(func.count()).select_from(Fan).where(Fan.account_id == str(account_id))
            )).scalar_one())
            if total == 0:
                return [], False, 0
            if cap is not None and total > cap:
                return [], True, total
            ids = [int(r[0]) for r in await _keyset(
                s, select(Fan.fan_id).where(Fan.account_id == str(account_id)), Fan.fan_id, _SNAP_CHUNK)]
        return ids, True, len(ids)

    fans, filtered = await _load_normalised_fans(account_id, rules_obj, roster_fresh=roster_fresh)
    ids = resolve(rules_obj, fans)
    has_any = bool(fans)
    if not has_any and filtered:
        async with get_session() as s:
            has_any = (await s.execute(
                select(Fan.fan_id).where(Fan.account_id == str(account_id)).limit(1)
            )).first() is not None
    return ids, has_any, len(ids)



def _rules_of(row: SmartList) -> dict:
    try:
        return json.loads(row.rules_json) if row.rules_json else {"match": "all", "rules": []}
    except Exception:
        return {"match": "all", "rules": []}


def _serialize(row: SmartList) -> dict:
    return {
        "id": row.id,
        "account_id": row.account_id,
        "name": row.name,
        "rules": _rules_of(row),
        "created_at": iso_plain(row.created_at),
        "updated_at": iso_plain(row.updated_at),
        "is_active": bool(row.is_active),
        "of_list_id": row.of_list_id,
        "sync_state": row.sync_state,
        "sync_error": row.sync_error,
        "synced_at": iso_plain(row.synced_at),
        "member_count": row.member_count,
    }


async def _assert_name_free(s, account_id: str, name: str, *, exclude_id: int | None = None) -> None:
    q = select(SmartList.id).where(SmartList.account_id == account_id, SmartList.name == name)
    if exclude_id is not None:
        q = q.where(SmartList.id != exclude_id)
    if (await s.execute(q)).first():
        raise HTTPException(409, f"a smart list named {name!r} already exists")


# A list deleted with its OF list stays a tombstone until the worker has deleted that OF list; the worker only deletes the OF list a tombstone of the same account names, never an id from a payload.
DELETING = "deleting"
_LIVE = or_(SmartList.sync_state.is_(None), SmartList.sync_state != DELETING)
_NOT_SYNCING = or_(SmartList.sync_state.is_(None),
                   SmartList.sync_state.notin_(("syncing", DELETING)))
_LOCKED = "this smart list is syncing with OnlyFans — try again in a minute"


async def live_row(s, list_id: int) -> SmartList | None:
    row = await s.get(SmartList, int(list_id))
    return None if row is None or row.sync_state == DELETING else row


async def _owned_row(s, list_id: int) -> SmartList:
    row = await live_row(s, list_id)
    if row is None:
        raise HTTPException(404, "smart list not found")
    assert_account_owned(row.account_id)
    return row



def _refuse_rules(account_id: str, rules: dict) -> None:
    raise_if_refused(rules_refusal(platforms.for_account(str(account_id)), rules), "smart list rules",
                     account_id=str(account_id))


def _refuse_sync(account_id: str, rules: dict) -> None:
    from automations.smart_list_sync import sync_refusal
    _refuse_rules(account_id, rules)
    raise_if_refused(sync_refusal(str(account_id)), "smart list sync", account_id=str(account_id))


async def _queue_sync(s, account_id: str) -> None:
    from automation_executor import enqueue_job
    pending = (await s.execute(
        select(ScheduledJob.id).where(
            ScheduledJob.account_id == str(account_id),
            ScheduledJob.kind == SYNC_KIND,
            ScheduledJob.status == "pending",
            ScheduledJob.run_at <= datetime.utcnow())
    )).first()
    if not pending:
        await enqueue_job(str(account_id), SYNC_KIND, payload={}, session=s)


def _wake() -> None:
    from automation_executor import wake_supervisor
    wake_supervisor()


# PATCH, DELETE and deactivate answer 409 while the list is syncing: the lock is a conditional UPDATE/DELETE, so it cannot interleave with the worker's claim.

@router.get("/admin/smart-lists")
async def list_smart_lists(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    async with get_session() as s:
        rows = (await s.execute(
            select(SmartList).where(SmartList.account_id == account_id, _LIVE)
            .order_by(SmartList.name)
        )).scalars().all()
    return {"lists": [_serialize(r) for r in rows], "max_active": _max_active()}


class _CreateBody(BaseModel):
    account_id: str
    name: str
    rules: dict | None = None


@router.post("/admin/smart-lists")
async def create_smart_list(request: Request, body: _CreateBody = Body(...)) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    setattr(request.state, AUDIT_ACCOUNT, body.account_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(422, "name is required")
    rules = _validate_rules(body.rules)
    _refuse_sync(body.account_id, rules)
    now = datetime.utcnow()
    async with get_session() as s:
        await _assert_name_free(s, body.account_id, name)
        row = SmartList(account_id=body.account_id, name=name,
                        rules_json=json.dumps(rules), created_at=now, updated_at=now)
        s.add(row)
        try:
            await s.flush()
        except IntegrityError as e:
            raise HTTPException(409, f"could not save smart list: {repr(e)[:160]}")
        out = _serialize(row)
    log.info("smart_list_created id=%s account=%s name=%s", out["id"], body.account_id, name)
    return out


class _UpdateBody(BaseModel):
    name: str | None = None
    rules: dict | None = None


@router.patch("/admin/smart-lists/{list_id}")
async def update_smart_list(list_id: int, request: Request, body: _UpdateBody = Body(...)) -> dict[str, Any]:
    async with get_session() as s:
        row = await _owned_row(s, list_id)
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
        values: dict[str, Any] = {"updated_at": datetime.utcnow()}
        if body.name is not None:
            nm = body.name.strip()
            if not nm:
                raise HTTPException(422, "name cannot be blank")
            if nm != row.name:
                await _assert_name_free(s, row.account_id, nm, exclude_id=row.id)
            values["name"] = nm
        rules = _rules_of(row) if body.rules is None else _validate_rules(body.rules)
        if row.is_active:
            _refuse_sync(row.account_id, rules)
        else:
            _refuse_rules(row.account_id, rules)
        if body.rules is not None:
            values["rules_json"] = json.dumps(rules)
        res = await s.execute(
            update(SmartList).where(SmartList.id == list_id, _NOT_SYNCING).values(**values))
        if res.rowcount != 1:
            raise HTTPException(409, _LOCKED)
        await s.refresh(row)
        if row.is_active:
            await _queue_sync(s, row.account_id)
        out = _serialize(row)
    if out["is_active"]:
        _wake()
    log.info("smart_list_updated id=%s", list_id)
    return out


@router.delete("/admin/smart-lists/{list_id}")
async def delete_smart_list(list_id: int, request: Request, delete_of_list: bool = Query(False)) -> dict[str, Any]:
    """Delete the segment. `delete_of_list` also deletes the OnlyFans list it
    created: the row becomes a hidden tombstone (state `deleting`, renamed so
    its name is free again) that the worker removes once that OF list is gone."""
    async with get_session() as s:
        row = await _owned_row(s, list_id)
        account_id, of_list_id = row.account_id, row.of_list_id
        setattr(request.state, AUDIT_ACCOUNT, account_id)
        queued = bool(delete_of_list and of_list_id)
        if queued:
            raise_if_refused(delete_list_ungranted(account_id, of_list_id), "delete list",
                             account_id=account_id)
            stmt = (update(SmartList).where(SmartList.id == list_id, _NOT_SYNCING)
                    .values(sync_state=DELETING, is_active=False,
                            name=f"{row.name} (deleting #{list_id})"))
        else:
            stmt = sa_delete(SmartList).where(SmartList.id == list_id, _NOT_SYNCING)
        res = await s.execute(stmt)
        if res.rowcount != 1:
            raise HTTPException(409, _LOCKED)
        if queued:
            await _queue_sync(s, account_id)
    if queued:
        _wake()
    log.info("smart_list_deleted id=%s of_list=%s delete_of_list=%s",
             list_id, of_list_id, queued)
    return {"deleted": list_id, "of_list_delete_queued": queued}


@router.post("/admin/smart-lists/{list_id}/activate")
async def activate_smart_list(list_id: int, request: Request) -> dict[str, Any]:
    from automation_rules_api import ensure_kind_rule
    async with get_session() as s:
        row = await _owned_row(s, list_id)
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
        _refuse_sync(row.account_id, _rules_of(row))
        if not row.is_active:
            cap = _max_active()
            active = (select(func.count()).select_from(SmartList)
                      .where(SmartList.account_id == row.account_id,
                             SmartList.is_active.is_(True))
                      .scalar_subquery())
            res = await s.execute(
                update(SmartList)
                # The quota is checked inside the UPDATE itself, so two activations racing for the last slot cannot both win.
                .where(SmartList.id == list_id, _NOT_SYNCING, active < cap)
                .values(is_active=True, sync_error=None))
            if res.rowcount != 1:
                await s.refresh(row)
                if row.sync_state == "syncing":
                    raise HTTPException(409, _LOCKED)
                raise HTTPException(409, f"a maximum of {cap} smart lists can be active")
            await s.refresh(row)
        await ensure_kind_rule(s, row.account_id, SYNC_KIND, enable=True)
        await _queue_sync(s, row.account_id)
        await s.flush()
        out = _serialize(row)
    _wake()
    log.info("smart_list_activated id=%s", list_id)
    return out


@router.post("/admin/smart-lists/{list_id}/deactivate")
async def deactivate_smart_list(list_id: int, request: Request) -> dict[str, Any]:
    """Stop syncing. The OnlyFans list stays as it is (delete removes it)."""
    async with get_session() as s:
        row = await _owned_row(s, list_id)
        setattr(request.state, AUDIT_ACCOUNT, row.account_id)
        res = await s.execute(
            update(SmartList).where(SmartList.id == list_id, _NOT_SYNCING)
            .values(is_active=False))
        if res.rowcount != 1:
            raise HTTPException(409, _LOCKED)
        await s.refresh(row)
        out = _serialize(row)
    log.info("smart_list_deactivated id=%s", list_id)
    return out


class _PreviewBody(BaseModel):
    account_id: str
    rules: dict | None = None


@router.post("/admin/smart-lists/preview")
async def preview_smart_list(request: Request, body: _PreviewBody = Body(...)) -> dict[str, Any]:
    """Resolve a (possibly unsaved) rules object against the account's fans and
    return the match COUNT plus a small SAMPLE — the segment-builder's live
    counter."""
    assert_account_owned(body.account_id)
    setattr(request.state, AUDIT_ACCOUNT, body.account_id)
    rules = _validate_rules(body.rules)
    _refuse_rules(body.account_id, rules)
    need_snap = uses_subscription_facts(rules)
    fans, used_pushdown = await _load_normalised_fans(body.account_id, rules)
    matched_ids = set(resolve(rules, fans))
    sample = []
    for f in fans:
        if f["fan_id"] in matched_ids:
            sample.append({
                "fan_id": f["fan_id"],
                "name": f["_name"],
                "lifetime_spend_cents": f["lifetime_spend"],
                "last_active_days": None if f["last_active_days"] is None
                                    else round(f["last_active_days"], 1),
                "status": f["status"],
            })
            if len(sample) >= _PREVIEW_SAMPLE:
                break
    total_fans = len(fans)
    if used_pushdown or (not need_snap and sample):
        async with get_session() as s:
            if used_pushdown:
                total_fans = int((await s.execute(
                    select(func.count()).select_from(Fan).where(Fan.account_id == str(body.account_id))
                )).scalar_one())
            if not need_snap and sample:
                snap = await _snapshot(
                    s, body.account_id, datetime.utcnow(),
                    fan_ids=[item["fan_id"] for item in sample],
                )
                for item in sample:
                    st = snap.get(item["fan_id"], (None,))[0]
                    if st is not None:
                        item["status"] = st
    return {"count": len(matched_ids), "total_fans": total_fans, "sample": sample}


@router.get("/admin/smart-lists/{list_id}/resolve")
async def resolve_smart_list(list_id: int) -> dict[str, Any]:
    """Expand a saved list to the current matching fan-id set — the composer
    calls this to turn an include/exclude Smart-List chip into explicit
    userIds/excludedUsers on the send."""
    async with get_session() as s:
        row = await _owned_row(s, list_id)
        account_id = row.account_id
        rules = _rules_of(row)
    _refuse_rules(account_id, rules)
    fan_ids, _, _ = await resolve_fan_ids(account_id, rules)
    return {"list_id": list_id, "account_id": account_id,
            "fan_ids": fan_ids, "count": len(fan_ids)}
