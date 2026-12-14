from __future__ import annotations

import contextlib
import os
from datetime import datetime, timedelta
from unittest.mock import patch

import _harness
import send_ops
from _kind_verdict_seeds import FAN, _out, _rows
from db.engine import get_session
from db.models import AccountAiConfig, FanvueId, List, ListMember
from fake_fanvue import _uuid
from side_effect_gate import LIVE_CHECK_ENV

LIST = "900000000000000777"
_DROPPED = "900000000000000778"
_LIST_KEY, _DROPPED_KEY, _MEDIA_KEY = _uuid(0xC, 0x777), _uuid(0xC, 0x778), _uuid(0xA, 0x901)
_GRANTED = ("media_granted", "exclude_lists_granted", "unsend_granted")

VERDICTS = {
    "fansly": {"send_mass_message": {
        "broadcast": "gated:platform_lacks:send_mass_message:audience_lists",
        "ungranted": "same",
        "incomplete": "gated:platform_lacks:send_mass_message:list_incomplete",
        "guarded": "gated:platform_lacks:send_mass_message:contact_guard:1",
        "cells": "gated:platform_lacks:send_mass_message:cell_mode",
        "recipients": "gated:platform_lacks:send_mass_message:recipients",
        "exclude_lists": "gated:platform_lacks:send_mass_message:exclude_lists",
        "filters": "gated:platform_lacks:send_mass_message:filters",
        "media": "gated:platform_lacks:send_mass_message:media",
        "funnel": "gated:platform_lacks:send_mass_message:funnel",
        "extras": "gated:platform_lacks:send_mass_message:extras",
        "autofence": "gated:platform_lacks:send_mass_message:autofence",
        "unsend": "gated:platform_lacks:unsend_mass_message",
        "media_granted": "gated:platform_lacks:send_mass_message:media",
        "exclude_lists_granted": "gated:platform_lacks:send_mass_message:exclude_lists",
        "unsend_granted": "gated:platform_lacks:unsend_mass_message"}},
    "onlyfans": {"send_mass_message": {"broadcast": "same", "ungranted": "same", "incomplete": "same",
                                       "guarded": "same", "cells": "same", "recipients": "same",
                                       "exclude_lists": "same", "filters": "same", "media": "same",
                                       "funnel": "same", "extras": "same", "autofence": "same",
                                       "unsend": "same", "media_granted": "same",
                                       "exclude_lists_granted": "same", "unsend_granted": "same"}},
    "fanvue": {"send_mass_message": {
        "broadcast": "gated:platform_lacks:send_mass_message:audience_lists",
        "ungranted": "gated:platform_lacks:send_mass_message",
        "incomplete": "gated:platform_lacks:send_mass_message",
        "guarded": "gated:platform_lacks:send_mass_message",
        "cells": "gated:platform_lacks:send_mass_message:cell_mode",
        "recipients": "gated:platform_lacks:send_mass_message:recipients",
        "exclude_lists": "gated:platform_lacks:send_mass_message",
        "filters": "gated:platform_lacks:send_mass_message:filters",
        "media": "gated:platform_lacks:send_mass_message",
        "funnel": "gated:platform_lacks:send_mass_message:funnel",
        "extras": "gated:platform_lacks:send_mass_message:extras",
        "autofence": "gated:platform_lacks:send_mass_message",
        "unsend": "gated:platform_lacks:unsend_mass_message",
        "media_granted": "same", "exclude_lists_granted": "same", "unsend_granted": "same"}},
    "privacy": {"send_mass_message": {"broadcast": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "ungranted": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "incomplete": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "guarded": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "cells": "gated:platform_lacks:send_mass_message:cell_mode",
                                      "recipients": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "exclude_lists": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "filters": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "media": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "funnel": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "extras": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "autofence": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "unsend": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "media_granted": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "exclude_lists_granted": "gated:platform_lacks:send_mass_message:audience_lists",
                                      "unsend_granted": "gated:platform_lacks:send_mass_message:audience_lists"}},
}

_UNEXCLUDED = {"exclude_replied_hours": 0, "exclude_inbound_hours": 0}
PAYLOADS = {"send_mass_message": {
    "broadcast": {"text": "hey all", "user_lists": ["fans"], **_UNEXCLUDED},
    "ungranted": {"text": "hey all", "user_lists": [LIST], **_UNEXCLUDED},
    "incomplete": {"text": "hey all", "user_lists": [LIST], **_UNEXCLUDED},
    "guarded": {"text": "hey all", "user_lists": [LIST]},
    "cells": {"text": "hey all", "user_lists": [LIST], **_UNEXCLUDED},
    "recipients": {"text": "hey all", "user_lists": [LIST], "unread_limit": 5, **_UNEXCLUDED},
    "exclude_lists": {"text": "hey all", "user_lists": [LIST], "excluded_user_lists": [_DROPPED], **_UNEXCLUDED},
    "filters": {"text": "hey all", "user_lists": [LIST], "online_only": True, **_UNEXCLUDED},
    "media": {"text": "hey all", "user_lists": [LIST], "price": 5, "media_files": [901], **_UNEXCLUDED},
    "funnel": {"text": "hey all", "user_lists": [LIST], "funnel_id": 1, **_UNEXCLUDED},
    "extras": {"text": "hey all", "user_lists": [LIST], "giphy_id": "g1", **_UNEXCLUDED},
    "autofence": {"text": "hey all", "user_lists": [LIST], **_UNEXCLUDED},
    "unsend": {"text": "hey all", "user_lists": [LIST], "unsend_after_hours": 4, **_UNEXCLUDED},
}}
PAYLOADS["send_mass_message"] |= {f"{b}_granted": PAYLOADS["send_mass_message"][b]
                                  for b in ("media", "exclude_lists", "unsend")}

_SENT = ("send_mass_message", "table:mass_runs")
SAME_EFFECTS = {"fansly": {"send_mass_message": {
    "ungranted": ("POST /group", "POST /message/broadcast", "table:mass_runs", "table:send_ops")}},
                "onlyfans": {"send_mass_message": {
    **dict.fromkeys(("broadcast", "ungranted", "incomplete", "exclude_lists", "filters", "media", "funnel",
                     "extras", "unsend", *_GRANTED), _SENT),
    "recipients": ("send_mass_message", "table:chats", "table:mass_runs", "table:messages"),
    "autofence": ("create_list", "send_mass_message", "table:lists", "table:mass_runs"),
    "cells": ("send_mass_message", "table:mass_runs", "table:send_ops"),
    "guarded": ("add_user_to_list", "create_list", "send_mass_message", "table:mass_runs")}},
                "fanvue": {"send_mass_message": dict.fromkeys(
    _GRANTED, ("POST /v1/chats/mass-messages", "table:mass_runs", "table:mass_send_proofs", "table:send_ops"))}}


async def _enforced(aid: str, _platform: str) -> None:
    async with get_session() as s:
        include = List(account_id=aid, name="Include", kind="automation_include", synced_at=datetime.utcnow())
        s.add(include)
        await s.flush()
        s.add_all([ListMember(list_id=include.id, fan_id=int(FAN)),
                   AccountAiConfig(account_id=aid, audience_mode="enforce", audience_list_id=int(include.id))])


async def _fanvue_aliases(aid: str, platform: str) -> None:
    if platform != "fanvue":
        return
    async with get_session() as s:
        s.add_all([FanvueId(account_id=aid, kind="list", uuid=_LIST_KEY, alias=int(LIST)),
                   FanvueId(account_id=aid, kind="list", uuid=_DROPPED_KEY, alias=int(_DROPPED)),
                   FanvueId(account_id=aid, kind="media", uuid=_MEDIA_KEY, alias=901)])


SEEDS = {("send_mass_message", "guarded"): _rows(_out(timedelta(hours=1))),
         ("send_mass_message", "autofence"): _enforced,
         **{("send_mass_message", b): _fanvue_aliases for b in _GRANTED}}


def _listed(*members: str):
    def shape(fake) -> None:
        fake.lists[LIST] = {"accountId": fake.account_id, "type": 1, "label": "proof", "id": LIST}
        fake.members[LIST] = list(members)
    return shape


FAKE_STATE = {("send_mass_message", b): _listed(FAN) for b in ("ungranted", "guarded", "cells")} | {
    ("send_mass_message", "incomplete"): _listed(FAN, *(str(900_000_000_000_001_000 + i) for i in range(49)))}


@contextlib.contextmanager
def _ledgered(_aid: str, env: dict | None = None):
    with patch.dict(os.environ, {LIVE_CHECK_ENV: "", **(env or {})}), patch.object(send_ops, "_path", None):
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        yield


def _owned_cell(aid: str):
    return _ledgered(aid, {"OI_CELL_MAP": "/nonexistent/placement.json",
                           "OI_ACCOUNTS": f"onlyfans:{aid},fansly:{aid}", "OI_EPOCH": "1"})


def _granted(aid: str):
    return _ledgered(aid, {LIVE_CHECK_ENV: ",".join(f"{aid}:{m}:{t}" for m, t in (
        ("send_mass_message", f"list={LIST}"), ("send_mass_message", f"fan={FAN}"),
        ("unsend_mass_message", f"list={LIST}")))})


def _fanvue_lists(fake, aid: str) -> None:
    fan = next(iter(fake.creators[aid].fans))
    other = _uuid(0xF, 0x901)
    fake.add_fan(aid, other, "other", "Other")
    fake.add_custom_list(aid, _LIST_KEY, "proof", datetime(2026, 12, 1), (fan,))
    fake.add_custom_list(aid, _DROPPED_KEY, "dropped", datetime(2026, 12, 1), (other,))
    fake.add_vault_media(aid, _MEDIA_KEY, datetime(2026, 12, 1))


WORLDS = {("send_mass_message", "ungranted"): _ledgered,
          ("send_mass_message", "cells"): _owned_cell,
          **{("send_mass_message", b): _granted for b in _GRANTED}}
FANVUE_FAKE_STATE = {("send_mass_message", b): _fanvue_lists for b in _GRANTED}
MARKER_ALLOWLIST = {"send_mass_message": {
    "send_mass_message": "a granted Fanvue mass passes the Live-check marker, which only calls through"}}
