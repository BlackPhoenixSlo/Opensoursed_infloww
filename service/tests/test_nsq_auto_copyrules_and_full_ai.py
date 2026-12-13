#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import read_cache  # noqa: E402
import vault_folder_prices  # noqa: E402
import vault_settings  # noqa: E402
from automations import _human_outbound, full_ai_live, full_ai_sell  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    AccountAiConfig,
    AutomationRule,
    Fan,
    MassRun,
    Message,
    VaultItem,
)

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _matching(stmts: list[str], prefix: str, substr: str = "") -> list[str]:
    p = prefix.upper()
    sub = substr.lower()
    return [
        q for q in stmts
        if q.lstrip().upper().startswith(p) and (not sub or sub in q.lower())
    ]


async def case_copyrules_caches_broadcasts_masses_queues_and_invalidates():
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        for i in range(6):
            s.add(Message(
                account_id=AID, fan_id=81000 + i, message_id=810000 + i,
                direction="out", body="hey baby check this out",
                raw_json=json.dumps({"queueId": 9901}), created_at=now - timedelta(minutes=10),
            ))
        s.add(MassRun(account_id=AID, body="flash sale tonight", sent_at=now - timedelta(minutes=5), queue_id=9902))

    read_cache.invalidate_all()
    _sql.clear()
    for _ in range(5):
        rules = await _human_outbound.CopyRules.load(AID)
        bodies = await rules.broadcast_bodies()
        assert "hey baby check this out" in bodies
        assert await rules.matches_a_mass("flash sale tonight", now - timedelta(minutes=4))
        assert await rules.shared_queue(9901, now - timedelta(minutes=10))
        assert await rules.shared_queue(9902, now - timedelta(minutes=5))
    stmts = list(_sql)

    msg_sels = _matching(stmts, "SELECT", "messages")
    mr_sels = _matching(stmts, "SELECT", "mass_runs")
    assert len(msg_sels) <= 2, f"expected <=2 message SELECTs across 5 CopyRules loads, got {len(msg_sels)}"
    assert len(mr_sels) <= 2, f"expected <=2 mass_runs SELECTs across 5 CopyRules loads, got {len(mr_sels)}"

    async with get_session() as s:
        s.add(MassRun(account_id=AID, body="brand new mass", sent_at=now, queue_id=9903))
    rules2 = await _human_outbound.CopyRules.load(AID)
    assert await rules2.matches_a_mass("brand new mass", now)
    assert await rules2.shared_queue(9903, now)


async def case_full_ai_sell_load_rows_warm_zero_sql_and_invalidates():
    aid = f"{AID}_vault_cache"
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Vault Cache Test"))
        s.add(VaultItem(
            account_id=aid, media_id=5001, kind="photo",
            of_folder_ids='["10"]', created_at=now,
            ai_fields_json=json.dumps({"jev_v2": {"lane": "$10", "subject": "tits"}}),
        ))
    await vault_folder_prices.put(aid, "of:10", 2500)
    await vault_settings.put(aid, folder_price_final=True)

    read_cache.invalidate_all()
    first = await full_ai_sell.load_rows(aid)
    assert not isinstance(first, full_ai_sell.Refusal), first
    assert first[0][0]["folder_cents"] == 2500

    _sql.clear()
    for _ in range(4):
        got = await full_ai_sell.load_rows(aid)
        assert not isinstance(got, full_ai_sell.Refusal), got
        assert got[0][0]["folder_cents"] == 2500
    warm_stmts = _matching(list(_sql), "SELECT")
    assert len(warm_stmts) == 0, f"expected 0 SELECTs on warm load_rows, got {len(warm_stmts)}"

    await vault_folder_prices.put(aid, "of:10", 4000)
    after = await full_ai_sell.load_rows(aid)
    assert not isinstance(after, full_ai_sell.Refusal), after
    assert after[0][0]["folder_cents"] == 4000

    import sqlite3
    import permission_cache
    import vault_dupes
    await vault_dupes.find_duplicates(aid, rehash=False)
    db_path = engine.url.database
    assert db_path
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "UPDATE vault_folder_prices SET price_cents = 9900 WHERE account_id = ? AND folder_ref = 'of:10'",
            (aid,),
        )
        ext.execute(
            "UPDATE vault_account_settings SET folder_price_final = 0 WHERE account_id = ?",
            (aid,),
        )
        ext.execute(
            "UPDATE vault_items SET of_folder_ids = '[\"20\"]', content_hash = ? WHERE account_id = ? AND media_id = 5001",
            (vault_dupes.pack_hash("a" * 32, 0, 0), aid),
        )
        ext.commit()
    real_mono = read_cache.time.monotonic
    try:
        offset = permission_cache.TTL_S + 0.5
        read_cache.time.monotonic = lambda: real_mono() + offset
        assert (await vault_folder_prices.load(aid)).get("of:10") == 9900
        assert (await vault_settings.load(aid))["folder_price_final"] is False
        of_raw, _ = await full_ai_sell._load_folder_refs(aid)
        assert of_raw.get(5001) == '["20"]'
        dupes = await vault_dupes.find_duplicates(aid, rehash=False)
        assert dupes["scanned"] == 1 and dupes["unhashed"] == 0, dupes
    finally:
        read_cache.time.monotonic = real_mono


async def case_full_ai_live_load_drops_unused_offer_and_tx_reads():
    now = datetime.utcnow().replace(microsecond=0)
    fan = 82001
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=fan, of_username="f82001"))
        s.add(Message(account_id=AID, fan_id=fan, message_id=820001, direction="out", body="hey",
                      created_at=now - timedelta(minutes=20)))
        s.add(Message(account_id=AID, fan_id=fan, message_id=820002, direction="in", body="yo",
                      created_at=now - timedelta(minutes=10)))
        cfg = await s.get(AccountAiConfig, AID)
        if cfg is None:
            s.add(AccountAiConfig(account_id=AID, daily_cost_cap_cents=5000))

    _sql.clear()
    facts = await full_ai_live.load(AID, fan, client=None)
    stmts = list(_sql)
    assert facts is not None and not isinstance(facts, (full_ai_live._Settle, full_ai_live._Flagged)), facts

    offer_sels = [q for q in _matching(stmts, "SELECT", "messages") if "price_cents >" in q.lower()]
    assert len(offer_sels) == 1, f"expected only owned/paid SELECT (no discarded _reads offer query), got {len(offer_sels)}"
    tx_sels = _matching(stmts, "SELECT", "transactions")
    assert len(tx_sels) == 1, f"expected only load_sold transactions SELECT (no discarded _reads tx query), got {len(tx_sels)}"


async def case_full_ai_live_sweep_bounds_window_and_skips_redundant_enqueue_reads():
    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_sweep"
    due_fans = [83001, 83002, 83003, 83004, 83005]
    answered_fan = 83006
    stale_fan = 83007
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Sweep Test"))
        s.add(AccountAiConfig(account_id=aid, daily_cost_cap_cents=5000))
        s.add(AutomationRule(
            account_id=aid, name="full ai sweep", kind="full_ai_chat", is_enabled=True,
            trigger_json=json.dumps({"mode": "live", "every_seconds": 300}),
            steps_json="[]",
        ))
        for i, fid in enumerate(due_fans):
            s.add(Fan(account_id=aid, fan_id=fid, of_username=f"s{fid}"))
            s.add(Message(account_id=aid, fan_id=fid, message_id=830100 + i, direction="in",
                          body="hey there", created_at=now - timedelta(hours=2)))
        s.add(Fan(account_id=aid, fan_id=answered_fan, of_username="answered"))
        s.add(Message(account_id=aid, fan_id=answered_fan, message_id=830201, direction="in",
                      body="hi", created_at=now - timedelta(hours=2)))
        s.add(Message(account_id=aid, fan_id=answered_fan, message_id=830202, direction="out",
                      body="hey back", created_at=now - timedelta(hours=1)))
        s.add(Fan(account_id=aid, fan_id=stale_fan, of_username="stale"))
        s.add(Message(account_id=aid, fan_id=stale_fan, message_id=830301, direction="in",
                      body="old", created_at=now - timedelta(hours=30)))

    _sql.clear()
    out = await full_ai_live.sweep(aid)
    stmts = list(_sql)
    assert out["swept"] == len(due_fans) and out["queued"] == len(due_fans), out

    job_sels = _matching(stmts, "SELECT", "scheduled_jobs")
    assert len(job_sels) <= 2, f"expected no per-fan imminent-job re-read in sweep enqueue, got {len(job_sels)}"
    pk_msg_sels = [
        q for q in _matching(stmts, "SELECT", "messages")
        if "messages.message_id =" in q.lower() and "row_number" not in q.lower()
    ]
    assert len(pk_msg_sels) == 0, f"expected 0 per-fan Message PK re-reads inside sweep enqueue, got {len(pk_msg_sels)}"
    rn_sels = [q for q in _matching(stmts, "SELECT", "messages") if "row_number" in q.lower()]
    assert len(rn_sels) == 1
    assert "messages.created_at >=" in rn_sels[0].lower() and "messages.fan_id in" not in rn_sels[0].lower(), rn_sels[0]


async def case_sensitive_words_cache_expires_at_send_gate_ttl():
    import sqlite3
    import permission_cache
    from automations import _wordfilter
    from db.models import SensitiveWord
    async with get_session() as s:
        s.add(SensitiveWord(agency_user_id=IDS["agency_a_owner"], word="alpha", word_key="alpha"))
    read_cache.invalidate_all()
    assert await _wordfilter.load_sensitive_words(AID) == ["alpha"]
    with sqlite3.connect(engine.url.database) as ext:
        ext.execute(
            "INSERT INTO sensitive_words (agency_user_id, word, word_key, created_at) VALUES (?, 'bravo', 'bravo', ?)",
            (IDS["agency_a_owner"], datetime.utcnow().isoformat(sep=" ")),
        )
        ext.commit()
    real_mono = read_cache.time.monotonic
    try:
        read_cache.time.monotonic = lambda: real_mono() + permission_cache.SEND_GATE_TTL_S - 5
        assert await _wordfilter.load_sensitive_words(AID) == ["alpha"]
        read_cache.time.monotonic = lambda: real_mono() + permission_cache.SEND_GATE_TTL_S + 0.5
        assert sorted(await _wordfilter.load_sensitive_words(AID)) == ["alpha", "bravo"]
    finally:
        read_cache.time.monotonic = real_mono


async def case_copyrules_bodies_survive_other_account_message_write():
    other = IDS["creator_b"]
    now = datetime.utcnow().replace(microsecond=0)
    read_cache.invalidate_all()
    await (await _human_outbound.CopyRules.load(AID)).broadcast_bodies()
    async with get_session() as s:
        s.add(Message(account_id=other, fan_id=84001, message_id=840001, direction="out",
                      body="other account", created_at=now))
    _sql.clear()
    await (await _human_outbound.CopyRules.load(AID)).broadcast_bodies()
    assert not _matching(list(_sql), "SELECT", "messages"), list(_sql)


async def case_copyrules_cached_masses_keep_read_time():
    import sqlite3
    read_cache.invalidate_all()
    first = await _human_outbound.CopyRules.load(AID)
    assert not await first.matches_a_mass("late mass copy", datetime.utcnow() - timedelta(minutes=1))
    late = datetime.utcnow() + timedelta(seconds=2)
    with sqlite3.connect(engine.url.database) as ext:
        ext.execute(
            "INSERT INTO mass_runs (account_id, audience_filter, recipient_count, started_at, status, body, sent_at)"
            " VALUES (?, '{}', 0, ?, 'done', 'late mass copy', ?)",
            (AID, late.isoformat(sep=" "), late.isoformat(sep=" ")),
        )
        ext.commit()
    second = await _human_outbound.CopyRules.load(AID)
    assert await second.matches_a_mass("late mass copy", late)


_harness.run()
