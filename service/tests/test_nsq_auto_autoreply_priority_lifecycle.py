from __future__ import annotations

import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import event, select

_SERVICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_SERVICE))
sys.path.insert(0, str(_SERVICE / "tests"))

_TMP = tempfile.TemporaryDirectory(prefix="nsq-auto-apl-")
os.environ["CHATTERLY_DB_PATH"] = str(Path(_TMP.name) / "test.db")
os.environ["CHATTERLY_TEST_MODE"] = "1"
os.environ["OF_AUTOMATION_ENABLE"] = "1"

import _harness  # noqa: E402
import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
import read_cache  # noqa: E402
import send_ops  # noqa: E402
from audiences import MASSDMEXCLUDE_LIST  # noqa: E402
from automations import autoreply, lifecycle_messages, priority_mass, purchase_followup  # noqa: E402
from automations._common import MANUAL_RESTRICT_REASON, load_hard_skip_ids  # noqa: E402
from db.engine import engine as async_engine, get_session, init_db  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, AutomationRule, AutoreplyState, Blacklist, Fan,
    List as ListModel, ListMember, Message, NudgeState, ScheduledJob,
    SubscriberSnapshot, VaultSend,
)

_DB_INIT = False


async def _seed_account(aid: str) -> None:
    global _DB_INIT
    if not _DB_INIT:
        await init_db()
        _DB_INIT = True
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        s.add(AccountAiConfig(account_id=aid))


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


async def case_autoreply_batches_state_and_reads_unreachable_live():
    aid = "acc_apl_ar"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    in_ts = now - timedelta(minutes=45)
    ar_cfg = {
        "enabled": True, "folders_enabled": False, "new_fans_enabled": True,
        "new_fan_hours": 72, "new_fan_max_spend_cents": 5000,
        "silence_min_minutes": 10, "silence_max_minutes": 120,
        "max_nudges": 1, "min_gap_minutes": 5, "info_not_required": True,
    }
    async with get_session() as s:
        cfg_row = await s.get(AccountAiConfig, aid)
        cfg_row.autoreply_config_json = json.dumps(ar_cfg)
        for i in range(12):
            fid = 1000 + i
            s.add(Fan(
                account_id=aid, fan_id=fid, of_username=f"a{fid}", of_display_name=f"A{fid}",
                subscribed_at=now - timedelta(hours=10), lifetime_spend_cents=0,
            ))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=2000 + i, direction="in",
                body="hey babe", created_at=in_ts,
            ))
            s.add(AutoreplyState(
                account_id=aid, fan_id=fid, spell_inbound_at=in_ts,
                nudges_sent=1, last_nudge_at=now - timedelta(minutes=2),
            ))

    async def _has_key(*_a, **_k):
        return True

    with patch.object(llm_client, "llm_key_available", _has_key):
        with _capture_sql() as stmts:
            res = await autoreply.run(aid, {}, run_id=1)
    assert res["candidates"] == 12 and res["skipped_cap"] == 12 and res["sent"] == 0, res

    st_sels = [q for q in stmts if q.upper().startswith("SELECT") and "autoreply_state" in q.lower()]
    cand_sels = [q for q in stmts if q.upper().startswith("SELECT") and "FROM messages" in q and "ORDER BY messages.fan_id" in q]
    assert len(st_sels) <= 1, f"expected <=1 bulk autoreply_state SELECT, got {len(st_sels)}"
    assert cand_sels and "direction IN" in cand_sels[0], f"expected direction IN index filter: {cand_sels}"

    import sqlite3
    assert await autoreply._load_unreachable_ids(aid) == set()
    db_path = async_engine.url.database
    assert db_path
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO skip_list (account_id, fan_id, reason, added_at) VALUES (?, 9901, 'unreachable', '2026-12-13 00:00:00')",
            (aid,),
        )
        ext.commit()
    assert await autoreply._load_unreachable_ids(aid) == {9901}


async def case_priority_mass_single_fan_exclusions_avoid_account_wide_scans():
    aid = "acc_apl_pm"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    target = 3001
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=target, of_username="t", of_display_name="T"))
        for i in range(15):
            fid = 3100 + i
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"o{fid}", of_display_name=f"O{fid}"))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=4000 + i, direction="out",
                is_paid=True, media_ids="[777]", created_at=now - timedelta(hours=1),
            ))
            s.add(VaultSend(account_id=aid, fan_id=fid, media_id=777, was_purchased=True))

    read_cache.invalidate_all()
    with _capture_sql() as stmts:
        res1 = await priority_mass.exclusions(aid, [target], priced=True, media=[777])
    assert res1 == {}, res1
    acct_group_scans = [
        q for q in stmts
        if q.upper().startswith("SELECT") and "FROM messages" in q and "GROUP BY messages.fan_id" in q
    ]
    unscoped_paid = [
        q for q in stmts
        if q.upper().startswith("SELECT") and "is_paid" in q.lower()
        and "fan_id =" not in q.lower() and "fan_id in" not in q.lower()
    ]
    assert len(acct_group_scans) == 0, f"expected 0 account-wide contact_guard GROUP BY scans, got {len(acct_group_scans)}"
    assert len(unscoped_paid) == 0, f"expected 0 unscoped paid-message scans, got {len(unscoped_paid)}"

    import sqlite3
    db_path = async_engine.url.database
    assert db_path
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO vault_sends (account_id, fan_id, media_id, price_cents, was_purchased, sent_at) VALUES (?, ?, 777, 1500, 1, ?)",
            (aid, target, now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        ext.commit()
    assert await priority_mass.exclusions(aid, [target], priced=True, media=[777]) == {target: "owns_media"}

    async with get_session() as s:
        s.add(Message(
            account_id=aid, fan_id=target, message_id=4999, direction="out",
            body="recent", created_at=now - timedelta(minutes=10),
        ))
    assert await priority_mass.exclusions(aid, [target], priced=True, media=[777]) == {target: "recently_contacted"}

    async with get_session() as s:
        s.add(Blacklist(fan_id=target, reason="blk"))
    assert await priority_mass.exclusions(aid, [target], priced=True, media=[777]) == {target: "blacklisted"}


async def case_lifecycle_roster_batches_upserts_and_empty_sweep_skips_lookups():
    aid = "acc_apl_lc"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    steps = {
        "enabled": True,
        "enabled_at": (now - timedelta(days=2)).isoformat(),
        "messages": [{"variants": ["happy bday!"]}],
    }
    async with get_session() as s:
        s.add(AutomationRule(
            account_id=aid, name="bday", kind=lifecycle_messages.BIRTHDAY,
            is_enabled=True, trigger_json="{}", steps_json=json.dumps(steps),
        ))

    subs = [
        {
            "id": 6000 + i,
            "subscribedOnData": {
                "subscribeAt": (now - timedelta(days=10)).isoformat() + "Z",
                "expiredAt": (now + timedelta(days=20)).isoformat() + "Z",
                "status": "active",
            },
        }
        for i in range(30)
    ]

    class _FakeClient:
        def subscribers(self, type="active", limit=50, offset=0):
            return {"list": subs if offset == 0 else [], "hasMore": False}

    with _capture_sql() as roster_stmts:
        res_r = await lifecycle_messages.refresh_roster(aid, _FakeClient(), now=now, force=True)
    assert res_r["roster"] == "crawled" and res_r["listed"] == 30, res_r
    snap_ins = [q for q in roster_stmts if q.upper().startswith("INSERT") and "subscriber_snapshot" in q.lower()]
    assert len(snap_ins) <= 1, f"expected <=1 bulk subscriber_snapshot upsert, got {len(snap_ins)}"
    async with get_session() as s:
        count = len((await s.execute(
            select(SubscriberSnapshot.fan_id).where(SubscriberSnapshot.account_id == aid)
        )).all())
    assert count == 30, count

    with _capture_sql() as sweep_stmts:
        res_s = await lifecycle_messages.sweep(lifecycle_messages.BIRTHDAY, aid, {})
    assert res_s["status"] == "ok" and res_s["candidates"] == 0, res_s
    wasted = [q for q in sweep_stmts if q.upper().startswith("SELECT") and ("blacklist" in q.lower() or "skip_list" in q.lower())]
    assert len(wasted) == 0, f"expected 0 blacklist/skip_list queries on empty events, got {len(wasted)}"


async def case_purchase_followup_empty_tick_and_batched_claim():
    aid = "acc_apl_pf"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    steps = {
        "enabled": True,
        "enabled_at": (now - timedelta(days=1)).isoformat(),
        "text": "thanks babe!",
    }
    async with get_session() as s:
        s.add(AutomationRule(
            account_id=aid, name="pf", kind=purchase_followup.KIND,
            is_enabled=True, trigger_json="{}", steps_json=json.dumps(steps),
        ))

    with _capture_sql() as pf_stmts:
        res = await purchase_followup.run(aid, {}, run_id=1)
    assert res["status"] == "ok" and res["candidates"] == 0, res
    wasted = [q for q in pf_stmts if q.upper().startswith("SELECT") and ("blacklist" in q.lower() or "FROM fans" in q)]
    assert len(wasted) == 0, f"expected 0 blacklist/fans queries on 0 purchases, got {len(wasted)}"

    with _capture_sql() as claim_stmts:
        won = await purchase_followup._claim(aid, 8001, [901, 902, 903, 904, 905])
    assert sorted(won) == [901, 902, 903, 904, 905], won
    claim_ins = [q for q in claim_stmts if q.upper().startswith("INSERT") and "purchase_followup_claims" in q.lower()]
    assert len(claim_ins) <= 1, f"expected <=1 batched purchase_followup_claims INSERT, got {len(claim_ins)}"

    many = list(range(10001, 10211))
    won_many = await purchase_followup._claim(aid, 8002, many)
    assert sorted(won_many) == many, len(won_many)


async def case_autoreply_skips_fan_who_unsends_during_earlier_llm_wait():
    aid = "acc_apl_ar_unsend"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    in_ts1 = now - timedelta(minutes=45)
    in_ts2 = now - timedelta(minutes=40)
    ar_cfg = {
        "enabled": True, "folders_enabled": False, "new_fans_enabled": True,
        "new_fan_hours": 72, "new_fan_max_spend_cents": 5000,
        "silence_min_minutes": 10, "silence_max_minutes": 120,
        "max_nudges": 1, "min_gap_minutes": 5, "info_not_required": True,
    }
    fid1, fid2 = 7101, 7102
    async with get_session() as s:
        cfg_row = await s.get(AccountAiConfig, aid)
        cfg_row.autoreply_config_json = json.dumps(ar_cfg)
        for fid, mid, ts in ((fid1, 7201, in_ts1), (fid2, 7202, in_ts2)):
            s.add(Fan(
                account_id=aid, fan_id=fid, of_username=f"u{fid}", of_display_name=f"U{fid}",
                subscribed_at=now - timedelta(hours=10), lifetime_spend_cents=0,
            ))
            s.add(Message(
                account_id=aid, fan_id=fid, message_id=mid, direction="in",
                body="hey babe", created_at=ts,
            ))

    sent_to: list[int] = []

    class _FakeOF:
        def send_message(self, fan_id, text):
            sent_to.append(int(fan_id))
            return {"id": 9000 + len(sent_to), "text": text}

    class _Res:
        content = "hey sweetie"

    async def _has_key(*_a, **_k):
        return True

    async def _fake_chat(**kw):
        if kw.get("fan_id") == fid1:
            async with get_session() as s:
                m = await s.get(Message, (aid, fid2, 7202))
                m.is_unsent = True
        return _Res()

    async def _no_hold(*_a, **_k):
        return None

    async def _no_turn(*_a, **_k):
        return None

    async def _no_held(*_a, **_k):
        return set()

    def _auto_sync(_aid, _purpose, fan_id, _anchor, fn, **_k):
        return fn()

    with (
        patch.object(llm_client, "llm_key_available", _has_key),
        patch.object(send_ops, "cells", lambda: True),
        patch.object(send_ops, "held_fans", _no_held),
        patch.object(send_ops, "automated_sync", _auto_sync),
        patch.object(autoreply, "freed_chat", _fake_chat),
        patch.object(autoreply, "hold_with_typing", _no_hold),
        patch.object(autoreply.dm_rate, "turn", _no_turn),
        patch.object(ax, "_make_client", lambda _aid: _FakeOF()),
    ):
        res = await autoreply.run(aid, {}, run_id=2)
    assert sent_to == [fid1], f"expected only fid1 sent after fid2 unsent, got {sent_to} ({res})"
    assert res["sent"] == 1 and res.get("no_anchor", 0) >= 1, res

    aid2 = "acc_apl_ar_unsend_hold"
    await _seed_account(aid2)
    fid3 = 7103
    async with get_session() as s:
        cfg_row = await s.get(AccountAiConfig, aid2)
        cfg_row.autoreply_config_json = json.dumps(ar_cfg)
        s.add(Fan(
            account_id=aid2, fan_id=fid3, of_username="u7103", of_display_name="U7103",
            subscribed_at=now - timedelta(hours=10), lifetime_spend_cents=0,
        ))
        s.add(Message(
            account_id=aid2, fan_id=fid3, message_id=7203, direction="in",
            body="hey babe", created_at=in_ts1,
        ))
    sent_hold: list[int] = []

    class _FakeOF2:
        def send_message(self, fan_id, text):
            sent_hold.append(int(fan_id))
            return {"id": 9100, "text": text}

    async def _unsend_during_hold(*_a, **_k):
        async with get_session() as s:
            m = await s.get(Message, (aid2, fid3, 7203))
            m.is_unsent = True

    async def _chat_ok(**_kw):
        return _Res()

    with (
        patch.object(llm_client, "llm_key_available", _has_key),
        patch.object(send_ops, "cells", lambda: False),
        patch.object(send_ops, "automated_sync", _auto_sync),
        patch.object(autoreply, "freed_chat", _chat_ok),
        patch.object(autoreply, "hold_with_typing", _unsend_during_hold),
        patch.object(autoreply.dm_rate, "turn", _no_turn),
        patch.object(ax, "_make_client", lambda _aid: _FakeOF2()),
    ):
        res2 = await autoreply.run(aid2, {}, run_id=3)
    assert sent_hold == [], f"expected 0 sends after unsend during typing hold, got {sent_hold} ({res2})"
    assert res2["sent"] == 0 and res2["skipped_raced"] >= 1, res2


async def case_priority_mass_single_fan_skip_list_is_zero_s_fresh_and_matches_bulk():
    import sqlite3
    aid = "acc_apl_pm_fresh"
    await _seed_account(aid)
    now = datetime.utcnow().replace(microsecond=0)
    fid, other = 5001, 5099
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fid, of_username="f1", of_display_name="F1"))
        s.add(Fan(account_id=aid, fan_id=other, of_username="f2", of_display_name="F2"))

    read_cache.invalidate_all()
    assert await load_hard_skip_ids(aid) == set()
    db_path = async_engine.url.database
    assert db_path
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO skip_list (account_id, fan_id, reason, added_at) VALUES (?, ?, ?, ?)",
            (aid, fid, MANUAL_RESTRICT_REASON, now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        ext.commit()
    assert await priority_mass.exclusions(aid, [fid], priced=False, media=[]) == {fid: "skip_list"}

    for idx, setup in enumerate((
        "owns_media",
        "queued_send",
        "recently_contacted_nudge",
        "recently_contacted_in",
        "recently_contacted_out",
        "do_not_mass",
        "blacklisted",
        "skip_list",
    )):
        acc = f"acc_apl_pm_par_{idx}"
        await _seed_account(acc)
        tf, of = 6100 + idx, 6200 + idx
        async with get_session() as s:
            s.add(Fan(account_id=acc, fan_id=tf, of_username="a", of_display_name="A"))
            s.add(Fan(account_id=acc, fan_id=of, of_username="b", of_display_name="B"))
            if setup == "owns_media":
                s.add(VaultSend(account_id=acc, fan_id=tf, media_id=555, was_purchased=True))
            elif setup == "queued_send":
                s.add(ScheduledJob(
                    account_id=acc, kind="scheduled_send", status="pending",
                    run_at=now + timedelta(minutes=5),
                    payload_json=json.dumps({"fan_id": tf}),
                ))
            elif setup == "recently_contacted_nudge":
                s.add(NudgeState(account_id=acc, fan_id=tf, last_nudged_at=now - timedelta(minutes=5)))
            elif setup == "recently_contacted_in":
                s.add(Message(
                    account_id=acc, fan_id=tf, message_id=8100 + idx, direction="in",
                    body="hi", created_at=now - timedelta(minutes=5),
                ))
            elif setup == "recently_contacted_out":
                s.add(Message(
                    account_id=acc, fan_id=tf, message_id=8200 + idx, direction="out",
                    body="hey", created_at=now - timedelta(minutes=5),
                ))
            elif setup == "do_not_mass":
                lst = ListModel(account_id=acc, kind="exclude", name=MASSDMEXCLUDE_LIST)
                s.add(lst)
                await s.flush()
                s.add(ListMember(list_id=lst.id, fan_id=tf))
            elif setup == "blacklisted":
                s.add(Blacklist(fan_id=tf, reason="blk"))
            elif setup == "skip_list":
                from db.models import SkipList
                s.add(SkipList(account_id=acc, fan_id=tf, reason=MANUAL_RESTRICT_REASON))
        read_cache.invalidate_all()
        single = await priority_mass.exclusions(acc, [tf], priced=True, media=[555])
        bulk = await priority_mass.exclusions(acc, [tf, of], priced=True, media=[555])
        assert single.get(tf) == bulk.get(tf), (setup, single, bulk)
        assert single.get(tf) is not None, (setup, single)


_harness.run(
    case_autoreply_batches_state_and_reads_unreachable_live,
    case_priority_mass_single_fan_exclusions_avoid_account_wide_scans,
    case_lifecycle_roster_batches_upserts_and_empty_sweep_skips_lookups,
    case_purchase_followup_empty_tick_and_batched_claim,
    case_autoreply_skips_fan_who_unsends_during_earlier_llm_wait,
    case_priority_mass_single_fan_skip_list_is_zero_s_fresh_and_matches_bulk,
)
