from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import fanvue_ids
from fanvue_ids import forget, sent_ms  # noqa: F401
from loyalfans_client import MESSAGE_RULE, UID_RULE
from loyalfans_session import LoyalFansAPIError


class BadId(LoyalFansAPIError):
    pass


class UnknownAlias(LoyalFansAPIError):
    def __init__(self, kind: str) -> None:
        super().__init__(f"no LoyalFans {kind} with this id", status_code=404)


def fan_key(raw: Any) -> str:
    if not isinstance(raw, str) or re.fullmatch(UID_RULE, raw) is None:
        raise BadId("LoyalFans fan uid breaks the character rule")
    if raw != raw.lower() and fanvue_ids.UUID_SHAPE.fullmatch(raw):
        raise BadId("LoyalFans fan uid has a shape the Alias map would lower-case")
    return raw


def message_key(raw: Any) -> str:
    if not isinstance(raw, str) or re.fullmatch(MESSAGE_RULE, raw) is None:
        raise BadId("LoyalFans message uid is not 24 hex characters")
    return raw


def millis(raw: Any) -> int:
    if not isinstance(raw, str) or re.fullmatch(r"[0-9]{13}", raw) is None:
        raise BadId("LoyalFans timestamp is not a string of milliseconds")
    if not fanvue_ids.MESSAGE_LO <= int(raw) * 1000 < fanvue_ids.MESSAGE_HI:
        raise BadId("LoyalFans timestamp is outside the message alias range")
    return int(raw)


# An unlock moves created_at to the unlock time; the first 8 hex of the uid keep the second it was sent.
def born_ms(uid: Any, ms: int) -> int:
    born = int(message_key(uid)[:8], 16) * 1000
    return born if fanvue_ids.MESSAGE_LO <= born * 1000 and born // 1000 < ms // 1000 else ms


def _raw(account: str, kind: str, alias: Any) -> str:
    digits = str(alias)
    if re.fullmatch(r"[0-9]{1,18}", digits) is None:
        raise UnknownAlias(kind)
    try:
        return fanvue_ids.to_uuid(account, kind, int(digits))
    except fanvue_ids.UnknownAlias:
        raise UnknownAlias(kind) from None


def fan_alias(account: str, uid: Any) -> str:
    return str(fanvue_ids.to_alias(account, "fan", fan_key(uid)))


def fan_uid(account: str, alias: Any) -> str:
    return _raw(account, "fan", alias)


def message_aliases(account: str, rows: Iterable[tuple[Any, int]], *, older: bool = False) -> list[str]:
    page = [(message_key(uid), ms) for uid, ms in rows]
    try:
        return [str(a) for a in fanvue_ids.message_aliases(account, page, older=older)]
    except ValueError as e:
        raise BadId(f"no LoyalFans message alias: {e}") from None


def known_message(account: str, uid: Any) -> str | None:
    alias = fanvue_ids.lookup(account, "message", message_key(uid))
    return None if alias is None else str(alias)


def message_uid(account: str, alias: Any) -> str:
    return _raw(account, "message", alias)
