from __future__ import annotations

from datetime import datetime
import os
from unittest.mock import patch

from _kind_verdict_seeds import FAN
from db.engine import get_session
from db.models import Fan, Message

_KIND = "auto_mute_never_buyers"

VERDICTS = {
    "onlyfans": {"auto_mute_never_buyers": {"never_bought": "same"}},
    "fansly": {"auto_mute_never_buyers": {"never_bought": "gated:platform_lacks:mute_chat"}},
    "fanvue": {"auto_mute_never_buyers": {"never_bought": "gated:not_built:unproven_kind"}},
    "privacy": {"auto_mute_never_buyers": {"never_bought": "gated:platform_lacks:mute_chat"}},
}

PAYLOADS = {_KIND: {"never_bought": {}}}

SAME_EFFECTS = {"onlyfans": {_KIND: {"never_bought": ()}}}


async def _never_bought(aid: str, _platform: str) -> None:
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=int(FAN), lifetime_spend_cents=0))
        s.add_all([Message(account_id=aid, fan_id=int(FAN), message_id=7_700_000 + i, direction="out",
                           price_cents=1000, created_at=datetime(2026, 12, 1)) for i in range(50)])


SEEDS = {(_KIND, "never_bought"): _never_bought}
WORLDS = {(_KIND, "never_bought"): lambda _aid: patch.dict(os.environ, {"MANUAL_PPV_LEVELS": "1"})}
