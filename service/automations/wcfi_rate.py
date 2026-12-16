from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import run_slot
import send_ops
from db.engine import get_session
from db.models import Fan, Message, SkipList
from llm_client import LLMCapExceeded, LLMKeyError
from of_shapes import still_url
from side_effect_gate import burst_refusal

from . import _language, pic_rating, wcfi_bundle, wcfi_decide, wcfi_offers, wcfi_personal_ask, wcfi_settings, wcfi_style
from . import welcome_chatter_for_info as wc
from . import wcfi_react
from ._bubbles import _strip_html
from ._inbound import TURN_NEUTRAL_KINDS
from ._model_wait import freed_chat
from .fan_state import fan_state, locked_fan, put_fan_state
from .rhythm import INLINE_MAX_S

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.rate")

TTL = timedelta(hours=48)
_PIC_TRIES = 3
_PICS_PER_PASS = 4
_PIC_RETRY_GAP = timedelta(minutes=10)

PRICE_FLOOR_CENTS = 300


def state_of(f) -> dict:
    return fan_state(f, pic_rating.STATE_KEY)


def active(st: dict) -> bool:
    return bool(st.get("close_at")) and not st.get("done_at")


SETTLED = frozenset({"sent", "already", "owned", "ineligible", "uncertain", "failed", "stale_payload"})


def discount_settled(outcome: str) -> bool:
    return outcome in SETTLED


SLOTS = (1, 2)
_SLOT_FIELDS = ("at", "msg_id", "cents", "sending_at", "payload", "tries", "ledger")


def _slot(n: int) -> str:
    return "discount" if n == 1 else f"discount{n}"


_SLOT_KEYS = tuple(f"{_slot(n)}_{k}" for n in SLOTS for k in _SLOT_FIELDS)
_PAID_KEYS = ("close_msg_id", *(f"{_slot(n)}_msg_id" for n in SLOTS))


def discounts(st: dict) -> int:
    return sum(1 for n in SLOTS if st.get(f"{_slot(n)}_at"))


def discount_offer(price_cents: int, pct: int, caption: str) -> tuple[int, int, str] | None:
    if price_cents <= PRICE_FLOOR_CENTS:
        return None
    cents = max(PRICE_FLOOR_CENTS, int(round(price_cents * (100 - pct) / 100)))
    real = round((price_cents - cents) * 100 / price_cents)
    if cents >= price_cents or real <= 0:
        return None
    return cents, real, caption.replace("{pct}", str(real))


def second_discount_pct(f, settings) -> int | None:
    st, close, p = state_of(f), fan_state(f, wcfi_offers.STATE_KEY), _slot(2)
    if any(st.get(f"{p}_{k}") for k in ("at", "sending_at", "payload")):
        return None
    quoted = int(fan_state(f, wcfi_decide.OPENER_KEY).get("quoted_cents") or 0)
    offer = second_discount_of(close, st, settings, quoted_cents=quoted)
    return None if offer is None else offer[3]


def second_discount_open(f, settings) -> bool:
    return settings.second_discount_when != "never" and second_discount_pct(f, settings) is not None


OFFER_ARM: wcfi_decide.HaggleArm = "offer"
TEASE_ARM: wcfi_decide.HaggleArm = "tease"
HAGGLE_TEASE = ("THIS MESSAGE: he just asked for a lower price, a discount or more content. say no playfully to "
                "exactly what he asked and hint he can earn a discount — don't say how yet. never name a price, "
                "never say anything is free, don't promise anything specific. no question this time.")
HAGGLE_NUDGE = ("THIS MESSAGE: he already got your offer — a pic of his dick for {pct}% off — and sent no pic. react "
                "to exactly what he just said, then nudge him to send it. never repeat an earlier nudge, never name a "
                "price, never say anything is free, don't promise anything specific.")


def haggle_arm(fan_id: int, pct: int) -> wcfi_decide.HaggleArm:
    return TEASE_ARM if random.Random(f"haggle:{int(fan_id)}").random() * 100 < pct else OFFER_ARM


class AskOffer(NamedTuple):
    quoted_cents: int
    lines: list[str]
    trigger: str
    arm: wcfi_decide.HaggleArm = OFFER_ARM
    step: wcfi_decide.HaggleArm = OFFER_ARM


def tease_patch(trigger: str, now: str) -> dict:
    return {"haggle_teased_at": now, "haggle_arm": TEASE_ARM, "haggle_trigger": trigger}


def offer(account_id: str, f, messages, settings, *, keys: bool, sig) -> AskOffer | None:
    from . import wcfi_bot, wcfi_signals
    if not keys or f is None or discounts(st := state_of(f)):
        return None
    teased = bool(st.get("haggle_teased_at")) and not st.get("rate_asked_at")
    haggle = sig.price_ask
    if not wcfi_signals.money_ok(sig) or not (teased or haggle or sig.content):
        return None
    close = fan_state(f, wcfi_offers.STATE_KEY)
    disc = close_discount(close, settings)
    if disc is None:
        return None
    pct = str(disc[3])
    if teased:
        lines = [line.replace("{pct}", pct) for line in wcfi_settings.HAGGLE_EARNED_LINES]
        lines = wcfi_personal_ask.last(account_id, lines, f, settings, wcfi_personal_ask.PIC_OFFER, pct)
        return AskOffer(disc[1], lines, st.get("haggle_trigger") or "haggle", TEASE_ARM)
    trigger, price = "haggle" if haggle else "content", int(close.get("price_cents") or 0)
    amount = wcfi_bot.discount_amount(messages) if haggle else None
    if haggle_arm(f.fan_id, settings.haggle_tease_pct) == TEASE_ARM:
        return AskOffer(disc[1], [wcfi_bot.tease_line(amount, price)], trigger, TEASE_ARM, TEASE_ARM)
    lines = (wcfi_bot.offer_lines(amount, price, disc[3]) if haggle
             else [line.replace("{pct}", pct) for line in wcfi_settings.CONTENT_OFFER_LINES])
    return AskOffer(disc[1], wcfi_personal_ask.last(account_id, lines, f, settings, wcfi_personal_ask.PIC_OFFER, pct),
                    trigger)


def nudge_pct(f, settings, *, keys: bool, sig) -> int | None:
    from . import wcfi_signals
    if not keys or f is None or not settings.haggle_nudge_on or not wcfi_signals.money_ok(sig):
        return None
    st = state_of(f)
    if not st.get("rate_asked_at") or discounts(st):
        return None
    if st.get("ask_trigger") not in ("haggle", "content") and not sig.price_ask:
        return None
    disc = first_discount_of(fan_state(f, wcfi_offers.STATE_KEY), st, settings)
    return None if disc is None else disc[3]


def held(snap: wcfi_decide.RateSnap | None, c) -> wcfi_decide.RateSnap | None:
    from . import wcfi_signals
    hold = wcfi_signals.held_steps(wcfi_signals.answer(c)) if snap is not None else None
    return replace(snap, hold=hold) if hold else snap


def turn_instruction(c) -> str | None:
    from . import wcfi_early
    if c.tease_n:
        return wcfi_early.TEASE
    if c.rate == TEASE_ARM:
        return HAGGLE_TEASE
    if c.rate == "nudge":
        return HAGGLE_NUDGE.replace("{pct}", str(c.nudge_pct))
    return None


async def turn_generate(c, gen):
    try:
        return await gen
    except LLMCapExceeded:
        if c.rate != TEASE_ARM:
            raise
        c.cap_hit = True
        return None


def rating_discount_due(f, settings, *, first: bool, second: bool) -> bool:
    return first or second and second_discount_open(f, settings)


def _opener_owed_at_close(f, prev_done: str | None) -> bool:
    from . import wcfi_bot
    op = fan_state(f, wcfi_decide.OPENER_KEY)
    rated, done = pic_rating.parse_iso(op.get("rated_at")), pic_rating.parse_iso(prev_done)
    return bool(rated is not None and op.get("discount_due") and op.get("trigger") != wcfi_bot.ASKED_RATED
                and (done is None or rated > done))


def opener_discount_owed(f) -> bool:
    return bool(state_of(f).get("opener_owed"))


def close_discount(close: dict, settings, caption: str | None = None) -> tuple[list[int], int, str, int] | None:
    media = [int(x) for x in close.get("media_ids") or []]
    offer = discount_offer(int(close.get("price_cents") or 0), settings.rate_discount_pct,
                           caption or settings.rate_discount_caption)
    if offer is None or not media:
        return None
    return media, offer[0], _caption(settings, caption, offer[1]), offer[1]


def second_discount_of(close: dict, st: dict, settings,
                       caption: str | None = None, *, quoted_cents: int = 0) -> tuple[list[int], int, str, int] | None:
    close_cents = int(close.get("price_cents") or 0)
    first_cents = int(st.get(f"{_slot(1)}_cents") or 0)
    if 0 < first_cents < close_cents:
        base = {**close, "price_cents": first_cents}
    elif st.get(f"{_slot(1)}_at"):
        first = first_discount_of(close, st, settings)
        base = close if first is None else {**close, "price_cents": first[1]}
    else:
        base = close
    offer = close_discount(base, settings, caption)
    base_price = int(base.get("price_cents") or 0)
    media = [int(x) for x in base.get("media_ids") or []]
    quoted = int(quoted_cents or 0)
    if (not quoted or not media or quoted < PRICE_FLOOR_CENTS or quoted >= base_price
            or offer is not None and offer[1] <= quoted):
        return offer
    pct = round((base_price - quoted) * 100 / base_price)
    if pct <= 0:
        return offer
    return media, quoted, _caption(settings, caption, pct), pct


def discount_offer_for(slot: int, close: dict, st: dict, settings,
                       caption: str | None = None, *, quoted_cents: int = 0) -> tuple[list[int], int, str, int] | None:
    return (first_discount_of(close, st, settings, caption) if slot == 1
            else second_discount_of(close, st, settings, caption, quoted_cents=quoted_cents))


def nopic_caption(settings, op_state: dict[str, Any] | None = None) -> str:
    if (op_state or {}).get("face_reask_at") and settings.rate_nopic_caption == wcfi_settings.RATE_NOPIC_CAPTION:
        return wcfi_settings.RATE_FACE_NOPIC_CAPTION
    return settings.rate_nopic_caption


def _caption(settings, body: str | None, pct: int) -> str:
    return wcfi_style.caption(settings.rate_discount_headline, body or settings.rate_discount_caption, pct,
                              settings.rich_rate_on)


def first_discount_of(close: dict, st: dict, settings,
                      caption: str | None = None) -> tuple[list[int], int, str, int] | None:
    offer, quoted = close_discount(close, settings, caption), int(st.get("quoted_cents") or 0)
    price, media = int(close.get("price_cents") or 0), [int(x) for x in close.get("media_ids") or []]
    if (not quoted or not media or quoted < PRICE_FLOOR_CENTS or quoted >= price
            or offer is not None and offer[1] <= quoted):
        return offer
    pct = round((price - quoted) * 100 / price)
    if pct <= 0:
        return offer
    return media, quoted, _caption(settings, caption, pct), pct


@dataclass(frozen=True)
class Read:
    paid: bool = False
    turns: int = 0
    pic_id: int | None = None
    last_in_at: datetime | None = None
    flagged: bool = False
    shown: bool = False
    quiet_at: datetime | None = None
    paid_any: bool = False


def _anchor_at(st: dict) -> datetime | None:
    asks = [x for k in ("rate_asked_at", "reask_at", "pic_reask_at") if (x := pic_rating.parse_iso(st.get(k))) is not None]
    return max(asks) if asks else pic_rating.parse_iso(st.get("close_at"))


def pic_asks(st: dict) -> int:
    return int(st.get("pic_asks") or (1 if st.get("rate_asked_at") else 0))


def _quiet_at(rows: list, close_at: datetime) -> datetime | None:
    live = [r for r in rows if not (r.direction == "out" and (r.automation_kind in TURN_NEUTRAL_KINDS or r.mass_run_id))]
    if not live:
        return close_at
    last = live[-1]
    return last.created_at if last.direction == "out" and last.automation_kind is not None else None


def newer(st: dict, created_at: datetime) -> bool:
    floors = [x for x in (pic_rating.parse_iso(st.get("reask_at")), pic_rating.parse_iso(st.get("rated_at"))) if x is not None]
    return not floors or created_at > max(floors)


def follow(f: Fan | None, st: dict, now: datetime) -> bool:
    if not st.get("done_at") or st.get("done_reason") in (pic_rating.FLAGGED, pic_rating.FLAGGED_MINOR, "full_ai"):
        return False
    r = pic_rating.last_rating(f)
    at = pic_rating.parse_iso(r.get("at")) if r else None
    return at is not None and now - at <= TTL


def _minor(f, st: dict, rows: list, now: datetime, *, due: bool = False) -> bool:
    seen = pic_rating.seen_ids(f)
    return pic_rating.minor_before_rating(
        pic_rating.current_turn(rows) if follow(f, st, now) else rows, due=due or replay_of(st) is not None,
        pic=lambda r: str(r.message_id) not in seen and newer(st, r.created_at))


async def his_words(account_id: str, fan_id: int) -> str:
    aid, fid = str(account_id), int(fan_id)
    async with get_session() as s:
        bodies = (await s.execute(select(Message.body).where(
            Message.account_id == aid, Message.fan_id == fid, Message.direction == "in",
            Message.is_unsent.is_(False)))).scalars().all()
    return "\n".join(_strip_html(b or "") for b in bodies)


async def stop_if_minor(t, key: str = pic_rating.STATE_KEY) -> bool:
    if not pic_rating.said_minor(t.f, await his_words(t.cfg.account_id, t.c.fan_id)):
        return False
    await flag(t, key, pic_rating.FLAGGED_MINOR)
    return True


async def minor_before_rating(t: _Turn, key: str, anchor: datetime | None, *, due: bool) -> bool:
    if pic_rating.said_minor(t.f, await his_words(t.cfg.account_id, t.c.fan_id)):
        return True
    rows = (await _rows_after(t.cfg.account_id, t.c.fan_id, anchor) if anchor is not None
            else await pic_rating.load_turn(t.cfg.account_id, t.c.fan_id))
    return _minor(t.f, fan_state(t.f, key), rows, t.now, due=due)


_ID_CHUNK = 500


async def paid_message_ids(account_id: str, msg_ids: Collection[int]) -> set[int]:
    ids = sorted({int(m) for m in msg_ids})
    if not ids:
        return set()
    aid = str(account_id)
    out: set[int] = set()
    async with get_session() as s:
        for i in range(0, len(ids), _ID_CHUNK):
            out.update(int(r[0]) for r in (await s.execute(
                select(Message.message_id).where(
                    Message.account_id == aid,
                    Message.message_id.in_(ids[i:i + _ID_CHUNK]),
                    Message.is_paid.is_(True),
                )
            )).all())
    return out


async def reads(account_id: str, fans: dict[int, Fan], now: datetime | None = None) -> dict[int, Read]:
    now = now or datetime.utcnow()
    by_fan = {fid: st for fid, f in fans.items()
              if (active(st := state_of(f)) or follow(f, st, now)) and pic_rating.parse_iso(st.get("close_at"))}
    if not by_fan:
        return {}
    since = min(pic_rating.parse_iso(st["close_at"]) for st in by_fan.values())
    check_ids = sorted({m for st in by_fan.values() for k in _PAID_KEYS if (m := _msg_id(st.get(k))) is not None})
    fan_ids = list(by_fan)
    aid = str(account_id)
    rows: list = []
    paid: set[int] = set()
    async with get_session() as s:
        for i in range(0, len(fan_ids), _ID_CHUNK):
            rows.extend((await s.execute(
                select(Message.fan_id, Message.message_id, Message.direction, Message.media_count,
                       Message.raw_json, Message.created_at, Message.automation_kind, Message.body, Message.mass_run_id)
                .where(Message.account_id == aid, Message.fan_id.in_(fan_ids[i:i + _ID_CHUNK]),
                       Message.is_unsent.is_(False), Message.created_at > since)
                .order_by(Message.fan_id, Message.created_at, Message.message_id)
            )).all())
        for i in range(0, len(check_ids), _ID_CHUNK):
            paid.update(int(r[0]) for r in (await s.execute(
                select(Message.message_id).where(Message.account_id == aid,
                                                 Message.message_id.in_(check_ids[i:i + _ID_CHUNK]),
                                                 Message.is_paid.is_(True))
            )).all())
    grouped: dict[int, list] = {}
    for r in rows:
        grouped.setdefault(int(r.fan_id), []).append(r)
    out: dict[int, Read] = {}
    for fid, st in by_fan.items():
        close_at, anchor = pic_rating.parse_iso(st["close_at"]), _anchor_at(st)
        seen = pic_rating.seen_ids(fans[fid])
        mine = [r for r in grouped.get(fid, []) if r.created_at > close_at]
        after = [r for r in mine if r.created_at > anchor
                 and not (r.direction == "out" and r.automation_kind in TURN_NEUTRAL_KINDS)]
        photo_rows = pic_rating.current_turn(mine) if follow(fans[fid], st, now) else mine
        pic = next((r for r in reversed(photo_rows) if r.direction == "in" and r.media_count and newer(st, r.created_at)
                    and str(r.message_id) not in seen and pic_rating.has_photo(r.raw_json)), None)
        ins = [r.created_at for r in after if r.direction == "in"]
        asked = pic_rating.parse_iso(st.get("rate_asked_at"))
        fan_paid_any = any((m := _msg_id(st.get(k))) is not None and m in paid for k in _PAID_KEYS)
        out[fid] = Read(
            paid=str(st.get("close_msg_id") or "").isdigit() and int(st["close_msg_id"]) in paid,
            turns=wcfi_decide.fan_turns(r.direction for r in after),
            pic_id=None if pic is None else int(pic.message_id),
            last_in_at=max(ins) if ins else None,
            flagged=_minor(fans[fid], st, mine, now),
            shown=asked is not None and any(r.direction == "in" and r.media_count and r.created_at > asked
                                            and pic_rating.has_photo(r.raw_json) for r in mine),
            quiet_at=_quiet_at(mine, close_at),
            paid_any=fan_paid_any)
    return out


def snap_of(read: Read, *, bought: bool, expired: bool, discount_pending: bool, ask_satisfied: bool,
            after: int, pending: bool = False, offer: AskOffer | None = None, nudges: int = 0,
            nudge_cap: int = 0, asks: int = 0, ask_cap: int = 0, silent: bool = False) -> wcfi_decide.RateSnap:
    return wcfi_decide.RateSnap(
        bought=read.paid or bought, expired=expired, discount_pending=discount_pending, ask_satisfied=ask_satisfied,
        pic=read.pic_id is not None, turns=read.turns, after=after, pending=pending,
        haggle=offer.step if offer is not None else None, nudges=nudges,
        nudge_cap=0 if read.shown else nudge_cap, asks=asks, ask_cap=ask_cap, silent=silent)


def snap_for_fan(f: Fan | None, read: Read | None, *, now: datetime, content_payer: bool, on: bool,
                 after: int, offer: AskOffer | None = None, nudge_cap: int = 0, ask_cap: int = 0,
                 wait: timedelta | None = None) -> wcfi_decide.RateSnap | None:
    st = state_of(f)
    if pic_rating.parse_iso(st.get("close_at")) is None:
        return None
    read = read or Read()
    pending = replay_of(st) is not None
    if not active(st):
        if on and (read.pic_id is not None or pending) and follow(f, st, now):
            return wcfi_decide.RateSnap(
                bought=False, expired=False, discount_pending=False, ask_satisfied=True, pic=read.pic_id is not None,
                turns=read.turns, after=after, follow=True, pending=pending)
        return None
    moved = max(x for x in (_anchor_at(st), read.last_in_at) if x is not None)
    nudges, asks, cap = nudge_counts(st, ask_cap)
    silent = bool(cap and wait is not None and read.quiet_at is not None and now - read.quiet_at >= wait)
    return snap_of(read, bought=content_payer, expired=not on or now - moved > TTL,
                   discount_pending=bool(st.get("rated_at") or discounts(st)
                                         or read.pic_id is None and opener_discount_owed(f)),
                   ask_satisfied=bool(st.get("rate_asked_at") or st.get("reask_at") or pic_rating.is_rated(f)), after=after, pending=pending,
                   offer=offer, nudges=nudges, nudge_cap=nudge_cap, asks=asks, ask_cap=cap,
                   silent=silent)


def nudge_counts(st: dict, ask_cap: int) -> tuple[int, int, int]:
    nudges = int(st.get("haggle_nudges") or 0)
    return nudges, pic_asks(st) + nudges, 0 if discounts(st) else ask_cap


def nudge_left(st: dict, settings) -> bool:
    nudges, asks, cap = nudge_counts(st, settings.rate_nopic_asks)
    return wcfi_decide.nudge_open(nudges, settings.haggle_max_nudges, asks, cap)


async def _merge(account_id: str, fan_id: int, patch: dict, key: str = pic_rating.STATE_KEY) -> dict:
    return (await pic_rating.update_state(account_id, fan_id, {key: patch})).get(key, {})


async def save_keys(t: _Turn, patches: pic_rating.PatchBuilder) -> None:
    got = await pic_rating.update_state(t.cfg.account_id, t.c.fan_id, patches)
    if got:
        for key, state in got.items():
            put_fan_state(t.f, key, state)
    else:
        pic_rating.apply_patches(t.f, patches(t.f) if callable(patches) else patches)


async def save(t: _Turn, patch: dict, key: str = pic_rating.STATE_KEY) -> dict:
    await save_keys(t, {key: patch})
    return fan_state(t.f, key)


def close_state(cfg, reason: str) -> dict | None:
    return {"close_reason": reason} if cfg.rate_on else None


async def stamp_in(s, fan: Fan, rate: dict, now: datetime, close: dict) -> None:
    rec = wcfi_offers.record(fan.fan_id, close)
    if rec is not None and rec["msg_id"] is None:
        now = await wcfi_offers.recover_msg(s, fan.account_id, rec) or now
    mid = None if rec is None else rec["msg_id"]
    prev = state_of(fan)
    kept = {k: v for k, v in prev.items() if k in ("rating", "history", "seen", "rerate_verdicts", *_SLOT_KEYS)}
    put_fan_state(fan, pic_rating.STATE_KEY, {**kept, **rate,
                                   "opener_owed": _opener_owed_at_close(fan, prev.get("done_at")),
                                   "close_at": now.isoformat(),
                                   "close_msg_id": None if mid is None else str(mid)})


async def enter(t: _Turn) -> bool:
    if not t.cfg.rate_on or t.close_outcome not in ("sent", "already"):
        return False
    async with get_session() as s:
        st = state_of(await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id))))
    if not active(st):
        return False
    put_fan_state(t.f, pic_rating.STATE_KEY, st)
    t.out.kind = "rate_wait"
    return True


async def _active_fans(account_id: str, fan_ids=None) -> dict[int, Fan]:
    aid = str(account_id)
    base = select(Fan).where(Fan.account_id == aid, Fan.custom_fields.like(f'%"{pic_rating.STATE_KEY}"%'))
    rows: list[Fan] = []
    async with get_session() as s:
        if fan_ids is None:
            rows = list((await s.execute(base)).scalars().all())
        else:
            ids = sorted({int(x) for x in fan_ids})
            for i in range(0, len(ids), _ID_CHUNK):
                rows.extend((await s.execute(base.where(Fan.fan_id.in_(ids[i:i + _ID_CHUNK])))).scalars().all())
        s.expunge_all()
    return {int(f.fan_id): f for f in rows if active(state_of(f))}


def graduation_listed(fan: Fan | None, entry: tuple[str | None, datetime]) -> bool:
    reason, at = entry
    st = state_of(fan)
    return st.get("graduation_skip_at") == at.isoformat() and reason == (st.get("close_reason") or "info")


async def _close(account_id: str, fan_id: int, st: dict, kind: str) -> bool:
    now = datetime.utcnow()
    aid, fid = str(account_id), int(fan_id)
    expected_close_at = st.get("close_at")
    async with get_session() as s:
        fan = await locked_fan(s, aid, fid)
        if fan is None or not active(cur := state_of(fan)) or (
                expected_close_at is not None and cur.get("close_at") != expected_close_at):
            return False
        reason = cur.get("close_reason") or st.get("close_reason") or "info"
        inserted = await s.scalar(
            sqlite_insert(SkipList)
            .values(account_id=aid, fan_id=fid, reason=reason, added_at=now)
            .on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
            .returning(SkipList.fan_id)
        ) is not None
        from . import wcfi_bot
        patches: dict[str, dict] = {pic_rating.STATE_KEY: {
            "done_at": now.isoformat(), "done_reason": kind, "photo_verdicts": None,
            "graduation_skip_at": now.isoformat() if inserted else None,
        }}
        op = fan_state(fan, wcfi_decide.OPENER_KEY)
        if op.get("discount_due") and op.get("trigger") != wcfi_bot.ASKED_RATED:
            patches[wcfi_decide.OPENER_KEY] = {"discount_due": None}
        pic_rating.apply_patches(fan, patches)
        await wc.ax.enqueue_job(account_id, "gen_info",
                                payload={"force_ids": [fid], "lazy_gates_force": True},
                                session=s)
    return True


async def release(account_id: str, fan_ids) -> int:
    ids = list(fan_ids)
    if not ids:
        return 0
    fans = await _active_fans(account_id, ids)
    n = 0
    for fid, f in fans.items():
        if await _close(account_id, fid, state_of(f), "full_ai"):
            n += 1
    return n


async def sweep(account_id: str, now: datetime, fan_ids=None) -> int:
    fans = await _active_fans(account_id, fan_ids)
    if not fans:
        return 0
    from . import full_ai_owner_io
    claimed, _ = await full_ai_owner_io.stand_down(account_id, list(fans), lane=wc._PURPOSE, with_human=False)
    n = 0
    for fid in claimed:
        if (f := fans.get(int(fid))) is not None and await _close(account_id, int(fid), state_of(f), "full_ai"):
            n += 1
    rest = {fid: f for fid, f in fans.items() if fid not in claimed}
    if not rest:
        return n
    rd = await reads(account_id, rest)
    payers = await wc.content_payer_fans(account_id, set(rest))
    for fid, f in rest.items():
        if rd.get(fid) and rd[fid].flagged:
            continue
        snap = snap_for_fan(f, rd.get(fid), now=now, content_payer=fid in payers, on=True, after=1)
        if snap is not None and (snap.bought or snap.expired):
            if await _close(account_id, fid, state_of(f), "graduated"):
                n += 1
    return n


async def step(t: _Turn, action: str) -> bool:
    if action == "graduate":
        await _end(t, "graduated")
        return True
    if action == "finish":
        st, rated = state_of(t.f), opener_discount_owed(t.f)
        if not (st.get("discount_due", True) or rated) or await _first_discount(t):
            await _end(t, "rated" if st.get("rated_at") or rated else "rated_nopic")
        return True
    if action == "ask":
        return await _ask(t)
    if action == "reask":
        return await _reask_pic(t)
    if action == "nopic":
        if await _operator_since(t, pic_rating.parse_iso(state_of(t.f).get("rate_asked_at"))):
            await _end(t, "graduated")
        elif await _nopic_discount(t):
            await _end(t, "rated_nopic")
        return True
    if action == "offer":
        o = t.c.offer
        return await _ask(t, o.lines, {"ask_trigger": o.trigger, "quoted_cents": o.quoted_cents, "haggle_arm": o.arm})
    if action == "tease":
        return t.cfg.llm_capped and await tease(t)
    if action == "rate":
        return await _rate(t)
    if action == "rerate":
        ready, pic = await screen_pending(t, pic_rating.parse_iso(state_of(t.f).get("close_at")), pic_rating.STATE_KEY)
        if ready and pic is not None and await rate_pic(t, *pic) == "rerated":
            t.out.kind = "rerated"
        return True
    return False


async def _end(t, kind: str) -> None:
    if t.cfg.dry_run:
        t.out.kind = kind
        return
    if await _close(t.cfg.account_id, t.c.fan_id, state_of(t.f), kind):
        t.out.kind = kind
        t.out.newly_skiplisted += 1
    else:
        t.out.kind = "no_anchor"


async def _not_bought(t) -> bool:
    return t.c.fan_id not in await wc.content_payer_fans(t.cfg.account_id, {t.c.fan_id})


async def _ask(t, parts: list[str] | None = None, extra: dict | None = None) -> bool:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    await _send_and_stamp(t, parts or [wcfi_personal_ask.rate_ask(t.cfg.account_id, t.f, t.cfg.settings)],
                          f"wcfi_rate_ask:{t.c.fan_id}:{state_of(t.f).get('close_at')}",
                          lambda _fan, now: {pic_rating.STATE_KEY: {"rate_asked_at": now, "pic_asks": 1, **(extra or {})}},
                          first_lands=True, still=lambda: _not_bought(t), react=True)
    if t.sent_ok:
        t.out.kind = "rate_asked"
    return True


async def _fresh(t: _Turn) -> Fan | None:
    async with get_session() as s:
        return await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id)))


async def _new_pic(t: _Turn, fan, st: dict, anchor: datetime | None = None) -> bool:
    anchor, seen = anchor or _anchor_at(st), pic_rating.seen_ids(fan)
    return anchor is not None and any(
        r.direction == "in" and r.media_count and str(r.message_id) not in seen and newer(st, r.created_at)
        and pic_rating.has_photo(r.raw_json) for r in await _rows_after(t.cfg.account_id, t.c.fan_id, anchor))


async def _nopic_still(t: _Turn, n: int | None = None) -> bool:
    fan = await _fresh(t)
    st = state_of(fan)
    return (fan is not None and (n is None or pic_asks(st) == n - 1) and active(st) and not st.get("rated_at")
            and not discounts(st) and replay_of(st) is None and not pic_rating.flagged(fan)
            and not await _new_pic(t, fan, st)
            and not pic_rating.said_minor(fan, await his_words(t.cfg.account_id, t.c.fan_id)) and await _not_bought(t))


async def _reask_pic(t: _Turn) -> bool:
    st = state_of(t.f)
    if await _operator_since(t, _anchor_at(st)):
        await _end(t, "graduated")
        return True
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    n = pic_asks(st) + 1
    await _send_and_stamp(t, [t.cfg.settings.rate_reask_line], f"wcfi_rate_ask:{t.c.fan_id}:{st.get('close_at')}:{n}",
                          lambda _fan, now: {pic_rating.STATE_KEY: {"pic_asks": n, "pic_reask_at": now}},
                          ledger=True, first_lands=True, still=lambda: _nopic_still(t, n), react=True)
    if t.sent_ok:
        t.out.kind = "rate_pic_reasked"
    return True


async def tease(t: _Turn) -> bool:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    await _send_and_stamp(t, t.c.offer.lines, f"wcfi_haggle_tease:{t.c.fan_id}:{state_of(t.f).get('close_at')}",
                          lambda _fan, now: {pic_rating.STATE_KEY: tease_patch(t.c.offer.trigger, now)},
                          first_lands=True, still=lambda: _not_bought(t))
    if t.sent_ok:
        t.out.kind = "haggle_teased"
    return True


async def nudge(t: _Turn, parts: list[str], landed: list[int]) -> bool:
    n = int(state_of(t.f).get("haggle_nudges") or 0) + 1
    try:
        return await wc._turn_send_bubbles(t, parts, landed, anchor=f"wcfi_haggle_nudge:{t.c.fan_id}:{n}",
                                           ledger=True, still=lambda: _nudge_still(t, n))
    finally:
        if landed:
            await save(t, {"haggle_nudges": n})


async def _nudge_still(t: _Turn, n: int) -> bool:
    async with get_session() as s:
        fan = await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id)))
    st, knobs = state_of(fan), t.cfg.settings
    return (knobs.haggle_nudge_on and n <= knobs.haggle_max_nudges and int(st.get("haggle_nudges") or 0) == n - 1
            and active(st) and not st.get("rated_at") and not discounts(st) and replay_of(st) is None
            and not pic_rating.flagged(fan)
            and not pic_rating.said_minor(fan, await his_words(t.cfg.account_id, t.c.fan_id)) and await _not_bought(t))


async def stamp_tease(t: _Turn) -> None:
    await save(t, tease_patch(t.c.offer.trigger, pic_rating.now_iso()))


async def _send_and_stamp(t: _Turn, parts: list[str], anchor: str, stamp, *, ledger: bool = False,
                          first_lands: bool = False, still=None, react: bool = False) -> bool:
    await wc._turn_mark_read(t)
    if react and not await wcfi_react.first(t, parts, anchor, still=still):
        return False
    landed: list[int] = []
    try:
        await wc._turn_send_bubbles(t, parts, landed, anchor=anchor, ledger=ledger, still=still)
    finally:
        if landed and (first_lands or len(landed) == len(parts)):
            await save_keys(t, lambda fan: stamp(fan, pic_rating.now_iso()))
        if landed:
            await wc._mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
            t.out.replies_sent += 1
    return len(landed) == len(parts)


async def _seen(t, pic_id: int, why: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    await save_keys(t, lambda fan: {key: pic_rating.seen_patch(fan, pic_id, key)})
    log.info("welcome rate pic not rated (%s) account=%s fan=%s msg=%s", why, t.cfg.account_id,
             t.c.fan_id, pic_id)


async def flag(t, key: str, reason: str = pic_rating.FLAGGED, *, why: str | None = None) -> None:
    t.out.kind = "rate_flagged"
    if t.cfg.dry_run:
        return
    aid, fid = t.cfg.account_id, t.c.fan_id
    async with get_session() as s:
        await pic_rating.flag_fan(s, aid, fid, t.now, key=key, reason=reason)
    why = why or ("says he is under 18" if reason == pic_rating.FLAGGED_MINOR else "photo unavailable")
    log.warning("welcome rate flagged for a human (%s; paused, nothing stored) account=%s fan=%s", why, aid, fid)
    t.out.newly_skiplisted += 1


async def _rate(t) -> bool:
    ready, pic = await screen_pending(t, pic_rating.parse_iso(state_of(t.f).get("close_at")), pic_rating.STATE_KEY)
    if not ready:
        return True
    if pic is None:
        return False
    owed = opener_discount_owed(t.f)
    done = await rate_pic(t, *pic)
    if done == "rerated" and not owed or done in ("rated", "rerated") and await _first_discount(t):
        await _end(t, "rated")
    return done != "skipped"


async def _unavailable(t: _Turn, verdicts: dict, attachment: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    pending = verdicts.get(attachment) or {}
    last = pic_rating.parse_iso(pending.get("screened_at"))
    if last is not None and t.now - last < _PIC_RETRY_GAP:
        return
    tries = pending.get("tries", 0) + 1
    if tries >= _PIC_TRIES:
        await flag(t, key)
        return
    verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
    await save(t, {"photo_verdicts": verdicts}, key)


Pic = tuple[int, str, str | None, str, dict[str, Any] | None, dict[str, Any] | None]


def _resting(verdict: dict | None, now: datetime) -> bool:
    last = pic_rating.parse_iso((verdict or {}).get("screened_at"))
    return last is not None and now - last < _PIC_RETRY_GAP


def replay_of(st: dict) -> dict | None:
    p = st.get("pending_rating") or {}
    return p if p.get("parts") and p.get("rec") else None


def face_replay_due(st: dict) -> bool:
    p = st.get("face_plan") or {}
    return bool(not st.get("rated_at") and not st.get("face_reask_at")
                and p.get("pic_id") and p.get("parts") and int(p.get("tries") or 0) < _PIC_TRIES)


def _verdict(v: list) -> tuple[str | None, str, dict[str, Any] | None, dict[str, Any] | None]:
    bucket, desc, fields, extra = [*v, "", None, None][:4]
    return (bucket, desc or "", fields if isinstance(fields, dict) else None,
            extra if isinstance(extra, dict) else None)


async def _rows_after(account_id: str, fan_id: int, anchor: datetime) -> list:
    async with get_session() as s:
        return list((await s.execute(
            select(Message.message_id, Message.direction, Message.body, Message.media_count, Message.raw_json,
                   Message.created_at, Message.automation_kind)
            .where(Message.account_id == str(account_id), Message.fan_id == int(fan_id),
                   Message.is_unsent.is_(False), Message.created_at > anchor)
            .order_by(Message.created_at, Message.message_id))).all())


async def screen_pending(t: _Turn, anchor: datetime | None, key: str, *,
                         face: bool = False) -> tuple[bool, Pic | None]:
    if anchor is None:
        return True, None
    aid, fid = t.cfg.account_id, t.c.fan_id
    st = fan_state(t.f, key)
    seen = pic_rating.seen_ids(t.f)
    verdicts = dict(st.get("photo_verdicts") or {})
    rows = await _rows_after(aid, fid, anchor)
    if not any(r.direction == "in" for r in rows):
        return replay_of(st) is None, None
    if (p := replay_of(st)) is not None:
        pid = int(p["pic_id"])
        live_turn = any(r.direction == "in" and r.message_id == pid for r in pic_rating.current_turn(rows))
        if str(pid) not in seen:
            if live_turn or await asyncio.to_thread(pic_rating.landed_parts, aid, wc._turn_keys(t)[0], fid,
                                                    _rating_anchor(fid, pid), p["parts"][:1]):
                return True, (pid, "", p.get("bucket"), "", None, None)
        await _seen(t, pid, "stale_turn", key)
        return False, None
    if follow(t.f, st, t.now):
        rows = pic_rating.current_turn(rows)

    checked = 0
    pic = None
    for n in range(len(rows) - 1, -1, -1):
        r = rows[n]
        if (r.direction != "in" or not r.media_count or str(r.message_id) in seen
                or not newer(st, r.created_at)):
            continue
        photos = list(pic_rating.photos_of(r.raw_json))
        if not photos:
            continue
        words = _strip_html(r.body).strip()
        for i, photo in enumerate(photos):
            attachment = f"{r.message_id}:{i}:{photo.get('id', '')}"
            verdict = verdicts.get(attachment)
            if isinstance(verdict, list) and not pic_rating.screened(verdict):
                verdict = None
            if verdict is None or isinstance(verdict, dict):
                if not t.cfg.rate_keys or checked >= _PICS_PER_PASS or _resting(verdict, t.now):
                    return False, None
                checked += 1
                image = await pic_rating.fetch_image(t.client, still_url(photo))
                if image is None:
                    await _unavailable(t, verdicts, attachment, key)
                    return False, None
                j = await pic_rating.judge(aid, image, fan_id=fid, words=words)
                if pic_rating.age_gate(j.read, aid, fid):
                    await flag(t, key, pic_rating.FLAGGED_MINOR, why="photo may show someone under 18")
                    return False, None
                tries = (verdict or {}).get("tries", 0) + 1
                if j.bucket is None and tries < _PIC_TRIES:
                    if not t.cfg.dry_run:
                        verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
                        await save(t, {"photo_verdicts": verdicts}, key)
                    return False, None
                keep = j.read is not None and j.bucket in pic_rating.FLATTERING
                extra = pic_rating.record_extra(j.probs, j.read.raw if keep else None)
                if face and (seen_face := pic_rating.face_view(j.read)):
                    extra["face"] = seen_face
                verdict = verdicts[attachment] = [j.bucket, j.read.desc[:600] if keep else "",
                                                  dict(j.read.fields) if keep else None, extra, pic_rating.GATE]
                if not t.cfg.dry_run:
                    await save(t, {"photo_verdicts": verdicts}, key)
            if pic is None:
                pic = (int(r.message_id), words, *_verdict(verdict))
    return True, pic


def _rating_anchor(fan_id: int, pic_id: int) -> str:
    return f"wcfi_rate:{fan_id}:{pic_id}"


async def rate_pic(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None = None, extra: dict[str, Any] | None = None,
                   key: str = pic_rating.STATE_KEY, *, rerate: bool = False) -> str:
    fid = t.c.fan_id
    pending = replay_of(fan_state(t.f, key))
    if pending is not None and pending["pic_id"] == str(pic_id):
        if t.cfg.dry_run:
            t.out.kind, t.out.replies_sent = "dry_run", 1
            return "dry_run"
        pending = {**pending, "tries": pending.get("tries", 0) + 1,
                   "first": pending["first"] and not pic_rating.is_rated(t.f),
                   "second_discount": pending.get("second_discount", rerate)}
        await save(t, {"pending_rating": pending}, key)
    else:
        prepared = await _prepare(t, pic_id, words, bucket, desc, fields, extra, key, rerate)
        if isinstance(prepared, str):
            return prepared
        pending = prepared

    def stamp(fan: Fan, now: str) -> dict[str, dict]:
        patches = pic_rating.rating_patch(fan, pending["rec"])
        keep_due = key == wcfi_decide.OPENER_KEY and not rerate and bool(fan_state(fan, key).get("discount_due"))
        patches[key] = {**patches.get(key, {}), **pic_rating.seen_patch(fan, pic_id, key), "rated_at": now,
                        "discount_due": keep_due or rating_discount_due(
                            fan, t.cfg.settings, first=pending["first"],
                            second=bool(pending.get("second_discount")))}
        return patches

    if not await _send_and_stamp(t, pending["parts"], _rating_anchor(fid, pic_id), stamp, ledger=True):
        if pending["tries"] >= _PIC_TRIES:
            await _seen(t, pic_id, "send_failed", key)
        return "unsent"
    return "rated" if pending["first"] else "rerated"


async def _prepare(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None, extra: dict[str, Any] | None, key: str,
                   rerate: bool = False) -> dict | str:
    verdict = pic_rating.pic_verdict(t.f, bucket, reasked=bool(fan_state(t.f, key).get("reask_at")))
    if verdict is pic_rating.PicAction.REASK:
        return await _reask(t, pic_id, key)
    if verdict is pic_rating.PicAction.SKIP:
        await _seen(t, pic_id, bucket or "no_answer", key)
        return "skipped"
    pending = fan_state(t.f, key).get("pending_rating") or {}
    tries = pending.get("tries", 0) if pending.get("pic_id") == str(pic_id) else 0
    if tries >= _PIC_TRIES:
        await _seen(t, pic_id, "rate_exhausted", key)
        return "skipped"
    pending = {"pic_id": str(pic_id), "bucket": bucket, "tries": tries}
    if not t.cfg.dry_run:
        pending["tries"] += 1
        await save(t, {"pending_rating": pending}, key)
    package = (extra or {}).get("kind") == "package"
    parts = await write_rating(t, verdict.bucket, desc, words, fields=fields, prev=verdict.prev,
                               face=(extra or {}).get("face") if package else None)
    if not parts:
        if pending["tries"] < _PIC_TRIES and not t.cfg.dry_run:
            return "blocked"
        await _seen(t, pic_id, "write_failed", key)
        return "skipped"
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    pending = {**pending, "parts": parts, "first": verdict.first and not rerate, "second_discount": rerate,
               "rec": pic_rating.rating_record(verdict.bucket, desc, fields or pic_rating.blank_fields(),
                                               pic_rating.now_iso(), extra)}
    await save(t, {"pending_rating": pending}, key)
    return pending


def photo_kind(bucket: str | None, face: dict[str, Any] | None) -> str | None:
    face = face or {}
    if bucket in pic_rating.FLATTERING:
        return "package" if face.get("visible") == "yes" and face.get("same_photo") == "yes" else "dick"
    return "face" if face.get("visible") == "yes" else None


def package_plan(bucket: str | None, face: dict[str, Any] | None, face_reasked: bool) -> tuple[str | None, str | None]:
    kind = photo_kind(bucket, face)
    if kind == "face":
        return kind, "face_only" if face_reasked else "face_reask"
    return kind, None


def package_extra(extra: dict[str, Any] | None, kind: str | None, face: dict[str, Any] | None) -> dict[str, Any]:
    if kind is None:
        return dict(extra or {})
    return {**(extra or {}), "kind": kind, **({"face": face} if face else {})}


_FACE_PREFIX = "send me one with ur face AND ur dick "
_FACE_TAILS = (" and if i like ", " and ill rate ")


def face_only_ask(line: str) -> str:
    if wcfi_settings.FACE_AND_DICK_ASK in line:
        return line.replace(wcfi_settings.FACE_AND_DICK_ASK, wcfi_settings.FACE_ONLY_ASK, 1)
    if line.startswith(_FACE_PREFIX):
        for tail in _FACE_TAILS:
            if (idx := line.find(tail, len(_FACE_PREFIX))) != -1:
                return f"{wcfi_settings.FACE_ONLY_ASK}{line[idx:]}"
    return line


async def face_only(t: _Turn, pic_id: int, words: str, face: dict[str, Any], step: str, *, key: str,
                    reask_line: str | None) -> bool:
    if step == "face_only":
        if not t.cfg.dry_run:
            await save_keys(t, lambda fan: {key: {
                **pic_rating.seen_patch(fan, pic_id, key), "done_at": pic_rating.now_iso(),
                "done_reason": "face_only"}})
        t.out.kind = "face_only"
        return False
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    plan = fan_state(t.f, key).get("face_plan") or {}
    if plan.get("pic_id") == str(pic_id) and plan.get("parts"):
        parts, tries = list(plan["parts"]), int(plan.get("tries") or 0)
    else:
        parts, tries = [*await write_face(t, face, words), *([face_only_ask(reask_line)] if reask_line else [])], 0
        if not parts:
            return False
    await save(t, {"face_plan": {"pic_id": str(pic_id), "parts": parts, "tries": tries + 1}}, key)
    sent = await _send_and_stamp(
        t, parts, f"{'wcfi_bot' if key == wcfi_decide.OPENER_KEY else key}_face:{t.c.fan_id}:{pic_id}",
        lambda fan, now: {key: {**pic_rating.seen_patch(fan, pic_id, key), "face_reask_at": now,
                                "reask_at": now, "face_plan": None}}, ledger=True)
    if not sent and tries + 1 >= _PIC_TRIES:
        await _seen(t, pic_id, "send_failed", key)
    if t.sent_ok:
        t.out.kind = "face_reask"
    return True


async def package_step(t: _Turn, pic: Pic, key: str, reask_line: str | None) -> Pic | bool:
    pid, words, bucket, _desc, _fields, extra = pic
    face = (extra or {}).get("face")
    kind, step = package_plan(bucket, face, bool(fan_state(t.f, key).get("face_reask_at")))
    if step is not None:
        return await face_only(t, pid, words, face, step, key=key, reask_line=reask_line)
    return pic if kind is None else (*pic[:5], package_extra(extra, kind, face))


async def _reask(t: _Turn, pic_id: int, key: str) -> str:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    await _send_and_stamp(t, [t.cfg.settings.rate_unclear_line], f"wcfi_rate_reask:{t.c.fan_id}:{pic_id}",
                          lambda fan, now: {key: {**pic_rating.seen_patch(fan, pic_id, key), "reask_at": now,
                                                  "face_plan": None}})
    if not t.sent_ok:
        return "unsent"
    t.out.kind = "rate_reasked"
    return "reasked"


async def _write(t: _Turn, what: str, messages, descs: list[str], *, purpose: str | None, lang: str | None,
                 multiline: bool) -> list[str] | None:
    cfg = t.cfg
    purpose = purpose or wc._PURPOSE
    lang = lang or _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    try:
        res = await freed_chat(
            budget_s=INLINE_MAX_S, model=cfg.model, messages=messages(lang),
            purpose=purpose, account_id=cfg.account_id, fan_id=t.c.fan_id,
            temperature=cfg.settings.reply_temperature)
    except (run_slot.SlotLost, LLMCapExceeded, LLMKeyError):
        raise
    except Exception:
        log.warning("welcome %s writer failed account=%s fan=%s", what, cfg.account_id, t.c.fan_id, exc_info=True)
        return None
    raw, _ = await wc._turn_tag_and_finalize(t, (res.content or "").strip(), "skip", lang, purpose=purpose)
    if not pic_rating.leaks(raw, descs):
        parts = await wc._turn_shape(t, raw, lang, None, multiline=multiline)
        if not parts or not pic_rating.leaks("\n".join(parts), descs):
            return parts
    t.out.kind = "rate_leak"
    log.warning("welcome %s writer echoed its input, dropped account=%s fan=%s", what, cfg.account_id, t.c.fan_id)
    return None


async def write_rating(t: _Turn, bucket: str, desc: str, words: str, *, fields: dict[str, Any] | None = None,
                       purpose: str | None = None, lang: str | None = None,
                       prev: dict[str, Any] | None = None, face: dict[str, Any] | None = None) -> list[str] | None:
    cfg = t.cfg
    parts = await _write(
        t, "rate", lambda lang: pic_rating.rating_messages(cfg.persona, cfg.guardrail, bucket, desc, words, lang,
                                                          fields, prev, face),
        [desc, str((prev or {}).get("desc") or "")], purpose=purpose, lang=lang, multiline=True)
    return [wcfi_style.rating_html(p) for p in parts] if parts and cfg.settings.rich_rate_on else parts


async def write_face(t: _Turn, face: dict[str, Any] | None, words: str, *, purpose: str | None = None,
                     lang: str | None = None) -> list[str]:
    cfg = t.cfg
    return await _write(
        t, "face line", lambda lang: pic_rating.face_messages(cfg.persona, cfg.guardrail, face, words, lang),
        [], purpose=purpose, lang=lang, multiline=False) or []


async def _paid(account_id: str, st: dict, extra: Collection[int] = ()) -> bool:
    ids = {m for k in _PAID_KEYS if (m := _msg_id(st.get(k))) is not None}
    ids |= set(extra)
    if not ids:
        return False
    async with get_session() as s:
        return (await s.execute(select(Message.message_id).where(
            Message.account_id == str(account_id), Message.message_id.in_(ids),
            Message.is_paid.is_(True)).limit(1))).scalar() is not None


class _DiscountStamps:
    label = "discount PPV"
    replayed = False

    def __init__(self, t, slot: int, extra: Collection[int] = ()):
        self.t, self.p, self.extra = t, _slot(slot), extra
        self.msg_id: str | None = None

    async def read(self) -> tuple[bool, datetime | None]:
        async with get_session() as s:
            fan = await s.get(Fan, (str(self.t.cfg.account_id), int(self.t.c.fan_id)))
        st = state_of(fan)
        return (bool(st.get(f"{self.p}_at")),
                pic_rating.parse_iso(st.get(f"{self.p}_sending_at")))

    async def start(self, at: datetime | None, ppv: Any, *, tries: int = 0) -> None:
        p = self.p
        await save(self.t, {f"{p}_sending_at": at.isoformat() if at else None, f"{p}_tries": tries,
                            f"{p}_payload": ppv.held() if ppv is not None else None,
                            f"{p}_ledger": True if at and send_ops.cells() else None})

    async def still_due(self) -> bool:
        return not await _paid(self.t.cfg.account_id, state_of(self.t.f), self.extra)

    async def done(self, now: datetime, msg_id, ppv: Any) -> None:
        self.msg_id, p, at = None if msg_id is None else str(msg_id), self.p, now.isoformat(timespec="seconds")
        cents = int(getattr(ppv, "price_cents", 0) or 0) or None
        await save(self.t, {f"{p}_at": at, f"{p}_msg_id": self.msg_id, f"{p}_cents": cents,
                            f"{p}_sending_at": None, f"{p}_payload": None, f"{p}_ledger": None})

    def anchor(self, at: datetime) -> str:
        return f"rate_{self.p}:{at.isoformat()}"


class _NopicStamps(_DiscountStamps):
    def __init__(self, t, slot: int, extra: Collection[int], still):
        super().__init__(t, slot, extra)
        self.still = still

    async def still_due(self) -> bool:
        return await super().still_due() and await self.still()


async def _operator_since(t, at: datetime | None) -> bool:
    if at is None:
        return False
    q = select(Message.message_id).where(
        Message.account_id == t.cfg.account_id, Message.fan_id == t.c.fan_id, Message.created_at >= at,
        Message.direction == "out", Message.automation_kind.is_(None), Message.mass_run_id.is_(None),
        Message.is_unsent.is_(False))
    if t.sent_ids:
        q = q.where(Message.message_id.notin_(t.sent_ids))
    async with get_session() as s:
        return (await s.execute(q.limit(1))).scalar() is not None


def _msg_id(v: Any) -> int | None:
    return int(v) if str(v or "").isdigit() else None


async def _other_slot_ids(t, st: dict, slot: int, media: list[int]) -> set[int]:
    others = [n for n in SLOTS if n != slot]
    ids = {m for n in others if (m := _msg_id(st.get(f"{_slot(n)}_msg_id"))) is not None}
    if not any(st.get(f"{_slot(n)}_at") and _msg_id(st.get(f"{_slot(n)}_msg_id")) is None for n in others):
        return ids
    async with get_session() as s:
        rows = (await s.execute(select(Message.message_id, Message.media_ids).where(
            Message.account_id == t.cfg.account_id, Message.fan_id == t.c.fan_id, Message.direction == "out",
            Message.is_unsent.is_(False), Message.price_cents > 0))).all()
    return ids | {int(mid) for mid, raw in rows if wcfi_offers._ids(raw) == sorted(media)}


async def _first_sent_cents(account_id: str, fan_id: int, st: dict) -> int:
    if c := int(st.get(f"{_slot(1)}_cents") or 0):
        return c
    if (mid := _msg_id(st.get(f"{_slot(1)}_msg_id"))) is None:
        return 0
    async with get_session() as s:
        val = (await s.execute(select(Message.price_cents).where(
            Message.account_id == str(account_id), Message.fan_id == int(fan_id),
            Message.message_id == mid, Message.is_unsent.is_(False)).limit(1))).scalar()
    return int(val or 0)


async def _discount(t, slot: int, *, since: datetime | None, anchor: datetime | None, key: str, face: bool,
                    still=None) -> str:
    aid, fid, st, p = t.cfg.account_id, t.c.fan_id, state_of(t.f), _slot(slot)
    if st.get(f"{p}_at") or discounts(st) >= len(SLOTS) or await _operator_since(t, since):
        return "already"
    close = fan_state(t.f, wcfi_offers.STATE_KEY)
    op = fan_state(t.f, key)
    nopic = still is not None
    caption = None if not nopic else nopic_caption(t.cfg.settings, op)
    calc_st = st
    if slot == 2 and not st.get(f"{_slot(1)}_cents"):
        if prev := await _first_sent_cents(aid, fid, st):
            calc_st = {**st, f"{_slot(1)}_cents": prev}
    quoted = int(op.get("quoted_cents") or 0) if slot == 2 else 0
    if held := st.get(f"{p}_payload"):
        media, cents, text = held["media_ids"], held["price_cents"], held["text"]
    elif offer := discount_offer_for(slot, close, calc_st, t.cfg.settings, caption, quoted_cents=quoted):
        media, cents, text, _ = offer
        text = wcfi_style.drop_repeat_emoji([text], _strip_html(t.last_sent) or wc.last_out(t.c))[0]
    else:
        media, cents, text = [], 0, ""
    others = await _other_slot_ids(t, st, slot, media)
    if await _paid(aid, st, others):
        return "already"
    if not media:
        return "ineligible"
    if st.get(f"{p}_sending_at") and not st.get(f"{p}_ledger") and send_ops.cells():
        log.warning("welcome rate discount PPV slot=%d reserved without the send ledger: not resent account=%s fan=%s",
                    slot, aid, fid)
        return "uncertain"
    if reason := burst_refusal(aid, fid, [{"media_files": media, "price": cents / 100}]):
        t.out.kind, t.out.refused = "refused", reason
        return "unsent"
    bundle, close_mid = wcfi_offers.bundle_close(close, st.get("close_msg_id"))
    ppv = wc._ClosingPPV(text, media, cents, bundle=bundle, tries=int(st.get(f"{p}_tries") or 0),
                         tiers=wcfi_bundle.tiers_from(close.get("tiers")), wide=wc._wide_of(close.get("wide")))
    exclude = others | ({close_mid} if close_mid is not None else set())

    ready, pic = await screen_pending(t, anchor, key, face=face)
    if not ready:
        return "unsent"
    if nopic and pic is not None:
        return "pic"

    stamps = _NopicStamps(t, slot, others, still) if nopic else _DiscountStamps(t, slot, others)
    outcome = await wc._send_closing_ppv(t.client, aid, fid, ppv, dry_run=t.cfg.dry_run,
                                         anchor_at=t.c.last_in_at,
                                         check_turn=lambda: wc._check_turn(t, media=True), stamps=stamps,
                                         revalidate=wc._bundle_recheck(t, ppv, exclude_message_ids=exclude))
    if outcome == "sent":
        t.out.replies_sent += 1
        t.sent_ok = True
    elif outcome == "dry_run":
        t.out.kind, t.out.replies_sent = "dry_run", 1
    elif outcome in ("failed", "unsent"):
        t.out.errors += 1
    log.info("welcome rate discount PPV %s slot=%d account=%s fan=%s price_cents=%d", outcome, slot, aid, fid, cents)
    return outcome


async def _first_discount(t: _Turn) -> bool:
    st = state_of(t.f)
    close_at = pic_rating.parse_iso(st.get("close_at"))
    return discount_settled(await _discount(t, 1, since=pic_rating.parse_iso(st.get("rated_at")) or close_at,
                                            anchor=close_at, key=pic_rating.STATE_KEY, face=False))


async def _nopic_discount(t: _Turn) -> bool:
    st = state_of(t.f)
    if not st.get(f"{_slot(1)}_payload") and not await _nopic_still(t):
        return False
    outcome = await _discount(t, 1, since=pic_rating.parse_iso(st.get("rate_asked_at")),
                              anchor=pic_rating.parse_iso(st.get("close_at")), key=pic_rating.STATE_KEY, face=False,
                              still=lambda: _nopic_still(t))
    return discount_settled(outcome) and not (outcome == "ineligible" and not await _nopic_still(t))


async def second_discount(t: _Turn, anchor: datetime | None, still=None) -> bool:
    op = fan_state(t.f, wcfi_decide.OPENER_KEY)
    since = pic_rating.parse_iso(op.get("asked_rated_at")) if still else min(
        (x for x in map(pic_rating.parse_iso, (op.get("pic_at"), op.get("rated_at"))) if x is not None), default=None)
    outcome = await _discount(t, 2, since=since, anchor=anchor, key=wcfi_decide.OPENER_KEY, face=True, still=still)
    done = discount_settled(outcome) and not (outcome == "failed" and state_of(t.f).get(f"{_slot(2)}_sending_at"))
    if done and not t.cfg.dry_run:
        await save(t, {"discount_due": None}, wcfi_decide.OPENER_KEY)
    return done
