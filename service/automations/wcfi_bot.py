from __future__ import annotations

import logging
import random
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

import send_ops
from db.engine import get_session
from db.models import Fan, Message, WelcomeSent
from jsonsafe import load_dict

from . import pic_rating, wcfi_decide, wcfi_offers, wcfi_rate
from .fan_state import fan_state

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.bot")

STATE_KEY = wcfi_decide.OPENER_KEY
BOT, NORMAL = "bot_rate", "normal"
ARMS = (BOT, NORMAL)
ASKED = "asked"
JOKE_LINE = (
    "- your first reply to him joked \"im a bot\" and dared him to send a pic for you to rate. if bots come "
    "up, keep it a playful tease (\"a bot couldnt flirt this good\"); never seriously say you are AI, never "
    "explain it.\n")
_SENTENCE = re.compile(r"[^.!?;\n]+")
_NO = re.compile(r"\b(?:never|not|no|don'?t|do not|must not|mustn'?t|cannot|can'?t|won'?t|shouldn'?t|should not|"
                 r"avoid|under no circumstances)\b", re.I)
_TELL = re.compile(r"\b(?:reveal|admit|say|said|tell|disclos|confess|mention|acknowledg|let on|own up|confirm|"
                   r"hint|expos|give away)\w*", re.I)
_BREAK = re.compile(r"\bbreak\w* (?:the |your )?character\b", re.I)
_SELF = re.compile(r"\b(?:ai|a\.i|bots?|robots?|chat ?bots?|automat\w*|artificial intelligence|language models?|"
                   r"llms?|virtual assistants?|assistants?|non-?human|not (?:a )?(?:real|human))\b", re.I)
_DENY = re.compile(rf"\bdeny\w*\b.{{0,60}}{_SELF.pattern}|\b(?:you are|you'?re) (?:not|never) (?:an? )?"
                   r"(?:ai|bot|chat ?bot|robot|assistant)\b|\b(?:always|must|insist)\b.{0,40}\b(?:say|claim|insist|"
                   r"act|pretend)\w*\b.{0,30}\b(?:human|real (?:person|girl|woman))\b", re.I)


_ENT = (r"(?:(?:ro|chat ?)?bots?|ai|a\.i\.?|chat ?gpt|gpt|automated|automation|artificial|machine|fake|human|"
        r"real(?: (?:person|girl|woman|human))?|(?:an? )?actual (?:person|girl|human))")
_FILL = r"(?:\s+(?:a|an|the|just|even|really|actually|some|some kind of|fucking|fkn))*"
_END = (r"(?=\s*(?:$|[?!.,;:)]|[\U0001F300-\U0001FAFF\u2600-\u27BF]"
        r"|(?:or|lol|lmao|haha\w*|right|tho|though|huh|fr|rn|arent|aren'?t)\b))")
_ASK_BOT = re.compile(
    rf"\b(?:are|r)\s+(?:you|u|ya){_FILL}\s+{_ENT}{_END}"
    rf"|\b(?:you|u|ya|ur|youre|you'?re){_FILL}\s+{_ENT}{_END}"
    rf"|\b(?:is\s+)?this{_FILL}\s+{_ENT}{_END}"
    rf"|\b(?:am i|r i|are we)?\s*(?:talking|chatting|texting|speaking)\s+(?:to|with){_FILL}\s+{_ENT}{_END}"
    r"|\bis\s+this\s+(?:really\s+|actually\s+|even\s+)?(?:you|u)\s*(?:$|\?|or\b)"
    rf"|\bis\s+it\s+(?:an?\s+)?{_ENT}\s+or\s+(?:you|u)\b"
    r"|^\s*(?:an?\s+)?(?:(?:ro|chat ?)?bots?|ai|a\.i\.?|chat ?gpt|automated)\s*\?+\s*$", re.I | re.M)


def his_turn(c) -> list[tuple[str, str]]:
    end = getattr(c, "handoff_index", None)
    return list(c.messages) if end is None else list(c.messages[:end + 1])


def asks_if_bot(messages) -> bool:
    turn: list[str] = []
    for d, text in reversed(list(messages)):
        if d != "in":
            break
        turn.append(text or "")
    return bool(_ASK_BOT.search("\n".join(reversed(turn)).replace("\u2019", "'")))


def forbids_ai(*texts: str | None) -> bool:
    for text in texts:
        normalized = re.sub(r"\ba\.i\b", "AI", text or "", flags=re.I)
        for m in _SENTENCE.finditer(normalized):
            line = m.group(0)
            if _DENY.search(line) or (_NO.search(line) and (
                    _BREAK.search(line) or (_TELL.search(line) and _SELF.search(line)))):
                return True
    return False


def arm_for(fan_id: int, pct: int) -> str:
    return BOT if random.Random(f"bot-opener:{int(fan_id)}").random() * 100 < pct else NORMAL


def state_of(f) -> dict:
    return fan_state(f, STATE_KEY)


def joked(f) -> bool:
    st = state_of(f)
    return st.get("arm") == BOT and bool(st.get("sent_at"))


def pending(f) -> bool:
    st = state_of(f)
    return st.get("arm") in ARMS and not st.get("sent_at") and not st.get("done_at")


async def eligible(f, messages, now: datetime, *, welcome_recorded: bool | None = None) -> bool:
    if state_of(f).get("arm") or int(getattr(f, "turn_counter", 0) or 0):
        return False
    if wcfi_decide.fan_turns(d for d, _ in messages) != 1:
        return False
    return (await welcomed(str(f.account_id), f, now)) if welcome_recorded is None else welcome_recorded


async def welcomed(account_id: str, f, now: datetime) -> bool:
    async with get_session() as s:
        ws = await s.get(WelcomeSent, (str(account_id), int(f.fan_id)))
    if ws is None or ws.sent_at is None or ws.sent_at > now:
        return False
    sub = getattr(f, "subscribed_at", None)
    return sub is None or ws.sent_at >= sub


async def arm_of(t: _Turn, *, welcome_recorded: bool | None = None) -> str | None:
    return (await pick(t, welcome_recorded=welcome_recorded))[0]


async def pick(t: _Turn, *, welcome_recorded: bool | None = None) -> tuple[str | None, str | None]:
    cfg = t.cfg
    if t.c.rate is not None or t.f.gather_close_at is not None:
        return None, None
    st = state_of(t.f)
    if st.get("arm") == BOT and pending(t.f):
        legacy_without_ledger = not st.get("lines") and not send_ops.cells()
        if not (cfg.bot_on or cfg.rate_keys and st.get("trigger") == ASKED) or cfg.bot_blocked or legacy_without_ledger:
            return None, None
        return BOT, None
    rated = pic_rating.is_rated(t.f)
    if not joked(t.f) and not rated and asks_if_bot(his_turn(t.c)):
        arm = BOT
    elif not cfg.bot_on or rated or not await eligible(
            t.f, t.c.messages, t.now, welcome_recorded=welcome_recorded):
        return None, None
    else:
        arm = arm_for(t.c.fan_id, cfg.settings.bot_opener_pct)
    if arm == BOT and cfg.bot_blocked:
        log.info("welcome bot opener blocked, the persona or guardrail forbids admitting AI account=%s fan=%s",
                 cfg.account_id, t.c.fan_id)
        return None, "blocked"
    if arm == BOT and not cfg.rate_keys:
        return None, "no_keys"
    return arm, None


async def assign(t: _Turn, anchor: str) -> str:
    if state_of(t.f).get("arm") == t.arm:
        return state_of(t.f).get("anchor") or anchor
    if not t.cfg.dry_run:
        patch = {"arm": t.arm, "at": t.now.isoformat(), "anchor": anchor}
        if t.arm == BOT:
            patch["lines"] = list(t.cfg.settings.bot_opener_lines)
            patch["trigger"] = ASKED if asks_if_bot(his_turn(t.c)) else "arm"
            patch |= {"sent_at": None, "msg_ids": None, "done_at": None}
        await wcfi_rate.save(t, patch, STATE_KEY)
    return anchor


async def delivered(t: _Turn) -> None:
    await wcfi_rate.save(t, {"sent_at": pic_rating.now_iso(), "msg_ids": sorted(str(m) for m in t.sent_ids), "lines": None},
                         STATE_KEY)


def lane_open(f: Fan | None) -> bool:
    st = state_of(f)
    return bool(f is not None and f.gather_close_at is None and st.get("arm") == BOT
                and st.get("sent_at") and not st.get("done_at"))


def replay_due(f: Fan | None) -> bool:
    return lane_open(f) and wcfi_rate.replay_of(state_of(f)) is not None


def waiting_for_rating(f: Fan | None) -> bool:
    return lane_open(f) and not state_of(f).get("rated_at")


async def _anchor(s, account_id: str, st: dict) -> datetime | None:
    ids = [int(m) for m in st.get("msg_ids") or [] if str(m).isdigit()]
    if ids:
        at = (await s.execute(select(func.max(Message.created_at)).where(
            Message.account_id == str(account_id), Message.message_id.in_(ids)))).scalar()
        if at is not None:
            return at
    return pic_rating.parse_iso(st.get("sent_at"))


async def lane_anchor(t: _Turn) -> datetime | None:
    async with get_session() as s:
        return await _anchor(s, t.cfg.account_id, state_of(t.f))


async def rate_step(t: _Turn) -> bool:
    if t.c.rate is not None or not lane_open(t.f):
        return False
    ready, pic = await wcfi_rate.screen_pending(t, await lane_anchor(t), STATE_KEY)
    if not ready:
        return True
    if pic is None:
        return False
    if not t.cfg.dry_run and not state_of(t.f).get("pic_at"):
        await wcfi_rate.save(t, {"pic_at": pic_rating.now_iso()}, STATE_KEY)
    done = await wcfi_rate.rate_pic(t, *pic, key=STATE_KEY)
    if done in ("rated", "rerated"):
        await wcfi_rate.save(t, {"photo_verdicts": None}, STATE_KEY)
        t.out.kind = done
    return done != "skipped"


def _msg_id(v: Any) -> int | None:
    return int(v) if str(v or "").isdigit() else None


def tally(rows: list[dict[str, Any]], paid: dict[int, int]) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = ASKED if r.get("trigger") == ASKED else r["arm"]
        g = out.setdefault(key, {"key": key, "fans": 0, "pics": 0, "bought": 0, "cents": 0})
        g["fans"] += 1
        g["pics"] += r["pic"]
        g["bought"] += r["close"] in paid or r["discount"] in paid
        g["cents"] += sum(paid.get(m, 0) for m in (r["close"], r["discount"]) if m is not None)
    for g in out.values():
        g["buy_rate"] = round(g["bought"] / g["fans"], 4)
        g["usd_per_fan"] = round(g["cents"] / 100 / g["fans"], 2)
    return [out[a] for a in (*ARMS, ASKED) if a in out]


async def _pic_fans(s, account_id: str, rows: list[dict[str, Any]]) -> set[int]:
    at = {r["fan"]: r["at"] for r in rows if r["at"] is not None}
    out: set[int] = set()
    ids = sorted(at)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for fid, created, raw in (await s.execute(
                select(Message.fan_id, Message.created_at, Message.raw_json).where(
                    Message.account_id == str(account_id), Message.fan_id.in_(chunk), Message.direction == "in",
                    Message.is_unsent.is_(False), Message.media_count > 0,
                    Message.created_at > min(at[f] for f in chunk)))).all():
            if int(fid) not in out and created > at[int(fid)] and pic_rating.photo_url(raw):
                out.add(int(fid))
    return out


async def results(account_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    async with get_session() as s:
        raw = (await s.execute(select(Fan.fan_id, Fan.custom_fields).where(
            Fan.account_id == str(account_id), Fan.custom_fields.like(f'%"{STATE_KEY}"%')))).all()
        for fid, cf in raw:
            d = load_dict(cf)
            op = d.get(STATE_KEY)
            if not isinstance(op, dict) or op.get("arm") not in ARMS or not op.get("sent_at"):
                continue
            close = wcfi_offers.record(fid, d.get(wcfi_offers.STATE_KEY))
            if close is not None and close["msg_id"] is None:
                await wcfi_offers.recover_msg(s, account_id, close)
            rate = d.get(pic_rating.STATE_KEY)
            rate = rate if isinstance(rate, dict) else {}
            rows.append({"fan": int(fid), "arm": op["arm"], "trigger": op.get("trigger"), "at": await _anchor(s, account_id, op),
                         "close": None if close is None else close["msg_id"],
                         "discount": _msg_id(rate.get("discount_msg_id"))})
        pics = await _pic_fans(s, account_id, rows)
        for r in rows:
            r["pic"] = r["fan"] in pics
        ids = sorted({m for r in rows for m in (r["close"], r["discount"]) if m is not None})
        paid: dict[int, int] = {}
        for i in range(0, len(ids), 500):
            paid |= {int(m): int(c or 0) for m, c in (await s.execute(
                select(Message.message_id, Message.price_cents).where(
                    Message.account_id == str(account_id), Message.message_id.in_(ids[i:i + 500]),
                    Message.is_paid.is_(True)))).all()}
    return tally(rows, paid)
