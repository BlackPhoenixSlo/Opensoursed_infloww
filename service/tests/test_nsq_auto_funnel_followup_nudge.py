from __future__ import annotations

import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import event, select, update

_SERVICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_SERVICE))
sys.path.insert(0, str(_SERVICE / "tests"))

_TMP = tempfile.TemporaryDirectory(prefix="nsq-auto-ffn-")
os.environ["CHATTERLY_DB_PATH"] = str(Path(_TMP.name) / "test.db")
os.environ["CHATTERLY_TEST_MODE"] = "1"
os.environ["OF_AUTOMATION_ENABLE"] = "1"

import _harness  # noqa: E402
import automation_executor as ax  # noqa: E402
import dm_rate  # noqa: E402
import llm_client  # noqa: E402
import read_cache  # noqa: E402
from automations import nudge_online, reply_mass_funnel, send_followup, send_welcome  # noqa: E402
from db.engine import engine as async_engine, get_session, init_db  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, AutomationRule, Blacklist, Fan, FollowupState,
    FunnelAccountMedia, FunnelState, MassMessageFunnel, MassRun, Message,
    NudgeState, ScheduledJob, SkipList, WelcomeSent,
)

dm_rate.DEFAULT_PER_MIN = 10000
dm_rate.limit = lambda: 10000


@contextmanager
def _capture_sql():
    stmts: list[str] = []

    def _on_exec(_conn, _cursor, statement, _params, _ctx, _many):
        stmts.append(" ".join(statement.split()))

    event.listen(async_engine.sync_engine, "before_cursor_execute", _on_exec)
    try:
        yield stmts
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", _on_exec)


_DB_INIT = False


async def _seed_account(aid: str) -> None:
    global _DB_INIT
    if not _DB_INIT:
        await init_db()
        _DB_INIT = True
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(account_id=aid))


class _FakeOF:
    def __init__(self, *, online=None, notifs=None):
        self.online = online or []
        self.notifs = notifs or []
        self.sent: list[tuple[int, str]] = []
        self._next_id = 900_000

    def iter_online_subscribers(self, max_fans=200):
        return list(self.online[:max_fans])

    def notifications(self, limit=50, offset=0, type="subscribed"):
        return {"list": list(self.notifs) if offset == 0 else [], "hasMore": False}

    def send_message(self, fan_id: int, text: str, **_kw):
        self._next_id += 1
        self.sent.append((int(fan_id), text))
        return {"id": self._next_id, "text": text, "createdAt": datetime.utcnow().isoformat() + "Z"}

    def get_user(self, *_a, **_k):
        return {"id": 1, "subscribedBy": True}

    def subscribe_user(self, *_a, **_k):
        return {"ok": True}

    def vault_lists(self, **_k):
        return {"list": []}


async def case_adopt_list_recipients_batches_updates_without_n_plus_1():
    aid = "acc_ffn_adopt"
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        fn = MassMessageFunnel(
            name="adopt_fn", opening_message="hey babe want a treat",
            steps_json=json.dumps([{"step": 1, "messages": ["step 1"]}]),
        )
        s.add(fn)
        await s.flush()
        mr = MassRun(account_id=aid, funnel_id=fn.id, status="ok", started_at=now - timedelta(minutes=30))
        s.add(mr)
        await s.flush()
        mr_id = int(mr.id)
        for i in range(15):
            fid = 1000 + i
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}"))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=2000 + i, direction="out",
                body="<p>Hey babe want a treat</p>", created_at=now - timedelta(minutes=20),
            ))

    with _capture_sql() as stmts:
        adopted = await reply_mass_funnel._adopt_list_recipients(
            aid, mr_id, now - timedelta(minutes=30), {"hey babe want a treat"}, set(),
        )
    assert adopted == 15, adopted
    msg_selects = [q for q in stmts if q.upper().startswith("SELECT") and "messages" in q.lower()]
    msg_updates = [q for q in stmts if q.upper().startswith("UPDATE") and "messages" in q.lower()]
    assert len(msg_selects) <= 1, f"expected <=1 messages SELECT, got {len(msg_selects)}"
    assert len(msg_updates) <= 1, f"expected <=1 bulk messages UPDATE, got {len(msg_updates)}"

    async with get_session() as s:
        tagged = (await s.execute(
            select(Message.fan_id).where(Message.account_id == aid, Message.mass_run_id == mr_id)
        )).all()
    assert len(tagged) == 15, len(tagged)


async def case_reply_mass_funnel_batches_discover_facts_and_caches_steps():
    aid = "acc_ffn_rmf"
    await _seed_account(aid)
    now = datetime.utcnow()
    steps = [
        {"step": 1, "messages": ["first reply"]},
        {"step": 2, "messages": ["second reply"]},
    ]
    async with get_session() as s:
        fn = MassMessageFunnel(
            name="walk_fn", opening_message="open hi", steps_json=json.dumps(steps),
        )
        s.add(fn)
        await s.flush()
        fn_id = int(fn.id)
        s.add(FunnelAccountMedia(funnel_id=fn_id, account_id=aid, opening_media_ids="[]", steps_media_json="{}"))
        mr = MassRun(account_id=aid, funnel_id=fn_id, status="ok", started_at=now - timedelta(hours=1))
        s.add(mr)
        await s.flush()
        mr_id = int(mr.id)
        for i in range(8):
            fid = 3000 + i
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"r{fid}", of_display_name=f"R{fid}"))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=4000 + i * 2, direction="out",
                mass_run_id=mr_id, body="open hi", created_at=now - timedelta(minutes=50),
            ))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=4001 + i * 2, direction="in",
                body="hey yes tell me more", created_at=now - timedelta(minutes=10),
            ))

    fake = _FakeOF()
    with patch.object(ax, "_make_client", lambda _aid: fake):
        with _capture_sql() as stmts:
            res = await reply_mass_funnel.run(aid, {"max_chats": 8}, run_id=1)
    assert res["discovered"] == 8 and res["advanced"] == 8 and len(fake.sent) == 8, (res, fake.sent)

    resp_ins = [q for q in stmts if q.upper().startswith("INSERT") and "funnel_responders" in q.lower()]
    state_ins = [q for q in stmts if q.upper().startswith("INSERT") and "funnel_state" in q.lower()]
    msg_sels = [q for q in stmts if q.upper().startswith("SELECT") and "FROM messages" in q]
    copy_sels = [q for q in stmts if q.upper().startswith("SELECT") and "mass_broadcast_cache" in q.lower()]
    ctrl_sels = [q for q in stmts if q.upper().startswith("SELECT") and "fan_reply_controls" in q.lower()]
    assert len(resp_ins) <= 1, f"expected <=1 batched funnel_responders INSERT, got {len(resp_ins)}"
    assert len(state_ins) <= 1, f"expected <=1 batched funnel_state INSERT, got {len(state_ins)}"
    assert len(copy_sels) <= 1, f"expected CopyRules loaded <=1 per tick, got {len(copy_sels)}"
    assert len(msg_sels) <= 35, f"expected <=35 messages SELECTs for 8 fans, got {len(msg_sels)}"
    assert len(ctrl_sels) <= 9, f"expected <=9 fan_reply_controls SELECTs (1 batch + 1 pre-mark/sent), got {len(ctrl_sels)}"

    read_cache.invalidate_all()
    with _capture_sql() as cache_stmts:
        s1 = await reply_mass_funnel._load_funnel_steps(fn_id, aid)
        s2 = await reply_mass_funnel._load_funnel_steps(fn_id, aid)
        m1 = await reply_mass_funnel._load_account_media(fn_id, aid)
        m2 = await reply_mass_funnel._load_account_media(fn_id, aid)
    assert s1 == steps and s2 == steps and m1 == m2
    fn_sels = [q for q in cache_stmts if "mass_message_funnels" in q.lower()]
    am_sels = [q for q in cache_stmts if "funnel_account_media" in q.lower()]
    assert len(fn_sels) == 1, f"expected 1 cached mass_message_funnels SELECT, got {len(fn_sels)}"
    assert len(am_sels) == 1, f"expected 1 cached funnel_account_media SELECT, got {len(am_sels)}"

    new_steps = [{"step": 1, "messages": ["updated"]}]
    async with get_session() as s:
        await s.execute(
            update(MassMessageFunnel).where(MassMessageFunnel.id == fn_id)
            .values(steps_json=json.dumps(new_steps))
        )
    assert await reply_mass_funnel._load_funnel_steps(fn_id, aid) == new_steps


async def case_send_followup_batches_writes_and_skips_unchanged_rows():
    aid = "acc_ffn_fu"
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        for i in range(15):
            fid = 5000 + i
            s.add(Fan(
                account_id=aid, fan_id=fid, of_username=f"f{fid}", of_display_name=f"F{fid}",
                lifetime_spend_cents=500, total_likes=2,
            ))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=6000 + i, direction="out",
                body="hi there", created_at=now - timedelta(hours=5),
            ))

    async def _has_key(*_a, **_k):
        return True

    with patch.object(llm_client, "llm_key_available", _has_key):
        with _capture_sql() as stmts1:
            r1 = await send_followup.run(aid, {"with_image": False}, run_id=1)
        assert r1["eligible"] == 15 and r1["followups_sent"] == 0, r1
        fu_w1 = [q for q in stmts1 if q.upper().startswith("INSERT") and "followup_state" in q.lower()]
        excl_sels = [q for q in stmts1 if q.upper().startswith("SELECT") and ("blacklist" in q.lower() or "skip_list" in q.lower())]
        assert len(fu_w1) <= 1, f"expected <=1 batched followup_state upsert on tick 1, got {len(fu_w1)}"
        assert len(excl_sels) <= 1, f"expected <=1 combined blacklist/skip_list query, got {len(excl_sels)}"

        with _capture_sql() as stmts2:
            r2 = await send_followup.run(aid, {"with_image": False}, run_id=2)
        assert r2["eligible"] == 15 and r2["followups_sent"] == 0, r2
        fu_w2 = [q for q in stmts2 if q.upper().startswith("INSERT") and "followup_state" in q.lower()]
        assert len(fu_w2) == 0, f"expected 0 no-op followup_state writes on unchanged tick 2, got {len(fu_w2)}"

        async with get_session() as s:
            s.add(Blacklist(fan_id=5000, reason="opt_out"))
        r3 = await send_followup.run(aid, {"with_image": False}, run_id=3)
        assert r3["eligible"] == 14, r3


async def case_nudge_online_batches_last_seen_gate_and_enqueue():
    aid = "acc_ffn_nudge"
    await _seed_account(aid)
    now = datetime.utcnow()
    cfg = {
        "enabled": True, "quiet_hours": [0, 0], "require_welcomed": True,
        "welcome_grace_hours": 1, "active_convo_hours": 6, "max_per_tick": 25,
    }
    online = []
    async with get_session() as s:
        await s.execute(
            update(AccountAiConfig).where(AccountAiConfig.account_id == aid)
            .values(nudge_config_json=json.dumps(cfg))
        )
        s.add(AutomationRule(
            account_id=aid, name="welcome", kind="send_welcome", is_enabled=True,
            trigger_json="{}", steps_json="{}",
        ))
        s.add(NudgeState(account_id=aid, fan_id=7999, last_seen_online_at=now - timedelta(hours=2)))
        for i in range(15):
            fid = 7000 + i
            online.append({"id": fid, "username": f"n{fid}", "name": f"N{fid}"})
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"n{fid}", of_display_name=f"N{fid}"))
            s.add(WelcomeSent(account_id=aid, fan_id=fid, sent_at=now - timedelta(hours=5)))
            if i < 2:
                s.add(Blacklist(fan_id=fid, reason="blk"))
            elif i < 5:
                s.add(Message(
                    account_id=aid, fan_id=fid, message_id=8000 + i, direction="out",
                    body="recent", created_at=now - timedelta(hours=1),
                ))

    fake = _FakeOF(online=online)
    with patch.object(ax, "_make_client", lambda _aid: fake):
        with _capture_sql() as stmts:
            res = await nudge_online.run(aid, {}, run_id=1)
    assert res["enqueued"] == 10 and res["skipped"] == 5, res
    assert res["skip_reasons"] == {"blacklist": 2, "recent_outbound": 3}, res["skip_reasons"]

    nudge_writes = [q for q in stmts if q.upper().startswith("INSERT") and "nudge_state" in q.lower()]
    msg_sels = [q for q in stmts if q.upper().startswith("SELECT") and "FROM messages" in q]
    fan_sels = [q for q in stmts if q.upper().startswith("SELECT") and "FROM fans" in q]
    assert len(nudge_writes) <= 2, f"expected <=2 batched nudge_state upserts, got {len(nudge_writes)}"
    assert len(msg_sels) <= 1, f"expected <=1 bulk messages SELECT, got {len(msg_sels)}"
    assert len(fan_sels) <= 1, f"expected <=1 bulk fans SELECT, got {len(fan_sels)}"

    async with get_session() as s:
        jobs = (await s.execute(
            select(ScheduledJob).where(ScheduledJob.account_id == aid, ScheduledJob.kind == "nudge_online_fire")
        )).scalars().all()
        states = (await s.execute(
            select(NudgeState).where(NudgeState.account_id == aid, NudgeState.pending_job_id.is_not(None))
        )).scalars().all()
    assert len(jobs) == 10 and len(states) == 10, (len(jobs), len(states))


async def case_send_welcome_scopes_welcomed_query_to_candidates():
    aid = "acc_ffn_welc"
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        for i in range(40):
            s.add(WelcomeSent(account_id=aid, fan_id=9000 + i, sent_at=now - timedelta(days=2)))

    fake_empty = _FakeOF(notifs=[])
    with patch.object(ax, "_make_client", lambda _aid: fake_empty):
        with _capture_sql() as stmts_empty:
            r_empty = await send_welcome.run(aid, {"with_image": False, "human_pace": False, "follow_back": False}, run_id=1)
    assert r_empty["subscribers_seen"] == 0 and r_empty["welcomes_sent"] == 0, r_empty
    welc_empty = [q for q in stmts_empty if "welcome_sent" in q.lower()]
    assert len(welc_empty) == 0, f"expected 0 welcome_sent queries on 0 subs, got {len(welc_empty)}"

    notifs = [
        {"type": "subscribed", "user": {"id": 9001, "username": "old", "name": "Old"}, "createdAt": now.isoformat() + "Z"},
        {"type": "subscribed", "user": {"id": 9999, "username": "new", "name": "New"}, "createdAt": now.isoformat() + "Z"},
    ]
    fake_two = _FakeOF(notifs=notifs)
    with patch.object(ax, "_make_client", lambda _aid: fake_two):
        with _capture_sql() as stmts_two:
            r_two = await send_welcome.run(
                aid, {"with_image": False, "human_pace": False, "follow_back": False, "message": ["welcome!"]}, run_id=2,
            )
    assert r_two["subscribers_seen"] == 2 and r_two["new_subscribers"] == 1 and r_two["welcomes_sent"] == 1, r_two
    welc_sels = [q for q in stmts_two if q.upper().startswith("SELECT") and "welcome_sent" in q.lower()]
    assert len(welc_sels) == 1 and " IN " in welc_sels[0].upper(), welc_sels


async def case_discover_commits_responders_before_audience_and_batches_stay_under_999_vars():
    from db.models import FunnelResponder
    from automations.send_followup_decide import Entry

    aid = "acc_ffn_safety"
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        fn = MassMessageFunnel(
            name="disc_fn", opening_message="hey!",
            steps_json=json.dumps([{"step": 1, "messages": ["ok"]}]),
        )
        s.add(fn)
        await s.flush()
        fn_id = int(fn.id)
        mr = MassRun(account_id=aid, funnel_id=fn_id, status="ok", started_at=now - timedelta(hours=1))
        s.add(mr)
        await s.flush()
        mr_id = int(mr.id)
        s.add(Fan(account_id=aid, fan_id=12001, of_username="u12001", of_display_name="U"))
        s.add(Message(account_id=aid, fan_id=12001, message_id=120010, direction="out",
                      mass_run_id=mr_id, body="hey!", created_at=now - timedelta(minutes=40)))
        s.add(Message(account_id=aid, fan_id=12001, message_id=120011, direction="in",
                      body="yo", created_at=now - timedelta(minutes=10)))

    seen_in_db: list[int] = []
    orig_allows = reply_mass_funnel._audience_allows

    async def _probe_allows(t, fid):
        async with get_session() as s:
            rows = (await s.execute(
                select(FunnelResponder.fan_id).where(
                    FunnelResponder.account_id == aid, FunnelResponder.funnel_id == fn_id)
            )).scalars().all()
            seen_in_db.extend(int(r) for r in rows)
        return await orig_allows(t, fid)

    with patch.object(reply_mass_funnel, "_audience_allows", _probe_allows), \
         patch.object(ax, "_make_client", lambda _a: _FakeOF()):
        await reply_mass_funnel.run(aid, {"max_chats": 0}, run_id=1)
    assert 12001 in seen_in_db, f"responder must be committed before audience check, got {seen_in_db}"

    max_params = 0

    def _count_params(_conn, _cursor, statement, params, _ctx, _many):
        nonlocal max_params
        if statement.lstrip().upper().startswith(("INSERT", "SELECT")):
            n = len(params) if isinstance(params, (list, tuple, dict)) else 0
            if n > max_params:
                max_params = n

    event.listen(async_engine.sync_engine, "before_cursor_execute", _count_params)
    try:
        entries = {20000 + i: Entry(phase="tracking", silence_started_at=now) for i in range(120)}
        await send_followup._save_entries_batch(aid, entries, now)
        await nudge_online._upsert_last_seen(aid, [30000 + i for i in range(220)], now)
        await nudge_online._load_gate_snapshot(aid, [30000 + i for i in range(1050)], {}, now)
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", _count_params)
    assert max_params <= 999, f"SQLite bind vars exceeded 999: {max_params}"

    marked_at = now - timedelta(minutes=1)
    async with get_session() as s:
        s.add(FollowupState(
            account_id=aid, fan_id=29999, phase="tracking", cycle=1,
            messages_sent="{}", sending_at=marked_at, sending_ctx='{"step": 1}',
        ))
    await send_followup._save_entries_batch(aid, {29999: Entry(phase="reply_cooldown")}, now)
    async with get_session() as s:
        row = await s.get(FollowupState, (aid, 29999))
    assert row is not None and row.sending_at == marked_at and row.phase == "tracking", (
        row.phase, row.sending_at)


async def case_closed_discovery_enrolls_pre_cutoff_replier_after_later_message():
    now = datetime.utcnow()
    aid = "nsq_ffn_cutoff"
    await _seed_account(aid)
    async with get_session() as s:
        fn = MassMessageFunnel(name="cutoff", opening_message="hey",
                               steps_json=json.dumps([{"step": 1, "messages": ["step0"]}]))
        s.add(fn)
        await s.flush()
        mr = MassRun(
            account_id=aid, funnel_id=int(fn.id), status="ok",
            started_at=now - timedelta(hours=3),
            discovery_closed_at=now - timedelta(hours=1),
        )
        s.add(mr)
        await s.flush()
        s.add(Fan(account_id=aid, fan_id=14001, of_username="u14001", of_display_name="PreAndPost"))
        s.add(Message(account_id=aid, fan_id=14001, message_id=140010, direction="out",
                      body="hey", mass_run_id=int(mr.id), created_at=now - timedelta(hours=3)))
        s.add(Message(account_id=aid, fan_id=14001, message_id=140011, direction="in",
                      body="before cutoff", created_at=now - timedelta(hours=2)))
        s.add(Message(account_id=aid, fan_id=14001, message_id=140012, direction="in",
                      body="after cutoff", created_at=now - timedelta(minutes=10)))
        mr_id = int(mr.id)

    with patch.object(ax, "_make_client", lambda _a: _FakeOF()):
        await reply_mass_funnel.run(aid, {"max_chats": 0}, run_id=1)
    async with get_session() as s:
        st = await s.get(FunnelState, (mr_id, 14001))
    assert st is not None, "fan who replied before discovery_closed_at must still enroll after a later reply"


_harness.run(
    case_adopt_list_recipients_batches_updates_without_n_plus_1,
    case_reply_mass_funnel_batches_discover_facts_and_caches_steps,
    case_send_followup_batches_writes_and_skips_unchanged_rows,
    case_nudge_online_batches_last_seen_gate_and_enqueue,
    case_send_welcome_scopes_welcomed_query_to_candidates,
    case_discover_commits_responders_before_audience_and_batches_stay_under_999_vars,
    case_closed_discovery_enrolls_pre_cutoff_replier_after_later_message,
)
