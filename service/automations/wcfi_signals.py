from __future__ import annotations

import asyncio
import copy
import functools
import json
import logging
import time
import weakref
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import and_, or_, select

from db.engine import get_session
from db.models import Fan, Message

from . import _jev, _outbound_guard, _router_jev, pic_rating, wcfi_bot, wcfi_decide, wcfi_price, wcfi_rate, wcfi_react
from ._router_jev import GateError
from ._skiplist import should_skip_muted_creator
from ._textutil import is_substantive_msg
from .fan_state import fan_state, locked_fan, put_fan_state

log = logging.getLogger(__name__)

MODEL = _jev.WCFI_MODEL
TIMEOUT_S = _jev.WCFI_TIMEOUT_S
MAX_RETRIES = _jev.WCFI_RETRIES
WALL_S = _jev.WCFI_WALL_S
SWEEP_CAP = 20
DEADLINE_S = 20.0
MAX_FAILURES = 3
UNSAVED_CAP = 5
THREAD_LINES = 12
STATE_KEY = "wcfi_signals"
PRICE = "price_reaction"
PRICE_BAR = f"{PRICE}.wants_lower"
UNDER18 = "says_under_18"
MINOR_BAR = f"{UNDER18}.true"
BOT = "asks_if_ai"
BOT_BAR = f"{BOT}.true"
CONTENT = "wants_content"
CONTENT_BAR = f"{CONTENT}.true"
TALK = (BOT, CONTENT)
STOP = "stop"
STOP_BAR = f"{STOP}.true"
STOPPED = "stopped"

QUESTIONS: dict[str, dict[str, Any]] = {
    PRICE: {"kind": "choice", "instructions": (
        "She just sent him locked paid content; `ppv` says what and the price, and he has not paid. "
        "Read only `fan_new_messages`, the newest thing he wrote. What is he doing about the price of her locked "
        "content? Read slang and typos the way a chatter would ('lowwer' = lower, 'sooo much' right after a price "
        "= so much money)."), "criteria": {
        "wants_lower": "He says the price of her locked content is a lot or too high for him, reacts to the amount "
                       "with shock ('95??', 'u crazy'), says he can't or won't pay that much, or asks her for "
                       "cheaper, lower, less, a discount, a deal or a lower amount for it",
        "refuses_or_accepts": "He turns down a discount, says he does not need one or will pay the full price, "
                              "or thanks her for a discount or deal",
        "asks_price": "He asks how much something costs or what the price is",
        "other_cost": "He talks about what something else costs, not her content: gas, rent, bills, travel, "
                      "tickets or another purchase, even with words like cheaper or so much",
        "other": "Anything else: flirting, compliments (even 'ur too much'), or talk about the content, her or "
                 "himself"}},
    UNDER18: {"kind": "choice", "instructions": (
        "In `thread` or `fan_new_messages`, does the fan say that he himself is under 18 years old?"), "criteria": {
        "true": "He gives his own age as under 18, says he is a minor, in middle or high school, or not 18 yet",
        "false": "He says he is 18 or older, gives no age, or mentions the age of someone else"}},
    BOT: {"kind": "choice", "instructions": (
        "In `fan_new_messages`, does the fan ask or suggest that she is a bot or an AI rather than a real "
        "person?"), "criteria": {
        "true": "He asks if she is real, a bot, an AI or ChatGPT, or says her replies sound automated or "
                "copy-pasted",
        "false": "He talks to her as the real person she is, even if he asks personal questions or asked whether "
                 "she is real earlier in `thread`"}},
    CONTENT: {"kind": "choice", "instructions": (
        "In `fan_new_messages`, does the fan say he wants to see or get her photos, videos or body now?"),
        "criteria": {
        "true": "He says show me, send me, let me see, can I see, I want to see your body or a part of it, or asks "
                "where her content is or how to unlock it",
        "false": "He only compliments her, says what he would do to her, asks what kind of content she makes, or "
                 "offers to send her his own pics"}},
    STOP: {"kind": "choice", "instructions": _router_jev.QUESTIONS[STOP]["instructions"], "criteria": {
        "true": _router_jev.QUESTIONS[STOP]["criteria"]["true"],
        "false": "He keeps the chat going, even if he is short or rude, says he is not buying, or says he is busy "
                 "and will talk later; or he says stop playfully while flirting, like stop teasing me, stop it "
                 "you're too hot, omg stop you're making me blush, or don't stop"}},
}
THRESHOLDS: dict[str, float] = {PRICE_BAR: 0.46, MINOR_BAR: 0.87, BOT_BAR: 0.43, CONTENT_BAR: 0.69,
                                STOP_BAR: _router_jev.THRESHOLDS[STOP]}

_inflight: dict[tuple, asyncio.Future] = {}
_commit_locks: weakref.WeakValueDictionary[tuple, asyncio.Lock] = weakref.WeakValueDictionary()
_unsaved: dict[tuple[str, int], dict] = {}


class BadAnswer(GateError):
    pass


class Signal(NamedTuple):
    price_ask: bool
    probs: dict
    fallback: str | None = None
    bot: bool = False
    content: bool = False
    talk_fallback: str | None = None
    stop: bool = False


class _Pending(NamedTuple):
    fid: int
    c: Any
    v: Any
    f: Any
    ppv: str | None
    minor: bool
    qs: tuple[str, ...]
    have: dict
    rows: list[tuple[str, str]]
    turn: list[str]
    recheck: bool = False


enabled = _jev.wcfi_on


@functools.cache
def _log_off() -> None:
    log.info("wcfi_sig off reason=WCFI_JEV_SIGNALS=0")


def question_version(qid: str) -> str:
    return _jev.pin(MODEL, qid, QUESTIONS[qid], {k: v for k, v in THRESHOLDS.items() if k.startswith(qid + ".")})


def due(f, c, settings, *, now: datetime, payer: bool = False, blocked: bool = False) -> str | None:
    if f is None or payer or blocked or c.last_dir != "in" or getattr(c, "turn_photo", False):
        return None
    turn = _turn_rows(c)
    if not turn or not is_substantive_msg(turn[-1][1]):
        return None
    if (f.automation_paused_until and f.automation_paused_until > now) or should_skip_muted_creator(f) \
            or pic_rating.flagged(f):
        return None
    if human_since_done(f, c):
        return None
    return wcfi_price._ppv(f, c, settings, now)


def human_since_done(f, c) -> bool:
    done = pic_rating.parse_iso(wcfi_rate.state_of(f).get("done_at"))
    op = getattr(c, "last_operator_key", None)
    return done is not None and op is not None and op[0] >= done


def minor_due(f, c, *, now: datetime, blocked: bool = False) -> bool:
    if f is None or blocked or c.last_dir != "in" or pic_rating.recorded_minor(f) or pic_rating.flagged(f):
        return False
    if (f.automation_paused_until and f.automation_paused_until > now) or should_skip_muted_creator(f):
        return False
    return any(is_substantive_msg(t) for _, t in _turn_rows(c, True))


def _due_set(ppv: str | None, minor: bool) -> tuple[str, ...]:
    return (PRICE,) * bool(ppv) + ((UNDER18, *TALK, STOP) if minor else ())


def _turn_rows(c, typed: bool = False) -> list[tuple[str, str]]:
    msgs, ids = wcfi_bot.his_turn(c), list(getattr(c, "msg_ids", ()))
    if len(ids) != len(c.messages):
        return []
    said = (getattr(c, "said", None) or {}) if typed else {}
    rows = []
    for i in range(len(msgs) - 1, -1, -1):
        d, text = msgs[i]
        if d != "in":
            break
        rows.append((str(ids[i]), said.get(ids[i], text) or ""))
    return rows[::-1]


def typed_words(c) -> str:
    return "\n".join(t for _, t in _turn_rows(c, True))


def _current(saved: dict) -> list[str]:
    v = saved.get("versions") or {PRICE: saved.get("version")}
    return [q for q in QUESTIONS if q in (saved.get("probs") or {}) and v.get(q) == question_version(q)]


def _have(saved: dict, turn: list[str]) -> dict:
    if not turn or saved.get("turn") != turn or saved.get("model") != MODEL:
        return {}
    return {q: saved["probs"][q] for q in _current(saved)}


def _carried(saved: dict, turn: list[str]) -> dict:
    old = saved.get("turn") or []
    if not old or len(old) >= len(turn) or turn[:len(old)] != old or saved.get("model") != MODEL:
        return {}
    return {BOT: saved["probs"][BOT]} if BOT in _current(saved) and _yes(saved["probs"], BOT) else {}


def _stop_prefix(saved: dict, turn: list[str]) -> bool:
    old = saved.get("turn") or []
    return (bool(old) and len(old) < len(turn) and turn[:len(old)] == old
            and saved.get("model") == MODEL and STOP in _current(saved) and _yes(saved["probs"], STOP))


def _pushback(probs: dict) -> bool:
    return float((probs.get(PRICE) or {}).get("wants_lower") or 0) >= THRESHOLDS[PRICE_BAR]


def _yes(probs: dict, q: str) -> bool:
    return float((probs.get(q) or {}).get("true") or 0) >= THRESHOLDS[f"{q}.true"]


def _mark(f, saved: dict) -> bool:
    if f is None or not _yes(saved["probs"], UNDER18) or fan_state(f, pic_rating.MINOR_KEY):
        return False
    put_fan_state(f, pic_rating.MINOR_KEY, {"turn": saved["turn"], "version": question_version(UNDER18),
                                            "p": round(float(saved["probs"][UNDER18]["true"]), 4)})
    return True


def answer(c) -> Signal:
    if (sig := getattr(c, "signal", None)) is not None:
        return sig
    log.info("wcfi_sig unseen fan=%s", c.fan_id)
    return Signal(False, {}, "unseen", talk_fallback="unseen")


NO_CALL = frozenset({"off", "no_key", "dry_run"})
DRY_RUN = Signal(False, {}, "dry_run", talk_fallback="dry_run")


def talk_ok(sig: Signal) -> bool:
    return sig.talk_fallback is None


def money_ok(sig: Signal) -> bool:
    return not sig.bot and talk_ok(sig)


def held_steps(sig: Signal) -> frozenset[str]:
    if money_ok(sig):
        return frozenset()
    return wcfi_decide.DISCOUNT_STEPS if not sig.bot and sig.talk_fallback in NO_CALL else wcfi_decide.MONEY_STEPS


def content_at(c) -> int | None:
    return c.fan_msg_n if answer(c).content else None


def _dark(sig: Signal, why: str | None) -> Signal:
    return sig._replace(talk_fallback=why) if why and sig.talk_fallback is None else sig


def _off_platform(rows) -> bool:
    return any(_outbound_guard.scan_offplatform(t) for _, t in rows)


def _signal(ppv: str | None, minor: bool, probs: dict, why: str, price_why: str | None = None, *, rows) -> Signal:
    content = _yes(probs, CONTENT) and not _off_platform(rows)
    said = (_yes(probs, BOT), content, None if all(q in probs for q in TALK) else why,
            _yes(probs, STOP)) if minor else ()
    if not ppv:
        return Signal(False, {}, "not_due", *said)
    if PRICE in probs:
        return Signal(_pushback(probs), probs, None, *said)
    return Signal(False, {}, price_why or why, *said)


def _as_asked(c, f, handoff_ids):
    v = copy.copy(c)
    wcfi_react.reopen(v, f)
    if v.turn.admit(v.fan_id, handoff_ids) is not None:
        v.last_dir, v.handoff_index = "in", v.last_worded_index
    return v


def _reason(e: Exception) -> str:
    if str(e).startswith("no TypeSafe key"):
        return "no_key"
    name = type(e.__cause__ or e).__name__
    return "timeout" if "timeout" in name.lower() else f"error:{name}"


_client = _jev.wcfi_client


def _valid(res: Any, qid: str) -> dict[str, float] | None:
    return _jev.choice_probs(res, qid, QUESTIONS[qid]["criteria"])


async def _ask(st: dict[str, Any], account_id: str, qs: tuple[str, ...]) -> dict[str, dict[str, float]]:
    from typesafe_sdk import Choice
    q = {qid: Choice(instructions=QUESTIONS[qid]["instructions"], criteria=QUESTIONS[qid]["criteria"])
         for qid in qs}
    res, _ = await _jev.ask_one(_client, account_id, st, q, MODEL, WALL_S, GateError)
    probs = {qid: p for qid in q if (p := _valid(res, qid)) is not None}
    if not probs:
        raise BadAnswer("BadAnswer")
    return probs


async def _shared(k: tuple, make) -> Any:
    fut = _inflight.get(k)
    if fut is None:
        fut = _inflight[k] = asyncio.ensure_future(make())
        fut.add_done_callback(lambda _: _inflight.pop(k, None))
    return await asyncio.shield(fut)


async def _fresh(account_id: str, fan_id: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (str(account_id), int(fan_id))), STATE_KEY)


async def _resolve(account_id: str, fid: int, c, ppv: str | None, qs: tuple[str, ...],
                   rows: list[tuple[str, str]], now: datetime) -> tuple[dict, bool, bool]:
    turn = [i for i, _ in rows]
    fresh = await _fresh(account_id, fid)
    rem = tuple(q for q in qs if q not in _have(fresh, turn))
    if not rem or rem == (STOP,):
        return fresh, False, True
    probs = await _ask(await _state(account_id, c, ppv, rows, now), account_id, rem)
    saved = {"turn": turn, "model": MODEL, "versions": {q: question_version(q) for q in probs}, "probs": probs}
    for _ in range(2 if _yes(probs, UNDER18) else 1):
        try:
            return await _commit(account_id, fid, saved) or saved, True, True
        except Exception as e:
            log.info("wcfi_sig save_failed account=%s fan=%s reason=save:%s", account_id, fid, type(e).__name__)
    if _yes(probs, UNDER18):
        _keep((str(account_id), int(fid)), saved)
    return saved, True, False


def _keep(k: tuple[str, int], saved: dict) -> None:
    _unsaved.pop(k, None)
    _unsaved[k] = saved
    mine = [x for x in _unsaved if x[0] == k[0]]
    for old in mine[:max(0, len(mine) - UNSAVED_CAP)]:
        _unsaved.pop(old, None)
        log.info("wcfi_sig unsaved_dropped account=%s fan=%s", old[0], old[1])


async def _save_unsaved(account_id: str, fans: dict, end: float) -> bool:
    mine = [(k, v) for k, v in _unsaved.items() if k[0] == str(account_id)]
    for k, saved in mine:
        _mark(fans.get(k[1]), saved)
    awaited = False
    for k, saved in mine:
        if time.monotonic() >= end:
            break
        if k not in _unsaved:
            continue
        awaited = True
        try:
            if await _commit(account_id, k[1], saved) is not None:
                _unsaved.pop(k, None)
        except Exception as e:
            log.info("wcfi_sig save_failed account=%s fan=%s reason=save:%s", account_id, k[1], type(e).__name__)
    return awaited


def _merge(have: dict, saved: dict) -> dict:
    if any(have.get(k) != saved[k] for k in ("turn", "model")):
        return saved
    probs = {**saved["probs"], **{q: have["probs"][q] for q in _current(have)
                                  if not (q == UNDER18 and _yes(saved["probs"], UNDER18))}}
    return {**saved, "versions": {q: question_version(q) for q in probs}, "probs": probs}


async def _commit(account_id: str, fid: int, saved: dict) -> dict | None:
    k = (str(account_id), int(fid))
    lock = _commit_locks.get(k)
    if lock is None:
        lock = _commit_locks[k] = asyncio.Lock()
    async with lock, get_session() as s:
        fan = await locked_fan(s, account_id, fid)
        if fan is None:
            return None
        flagged = _mark(fan, saved)
        have = fan_state(fan, STATE_KEY)
        newer = max(map(int, have.get("turn") or ()), default=-1) > max(map(int, saved["turn"]))
        if newer and not flagged:
            return saved
        if not newer:
            saved = _merge(have, saved)
            put_fan_state(fan, STATE_KEY, saved)
        await s.commit()
        return saved


async def _thread(account_id: str, fan_id: int, first_id: str, now: datetime) -> list[dict[str, Any]]:
    m = Message
    mine = (m.account_id == str(account_id), m.fan_id == int(fan_id))
    async with get_session() as s:
        first = (await s.execute(select(m.created_at).where(*mine, m.message_id == int(first_id)))).scalar()
        if first is None:
            return []
        rows = (await s.execute(select(m).where(
            *mine, m.is_unsent.is_(False),
            or_(m.created_at < first, and_(m.created_at == first, m.message_id < int(first_id))))
            .order_by(m.created_at.desc(), m.message_id.desc()).limit(THREAD_LINES))).scalars().all()
    return _router_jev.thread(list(reversed(rows)), now)


def _st(rows: list[tuple[str, str]], ppv: str | None, c, thread: list) -> dict[str, Any]:
    return {"fan_new_messages": "\n".join(x for _, t in rows if (x := t.strip())),
            **({"ppv": ppv} if ppv else {}),
            "her_last_line": wcfi_price._her_last(c), "thread": thread}


async def _state(account_id: str, c, ppv: str | None, rows: list[tuple[str, str]], now: datetime) -> dict[str, Any]:
    return _st(rows, ppv, c, await _thread(account_id, c.fan_id, rows[0][0], now))


def _diff(account_id: str, c, probs: dict | None, ms: int, fallback: str | None, qs=(PRICE,)) -> None:
    regex = pic_rating.under_18(typed_words(c))
    jev = _yes(probs, UNDER18) if UNDER18 in qs and UNDER18 in (probs or {}) else None
    if fallback is None and (UNDER18 not in qs or jev == regex):
        return
    log.info("wcfi_sig_diff account=%s fan=%s questions=%s probs=%s under18_jev=%s under18_regex=%s model=%s "
             "version=%s ms=%d fallback=%s", account_id, c.fan_id, ",".join(qs),
             json.dumps(probs or {}, sort_keys=True), jev, regex, MODEL, ",".join(question_version(q) for q in qs),
             ms, fallback)


async def ask_unsaved(account_id: str, c, f, settings, *, keys: bool, now: datetime, paid: bool) -> Signal:
    sig = await _unsaved_signal(account_id, c, f, settings, keys=keys, now=now, paid=paid)
    return _dark(sig, "off" if not enabled() else None if keys or await _jev.has_key(account_id) else "no_key")


async def _unsaved_signal(account_id: str, c, f, settings, *, keys: bool, now: datetime, paid: bool) -> Signal:
    ppv, minor, rows = due(f, c, settings, now=now, payer=paid), minor_due(f, c, now=now), _turn_rows(c, True)
    pw = None if keys else "no_key"
    if ppv is None and not minor:
        return Signal(False, {}, "not_due")
    if not enabled():
        _log_off()
        return _signal(ppv, minor, {}, "off", rows=rows)
    qs = tuple(q for q in _due_set(ppv, minor) if q != PRICE or keys)
    if not qs or not (keys or await _jev.has_key(account_id)):
        return _signal(ppv, minor, {}, "no_key", rows=rows)
    turn = wcfi_bot.his_turn(c)
    thread = [{"from": "her" if d == "out" else "fan", "text": t, "when": "minutes before"}
              for d, t in turn[:len(turn) - len(rows)][-THREAD_LINES:] if t]
    try:
        probs = await _ask(_st(rows, ppv if PRICE in qs else None, c, thread), account_id, qs)
    except GateError as e:
        why = _reason(e)
        log.info("wcfi_sig unsaved account=%s fan=%s questions=%s fallback=%s", account_id, c.fan_id, ",".join(qs),
                 why)
        return _signal(ppv, minor, {}, why, pw, rows=rows)
    _mark(f, {"turn": [i for i, _ in rows], "probs": probs})
    return _signal(ppv, minor, probs, "error:BadAnswer", pw, rows=rows)


def _p95(xs: list[int]) -> int | None:
    return sorted(xs)[max(0, -(-len(xs) * 95 // 100) - 1)] if xs else None


async def prepass(account_id: str, by_fan: dict, fans: dict, settings, *, keys: bool, now: datetime,
                  payers=frozenset(), blocked=frozenset(), handoff_ids=frozenset(),
                  requeue: bool = False, rate_reads: dict | None = None) -> dict[str, Any]:
    stats = dict.fromkeys(("due", "asked", "attempts", "ok", "failed", "timeouts", "capped", "stopped",
                           "deadline"), 0)
    on = enabled()
    pending: list[_Pending] = []
    jev_key = None
    pw = None if keys else "no_key"

    def settle(w: _Pending, why: str, probs: dict | None = None) -> None:
        w.c.signal = _signal(w.ppv, w.minor, w.have if probs is None else probs, why, pw, rows=w.rows)

    t0 = time.monotonic()
    saved_any = await _save_unsaved(account_id, fans, t0 + DEADLINE_S)
    retried = time.monotonic() - t0
    refreshed_paid: set[int] = set()
    if saved_any and rate_reads:
        recheck_ids = [
            m for fid, rd in rate_reads.items()
            if fid in by_fan and not rd.paid_any
            for k in wcfi_rate._PAID_KEYS
            if (m := wcfi_rate._msg_id(wcfi_rate.state_of(fans.get(fid)).get(k))) is not None
        ]
        if recheck_ids:
            refreshed_paid = await wcfi_rate.paid_message_ids(account_id, recheck_ids)
    for fid, c in by_fan.items():
        f, v = fans.get(fid), c
        try:
            v = _as_asked(c, f, handoff_ids)
            ppv = due(f, v, settings, now=now, payer=fid in payers, blocked=fid in blocked)
            if ppv is not None:
                rd = rate_reads.get(fid) if rate_reads is not None else None
                if rd is not None:
                    paid = rd.paid_any or (bool(refreshed_paid) and any(
                        (m := wcfi_rate._msg_id(wcfi_rate.state_of(f).get(k))) is not None and m in refreshed_paid
                        for k in wcfi_rate._PAID_KEYS
                    ))
                else:
                    paid = await wcfi_rate._paid(account_id, wcfi_rate.state_of(f))
                if paid:
                    ppv = None
            minor = minor_due(f, v, now=now, blocked=fid in blocked)
        except Exception as e:
            why = f"error:{type(e).__name__}"
            c.signal = Signal(False, {}, why, talk_fallback=why)
            _diff(account_id, v, None, 0, why)
            continue
        if ppv is None and not minor:
            c.signal = Signal(False, {}, "not_due")
            continue
        rows = _turn_rows(v, True)
        turn = [i for i, _ in rows]
        if not on:
            c.signal = _signal(ppv, minor, {}, "off", rows=rows)
            _log_off()
            continue
        saved = fan_state(f, STATE_KEY)
        have = _have(saved, turn)
        if requeue and minor:
            have = {**_carried(saved, turn), **have}
        if not keys and set(TALK) & set(have):
            if jev_key is None:
                jev_key = await _jev.has_key(account_id)
            if not jev_key:
                have = {q: p for q, p in have.items() if q not in TALK}
        need = tuple(q for q in _due_set(ppv, minor) if q not in have)
        if need == (STOP,):
            need = ()
        qs = tuple(q for q in need if q != PRICE or keys)
        if qs == (STOP,):
            qs = ()
        recheck = requeue and minor and _stop_prefix(saved, turn)
        w = _Pending(fid, c, v, f, ppv, minor, qs, have, rows, turn, recheck)
        settle(w, "no_key")
        if not need:
            continue
        stats["due"] += 1
        if qs and not keys and jev_key is None:
            jev_key = await _jev.has_key(account_id)
        if not qs or not (keys or jev_key):
            _diff(account_id, v, None, 0, "no_key", need)
            continue
        pending.append(w)
    work: list[_Pending] = []
    for w in sorted(pending, key=lambda w: (UNDER18 not in w.qs, not w.have, PRICE not in w.qs,
                                            not set(TALK) & set(w.qs))):
        why = "requeue" if requeue and not w.recheck else "capped" if len(work) >= SWEEP_CAP else None
        if why:
            settle(w, why)
            stats["capped"] += why == "capped"
            if why != "requeue":
                _diff(account_id, w.v, None, 0, why, w.qs)
            continue
        work.append(w)
    ms_all: list[int] = []
    end = time.monotonic() + DEADLINE_S - retried
    for w in work:
        if stats["failed"] >= MAX_FAILURES:
            stats["stopped"] += 1
            settle(w, STOPPED)
            _diff(account_id, w.v, None, 0, STOPPED, w.qs)
            continue
        if time.monotonic() >= end:
            stats["deadline"] += 1
            settle(w, "deadline")
            continue
        stats["asked"] += 1
        k = (str(account_id), int(w.fid), tuple(w.turn), w.qs)
        owner = k not in _inflight
        t0 = time.perf_counter()
        try:
            saved, asked, stored = await _shared(k, lambda w=w: _resolve(
                account_id, w.fid, w.v, w.ppv if PRICE in w.qs else None, w.qs, w.rows, now))
        except Exception as e:
            stats["attempts"] += owner
            stats["failed"] += 1
            why = _reason(e) if isinstance(e, GateError) else f"error:{type(e).__name__}"
            settle(w, why)
            stats["timeouts"] += why == "timeout"
            _diff(account_id, w.v, None, int((time.perf_counter() - t0) * 1000), why, w.qs)
            continue
        ms = int((time.perf_counter() - t0) * 1000)
        stats["attempts"] += owner and asked
        stats["ok"] += 1
        if stored:
            put_fan_state(w.f, STATE_KEY, saved)
        _mark(w.f, saved)
        settle(w, "error:BadAnswer", {**w.have, **_have(saved, w.turn)})
        if asked:
            ms_all.append(ms)
            _diff(account_id, w.v, saved["probs"], ms,
                  None if set(w.qs) <= set(saved["probs"]) else "error:BadAnswer", w.qs)
    if on and not keys and by_fan and jev_key is None:
        jev_key = await _jev.has_key(account_id)
    dark = "off" if not on else None if keys or jev_key else "no_key"
    for c in by_fan.values():
        if getattr(c, "signal", None) is not None:
            c.signal = _dark(c.signal, dark)
    if stats["deadline"]:
        log.info("wcfi_sig deadline account=%s fans=%d deadline_s=%s", account_id, stats["deadline"], DEADLINE_S)
    if stats["due"]:
        log.info("wcfi_sig sweep account=%s due=%d asked=%d attempts=%d ok=%d failed=%d timeouts=%d capped=%d "
                 "stopped=%d deadline=%d p95_ms=%s requeue=%s", account_id, stats["due"], stats["asked"],
                 stats["attempts"], stats["ok"], stats["failed"], stats["timeouts"], stats["capped"],
                 stats["stopped"], stats["deadline"], _p95(ms_all), requeue)
    return stats
