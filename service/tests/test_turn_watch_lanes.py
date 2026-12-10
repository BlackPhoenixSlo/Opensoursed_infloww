#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import update  # noqa: E402

import automation_executor as ax  # noqa: E402
import automations.reply_mass_funnel as a11  # noqa: E402
import dm_rate  # noqa: E402
from automations import funnel_decide as fd  # noqa: E402
from _watch_lane_helpers import _anchors, _at_hold, _fan_says, _ids, _out, _slow_typing  # noqa: E402
from automation_executor import run_once  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, FunnelState, Message  # noqa: E402

a11._STEP_GAP_S = 0


T0 = datetime.utcnow().replace(microsecond=0) - timedelta(days=1)
STEPS = [
    {"step": 1, "check_intervals_min": [2, 4, 10], "messages": ["m1a", "m1b"]},
    {"step": 2, "check_intervals_min": [2, 4, 10], "messages": ["m2a"]},
]


class _FunnelOF:

    def __init__(self):
        self.user_id = "999"
        self.sent: list[dict] = []

    def send_message(self, chat_id, text, **kw) -> dict:
        self.sent.append({"fan_id": int(chat_id), "text": text, **kw})
        return {"id": next(_ids), "text": text,
                "createdAt": datetime.utcnow().isoformat() + "+00:00"}


async def _funnel(aid: str, fan: int, steps=STEPS, media: dict | None = None) -> int:
    import json
    from db.models import Account, FunnelAccountMedia, MassMessageFunnel, MassRun
    async with get_session() as s:
        s.add(Account(id=aid))
        f = MassMessageFunnel(name=aid, opening_message="How many strokes? 😈",
                              media_indices="[]", steps_json=json.dumps(steps))
        s.add(f)
        await s.flush()
        if media:
            s.add(FunnelAccountMedia(funnel_id=f.id, account_id=aid, opening_media_ids="[]",
                                     steps_media_json=json.dumps(media)))
        mr = MassRun(account_id=aid, funnel_id=f.id, status="ok", recipient_count=1,
                     started_at=T0)
        s.add(mr)
        await s.flush()
        s.add(Message(account_id=aid, fan_id=fan, message_id=next(_ids), direction="out",
                      body="How many strokes? 😈", created_at=T0, mass_run_id=mr.id))
        s.add(Message(account_id=aid, fan_id=fan, message_id=next(_ids), direction="in",
                      body="haha a lot", created_at=T0 + timedelta(minutes=5)))
        return int(mr.id)


async def _funnel_tick(aid: str, fake: _FunnelOF) -> dict:
    ax._make_client = lambda account_id: fake  # type: ignore[attr-defined]
    return await run_once(aid, "reply_mass_funnel", payload={})


async def _due_again(aid: str, mr: int, fan: int) -> None:
    async with get_session() as s:
        await s.execute(update(FunnelState).where(FunnelState.mass_run_id == mr,
                                                  FunnelState.fan_id == fan)
                        .values(next_check_at=datetime.utcnow() - timedelta(minutes=1)))
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fan)
                        .values(automation_paused_until=None))
    await ax.release_fan_lease(aid, fan)


async def _fstate(mr: int, fan: int) -> FunnelState:
    async with get_session() as s:
        return await s.get(FunnelState, (mr, fan))


async def case_funnel_fan_before_the_first_bubble_sends_nothing_and_rewalks():
    aid, fan = "acc_tw_f1", 81001
    mr = await _funnel(aid, fan)
    fake = _FunnelOF()
    with _at_hold(a11, 1, _fan_says(aid, fan)):
        res = await _funnel_tick(aid, fake)
    assert fake.sent == [], fake.sent
    assert res["errors"] == 0 and res["advanced"] == 0, res
    st = await _fstate(mr, fan)
    assert st.current_step == 0 and st.sending_at is None, (st.current_step, st.sending_at)

    await _due_again(aid, mr, fan)
    with _anchors() as seen:
        res = await _funnel_tick(aid, fake)
    assert [m["text"] for m in fake.sent] == ["m1a", "m1b"], fake.sent
    assert [p for _, p in seen] == [0, 1] and len({a for a, _ in seen}) == 1, seen
    assert seen[0][0].startswith(f"{mr}:{fan}:0:"), seen
    assert (await _fstate(mr, fan)).current_step == 1


async def case_funnel_fan_mid_step_drops_the_rest_and_never_resends():
    aid, fan = "acc_tw_f2", 81002
    mr = await _funnel(aid, fan)
    fake = _FunnelOF()
    with _anchors() as seen, _at_hold(a11, 2, _fan_says(aid, fan)):
        res = await _funnel_tick(aid, fake)
    assert [m["text"] for m in fake.sent] == ["m1a"], fake.sent
    assert [p for _, p in seen] == [0] and seen[0][0].startswith(f"{mr}:{fan}:0:"), seen
    assert res["errors"] == 0 and res["advanced"] == 1, res
    assert (await _fstate(mr, fan)).current_step == 1

    await _due_again(aid, mr, fan)
    res = await _funnel_tick(aid, fake)
    assert [m["text"] for m in fake.sent] == ["m1a", "m2a"], fake.sent


async def case_funnel_operator_mid_step_yields():
    aid, fan = "acc_tw_f3", 81003
    mr = await _funnel(aid, fan)
    fake = _FunnelOF()

    async def operator():
        await _out(aid, fan, datetime.utcnow(), "hey its me")
    t0 = time.monotonic()
    with _slow_typing(a11, "m1b"), _at_hold(a11, 2, operator):
        res = await _funnel_tick(aid, fake)
    assert time.monotonic() - t0 < 10, time.monotonic() - t0
    assert [m["text"] for m in fake.sent] == ["m1a"], fake.sent
    assert res["errors"] == 0, res
    st = await _fstate(mr, fan)
    assert (st.current_step, st.status, st.last_error) == (1, "done", "chatter"), st


async def case_funnel_operator_before_the_first_bubble_yields_for_good():
    aid, fan = "acc_tw_f5", 81005
    mr = await _funnel(aid, fan)
    fake = _FunnelOF()

    async def operator():
        await _out(aid, fan, datetime.utcnow(), "hey its me")
    with _slow_typing(a11, "m1a"), _at_hold(a11, 1, operator):
        res = await _funnel_tick(aid, fake)
    assert fake.sent == [] and res["errors"] == 0, (fake.sent, res)
    st = await _fstate(mr, fan)
    assert (st.current_step, st.status, st.last_error, st.sending_at) == (0, "done", "chatter", None), st

    await _due_again(aid, mr, fan)
    await _funnel_tick(aid, fake)
    assert fake.sent == [], fake.sent


async def case_funnel_no_ppv_after_he_spoke():
    aid, fan = "acc_tw_f4", 81004
    mr = await _funnel(aid, fan, [{"step": 1, "type": "paid_ppv", "price": 30,
                                   "messages": ["unlock me"]}],
                       media={"1": {"media_files": [888]}})
    fake = _FunnelOF()
    with _at_hold(a11, 1, _fan_says(aid, fan, "hold on")):
        await _funnel_tick(aid, fake)
    assert fake.sent == [], fake.sent
    assert (await _fstate(mr, fan)).current_step == 0


async def case_funnel_purchase_mid_step_routes_by_fresh_facts():
    aid, fan = "acc_tw_f6", 81006
    mr = await _funnel(aid, fan, [
        {"step": 1, "check_intervals_min": [2], "messages": ["m1a", "m1b"],
         "next": {"bought": 3, "default": 2}},
        {"step": 2, "check_intervals_min": [2], "messages": ["m2a"]},
        {"step": 3, "check_intervals_min": [2], "messages": ["m3a"]},
    ])
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=next(_ids), direction="out",
                      body="old ppv", created_at=T0 - timedelta(hours=1), price_cents=1000))

    async def buys():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid, Message.body == "old ppv")
                            .values(is_paid=True, purchased_at=datetime.utcnow()))
    fake = _FunnelOF()
    with _at_hold(a11, 2, buys):
        res = await _funnel_tick(aid, fake)
    assert [m["text"] for m in fake.sent] == ["m1a"], fake.sent
    assert res["advanced"] == 1, res
    assert (await _fstate(mr, fan)).current_step == 2


async def case_funnel_operator_mid_last_step_completes_once():
    aid, fan = "acc_tw_f7", 81007
    mr = await _funnel(aid, fan, [{"step": 1, "messages": ["m1a", "m1b"]}])
    fake = _FunnelOF()

    async def operator():
        await _out(aid, fan, datetime.utcnow(), "hey its me")
    with _at_hold(a11, 2, operator):
        res = await _funnel_tick(aid, fake)
    assert [m["text"] for m in fake.sent] == ["m1a"], fake.sent
    assert res["completed"] == 1, res
    assert (await _fstate(mr, fan)).status == "done"


async def case_funnel_watch_error_after_the_rate_turn_hands_the_slot_back():
    calls: list[str] = []
    real_turn, real_release = dm_rate.turn, dm_rate.release

    async def turn(account_id, **kw):
        calls.append("turn")

    def release(account_id):
        calls.append("release")

    async def watch():
        if calls:
            raise RuntimeError("db gone")
        return None
    dm_rate.turn, dm_rate.release = turn, release
    try:
        await a11._send_step(_FunnelOF(), "acc_tw_f8", 81008, 1, {"step": 1}, ["hi"], False,
                             attempt=a11._Attempt(fd.Facts()), anchor="x", watch=watch)
    except RuntimeError:
        pass
    else:
        raise AssertionError("watch error swallowed")
    finally:
        dm_rate.turn, dm_rate.release = real_turn, real_release
    assert calls == ["turn", "release"], calls


_harness.run()
