#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402

os.environ["SHARED_REFRESHER"] = "0"
_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from collections import Counter  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import anyio.from_thread  # noqa: E402
from sqlalchemy import delete, event as sa_event, select, text  # noqa: E402
from sqlalchemy.exc import TimeoutError as DbTimeout  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import agency_context  # noqa: E402
import fans  # noqa: E402
import messages  # noqa: E402
import permission_cache  # noqa: E402
import read_cache  # noqa: E402
import relay_cache  # noqa: E402
import server  # noqa: E402
import screens_api  # noqa: E402
import split_inbox  # noqa: E402
from automations import _customs, _skiplist, lifecycle_messages  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountAiConfig, Chat, ChatterAccountAccess, Fan, Message, SkipList, SubscriberCrawl,
    SubscriberSnapshot, UserAccount, UserSetting,
)

IDS = fx.seed_two_agencies()
AIDS = [IDS["creator_a"], *(f"10002{i:02d}" for i in range(5))]
NOW = datetime.utcnow().replace(microsecond=0)


def _fans(aid: str) -> list[int]:
    return [int(aid) * 100 + i for i in range(4)]


async def _seed() -> None:
    async with get_session() as s:
        for aid in AIDS[1:]:
            s.add(Account(id=aid, nickname=aid, color="#aaaaaa"))
    async with get_session() as s:
        for aid in AIDS[1:]:
            s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=aid))
        for aid in AIDS:
            owed, off, muted, _ = _fans(aid)
            s.add(SkipList(account_id=aid, fan_id=muted, reason=_skiplist.OF_RESTRICTED_REASON, added_at=NOW))
            s.add(Fan(account_id=aid, fan_id=owed, of_username=f"u{owed}", of_display_name=f"Fan {owed}",
                      customs_owed_at=NOW))
            s.add(SubscriberCrawl(account_id=aid, crawled_at=NOW))
            s.add(SubscriberSnapshot(account_id=aid, fan_id=off, renew_on=False,
                                     expired_at=NOW + timedelta(days=5), seen_at=NOW))


asyncio.run(_seed())
for aid in AIDS:
    d = account_registry.ACCOUNTS_DIR / aid
    d.mkdir(exist_ok=True)
    account_registry.upsert_account(aid, nickname=f"n{aid}")
    (d / "latest.json").write_text(json.dumps({"session": "s.json"}))

_LOOP = contextlib.ExitStack()
PORTAL = _LOOP.enter_context(anyio.from_thread.start_blocking_portal())


def _one_loop(client):
    client.portal = PORTAL
    return client


OWNER = _one_loop(fx.login_owner("agency_a_owner"))
CHATTER = _one_loop(fx.login_chatter("chatter_a"))


_TROUBLE: dict = {}


class FakeOF:
    def __init__(self, aid: str) -> None:
        self.user_id = aid

    def notifications_count(self):
        return {"all": 1}

    def list_chats(self, **_kw):
        if (trouble := _TROUBLE.get(self.user_id)) is not None:
            trouble()
        return {"hasMore": False, "list": [
            {"withUser": {"id": f}, "unreadMessagesCount": 0,
             "lastMessage": {"id": f * 10, "text": "hi", "fromUser": {"id": f},
                             "createdAt": "2026-12-01T00:00:00+00:00"}} for f in _fans(self.user_id)]}


server._load_client = FakeOF
_sql: list[tuple[str, object]] = []
_BIG = "fans|messages|chats|subscriber_snapshot|chatter_account_access|employees|account_ai_config|user_settings"


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    _sql.append((re.sub(r"\s+", " ", statement).strip(), params))


def _selects(table: str = "") -> list[str]:
    return [q for q, _ in _sql if q.startswith("SELECT") and f" {table}" in q]


def _is_reconcile(q: str) -> bool:
    return " messages" in q or " chats" in q


def _forget_of() -> None:
    relay_cache._cache.clear()
    relay_cache._held.clear()
    _forget_screens()


def _forget_screens() -> None:
    for memo in (screens_api._SHARED, screens_api._LAST, screens_api._EXPIRED_INBOX):
        memo.clear()


def _forget_reads() -> None:
    permission_cache.invalidate()
    read_cache.invalidate_all()


def _inbox(client, aids, **params) -> dict[tuple[str, str], dict]:
    _forget_screens()
    r = client.get("/admin/screens/inbox", params={"accounts": ",".join(aids), **params})
    assert r.status_code == 200, r.text
    return {(a["accountId"], a["read"]): a for a in r.json()["answers"]}


def _on_loop(fn):
    return PORTAL.call(fn)


def _settled_inbox(client) -> None:
    _forget_of()
    _inbox(client, AIDS)
    time.sleep(0.5)


def _strip(answer: dict) -> dict:
    return {k: v for k, v in answer.items() if k in ("read", "accountId", "status", "body", "detail")}


def case_inbox_reads_do_not_grow_with_creators():
    for who, client in (("owner", OWNER), ("chatter", CHATTER)):
        _settled_inbox(client)
        counts = {}
        for n in (1, 6):
            _forget_reads()
            _sql.clear()
            got = _inbox(client, AIDS[:n])
            asked = [re.sub(r"\(\?(, \?)*\)", "(?)", q.split(" UNION ALL ")[0]) for q in _selects()
                     if not _is_reconcile(q)]
            counts[n] = Counter(re.sub(r", \d+ AS part", "", q) for q in asked)
            assert all("body" in got[(aid, "chats")] for aid in AIDS[:n]), got
            if who == "chatter":
                mirrors = [q for q in _selects("employees") if " chatters" not in q]
                assert not mirrors, (n, mirrors)
        grown = {q[:160]: c for q, c in counts[6].items() if c > 2}
        assert not grown and counts[6].total() <= 20, (who, counts[1].total(), counts[6].total(), grown)
        _sql.clear()
        warm = _inbox(client, AIDS)
        reads = [q for q in _selects() if not _is_reconcile(q)]
        assert len(reads) <= 3, (who, reads)
        for aid in AIDS:
            alone = _inbox(client, [aid])
            for read in ("chats", "splitInbox"):
                assert _strip(alone[(aid, read)]) == _strip(warm[(aid, read)]), (who, aid, read)


def case_each_creator_gets_its_own_rows_from_one_statement():
    async def _go():
        cases = {
            "fans": (lambda aid: _customs.owed_fan_ids(aid), lambda aid: {_fans(aid)[0]}, 1),
            "skip_list": (lambda aid: _skiplist.load_of_restricted_ids(aid), lambda aid: {_fans(aid)[2]}, 1),
            "subscriber_": (lambda aid: lifecycle_messages.renew_off_fan_ids(aid, _fans(aid), NOW),
                            lambda aid: {_fans(aid)[1]}, 2),
            "fans ": (lambda aid: fans.load_fan_identities(aid, set(_fans(aid))),
                      lambda aid: {_fans(aid)[0]: {"id": _fans(aid)[0], "name": f"Fan {_fans(aid)[0]}",
                                                   "username": f"u{_fans(aid)[0]}", "avatar": None,
                                                   "customNickname": None}}, 1),
        }
        for table, (read, want, most) in cases.items():
            read_cache.invalidate_all()
            _sql.clear()
            got = await asyncio.gather(*(read(aid) for aid in AIDS))
            assert got == [want(aid) for aid in AIDS], (table, got)
            mine = [q for q in _selects(table) if not _is_reconcile(q)]
            assert len(mine) == most, (table, mine)
    _on_loop(_go)


def case_unchanged_chats_are_checked_in_two_statements():
    async def _go():
        async with get_session() as s:
            await s.execute(delete(Chat))
            await s.execute(delete(Message))
            for aid in AIDS:
                for fid in _fans(aid):
                    s.add(Chat(account_id=aid, fan_id=fid, unread_count=0, last_message_id=fid * 10))
                    if aid != AIDS[2] or fid != _fans(aid)[3]:
                        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10, direction="in", body="hi",
                                      created_at=NOW))
            (await s.execute(select(Chat).where(Chat.account_id == AIDS[1], Chat.fan_id == _fans(AIDS[1])[0]))
             ).scalar_one().unread_count = 3

        def _dirty(aid):
            of_chats = FakeOF(aid).list_chats()["list"]
            return of_chats, [(f, i, messages._ChatFp(**_fp(aid, c))) for i, (f, c) in enumerate(zip(_fans(aid), of_chats))]

        def _fp(_aid, c):
            fid = c["withUser"]["id"]
            known = {"unread": 0, "lm_id": fid * 10, "from_id": fid, "head": None}
            return {f: known.get(f) for f in messages._ChatFp._fields}

        _sql.clear()
        got = await asyncio.gather(*(messages._filter_unchanged_reconcile(aid, *_dirty(aid), None, False) for aid in AIDS))
        assert [len(w) for w, _, _ in got] == [0, 4, 1, 0, 0, 0], got
        assert [len(u) for _, _, u in got] == [4, 0, 3, 4, 4, 4], got
        assert (len(_selects("chats")), len(_selects("messages"))) == (1, 1), _selects()
    _on_loop(_go)


def case_split_config_is_one_live_statement():
    other = IDS["agency_b_owner"]
    shared, own, bare, agreed = AIDS[1], AIDS[2], AIDS[3], AIDS[4]

    async def _setup(on: bool):
        async with get_session() as s:
            await s.execute(delete(AccountAiConfig))
            await s.execute(delete(UserSetting).where(UserSetting.tab == split_inbox.DEFAULT_TAB))
            await s.execute(delete(UserAccount).where(UserAccount.user_id == other, UserAccount.account_id.in_(AIDS)))
            if on:
                s.add(AccountAiConfig(account_id=own, utc_offset=0, split_inbox_json='{"group_count": 4}'))
                s.add(AccountAiConfig(account_id=bare, utc_offset=0, split_inbox_json=None))
                s.add(UserSetting(user_id=IDS["agency_a_owner"], tab=split_inbox.DEFAULT_TAB,
                                  config_json='{"group_count": 3}'))
                s.add(UserSetting(user_id=other, tab=split_inbox.DEFAULT_TAB, config_json='{"group_count": 5}'))
                s.add(UserAccount(user_id=other, account_id=shared))

    async def _resolve():
        async with get_session() as s:
            return await split_inbox.resolve(s, AIDS)

    _on_loop(lambda: _setup(True))
    try:
        got = {aid: (cfg["group_count"], inherited) for aid, (cfg, inherited) in _on_loop(_resolve).items()}
        assert got[own] == (4, False) and got[bare] == got[agreed] == (3, True), got
        assert got[shared] == (split_inbox.DEFAULT_GROUP_COUNT, True), got
        inbox = _inbox(OWNER, AIDS)
        for aid in AIDS:
            _sql.clear()
            r = OWNER.get("/admin/split-inbox", params={"account_id": aid})
            assert len([q for q in _selects() if "account_ai_config" in q or "user_settings" in q]) == 1, _selects()
            assert r.json()["config"]["group_count"] == got[aid][0], r.text
            assert inbox[(aid, "splitInbox")]["body"] == r.json(), aid
    finally:
        _on_loop(lambda: _setup(False))


def case_revoked_creator_is_refused_at_once():
    assert all("body" in a for a in _inbox(CHATTER, AIDS).values())
    grant = {"chatter_id": IDS["chatter_a"], "user_id": IDS["agency_a_owner"]}

    async def _restrict():
        async with get_session() as s:
            s.add(ChatterAccountAccess(**grant, account_id=AIDS[0]))

    async def _lift():
        async with get_session() as s:
            await s.execute(delete(ChatterAccountAccess).where(ChatterAccountAccess.chatter_id == grant["chatter_id"]))

    run_screen = screens_api.run_screen

    async def _revoked_mid_request(*a, **kw):
        await _restrict()
        return await run_screen(*a, **kw)

    for during in (False, True):
        try:
            if during:
                _forget_reads()
                screens_api.run_screen = _revoked_mid_request
            else:
                _on_loop(_restrict)
            got = _inbox(CHATTER, AIDS)
            assert "body" in got[(AIDS[0], "chats")], got[(AIDS[0], "chats")]
            leaked = [(aid, read) for aid in AIDS[1:] for read in ("chats", "splitInbox")
                      if "body" in got.get((aid, read), {})]
            assert not leaked, (during, leaked)
        finally:
            screens_api.run_screen = run_screen
            _on_loop(_lift)
    assert all("body" in a for a in _inbox(CHATTER, AIDS).values())


def case_failed_permission_batch_falls_back_to_single_checks():
    real = agency_context._allowed_holders

    async def _broken(s, cid, owners, ids):
        if len(ids) > 1:
            raise RuntimeError("batch down")
        return await real(s, cid, owners, ids)

    _forget_reads()
    agency_context._allowed_holders = _broken
    try:
        assert all("body" in a for a in _inbox(CHATTER, AIDS).values())
    finally:
        agency_context._allowed_holders = real


def case_one_creators_of_trouble_stays_its_own():
    good = _inbox(OWNER, AIDS)
    bad = AIDS[2]

    def _boom():
        raise RuntimeError("OF down")

    for trouble, params in ((_boom, {}), (lambda: time.sleep(2.0), {"deadline_ms": 800})):
        _forget_of()
        _TROUBLE[bad] = trouble
        try:
            got = _inbox(OWNER, AIDS, **params)
        finally:
            _TROUBLE.clear()
        assert "body" not in got[(bad, "chats")], got[(bad, "chats")]
        for aid in AIDS:
            if aid != bad:
                assert got[(aid, "chats")].get("body", {}).get("list") == good[(aid, "chats")]["body"]["list"], aid
    time.sleep(1.5)


def case_shared_read_isolates_failure_cancel_and_stays_fresh():
    import read_batch

    def _owed(aid):
        return select(Fan.fan_id).where(Fan.account_id == aid, Fan.customs_owed_at.is_not(None))

    async def _go():
        bad = select(Fan.fan_id).where(text("no_such_column = 1"))
        got = await asyncio.gather(read_batch.rows("t", _owed(AIDS[0])), read_batch.rows("t", bad),
                                   read_batch.rows("t", _owed(AIDS[1])), return_exceptions=True)
        assert got[0] == [(_fans(AIDS[0])[0],)] and got[2] == [(_fans(AIDS[1])[0],)], got
        assert isinstance(got[1], Exception), got

        real, tries = read_batch._read, []

        async def _no_connection(stmts):
            tries.append(len(stmts))
            raise DbTimeout("pool full")

        read_batch._read = _no_connection
        try:
            got = await asyncio.gather(*(read_batch.rows("t", _owed(aid)) for aid in AIDS), return_exceptions=True)
        finally:
            read_batch._read = real
        assert tries == [6] and all(isinstance(g, DbTimeout) for g in got), (tries, got)

        first = asyncio.ensure_future(read_batch.rows("t", _owed(AIDS[0])))
        second = asyncio.ensure_future(read_batch.rows("t", _owed(AIDS[1])))
        await asyncio.sleep(0)
        first.cancel()
        assert await second == [(_fans(AIDS[1])[0],)]

        started, go = asyncio.Event(), asyncio.Event()

        async def _held(stmts):
            out = await real(stmts)
            started.set()
            await go.wait()
            return out

        read_batch._read = _held
        try:
            early = asyncio.ensure_future(read_batch.rows("t", _owed(AIDS[0])))
            await started.wait()
            async with get_session() as s:
                (await s.get(Fan, (AIDS[0], _fans(AIDS[0])[0]))).customs_owed_at = None
            late = asyncio.ensure_future(read_batch.rows("t", _owed(AIDS[0])))
            await asyncio.sleep(0.05)
            go.set()
            assert (await early, await late) == ([(_fans(AIDS[0])[0],)], [])
        finally:
            read_batch._read = real
            async with get_session() as s:
                (await s.get(Fan, (AIDS[0], _fans(AIDS[0])[0]))).customs_owed_at = NOW
        assert not read_batch._lanes
    _on_loop(_go)


def case_shared_reads_use_the_indexes():
    _settled_inbox(CHATTER)
    _forget_reads()
    _sql.clear()
    _inbox(CHATTER, AIDS)
    CHATTER.get("/admin/split-inbox", params={"account_id": AIDS[1]})
    seen = [(q, p) for q, p in _sql if q.startswith("SELECT") and ("UNION ALL" in q or "min(" in q or "is_default" in q)]
    assert len(seen) >= 7, len(seen)

    async def _plans():
        async with engine.connect() as c:
            return [(q, [r[3] for r in (await c.exec_driver_sql(f"EXPLAIN QUERY PLAN {q}", p)).all()]) for q, p in seen]

    for q, plan in _on_loop(_plans):
        scans = [step for step in plan if re.match(rf"SCAN ({_BIG})\b", step)]
        assert not scans, (q[:200], scans)


_harness.run()
