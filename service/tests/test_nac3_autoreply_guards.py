#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import automation_executor as ax  # noqa: E402
import dm_rate  # noqa: E402
import fan_lease  # noqa: E402
import llm_client  # noqa: E402
from automations import autoreply, rhythm  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountAiConfig, Employee, Fan, Message  # noqa: E402


class _Clock:
    def __init__(self, start: datetime):
        self.now = start


_CLK = _Clock(datetime(2026, 3, 8, 8, 30, 0))


class _VDateTime(datetime):
    @classmethod
    def utcnow(cls) -> datetime:
        n = _CLK.now
        return datetime(n.year, n.month, n.day, n.hour, n.minute, n.second, n.microsecond)


class _FakeOF:
    def __init__(self):
        self.user_id = "999"
        self.sent: list[tuple[int, str]] = []
        self._id = 9_600_000

    def send_message(self, chat_id, text, **kw):
        self._id += 1
        self.sent.append((int(chat_id), str(text)))
        return {"id": self._id, "text": f"<p>{text}</p>",
                "createdAt": _CLK.now.isoformat() + "+00:00"}


async def _seed(aid: str, *, tz: str, utc_offset: int | None = None, quiet_hours=None) -> None:
    ar_cfg = {
        "enabled": True, "silence_min_minutes": 10, "silence_max_minutes": 1440,
        "step_in_max_minutes": 0, "max_nudges": 2, "min_gap_minutes": 5,
        "quiet_hours_json": quiet_hours, "info_not_required": True,
        "folders_enabled": False, "new_fans_enabled": True,
        "new_fan_hours": 720, "new_fan_max_spend_cents": 100_000,
    }
    style = json.dumps({k: False for k in (
        "autoreply", "typos_autoreply", "nonnative_autoreply", "nonnative_spacing_autoreply")})
    async with get_session() as s:
        if await s.get(Employee, 7) is None:
            s.add(Employee(id=7, display_name="Chatter7", color="#112233", is_active=True))
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(
            account_id=aid, timezone=tz, utc_offset=utc_offset,
            autoreply_config_json=json.dumps(ar_cfg), style_config_json=style,
        ))


async def _seed_waiting_fan(aid: str, fid: int, mid: int) -> None:
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fid, of_display_name="Jack",
                  subscribed_at=_CLK.now - timedelta(days=2), lifetime_spend_cents=0))
        s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction="in",
                      body="<p>u awake?</p>", created_at=_CLK.now - timedelta(minutes=30)))


async def case_autoreply_iana_dst_quiet_hours_and_cross_account_isolation():
    acct_ny, acct_eu, fid = "nac3_ar_ny", "nac3_ar_eu", 5001
    _CLK.now = datetime(2026, 3, 8, 8, 30, 0)
    await _seed(acct_ny, tz="America/New_York", utc_offset=None, quiet_hours=[0, 7])
    await _seed(acct_eu, tz="Europe/Ljubljana", utc_offset=None, quiet_hours=[0, 7])
    await _seed_waiting_fan(acct_ny, fid, 50011)
    await _seed_waiting_fan(acct_eu, fid, 50012)
    fakes = {acct_ny: _FakeOF(), acct_eu: _FakeOF()}

    async def _llm(**kw):
        return SimpleNamespace(content="heyy babe", call_id=1)

    async def _key(*a, **kw):
        return True

    async def _no_hold(*a, **kw):
        return None

    async def _no_dm(*a, **kw):
        return 0.0

    with patch.object(autoreply, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(fan_lease, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda a: fakes[str(a)]), \
            patch.object(llm_client, "chat", _llm), \
            patch.object(llm_client, "llm_key_available", _key), \
            patch.object(autoreply, "hold_with_typing", _no_hold), \
            patch.object(dm_rate, "turn", _no_dm):
        r_ny = await ax.run_once(acct_ny, "autoreply", payload={"only_fan_ids": [fid]})
        r_eu = await ax.run_once(acct_eu, "autoreply", payload={"only_fan_ids": [fid]})
        assert r_ny.get("quiet_hours") is True and r_ny["sent"] == 0, r_ny
        assert fakes[acct_ny].sent == [], fakes[acct_ny].sent
        assert r_eu["sent"] == 1 and len(fakes[acct_eu].sent) == 1, r_eu

        _CLK.now = datetime(2026, 3, 8, 11, 10, 0)
        r_ny_awake = await ax.run_once(acct_ny, "autoreply", payload={"only_fan_ids": [fid]})
        assert r_ny_awake["sent"] == 1 and len(fakes[acct_ny].sent) == 1, r_ny_awake


async def case_autoreply_aborts_on_human_stall_and_preserves_multi_bubble():
    aid, fid_race, fid_mid, fid_ok = "nac3_ar_wire", 5002, 5003, 5004
    _CLK.now = datetime(2026, 3, 10, 17, 0, 0)
    await _seed(aid, tz="America/New_York", utc_offset=None, quiet_hours=[0, 7])
    await _seed_waiting_fan(aid, fid_race, 50021)
    await _seed_waiting_fan(aid, fid_mid, 50031)
    await _seed_waiting_fan(aid, fid_ok, 50041)
    fake = _FakeOF()

    async def _llm(**kw):
        return SimpleNamespace(content="first line babe\nsecond line for u", call_id=1)

    async def _key(*a, **kw):
        return True

    async def _no_dm(*a, **kw):
        return 0.0

    holds: dict[int, int] = {}

    async def _hold_with_race(account_id, fan_id, seconds, **kw):
        fid = int(fan_id)
        holds[fid] = holds.get(fid, 0) + 1
        _CLK.now = _CLK.now + timedelta(seconds=5)
        if fid == fid_race and holds[fid] == 1:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=fid_race, message_id=50029, direction="out",
                              body="human replied!", sent_by_employee_id=7, created_at=_CLK.now))
            await fan_lease.start_fan_cooldown(aid, fid_race, cooldown_s=1800)
        elif fid == fid_mid and holds[fid] == 2:
            await fan_lease.start_fan_cooldown(aid, fid_mid, cooldown_s=1800)

    with patch.object(autoreply, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(fan_lease, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda _a: fake), \
            patch.object(llm_client, "chat", _llm), \
            patch.object(llm_client, "llm_key_available", _key), \
            patch.object(autoreply, "hold_with_typing", _hold_with_race), \
            patch.object(dm_rate, "turn", _no_dm):
        r_race = await ax.run_once(aid, "autoreply", payload={"only_fan_ids": [fid_race]})
        assert r_race["sent"] == 0, f"autoreply double-sent over human during typing hold: {r_race}"
        assert [x for x in fake.sent if x[0] == fid_race] == [], fake.sent

        r_mid = await ax.run_once(aid, "autoreply", payload={"only_fan_ids": [fid_mid]})
        mid_bubbles = [x for x in fake.sent if x[0] == fid_mid]
        assert r_mid["sent"] == 1 and len(mid_bubbles) == 1, (
            f"second bubble should abort when paused mid-send: {r_mid}, {mid_bubbles}"
        )

        r_ok = await ax.run_once(aid, "autoreply", payload={"only_fan_ids": [fid_ok]})
        ok_bubbles = [x for x in fake.sent if x[0] == fid_ok]
        assert r_ok["sent"] == 1 and len(ok_bubbles) == 2, (
            f"intentional multi-bubble send must be preserved: {r_ok}, {ok_bubbles}"
        )


async def _run_two_bubbles(aid: str, fids: list[int], hold) -> tuple[dict, _FakeOF, list[int]]:
    fake, asked = _FakeOF(), []

    async def _llm(**kw):
        asked.append(int(kw["fan_id"]))
        return SimpleNamespace(content="first line babe\nsecond line for u", call_id=1)

    async def _key(*a, **kw):
        return True

    async def _no_dm(*a, **kw):
        return 0.0

    with patch.object(autoreply, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(fan_lease, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda _a: fake), \
            patch.object(llm_client, "chat", _llm), \
            patch.object(llm_client, "llm_key_available", _key), \
            patch.object(autoreply, "hold_with_typing", hold), \
            patch.object(dm_rate, "turn", _no_dm):
        res = await ax.run_once(aid, "autoreply", payload={"only_fan_ids": fids})
    return res, fake, asked


async def case_autoreply_quiet_hours_start_mid_run_finishes_reply_then_stops():
    before, night = datetime(2026, 3, 10, 3, 58, 0), datetime(2026, 3, 10, 4, 1, 0)
    for at_hold, bubbles in ((1, 0), (2, 2), (3, 2)):
        aid, fids = f"nac3_ar_quiet{at_hold}", [5101, 5102, 5103]
        _CLK.now = before
        await _seed(aid, tz="America/New_York", quiet_hours=[0, 7])
        for fid in fids:
            await _seed_waiting_fan(aid, fid, fid * 10)
        holds = []

        async def _hold(_aid, fan_id, _seconds, **kw):
            holds.append(int(fan_id))
            if len(holds) == at_hold:
                _CLK.now = night

        res, fake, asked = await _run_two_bubbles(aid, fids, _hold)
        assert len(fake.sent) == bubbles and res["sent"] == bubbles // 2, (at_hold, res, fake.sent)
        assert res.get("quiet_hours") is True and len(asked) == (1 if at_hold == 1 else 2), (at_hold, res, asked)


async def case_autoreply_stops_after_a_human_reply_that_set_no_pause():
    aid, fid = "nac3_ar_nopause", 5201
    _CLK.now = datetime(2026, 3, 10, 17, 0, 0)
    await _seed(aid, tz="America/New_York", quiet_hours=[0, 7])
    await _seed_waiting_fan(aid, fid, 52011)
    holds = []

    async def _hold(_aid, _fan_id, _seconds, **kw):
        holds.append(1)
        _CLK.now += timedelta(seconds=5)
        if len(holds) == 2:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=fid, message_id=52019, direction="out",
                              body="human replied!", created_at=_CLK.now))

    res, fake, _ = await _run_two_bubbles(aid, [fid], _hold)
    assert res["sent"] == 1 and len(fake.sent) == 1, f"bubble 2 went out over a human reply: {res}, {fake.sent}"


_harness.run(
    case_autoreply_iana_dst_quiet_hours_and_cross_account_isolation,
    case_autoreply_aborts_on_human_stall_and_preserves_multi_bubble,
    case_autoreply_quiet_hours_start_mid_run_finishes_reply_then_stops,
    case_autoreply_stops_after_a_human_reply_that_set_no_pause,
)
