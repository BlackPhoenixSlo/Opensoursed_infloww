from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from typing import Any

import run_slot

from . import _jev
from ._router_jev import GateError
from .rhythm import INLINE_MAX_S

log = logging.getLogger(__name__)

MODEL = _jev.WCFI_MODEL
CACHE_CAP = 4096
BACKOFF_S = 60.0

_cache: OrderedDict[str, Any] = OrderedDict()
_down: dict[str, float] = {}
_inflight: dict[tuple[str, str], asyncio.Future] = {}
_keyed: dict[str, bool] = {}
_client = _jev.wcfi_client


def _key(qid: str, q: dict[str, Any], bars: dict[str, float], text: str) -> str:
    return hashlib.sha256(f"{_jev.pin(MODEL, qid, q, bars)}\0{text}".encode()).hexdigest()


async def _has_key(account_id: str) -> bool:
    return await _jev.has_key(account_id)


async def _usable(account_id: str) -> bool:
    if not _jev.wcfi_on():
        return False
    ok = _keyed[str(account_id)] = await _has_key(account_id)
    return ok


def _hit(k: str) -> Any:
    if k not in _cache:
        return None
    _cache.move_to_end(k)
    return _cache[k]


def get(account_id: str, qid: str, q: dict[str, Any], bars: dict[str, float], text: str) -> Any:
    if not text or not _jev.wcfi_on() or not _keyed.get(str(account_id)):
        return None
    return _hit(_key(qid, q, bars, text))


def _valid(res: Any, qid: str, q: dict[str, Any]) -> Any:
    return _jev.choice_probs(res, qid, q["criteria"]) if q["kind"] == "choice" else _jev.noul_p(res, qid)


async def _ask(account_id: str, k: str, qid: str, q: dict[str, Any], field: str, text: str) -> None:
    from typesafe_sdk import Choice, Noul
    ask = (Choice if q["kind"] == "choice" else Noul)(instructions=q["instructions"], criteria=q["criteria"])
    try:
        res, ms = await _jev.ask_one(_client, account_id, {field: text}, {qid: ask}, MODEL, _jev.WCFI_WALL_S,
                                     GateError)
    except GateError as e:
        if not str(e).startswith("no TypeSafe key"):
            _down[str(account_id)] = time.monotonic() + BACKOFF_S
        log.info("text_jev failed account=%s question=%s reason=%s", account_id, qid,
                 type(e.__cause__ or e).__name__)
        return
    ans = _valid(res, qid, q)
    if ans is None:
        _down[f"{account_id}\0{qid}"] = time.monotonic() + BACKOFF_S
        log.info("text_jev bad_answer account=%s question=%s ms=%d", account_id, qid, ms)
        return
    _cache[k] = ans
    while len(_cache) > CACHE_CAP:
        _cache.popitem(last=False)


def _backed_off(account_id: str, qid: str) -> bool:
    now = time.monotonic()
    return now < _down.get(str(account_id), 0) or now < _down.get(f"{account_id}\0{qid}", 0)


async def _fill(account_id: str, k: str, qid: str, q: dict[str, Any], field: str, text: str) -> None:
    if k in _cache:
        return
    fk = (str(account_id), k)
    fut = _inflight.get(fk)
    if fut is None:
        if _backed_off(account_id, qid):
            return
        fut = _inflight[fk] = asyncio.ensure_future(_ask(account_id, k, qid, q, field, text))
        fut.add_done_callback(lambda _: _inflight.pop(fk, None))
    await asyncio.shield(fut)


async def fill(account_id: str, qid: str, q: dict[str, Any], bars: dict[str, float], field: str,
               text: str) -> None:
    if text and await _usable(account_id):
        await _fill(account_id, _key(qid, q, bars, text), qid, q, field, text)


async def _fill_by(account_id: str, k: str, qid: str, q: dict[str, Any], field: str, text: str,
                   timeout_s: float | None) -> None:
    await asyncio.wait_for(_fill(account_id, k, qid, q, field, text), timeout_s)


async def noul_at(account_id: str, qid: str, q: dict[str, Any], bar: float, field: str, text: str,
                  timeout_s: float | None = None) -> bool | None:
    if not text or (timeout_s is not None and timeout_s <= 0) or not await _usable(account_id):
        return None
    k = _key(qid, q, {f"{qid}.true": bar}, text)
    if k not in _cache and ((str(account_id), k) in _inflight or not _backed_off(account_id, qid)):
        # The timeout sits inside freed: cancelling freed mid-release would lose the run's slot.
        try:
            await run_slot.freed(_fill_by(account_id, k, qid, q, field, text, timeout_s), budget_s=INLINE_MAX_S)
        except asyncio.TimeoutError:
            return None
    p = _hit(k)
    return None if p is None else p >= bar
