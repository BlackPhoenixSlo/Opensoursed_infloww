#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import fan_state as fs  # noqa: E402
from db.models import Fan  # noqa: E402

KEY = "pic_rating"
BLOBS = [
    None, "", "{}", "[]", "null", "not json", f"not json {KEY}", f'"{KEY}"',
    json.dumps({"other": {"a": 1}}), json.dumps({"other": KEY}), json.dumps({"other": {KEY: {"a": 1}}}),
    json.dumps({KEY: {"a": 1}}), json.dumps({KEY: {}}), json.dumps({KEY: None}), json.dumps({KEY: [1]}),
    json.dumps({KEY + "_x": {"a": 1}}), json.dumps({"o": "é"}), json.dumps({KEY: {"n": "é"}, "o": 1}),
    '{"\\u0070ic_rating": {"a": 1}}',
]


async def case_same_answer_as_parsing_the_whole_blob():
    for raw in BLOBS:
        fan = Fan(account_id="1", fan_id=1, custom_fields=raw)
        full = fs._fan_state_all(fan).get(KEY)
        want = full if isinstance(full, dict) else {}
        assert fs.fan_state(fan, KEY) == want, f"{raw!r}: {fs.fan_state(fan, KEY)} != {want}"
    assert fs.fan_state(None, KEY) == {}


async def case_a_fan_without_the_key_is_not_parsed():
    fan = Fan(account_id="1", fan_id=1, custom_fields=json.dumps({"other": {"a": 1}}))
    parses = []
    with patch.object(fs, "load_dict", lambda raw: parses.append(raw) or json.loads(raw)):
        assert fs.fan_state(fan, KEY) == {} and parses == [], f"parsed {len(parses)} times"
        assert fs.fan_state(fan, "other") == {"a": 1} and len(parses) == 1


_harness.run(case_same_answer_as_parsing_the_whole_blob, case_a_fan_without_the_key_is_not_parsed)
