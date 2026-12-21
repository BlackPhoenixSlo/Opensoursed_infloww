from __future__ import annotations

import _harness

import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

_harness.bootstrap()

FANSLY, FANVUE, PRIVACY = "900539700124345001", "0000000a-0000-4000-8000-000000000001", "900539700124345003"
_PLATFORM = {FANSLY: "fansly", FANVUE: "fanvue", PRIVACY: "privacy"}
_placement = Path(tempfile.mkdtemp()) / "placement.json"
_placement.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-20T10:00:00Z", "by": "fleet.py",
    "min_cell_proto": 1,
    "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
              "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"}},
    "accounts": {f"{p}:{a}": "s02" for a, p in _PLATFORM.items()}}))
os.environ.update({"OI_CELL_MAP": str(_placement), "OI_CELL_ID": "s02", "OI_CELL_ROLE": "data",
                   "OI_ACCOUNTS": ",".join(f"{p}:{a}" for a, p in _PLATFORM.items()), "OI_EPOCH": "1",
                   "ALLOW_ANONYMOUS_ADMIN": "1", "PLATFORM_LIVE_CHECK": ""})

import accounts  # noqa: E402

accounts.get_platform = lambda aid, **_kw: _PLATFORM.get(str(aid), "onlyfans")
accounts.get_account = lambda aid: {"id": aid, "platform": _PLATFORM[aid]} if aid in _PLATFORM else None

client = _harness.make_client()
import server  # noqa: E402

LOADS: list[str] = []
server._get_client = lambda *_a, **_k: LOADS.append("client") or (_ for _ in ()).throw(AssertionError("client"))
_BODY = {FANSLY: {"text": "hey all", "user_lists": ["900000000000000777"]},
         FANVUE: {"text": "hey all", "user_lists": ["0000000b-0000-4000-8000-000000000001"]},
         PRIVACY: {"text": "hey all", "user_ids": [9464]}}


def _error(r) -> str | None:
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error") if isinstance(detail, dict) else None


def case_a_stale_cell_expect_refuses_mass_send_and_cancel_on_every_non_onlyfans_platform():
    for aid in _PLATFORM:
        headers = {"X-Account-Id": aid, "X-Op-Id": f"stale-{aid}", "X-Cell-Expect": "s02.0"}
        r = client.post("/api/of/v2/messages/queue", headers=headers, json=_BODY[aid])
        assert r.status_code == 409 and _error(r) == "not_owner", (aid, r.status_code, r.text[:300])
        r = client.delete("/api/of/v2/messages/queue/77", params={"type": "chat"}, headers=headers)
        assert r.status_code == 409 and _error(r) == "not_owner", (aid, r.status_code, r.text[:300])
    assert LOADS == [], LOADS


def case_a_headerless_fansly_mass_send_through_cell_routing_refuses_no_anchor_before_any_client():
    for _ in range(2):
        r = client.post("/api/of/v2/messages/queue", headers={"X-Account-Id": FANSLY, "X-Cell-Expect": "s02.1"},
                        json=_BODY[FANSLY])
        assert r.status_code == 409 and _error(r) == "no_anchor", (r.status_code, r.text[:300])
    r = client.post("/api/of/v2/messages/queue", headers={"X-Account-Id": FANSLY}, json={"text": "hi", "user_ids": [7]})
    assert r.status_code == 501 and "platform_lacks:send_mass_message:audience_lists" in r.text, r.text[:300]
    assert LOADS == [], LOADS


if __name__ == "__main__":
    _harness.run()
