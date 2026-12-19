from __future__ import annotations

import functools
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from automations._fan_notes import NOTE_FACT_COLS, is_manual_note, mark_note_unpushed, note_template
from db import account_purge
from db.engine import get_session
from db.models import (
    Account, AccountAiConfig, Employee, Fan, FanProfile, Message, Transaction,
)
from automations.names import fan_address, resolve_fan_name
from auth import assert_account_owned
from attribution_backfill import TRACKED_STATUSES
from geo_timezones import resolve_timezone_for_place
import manual_ppv
import platforms
import relay_hooks
import tx_rollup
from of_coerce import json_list

# Gross-paid, not settled-only: OF holds new PPV pending ~7 days, so settled-only hides a fresh purchase
_NON_REVENUE_STATUSES = ("chargedback", "refunded", "failed")
_REVERSED_STATUSES = ("chargedback", "refunded")


@asynccontextmanager
async def _fan_stub_session(account_id: str, fan_id: int):
    async with account_purge.write_guard(account_id), get_session() as s:
        await s.execute(
            sqlite_insert(Account)
            .values(id=account_id, is_active_default=False)
            .on_conflict_do_nothing(index_elements=["id"])
        )
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=account_id, fan_id=fan_id, source="onlyfans")
            .on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
        )
        yield s, await s.get(Fan, (account_id, fan_id))


log = logging.getLogger("of-relay.fans")

router = APIRouter()


# Cached: the fans LIST serializes through _row_to_dict and a lookup scans the zone tables
_zone_for_place = functools.lru_cache(maxsize=2048)(resolve_timezone_for_place)


def _row_to_dict(f: Fan) -> dict[str, Any]:
    d = {
        "account_id": f.account_id,
        "fan_id": f.fan_id,
        "of_username": f.of_username,
        "of_display_name": f.of_display_name,
        "avatar_url": f.avatar_url,
        "custom_nickname": f.custom_nickname,
        "nickname_for_bot": f.nickname_for_bot,
        "generated_nickname": f.generated_nickname,
        "real_name": f.real_name,
        "his_age": f.his_age,
        "birthday": f.birthday,
        "salary": f.salary,
        "salary_frequency": f.salary_frequency,
        "last_pay_date": f.last_pay_date,
        "home_country": f.home_country,
        "home_city": f.home_city,
        "local_timezone": _zone_for_place(f.home_city, f.home_country),
        "hobbies": f.hobbies,
        "fetishes": f.fetishes,
        "self_description": f.self_description,
        "description": f.description,
        "notes": f.notes,
        "applied_notes": f.applied_notes,
        "applied_notes_at": (
            f.applied_notes_at.isoformat() if f.applied_notes_at else None
        ),
        "tags": json_list(f.tags, coerce=str),
        "lifetime_spend_cents": f.lifetime_spend_cents,
        "subscription_status": f.subscription_status,
        "subscribed_at": f.subscribed_at.isoformat() if f.subscribed_at else None,
        "last_message_received_at": (
            f.last_message_received_at.isoformat() if f.last_message_received_at else None
        ),
        "source": f.source,
        "is_followed": f.is_followed,
        "language": f.language,
        "language_source": f.language_source,
        "occupation": f.occupation,
        "employer": f.employer,
        "relationship_status": f.relationship_status,
        "partner_name": f.partner_name,
        "has_kids": f.has_kids,
        "family_names": _safe_load_obj(f.family_names),
        "pets": _safe_load_array(f.pets),
        "recent_events_timeline": _safe_load_array(f.recent_events_timeline),
        "mood_at_last_message": f.mood_at_last_message,
        "sentiment_trend": f.sentiment_trend,
        "relationship_stage": f.relationship_stage,
        "communication_style": _safe_load_obj(f.communication_style),
        "automation_paused_until": (
            f.automation_paused_until.isoformat() if f.automation_paused_until else None
        ),
        "persona_age_claimed": f.persona_age_claimed,
        "persona_location_claimed": f.persona_location_claimed,
        "persona_job_claimed": f.persona_job_claimed,
        "pic_rating": _pic_rating(f.custom_fields),
        "pic_rating_json": _pic_rating_json(f.custom_fields),
        "profile_last_synced_at": (
            f.profile_last_synced_at.isoformat() if f.profile_last_synced_at else None
        ),
        "grok_facts_updated_at": (
            f.grok_facts_updated_at.isoformat() if f.grok_facts_updated_at else None
        ),
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }
    for extra in relay_hooks.fan_row_fields:
        d.update(extra(f))
    return d


def _pic_rating(raw: str | None) -> dict[str, Any] | None:
    if not raw or ('"_welcome_rate"' not in raw and '"_welcome_opener"' not in raw):
        return None
    from automations import pic_rating

    record = pic_rating.last_rating(_safe_load_obj(raw))
    return pic_rating.rating_view(record) if record is not None else None


_RATE_STATE_KEYS = ("close_reason", "close_at", "rate_asked_at", "reask_at", "rated_at", "discount_due",
                    "discount_at", "discount2_at", "done_at", "done_reason")


def _pic_rating_json(raw: str | None) -> dict[str, Any] | None:
    if not raw or ('"_welcome_rate"' not in raw and '"_welcome_opener"' not in raw):
        return None
    from automations import pic_rating, wcfi_decide

    custom = _safe_load_obj(raw)
    ratings = pic_rating.ratings_of(custom)
    if not ratings:
        return None
    state = {key: {k: st[k] for k in _RATE_STATE_KEYS if k in st}
             for key in (pic_rating.STATE_KEY, wcfi_decide.OPENER_KEY) if isinstance(st := custom.get(key), dict)}
    return {"rating": ratings[0], "history": ratings[1:], "state": state}


def _safe_load_obj(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}


def _with_persona_claims(row: dict[str, Any], f: Fan) -> dict[str, Any]:
    # Both halves use parse_persona_claims (clips each claim), else the drawer shows a long claim as current and struck-through
    from automations._persona import parse_persona_claims, resolved_claims
    return {
        **row,
        "persona_claims": parse_persona_claims(f.persona_claims_json),
        "persona_claims_resolved": resolved_claims(
            f.persona_claims_json,
            age_claimed=f.persona_age_claimed,
            location_claimed=f.persona_location_claimed,
            job_claimed=f.persona_job_claimed),
    }


def _safe_load_array(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
        return v if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


_RELATIONSHIP_STATUSES = frozenset({
    "single", "dating", "engaged", "married",
    "divorced", "widowed", "complicated", "unknown",
})


class FanUpdateBody(BaseModel):
    custom_nickname: str | None = Field(None, description="Set null to clear")
    nickname_for_bot: str | None = None
    custom_nickname_if_empty: str | None = None
    notes: str | None = None
    tags: list[str] | None = None
    real_name: str | None = None
    home_country: str | None = None
    home_city: str | None = None
    his_age: str | None = None
    hobbies: str | None = None
    fetishes: str | None = None
    occupation: str | None = None
    employer: str | None = None
    relationship_status: str | None = None
    partner_name: str | None = None
    has_kids: bool | None = None
    family_names: dict[str, Any] | None = None
    pets: list[Any] | None = None
    mood_at_last_message: str | None = None
    sentiment_trend: str | None = None
    relationship_stage: str | None = None
    communication_style: dict[str, Any] | None = None
    automation_paused_until: datetime | None = None
    persona_age_claimed: str | None = None
    persona_location_claimed: str | None = None
    persona_job_claimed: str | None = None
    profile_last_synced_at: datetime | None = None
    grok_facts_updated_at: datetime | None = None
    language: str | None = None
    birthday: str | None = None
    salary: str | None = None
    salary_frequency: str | None = None
    last_pay_date: str | None = None

    @field_validator("salary")
    @classmethod
    def _check_salary(cls, v: str | None) -> str | None:
        return (v or "").strip()[:64] or None

    @field_validator("salary_frequency")
    @classmethod
    def _check_salary_frequency(cls, v: str | None) -> str | None:
        if not v:
            return None
        if v not in ("weekly", "biweekly", "monthly"):
            raise ValueError("salary_frequency must be weekly, biweekly or monthly")
        return v

    @field_validator("last_pay_date")
    @classmethod
    def _check_last_pay_date(cls, v: str | None) -> str | None:
        if not v:
            return None
        try:
            datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValueError("last_pay_date must be YYYY-MM-DD")
        if len(v) != 10:
            raise ValueError("last_pay_date must be YYYY-MM-DD")
        return v

    @field_validator("birthday")
    @classmethod
    def _check_birthday(cls, v: str | None) -> str | None:
        if not v:
            return None
        try:
            datetime.strptime(f"2000-{v}", "%Y-%m-%d")
        except ValueError:
            raise ValueError("birthday must be MM-DD")
        if len(v) != 5:
            raise ValueError("birthday must be MM-DD")
        return v

    @field_validator("relationship_status")
    @classmethod
    def _check_relationship_status(cls, v: str | None) -> str | None:
        if v is None or v in _RELATIONSHIP_STATUSES:
            return v
        raise ValueError(
            f"relationship_status must be one of {sorted(_RELATIONSHIP_STATUSES)}"
        )

    @field_validator("language")
    @classmethod
    def _check_language(cls, v: str | None) -> str | None:
        if not v:
            return None
        from automations._language import norm_lang
        code = norm_lang(v)
        if not code:
            raise ValueError(f"language {v!r} is not a supported ISO 639-1 code")
        return code




async def load_fan_identities(account_id: str, fan_ids: set[int]) -> dict[int, dict[str, Any]]:
    if not fan_ids:
        return {}
    import read_cache
    tables = ("fans.identity",)
    out: dict[int, dict[str, Any]] = {}
    missing: list[int] = []
    stamps: dict[int, tuple] = {}
    for raw_fid in fan_ids:
        fid = int(raw_fid)
        ckey = ("fan_identity", account_id, fid)
        hit, cached = read_cache.get(tables, ckey, account_id=account_id, fan_id=fid)
        if hit:
            if cached is not None:
                out[fid] = dict(cached)
        else:
            stamps[fid] = read_cache.stamp(tables, account_id=account_id, fan_id=fid)
            missing.append(fid)
    if not missing:
        return out
    async with get_session() as s:
        rows = (await s.execute(
            select(
                Fan.fan_id, Fan.of_username, Fan.of_display_name,
                Fan.avatar_url, Fan.custom_nickname,
            )
            .where(Fan.account_id == account_id, Fan.fan_id.in_(missing))
        )).all()
    fetched: dict[int, dict[str, Any]] = {}
    for fid, uname, dname, avatar, nickname in rows:
        if not (dname or uname):
            continue
        fetched[int(fid)] = {
            "id": int(fid),
            "name": dname,
            "username": uname,
            "avatar": avatar,
            "customNickname": nickname,
        }
    for fid in missing:
        val = fetched.get(fid)
        read_cache.store(
            tables,
            ("fan_identity", account_id, fid),
            dict(val) if val is not None else None,
            stamps[fid],
            account_id=account_id,
            fan_id=fid,
        )
        if val is not None:
            out[fid] = val
    return out


# Route order: literal-third-segment routes before /{fan_id}, else "by-ids" fails int parsing and returns 422
@router.get("/admin/fans/{account_id}/by-ids")
async def fans_by_ids(
    account_id: str,
    ids: str = Query("", description="Comma-separated fan ids (max 200)"),
) -> dict[str, Any]:
    """Bulk identity lookup against our LOCAL SQLite `fans` table.

    Returns `{fans: {fan_id_str: {id, name, username, avatar}}}` for every id
    we have a row for. Missing ids are omitted; the caller decides whether
    to back-fill from OF /users/list (paying the upstream cost) or accept
    the gap. Avatars come from the WS transcoder, which writes them
    whenever a message lands — covers anyone the model has talked to.

    Used by the chat-list enrichment to instantly paint names+avatars
    from local data instead of firing 8 parallel /users/list batches on
    every chats refetch. Cap at 200 ids per call to keep the IN-clause
    scan cheap on the (account_id, fan_id) composite primary key."""
    assert_account_owned(account_id)
    parsed: list[int] = []
    for chunk in ids.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            parsed.append(int(chunk))
        except ValueError:
            continue
    if not parsed:
        return {"fans": {}}
    identities = await load_fan_identities(account_id, set(parsed[:200]))
    return {"fans": {str(fid): ident for fid, ident in identities.items()}}


_PARTLY_REFUNDED = Transaction.raw_json.like('%"partialRefunds"%')


def refund_adjusted_cents():
    raw = case((func.json_valid(Transaction.raw_json), Transaction.raw_json), else_="{}")
    refunds = func.json_each(raw, "$.partialRefunds").table_valued("value")
    refunded = select(func.coalesce(func.sum(refunds.c.value), 0)).scalar_subquery()
    return case((_PARTLY_REFUNDED, func.max(0, Transaction.amount_cents - refunded)), else_=Transaction.amount_cents)


async def ledger_spend_cents(s: AsyncSession, account_id: str, fan_ids: list[int],
                             platform_totals: dict[int, int | None]) -> dict[int, int | None]:
    tracked = Transaction.status.in_(TRACKED_STATUSES)
    adjusted = or_(_PARTLY_REFUNDED, Transaction.status.in_(_REVERSED_STATUSES))
    rows = (await s.execute(
        select(Transaction.fan_id, func.sum(case((tracked, refund_adjusted_cents()))),
               func.max(case((adjusted, 1), else_=0)))
        .where(Transaction.account_id == account_id, Transaction.fan_id.in_(fan_ids))
        .group_by(Transaction.fan_id)
    )).all()
    banked = {fid: (cents, bool(adj)) for fid, cents, adj in rows}
    out: dict[int, int | None] = {}
    for fid in fan_ids:
        cents, adj = banked.get(fid, (None, False))
        if adj:
            out[fid] = int(cents) if cents is not None else (0 if platform_totals.get(fid) is not None else None)
            continue
        known = [int(c) for c in (cents, platform_totals.get(fid)) if c is not None]
        out[fid] = max(known) if known else None
    return out


def _empty_spend_entry(spend_cents: int | None = 0) -> dict[str, Any]:
    return {
        "spend_cents": spend_cents,
        "last_purchase_at": None,
        "subscription_status": None,
        "expired_at": None,
        "ppv_sent": 0,
        "ppv_bought": 0,
        "ppv_highest_cents": None,
        "ppv_lowest_cents": None,
    }


@router.get("/admin/fans/{account_id}/spend-batch")
async def fans_spend_batch(
    account_id: str,
    ids: str = Query("", description="Comma-separated fan ids"),
) -> dict[str, Any]:
    """Bulk spend lookup for ChatList row chips.

    Returns spend (lifetime_spend_cents, or a non-USD Creator's ledger sum in `currency`) + last_purchase_at
    per fan, keyed by fan_id (string). Missing fans are omitted (the chips treat absence as $0 / no purchase).
    Caps at 200 ids per call so the index scan
    on (account_id, fan_id) stays cheap."""
    assert_account_owned(account_id)
    parsed: list[int] = []
    for chunk in ids.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            parsed.append(int(chunk))
        except ValueError:
            continue
    parsed = parsed[:200]

    out: dict[str, dict[str, Any]] = {}
    levels = bool(parsed) and manual_ppv.levels_enabled()
    emp = await manual_ppv.automation_emp() if levels else None
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        if not parsed:
            return {"spend": {}, "currency": currency}
        rows = (await s.execute(
            select(
                Fan.fan_id,
                Fan.lifetime_spend_cents,
                Fan.subscription_status,
                Fan.subscription_expires_at,
            )
            .where(Fan.account_id == account_id, Fan.fan_id.in_(parsed))
        )).all()
        ledger: dict[int, int | None] | None = None
        if platforms.for_account(account_id).spend_from_ledger:
            ledger = await ledger_spend_cents(s, account_id, parsed, {})
        for fid, cents, sub_status, sub_expires in rows:
            out[str(fid)] = {
                **_empty_spend_entry(),
                "spend_cents": ledger[int(fid)] if ledger is not None else int(cents or 0),
                "subscription_status": sub_status,
                "expired_at": sub_expires.isoformat() if sub_expires else None,
            }

        ledger_spend = currency not in (None, tx_rollup.USD)
        for fid, ts, cents in (await s.execute(
            select(Transaction.fan_id, func.max(Transaction.occurred_at), func.sum(Transaction.amount_cents))
            .where(
                Transaction.account_id == account_id,
                Transaction.fan_id.in_(parsed),
                Transaction.amount_cents > 0,
                Transaction.status.notin_(_NON_REVENUE_STATUSES),
            )
            .group_by(Transaction.fan_id)
        )).all():
            if fid is None:
                continue
            entry = out.setdefault(str(fid), _empty_spend_entry(ledger.get(int(fid)) if ledger is not None else 0))
            entry["last_purchase_at"] = ts.isoformat() if ts else None
            if ledger_spend:
                entry["spend_cents"] = int(cents or 0)

        for fid, st in (await manual_ppv.manual_ppv_stats(s, account_id, parsed, emp) if levels else {}).items():
            out.setdefault(str(fid), _empty_spend_entry(None)).update(
                ppv_sent=st.sent, ppv_bought=st.bought,
                ppv_highest_cents=st.highest_cents, ppv_lowest_cents=st.lowest_cents,
            )

    return {"spend": out, "currency": currency}



@router.get("/admin/fans/{account_id}/{fan_id}")
async def get_fan(account_id: str, fan_id: int) -> dict[str, Any]:
    """Return the fan row. Creates an empty stub on first access so the
    drawer always has a row to edit — avoids 404-then-create dance from
    the UI."""
    assert_account_owned(account_id)
    import copy
    import read_cache
    aid, fid = str(account_id), int(fan_id)
    tables = ("fans", "fan_profiles", "transactions.core", "account_ai_config")
    ckey = ("get_fan", aid, fid)
    hit_cached, cached = read_cache.get(tables, ckey, account_id=aid, fan_id=fid)
    if hit_cached:
        return copy.deepcopy(cached)
    st = read_cache.stamp(tables, account_id=aid, fan_id=fid)
    tx_sub = _ledger_net_select(account_id, [fan_id]).subquery()
    async with get_session() as s:
        hit = (await s.execute(
            select(Fan, FanProfile, tx_sub.c.total_net, tx_sub.c.tx_cnt, tx_sub.c.priced_cnt)
            .outerjoin(FanProfile, (FanProfile.account_id == Fan.account_id) & (FanProfile.fan_id == Fan.fan_id))
            .outerjoin(tx_sub, tx_sub.c.fan_id == Fan.fan_id)
            .where(Fan.account_id == account_id, Fan.fan_id == fan_id)
        )).first()
        if hit is not None:
            f, prof, total_net, tx_cnt, priced_cnt = hit
            net = None if tx_cnt is None or tx_cnt != priced_cnt else int(total_net or 0)
            out = await _fan_with_profile_loaded(s, f, prof, net)
            read_cache.store(tables, ckey, copy.deepcopy(out), st, account_id=aid, fan_id=fid)
            return out
    async with _fan_stub_session(account_id, fan_id) as (s, f):
        return await _fan_with_profile(s, f)


async def _script_name(s: AsyncSession, f: Fan) -> str:
    return resolve_fan_name(f) or fan_address(await s.get(AccountAiConfig, f.account_id))


async def ledger_net_cents(s: AsyncSession, account_id: str, fan_id: int) -> int | None:
    return (await ledger_net_by_fan(s, account_id, [fan_id])).get(fan_id)


def _ledger_net_select(account_id: str, fan_ids: list[int]):
    return (
        select(
            Transaction.fan_id.label("fan_id"),
            func.sum(Transaction.net_cents).label("total_net"),
            func.count().label("tx_cnt"),
            func.count(Transaction.net_cents).label("priced_cnt"),
        )
        .where(
            Transaction.account_id == account_id,
            Transaction.fan_id.in_(fan_ids),
            Transaction.status.in_(TRACKED_STATUSES),
        )
        .group_by(Transaction.fan_id)
    )


async def ledger_net_by_fan(s: AsyncSession, account_id: str, fan_ids: list[int]) -> dict[int, int | None]:
    if not fan_ids:
        return {}
    rows = (await s.execute(_ledger_net_select(account_id, fan_ids))).all()
    return {int(fid): None if n != priced else int(total or 0) for fid, total, n, priced in rows}


async def _fan_with_profile_loaded(
    s: AsyncSession, f: Fan, prof: "FanProfile | None", net_cents: int | None,
) -> dict[str, Any]:
    row = _with_persona_claims(_row_to_dict(f), f)
    row["script_name"] = await _script_name(s, f)
    row["lifetime_net_cents"] = net_cents
    row["profile"] = _profile_block(prof, f.lifetime_spend_cents or 0)
    return row


async def _fan_with_profile(s: AsyncSession, f: Fan) -> dict[str, Any]:
    net = await ledger_net_cents(s, f.account_id, f.fan_id)
    prof = await s.get(FanProfile, (f.account_id, f.fan_id))
    return await _fan_with_profile_loaded(s, f, prof, net)


def _profile_block(prof: "FanProfile | None", lifetime_spend_cents: int) -> dict[str, Any]:
    from automations._common import build_rich_note
    if prof is None:
        return {"rich_note": "", "short_bio": None, "nickname": None,
                "q": [], "tease": [], "last_generated_at": None}
    return {
        "rich_note": build_rich_note(prof.bullet_points, prof.short_bio or "", lifetime_spend_cents),
        "short_bio": prof.short_bio,
        "nickname": prof.nickname,
        "q": [x for x in (prof.q1, prof.q2, prof.q3) if x],
        "tease": [x for x in (prof.tease1, prof.tease2, prof.tease3) if x],
        "last_generated_at": prof.last_generated_at.isoformat() if prof.last_generated_at else None,
    }


@router.get("/admin/fans/{account_id}/{fan_id}/ppv-history")
async def fan_ppv_history(
    account_id: str,
    fan_id: int,
    limit: int = Query(12, ge=1, le=200),
) -> dict[str, Any]:
    """Recent PPV unlocks by this fan — powers the spend chart in the
    fan drawer (max/avg + per-purchase price points).

    Source: the `transactions` ledger (NOT the `messages` table). The
    messages table only carries rows from after we started watching the
    account; the transactions ledger is backfilled by the Phase F
    payouts ingest, so it has historical purchases too — without it,
    long-tenure fans look empty in the chart.

    Filter: `kind='ppv_message'`, `amount_cents > 0`, and status NOT IN
    the non-revenue set (chargeback/refund/failed). We show gross-paid,
    NOT settled-only: OF holds new PPV payments in a ~7-day pending payout
    window, so a `status='cleared'`-only filter would hide a just-bought
    PPV from the chart for days. Tips are kind='tip' and so are excluded
    by the filter. Ordered newest first via the (account_id, fan_id,
    occurred_at) partial index, then reversed so the response is
    chronological (oldest → newest) — the chart reads left to right."""
    assert_account_owned(account_id)
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        if currency is None:
            return {
                "items": [],
                "summary": dict.fromkeys((
                    "count", "max_cents", "avg_cents", "tips_cents", "tips_count",
                    "messages_cents", "posts_cents", "total_cents",
                ), 0) | {"last": None, "highest": None},
                "currency": None,
            }
        rows = (await s.execute(
            select(
                Transaction.id,
                Transaction.message_id,
                Transaction.amount_cents,
                Transaction.net_cents,
                Transaction.fee_cents,
                Transaction.vat_cents,
                Transaction.occurred_at,
                Message.created_at.label("sent_at"),
                Message.sent_by_employee_id,
                Employee.display_name.label("employee_name"),
                Employee.color.label("employee_color"),
            )
            .select_from(Transaction)
            .outerjoin(
                Message,
                (Message.account_id == Transaction.account_id)
                & (Message.fan_id == Transaction.fan_id)
                & (Message.message_id == Transaction.message_id),
            )
            .outerjoin(Employee, Employee.id == Message.sent_by_employee_id)
            .where(
                Transaction.account_id == account_id,
                Transaction.fan_id == fan_id,
                Transaction.kind == "ppv_message",
                Transaction.currency == currency,
                Transaction.amount_cents > 0,
                Transaction.status.notin_(_NON_REVENUE_STATUSES),
            )
            .order_by(Transaction.occurred_at.desc())
            .limit(limit)
        )).all()

    items = [
        {
            "transaction_id": int(r.id),
            "message_id": int(r.message_id) if r.message_id is not None else None,
            "price_cents": int(r.amount_cents or 0),
            "net_cents": int(r.net_cents) if r.net_cents is not None else None,
            "fee_cents": int(r.fee_cents) if r.fee_cents is not None else None,
            "vat_cents": int(r.vat_cents) if r.vat_cents is not None else None,
            "purchased_at": r.occurred_at.isoformat() if r.occurred_at else None,
            "sent_at": r.sent_at.isoformat() if r.sent_at else (
                r.occurred_at.isoformat() if r.occurred_at else None
            ),
            "sent_by_employee_id": (
                int(r.sent_by_employee_id) if r.sent_by_employee_id is not None else None
            ),
            "employee_name": r.employee_name,
            "employee_color": r.employee_color,
        }
        for r in reversed(rows)
    ]
    revenue = (
        Transaction.account_id == account_id,
        Transaction.fan_id == fan_id,
        Transaction.currency == currency,
        Transaction.amount_cents > 0,
        Transaction.status.notin_(_NON_REVENUE_STATUSES),
    )
    async with get_session() as s2:
        breakdown_rows = (await s2.execute(
            select(Transaction.kind, func.sum(Transaction.amount_cents), func.count(),
                   func.max(Transaction.amount_cents))
            .where(*revenue)
            .group_by(Transaction.kind)
        )).all()
        last_row = (await s2.execute(
            select(Transaction.kind, Transaction.amount_cents, Transaction.occurred_at)
            .where(*revenue)
            .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
            .limit(1)
        )).first()
        highest_row = (await s2.execute(
            select(Transaction.kind, Transaction.amount_cents, Transaction.occurred_at)
            .where(*revenue)
            .order_by(Transaction.amount_cents.desc(), Transaction.occurred_at.desc())
            .limit(1)
        )).first()
    tips_cents = tips_count = messages_cents = ppv_count = ppv_max = posts_cents = 0
    total_cents = 0
    for kind, total, n, top in breakdown_rows:
        cents = int(total or 0)
        total_cents += cents
        if kind in ("tip", "tip_post", "tip_stream"):
            tips_cents += cents
            tips_count += int(n)
        elif kind == "ppv_message":
            messages_cents = cents
            ppv_count = int(n)
            ppv_max = int(top or 0)
        elif kind == "ppv_post":
            posts_cents += cents

    def _spend(r: Any) -> dict[str, Any] | None:
        if r is None:
            return None
        return {"kind": r.kind, "cents": int(r.amount_cents),
                "at": r.occurred_at.isoformat() if r.occurred_at else None}

    summary = {
        "count": ppv_count,
        "max_cents": ppv_max,
        "avg_cents": messages_cents // ppv_count if ppv_count else 0,
        "tips_cents": tips_cents,
        "tips_count": tips_count,
        "messages_cents": messages_cents,
        "posts_cents": posts_cents,
        "total_cents": total_cents,
        "last": _spend(last_row),
        "highest": _spend(highest_row),
    }
    return {"items": items, "summary": summary, "currency": currency}


@router.patch("/admin/fans/{account_id}/{fan_id}")
async def update_fan(
    account_id: str, fan_id: int, body: FanUpdateBody = Body(...),
) -> dict[str, Any]:
    """Partial update. Only fields explicitly present in the body are
    written; null is a deliberate clear, omission is "leave alone"."""
    assert_account_owned(account_id)
    payload = body.model_dump(exclude_unset=True)
    async with get_session() as s:
        f = await s.get(Fan, (account_id, fan_id))
        if f is not None:
            return await _apply_fan_update(s, f, payload)
    async with _fan_stub_session(account_id, fan_id) as (s, f):
        return await _apply_fan_update(s, f, payload)


async def _apply_fan_update(s: AsyncSession, f: Fan, payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(payload)
    copy_nick = (payload.pop("custom_nickname_if_empty", None) or "").strip()
    if "nickname_for_bot" in payload:
        bot = (payload["nickname_for_bot"] or "").strip() or None
        payload = {**payload, "nickname_for_bot": bot}
    before = {k: getattr(f, k) for k in NOTE_FACT_COLS}
    for k, v in payload.items():
        if k == "tags":
            f.tags = json.dumps(v or [])
        elif k == "family_names":
            f.family_names = json.dumps(v or {})
        elif k == "communication_style":
            f.communication_style = json.dumps(v or {})
        elif k == "pets":
            f.pets = json.dumps(v or [])
        # Operator-set language is authoritative: mark manual so gen_info never overwrites it
        elif k == "language":
            f.language = v or None
            f.language_source = "manual" if v else None
        else:
            setattr(f, k, v)
    if "notes" in payload and (f.notes or "").strip() != (f.applied_notes or "").strip() and (
            (template := await note_template(f.account_id, s)) is None
            or is_manual_note(f.notes, f.applied_notes, template)):
        f.applied_notes = None
        f.applied_notes_at = None
    f.updated_at = datetime.utcnow()
    if copy_nick and "custom_nickname" not in payload:
        await s.flush()
        await s.execute(update(Fan).where(
            Fan.account_id == f.account_id, Fan.fan_id == f.fan_id,
            func.coalesce(func.trim(Fan.custom_nickname), "") == "",
        ).values(custom_nickname=copy_nick))
    await mark_note_unpushed(s, f.account_id, f.fan_id, [k for k, v in before.items() if getattr(f, k) != v])
    await s.commit()
    await s.refresh(f)
    row = _with_persona_claims(_row_to_dict(f), f)
    row["script_name"] = await _script_name(s, f)
    row["lifetime_net_cents"] = await ledger_net_cents(s, f.account_id, f.fan_id)
    return row
