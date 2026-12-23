#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import logging  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import types  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

from sqlalchemy import delete, event, inspect, text, update  # noqa: E402
from sqlalchemy.dialects.sqlite import insert as sqlite_insert  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import event_transcoder  # noqa: E402
import permission_cache  # noqa: E402
import push_fan_names  # noqa: E402
import push_notice as pn  # noqa: E402
import push_send  # noqa: E402
import read_cache  # noqa: E402
from db import of_writer  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan  # noqa: E402

db_engine = sys.modules["db.engine"]

A, B = "acc_pfn_a", "acc_pfn_b"


async def _setup_db() -> None:
    async with get_session() as s:
        await s.execute(delete(Fan).where(Fan.account_id.in_([A, B])))
        for aid in (A, B):
            await s.execute(sqlite_insert(Account).values(id=aid, is_active_default=True).on_conflict_do_nothing())
    await push_fan_names.reset()


@contextlib.contextmanager
def _count_fan_reads():
    reads: list[object] = []

    def _track(state):
        if state.is_select and inspect(Fan) in state.all_mappers:
            reads.append(state.parameters)

    event.listen(Session, "do_orm_execute", _track)
    try:
        yield reads
    finally:
        event.remove(Session, "do_orm_execute", _track)


def case_warm_serves_hits_and_misses_without_db_reads():
    async def go():
        await _setup_db()
        snow = 900038385793998848
        async with get_session() as s:
            s.add_all([
                Fan(account_id=A, fan_id=101, custom_nickname="VipA", of_display_name="DispA", of_username="ua"),
                Fan(account_id=A, fan_id=102, of_display_name="OnlyDisp"),
                Fan(account_id=B, fan_id=snow, of_username="snow_user"),
                Fan(account_id=A, fan_id=103),
            ])
        async with get_session() as s:
            n = await push_fan_names.warm(s)
        assert n >= 3, n
        with _count_fan_reads() as reads:
            v1, s1 = await push_fan_names.lookup(A, 101, timeout_s=5)
            v2, s2 = await push_fan_names.lookup(A, 102, timeout_s=5)
            v3, s3 = await push_fan_names.lookup(B, snow, timeout_s=5)
            v4, s4 = await push_fan_names.lookup(A, 103, timeout_s=5)
            v5, s5 = await push_fan_names.lookup(A, 999999, timeout_s=5)
            v6, s6 = await push_fan_names.lookup(B, 101, timeout_s=5)
        assert reads == [], reads
        assert (v1, s1) == (push_fan_names.FanNames("VipA", "DispA", "ua"), False)
        assert (v2, s2) == (push_fan_names.FanNames(None, "OnlyDisp", None), False)
        assert (v3, s3) == (push_fan_names.FanNames(None, None, "snow_user"), False)
        assert (v4, s4) == (None, False) and (v5, s5) == (None, False) and (v6, s6) == (None, False)
        await push_fan_names.reset()
    asyncio.run(go())


def case_scoped_insert_non_identity_update_and_delete():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add_all([
                Fan(account_id=A, fan_id=201, custom_nickname="OldNick", of_display_name="OldDisp"),
                Fan(account_id=A, fan_id=202, custom_nickname="OtherFan"),
            ])
        async with get_session() as s:
            await push_fan_names.warm(s)

        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == A, Fan.fan_id == 201).values(notes="non-identity"))
        with _count_fan_reads() as reads:
            v1, _ = await push_fan_names.lookup(A, 201, timeout_s=5)
            v2, _ = await push_fan_names.lookup(A, 202, timeout_s=5)
        assert reads == [], reads
        assert v1.custom_nickname == "OldNick" and v2.custom_nickname == "OtherFan"

        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=203, custom_nickname="AddedNick"))
        with _count_fan_reads() as reads:
            v2, _ = await push_fan_names.lookup(A, 202, timeout_s=5)
            v3, _ = await push_fan_names.lookup(A, 203, timeout_s=5)
            v3b, _ = await push_fan_names.lookup(A, 203, timeout_s=5)
        assert len(reads) == 1, reads
        assert v2.custom_nickname == "OtherFan" and v3.custom_nickname == "AddedNick" and v3b == v3

        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == A, Fan.fan_id == 201).values(custom_nickname="NewNick"))
        with _count_fan_reads() as reads:
            v1, _ = await push_fan_names.lookup(A, 201, timeout_s=5)
            v1b, _ = await push_fan_names.lookup(A, 201, timeout_s=5)
        assert len(reads) == 1, reads
        assert v1.custom_nickname == "NewNick" and v1b == v1

        async with get_session() as s:
            await s.execute(delete(Fan).where(Fan.account_id == A, Fan.fan_id == 201))
        assert push_fan_names.peek(A, 201) is None
        with _count_fan_reads() as reads:
            v1_del, _ = await push_fan_names.lookup(A, 201, timeout_s=5)
        assert v1_del is None
        await push_fan_names.reset()
    asyncio.run(go())


def case_dm_upsert_and_observe_of_names_keep_zero_reads_and_preserve_nickname():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add_all([
                Fan(account_id=A, fan_id=301, custom_nickname="BossNick", of_display_name="OldOf", of_username="old_u"),
                Fan(account_id=A, fan_id=303, custom_nickname="BystanderNick", of_display_name="OtherOf"),
            ])
        async with get_session() as s:
            await push_fan_names.warm(s)

        ev = {
            "__account_id": A,
            "api2_chat_message": {
                "id": 990301,
                "text": "hey",
                "createdAt": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
                "fromUser": {"id": 301, "name": "NewOf", "username": "new_u"},
            },
        }
        with _count_fan_reads() as reads:
            await event_transcoder.transcode(ev)
            v, slow = await push_fan_names.lookup(A, 301, timeout_s=5)
        assert reads == [], f"expected 0 DB reads after real transcoder DM upsert, got {reads}"
        assert slow is False
        assert v == push_fan_names.FanNames("BossNick", "NewOf", "new_u"), v

        await event_transcoder._touch_fan_from_event(
            A, {"fromUser": {"id": 301, "name": "TouchedName", "username": "touched_u", "avatar": "https://cdn.example/a2.jpg"}},
        )
        with _count_fan_reads() as reads:
            v_touched, _ = await push_fan_names.lookup(A, 301, timeout_s=5)
            v_other, _ = await push_fan_names.lookup(A, 303, timeout_s=5)
        assert reads == [], f"_touch_fans identity/avatar update must not bust cached fans, got {reads}"
        assert v_touched == push_fan_names.FanNames("BossNick", "TouchedName", "touched_u"), v_touched
        assert v_other == push_fan_names.FanNames("BystanderNick", "OtherOf", None), v_other

        async def _mixed_nick_and_dm(conn, items):
            await conn.execute(
                update(Fan).where(Fan.account_id == A, Fan.fan_id == 301).values(custom_nickname="EditedNick")
            )
            await conn.execute(sqlite_insert(Fan).values(
                account_id=A, fan_id=301, of_username="mixed_u",
                last_message_received_at=datetime.now(timezone.utc).replace(tzinfo=None), source="fan",
            ).on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"of_username": "mixed_u", "updated_at": datetime.now(timezone.utc).replace(tzinfo=None)},
            ))
            return [True]

        await of_writer.write(_mixed_nick_and_dm, None, key=("mix", A, 301))
        push_fan_names.observe_of_names(A, 301, None, "mixed_u")
        with _count_fan_reads() as reads:
            v_mix, _ = await push_fan_names.lookup(A, 301, timeout_s=5)
        assert len(reads) == 1, reads
        assert v_mix == push_fan_names.FanNames("EditedNick", "TouchedName", "mixed_u"), v_mix

        ev_new = {
            "__account_id": A,
            "api2_chat_message": {
                "id": 990302,
                "text": "first msg",
                "createdAt": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
                "fromUser": {"id": 302, "name": "BrandNew", "username": "brand_u"},
            },
        }
        await event_transcoder.transcode(ev_new)
        with _count_fan_reads() as reads:
            v_new, _ = await push_fan_names.lookup(A, 302, timeout_s=5)
            v_new2, _ = await push_fan_names.lookup(A, 302, timeout_s=5)
        assert len(reads) == 1, reads
        assert v_new == push_fan_names.FanNames(None, "BrandNew", "brand_u") and v_new2 == v_new
        await push_fan_names.reset()
    asyncio.run(go())


def case_slow_refresh_returns_stale_without_cancelling_session_or_warning():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=501, custom_nickname="CachedNick", of_display_name="Orig"))
        async with get_session() as s:
            await push_fan_names.warm(s)

        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == A, Fan.fan_id == 501).values(custom_nickname="FreshNick"))

        gate = asyncio.Event()
        entered = asyncio.Event()
        cancelled = False
        real_get_session = db_engine.get_session

        @contextlib.asynccontextmanager
        async def slow_session():
            nonlocal cancelled
            entered.set()
            try:
                await gate.wait()
            except asyncio.CancelledError:
                cancelled = True
                raise
            async with real_get_session() as s:
                yield s

        warnings: list[str] = []

        class _Cap(logging.Handler):
            def emit(self, record):
                if record.levelno >= logging.WARNING:
                    warnings.append(record.getMessage())

        cap = _Cap()
        push_send.log.addHandler(cap)
        db_engine.get_session = slow_session
        old_timeout = push_send.FAN_NAME_TIMEOUT_S
        old_warn_at = dict(push_send._fan_name_warn_at)
        push_send.FAN_NAME_TIMEOUT_S = 0.03
        push_send._fan_name_warn_at.clear()
        try:
            notice = pn.Notice("m1", A, "message", "Tom", "hi", None, "message", 501, {"id": 501, "name": "Tom"})
            got = await push_send._fan_names(notice)
            assert entered.is_set()
            assert got == push_fan_names.FanNames("CachedNick", "Orig", None), got
            assert not cancelled, "timeout must not cancel the underlying get_session()"
            assert warnings == [], f"slow timeout must not log WARNING, got {warnings}"

            gate.set()
            await asyncio.sleep(0.05)
            v2, slow2 = await push_fan_names.lookup(A, 501, timeout_s=5)
            assert not slow2 and v2.custom_nickname == "FreshNick", (v2, slow2)
        finally:
            db_engine.get_session = real_get_session
            push_send.FAN_NAME_TIMEOUT_S = old_timeout
            push_send._fan_name_warn_at.clear()
            push_send._fan_name_warn_at.update(old_warn_at)
            push_send.log.removeHandler(cap)
            await push_fan_names.reset()
    asyncio.run(go())


def case_deleted_fan_never_returned_on_timeout_completion_or_warm_race():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=601, custom_nickname="DeleteMe"))
        async with get_session() as s:
            await push_fan_names.warm(s)
        read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 601)}))

        entered = asyncio.Event()
        release = asyncio.Event()
        real_get_session = db_engine.get_session

        class _PreDeleteSession:
            async def execute(self, _q):
                entered.set()
                await release.wait()
                return type("R", (), {"first": staticmethod(lambda: ("DeleteMe", None, None))})()

        @contextlib.asynccontextmanager
        async def gated_session():
            yield _PreDeleteSession()

        db_engine.get_session = gated_session
        try:
            t_timeout = asyncio.create_task(push_fan_names.lookup(A, 601, timeout_s=0.04))
            await entered.wait()
            read_cache.invalidate_tables(("fans.identity", "fans.custom_nickname"), scopes=frozenset({(A, 601)}), delete=True)
            v_to, slow_to = await t_timeout
            assert slow_to is True and v_to is None, f"deleted fan returned on timeout: {(v_to, slow_to)}"
            release.set()
            await asyncio.sleep(0.02)
            assert push_fan_names.peek(A, 601) is None

            entered.clear()
            release.clear()
            read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 601)}))
            t_done = asyncio.create_task(push_fan_names.lookup(A, 601, timeout_s=5))
            await entered.wait()
            read_cache.invalidate_tables(("fans.identity", "fans.custom_nickname"), scopes=frozenset({(A, 601)}), delete=True)
            db_engine.get_session = real_get_session
            async with real_get_session() as s:
                await s.execute(delete(Fan).where(Fan.account_id == A, Fan.fan_id == 601))
            release.set()
            v_done, _ = await t_done
            assert v_done is None, f"deleted fan returned on fetch completion: {v_done}"
        finally:
            db_engine.get_session = real_get_session

        warm_entered = asyncio.Event()
        warm_release = asyncio.Event()

        class _WarmRaceSession:
            async def execute(self, _q):
                warm_entered.set()
                await warm_release.wait()
                return type("R", (), {"all": staticmethod(lambda: [(A, 602, "GhostWarm", None, None)])})()

        t_warm = asyncio.create_task(push_fan_names.warm(_WarmRaceSession()))
        await warm_entered.wait()
        read_cache.invalidate_tables(("fans.identity", "fans.custom_nickname"), scopes=frozenset({(A, 602)}), delete=True)
        warm_release.set()
        n = await t_warm
        assert n == 0 and push_fan_names.peek(A, 602) is None, (n, push_fan_names.peek(A, 602))
        await push_fan_names.reset()
    asyncio.run(go())


def case_stale_fetch_and_reset_cannot_overwrite_newer_cache():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=610, custom_nickname="Ghost"))
        async with get_session() as s:
            await push_fan_names.warm(s)
        read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 610)}))

        entered = asyncio.Event()
        release = asyncio.Event()
        real_get_session = db_engine.get_session

        class _SlowOldSession:
            async def execute(self, _q):
                entered.set()
                await release.wait()
                return type("R", (), {"first": staticmethod(lambda: ("Ghost", None, None))})()

        @contextlib.asynccontextmanager
        async def slow_old():
            yield _SlowOldSession()

        db_engine.get_session = slow_old
        try:
            got_to, slow = await push_fan_names.lookup(A, 610, timeout_s=0.02)
            assert slow is True and entered.is_set()
        finally:
            db_engine.get_session = real_get_session

        async with get_session() as s:
            await s.execute(update(Fan).where(Fan.account_id == A, Fan.fan_id == 610).values(custom_nickname="Fresh"))
        async with get_session() as s:
            await push_fan_names.warm(s)
        assert push_fan_names.peek(A, 610).custom_nickname == "Fresh"

        release.set()
        await asyncio.sleep(0.03)
        with _count_fan_reads() as reads:
            v, _ = await push_fan_names.lookup(A, 610, timeout_s=5)
        assert reads == [] and v.custom_nickname == "Fresh", (reads, v)

        warm_entered = asyncio.Event()
        warm_release = asyncio.Event()

        class _OldWarmSession:
            async def execute(self, _q):
                warm_entered.set()
                await warm_release.wait()
                return type("R", (), {"all": staticmethod(lambda: [(A, 610, "OldEpoch", None, None)])})()

        old_warm = asyncio.create_task(push_fan_names.warm(_OldWarmSession()))
        await warm_entered.wait()
        await push_fan_names.reset()
        async with get_session() as s:
            await push_fan_names.warm(s)
        warm_release.set()
        await old_warm
        assert push_fan_names.peek(A, 610).custom_nickname == "Fresh"
        await push_fan_names.reset()
    asyncio.run(go())


def case_concurrent_write_during_warm_does_not_repeat_full_reloads():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add_all([
                Fan(account_id=A, fan_id=620, custom_nickname="FanA"),
                Fan(account_id=A, fan_id=621, custom_nickname="FanB"),
            ])

        warm_entered = asyncio.Event()
        warm_release = asyncio.Event()
        real_session = None

        class _ProxySession:
            async def execute(self, q):
                warm_entered.set()
                await warm_release.wait()
                return await real_session.execute(q)

        async with get_session() as s:
            real_session = s
            t = asyncio.create_task(push_fan_names.warm(_ProxySession()))
            await warm_entered.wait()
            read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 621)}))
            warm_release.set()
            await t

        with _count_fan_reads() as reads:
            va, _ = await push_fan_names.lookup(A, 620, timeout_s=5)
            vb, _ = await push_fan_names.lookup(A, 621, timeout_s=5)
            vb2, _ = await push_fan_names.lookup(A, 621, timeout_s=5)
        assert len(reads) == 1, f"expected 1 point read for 621 only, got {reads}"
        assert va.custom_nickname == "FanA" and vb.custom_nickname == "FanB" and vb2 == vb
        await push_fan_names.reset()
    asyncio.run(go())


def case_inflight_backlog_is_capped_and_single_deadline_holds():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=700 + i, custom_nickname=f"N{i}") for i in range(12)])
        async with get_session() as s:
            await push_fan_names.warm(s)
        for i in range(12):
            read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 700 + i)}))

        gate = asyncio.Event()
        started = 0
        real_get_session = db_engine.get_session

        @contextlib.asynccontextmanager
        async def blocked_session():
            nonlocal started
            started += 1
            await gate.wait()
            yield type("S", (), {"execute": staticmethod(lambda _q: asyncio.sleep(0, result=type("R", (), {"first": staticmethod(lambda: None)})()))})()

        db_engine.get_session = blocked_session
        try:
            for i in range(12):
                v, slow = await push_fan_names.lookup(A, 700 + i, timeout_s=0.015)
                assert slow is True and v.custom_nickname == f"N{i}", (i, v, slow)
            assert len(push_fan_names._s.inflight) == push_fan_names.MAX_INFLIGHT, len(push_fan_names._s.inflight)
            assert started <= push_fan_names.MAX_INFLIGHT, started

            inflight0 = dict(push_fan_names._s.inflight)
            started0 = started
            v_cap, slow_cap = await push_fan_names.lookup(A, 711, timeout_s=0.05)
            assert slow_cap is True and v_cap.custom_nickname == "N11"
            assert push_fan_names._s.inflight == inflight0, "saturated lookup must not start a new fetch"
            assert started == started0, started
        finally:
            gate.set()
            pending = list(push_fan_names._s.inflight.values())
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            db_engine.get_session = real_get_session
            await push_fan_names.reset()
    asyncio.run(go())


def case_read_cache_bump_scoped_overflow_still_notifies_all_tables():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=801, custom_nickname="KeepMe"))
        async with get_session() as s:
            await push_fan_names.warm(s)

        dep_hits: list[tuple[object, bool]] = []
        read_cache.register_invalidation_listener("transactions", lambda sc, delete=False: dep_hits.append((sc, delete)))
        old_max = read_cache.MAX_ENTRIES
        read_cache.MAX_ENTRIES = 1
        try:
            read_cache.invalidate_tables(("fans",), scopes=frozenset({("other", 1)}))
            read_cache.invalidate_tables(
                ("fans", "fans.identity", "fans.custom_nickname"),
                scopes=frozenset({(A, 801)}),
            )
            assert (A, 801) in push_fan_names._s.dirty, "overflow on 'fans' must not skip 'fans.custom_nickname'"
            assert push_fan_names.peek(A, 801) is not None, "overflow must not wipe fan cache as a delete"

            read_cache.invalidate_tables(("messages.tx_credit",), scopes=frozenset({("other2", 2)}))
            assert len(dep_hits) >= 1, "overflow must not skip follow_deps listeners"
        finally:
            read_cache.MAX_ENTRIES = old_max
            read_cache._invalidation_listeners.get("transactions", []).clear()
            read_cache.invalidate_all()
            await push_fan_names.reset()
    asyncio.run(go())


def case_global_invalidate_rewarms_and_lru_cap_holds():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add_all([Fan(account_id=A, fan_id=900 + i, custom_nickname=f"Fan{i}") for i in range(5)])
        async with get_session() as s:
            await push_fan_names.warm(s)

        old_cooldown = push_fan_names.REWARM_COOLDOWN_S
        push_fan_names.REWARM_COOLDOWN_S = 0.0
        try:
            permission_cache.invalidate()
            assert push_fan_names.size() == 0
            v0, _ = await push_fan_names.lookup(A, 900, timeout_s=5)
            assert v0.custom_nickname == "Fan0"
            wt = push_fan_names._s.warm_slot.get(("warm",))
            if wt is not None:
                await wt
            with _count_fan_reads() as reads:
                v1, _ = await push_fan_names.lookup(A, 901, timeout_s=5)
                v2, _ = await push_fan_names.lookup(A, 902, timeout_s=5)
            assert reads == [], f"re-warm after permission_cache.invalidate should serve 0-DB hits, got {reads}"
            assert v1.custom_nickname == "Fan1" and v2.custom_nickname == "Fan2"
        finally:
            push_fan_names.REWARM_COOLDOWN_S = old_cooldown

        old_max = push_fan_names.MAX_ENTRIES
        old_chunk = push_fan_names.WARM_CHUNK
        push_fan_names.MAX_ENTRIES = 3
        push_fan_names.WARM_CHUNK = 2
        try:
            async with get_session() as s:
                n = await push_fan_names.warm(s)
            assert n == 3 and push_fan_names.size() == 3 and not push_fan_names._s.complete
            v4, _ = await push_fan_names.lookup(A, 904, timeout_s=5)
            assert v4.custom_nickname == "Fan4" and push_fan_names.size() == 3
        finally:
            push_fan_names.MAX_ENTRIES = old_max
            push_fan_names.WARM_CHUNK = old_chunk
            await push_fan_names.reset()
    asyncio.run(go())


def case_push_send_start_isolates_warm_failure():
    async def go():
        await _setup_db()
        real_warm = push_fan_names.warm

        async def _fail(_session):
            raise RuntimeError("db busy at boot")

        push_fan_names.warm = _fail
        try:
            await push_send.start()
            assert push_send._inbox is not None, "push inbox must be live even if warm() fails"
            assert push_fan_names._s.need_warm is True, "failed startup warm must schedule later re-warm"
        finally:
            push_fan_names.warm = real_warm
            await push_send.stop()
    asyncio.run(go())


def case_observe_during_rewarm_and_soft_bump_during_fetch():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=950, custom_nickname="KeepNick", of_display_name="OldDisp"))
        async with get_session() as s:
            await push_fan_names.warm(s)

        warm_entered = asyncio.Event()
        warm_release = asyncio.Event()

        class _SlowWarmSession:
            async def execute(self, _q):
                warm_entered.set()
                await warm_release.wait()
                return type("R", (), {"all": staticmethod(lambda: [(A, 950, "KeepNick", "OldDisp", None)])})()

        t_warm = asyncio.create_task(push_fan_names.warm(_SlowWarmSession()))
        await warm_entered.wait()
        push_fan_names.observe_of_names(A, 950, "FreshObserved", None)
        warm_release.set()
        await t_warm
        assert (A, 950) in push_fan_names._s.dirty, "observe_of_names during rewarm must mark key dirty"

        async with get_session() as s:
            await push_fan_names.warm(s)
        read_cache.invalidate_tables(("fans.custom_nickname",), scopes=None)

        real_get_session = db_engine.get_session
        calls = 0

        class _SoftBumpingSession:
            async def execute(self, _q):
                nonlocal calls
                calls += 1
                read_cache.invalidate_tables(("fans.custom_nickname",), scopes=None)
                return type("R", (), {"first": staticmethod(lambda: ("JustReadNick", "OldDisp", None))})()

        @contextlib.asynccontextmanager
        async def bumping_session():
            yield _SoftBumpingSession()

        db_engine.get_session = bumping_session
        try:
            got, slow = await push_fan_names.lookup(A, 950, timeout_s=5)
            assert got == push_fan_names.FanNames("JustReadNick", "OldDisp", None), got
            assert slow is False and calls == 2, (slow, calls)
        finally:
            db_engine.get_session = real_get_session
            await push_fan_names.reset()
    asyncio.run(go())


def case_final_check_races_scrape_upsert_drop_complete_and_huge_id():
    from automations.scrape_chats import _upsert_fan_identity

    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=960, custom_nickname="Keep960", of_display_name="Old960", of_username="u960"))
        async with get_session() as s:
            await push_fan_names.warm(s)

        async with get_session() as s:
            await _upsert_fan_identity(
                s, A, 960, "own", {"id": 960, "name": "Scraped960", "username": "scraped_u"}, [],
                last_in_at=None, last_out_at=None,
            )
        with _count_fan_reads() as reads:
            v_scr, _ = await push_fan_names.lookup(A, 960, timeout_s=5)
        assert len(reads) == 1, reads
        assert v_scr == push_fan_names.FanNames("Keep960", "Scraped960", "scraped_u"), v_scr

        read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 960)}))
        fetch_started = asyncio.Event()
        fetch_release = asyncio.Event()
        real_get_session = db_engine.get_session

        class _PostDoneDeleteSession:
            async def execute(self, _q):
                fetch_started.set()
                await fetch_release.wait()
                return type("R", (), {"first": staticmethod(lambda: ("Keep960", "Scraped960", "scraped_u"))})()

        @contextlib.asynccontextmanager
        async def post_done_del():
            yield _PostDoneDeleteSession()

        db_engine.get_session = post_done_del
        try:
            t_lookup = asyncio.create_task(push_fan_names.lookup(A, 960, timeout_s=5))
            await fetch_started.wait()
            inflight_task = next(iter(push_fan_names._s.inflight.values()))
            fetch_release.set()
            await inflight_task
            db_engine.get_session = real_get_session
            async with real_get_session() as s:
                await s.execute(delete(Fan).where(Fan.account_id == A, Fan.fan_id == 960))
            v_after, _ = await t_lookup
            assert v_after is None, f"delete between _fetch_one done and lookup resume returned {v_after}"
        finally:
            db_engine.get_session = real_get_session

        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=961, of_display_name="Old961"))
        async with get_session() as s:
            await push_fan_names.warm(s)
        read_cache.invalidate_tables(("fans.custom_nickname",), scopes=frozenset({(A, 961)}))
        fetch_started.clear()
        fetch_release.clear()

        class _DirtyOverlapSession:
            async def execute(self, _q):
                fetch_started.set()
                await fetch_release.wait()
                return type("R", (), {"first": staticmethod(lambda: (None, "Stale961", None))})()

        @contextlib.asynccontextmanager
        async def dirty_overlap():
            yield _DirtyOverlapSession()

        db_engine.get_session = dirty_overlap
        try:
            t_overlap = asyncio.create_task(push_fan_names.lookup(A, 961, timeout_s=0.03))
            await fetch_started.wait()
            push_fan_names.observe_of_names(A, 961, "Observed961", None)
            await t_overlap
            fetch_release.set()
            await asyncio.sleep(0.02)
            assert (A, 961) in push_fan_names._s.dirty, "observe_of_names during dirty fetch must reject stale write"
        finally:
            db_engine.get_session = real_get_session

        warm_entered = asyncio.Event()
        warm_release = asyncio.Event()

        class _DropCompleteWarmSession:
            async def execute(self, _q):
                warm_entered.set()
                await warm_release.wait()
                return type("R", (), {"all": staticmethod(lambda: [(A, 961, None, "Old961", None)])})()

        t_warm = asyncio.create_task(push_fan_names.warm(_DropCompleteWarmSession()))
        await warm_entered.wait()
        read_cache.invalidate_tables(("fans.identity",), scopes=None)
        warm_release.set()
        await t_warm
        assert push_fan_names._s.complete is False, "unscoped identity write during warm must keep complete=False"

        huge_notice = pn.Notice("m_huge", A, "message", "T", "b", None, "message", "9" * 4301, {"id": "9" * 4301})
        assert await push_send._fan_names(huge_notice) is None
        await push_fan_names.reset()
    asyncio.run(go())


def _raw_update(sql: str, *params) -> None:
    con = sqlite3.connect(_harness.DB_PATH, timeout=30, isolation_level=None)
    try:
        con.execute(sql, params)
    finally:
        con.close()


def case_ttl_expiry_picks_up_writes_from_another_process():
    async def go():
        await _setup_db()
        async with get_session() as s:
            s.add(Fan(account_id=A, fan_id=1001, custom_nickname="OldNick", of_display_name="Disp"))
            s.add(Fan(account_id=A, fan_id=1002))
        clock = [1_000_000.0]
        real_time = push_fan_names.time
        old_ttl = read_cache.TTL_S
        push_fan_names.time = types.SimpleNamespace(monotonic=lambda: clock[0])
        read_cache.TTL_S = 300.0
        try:
            async with get_session() as s:
                await push_fan_names.warm(s)
            _raw_update("UPDATE fans SET custom_nickname = 'NewNick' WHERE account_id = ? AND fan_id = 1001", A)
            _raw_update("UPDATE fans SET custom_nickname = 'Late' WHERE account_id = ? AND fan_id = 1002", A)

            clock[0] += 299
            with _count_fan_reads() as reads:
                v, slow = await push_fan_names.lookup(A, 1001, timeout_s=5)
                v2, _ = await push_fan_names.lookup(A, 1002, timeout_s=5)
            assert not slow and v.custom_nickname == "OldNick" and v2 is None and reads == [], (v, v2, reads)

            push_fan_names.observe_of_names(A, 1001, "Disp2", "u1001")
            clock[0] += 2
            with _count_fan_reads() as reads:
                v, slow = await push_fan_names.lookup(A, 1001, timeout_s=5)
                v2, slow2 = await push_fan_names.lookup(A, 1002, timeout_s=5)
            assert not slow and v.custom_nickname == "NewNick", (v, slow)
            assert not slow2 and v2.custom_nickname == "Late", (v2, slow2)
            assert len(reads) == 2, reads

            clock[0] += 299
            with _count_fan_reads() as reads:
                v, _ = await push_fan_names.lookup(A, 1001, timeout_s=5)
                v3, _ = await push_fan_names.lookup(A, 1003, timeout_s=5)
                v3b, _ = await push_fan_names.lookup(A, 1003, timeout_s=5)
            assert v.custom_nickname == "NewNick" and v3 is None and v3b is None, (v, v3, v3b)
            assert len(reads) == 1, f"refreshed entry is a RAM hit; absent fan cached after one read, got {reads}"

            _raw_update("UPDATE fans SET custom_nickname = 'NewerNick' WHERE account_id = ? AND fan_id = 1001", A)
            clock[0] += 2
            gate = asyncio.Event()
            real_get_session = db_engine.get_session

            @contextlib.asynccontextmanager
            async def blocked_session():
                await gate.wait()
                async with real_get_session() as s:
                    yield s

            db_engine.get_session = blocked_session
            try:
                v, slow = await push_fan_names.lookup(A, 1001, timeout_s=0.015)
                assert slow is True and v.custom_nickname == "NewNick", (v, slow)
            finally:
                gate.set()
                pending = list(push_fan_names._s.inflight.values())
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                db_engine.get_session = real_get_session
            v, slow = await push_fan_names.lookup(A, 1001, timeout_s=5)
            assert not slow and v.custom_nickname == "NewerNick", (v, slow)

            read_cache.TTL_S = 0.0
            with _count_fan_reads() as reads:
                await push_fan_names.lookup(A, 1001, timeout_s=5)
                await push_fan_names.lookup(A, 1001, timeout_s=5)
            assert len(reads) == 2, f"TTL<=0 must disable cache hits, got {reads}"
        finally:
            push_fan_names.time = real_time
            read_cache.TTL_S = old_ttl
            await push_fan_names.reset()
    asyncio.run(go())


_harness.run(
    case_warm_serves_hits_and_misses_without_db_reads,
    case_scoped_insert_non_identity_update_and_delete,
    case_dm_upsert_and_observe_of_names_keep_zero_reads_and_preserve_nickname,
    case_slow_refresh_returns_stale_without_cancelling_session_or_warning,
    case_deleted_fan_never_returned_on_timeout_completion_or_warm_race,
    case_stale_fetch_and_reset_cannot_overwrite_newer_cache,
    case_concurrent_write_during_warm_does_not_repeat_full_reloads,
    case_inflight_backlog_is_capped_and_single_deadline_holds,
    case_read_cache_bump_scoped_overflow_still_notifies_all_tables,
    case_global_invalidate_rewarms_and_lru_cap_holds,
    case_push_send_start_isolates_warm_failure,
    case_observe_during_rewarm_and_soft_bump_during_fetch,
    case_final_check_races_scrape_upsert_drop_complete_and_huge_id,
    case_ttl_expiry_picks_up_writes_from_another_process,
)
