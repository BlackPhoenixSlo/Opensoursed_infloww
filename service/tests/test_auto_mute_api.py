#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402
import json  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
import pytest  # noqa: E402

import auth  # noqa: E402
import auto_mute_api as api  # noqa: E402
from automations import auto_mute_never_buyers as amn  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AutoMute, AutomationRun, Fan, ScheduledJob, User, UserAccount, UserSetting  # noqa: E402

_A, _B = "am_a", "am_b"


async def _seed():
    async with get_session() as s:
        if await s.get(Account, _A) is not None:
            return
        s.add_all([
            Account(id=_A, nickname="Ashley"),
            Account(id=_B, nickname="Other"),
            User(id="u-master", username="master", password="x", is_admin=True),
            User(id="u-other", username="other", password="x"),
            User(id="u-coowner", username="coowner", password="x"),
        ])
        await s.flush()
        s.add_all([
            UserAccount(user_id="u-master", account_id=_A),
            UserAccount(user_id="u-other", account_id=_B),
            Fan(account_id=_A, fan_id=101, of_display_name="Lil Choco"),
            Fan(account_id=_A, fan_id=102, of_username="quiet_fan"),
            Fan(account_id=_A, fan_id=103, of_display_name="Hand Unmute"),
            Fan(account_id=_A, fan_id=104, of_display_name="Chatter Mute"),
            Fan(account_id=_A, fan_id=105, of_display_name="Unmute Err"),
            Fan(account_id=_A, fan_id=106, of_display_name="Spender Row"),
            AutoMute(account_id=_A, fan_id=101, muted_at=datetime(2026, 12, 14, 10, 0),
                     sent=52, bought=0, state="muted", changed_at=datetime(2026, 12, 15, 11, 0)),
            AutoMute(account_id=_A, fan_id=102, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=50, bought=0, state="unmuted_bought", changed_at=datetime(2026, 12, 15, 12, 0)),
            AutoMute(account_id=_A, fan_id=103, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=55, bought=0, state="unmuted_by_hand", changed_at=datetime(2026, 12, 15, 12, 1)),
            AutoMute(account_id=_A, fan_id=104, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=0, bought=0, state="chatter", changed_at=datetime(2026, 12, 15, 12, 2)),
            AutoMute(account_id=_A, fan_id=105, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=60, bought=0, state="unmute_failed", changed_at=datetime(2026, 12, 15, 12, 3)),
            AutoMute(account_id=_A, fan_id=106, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=51, bought=0, state="spender", changed_at=datetime(2026, 12, 15, 13, 0)),
            AutoMute(account_id=_B, fan_id=201, muted_at=datetime(2026, 12, 14, 9, 0),
                     sent=60, bought=0, state="muted", changed_at=datetime(2026, 12, 15, 13, 0)),
            ScheduledJob(account_id=_A, kind="auto_mute_never_buyers", payload_json="{}",
                         run_at=datetime(2026, 12, 15, 12, 0), status="done"),
            AutomationRun(account_id=_A, kind="auto_mute_never_buyers", status="done",
                          started_at=datetime(2026, 12, 15, 12, 30),
                          completed_at=datetime(2026, 12, 15, 12, 35)),
        ])
        await s.commit()


def test_status_scopes_worker_states_automation_run_and_excludes_spenders():
    async def go():
        await _seed()
        tok = auth._request_user.set(auth.AuthedUser("u-am", "am_owner", frozenset({_A})))
        try:
            with patch.object(amn, "_live_ids", AsyncMock(return_value=[_A])):
                got = await api.auto_mute_status(None)
            with patch.object(amn, "_live_ids", AsyncMock(return_value=[])):
                dead = await api.auto_mute_status(None)
        finally:
            auth._request_user.reset(tok)
        assert (got["muted"], got["unmuted"], got["by_hand"], got["failed"]) == (1, 1, 2, 1), got
        assert (got["active_creators"], got["total_creators"]) == (1, 1), got
        assert (dead["active_creators"], dead["total_creators"]) == (0, 1), dead
        assert got["last_run_at"] == "2026-12-15T12:35:00Z", got
        states = [r["state"] for r in got["recent"]]
        assert "spender" not in states, got
        assert [(r["account_name"], r["fan_name"], r["sent"], r["state"]) for r in got["recent"]] == [
            ("Ashley", "Unmute Err", 60, "unmute_failed"),
            ("Ashley", "Chatter Mute", 0, "chatter"),
            ("Ashley", "Hand Unmute", 55, "unmuted_by_hand"),
            ("Ashley", "@quiet_fan", 50, "unmuted_bought"),
            ("Ashley", "Lil Choco", 52, "muted"),
        ], got
    asyncio.run(go())


def test_master_scopes_to_own_agency_explicit_account_and_unauthed_rejected():
    async def go():
        await _seed()
        with pytest.raises(HTTPException) as exc:
            await api.auto_mute_status(None)
        assert exc.value.status_code == 401
        tok = auth._request_user.set(auth.AuthedUser("u-master", "master", frozenset({_A, _B}), is_admin=True))
        try:
            with patch.object(amn, "_live_ids", AsyncMock(return_value=[_A, _B])):
                got = await api.auto_mute_status(None)
                with pytest.raises(HTTPException) as exc_other:
                    await api.auto_mute_status(_B)
                assert exc_other.value.status_code == 403
        finally:
            auth._request_user.reset(tok)
        assert all(r["account_id"] == _A for r in got["recent"]), got
        assert got["muted"] == 1, got
    asyncio.run(go())


def test_shared_creator_paused_by_coowner_and_large_fan_id_string():
    async def go():
        await _seed()
        big_id = 900719925474099312
        async with get_session() as s:
            s.add(UserAccount(user_id="u-coowner", account_id=_A))
            s.add(UserSetting(user_id="u-coowner", tab="messaging",
                              config_json=json.dumps({"auto_mute_never_buyers": False})))
            s.add(AutoMute(account_id=_A, fan_id=big_id, muted_at=datetime(2026, 12, 15, 14, 0),
                           sent=50, bought=0, state="muted", changed_at=datetime(2026, 12, 15, 14, 0)))
            await s.commit()
        tok = auth._request_user.set(auth.AuthedUser("u-master", "master", frozenset({_A, _B}), is_admin=True))
        try:
            with patch.object(amn, "_live_ids", AsyncMock(return_value=[_A])):
                got = await api.auto_mute_status(None)
        finally:
            auth._request_user.reset(tok)
        assert (got["active_creators"], got["total_creators"]) == (0, 1), got
        assert got["recent"][0]["fan_id"] == str(big_id), got["recent"][0]
    asyncio.run(go())


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
