from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from typing import Any

from . import _jev
from ._router_jev import GateError

log = logging.getLogger(__name__)

MODEL = _jev.WCFI_MODEL
CACHE_CAP = 4096
BACKOFF_S = 60.0

_cache: OrderedDict[str, Any] = OrderedDict()
_down: dict[str, float] = {}
_inflight: dict[str, asyncio.Future] = {}
_client = _jev.wcfi_client


def _key(qid: str, q: dict[str, Any], bars: dict[str, float], text: str) -> str:
    return hashlib.sha256(f"{_jev.pin(MODEL, qid, q, bars)}\0{text}".encode()).hexdigest()


def get(qid: str, q: dict[str, Any], bars: dict[str, float], text: str) -> Any:
    if not text or not _jev.wcfi_on():
        return None
    k = _key(qid, q, bars, text)
    if k not in _cache:
        return None
    _cache.move_to_end(k)
    return _cache[k]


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


async def fill(account_id: str, qid: str, q: dict[str, Any], bars: dict[str, float], field: str,
               text: str) -> None:
    if not text or not _jev.wcfi_on():
        return
    k = _key(qid, q, bars, text)
    if k in _cache:
        return
    fut = _inflight.get(k)
    if fut is None:
        now = time.monotonic()
        if now < _down.get(str(account_id), 0) or now < _down.get(f"{account_id}\0{qid}", 0):
            return
        fut = _inflight[k] = asyncio.ensure_future(_ask(account_id, k, qid, q, field, text))
        fut.add_done_callback(lambda _: _inflight.pop(k, None))
    await asyncio.shield(fut)
