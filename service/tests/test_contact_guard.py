#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds a throwaway temp DB (PROD-fallback footgun)

_harness.bootstrap()

import contextlib  # noqa: E402
from _of_fixtures import UNLISTABLE_403, of_error  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from unittest.mock import patch  # noqa: E402

import accounts  # noqa: E402
import auto_exclude  # noqa: E402
import auto_exclude_decide as aed  # noqa: E402
import of_paging  # noqa: E402
from audiences import (  # noqa: E402
    contact_guard_excludes,
    resolve_mass_audience,
    resolve_window_hours,
)
from auto_exclude import ensure_exclude_list  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Blacklist, Fan, List as ListModel, Message, NudgeState  # noqa: E402
from sqlalchemy import select  # noqa: E402

async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _seed_msg(aid: str, fid: int, mid: int, direction: str,
                    age_hours: float) -> None:
    async with get_session() as s:
        s.add(Message(
            account_id=aid, fan_id=fid, message_id=mid, direction=direction,
            body="hi", created_at=datetime.utcnow() - timedelta(hours=age_hours),
        ))


async def _seed_nudge(aid: str, fid: int, age_hours: float) -> None:
    async with get_session() as s:
        s.add(NudgeState(
            account_id=aid, fan_id=fid,
            last_nudged_at=datetime.utcnow() - timedelta(hours=age_hours),
            nudge_count=1, updated_at=datetime.utcnow(),
        ))


async def case_outbound_and_nudgestate_union():
    aid = "cg_union"
    await _seed_account(aid)
    await _seed_msg(aid, 11, 9001, "out", age_hours=2)
    await _seed_nudge(aid, 12, age_hours=2)
    await _seed_msg(aid, 13, 9002, "out", age_hours=30)
    await _seed_nudge(aid, 14, age_hours=30)

    got = await contact_guard_excludes(aid, outbound_hours=12)
    assert got == {11, 12}, got


async def case_keeps_bots_and_blacklisted():
    aid = "cg_bots"
    await _seed_account(aid)
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=21, is_bot=True))
        s.add(Blacklist(fan_id=22))
    await _seed_msg(aid, 21, 9101, "out", age_hours=1)
    await _seed_msg(aid, 22, 9102, "out", age_hours=1)

    got = await contact_guard_excludes(aid, outbound_hours=12)
    assert {21, 22} <= got, got


async def case_inbound_and_extra_ids():
    aid = "cg_in"
    await _seed_account(aid)
    await _seed_msg(aid, 31, 9201, "in", age_hours=1)
    await _seed_msg(aid, 32, 9202, "in", age_hours=30)

    got = await contact_guard_excludes(
        aid, inbound_hours=12, extra_ids=[99, 100])
    assert got == {31, 99, 100}, got


async def case_windows_off():
    aid = "cg_off"
    await _seed_account(aid)
    await _seed_msg(aid, 41, 9301, "out", age_hours=1)
    await _seed_msg(aid, 42, 9302, "in", age_hours=1)
    await _seed_nudge(aid, 43, age_hours=1)

    got = await contact_guard_excludes(
        aid, outbound_hours=0, inbound_hours=None, extra_ids=[7])
    assert got == {7}, got


async def case_resolve_mass_audience_sees_nudges():
    aid = "cg_resolve"
    await _seed_account(aid)
    await _seed_nudge(aid, 51, age_hours=1)

    out = await resolve_mass_audience(
        # OF drops excludedUsers: excluded ids must also leave the include side
        aid, included_users=[50, 51], exclude_replied_hours=12)
    assert 51 in out["excluded_users"], out
    assert out["included_users"] == [50], out


class _BareListFake:

    LID = 7

    def __init__(self, existing):
        self.members = {int(x) for x in existing}
        self.added: list[int] = []
        self.removed: list[int] = []

    def get_lists(self, *, limit=20, offset=0):
        rows = [{"id": self.LID, "name": "Auto_Exclude"}]
        return {"list": rows[offset:offset + limit],
                "hasMore": offset + limit < len(rows)}

    def list_users_in(self, list_id, *, limit=20, offset=0):
        ids = sorted(self.members)
        return [{"id": i} for i in ids[offset:offset + limit]]

    def create_list(self, name):
        raise AssertionError("Auto_Exclude already exists — should not create")

    def add_user_to_list(self, lid, uid):
        self.members.add(int(uid))
        self.added.append(int(uid))

    def remove_user_from_list(self, lid, uid):
        self.members.discard(int(uid))
        self.removed.append(int(uid))


async def case_ensure_exclude_list_paginates():
    fake = _BareListFake(existing=range(1000, 1250))
    lid = await ensure_exclude_list("acc_pg", [1, 2, 3], client=fake)
    assert lid == _BareListFake.LID, lid
    assert fake.members == {1, 2, 3}, sorted(fake.members)[:6]
    assert set(fake.added) == {1, 2, 3}, fake.added
    assert len(fake.removed) == 250, len(fake.removed)


class _BigListFake(_BareListFake):

    def __init__(self, existing, refuse=()):
        super().__init__(existing)
        self.refuse = set(refuse)
        self.pages = 0

    def list_users_in(self, list_id, *, limit=20, offset=0):
        self.pages += 1
        return super().list_users_in(list_id, limit=limit, offset=offset)

    def add_user_to_list(self, lid, uid):
        if int(uid) in self.refuse:
            raise of_error(403, UNLISTABLE_403)
        super().add_user_to_list(lid, uid)


@contextlib.contextmanager
def _backstop_3():
    saved = of_paging.MAX_PAGES, aed.REFRESH_EVERY_S, aed.REFRESH_MAX_PAGES
    of_paging.MAX_PAGES = 3
    auto_exclude._ae_mirrors.clear()
    auto_exclude._ae_refreshes.clear()
    try:
        yield
    finally:
        of_paging.MAX_PAGES, aed.REFRESH_EVERY_S, aed.REFRESH_MAX_PAGES = saved
        auto_exclude._ae_mirrors.clear()
        auto_exclude._ae_refreshes.clear()


_GUARD = frozenset(range(1, 331)) | {400}
_STALE = frozenset(range(1000, 1040))


async def _warm(aid: str) -> _BigListFake:
    fake = _BigListFake((_GUARD - {7, 400}) | _STALE, refuse={7})
    await ensure_exclude_list(aid, _GUARD, client=fake)
    await auto_exclude._ae_refreshes[aid]
    fake.added.clear()
    fake.removed.clear()
    return fake


async def case_big_cold_then_refresh():
    with _backstop_3():
        fake = _BigListFake((_GUARD - {7, 400}) | _STALE, refuse={7})
        assert await ensure_exclude_list("acc_big", _GUARD, client=fake) == _BigListFake.LID
        assert fake.pages == 3, fake.pages
        assert fake.added == list(range(302, 331)) + [400], fake.added[:5]
        assert fake.removed == [], fake.removed[:5]
        m = auto_exclude._ae_mirrors["acc_big"]
        assert 7 not in m.members and _GUARD - {7} <= m.members
        await auto_exclude._ae_refreshes["acc_big"]
        assert fake.members == _GUARD - {7}, sorted(fake.members ^ (_GUARD - {7}))[:5]
        assert sorted(fake.removed) == sorted(_STALE), len(fake.removed)
        assert auto_exclude._ae_mirrors["acc_big"] is m and m.members == fake.members


async def case_big_warm_adds_only():
    with _backstop_3():
        fake = await _warm("acc_big")
        pages = fake.pages
        await ensure_exclude_list("acc_big", (_GUARD - set(range(1, 11))) | {500}, client=fake)
        assert (fake.pages, fake.added, fake.removed) == (pages, [500], []), (
            fake.pages - pages, fake.added, fake.removed)
        assert auto_exclude._ae_refreshes["acc_big"].done()


async def case_big_refresh_readds():
    with _backstop_3():
        fake = await _warm("acc_big")
        g2 = (_GUARD - set(range(1, 11))) | {500}
        dropped = {100, 101, 102}
        fake.members -= dropped
        aed.REFRESH_EVERY_S = 0.0
        await ensure_exclude_list("acc_big", g2, client=fake)
        await auto_exclude._ae_refreshes["acc_big"]
        assert fake.members == g2 - {7}, sorted(fake.members ^ (g2 - {7}))[:5]
        assert dropped <= set(fake.added) and set(range(1, 11)) - {7} <= set(fake.removed)


async def case_big_list_id_swap():
    with _backstop_3():
        fake = await _warm("acc_big")
        fake.LID, fake.members = 8, set()
        pages = fake.pages
        assert await ensure_exclude_list("acc_big", _GUARD, client=fake) == 8
        assert fake.pages == pages + 1, fake.pages - pages
        assert fake.members == _GUARD - {7}, len(fake.members)
        assert "acc_big" not in auto_exclude._ae_mirrors


async def case_big_failed_refresh_stamped():
    with _backstop_3():
        fake = await _warm("acc_big")
        m = auto_exclude._ae_mirrors["acc_big"]
        fake.members |= {2000, 2001}
        aed.REFRESH_MAX_PAGES, before = 2, m.refreshed_at
        stats = await auto_exclude._refresh_auto_exclude("acc_big", fake)
        assert stats.crawled == 200 and fake.removed == [], (stats, fake.removed)
        assert m.refreshed_at > before and auto_exclude._ae_mirrors["acc_big"] is m
        assert not aed.refresh_due(m, m.refreshed_at + 1)


async def case_big_rule_matches_pager():
    with _backstop_3():
        guard = set(range(1, 151))
        fake = _BigListFake(guard | set(range(1000, 1060)))
        await ensure_exclude_list("acc_big", guard, client=fake)
        m = auto_exclude._ae_mirrors["acc_big"]
        await auto_exclude._ae_refreshes["acc_big"]
        assert fake.members == guard and auto_exclude._ae_mirrors.get("acc_big") is m
        aed.REFRESH_EVERY_S = 0.0
        await ensure_exclude_list("acc_big", guard, client=fake)
        await auto_exclude._ae_refreshes["acc_big"]
        assert "acc_big" not in auto_exclude._ae_mirrors


async def case_big_coverage_zero():
    with _backstop_3():
        none = _BigListFake(range(2000, 2400), refuse={9})
        try:
            await ensure_exclude_list("acc_big0", {9}, client=none)
        except Exception:
            pass
        else:
            raise AssertionError("coverage 0 must raise")
        some = _BigListFake(range(2000, 2400), refuse={9})
        assert await ensure_exclude_list("acc_big1", {9, 2001}, client=some) == _BigListFake.LID
        await auto_exclude._ae_refreshes["acc_big1"]


async def case_resolve_window_hours():
    assert resolve_window_hours(None, 12) == 12.0
    assert resolve_window_hours(8, 12) == 8.0
    assert resolve_window_hours(0, 12) == 0.0
    assert resolve_window_hours(-3, 12) == 0.0
    assert resolve_window_hours("garbage", 12) == 12.0


class _ABSwapFake:
    LIST_ADD_BATCH = 500

    def __init__(self, a_members, b_members=(), *, fail_clear=False, fail_add=False, fail_remove=()):
        self.lists = {7: ("Auto_Exclude", set(a_members))}
        if b_members:
            self.lists[8] = ("Auto_Exclude_B", set(b_members))
        self.next_id = 8 if 8 not in self.lists else 9
        self.cleared: list[int] = []
        self.removed: list[tuple[int, int]] = []
        self.reads = 0
        self.fail_clear = fail_clear
        self.fail_add = fail_add
        self.fail_remove = set(fail_remove)

    def get_lists(self, *, limit=100, offset=0):
        rows = [{"id": lid, "name": name, "usersCount": len(m)} for lid, (name, m) in self.lists.items()]
        return {"list": rows[offset:offset + limit], "hasMore": offset + limit < len(rows)}

    def create_list(self, name):
        lid = self.next_id
        self.next_id += 1
        self.lists[lid] = (name, set())
        return {"id": lid, "name": name}

    def list_users_in(self, list_id, *, limit=100, offset=0):
        self.reads += 1
        ids = sorted(self.lists[int(list_id)][1])
        return [{"id": i} for i in ids[offset:offset + limit]]

    def clear_list(self, list_id):
        if self.fail_clear:
            raise TimeoutError("clear timeout")
        self.cleared.append(int(list_id))
        self.lists[int(list_id)][1].clear()

    def add_users_to_lists(self, users_by_list):
        if self.fail_add:
            raise RuntimeError("add boom")
        out = {}
        for k, uids in users_by_list.items():
            lid = int(k)
            self.lists[lid][1].update(int(u) for u in uids)
            out[k] = list(uids)
        return out

    def add_user_to_list(self, lid, uid):
        if self.fail_add:
            raise RuntimeError("add boom")
        self.lists[int(lid)][1].add(int(uid))

    def remove_user_from_list(self, lid, uid):
        if int(uid) in self.fail_remove:
            raise RuntimeError("remove 502")
        self.removed.append((int(lid), int(uid)))
        self.lists[int(lid)][1].discard(int(uid))


@contextlib.contextmanager
def _fresh_ae():
    auto_exclude._ae_active.clear()
    auto_exclude._ae_mirrors.clear()
    try:
        yield
    finally:
        auto_exclude._ae_active.clear()
        auto_exclude._ae_mirrors.clear()


async def case_reconcile_mode_table():
    assert aed.reconcile_mode(100, 49, 51, can_clear=True) == "per_user"
    assert aed.reconcile_mode(550, 50, 500, can_clear=True) == "swap"
    assert aed.reconcile_mode(551, 50, 501, can_clear=True) == "per_user"
    assert aed.reconcile_mode(5001, 5000, 1, can_clear=True) == "per_user"
    assert aed.reconcile_mode(100, 80, 20, can_clear=False) == "per_user"
    assert aed.reconcile_mode(0, 0, 0, can_clear=True) == "per_user"


async def case_mirror_cold_start_swaps_without_crawl():
    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        assert await ensure_exclude_list("acc_ab", range(1, 21), client=fake) == 8
        assert (fake.reads, fake.cleared, fake.removed) == (0, [8], [])
        assert fake.lists[7][1] == set(range(1000, 1100))
        assert fake.lists[8][1] == set(range(1, 21))
        m = auto_exclude._ae_mirrors["acc_ab"]
        assert m.list_id == 8 and m.members == set(range(1, 21))


async def case_mirror_warm_sends_never_crawl():
    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        await ensure_exclude_list("acc_warm", range(1, 101), client=fake)
        assert await ensure_exclude_list("acc_warm", range(1, 101), client=fake) == 8
        assert fake.removed == [] and fake.cleared == [8]

        assert await ensure_exclude_list("acc_warm", range(5, 110), client=fake) == 8
        assert fake.removed == [(8, u) for u in range(1, 5)] and fake.cleared == [8]
        assert fake.lists[8][1] == set(range(5, 110))
        assert auto_exclude._ae_mirrors["acc_warm"].members == set(range(5, 110))

        fake.removed.clear()
        assert await ensure_exclude_list("acc_warm", range(200, 220), client=fake) == 7
        assert fake.cleared == [8, 7] and fake.removed == []
        assert fake.lists[7][1] == set(range(200, 220))
        m = auto_exclude._ae_mirrors["acc_warm"]
        assert m.list_id == 7 and m.members == set(range(200, 220))
        assert fake.reads == 0, fake.reads


async def case_mirror_list_id_changed_swaps():
    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        await ensure_exclude_list("acc_gone", range(1, 21), client=fake)
        fake.lists[9], fake.next_id = fake.lists.pop(8), 10
        assert await ensure_exclude_list("acc_gone", range(1, 21), client=fake) == 7
        assert fake.cleared == [8, 7] and fake.lists[7][1] == set(range(1, 21))
        assert auto_exclude._ae_mirrors["acc_gone"].list_id == 7

        del fake.lists[7]
        assert await ensure_exclude_list("acc_gone", range(1, 23), client=fake) == 10
        assert fake.lists[10] == ("Auto_Exclude", set(range(1, 23))) and fake.cleared == [8, 7]
        assert auto_exclude._ae_mirrors["acc_gone"].list_id == 10 and fake.reads == 0


async def case_mirror_failed_remove_rebuilds_next_send():
    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100), fail_remove={3})
        await ensure_exclude_list("acc_rm", range(1, 21), client=fake)
        assert await ensure_exclude_list("acc_rm", range(4, 21), client=fake) == 8
        assert 3 in fake.lists[8][1] and "acc_rm" not in auto_exclude._ae_mirrors
        assert await ensure_exclude_list("acc_rm", range(1, 21), client=fake) == 7
        assert fake.cleared == [8, 7] and fake.lists[7][1] == set(range(1, 21))
        assert fake.reads == 0


async def case_mirror_mid_batch_add_error_fails_closed():
    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        await ensure_exclude_list("acc_429", range(1, 21), client=fake)
        fake.LIST_ADD_BATCH = 5
        real, calls = fake.add_users_to_lists, []

        def flaky(users_by_list):
            calls.append(users_by_list)
            if len(calls) == 2:
                raise of_error(429, "Too many requests. Please allow 1 seconds")
            return real(users_by_list)
        fake.add_users_to_lists = flaky
        try:
            await ensure_exclude_list("acc_429", range(1, 41), client=fake)
        except Exception:
            pass
        else:
            raise AssertionError("mid-batch 429 must fail the send closed")
        assert "acc_429" not in auto_exclude._ae_mirrors
        assert set(range(21, 26)) <= fake.lists[8][1]
        fake.add_users_to_lists = real
        assert await ensure_exclude_list("acc_429", range(1, 41), client=fake) == 7
        assert fake.lists[7][1] == set(range(1, 41)) and fake.reads == 0


async def case_mirror_save_active_failure_drops_mirror():
    async def boom(*a, **kw):
        raise RuntimeError("db locked")

    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        with patch.object(auto_exclude, "_save_ae_active", boom):
            try:
                await ensure_exclude_list("acc_save", range(1, 21), client=fake)
            except RuntimeError:
                pass
            else:
                raise AssertionError("save failure must raise")
        assert auto_exclude._ae_active["acc_save"] == "Auto_Exclude"
        assert "acc_save" not in auto_exclude._ae_mirrors


async def case_ab_swap_failure_keeps_active_untouched():
    auto_exclude._ae_active.clear()
    try:
        for kw in ({"fail_clear": True}, {"fail_add": True}):
            fake = _ABSwapFake(a_members=range(1000, 1100), b_members={999}, **kw)
            try:
                await ensure_exclude_list("acc_ab_fail", range(1, 21), client=fake)
            except Exception:
                pass
            else:
                raise AssertionError(f"expected failure for {kw}")
            assert auto_exclude._ae_active.get("acc_ab_fail", "Auto_Exclude") == "Auto_Exclude"
            assert fake.lists[7][1] == set(range(1000, 1100))
    finally:
        auto_exclude._ae_active.clear()


async def case_non_of_shim_with_clear_stub_uses_per_user():
    class _RefusingClearFake(_ABSwapFake):
        def clear_list(self, list_id):
            raise AssertionError("clear_list must not be called on non-OF platforms")

    for plat in ("fansly", "fanvue", "privacy"):
        fake_check = _RefusingClearFake(a_members=range(1000, 1100))
        with patch.object(accounts, "get_platform", return_value=plat):
            assert of_paging.can_clear_list(f"acc_chk_{plat}", fake_check) is False, plat

    for plat in ("fanvue", "privacy"):
        auto_exclude._ae_active.clear()
        auto_exclude._ae_mirrors.clear()
        aid = f"acc_non_of_{plat}"
        fake = _RefusingClearFake(a_members=range(1000, 1100))
        try:
            with patch.object(accounts, "get_platform", return_value=plat):
                lid = await ensure_exclude_list(aid, range(1, 21), client=fake)
            assert lid == 7, (plat, lid)
            assert fake.cleared == [], (plat, fake.cleared)
            assert 8 not in fake.lists, (plat, fake.lists.keys())
            assert fake.lists[7][1] == set(range(1, 21))
            assert len(fake.removed) == 100
        finally:
            auto_exclude._ae_active.clear()
            auto_exclude._ae_mirrors.clear()


async def case_ab_swap_survives_restart():
    aid = "acc_ab_restart"
    await _seed_account(aid)

    async def row():
        async with get_session() as s:
            r = (await s.execute(
                select(ListModel).where(ListModel.account_id == aid, ListModel.kind == auto_exclude.AUTO_EXCLUDE_KIND)
            )).scalars().one()
            return r.name, r.of_list_id, r.is_system

    with _fresh_ae():
        fake = _ABSwapFake(a_members=range(1000, 1100))
        assert await ensure_exclude_list(aid, range(1, 21), client=fake) == 8
        assert await row() == (auto_exclude.AUTO_EXCLUDE_ALT_LIST_NAME, 8, True)

        auto_exclude._ae_active.clear()
        auto_exclude._ae_mirrors.clear()
        assert await ensure_exclude_list(aid, range(1, 26), client=fake) == 7
        assert fake.cleared == [8, 7] and fake.lists[7][1] == set(range(1, 26))
        assert fake.lists[8][1] == set(range(1, 21))
        assert await row() == (auto_exclude.AUTO_EXCLUDE_LIST_NAME, 7, True)

        assert await ensure_exclude_list(aid, range(1, 30), client=fake) == 7
        assert fake.cleared == [8, 7] and fake.reads == 0


async def case_incomplete_refresh_removes_observed_keeps_mirror():
    import logging

    class _StaleCountFake:
        def __init__(self, members, *, reported_count):
            self.members = set(members)
            self.reported_count = reported_count
            self.added: list[int] = []
            self.removed: list[int] = []

        def list_users_in(self, lid, *, limit=100, offset=0):
            return [{"id": u} for u in sorted(self.members)]

        def get_list(self, lid):
            return {"id": lid, "usersCount": self.reported_count}

        def add_user_to_list(self, lid, uid):
            self.members.add(int(uid))
            self.added.append(int(uid))

        def remove_user_from_list(self, lid, uid):
            self.members.discard(int(uid))
            self.removed.append(int(uid))

    logged: list[logging.LogRecord] = []

    class _H(logging.Handler):
        def emit(self, record):
            logged.append(record)

    h = _H(level=logging.WARNING)
    auto_exclude.log.addHandler(h)
    auto_exclude._ae_mirrors.clear()
    try:
        fake = _StaleCountFake({1, 2, 3, 4, 5, 6, 7, 8}, reported_count=9)
        guard = frozenset({1, 2, 3, 4, 5, 6, 999})
        m = auto_exclude._ae_mirrors["acc_maddie"] = aed.Mirror(1330049575, {1, 2, 999}, guard, 0.0)
        stats = await auto_exclude._refresh_auto_exclude("acc_maddie", fake)
        assert stats is not None and stats.crawled == 8, stats
        assert fake.removed == [7, 8], fake.removed
        assert fake.added == [], fake.added
        assert 999 in m.members and {7, 8}.isdisjoint(m.members), m.members
        assert auto_exclude._ae_mirrors.get("acc_maddie") is m
        assert any(r.levelno == logging.WARNING and "crawl incomplete" in r.getMessage() for r in logged), logged
        assert not any(r.levelno >= logging.ERROR or "backstop" in r.getMessage() for r in logged), logged
    finally:
        auto_exclude.log.removeHandler(h)
        auto_exclude._ae_mirrors.clear()


_harness.run(
    case_outbound_and_nudgestate_union,
    case_keeps_bots_and_blacklisted,
    case_inbound_and_extra_ids,
    case_windows_off,
    case_resolve_mass_audience_sees_nudges,
    case_ensure_exclude_list_paginates,
    case_big_cold_then_refresh,
    case_big_warm_adds_only,
    case_big_refresh_readds,
    case_big_list_id_swap,
    case_big_failed_refresh_stamped,
    case_big_rule_matches_pager,
    case_big_coverage_zero,
    case_resolve_window_hours,
    case_reconcile_mode_table,
    case_mirror_cold_start_swaps_without_crawl,
    case_mirror_warm_sends_never_crawl,
    case_mirror_list_id_changed_swaps,
    case_mirror_failed_remove_rebuilds_next_send,
    case_mirror_mid_batch_add_error_fails_closed,
    case_mirror_save_active_failure_drops_mirror,
    case_ab_swap_failure_keeps_active_untouched,
    case_non_of_shim_with_clear_stub_uses_per_user,
    case_ab_swap_survives_restart,
    case_incomplete_refresh_removes_observed_keeps_mirror,
)
