from __future__ import annotations

import hashlib
import logging
import re
from collections import OrderedDict

log = logging.getLogger("of-relay.automation.fu_outcome")
_SAID: dict[str, OrderedDict[tuple, None]] = {}
_CHECKED: dict[str, OrderedDict[tuple, None]] = {}
_SAID_MAX = 4096
_UNSAFE = re.compile(r"[^a-z0-9_:]+")


def chat_hash(account_id: str, fan_id: int) -> str:
    return hashlib.sha256(f"{account_id}:{int(fan_id)}".encode()).hexdigest()[:10]


def _first(cache: dict[str, OrderedDict[tuple, None]], account_id: str, key: tuple) -> bool:
    seen = cache.setdefault(str(account_id), OrderedDict())
    if key in seen:
        return False
    seen[key] = None
    if len(seen) > _SAID_MAX:
        seen.popitem(last=False)
    return True


def first_check(account_id: str, key: tuple) -> bool:
    return _first(_CHECKED, account_id, key)


def said(surface: str, outcome: str, reason: str, account_id: str, fan_id: int, once: object) -> None:
    if not _first(_SAID, account_id, (surface, outcome, reason, int(fan_id), once)):
        return
    log.info("fu_outcome surface=%s outcome=%s reason=%s account=%s chat=%s", surface, outcome,
             _UNSAFE.sub("_", reason.lower())[:60] or "unknown", account_id, chat_hash(account_id, fan_id))
