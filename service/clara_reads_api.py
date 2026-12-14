from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import and_, case, func, or_, select, tuple_

from auth import assert_account_owned, get_request_user
from chatters import assert_owner
from db.engine import get_session
from db.models import AiDecision, Employee, Fan, Message, created_at_text, parse_ts
from isotime import iso_z

log = logging.getLogger("of-relay.clara_reads")
router = APIRouter()
PREFIX = "/admin/clara"
BOT_KIND = "full_ai_chat"
CHAT_MAX, CHAT_DEFAULT = 100, 60
DECISIONS_MAX, DECISIONS_DEFAULT = 50, 30
WINDOW_MAX = timedelta(days=7)
WINDOW_DEFAULT = timedelta(hours=24)
WAITING_AFTER = timedelta(minutes=15)
HEALTH_FANS_MAX = 2000
HEALTH_ROWS_MAX = 2000


def _mode() -> str:
    from automations.full_ai_look import MODE
    return MODE


def _scope(account_id: str) -> None:
    assert_owner()
    if not account_id:
        raise HTTPException(status_code=422, detail="account_id is required: one Creator per call")
    assert_account_owned(account_id)


def _window(start: str | None, end: str | None, now: datetime) -> tuple[datetime, datetime]:
    to = parse_ts(end) if end else now
    frm = parse_ts(start) if start else None
    if (end and to is None) or (start and frm is None):
        raise HTTPException(status_code=422, detail="from / to must be dates or times like 2026-12-09 or 2026-12-09T10:00")
    frm = frm or to - WINDOW_DEFAULT
    if frm >= to:
        raise HTTPException(status_code=422, detail="from must be before to")
    if to - frm > WINDOW_MAX:
        raise HTTPException(status_code=422, detail="at most 7 days per call")
    return frm, to


def _load(raw) -> dict:
    try:
        v = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _fan_name(fan) -> str | None:
    if fan is None:
        return None
    return fan.of_display_name or (f"@{fan.of_username}" if fan.of_username else None)


def sender(row, employees: dict[int, str]) -> str:
    if row.direction != "out":
        return "fan"
    if row.automation_kind == BOT_KIND:
        return "bot"
    if row.mass_run_id is not None:
        return "mass"
    if row.automation_kind:
        return f"automation:{row.automation_kind}"
    if row.sent_by_employee_id is not None:
        return f"chatter:{employees.get(int(row.sent_by_employee_id), row.sent_by_employee_id)}"
    return "her team"


async def _employees(s, ids) -> dict[int, str]:
    ids = {int(i) for i in ids if i is not None}
    if not ids:
        return {}
    return {int(i): n for i, n in (await s.execute(
        select(Employee.id, Employee.display_name).where(
            Employee.id.in_(ids), Employee.user_id == get_request_user().id))).all()}


def _before_cursor(before: str | None) -> tuple[datetime | None, int | None]:
    if not before:
        return None, None
    ts_s, sep, id_s = before.partition("|")
    if sep and not ts_s:
        try:
            return None, int(id_s)
        except ValueError:
            raise HTTPException(status_code=422, detail="before must be a date or time") from None
    upto = parse_ts(ts_s)
    if upto is None:
        raise HTTPException(status_code=422, detail="before must be a date or time")
    if not sep:
        return upto, None
    try:
        return upto, int(id_s)
    except ValueError:
        raise HTTPException(status_code=422, detail="before must be a date or time") from None


@router.get(PREFIX + "/fan-chat")
async def fan_chat(account_id: str = Query(""), fan_id: int = Query(...),
                   limit: int = Query(CHAT_DEFAULT, ge=1, le=CHAT_MAX), before: str | None = Query(None)) -> dict:
    _scope(account_id)
    upto, upto_id = _before_cursor(before)
    async with get_session() as s:
        fan = await s.get(Fan, (account_id, int(fan_id)))
        q = (select(created_at_text(), Message.message_id, Message.direction, Message.body, Message.media_count,
                    Message.price_cents, Message.is_tip, Message.purchased_at, Message.is_unsent,
                    Message.automation_kind, Message.mass_run_id, Message.sent_by_employee_id)
             .where(Message.account_id == account_id, Message.fan_id == int(fan_id)))
        if upto is not None and upto_id is not None:
            q = q.where(or_(Message.created_at < upto, and_(Message.created_at == upto, Message.message_id < upto_id)))
        elif upto is not None:
            q = q.where(Message.created_at < upto)
        elif upto_id is not None:
            q = q.where(and_(or_(Message.created_at.is_(None), Message.created_at == ""), Message.message_id < upto_id))
        rows = (await s.execute(q.order_by(Message.created_at.desc(), Message.message_id.desc())
                                .limit(limit + 1))).all()
        more, rows = len(rows) > limit, rows[:limit]
        staff = await _employees(s, (r.sent_by_employee_id for r in rows))
        offers = {int(m): i for i, m in (await s.execute(
            select(AiDecision.id, AiDecision.offer_message_id).where(
                AiDecision.account_id == account_id, AiDecision.fan_id == int(fan_id),
                AiDecision.offer_message_id.in_([r.message_id for r in rows] or [0])))).all() if m is not None}
    messages = []
    for r in reversed(rows):
        m: dict[str, Any] = {"at": iso_z(parse_ts(r.created_at)), "id": r.message_id, "from": sender(r, staff),
                             "text": r.body or ""}
        if r.media_count:
            m["media"] = int(r.media_count)
        if r.price_cents:
            m["price_cents"] = int(r.price_cents)
            m["bought_at"] = iso_z(r.purchased_at) if r.purchased_at else None
        if r.is_tip:
            m["tip"] = True
        if r.is_unsent:
            m["unsent"] = True
        if int(r.message_id) in offers:
            m["decision_id"] = offers[int(r.message_id)]
        messages.append(m)
    log.info("clara read fan-chat rows=%d has_more=%s", len(messages), more)
    return {"account_id": account_id, "fan_id": int(fan_id), "fan_name": _fan_name(fan),
            "spent_cents": _spent(fan), "messages": messages, "hasMore": more,
            "older_before": f"{messages[0]['at'] or ''}|{messages[0]['id']}" if more and messages else None}


def _spent(fan) -> int | None:
    return None if fan is None else int(fan.lifetime_spend_cents or 0)


def not_sent_because(rj: dict) -> str | None:
    script = rj.get("script") if isinstance(rj.get("script"), dict) else {}
    for key in ("stood_down", "cut"):
        v = rj.get(key)
        if isinstance(v, dict) and (v.get("reason") or v.get("check")):
            return f"{key}:{v.get('reason') or v.get('check')}"
    for v in (script.get("silent"), rj.get("floor_reason"), rj.get("dropped_reason")):
        if v:
            return str(v)
    return None


def decision(row, offer_bought_at: datetime | None, fan_name: str | None) -> dict:
    rj = _load(row.reply_json)
    script = rj.get("script") if isinstance(rj.get("script"), dict) else {}
    talk = script.get("talk") if isinstance(script.get("talk"), dict) else {}
    signals = script.get("signals") if isinstance(script.get("signals"), dict) else {}
    out: dict[str, Any] = {
        "id": row.id, "at": iso_z(row.created_at), "fan_id": int(row.fan_id), "fan_name": fan_name,
        "his_message_at": iso_z(row.anchor_created_at) if row.anchor_created_at else None,
        "route": row.route, "status": row.status, "move": script.get("event"), "move_reason": script.get("reason"),
        "he_signalled": sorted(k for k, v in signals.items() if v is True),
        "known_buyer": script.get("buyer") if isinstance(script.get("buyer"), bool) else None,
        "writer": talk.get("writer") or row.writer_model,
    }
    if (why := not_sent_because(rj)) is not None:
        out["not_sent_because"] = why
    if rj.get("offer_dropped"):
        out["offer_dropped"] = rj["offer_dropped"]
    if script.get("decider_no"):
        out["sell_check_said_no"] = script["decider_no"]
    if row.offer_price_cents or talk.get("offered"):
        out["offer"] = {"item": row.offer_item_ref or talk.get("offered"), "price_cents": row.offer_price_cents,
                        "list_cents": row.offer_list_cents, "message_id": row.offer_message_id,
                        "bought_at": iso_z(offer_bought_at) if offer_bought_at else None,
                        "outcome": row.outcome}
    if isinstance(rj.get("paid_card"), dict) and rj["paid_card"].get("status"):
        out["paid_card"] = {k: rj["paid_card"][k] for k in ("status", "reason") if rj["paid_card"].get(k)}
    for k in ("first_landed_s", "turn_ms"):
        if isinstance(rj.get(k), (int, float)):
            out[k] = rj[k]
    errors = [a.get("outcome") for a in rj.get("attempts") or () if isinstance(a, dict) and a.get("outcome") != "ok"]
    if errors:
        out["writer_failures"] = errors
    if row.jev_error:
        out["reader_error"] = str(row.jev_error)[:200]
    return out


_DECISION_COLS = (AiDecision.id, AiDecision.fan_id, AiDecision.created_at, AiDecision.anchor_created_at,
                  AiDecision.route, AiDecision.status, AiDecision.reply_json, AiDecision.writer_model,
                  AiDecision.jev_error, AiDecision.offer_price_cents, AiDecision.offer_list_cents,
                  AiDecision.offer_item_ref, AiDecision.offer_message_id, AiDecision.outcome)


async def _bought(s, account_id: str, rows) -> dict[tuple[int, int], datetime]:
    pairs = {(int(r.fan_id), int(r.offer_message_id)) for r in rows if r.offer_message_id is not None}
    if not pairs:
        return {}
    got = (await s.execute(select(Message.fan_id, Message.message_id, Message.purchased_at).where(
        Message.account_id == account_id, tuple_(Message.fan_id, Message.message_id).in_(sorted(pairs)),
        Message.purchased_at.is_not(None)))).all()
    return {(int(f), int(m)): at for f, m, at in got if at is not None}


@router.get(PREFIX + "/bot-decisions")
async def bot_decisions(account_id: str = Query(""), fan_id: int | None = Query(None),
                        start: str | None = Query(None, alias="from"), end: str | None = Query(None, alias="to"),
                        limit: int = Query(DECISIONS_DEFAULT, ge=1, le=DECISIONS_MAX),
                        offers_only: bool = Query(False)) -> dict:
    _scope(account_id)
    frm, to = _window(start, end, datetime.utcnow())
    where = [AiDecision.account_id == account_id, AiDecision.mode == _mode(),
             AiDecision.created_at >= frm, AiDecision.created_at < to]
    if fan_id is not None:
        where.append(AiDecision.fan_id == int(fan_id))
    if offers_only:
        where.append(AiDecision.offer_price_cents.is_not(None))
    async with get_session() as s:
        rows = (await s.execute(select(*_DECISION_COLS).where(and_(*where))
                                .order_by(AiDecision.created_at.desc()).limit(limit + 1))).all()
        more, rows = len(rows) > limit, rows[:limit]
        fans = {int(f.fan_id): f for f in (await s.execute(select(Fan).where(
            Fan.account_id == account_id, Fan.fan_id.in_({int(r.fan_id) for r in rows} or {0})))).scalars()}
        bought = await _bought(s, account_id, rows)
    out = [decision(r, bought.get((int(r.fan_id), int(r.offer_message_id))) if r.offer_message_id else None,
                    _fan_name(fans.get(int(r.fan_id)))) for r in rows]
    log.info("clara read bot-decisions rows=%d has_more=%s", len(out), more)
    return {"account_id": account_id, "from": iso_z(frm), "to": iso_z(to), "decisions": out, "hasMore": more}


def health(rows, last_in: dict[int, datetime], last_out: dict[int, datetime], now: datetime) -> dict:
    status, why, landed = Counter(), Counter(), []
    holds = handoffs = errors = offers = offers_bought = 0
    for r in rows:
        status[r.status] += 1
        rj = _load(r.reply_json)
        script = rj.get("script") if isinstance(rj.get("script"), dict) else {}
        reason = not_sent_because(rj)
        if r.status != "sent" and reason:
            why[reason] += 1
        silent = str(script.get("silent") or "")
        holds += silent.startswith("run7:hold")
        handoffs += "handoff" in silent or (rj.get("stood_down") or {}).get("reason") == "human"
        errors += (r.status == "failed" or bool(r.jev_error) or (rj.get("cut") or {}).get("check") == "send_error"
                   or any(isinstance(a, dict) and a.get("outcome") == "error" for a in rj.get("attempts") or ()))
        if r.offer_price_cents:
            offers += 1
            offers_bought += r.outcome == "bought"
        if isinstance(rj.get("first_landed_s"), (int, float)):
            landed.append(float(rj["first_landed_s"]))
    waiting = sorted(f for f, at in last_in.items()
                     if now - at >= WAITING_AFTER and (f not in last_out or last_out[f] < at))
    return {"turns": len(rows), "by_status": dict(status), "not_sent_reasons": dict(why.most_common(10)),
            "holds": holds, "handed_to_person": int(handoffs), "errors": int(errors),
            "offers": offers, "offers_marked_bought": offers_bought,
            "median_first_landed_s": round(median(landed), 1) if landed else None,
            "fans_answered": len({int(r.fan_id) for r in rows if r.status == "sent"}),
            "fans_left_waiting": len(waiting), "waiting_fan_ids": waiting[:20]}


@router.get(PREFIX + "/bot-health")
async def bot_health(account_id: str = Query(""), start: str | None = Query(None, alias="from"),
                     end: str | None = Query(None, alias="to")) -> dict:
    _scope(account_id)
    now = datetime.utcnow()
    frm, to = _window(start, end, now)
    async with get_session() as s:
        rows = (await s.execute(select(AiDecision.fan_id, AiDecision.status, AiDecision.reply_json,
                                       AiDecision.jev_error, AiDecision.offer_price_cents, AiDecision.outcome,
                                       AiDecision.created_at)
                                .where(AiDecision.account_id == account_id, AiDecision.mode == _mode(),
                                       AiDecision.created_at >= frm, AiDecision.created_at < to)
                                .order_by(AiDecision.created_at.desc()).limit(HEALTH_ROWS_MAX + 1))).all()
        truncated, rows = len(rows) > HEALTH_ROWS_MAX, rows[:HEALTH_ROWS_MAX]
        fan_ids = sorted({int(r.fan_id) for r in rows})[:HEALTH_FANS_MAX]
        newest = (await s.execute(
            select(Message.fan_id, func.max(case((Message.direction == "in", Message.created_at))),
                   func.max(case((Message.direction == "out", Message.created_at))))
            .where(Message.account_id == account_id, Message.fan_id.in_(fan_ids or [0]),
                   Message.created_at >= frm, Message.created_at < to, Message.is_unsent.is_(False))
            .group_by(Message.fan_id))).all()
    last_in = {int(f): ts for f, i, _ in newest if i and (ts := parse_ts(i))}
    last_out = {int(f): ts for f, _, o in newest if o and (ts := parse_ts(o))}
    out = health(rows, last_in, last_out, min(now, to))
    log.info("clara read bot-health turns=%d truncated=%s", out["turns"], truncated)
    return {"account_id": account_id, "from": iso_z(frm), "to": iso_z(to), **out, "truncated": truncated,
            "covers_from": iso_z(rows[-1].created_at) if truncated else iso_z(frm)}
