from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import weakref
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import and_, or_, select

from db.engine import get_session
from db.models import Fan, Message

from . import _jev, _router_jev, pic_rating, wcfi_bot, wcfi_price, wcfi_rate, wcfi_react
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
}
THRESHOLDS: dict[str, float] = {PRICE_BAR: 0.46, MINOR_BAR: 0.87}

_inflight: dict[tuple, asyncio.Future] = {}
_commit_locks: weakref.WeakValueDictionary[tuple, asyncio.Lock] = weakref.WeakValueDictionary()
_unsaved: dict[tuple[str, int], dict] = {}


class BadAnswer(GateError):
    pass


class Signal(NamedTuple):
    price_ask: bool
    probs: dict
    fallback: str | None = None


enabled = _jev.wcfi_on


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
    done = pic_rating.parse_iso(wcfi_rate.state_of(f).get("done_at"))
    op = getattr(c, "last_operator_key", None)
    if done is not None and op is not None and op[0] >= done:
        return None
    return wcfi_price._ppv(f, c, settings, now)


def minor_due(f, c, *, now: datetime, blocked: bool = False) -> bool:
    if f is None or blocked or c.last_dir != "in" or pic_rating.recorded_minor(f) or pic_rating.flagged(f):
        return False
    if (f.automation_paused_until and f.automation_paused_until > now) or should_skip_muted_creator(f):
        return False
    return any(is_substantive_msg(t) for _, t in _turn_rows(c))


def _questions(ppv: str | None) -> tuple[str, ...]:
    return (PRICE, UNDER18) if ppv else (UNDER18,)


def _turn_rows(c) -> list[tuple[str, str]]:
    msgs, ids = wcfi_bot.his_turn(c), list(getattr(c, "msg_ids", ()))
    if len(ids) != len(c.messages):
        return []
    rows = []
    for i in range(len(msgs) - 1, -1, -1):
        d, text = msgs[i]
        if d != "in":
            break
        rows.append((str(ids[i]), text or ""))
    return rows[::-1]


def _current(saved: dict) -> list[str]:
    v = saved.get("versions") or {PRICE: saved.get("version")}
    return [q for q in QUESTIONS if q in (saved.get("probs") or {}) and v.get(q) == question_version(q)]


def _covers(saved: dict, turn: list[str], due_ids) -> bool:
    return (bool(turn) and saved.get("turn") == turn and saved.get("model") == MODEL
            and set(due_ids) <= set(_current(saved)))


def _pushback(probs: dict) -> bool:
    return float((probs.get(PRICE) or {}).get("wants_lower") or 0) >= THRESHOLDS[PRICE_BAR]


def _minor(probs: dict) -> bool:
    return float((probs.get(UNDER18) or {}).get("true") or 0) >= THRESHOLDS[MINOR_BAR]


def _mark(f, saved: dict) -> bool:
    if f is None or not _minor(saved["probs"]) or fan_state(f, pic_rating.MINOR_KEY):
        return False
    put_fan_state(f, pic_rating.MINOR_KEY, {"turn": saved["turn"], "version": question_version(UNDER18),
                                            "p": round(float(saved["probs"][UNDER18]["true"]), 4)})
    return True


def _regex(c) -> bool:
    turn = wcfi_bot.his_turn(c)
    return wcfi_bot.asks_discount(turn) and not wcfi_bot.asks_if_bot(turn)


def answer(c) -> Signal:
    if (sig := getattr(c, "signal", None)) is not None:
        return sig
    log.info("wcfi_sig unseen fan=%s", c.fan_id)
    return Signal(False, {}, "unseen")


def _outage(why: str) -> bool:
    return why in ("off", "no_key", "timeout", STOPPED) or why.startswith("error:")


def _regex_signal(v, why: str) -> Signal:
    return Signal(_outage(why) and _regex(v), {}, why)


def _fallback(v, ppv: str | None, why: str) -> Signal:
    return _regex_signal(v, why if ppv else "not_due")


def _answered(v, probs: dict) -> Signal:
    return Signal(_pushback(probs), probs) if PRICE in probs else _regex_signal(v, "error:BadAnswer")


async def _jev_key(account_id: str) -> bool:
    from tenant_keys import typesafe_key_for
    try:
        return bool(await typesafe_key_for(account_id))
    except Exception:
        return False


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


async def _ask(st: dict[str, Any], account_id: str) -> dict[str, dict[str, float]]:
    from typesafe_sdk import Choice
    q = {qid: Choice(instructions=QUESTIONS[qid]["instructions"], criteria=QUESTIONS[qid]["criteria"])
         for qid in _questions(st.get("ppv"))}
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


async def _resolve(account_id: str, fid: int, c, ppv: str | None, rows: list[tuple[str, str]],
                   now: datetime) -> tuple[dict, bool, bool]:
    turn, qs = [i for i, _ in rows], _questions(ppv)
    fresh = await _fresh(account_id, fid)
    if _covers(fresh, turn, qs):
        return fresh, False, True
    probs = await _ask(await _state(account_id, c, ppv, rows, now), account_id)
    saved = {"turn": turn, "model": MODEL, "versions": {q: question_version(q) for q in probs}, "probs": probs}
    for _ in range(2 if _minor(probs) else 1):
        try:
            return await _commit(account_id, fid, saved) or saved, True, True
        except Exception as e:
            log.info("wcfi_sig save_failed account=%s fan=%s reason=save:%s", account_id, fid, type(e).__name__)
    if _minor(probs):
        _keep((str(account_id), int(fid)), saved)
    return saved, True, False


def _keep(k: tuple[str, int], saved: dict) -> None:
    _unsaved.pop(k, None)
    _unsaved[k] = saved
    mine = [x for x in _unsaved if x[0] == k[0]]
    for old in mine[:max(0, len(mine) - UNSAVED_CAP)]:
        _unsaved.pop(old, None)
        log.info("wcfi_sig unsaved_dropped account=%s fan=%s", old[0], old[1])


async def _save_unsaved(account_id: str, fans: dict, end: float) -> None:
    mine = [(k, v) for k, v in _unsaved.items() if k[0] == str(account_id)]
    for k, saved in mine:
        _mark(fans.get(k[1]), saved)
    for k, saved in mine:
        if time.monotonic() >= end:
            break
        if k not in _unsaved:
            continue
        try:
            if await _commit(account_id, k[1], saved) is not None:
                _unsaved.pop(k, None)
        except Exception as e:
            log.info("wcfi_sig save_failed account=%s fan=%s reason=save:%s", account_id, k[1], type(e).__name__)


def _merge(have: dict, saved: dict) -> dict:
    if any(have.get(k) != saved[k] for k in ("turn", "model")):
        return saved
    probs = {**saved["probs"], **{q: have["probs"][q] for q in _current(have)
                                  if not (q == UNDER18 and _minor(saved["probs"]))}}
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
    return {"fan_new_messages": "\n".join(t for _, t in rows).strip(), **({"ppv": ppv} if ppv else {}),
            "her_last_line": wcfi_price._her_last(c), "thread": thread}


async def _state(account_id: str, c, ppv: str | None, rows: list[tuple[str, str]], now: datetime) -> dict[str, Any]:
    return _st(rows, ppv, c, await _thread(account_id, c.fan_id, rows[0][0], now))


def _diff(account_id: str, c, probs: dict | None, ms: int, fallback: str | None, qs=(PRICE,)) -> None:
    regex = {PRICE: _regex(c), UNDER18: pic_rating.under_18("\n".join(t for _, t in _turn_rows(c)))}
    jev = None if probs is None else {PRICE: _pushback(probs), UNDER18: _minor(probs)}
    if fallback is None and all(jev[q] == regex[q] for q in qs):
        return
    log.info("wcfi_sig_diff account=%s fan=%s questions=%s probs=%s jev=%s regex=%s model=%s version=%s ms=%d "
             "fallback=%s", account_id, c.fan_id, ",".join(qs), json.dumps(probs or {}, sort_keys=True),
             None if jev is None else ",".join(str(jev[q]) for q in qs), ",".join(str(regex[q]) for q in qs),
             MODEL, ",".join(question_version(q) for q in qs), ms, fallback)


async def ask_unsaved(account_id: str, c, f, settings, *, keys: bool, now: datetime, paid: bool) -> Signal:
    ppv, minor = due(f, c, settings, now=now, payer=paid), minor_due(f, c, now=now)
    if ppv is None and not minor:
        return _regex_signal(c, "not_due")
    if not enabled():
        return _fallback(c, ppv, "off")
    ask = ppv if keys else None
    if ask is None and not (minor and (keys or await _jev_key(account_id))):
        return _fallback(c, ppv, "no_key")
    rows, turn = _turn_rows(c), wcfi_bot.his_turn(c)
    thread = [{"from": "her" if d == "out" else "fan", "text": t, "when": "minutes before"}
              for d, t in turn[:len(turn) - len(rows)][-THREAD_LINES:] if t]
    try:
        probs = await _ask(_st(rows, ask, c, thread), account_id)
    except GateError as e:
        return _fallback(c, ppv, _reason(e) if ask else "no_key")
    _mark(f, {"turn": [i for i, _ in rows], "probs": probs})
    return _answered(c, probs) if ask else _fallback(c, ppv, "no_key")


def _p95(xs: list[int]) -> int | None:
    return sorted(xs)[max(0, -(-len(xs) * 95 // 100) - 1)] if xs else None


async def prepass(account_id: str, by_fan: dict, fans: dict, settings, *, keys: bool, now: datetime,
                  payers=frozenset(), blocked=frozenset(), handoff_ids=frozenset(),
                  requeue: bool = False) -> dict[str, Any]:
    stats = dict.fromkeys(("due", "asked", "attempts", "ok", "failed", "timeouts", "capped", "stopped",
                           "deadline"), 0)
    on = enabled()
    pending, jev_key = [], None
    t0 = time.monotonic()
    await _save_unsaved(account_id, fans, t0 + DEADLINE_S)
    retried = time.monotonic() - t0
    for fid, c in by_fan.items():
        f, v = fans.get(fid), c
        try:
            v = _as_asked(c, f, handoff_ids)
            ppv = due(f, v, settings, now=now, payer=fid in payers, blocked=fid in blocked)
            if ppv is not None and await wcfi_rate._paid(account_id, wcfi_rate.state_of(f)):
                ppv = None
            minor = minor_due(f, v, now=now, blocked=fid in blocked)
        except Exception as e:
            why = f"error:{type(e).__name__}"
            c.signal = _regex_signal(v, why)
            _diff(account_id, v, None, 0, why)
            continue
        if ppv is None and not minor:
            c.signal = _regex_signal(v, "not_due")
            continue
        rows = _turn_rows(v)
        turn = [i for i, _ in rows]
        if not on:
            c.signal = _fallback(v, ppv, "off")
            continue
        saved = fan_state(f, STATE_KEY)
        if ppv and _covers(saved, turn, (PRICE,)):
            c.signal, ppv = Signal(_pushback(saved["probs"]), saved["probs"]), None
        elif not (ppv and keys):
            c.signal = _fallback(v, ppv, "no_key")
        minor = minor and not _covers(saved, turn, (UNDER18,))
        if ppv is None and not minor:
            continue
        stats["due"] += 1
        ask = ppv if keys else None
        if ask is None and not keys and minor and jev_key is None:
            jev_key = await _jev_key(account_id)
        if ask is None and not (minor and (keys or jev_key)):
            _diff(account_id, v, None, 0, "no_key", _questions(ppv))
            continue
        pending.append((fid, c, v, f, ask, rows, turn))
    work = []
    for item in sorted(pending, key=lambda w: w[4] is None):
        fid, c, v, f, ask, rows, turn = item
        why = "requeue" if requeue else "capped" if len(work) >= SWEEP_CAP else None
        if why:
            if ask:
                c.signal = _regex_signal(v, why)
            stats["capped"] += why == "capped"
            if why != "requeue":
                _diff(account_id, v, None, 0, why, _questions(ask))
            continue
        work.append(item)
    ms_all: list[int] = []
    end = time.monotonic() + DEADLINE_S - retried
    for fid, c, v, f, ask, rows, turn in work:
        qs = _questions(ask)
        if stats["failed"] >= MAX_FAILURES:
            stats["stopped"] += 1
            if ask:
                c.signal = _regex_signal(v, STOPPED)
            _diff(account_id, v, None, 0, STOPPED, qs)
            continue
        if time.monotonic() >= end:
            stats["deadline"] += 1
            if ask:
                c.signal = _regex_signal(v, "deadline")
            continue
        stats["asked"] += 1
        k = (str(account_id), int(fid), tuple(turn), qs)
        owner = k not in _inflight
        t0 = time.perf_counter()
        try:
            saved, asked, stored = await _shared(
                k, lambda fid=fid, v=v, ask=ask, rows=rows: _resolve(account_id, fid, v, ask, rows, now))
        except Exception as e:
            stats["attempts"] += owner
            stats["failed"] += 1
            why = _reason(e) if isinstance(e, GateError) else f"error:{type(e).__name__}"
            if ask:
                c.signal = _regex_signal(v, why)
            stats["timeouts"] += why == "timeout"
            _diff(account_id, v, None, int((time.perf_counter() - t0) * 1000), why, qs)
            continue
        ms = int((time.perf_counter() - t0) * 1000)
        stats["attempts"] += owner and asked
        stats["ok"] += 1
        if stored:
            put_fan_state(f, STATE_KEY, saved)
        _mark(f, saved)
        if ask:
            c.signal = _answered(v, saved["probs"])
        if asked:
            ms_all.append(ms)
            _diff(account_id, v, saved["probs"], ms, None if set(qs) <= set(saved["probs"]) else "error:BadAnswer", qs)
    if stats["deadline"]:
        log.info("wcfi_sig deadline account=%s fans=%d deadline_s=%s", account_id, stats["deadline"], DEADLINE_S)
    if stats["due"]:
        log.info("wcfi_sig sweep account=%s due=%d asked=%d attempts=%d ok=%d failed=%d timeouts=%d capped=%d "
                 "stopped=%d deadline=%d p95_ms=%s requeue=%s", account_id, stats["due"], stats["asked"],
                 stats["attempts"], stats["ok"], stats["failed"], stats["timeouts"], stats["capped"],
                 stats["stopped"], stats["deadline"], _p95(ms_all), requeue)
    return stats
