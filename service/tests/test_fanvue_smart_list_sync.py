#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_smart_list_sync_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from _kind_verdict_seeds import TAG_RULE  # noqa: E402
from automations import smart_list_sync as sls  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, SmartList  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _Response, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN_A, FAN_B, SKIPPED = _uuid(0xF, 0x71), _uuid(0xF, 0x72), _uuid(0xF, 0x73)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "y" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
FAKE.add_fan(A, FAN_A, "sync_fan_a", "Sync Fan A")
FAKE.add_fan(A, FAN_B, "sync_fan_b", "Sync Fan B")

_REAL_PACED = ax.of_write_paced


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


ax._make_client = lambda account_id: FAKE.client(A)
ax.of_write_paced = _unpaced


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _list(*members: str) -> tuple[int, str]:
    key = str(uuid.uuid4())
    FAKE.add_custom_list(A, key, f"sync-{key[:8]}", datetime.now(timezone.utc), members)
    return fanvue_ids.to_alias(A, "list", key), key


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=A, nickname="Nova"))
    async with get_session() as s:
        s.add_all([Fan(account_id=A, fan_id=_fan(f), tags=json.dumps(["vip"])) for f in (FAN_A, FAN_B, SKIPPED)])

asyncio.run(_seed())


async def _rows(**values) -> int:
    async with get_session() as s:
        s.add(row := SmartList(account_id=A, rules_json=json.dumps({"rules": [TAG_RULE]}), **values))
        await s.flush()
        return int(row.id)


async def _clear() -> None:
    async with get_session() as s:
        for row in (await s.execute(SmartList.__table__.select())).all():
            await s.delete(await s.get(SmartList, row.id))


async def _sync(grant: str = "") -> tuple[dict, list[tuple]]:
    start = len(FAKE.calls)
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: grant}):
        stats = await sls.run(A, {}, run_id=1)
    return stats, [c for c in FAKE.calls[start:] if c[0] != "GET"]


async def case_a_partial_add_retries_only_the_fans_still_missing():
    await _clear()
    lid, key = _list()
    row = await _rows(name="VIPs", is_active=True, of_list_id=lid, of_list_name="VIPs")
    first, writes = await _sync()
    assert [(m, b["userUuids"]) for m, _p, b, *_ in writes] == [("POST", [FAN_A, FAN_B, SKIPPED])], writes
    assert FAKE.creators[A].custom_lists[key]["members"] == [FAN_A, FAN_B]
    assert first["status"] == "partial" and first["pending"] == 1, first
    for want in ([SKIPPED], [SKIPPED]):
        again, writes = await _sync()
        assert [(m, b["userUuids"]) for m, _p, b, *_ in writes] == [("POST", want)], writes
        assert again["status"] == "partial", again
        async with get_session() as s:
            got = await s.get(SmartList, row)
            assert got.sync_state == "pending" and got.sync_error == "1 fans could not be added", got.sync_error
            assert got.member_count == 2, got.member_count


async def case_an_ungranted_tombstone_stays_with_zero_deletes():
    await _clear()
    for active in (False, True):
        lid, key = _list(FAN_A)
        tomb = await _rows(name="Gone", is_active=False, sync_state="deleting", of_list_id=lid)
        if active:
            await _rows(name="Live", is_active=True)
        stats, writes = await _sync()
        assert [w for w in writes if w[0] == "DELETE"] == [], writes
        assert key in FAKE.creators[A].custom_lists
        want = {"status": "partial", "reason": "partial:platform_lacks:delete_list", "held_tombstones": [tomb]} \
            if active else {"status": "skipped", "reason": "platform_lacks:delete_list"}
        assert {k: stats.get(k) for k in want} == want, stats
        async with get_session() as s:
            assert (await s.get(SmartList, tomb)).sync_state == "deleting"
        await _clear()



_REAL_PAGE = FakeFanvue._offset_page


def _page_two_404s(rows, size, q, **extra):
    return _Response(404, {"error": "not_found"}) if q.get("cursor") else _REAL_PAGE(rows, size, q, **extra)


async def case_a_granted_tombstone_whose_second_member_page_404s_stays_with_zero_deletes():
    fans = [_uuid(0xE, i) for i in range(1, 52)]
    for f in fans:
        FAKE.add_fan(A, f, f"page_{f[-4:]}", "Page Fan")
    for broken in (True, False):
        await _clear()
        lid, key = _list(*fans)
        tomb = await _rows(name="Gone", is_active=False, sync_state="deleting", of_list_id=lid)
        grant = ",".join([f"{A}:delete_list:list={lid}", *(f"{A}:send_message:fan={_fan(f)}" for f in fans)])
        with patch.object(FakeFanvue, "_offset_page", staticmethod(_page_two_404s if broken else _REAL_PAGE)):
            _stats, writes = await _sync(grant)
        async with get_session() as s:
            kept = await s.get(SmartList, tomb)
        if broken:
            assert writes == [] and key in FAKE.creators[A].custom_lists, writes
            assert kept is not None and kept.sync_state == "deleting", kept
        else:
            assert [(m, p) for m, p, *_ in writes] == [("DELETE", f"/v1/chats/lists/custom/{key}")], writes
            assert kept is None and key not in FAKE.creators[A].custom_lists
    await _clear()


_harness.run()
