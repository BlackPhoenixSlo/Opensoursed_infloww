#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import automation_executor as ax  # noqa: E402
import dm_rate  # noqa: E402
import fan_lease  # noqa: E402
import nudge_config_api  # noqa: E402
from automations import nudge_online, nudge_online_fire, rhythm, welcome_compose  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, AutomationRule, Fan, FanLease, FanReplyControl, Message, NudgeState, ScheduledJob,
)


class _Clock:
    def __init__(self, start: datetime):
        self.now = start


_CLK = _Clock(datetime(2026, 3, 6, 15, 0, 0))


class _VDateTime(datetime):
    @classmethod
    def utcnow(cls) -> datetime:
        n = _CLK.now
        return datetime(n.year, n.month, n.day, n.hour, n.minute, n.second, n.microsecond)


class _FakeOF:
    def __init__(self, online: list[dict] | None = None):
        self.user_id = "999"
        self.online = online or []
        self.sent: list[tuple[int, str]] = []
        self._id = 8_500_000

    def iter_online_subscribers(self, **kw):
        return list(self.online)

    def send_message(self, chat_id, text, **kw):
        self._id += 1
        self.sent.append((int(chat_id), str(text)))
        return {"id": self._id, "text": f"<p>{text}</p>", "createdAt": _CLK.now.isoformat() + "+00:00"}


_BASE_CFG = {
    "enabled": True, "delay_minutes": 4, "jitter_minutes": 0, "gap_minutes": 5,
    "quiet_hours": [0, 7], "require_welcomed": False, "online_recent_minutes": 10,
    "min_hours_between_nudges": 12, "max_no_reply": 3, "active_convo_hours": 6,
    "nudge_line_text": True, "nudge_line_image": False, "repeat_mode": "new",
}


async def _seed(aid: str, *, tz: str | None = "America/New_York", utc_offset: int | None = None) -> None:
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(
            account_id=aid, timezone=tz, utc_offset=utc_offset,
            nudge_config_json=json.dumps(_BASE_CFG),
        ))
        s.add(AutomationRule(
            account_id=aid, name="nudge", kind="nudge_online",
            trigger_json=json.dumps({"every_seconds": 60}), steps_json="{}", is_enabled=True,
        ))
        s.add(NudgeState(
            account_id=aid, fan_id=1, last_seen_online_at=_CLK.now - timedelta(days=1),
        ))


async def case_nudge_respects_pause_muted_and_reply_control_at_scan_and_fire():
    aid = "nac3_nudge_gates"
    _CLK.now = datetime(2026, 3, 6, 15, 0, 0)
    await _seed(aid)
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=2001, real_name="Paused",
                  automation_paused_until=_CLK.now + timedelta(hours=1)))
        s.add(Fan(account_id=aid, fan_id=2002, real_name="Muted", is_muted=True, source="creator_we_follow"))
        s.add(Fan(account_id=aid, fan_id=2003, real_name="HumanOnly"))
        s.add(FanReplyControl(account_id=aid, fan_id=2003, mode="human", version=1, changed_at=_CLK.now))
        s.add(Fan(account_id=aid, fan_id=2004, real_name="LatePause"))
    fake = _FakeOF([{"id": f, "name": f"F{f}"} for f in (2001, 2002, 2003, 2004)])

    with patch.object(nudge_online, "datetime", _VDateTime), \
            patch.object(nudge_online_fire, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(fan_lease, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda _a: fake):
        res = await ax.run_once(aid, "nudge_online", payload={})
        assert res["enqueued"] == 1, f"only unpaused/unmuted/non-human fan 2004 should enqueue, got {res}"
        assert res["skip_reasons"].get("paused") == 1, res
        assert res["skip_reasons"].get("muted_creator") == 1, res
        assert res["skip_reasons"].get("reply_control") == 1, res

        await fan_lease.start_fan_cooldown(aid, 2004, cooldown_s=3600)
        _CLK.now = _CLK.now + timedelta(minutes=5)
        r_fire = await ax.run_once(aid, "nudge_online_fire", payload={"fan_id": 2004})
        assert r_fire["sent"] == 0 and r_fire["skipped"] == "paused", r_fire
        assert fake.sent == [], fake.sent


async def _fire_with_wait(aid: str, fan_id: int, *, event=None, at: int = 0) -> tuple[dict, _FakeOF]:
    _CLK.now = datetime(2026, 3, 6, 4, 58, 0)
    await _seed(aid)
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fan_id, real_name="Waits"))
        s.add(Message(account_id=aid, fan_id=fan_id, message_id=fan_id * 10, direction="in", body="old",
                      created_at=_CLK.now - timedelta(days=2)))
        s.add(NudgeState(account_id=aid, fan_id=fan_id, last_seen_online_at=_CLK.now, pending_job_id=77))
    fake = _FakeOF()
    fake.account_id = aid
    send = fake.send_message

    def send_and_record(chat_id, text, **kw):
        dm_rate.record(aid)
        return send(chat_id, text, **kw)

    fake.send_message = send_and_record
    real_turn, waits = dm_rate.turn, []

    async def slow_turn(account_id, **kw):
        had = dm_rate._TICKET.get()
        await real_turn(account_id, **{**kw, "operator": False})
        if dm_rate._TICKET.get() is not had:
            waits.append(account_id)
            _CLK.now += timedelta(seconds=30)
            if event is not None and len(waits) == at:
                await event(aid, fan_id)
        return 0.0

    async def two_parts(*_a, **_k):
        return [{"text": t, "media": [], "idx": 0} for t in ("part one", "part two")], "night"

    with patch.object(nudge_online, "datetime", _VDateTime), \
            patch.object(nudge_online_fire, "datetime", _VDateTime), \
            patch.object(nudge_online_fire, "_compose_messages", two_parts), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(fan_lease, "datetime", _VDateTime), \
            patch.object(dm_rate, "turn", slow_turn), \
            patch.object(ax, "_make_client", lambda _a: fake):
        res = await ax.run_once(aid, "nudge_online_fire", payload={"fan_id": fan_id})
    async with get_session() as s:
        st = await s.get(NudgeState, (aid, fan_id))
        assert st.pending_job_id is None and st.nudge_count == int(bool(fake.sent)), (st.pending_job_id, st.nudge_count)
        assert await s.get(FanLease, (aid, fan_id)) is None
    assert len(dm_rate._window(aid).sent) == len(fake.sent), "a turn no DM used stayed booked"
    return res, fake


async def _message_lands(aid: str, fan_id: int, direction: str = "out") -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan_id, message_id=fan_id * 10 + 1, direction=direction,
                      body="hey, back now", created_at=_CLK.now))


async def _fan_writes(aid: str, fan_id: int) -> None:
    await _message_lands(aid, fan_id, "in")


async def _pause(aid: str, fan_id: int) -> None:
    await fan_lease.start_fan_cooldown(aid, fan_id, cooldown_s=1800)


async def _night_falls(_aid: str, _fan_id: int) -> None:
    _CLK.now = datetime(2026, 3, 6, 5, 1, 0)


async def _human_only(aid: str, fan_id: int) -> None:
    async with get_session() as s:
        s.add(FanReplyControl(account_id=aid, fan_id=fan_id, mode="human", version=1, changed_at=_CLK.now))


async def case_nudge_rechecks_after_every_dm_rate_wait():
    wrong = []
    events = ((_message_lands, "raced"), (_fan_writes, "raced"), (_pause, "paused"), (_night_falls, "quiet_hours"))
    for n, (event, want) in enumerate(events):
        res, fake = await _fire_with_wait(f"nac3_nudge_w1_{n}", 2100 + n, event=event, at=1)
        if fake.sent or res["sent"] or res.get("skipped") != want:
            wrong.append((event.__name__, 1, res, fake.sent))
    for n, (event, _want) in enumerate(events):
        res, fake = await _fire_with_wait(f"nac3_nudge_w2_{n}", 2200 + n, event=event, at=2)
        if [t for _, t in fake.sent] != ["part one"] or res["sent"] != 1:
            wrong.append((event.__name__, 2, res, fake.sent))
    assert not wrong, wrong


async def case_nudge_refused_before_the_wire_frees_its_dm_turn():
    res, fake = await _fire_with_wait("nac3_nudge_ctl", 2400, event=_human_only, at=1)
    assert not fake.sent and res.get("skipped") == "reply_control", (res, fake.sent)


async def case_nudge_undisturbed_sends_both_parts():
    res, fake = await _fire_with_wait("nac3_nudge_both", 2300)
    assert [t for _, t in fake.sent] == ["part one", "part two"] and res["sent"] == 2, (res, fake.sent)


async def case_nudge_iana_dst_quiet_hours_and_cross_account_isolation():
    acct_ny, acct_eu, fan_id = "nac3_nudge_ny", "nac3_nudge_eu", 3001
    _CLK.now = datetime(2026, 3, 8, 6, 30, 0)
    await _seed(acct_ny, tz="America/New_York", utc_offset=None)
    await _seed(acct_eu, tz="Europe/Ljubljana", utc_offset=None)
    async with get_session() as s:
        s.add(Fan(account_id=acct_ny, fan_id=fan_id, real_name="Shared"))
        s.add(Fan(account_id=acct_eu, fan_id=fan_id, real_name="Shared"))
    fakes = {
        acct_ny: _FakeOF([{"id": fan_id, "name": "Shared"}]),
        acct_eu: _FakeOF([{"id": fan_id, "name": "Shared"}]),
    }

    with patch.object(nudge_online, "datetime", _VDateTime), \
            patch.object(nudge_online_fire, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda a: fakes[str(a)]):
        r_ny_est = await ax.run_once(acct_ny, "nudge_online", payload={})
        r_eu_cet = await ax.run_once(acct_eu, "nudge_online", payload={})
        assert r_ny_est["enqueued"] == 0 and r_ny_est["skip_reasons"].get("quiet_hours") == 1, r_ny_est
        assert r_eu_cet["enqueued"] == 1, r_eu_cet

        _CLK.now = datetime(2026, 3, 8, 8, 30, 0)
        r_ny_edt = await ax.run_once(acct_ny, "nudge_online", payload={})
        assert r_ny_edt["enqueued"] == 0 and r_ny_edt["skip_reasons"].get("quiet_hours") == 1, r_ny_edt

        _CLK.now = datetime(2026, 3, 8, 11, 10, 0)
        r_ny_awake = await ax.run_once(acct_ny, "nudge_online", payload={})
        assert r_ny_awake["enqueued"] == 1, r_ny_awake


async def case_nudge_recovers_unstarted_cancelled_but_never_started_or_errored_job():
    aid, fan_id = "nac3_nudge_stuck", 4001
    _CLK.now = datetime(2026, 3, 9, 15, 0, 0)
    await _seed(aid)
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fan_id, real_name="Stuck"))
    fake = _FakeOF([{"id": fan_id, "name": "Stuck"}])

    with patch.object(nudge_online, "datetime", _VDateTime), \
            patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(ax, "_make_client", lambda _a: fake):
        r1 = await ax.run_once(aid, "nudge_online", payload={})
        assert r1["enqueued"] == 1, r1
        async with get_session() as s:
            st = await s.get(NudgeState, (aid, fan_id))
            dead_id = st.pending_job_id
            j = await s.get(ScheduledJob, dead_id)
            j.status = "cancelled"
        _CLK.now = _CLK.now + timedelta(minutes=10)
        r2 = await ax.run_once(aid, "nudge_online", payload={})
        assert r2["enqueued"] == 1, f"dead cancelled pending_job_id stuck the fan: {r2}"
        async with get_session() as s:
            st2 = await s.get(NudgeState, (aid, fan_id))
            assert st2.pending_job_id is not None and st2.pending_job_id != dead_id, (st2.pending_job_id, dead_id)
            err_id = st2.pending_job_id
            jobs = (await s.execute(select(ScheduledJob).where(
                ScheduledJob.account_id == aid, ScheduledJob.kind == "nudge_online_fire"
            ))).scalars().all()
            assert len(jobs) == 2

        for status, attempts in (("error", 0), ("error", 3), ("cancelled", 1)):
            async with get_session() as s:
                j2 = await s.get(ScheduledJob, err_id)
                j2.status, j2.attempts = status, attempts
            _CLK.now = _CLK.now + timedelta(minutes=10)
            r_err = await ax.run_once(aid, "nudge_online", payload={})
            assert r_err["enqueued"] == 0 and r_err["skip_reasons"].get("pending") == 1, (
                f"{status} job with {attempts} attempts may have sent, must not recover: {r_err}"
            )
        async with get_session() as s:
            st3 = await s.get(NudgeState, (aid, fan_id))
            assert st3.pending_job_id == err_id, (st3.pending_job_id, err_id)
            jobs = (await s.execute(select(ScheduledJob).where(
                ScheduledJob.account_id == aid, ScheduledJob.kind == "nudge_online_fire"
            ))).scalars().all()
            assert len(jobs) == 2, [j.status for j in jobs]


async def case_nudge_preview_uses_iana_timezone_matching_sender():
    aid = "nac3_nudge_tokyo"
    _CLK.now = datetime(2026, 3, 9, 18, 14, 0)
    await _seed(aid, tz="Asia/Tokyo", utc_offset=None)
    with patch.object(rhythm, "datetime", _VDateTime), \
            patch.object(welcome_compose, "datetime", _VDateTime), \
            patch.object(nudge_config_api, "assert_account_owned", lambda _a: None):
        sender_cfg = await nudge_online._load_nudge_config(aid)
        _, sender_slot = await nudge_online._compose_messages(aid, None, sender_cfg, None, None)
        preview = await nudge_config_api.preview_nudge(
            nudge_config_api._PreviewBody(account_id=aid, config=_BASE_CFG)
        )
        assert sender_slot == "night", sender_slot
        assert preview["slot"] == sender_slot, f"preview slot {preview['slot']!r} != sender slot {sender_slot!r}"


_harness.run(
    case_nudge_respects_pause_muted_and_reply_control_at_scan_and_fire,
    case_nudge_iana_dst_quiet_hours_and_cross_account_isolation,
    case_nudge_rechecks_after_every_dm_rate_wait,
    case_nudge_refused_before_the_wire_frees_its_dm_turn,
    case_nudge_undisturbed_sends_both_parts,
    case_nudge_recovers_unstarted_cancelled_but_never_started_or_errored_job,
    case_nudge_preview_uses_iana_timezone_matching_sender,
)
