from __future__ import annotations

from datetime import timedelta

from _kind_verdict_seeds import _out, _rows
from _kind_verdicts_send_mass_message import FAKE_STATE as _SMM_STATE, LIST, WORLDS as _SMM_WORLDS

VERDICTS = {
    "fansly": {"mass_premade": {
        "drip": "gated:platform_lacks:send_mass_message:audience_lists",
        "folder": "gated:platform_lacks:send_mass_message:media",
        "ungranted": "same",
        "guarded": "gated:platform_lacks:send_mass_message:contact_guard:1",
        "cells": "gated:platform_lacks:send_mass_message:cell_mode"}},
    "onlyfans": {"mass_premade": {"drip": "same", "folder": "same", "ungranted": "same", "guarded": "same",
                                  "cells": "same"}},
    "fanvue": {
        "mass_premade": {
            "drip": "gated:not_built:unproven_kind", "folder": "gated:not_built:unproven_kind",
            "ungranted": "gated:not_built:unproven_kind", "guarded": "gated:not_built:unproven_kind",
            "cells": "gated:not_built:unproven_kind",
        },
    },
    "privacy": {"mass_premade": {"drip": "gated:platform_lacks:send_mass_message",
                                 "folder": "gated:platform_lacks:send_mass_message",
                                 "ungranted": "gated:platform_lacks:send_mass_message",
                                 "guarded": "gated:platform_lacks:send_mass_message",
                                 "cells": "gated:platform_lacks:send_mass_message"}},
}

_UNEXCLUDED = {"exclude_replied_hours": 0, "exclude_inbound_hours": 0}
_M2 = {"text": "m2", "delay_minutes": 15}
PAYLOADS = {"mass_premade": {
    "drip": {"messages": [{"text": "m1", "online_only": True, "media_folder_id": 5, "price": 10},
                          {**_M2, "online_only": True}]},
    "folder": {"messages": [{"text": "m1", "user_lists": [LIST], "media_folder_id": 5, **_UNEXCLUDED}, _M2]},
    "ungranted": {"messages": [{"text": "m1", "user_lists": [LIST], **_UNEXCLUDED}, _M2]},
    "guarded": {"messages": [{"text": "m1", "user_lists": [LIST]}, _M2]},
    "cells": {"messages": [{"text": "m1", "user_lists": [LIST], **_UNEXCLUDED}, _M2]},
}}

_SENT = ("job:mass_premade", "send_mass_message", "table:mass_runs")
SAME_EFFECTS = {"fansly": {"mass_premade": {"ungranted": (
    "POST /group", "POST /message/broadcast", "job:mass_premade", "table:mass_runs", "table:send_ops")}},
                "onlyfans": {"mass_premade": {
    **dict.fromkeys(("drip", "folder", "ungranted"), _SENT),
    "cells": (*_SENT, "table:send_ops"),
    "guarded": ("add_user_to_list", "create_list", *_SENT)}}}

SEEDS = {("mass_premade", "guarded"): _rows(_out(timedelta(hours=1)))}

FAKE_STATE = {("mass_premade", b): _SMM_STATE[("send_mass_message", b)] for b in ("ungranted", "guarded", "cells")}

WORLDS = {("mass_premade", b): _SMM_WORLDS[("send_mass_message", b)] for b in ("ungranted", "cells")}
