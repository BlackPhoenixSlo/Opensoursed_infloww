from __future__ import annotations

import logging
import random
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import func, select

import send_ops
from db.engine import get_session
from db.models import Fan, Message, WelcomeSent
from jsonsafe import load_dict

from . import _jev, _text_jev, full_ai_owner, pic_rating, wcfi_decide, wcfi_offers, wcfi_personal_ask, wcfi_rate
from . import wcfi_settings
from ._inbound import TURN_NEUTRAL_KINDS
from .fan_state import fan_state, put_fan_state

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.bot")

STATE_KEY = wcfi_decide.OPENER_KEY
BOT, NORMAL = "bot_rate", "normal"
ARMS = (BOT, NORMAL)
ASKED = "asked"
ASKED_RATED = "asked_rated"
DISCOUNT = "discount"
_REOPEN_CLEARS = ("sent_at", "msg_ids", "done_at", "done_reason", "rated_at", "pic_at", "reask_at",
                  "pending_rating", "photo_verdicts", "discount_due", "face_reask_at", "face_plan", "pic_asks",
                  "pic_reask_at", "nopic_at", "quoted_cents")
_PREV_KEYS = ("arm", "at", "anchor", "trigger", "sent_at", "msg_ids", "done_at", "done_reason", "rated_at", "pic_at")
JOKE_LINE = (
    "- your first reply to him joked \"im a bot\" and dared him to send a pic for you to rate. if bots come "
    "up, keep it a playful tease (\"a bot couldnt flirt this good\"); never seriously say you are AI, never "
    "explain it.\n")


_AMOUNT = r"(?:\$\s?\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:%|\$|bucks?\b|dollars?\b|usd\b))"


def his_turn(c) -> list[tuple[str, str]]:
    end = getattr(c, "handoff_index", None)
    return list(c.messages) if end is None else list(c.messages[:end + 1])


def turn_texts(messages) -> list[str]:
    turn: list[str] = []
    for d, text in reversed(list(messages)):
        if d != "in":
            break
        turn.append(text or "")
    return turn[::-1]


def _turn_text(messages) -> str:
    return "\n".join(turn_texts(messages)).replace("\u2019", "'")


def discount_amount(messages) -> str | None:
    found = [m.group(0).strip() for m in re.finditer(_AMOUNT, _turn_text(messages), re.I)]
    return next((a for a in reversed(found) if "%" not in a), None)


def price_ask(c) -> bool:
    from . import wcfi_signals
    sig = wcfi_signals.answer(c)
    return sig.price_ask and wcfi_signals.money_ok(sig)


def bot_ask(c) -> bool:
    from . import wcfi_signals
    return wcfi_signals.answer(c).bot


def _below(amount: str | None, price_cents: int) -> bool:
    figure = re.search(r"\d+(?:[.,]\d+)?", amount or "")
    return figure is not None and float(figure.group(0).replace(",", ".")) * 100 < price_cents


def offer_lines(amount: str | None, price_cents: int, pct: int) -> list[str]:
    first, *rest = wcfi_settings.HAGGLE_OFFER_LINES
    return [first.replace("{amount}", amount) if _below(amount, price_cents) else wcfi_settings.HAGGLE_NO_AMOUNT,
            *(line.replace("{pct}", str(pct)) for line in rest)]


def tease_line(amount: str | None, price_cents: int) -> str:
    if _below(amount, price_cents):
        return wcfi_settings.HAGGLE_TEASE_LINE.replace("{amount}", amount)
    return wcfi_settings.HAGGLE_TEASE_NO_AMOUNT


FORBIDS_AI = "forbids_ai"
FORBIDS_AI_FIELD = "creator_text"
FORBIDS_AI_BAR = 0.41
FORBIDS_AI_Q: dict[str, Any] = {"kind": "noul", "instructions": (
    "`creator_text` is a creator's persona or the rules her chat writer must follow. Does it forbid admitting or "
    "revealing that she is an AI, a bot or automated?"), "criteria": {
    "true": "It tells her never to admit, reveal, confirm or hint that she is an AI, a bot, an assistant or "
            "automated, to deny being one, to always claim to be a real human, or never to break character",
    "false": "It has no such rule: other rules or facts about her, rules about AI images or AI art, or it mentions "
             "AI without forbidding her to admit being one"}}
_AI_BARS = {f"{FORBIDS_AI}.true": FORBIDS_AI_BAR}
BlockWhy = Literal["forbids", "no_answer", "switch_off", "no_keys"]


def _forbids_jev(account_id: str, text: str) -> bool | None:
    p = _text_jev.get(account_id, FORBIDS_AI, FORBIDS_AI_Q, _AI_BARS, text)
    return None if p is None else p >= FORBIDS_AI_BAR


def forbids_ai_why(account_id: str, *texts: str | None, keys: bool = True) -> BlockWhy | None:
    if not keys:
        return "no_keys"
    said = [_forbids_jev(account_id, t.strip()) for t in texts if t and t.strip()]
    if any(said):
        return "forbids"
    if None not in said:
        return None
    return "no_answer" if _jev.wcfi_on() else "switch_off"


async def fill_forbids_ai(account_id: str, *texts: str | None) -> None:
    for t in texts:
        await _text_jev.fill(account_id, FORBIDS_AI, FORBIDS_AI_Q, _AI_BARS, FORBIDS_AI_FIELD, (t or "").strip())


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


def close_settled(f) -> bool:
    if f.gather_close_at is None:
        return True
    rate = wcfi_rate.state_of(f)
    return (bool(rate.get("done_at")) and not rate.get("discount_sending_at") and not pic_rating.flagged(f)
            and f.gather_close_sending_at is None
            and not fan_state(f, wcfi_offers.PENDING_KEY).get("ppv"))


def _reopen_window(f) -> tuple[datetime, datetime] | None:
    try:
        at = (full_ai_owner.of_time(wcfi_rate.state_of(f).get("done_at"))
              or full_ai_owner.of_time((pic_rating.last_rating(f) or {}).get("at")))
        return (at, at + wcfi_rate.TTL) if at else None
    except OverflowError:
        return None


def reopen_ends(f) -> datetime | None:
    w = _reopen_window(f)
    return w[1] if w else None


def reopened(f, snap) -> datetime | None:
    return reopen_ends(f) if f is not None and f.gather_close_at is not None and snap.rated_bot else None


def _reopen_open(f, now: datetime | None) -> bool:
    w = _reopen_window(f)
    return w is not None and w[0] <= (now or datetime.utcnow()) <= w[1]


def _rated_ask_ready(f, c, now: datetime | None = None) -> bool:
    return bool(f is not None and getattr(c, "rate", None) is None
                and not state_of(f).get("asked_rated_at")
                and (pic_rating.last_rating(f) is not None or wcfi_rate.state_of(f).get("done_reason") == "rated_nopic")
                and not pic_rating.flagged(f) and close_settled(f) and _reopen_open(f, now))


def rated_ask_due(f, c, lines, now: datetime | None = None) -> bool:
    return bool(lines and _rated_ask_ready(f, c, now) and pic_rating.last_rating(f) is not None
                and bot_ask(c))


def rated_ask(t: _Turn) -> bool:
    return rated_ask_due(t.f, t.c, t.cfg.settings.bot_rated_lines, t.now)


def discount_ask_due(f, c, settings, now: datetime | None = None) -> bool:
    return bool(_rated_ask_ready(f, c, now) and not getattr(c, "turn_photo", False)
                and wcfi_rate.discounts(wcfi_rate.state_of(f)) == 1
                and wcfi_rate.second_discount_open(f, settings) and _discount_ask_trigger(f, c, settings))


def _discount_ask_trigger(f, c, settings) -> bool:
    from . import wcfi_signals
    rated, sig = pic_rating.last_rating(f) is not None, wcfi_signals.answer(c)
    if (settings.second_discount_when == "any" and _turn_text(his_turn(c)).strip() and wcfi_signals.talk_ok(sig)
            and not wcfi_signals.human_since_done(f, c) and not (rated and settings.bot_rated_lines and sig.bot)):
        return True
    return price_ask(c) or not rated and bot_ask(c)


def discount_ask_lines(account_id: str, f, settings) -> list[str]:
    pct = str(wcfi_rate.second_discount_pct(f, settings))
    lines = [line.replace("{pct}", pct) for line in wcfi_settings.DISCOUNT_ASK_LINES]
    return wcfi_personal_ask.last(account_id, lines, f, settings, wcfi_personal_ask.PACKAGE_ASK, pct)


def discount_ask(t: _Turn) -> bool:
    return discount_ask_due(t.f, t.c, t.cfg.settings, t.now)


def rated_ask_lines(t: _Turn) -> tuple[str | None, list[str]]:
    if discount_ask(t):
        return DISCOUNT, discount_ask_lines(t.cfg.account_id, t.f, t.cfg.settings)
    lines = list(t.cfg.settings.bot_rated_lines)
    if tuple(lines) == wcfi_settings.BOT_RATED_LINES:
        lines = wcfi_personal_ask.last(t.cfg.account_id, lines, t.f, t.cfg.settings, wcfi_personal_ask.PACKAGE_RATE)
    return None, lines


def _discount_lane(f) -> bool:
    return state_of(f).get("ask") == DISCOUNT


def asked_rated(f) -> bool:
    return state_of(f).get("trigger") == ASKED_RATED


def bot_allowed(cfg) -> bool:
    return bool(cfg.rate_keys and not cfg.bot_blocked)


def _rated_alive(f, now: datetime | None = None) -> bool:
    st = state_of(f)
    at = pic_rating.parse_iso(st.get("asked_rated_at"))
    return (st.get("trigger") == ASKED_RATED and st.get("arm") == BOT and not st.get("done_at")
            and at is not None and (now or datetime.utcnow()) - at <= wcfi_rate.TTL
            and not pic_rating.flagged(f) and close_settled(f))


def _rated_open(f, c, lines, now: datetime | None = None) -> bool:
    return rated_ask_due(f, c, lines, now) or _rated_alive(f, now)


def _rated_work(f: Fan | None, c, now: datetime | None = None) -> bool:
    if second_discount_due(f) or nopic_due(f):
        return True
    if not _rated_alive(f, now):
        return False
    st = state_of(f)
    return (pending(f) or wcfi_rate.replay_of(st) is not None or wcfi_rate.face_replay_due(st)
            or getattr(c, "bot_nopic", None) is not None
            or bool(st.get("sent_at")) and not st.get("rated_at") and getattr(c, "turn_photo", False))


def rated_chat_open(f: Fan | None, c, settings, now: datetime | None = None) -> bool:
    return _rated_alive(f, now) and getattr(c, "fan_msg_n", 0) < settings.bot_max_fan_messages


def rated_lane(f: Fan | None, c, settings, *, allowed: bool, keys: bool, now: datetime | None = None,
               work: bool = True) -> bool:
    if f is None:
        return False
    live = rated_chat_open(f, c, settings, now) or work and _rated_work(f, c, now)
    if keys and (discount_ask_due(f, c, settings, now) or _discount_lane(f) and live):
        return True
    return allowed and (rated_ask_due(f, c, settings.bot_rated_lines, now) or live)


async def pick(t: _Turn, *, welcome_recorded: bool | None = None) -> tuple[str | None, str | None]:
    cfg = t.cfg
    if t.c.rate is not None:
        return None, None
    st = state_of(t.f)
    if t.f.gather_close_at is not None and not (_rated_open(t.f, t.c, cfg.settings.bot_rated_lines, t.now)
                                                 or discount_ask(t)):
        return None, None
    if st.get("arm") == BOT and pending(t.f):
        legacy_without_ledger = not st.get("lines") and not send_ops.cells()
        if cfg.bot_blocked and not _discount_lane(t.f):
            _log_blocked(t)
            return None, None
        if not (cfg.bot_on or cfg.rate_keys and st.get("trigger") in (ASKED, ASKED_RATED)) or legacy_without_ledger:
            return None, None
        return BOT, ASKED_RATED if st.get("trigger") == ASKED_RATED else None
    rated, signal = pic_rating.is_rated(t.f), None
    if rated_ask(t):
        arm, signal = BOT, ASKED_RATED
    elif discount_ask(t):
        return (BOT, ASKED_RATED) if cfg.rate_keys else (None, "no_keys")
    elif not joked(t.f) and not rated and bot_ask(t.c):
        arm = BOT
    elif not cfg.bot_on or rated or not await eligible(
            t.f, t.c.messages, t.now, welcome_recorded=welcome_recorded):
        return None, None
    else:
        arm = arm_for(t.c.fan_id, cfg.settings.bot_opener_pct)
    if arm == BOT and cfg.bot_blocked:
        _log_blocked(t)
        return None, "no_keys" if cfg.bot_blocked_why == "no_keys" else "blocked"
    return arm, signal


def _log_blocked(t: _Turn) -> None:
    log.info("welcome bot opener blocked reason=%s account=%s fan=%s", t.cfg.bot_blocked_why, t.cfg.account_id,
             t.c.fan_id)


async def assign(t: _Turn, anchor: str) -> str:
    if t.arm == BOT and (rated_ask(t) or discount_ask(t)):
        if not t.cfg.dry_run:
            if t.cfg.rate_keys:
                await wcfi_personal_ask.ready(t.cfg.account_id, t.f, t.cfg.settings)
                if await wcfi_rate.stop_if_minor(t, STATE_KEY):
                    return anchor
            ask, lines = rated_ask_lines(t)
            st = state_of(t.f)
            offer2 = (wcfi_rate.second_discount_of(fan_state(t.f, wcfi_offers.STATE_KEY),
                                                   wcfi_rate.state_of(t.f), t.cfg.settings)
                      if ask == DISCOUNT else None)
            await wcfi_rate.save(t, {
                **dict.fromkeys(_REOPEN_CLEARS), "arm": BOT, "at": t.now.isoformat(), "anchor": anchor,
                "lines": lines, "face_reask_line": lines[-1], "trigger": ASKED_RATED, "ask": ask,
                "asked_rated_at": t.now.isoformat(), "quoted_cents": offer2[1] if offer2 else None,
                "opener_prev": {k: st.get(k) for k in _PREV_KEYS if k in st} or None,
            }, STATE_KEY)
        return anchor
    if state_of(t.f).get("arm") == t.arm:
        return state_of(t.f).get("anchor") or anchor
    if not t.cfg.dry_run:
        patch = {"arm": t.arm, "at": t.now.isoformat(), "anchor": anchor}
        if t.arm == BOT:
            patch["lines"] = list(t.cfg.settings.bot_opener_lines)
            patch["trigger"] = ASKED if bot_ask(t.c) else "arm"
            patch |= {"sent_at": None, "msg_ids": None, "done_at": None}
        await wcfi_rate.save(t, patch, STATE_KEY)
    return anchor


async def delivered(t: _Turn, ids: Iterable | None = None) -> None:
    ids = t.sent_ids if ids is None else ids
    await wcfi_rate.save(t, {"sent_at": pic_rating.now_iso(), "msg_ids": sorted(str(m) for m in ids), "lines": None},
                         STATE_KEY)


def delivered_ids(f: Fan | None) -> list:
    st = state_of(f)
    return [i for i in st.get("msg_ids") or () if str(i).isdigit()] if st.get("arm") == NORMAL and st.get("sent_at") else []


def undeliver(f: Fan) -> None:
    put_fan_state(f, STATE_KEY, {**state_of(f), "sent_at": None, "msg_ids": None})


def face_reask_line(t: _Turn) -> str | None:
    return state_of(t.f).get("face_reask_line") or next(reversed(t.cfg.settings.bot_rated_lines), None)


def lane_open(f: Fan | None) -> bool:
    st = state_of(f)
    if f is None or not st.get("sent_at"):
        return False
    if st.get("trigger") == ASKED_RATED:
        return _rated_alive(f)
    return f.gather_close_at is None and st.get("arm") == BOT and not st.get("done_at")


def second_discount_due(f: Fan | None) -> bool:
    st = state_of(f)
    return (f is not None and st.get("trigger") == ASKED_RATED and bool(st.get("rated_at"))
            and bool(st.get("discount_due")))


def nopic_due(f: Fan | None) -> bool:
    st = state_of(f)
    return (f is not None and st.get("trigger") == ASKED_RATED and bool(st.get("nopic_at")) and not st.get("rated_at")
            and bool(st.get("discount_due")))


def replay_due(f: Fan | None) -> bool:
    st = state_of(f)
    return (second_discount_due(f) or nopic_due(f)
            or lane_open(f) and (wcfi_rate.replay_of(st) is not None or wcfi_rate.face_replay_due(st)))


def package_asks(st: dict) -> int:
    return int(st.get("pic_asks") or 1) + bool(st.get("face_reask_at"))


def _nopic_open(f, settings) -> bool:
    st = state_of(f)
    return (settings.rate_nopic_asks > 0 and _rated_alive(f) and bool(st.get("sent_at")) and not st.get("rated_at")
            and not st.get("nopic_at") and wcfi_rate.second_discount_open(f, settings))


def _last_ask_at(st: dict) -> datetime | None:
    return max((x for k in ("sent_at", "face_reask_at", "pic_reask_at")
                if (x := pic_rating.parse_iso(st.get(k))) is not None), default=None)


def nopic_turns(dirs, *, capped: bool) -> int:
    return sum(1 for d in dirs if d == "in") if capped else wcfi_decide.fan_turns(dirs)


async def nopic_snaps(account_id: str, fans: dict[int, Fan], now: datetime,
                      settings, *, fan_msgs: dict[int, int] | None = None) -> dict[int, wcfi_decide.RateSnap]:
    by_fan = {fid: st for fid, f in fans.items() if _nopic_open(f, settings)
              and pic_rating.parse_iso((st := state_of(f)).get("asked_rated_at")) is not None
              and _last_ask_at(st) is not None}
    if not by_fan:
        return {}
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id, Message.direction, Message.created_at, Message.automation_kind, Message.mass_run_id)
            .where(Message.account_id == str(account_id), Message.fan_id.in_(list(by_fan)),
                   Message.is_unsent.is_(False),
                   Message.created_at > min(pic_rating.parse_iso(st["asked_rated_at"]) for st in by_fan.values()))
            .order_by(Message.fan_id, Message.created_at, Message.message_id))).all()
    grouped: dict[int, list] = {}
    for r in rows:
        grouped.setdefault(int(r.fan_id), []).append(r)
    wait, out = timedelta(minutes=settings.rate_nopic_wait_min), {}
    for fid, st in by_fan.items():
        asked, last = pic_rating.parse_iso(st["asked_rated_at"]), _last_ask_at(st)
        mine = [r for r in grouped.get(fid, []) if r.created_at > asked]
        if any(r.direction == "out" and r.automation_kind is None and r.mass_run_id is None for r in mine):
            continue
        after = [r for r in mine if r.created_at > last
                 and not (r.direction == "out" and r.automation_kind in TURN_NEUTRAL_KINDS)]
        capped = (settings.bot_max_fan_messages <= 0
                  or fan_msgs is not None and fan_msgs.get(fid, 0) >= settings.bot_max_fan_messages)
        quiet = wcfi_rate._quiet_at(mine, last)
        if quiet is None and capped:
            live = [r for r in mine if not (r.direction == "out" and (r.automation_kind in TURN_NEUTRAL_KINDS or r.mass_run_id))]
            quiet = live[-1].created_at if live else last
        out[fid] = nopic_snap(st, nopic_turns((r.direction for r in after), capped=capped),
                              quiet is not None and now - quiet >= wait, settings)
    return out


def nopic_snap(st: dict, turns: int, silent: bool, settings) -> wcfi_decide.RateSnap:
    return wcfi_decide.RateSnap(
        bought=False, expired=False, discount_pending=False, ask_satisfied=True, pic=False, turns=turns,
        after=settings.rate_after_exchanges, asks=package_asks(st), ask_cap=settings.rate_nopic_asks, silent=silent)


def nopic_action(snap: wcfi_decide.RateSnap | None) -> str | None:
    action = wcfi_decide.rate_action(snap) if snap is not None else None
    return action if action in ("reask", "nopic") else None


async def _nopic_still(t: _Turn, n: int | None = None) -> bool:
    fan = await wcfi_rate._fresh(t)
    st = state_of(fan)
    asked = pic_rating.parse_iso(st.get("asked_rated_at"))
    return (fan is not None and st.get("trigger") == ASKED_RATED and not st.get("rated_at") and not st.get("done_at")
            and (n is None or int(st.get("pic_asks") or 1) == n - 1) and not pic_rating.flagged(fan)
            and not await wcfi_rate._operator_since(t, asked) and not await wcfi_rate._new_pic(t, fan, st, asked)
            and not pic_rating.said_minor(fan, await wcfi_rate.his_words(t.cfg.account_id, t.c.fan_id))
            and await wcfi_rate._not_bought(t))


async def _nopic_step(t: _Turn) -> bool:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    st = state_of(t.f)
    if nopic_due(t.f) or t.c.bot_nopic == "nopic":
        if not nopic_due(t.f):
            await wcfi_rate.save(t, {"nopic_at": pic_rating.now_iso(), "discount_due": True}, STATE_KEY)
        if await wcfi_rate.second_discount(t, await lane_anchor(t), still=lambda: _nopic_still(t)) and t.sent_ok:
            t.out.kind = "rated_nopic"
        return True
    n = int(st.get("pic_asks") or 1) + 1
    await wcfi_rate._send_and_stamp(
        t, [t.cfg.settings.rate_reask_line], f"wcfi_bot_pic_ask:{t.c.fan_id}:{st.get('asked_rated_at')}:{n}",
        lambda _fan, now: {STATE_KEY: {"pic_asks": n, "pic_reask_at": now}}, ledger=True, first_lands=True,
        still=lambda: _nopic_still(t, n), react=True)
    if t.sent_ok:
        t.out.kind = "rate_pic_reasked"
    return True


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
    if t.c.rate is not None:
        return False
    if second_discount_due(t.f):
        await wcfi_rate.second_discount(t, await lane_anchor(t))
        return True
    if not lane_open(t.f):
        return t.c.quiet
    package = asked_rated(t.f)
    ready, pic = await wcfi_rate.screen_pending(t, await lane_anchor(t), STATE_KEY, face=package)
    if not ready:
        return True
    if pic is None:
        if wcfi_rate.face_replay_due(state_of(t.f)):
            if not t.cfg.dry_run:
                await wcfi_rate.save(t, {"face_plan": None}, STATE_KEY)
            if t.c.last_dir != "in":
                return True
        return await _nopic_step(t) if t.c.bot_nopic or nopic_due(t.f) else t.c.quiet
    if package and wcfi_rate.replay_of(state_of(t.f)) is None:
        got = await wcfi_rate.package_step(t, pic, STATE_KEY, face_reask_line(t))
        if isinstance(got, bool):
            return got
        pic = got
    if not t.cfg.dry_run and not state_of(t.f).get("pic_at"):
        await wcfi_rate.save(t, {"pic_at": pic_rating.now_iso()}, STATE_KEY)
    done = await wcfi_rate.rate_pic(t, *pic, key=STATE_KEY, rerate=package)
    if done in ("rated", "rerated"):
        await wcfi_rate.save(t, {"photo_verdicts": None, "face_plan": None}, STATE_KEY)
        t.out.kind = done
        if second_discount_due(t.f):
            await wcfi_rate.second_discount(t, await lane_anchor(t))
    return done != "skipped"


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
            if isinstance(op, dict) and op.get("trigger") == ASKED_RATED:
                op = op.get("opener_prev")
            if not isinstance(op, dict) or op.get("arm") not in ARMS or not op.get("sent_at"):
                continue
            close = wcfi_offers.record(fid, d.get(wcfi_offers.STATE_KEY))
            if close is not None and close["msg_id"] is None:
                await wcfi_offers.recover_msg(s, account_id, close)
            rate = d.get(pic_rating.STATE_KEY)
            rate = rate if isinstance(rate, dict) else {}
            rows.append({"fan": int(fid), "arm": op["arm"], "trigger": op.get("trigger"), "at": await _anchor(s, account_id, op),
                         "close": None if close is None else close["msg_id"],
                         "discount": wcfi_rate._msg_id(rate.get("discount_msg_id"))})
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
