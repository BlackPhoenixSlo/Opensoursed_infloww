from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from db.engine import get_session
from db.models import Message
from jsonsafe import load_dict

from . import coach, engine, meter, reader
from .features import Line, read_turn

MAX_LINES = 160
MAX_TURNS = 20
TEXT_MAX = 400
RECENT_DAYS = 90


def from_queue(m: Message) -> bool:
    return "isFromQueue" in (m.raw_json or "") and load_dict(m.raw_json).get("isFromQueue") is True


async def recent_fans(account_id: str, limit: int = 30) -> list[dict]:
    since = datetime.utcnow() - timedelta(days=RECENT_DAYS)
    async with get_session() as s:
        base = (select(Message.fan_id, func.max(Message.created_at), func.count())
                .where(Message.account_id == account_id, Message.is_tip.is_(False), Message.mass_run_id.is_(None)))
        rows = (await s.execute(
            base.where(Message.created_at >= since)
            .group_by(Message.fan_id).order_by(func.max(Message.created_at).desc()).limit(limit))).all()
        if not rows:
            rows = (await s.execute(
                base.group_by(Message.fan_id).order_by(func.max(Message.created_at).desc()).limit(limit))).all()
        names = dict((await s.execute(
            select(Message.fan_id, func.max(Message.sender_name))
            .where(Message.account_id == account_id, Message.direction == "in",
                   Message.fan_id.in_([r[0] for r in rows] or [-1]))
            .group_by(Message.fan_id))).all())
    return [{"fan_id": str(f), "name": names.get(f) or f"Fan {str(f)[-4:]}", "last_at": t.isoformat() + "Z" if t else None,
             "lines": n} for f, t, n in rows]


async def _load(account_id: str, fan_id: int) -> tuple[list[dict], dict]:
    async with get_session() as s:
        rows = list((await s.execute(
            select(Message).where(Message.account_id == account_id, Message.fan_id == fan_id,
                                  Message.is_unsent.is_(False), Message.is_tip.is_(False))
            .order_by(Message.message_id.desc()).limit(MAX_LINES))).scalars())[::-1]
        first = rows[0].message_id if rows else 0
        before = (await s.execute(
            select(func.count(), func.coalesce(func.sum(Message.price_cents), 0))
            .where(Message.account_id == account_id, Message.fan_id == fan_id, Message.message_id < first,
                   Message.direction == "out", Message.price_cents > 0,
                   (Message.is_paid.is_(True)) | (Message.purchased_at.is_not(None))))).one()
    lines = []
    for m in rows:
        if m.mass_run_id is not None or from_queue(m):
            continue
        text = (m.body or "").strip()[:TEXT_MAX]
        if not text and not m.price_cents and not m.media_count:
            continue
        lines.append({"id": m.message_id, "side": "trainee" if m.direction == "out" else "fan", "text": text,
                      "price_cents": m.price_cents or 0, "media": [],
                      "bought": bool(m.price_cents) and bool(m.is_paid or m.purchased_at)})
    return lines, {"spent_cents": int(before[1] or 0), "bought_before": bool(before[0])}


def _groups(lines: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    for ln in lines:
        if out and out[-1][0]["side"] == ln["side"]:
            out[-1].append(ln)
        else:
            out.append([ln])
    return out


async def review(account_id: str, fan_id: int, persona: dict) -> dict | None:
    lines, history = await _load(account_id, fan_id)
    if not any(ln["side"] == "trainee" for ln in lines) or not any(ln["side"] == "fan" for ln in lines):
        return None
    st = engine.init_state("big_spender", "open", None, seed=1)
    meter.init(st, history)
    st["log"], turn, hist, earlier = [], 0, [], []
    for g in _groups(lines):
        if g[0]["side"] == "fan":
            for ln in g:
                ln["turn"] = turn
            meter.observe_fan(st, [ln["text"] for ln in g])
            hist += g
            continue
        if turn >= MAX_TURNS:
            break
        turn += 1
        fan_last = "\n".join(ln["text"] for ln in (hist[-3:] if hist else []) if ln["side"] == "fan")
        t = read_turn([Line(ln["id"], ln["text"], ln["price_cents"], [f"m{ln['id']}"] if ln["price_cents"] else [], None)
                       for ln in g], earlier, fan_last)
        facts = await reader.read(hist, g, redact_prompt=True)
        meter.observe_her_turn(st, facts if facts is not None else reader.facts_from_turn(t))
        st["turn"] = turn
        st["log"].append({"turn": turn, "ids": [ln["id"] for ln in g], "after": {"readiness": meter.readiness(st)},
                          "bars": meter.bars(st), "why_meter": meter.why(st)})
        for ln in g:
            ln["turn"] = turn
            if ln["price_cents"]:
                meter.observe_set(st, ln["bought"])
        earlier += [ln["text"] for ln in g]
        hist += g
    used = [ln for ln in lines if "turn" in ln]
    points = coach.turning_points(st, used)
    for p in points:
        if p["kind"] == "drop":
            p["better"] = await coach.better_reply(st, persona, used, p, redact_prompt=True)
    sets = [ln for ln in used if ln["side"] == "trainee" and ln["price_cents"]]
    return {"mood_line": coach.mood_line(st), "turning_points": points, "real": None,
            "money": {"you_cents": sum(ln["price_cents"] for ln in sets if ln["bought"]), "budget_cents": 0},
            "sets_sent": len(sets), "sets_bought": sum(1 for ln in sets if ln["bought"]), "turns_read": turn,
            "lines_read": len(used)}
