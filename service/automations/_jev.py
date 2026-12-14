from __future__ import annotations

import asyncio
import hashlib
import html
import json
import math
import os
import re
import time
from typing import Any

MEDIA_ONLY = "[sent a photo or video]"
WCFI_MODEL = "jev-1.14.0"
WCFI_TIMEOUT_S = 4.0
WCFI_RETRIES = 1
WCFI_WALL_S = WCFI_TIMEOUT_S * (1 + WCFI_RETRIES)


def wcfi_on() -> bool:
    return os.environ.get("WCFI_JEV_SIGNALS", "1").strip().lower() not in ("0", "off", "false", "no")


async def has_key(account_id: str) -> bool:
    from tenant_keys import typesafe_key_for
    try:
        return bool(await typesafe_key_for(account_id))
    except Exception:
        return False


def pin(model: str, qid: str, question: dict[str, Any], bars: dict[str, float]) -> str:
    d = {"model": model, "questions": {qid: question}, "thresholds": bars}
    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def choice_probs(res: Any, qid: str, labels: Any) -> dict[str, float] | None:
    try:
        probs = {str(k): float(p) for k, p in res.choices[qid].probabilities.items()}
    except Exception:
        return None
    ok = (set(probs) == set(labels) and abs(sum(probs.values()) - 1) <= .01
          and all(math.isfinite(p) and 0 <= p <= 1 for p in probs.values()))
    return probs if ok else None


def noul_p(res: Any, qid: str) -> float | None:
    try:
        p = float(res.nouls[qid].noul)
    except Exception:
        return None
    return p if math.isfinite(p) and 0 <= p <= 1 else None


def q(instructions: str, true: str, false: str) -> dict[str, Any]:
    return {"instructions": instructions, "criteria": {"true": true, "false": false}}


_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<\s*(?:br|/p)\s*/?>", re.I)


def text(body: str | None, media_count: int | None = 0, max_chars: int | None = None) -> str:
    t = html.unescape(_TAG.sub("", _BR.sub("\n", body or ""))).strip()
    t = re.sub(r"[ \t]+", " ", re.sub(r"\n{2,}", "\n", t))
    if not t and media_count:
        return MEDIA_ONLY
    return t if max_chars is None else t[:max_chars]


_clients: dict[tuple[int, str, str, float, int], Any] = {}


def client(key: str, model: str, timeout_s: float, max_retries: int) -> Any:
    from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy
    k = (id(asyncio.get_running_loop()), key, model, timeout_s, max_retries)
    c = _clients.get(k)
    if c is None:
        if len(_clients) > 8:
            _clients.clear()
        c = _clients[k] = AsyncTypeSafeClient(
            api_key=key, model=model,
            retry=RetryPolicy(max_retries=max_retries, timeout=timeout_s))
    return c


def wcfi_client(key: str) -> Any:
    return client(key, WCFI_MODEL, WCFI_TIMEOUT_S, WCFI_RETRIES)


async def ask_one(client_of: Any, account_id: str | None, st: dict[str, Any], questions: dict[str, Any],
                  model: str, timeout_s: float | None, error: type[Exception],
                  headers: dict[str, str] | None = None, key: str | None = None) -> tuple[Any, int]:
    from tenant_keys import typesafe_key_for
    if timeout_s is not None and timeout_s <= 0:
        raise error("deadline")
    try:
        key = key or await typesafe_key_for(account_id)
        if not key:
            raise error("no TypeSafe key (agency or TYPESAFE_API_KEY)")
        t0 = time.perf_counter()
        extra = {"extra_headers": headers} if headers else {}
        res = await asyncio.wait_for(client_of(key).system_one(st, questions, model=model, **extra), timeout_s)
        return res, int((time.perf_counter() - t0) * 1000)
    except error:
        raise
    except Exception as e:      # SDK missing, HTTP, timeout
        raise error(f"{type(e).__name__}: {e}"[:300]) from e
