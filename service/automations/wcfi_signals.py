from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import math
import os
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
from .fan_state import fan_state, put_fan_state

log = logging.getLogger(__name__)

MODEL = "jev-1.14.0"
TIMEOUT_S = 4.0
MAX_RETRIES = 1
WALL_S = TIMEOUT_S * (1 + MAX_RETRIES)
SWEEP_CAP = 20
DEADLINE_S = 20.0
MAX_FAILURES = 3
THREAD_LINES = 12
STATE_KEY = "wcfi_signals"
PRICE = "price_reaction"
PRICE_BAR = f"{PRICE}.wants_lower"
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
}
THRESHOLDS: dict[str, float] = {PRICE_BAR: 0.46}

_inflight: dict[tuple, asyncio.Future] = {}
_commit_locks: weakref.WeakValueDictionary[tuple, asyncio.Lock] = weakref.WeakValueDictionary()


class BadAnswer(GateError):
    pass


class Signal(NamedTuple):
    price_ask: bool
    probs: dict
    fallback: str | None = None


def enabled() -> bool:
    return os.environ.get("WCFI_JEV_SIGNALS", "1").strip().lower() not in ("0", "off", "false", "no")


def question_version() -> str:
    d = {"model": MODEL, "questions": QUESTIONS, "thresholds": THRESHOLDS}
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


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


def _covers(saved: dict, turn: list[str], due_ids) -> bool:
    return (bool(turn) and saved.get("turn") == turn and saved.get("model") == MODEL
            and saved.get("version") == question_version() and set(due_ids) <= set(saved.get("due") or ()))


def _pushback(probs: dict) -> bool:
    return float((probs.get(PRICE) or {}).get("wants_lower") or 0) >= THRESHOLDS[PRICE_BAR]


def _regex(c) -> bool:
    turn = wcfi_bot.his_turn(c)
    return wcfi_bot.asks_discount(turn) and not wcfi_bot.asks_if_bot(turn)


def answer(c) -> Signal:
    if (sig := getattr(c, "signal", None)) is not None:
        return sig
    log.info("wcfi_sig unseen fan=%s", c.fan_id)
    return Signal(False, {}, "unseen")


def _jev_signal(probs: dict) -> Signal:
    return Signal(_pushback(probs), probs)


def _outage(why: str) -> bool:
    return why in ("off", "no_key", "timeout", STOPPED) or why.startswith("error:")


def _regex_signal(v, why: str) -> Signal:
    return Signal(_outage(why) and _regex(v), {}, why)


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


def _client(key: str) -> Any:
    return _jev.client(key, MODEL, TIMEOUT_S, MAX_RETRIES)


async def _ask(st: dict[str, Any], account_id: str) -> dict[str, dict[str, float]]:
    from typesafe_sdk import Choice
    q = {qid: Choice(instructions=v["instructions"], criteria=v["criteria"]) for qid, v in QUESTIONS.items()}
    res, _ = await _jev.ask_one(_client, account_id, st, q, MODEL, WALL_S, GateError)
    try:
        probs = {qid: {str(k): float(p) for k, p in res.choices[qid].probabilities.items()} for qid in q}
    except Exception as e:
        raise GateError(f"{type(e).__name__}: {e}"[:300]) from e
    if not all(set(probs[qid]) == set(v["criteria"]) and all(math.isfinite(p) and 0 <= p <= 1
                                                            for p in probs[qid].values())
               for qid, v in QUESTIONS.items()):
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


async def _resolve(account_id: str, fid: int, c, ppv: str, rows: list[tuple[str, str]],
                   now: datetime) -> tuple[dict, bool, bool]:
    turn = [i for i, _ in rows]
    fresh = await _fresh(account_id, fid)
    if _covers(fresh, turn, (PRICE,)):
        return fresh, False, True
    probs = await _ask(await _state(account_id, c, ppv, rows, now), account_id)
    saved = {"turn": turn, "due": [PRICE], "model": MODEL, "version": question_version(), "probs": probs}
    try:
        await _commit(account_id, fid, saved)
    except Exception as e:
        log.info("wcfi_sig save_failed account=%s fan=%s reason=save:%s", account_id, fid, type(e).__name__)
        return saved, True, False
    return saved, True, True


async def _commit(account_id: str, fid: int, saved: dict) -> None:
    k = (str(account_id), int(fid))
    lock = _commit_locks.get(k)
    if lock is None:
        lock = _commit_locks[k] = asyncio.Lock()
    async with lock, get_session() as s:
        fan = await s.get(Fan, (str(account_id), int(fid)))
        have = fan_state(fan, STATE_KEY).get("turn") or ()
        if fan is None or max(map(int, have), default=-1) > max(map(int, saved["turn"])):
            return
        put_fan_state(fan, STATE_KEY, saved)
        await s.commit()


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


async def _state(account_id: str, c, ppv: str, rows: list[tuple[str, str]], now: datetime) -> dict[str, Any]:
    return {"fan_new_messages": "\n".join(t for _, t in rows).strip(), "ppv": ppv,
            "her_last_line": wcfi_price._her_last(c), "thread": await _thread(account_id, c.fan_id, rows[0][0], now)}


def _diff(account_id: str, c, probs: dict | None, ms: int, fallback: str | None) -> None:
    regex, jev = _regex(c), None if probs is None else _pushback(probs)
    if fallback is None and jev == regex:
        return
    log.info("wcfi_sig_diff account=%s fan=%s questions=%s probs=%s jev=%s regex=%s model=%s version=%s ms=%d "
             "fallback=%s", account_id, c.fan_id, PRICE, json.dumps(probs or {}, sort_keys=True), jev, regex,
             MODEL, question_version(), ms, fallback)


async def ask_unsaved(account_id: str, c, f, settings, *, keys: bool, now: datetime, paid: bool) -> Signal:
    if (ppv := due(f, c, settings, now=now, payer=paid)) is None:
        return _regex_signal(c, "not_due")
    if not enabled():
        return _regex_signal(c, "off")
    if not keys:
        return _regex_signal(c, "no_key")
    rows, turn = _turn_rows(c), wcfi_bot.his_turn(c)
    thread = [{"from": "her" if d == "out" else "fan", "text": t, "when": "minutes before"}
              for d, t in turn[:len(turn) - len(rows)][-THREAD_LINES:] if t]
    st = {"fan_new_messages": "\n".join(t for _, t in rows).strip(), "ppv": ppv,
          "her_last_line": wcfi_price._her_last(c), "thread": thread}
    try:
        return _jev_signal(await _ask(st, account_id))
    except GateError as e:
        return _regex_signal(c, _reason(e))


def _p95(xs: list[int]) -> int | None:
    return sorted(xs)[max(0, -(-len(xs) * 95 // 100) - 1)] if xs else None


async def prepass(account_id: str, by_fan: dict, fans: dict, settings, *, keys: bool, now: datetime,
                  payers=frozenset(), blocked=frozenset(), handoff_ids=frozenset(),
                  requeue: bool = False) -> dict[str, Any]:
    stats = dict.fromkeys(("due", "asked", "attempts", "ok", "failed", "timeouts", "capped", "stopped",
                           "deadline"), 0)
    on = enabled()
    work = []
    for fid, c in by_fan.items():
        f, v = fans.get(fid), c
        try:
            v = _as_asked(c, f, handoff_ids)
            ppv = due(f, v, settings, now=now, payer=fid in payers, blocked=fid in blocked)
            not_due = ppv is None or await wcfi_rate._paid(account_id, wcfi_rate.state_of(f))
        except Exception as e:
            why = f"error:{type(e).__name__}"
            c.signal = _regex_signal(v, why)
            _diff(account_id, v, None, 0, why)
            continue
        if not_due:
            c.signal = _regex_signal(v, "not_due")
            continue
        rows = _turn_rows(v)
        turn = [i for i, _ in rows]
        if not on:
            c.signal = _regex_signal(v, "off")
            continue
        saved = fan_state(f, STATE_KEY)
        if _covers(saved, turn, (PRICE,)):
            c.signal = _jev_signal(saved["probs"])
            continue
        stats["due"] += 1
        why = "no_key" if not keys else "requeue" if requeue else "capped" if len(work) >= SWEEP_CAP else None
        if why:
            c.signal = _regex_signal(v, why)
            stats["capped"] += why == "capped"
            if why != "requeue":
                _diff(account_id, v, None, 0, why)
            continue
        work.append((fid, c, v, f, ppv, rows, turn))
    ms_all: list[int] = []
    end = time.monotonic() + DEADLINE_S
    for fid, c, v, f, ppv, rows, turn in work:
        if stats["failed"] >= MAX_FAILURES:
            stats["stopped"] += 1
            c.signal = _regex_signal(v, STOPPED)
            _diff(account_id, v, None, 0, STOPPED)
            continue
        if time.monotonic() >= end:
            stats["deadline"] += 1
            c.signal = _regex_signal(v, "deadline")
            continue
        stats["asked"] += 1
        k = (str(account_id), int(fid), tuple(turn))
        owner = k not in _inflight
        t0 = time.perf_counter()
        try:
            saved, asked, stored = await _shared(
                k, lambda fid=fid, v=v, ppv=ppv, rows=rows: _resolve(account_id, fid, v, ppv, rows, now))
        except Exception as e:
            stats["attempts"] += owner
            stats["failed"] += 1
            why = _reason(e) if isinstance(e, GateError) else f"error:{type(e).__name__}"
            c.signal = _regex_signal(v, why)
            stats["timeouts"] += why == "timeout"
            _diff(account_id, v, None, int((time.perf_counter() - t0) * 1000), why)
            continue
        ms = int((time.perf_counter() - t0) * 1000)
        stats["attempts"] += owner and asked
        stats["ok"] += 1
        if stored:
            put_fan_state(f, STATE_KEY, saved)
        c.signal = _jev_signal(saved["probs"])
        if asked:
            ms_all.append(ms)
            _diff(account_id, v, saved["probs"], ms, None)
    if stats["deadline"]:
        log.info("wcfi_sig deadline account=%s fans=%d deadline_s=%s", account_id, stats["deadline"], DEADLINE_S)
    if stats["due"]:
        log.info("wcfi_sig sweep account=%s due=%d asked=%d attempts=%d ok=%d failed=%d timeouts=%d capped=%d "
                 "stopped=%d deadline=%d p95_ms=%s requeue=%s", account_id, stats["due"], stats["asked"],
                 stats["attempts"], stats["ok"], stats["failed"], stats["timeouts"], stats["capped"],
                 stats["stopped"], stats["deadline"], _p95(ms_all), requeue)
    return stats
