#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import inspect  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import permission_cache  # noqa: E402
import read_cache  # noqa: E402
from automations import (  # noqa: E402
    _skiplist,
    full_ai_owner_io,
    pic_rating,
    wcfi_offers,
    wcfi_rate,
    wcfi_signals,
    welcome_chatter_for_info as wc,
)
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Blacklist,
    Fan,
    FunnelState,
    MassRun,
    Message,
    SkipList,
    VaultFolder,
    VaultFolderItem,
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


async def case_his_words_catches_pre_anchor_backfill_and_body_edit_after_clean_probe():
    import sqlite3
    from types import SimpleNamespace

    now = datetime.utcnow().replace(microsecond=0)
    f1, f2, f3 = 95001, 95002, 95003
    async with get_session() as s:
        for idx, fid in enumerate((f1, f2, f3)):
            s.add(Fan(account_id=AID, fan_id=fid, of_username=f"f{fid}"))
            s.add(Message(account_id=AID, fan_id=fid, message_id=950001 + idx * 10, direction="in",
                          body="hey babe", created_at=now - timedelta(minutes=2)))

    db_path = engine.url.database
    assert db_path

    def _mk_turn(fid: int, mid: int, fan: Fan):
        cfg = SimpleNamespace(account_id=AID, rule_id=None, carry=SimpleNamespace(replans=3), dry_run=False)
        cand = SimpleNamespace(
            fan_id=fid,
            last_in_key=(now - timedelta(minutes=2), mid),
            last_operator_key=None,
            turn_ids=(mid,),
        )
        return wc._Turn(cfg=cfg, c=cand, client=None, profile=None, now=now, out=wc.TurnOutcome(), f=fan)

    async with get_session() as s:
        fan1 = await s.get(Fan, (AID, f1))
        fan2 = await s.get(Fan, (AID, f2))
        fan3 = await s.get(Fan, (AID, f3))

    t1 = _mk_turn(f1, 950001, fan1)
    assert await wcfi_rate.stop_if_minor(t1) is False
    assert await wc._turn_loss(t1) is None
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO messages (account_id, fan_id, message_id, direction, sender_name, body, media_ids, media_count, "
            "price_cents, is_paid, is_tip, is_unsent, is_promise, created_at, ingested_at) "
            "VALUES (?, ?, ?, 'in', 'f95001', 'im 16 btw', '[]', 0, 0, 0, 0, 0, 0, ?, ?)",
            (AID, f1, 949000, (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        ext.commit()
    assert await wc._turn_loss(t1) is None
    assert await wcfi_rate.stop_if_minor(t1) is True

    t2 = _mk_turn(f2, 950011, fan2)
    assert await wcfi_rate.stop_if_minor(t2) is False
    assert await wc._turn_loss(t2) is None
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "UPDATE messages SET body = 'actually im 17' WHERE account_id = ? AND fan_id = ? AND message_id = ?",
            (AID, f2, 950011),
        )
        ext.commit()
    assert await wc._turn_loss(t2) is None
    assert await wcfi_rate.stop_if_minor(t2) is True

    t3 = _mk_turn(f3, 950021, fan3)
    assert await wcfi_rate.stop_if_minor(t3) is False
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO messages (account_id, fan_id, message_id, direction, sender_name, body, media_ids, media_count, "
            "price_cents, is_paid, is_tip, is_unsent, is_promise, created_at, ingested_at) "
            "VALUES (?, ?, ?, 'in', 'f95003', 'im 16 btw', '[]', 0, 0, 0, 0, 0, 0, ?, ?)",
            (AID, f3, 950200, (now - timedelta(seconds=10)).strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        ext.commit()
    assert await wc._turn_loss(t3) is None
    assert await wcfi_rate.stop_if_minor(t3) is True


async def case_wcfi_rate_sweep_does_not_overwrite_concurrent_minor_flag():
    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_rate_minor_race"
    fid = 99101
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Rate Minor Race"))
        st = {pic_rating.STATE_KEY: {"close_at": (now - timedelta(hours=1)).isoformat()}}
        s.add(Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps(st)))

    enqueued: list[tuple] = []

    async def fake_stand_down(_aid, _ids, **_kw):
        async with get_session() as s:
            await pic_rating.flag_fan(s, aid, fid, now, reason=pic_rating.FLAGGED_MINOR)
        return {fid}, {"full_ai_claimed": 1}

    async def spy_enqueue(*args, **kwargs):
        enqueued.append((args, kwargs))

    with (
        patch.object(full_ai_owner_io, "stand_down", fake_stand_down),
        patch.object(wc.ax, "enqueue_job", spy_enqueue),
    ):
        n = await wcfi_rate.sweep(aid, now)

    assert n == 0, f"expected 0 closed when fan was flagged_minor during stand_down, got {n}"
    assert not enqueued, f"expected no gen_info enqueue for flagged_minor fan, got {enqueued}"
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
    assert pic_rating.flagged(fan) is True
    assert wcfi_rate.state_of(fan).get("done_reason") == pic_rating.FLAGGED_MINOR


async def case_wcfi_turn_rechecks_mid_funnel_under_lease_despite_warm_cache():
    import sqlite3
    from types import SimpleNamespace

    now = datetime.utcnow().replace(microsecond=0)
    fid = 97501
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=fid, of_username="f97501"))
        mr = MassRun(account_id=AID, status="ok", recipient_count=1)
        s.add(mr)
        await s.flush()
        mr_id = int(mr.id)

    read_cache.invalidate_all()
    assert fid not in await wc._load_mid_funnel_fans(AID)

    db_path = engine.url.database
    assert db_path
    with sqlite3.connect(db_path) as ext:
        ext.execute(
            "INSERT INTO funnel_state (mass_run_id, fan_id, current_step, check_count, status) "
            "VALUES (?, ?, 0, 0, 'pending')",
            (mr_id, fid),
        )
        ext.commit()

    assert fid not in await wc._load_mid_funnel_fans(AID)

    async with get_session() as s:
        fan = await s.get(Fan, (AID, fid))
    cfg = SimpleNamespace(
        account_id=AID, rule_id=None, dry_run=False, force_ids=frozenset(),
        closing=None, offers=(), settings=wc.DEFAULTS,
        carry=SimpleNamespace(settle_from=None, replans=0),
    )
    cand = wc._Candidate(fid)
    cand.last_dir, cand.last_body, cand.last_in_id = "in", "hey", "975010"
    out = await wc._turn(cfg, cand, fan, None, None, now, set())
    assert out.kind == "mid_funnel", out
    assert out.skipped_listed == 1 and out.replies_sent == 0, out


async def case_wcfi_offers_dupe_groups_does_not_stack_ttl():
    import sqlite3
    import vault_dupes

    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_dupe_ttl"
    h_same = vault_dupes.pack_hash("a" * 32, 0, 0)
    h_diff = vault_dupes.pack_hash("b" * 32, (1 << 64) - 1, (1 << 64) - 1)
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Dupe TTL"))
        s.add(VaultItem(account_id=aid, media_id=96501, kind="photo",
                        content_hash=h_same, content_hash_kind=vault_dupes.HASH_KIND, created_at=now))
        s.add(VaultItem(account_id=aid, media_id=96502, kind="photo",
                        content_hash=h_same, content_hash_kind=vault_dupes.HASH_KIND, created_at=now))
        s.add(VaultItem(account_id=aid, media_id=96503, kind="photo",
                        content_hash=h_diff, content_hash_kind=vault_dupes.HASH_KIND, created_at=now))

    read_cache.invalidate_all()
    clock = [1000.0]
    with patch.object(read_cache.time, "monotonic", side_effect=lambda: clock[0]):
        await vault_dupes.find_duplicates(aid, rehash=False)
        clock[0] = 1000.0 + permission_cache.TTL_S - 1
        g1 = await wcfi_offers.dupe_groups(aid)
        assert [sorted(g) for g in g1] == [[96501, 96502]], g1

        db_path = engine.url.database
        assert db_path
        with sqlite3.connect(db_path) as ext:
            ext.execute(
                "UPDATE vault_items SET content_hash = ? WHERE account_id = ? AND media_id = ?",
                (h_same, aid, 96503),
            )
            ext.commit()

        clock[0] = 1000.0 + permission_cache.TTL_S + 1
        g2 = await wcfi_offers.dupe_groups(aid)
        assert [sorted(g) for g in g2] == [[96501, 96502, 96503]], g2


async def case_wcfi_offers_folder_media_and_dupe_groups_cached_with_invalidation():
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        vf = VaultFolder(account_id=AID, name="tease_nsq")
        s.add(vf)
        await s.flush()
        vf_id = int(vf.id)
        s.add(VaultItem(account_id=AID, media_id=96001, kind="photo", of_folder_ids='["42"]', created_at=now))
        s.add(VaultFolderItem(account_id=AID, folder_id=vf_id, media_id=96001))

    read_cache.invalidate_all()
    assert await wcfi_offers.folder_media(AID, f"vf:{vf_id}") == [96001]
    assert await wcfi_offers.folder_media(AID, "of:42") == [96001]
    await wcfi_offers.dupe_groups(AID)

    _sql.clear()
    for _ in range(4):
        assert await wcfi_offers.folder_media(AID, f"vf:{vf_id}") == [96001]
        assert await wcfi_offers.folder_media(AID, "of:42") == [96001]
        await wcfi_offers.dupe_groups(AID)
    warm = _matching(list(_sql), "SELECT")
    assert len(warm) == 0, f"expected 0 SELECTs on warm folder_media/dupe_groups, got {len(warm)}"

    async with get_session() as s:
        s.add(VaultItem(account_id=AID, media_id=96002, kind="photo", of_folder_ids='["42"]', created_at=now))
    assert sorted(await wcfi_offers.folder_media(AID, "of:42")) == [96001, 96002]


async def case_promo_spam_and_mid_funnel_cached():
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=97001, source="creator_we_follow", lifetime_spend_cents=0, turn_counter=0))
        s.add(Message(account_id=AID, fan_id=97001, message_id=970001, direction="in",
                      body="check onlyfans.com/me", created_at=now))
        s.add(Blacklist(fan_id=97002))
        s.add(SkipList(account_id=AID, fan_id=97003, reason="info", added_at=now))
        mr = MassRun(account_id=AID, status="ok", recipient_count=1)
        s.add(mr)
        await s.flush()
        s.add(FunnelState(mass_run_id=mr.id, fan_id=97004, status="pending"))

    read_cache.invalidate_all()
    _sql.clear()
    for _ in range(4):
        assert 97001 in await _skiplist.load_promo_spam_ids(AID)
        bl, sk = await wc._load_stop_lists(AID)
        assert 97002 in bl and 97003 in sk
        assert 97004 in await wc._load_mid_funnel_fans(AID)
    stmts = list(_sql)
    assert len(_matching(stmts, "SELECT", "blacklist")) == 4, "blacklist stays fresh (uncached)"
    assert len(_matching(stmts, "SELECT", "skip_list")) == 4, "skip_list stays fresh (uncached)"
    assert len(_matching(stmts, "SELECT", "funnel_state")) == 1, f"expected 1 cached funnel_state SELECT, got {len(_matching(stmts, 'SELECT', 'funnel_state'))}"
    assert len(_matching(stmts, "SELECT", "fans")) == 1, f"expected 1 cached promo-spam fans SELECT, got {len(_matching(stmts, 'SELECT', 'fans'))}"

    async with get_session() as s:
        s.add(FunnelState(mass_run_id=mr.id, fan_id=97006, status="pending"))
    assert 97006 in await wc._load_mid_funnel_fans(AID)


async def case_wcfi_signals_prepass_reuses_rate_reads_without_n_plus_1():
    now = datetime.utcnow().replace(microsecond=0)
    close_at = (now - timedelta(hours=1)).isoformat()
    fids = [98001, 98002, 98003, 98004, 98005]
    fans: dict[int, Fan] = {}
    by_fan: dict[int, wc._Candidate] = {}
    async with get_session() as s:
        for i, fid in enumerate(fids):
            cmid = 981000 + i
            dmid = 982000 + i
            st = {
                pic_rating.STATE_KEY: {
                    "close_at": close_at,
                    "close_msg_id": str(cmid),
                    "discount_msg_id": str(dmid),
                },
                wcfi_offers.STATE_KEY: {
                    "price_cents": 2000,
                    "media_ids": [101],
                },
            }
            f = Fan(account_id=AID, fan_id=fid, custom_fields=json.dumps(st))
            s.add(f)
            s.add(Message(account_id=AID, fan_id=fid, message_id=cmid, direction="out",
                          price_cents=1000, is_paid=(i == 0), created_at=now - timedelta(hours=1)))
            s.add(Message(account_id=AID, fan_id=fid, message_id=dmid, direction="out",
                          price_cents=500, is_paid=(i == 1), created_at=now - timedelta(minutes=30)))
            fans[fid] = f
            c = wc._Candidate(fid)
            c.last_dir, c.last_body = "in", "any cheaper?"
            c.messages = [("in", "any cheaper?")]
            c.msg_ids = [983000 + i]
            by_fan[fid] = c

    rate_reads = await wcfi_rate.reads(AID, fans, now)
    assert rate_reads[fids[0]].paid is True
    assert rate_reads[fids[1]].paid is False
    if hasattr(rate_reads[fids[0]], "paid_any"):
        assert rate_reads[fids[0]].paid_any is True
        assert rate_reads[fids[1]].paid_any is True
        assert rate_reads[fids[2]].paid_any is False

    _sql.clear()
    kw = {"rate_reads": rate_reads} if "rate_reads" in inspect.signature(wcfi_signals.prepass).parameters else {}
    await wcfi_signals.prepass(
        AID, by_fan, fans, wc.DEFAULTS, keys=False, now=now, **kw,
    )
    msg_sels = _matching(list(_sql), "SELECT", "messages")
    assert len(msg_sels) == 0, f"expected 0 N+1 paid message SELECTs in prepass, got {len(msg_sels)}"


async def case_wcfi_rate_sweep_skips_double_active_fans_scan():
    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_rate_sweep"
    fids = [99001, 99002]
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Rate Sweep"))
        for fid in fids:
            st = {pic_rating.STATE_KEY: {"close_at": (now - timedelta(hours=1)).isoformat()}}
            s.add(Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps(st)))

    async def fake_stand_down(_aid, _ids, **_kw):
        return set(fids), {"full_ai_claimed": len(fids)}

    _sql.clear()
    with patch.object(full_ai_owner_io, "stand_down", fake_stand_down):
        n = await wcfi_rate.sweep(aid, now)
    stmts = list(_sql)
    assert n == 2, n
    active_scans = [q for q in _matching(stmts, "SELECT", "fans") if "custom_fields like" in q.lower()]
    assert len(active_scans) == 1, f"expected 1 active-fans scan in sweep, got {len(active_scans)}"


async def case_wcfi_rate_end_declined_close_sets_no_anchor():
    from types import SimpleNamespace

    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_end_declined"
    fid = 99501
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="End Declined"))
        st = {pic_rating.STATE_KEY: {"close_at": (now - timedelta(hours=1)).isoformat(), "done_at": now.isoformat(), "done_reason": pic_rating.FLAGGED_MINOR}}
        s.add(Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps(st)))
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
    t = wc._Turn(
        cfg=SimpleNamespace(account_id=aid, dry_run=False),
        c=SimpleNamespace(fan_id=fid),
        client=None, profile=None, now=now, out=wc.TurnOutcome(), f=fan,
    )
    await wcfi_rate._end(t, "graduated")
    assert t.out.kind == "no_anchor" and t.out.newly_skiplisted == 0, t.out


async def case_wcfi_rate_reads_chunks_large_check_ids():
    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_chunk_reads"
    close_at = (now - timedelta(hours=1)).isoformat()
    fids = [99301, 99302, 99303, 99304, 99305]
    fans: dict[int, Fan] = {}
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Chunk Reads"))
        for i, fid in enumerate(fids):
            cmid, dmid = 993100 + i, 993200 + i
            st = {pic_rating.STATE_KEY: {"close_at": close_at, "close_msg_id": str(cmid), "discount_msg_id": str(dmid)}}
            f = Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps(st))
            s.add(f)
            s.add(Message(account_id=aid, fan_id=fid, message_id=cmid, direction="out",
                          price_cents=1000, is_paid=(i == 0), created_at=now - timedelta(hours=1)))
            s.add(Message(account_id=aid, fan_id=fid, message_id=dmid, direction="out",
                          price_cents=500, is_paid=(i == 4), created_at=now - timedelta(minutes=30)))
            fans[fid] = f

    _sql.clear()
    with patch.object(wcfi_rate, "_ID_CHUNK", 2):
        rr = await wcfi_rate.reads(aid, fans, now)
    stmts = list(_sql)
    assert rr[fids[0]].paid is True and rr[fids[0]].paid_any is True
    assert rr[fids[4]].paid is False and rr[fids[4]].paid_any is True
    assert rr[fids[2]].paid_any is False
    paid_sels = [q for q in _matching(stmts, "SELECT", "messages") if "is_paid" in q.lower()]
    assert len(paid_sels) == 5, f"expected 5 chunked paid SELECTs for 10 ids at chunk=2, got {len(paid_sels)}"


async def case_wcfi_signals_prepass_refreshes_paid_after_save_unsaved():
    now = datetime.utcnow().replace(microsecond=0)
    aid = f"{AID}_prepass_paid_refresh"
    close_at = (now - timedelta(hours=1)).isoformat()
    fid = 99401
    cmid = 994101
    async with get_session() as s:
        from db.models import Account
        s.add(Account(id=aid, nickname="Prepass Paid Refresh"))
        st = {
            pic_rating.STATE_KEY: {"close_at": close_at, "close_msg_id": str(cmid)},
            wcfi_offers.STATE_KEY: {"price_cents": 2000, "media_ids": [101]},
        }
        f = Fan(account_id=aid, fan_id=fid, custom_fields=json.dumps(st))
        s.add(f)
        s.add(Message(account_id=aid, fan_id=fid, message_id=cmid, direction="out",
                      price_cents=1000, is_paid=False, created_at=now - timedelta(hours=1)))
    async with get_session() as s:
        fan = await s.get(Fan, (aid, fid))
    fans = {fid: fan}
    cand = wc._Candidate(fid)
    cand.last_dir, cand.last_body = "in", "any cheaper?"
    cand.messages = [("in", "any cheaper?")]
    cand.msg_ids = [994201]
    by_fan = {fid: cand}

    rate_reads = await wcfi_rate.reads(aid, fans, now)
    assert rate_reads[fid].paid_any is False

    wcfi_signals._unsaved[(aid, 994999)] = {"turn": [1], "model": "m", "probs": {}}

    async def commit_and_pay(_aid, _fid, _saved):
        async with get_session() as s:
            m = await s.get(Message, (aid, fid, cmid))
            m.is_paid = True
        return _saved

    try:
        with patch.object(wcfi_signals, "_commit", commit_and_pay):
            await wcfi_signals.prepass(aid, by_fan, fans, wc.DEFAULTS, keys=False, now=now, rate_reads=rate_reads)
    finally:
        wcfi_signals._unsaved.pop((aid, 994999), None)

    assert cand.signal.fallback == "not_due", f"post-save_unsaved purchase should suppress price question: {cand.signal}"


async def case_wcfi_hold_polls_read_the_chat_only_after_a_write():
    from types import SimpleNamespace

    from sqlalchemy import update

    import job_queue
    from automations import _turn_watch
    from db.models import AutomationRule

    now = datetime.utcnow().replace(microsecond=0)
    fid, other, mid = 95501, 95502, 955010
    async with get_session() as s:
        for i, f in enumerate((fid, other)):
            s.add(Fan(account_id=AID, fan_id=f, of_username=f"f{f}"))
            s.add(Message(account_id=AID, fan_id=f, message_id=mid + i, direction="in", body="hey babe",
                          created_at=now - timedelta(minutes=2)))
        rule = AutomationRule(account_id=AID, name="wcfi", kind="welcome_chatter_for_info", is_enabled=True,
                              trigger_json="{}", steps_json="[]")
        s.add(rule)
        await s.flush()
        rid = rule.id
        fan = await s.get(Fan, (AID, fid))

    def turn():
        cfg = SimpleNamespace(account_id=AID, rule_id=rid, carry=SimpleNamespace(replans=0), dry_run=False,
                              typing_indicator=False)
        c = SimpleNamespace(fan_id=fid, last_in_key=(now - timedelta(minutes=2), mid), last_operator_key=None,
                            turn_ids=(mid,))
        return wc._Turn(cfg=cfg, c=c, client=None, profile=None, now=now, out=wc.TurnOutcome(), f=fan)

    async def noise():
        async with get_session() as s:
            s.add(Message(account_id=AID, fan_id=other, message_id=mid + 50, direction="in", body="other chat",
                          created_at=now))

    async def fan_writes():
        async with get_session() as s:
            s.add(Message(account_id=AID, fan_id=fid, message_id=mid + 60, direction="in", body="u there?",
                          created_at=now))

    async def rule_off():
        async with get_session() as s:
            await s.execute(update(AutomationRule).where(AutomationRule.id == rid).values(is_enabled=False))

    async def fan_unsends():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == AID, Message.message_id == mid)
                            .values(is_unsent=True))

    async def polls(*between):
        reads: list[int] = []

        async def watch(_hold, *_a, check, **_kw):
            for step in (None, *between):
                if step is not None:
                    await step()
                _sql.clear()
                loss = await check()
                reads.append(len(_matching(_sql, "SELECT")))
                if loss is not None:
                    return loss
            return None

        with patch.object(_turn_watch, "watch_hold", watch):
            try:
                await wc._hold_turn(turn(), 5.0, 0.0)
            except wc._TurnLost as e:
                return e.kind, reads
        return None, reads

    async def quiet():
        return None

    lost, reads = await polls(quiet, quiet, noise, quiet)
    assert lost is None and reads[0] > 0 and reads[1:] == [0, 0, 0, 0], (lost, reads)
    lost, reads = await polls(quiet, rule_off, quiet)
    assert lost == "rule_disabled" and len(reads) == 3, (lost, reads)
    async with get_session() as s:
        await s.execute(update(AutomationRule).where(AutomationRule.id == rid).values(is_enabled=True))
        assert await job_queue.rule_is_live(s, rid)
    lost, reads = await polls(quiet, fan_writes, quiet)
    assert lost == "double_text" and len(reads) == 3, (lost, reads)
    async with get_session() as s:
        await s.execute(update(Message).where(Message.message_id == mid + 60).values(is_unsent=True))
    lost, reads = await polls(quiet, fan_unsends, quiet)
    assert lost == "double_text" and len(reads) == 3, (lost, reads)


_harness.run()
