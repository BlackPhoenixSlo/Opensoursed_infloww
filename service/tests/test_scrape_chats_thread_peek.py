#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

_harness.bootstrap()

import contextlib  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, update  # noqa: E402

import automation_executor as ax  # noqa: E402
import events  # noqa: E402
import messages as msg_routes  # noqa: E402
import platforms  # noqa: E402
from automations import scrape_chats  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Fan, Message, ScrapeHistory  # noqa: E402

OWN_ID = "900001"
FAN_IN, FAN_OUT, FAN_UNLISTED, FAN_NO_ID = 70001, 70002, 70003, 70004
NO_THREAD = platforms.Platform("nothread", "NoThread", "nothread_session.json", None,
                               frozenset({platforms.Lack.THREAD_PEEK}), "remote_login_nothread")


def _last(mid: int, sender: int | str, text: str) -> dict:
    return {"id": mid, "text": text, "fromUser": {"id": sender}, "createdAt": "2026-11-30T10:00:00.000Z"}


ROOMS = [
    {"withUser": {"id": FAN_IN, "username": "fan_in", "name": "Fan In"},
     "lastMessage": _last(5001, FAN_IN, "hello there")},
    {"withUser": {"id": FAN_OUT, "username": "fan_out", "name": "Fan Out"},
     "lastMessage": _last(5002, int(OWN_ID), "thanks babe")},
]


class _RoomsOnlyClient:
    user_id = OWN_ID

    def __init__(self, rooms: list[dict], *, thread_reads: bool = False):
        self.rooms = rooms
        self.thread_reads = thread_reads
        self.calls: list[str] = []

    def list_chats(self, **kw) -> dict:
        self.calls.append("list_chats")
        return {"list": self.rooms, "hasMore": False}

    def get_messages(self, chat_id, **kw) -> dict:
        self.calls.append("get_messages")
        if not self.thread_reads:
            raise AssertionError("thread read on a platform lacking THREAD_PEEK")
        return {"list": [], "hasMore": False}


@contextlib.contextmanager
def _on(platform: platforms.Platform, client: _RoomsOnlyClient):
    saved = platforms.for_account, ax._make_client, scrape_chats._PAGE_SLEEP_S
    platforms.for_account = lambda aid: platform
    ax._make_client = lambda aid: client
    scrape_chats._PAGE_SLEEP_S = 0
    try:
        yield
    finally:
        platforms.for_account, ax._make_client, scrape_chats._PAGE_SLEEP_S = saved


async def _seed(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _messages(aid: str) -> list[tuple[int, int, str, str]]:
    async with get_session() as s:
        return sorted((await s.execute(select(Message.fan_id, Message.message_id, Message.direction, Message.body)
                                       .where(Message.account_id == aid))).all())


async def _history(aid: str, fan: int) -> ScrapeHistory | None:
    async with get_session() as s:
        return await s.get(ScrapeHistory, (aid, fan))


async def case_sweep_saves_each_rooms_last_message_without_a_thread_read():
    aid = "acc_nothread_sweep"
    await _seed(aid)
    client = _RoomsOnlyClient(ROOMS)
    with _on(NO_THREAD, client):
        first = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
        assert client.calls == ["list_chats"], client.calls
        assert (first["chats_scanned"], first["chats_failed"], first["messages_inserted"]) == (2, 0, 2), first
        assert await _messages(aid) == [(FAN_IN, 5001, "in", "hello there"),
                                        (FAN_OUT, 5002, "out", "thanks babe")]
        for fan, mid in ((FAN_IN, 5001), (FAN_OUT, 5002)):
            hist = await _history(aid, fan)
            assert hist is not None and hist.last_message_id == mid, (fan, hist and hist.last_message_id)
            assert (hist.gap_after_id, hist.gap_before_id, hist.history_deferred_at) == (None, None, None)
        async with get_session() as s:
            fan_row = await s.get(Fan, (aid, FAN_IN))
        assert fan_row is not None and fan_row.of_username == "fan_in", fan_row

        client.calls.clear()
        again = await scrape_chats._automation_scrape_chats(aid, {}, run_id=2)
        peek = await scrape_chats._automation_scrape_chats(aid, {"peek_only": True}, run_id=3)
    assert client.calls == ["list_chats", "list_chats"], client.calls
    for out in (again, peek):
        assert (out["chats_scanned"], out["chats_failed"], out["messages_inserted"]) == (2, 0, 0), out
    assert len(await _messages(aid)) == 2


async def case_explicit_and_pull_scrapes_make_no_client_call_and_stamp_history():
    aid = "acc_nothread_explicit"
    await _seed(aid)
    client = _RoomsOnlyClient(ROOMS)
    with _on(NO_THREAD, client):
        out = await scrape_chats._automation_scrape_chats(aid, {"chat_ids": [FAN_UNLISTED]}, run_id=1)
        assert (out["chats_scanned"], out["chats_failed"], out["messages_inserted"]) == (1, 0, 0), out
        hist = await _history(aid, FAN_UNLISTED)
        assert hist is not None and hist.last_scrape_at is not None and hist.last_message_id is None, hist
        await scrape_chats._scrape_one_chat(aid, OWN_ID, client, FAN_IN, None,
                                            page_size=10, max_pages=1, mode="pull")
    assert client.calls == [], client.calls
    assert await _messages(aid) == []


async def case_unchanged_rooms_leave_stored_rows_alone_and_idless_never_stamp_zero():
    aid = "acc_nothread_unchanged"
    await _seed(aid)
    rooms = ROOMS + [{"withUser": {"id": FAN_NO_ID, "username": "fan_noid"},
                      "lastMessage": {"text": "no id", "fromUser": {"id": FAN_NO_ID}}}]
    client = _RoomsOnlyClient(rooms)
    with _on(NO_THREAD, client):
        await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == 5001)
                            .values(body="marker", raw_json="{}"))
        again = await scrape_chats._automation_scrape_chats(aid, {}, run_id=2)
    assert client.calls == ["list_chats", "list_chats"], client.calls
    assert (again["chats_failed"], again["messages_inserted"], again["messages_seen"]) == (0, 0, 2), again
    async with get_session() as s:
        row = (await s.execute(select(Message.body, Message.raw_json).where(
            Message.account_id == aid, Message.message_id == 5001))).one()
    assert tuple(row) == ("marker", "{}"), row
    hist = await _history(aid, FAN_NO_ID)
    assert hist is not None and hist.last_message_id is None, hist and hist.last_message_id


async def _seed_history(aid: str, fan: int, last_id: int) -> None:
    async with get_session() as s:
        s.add(ScrapeHistory(account_id=aid, fan_id=fan, last_message_id=last_id, gap_after_id=10,
                            gap_before_id=4000, last_scrape_at=datetime(2026, 11, 1),
                            history_deferred_at=datetime(2026, 11, 1)))


async def case_stored_gap_and_deferral_clear_without_a_thread_read():
    aid = "acc_nothread_gap"
    await _seed(aid)
    await _seed_history(aid, FAN_IN, 5001)
    await _seed_history(aid, FAN_OUT, 4500)
    await _seed_history(aid, FAN_UNLISTED, 4500)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=FAN_IN, message_id=5001, direction="in", body="stored",
                      created_at=datetime(2026, 11, 1)))
    client = _RoomsOnlyClient(ROOMS)
    with _on(NO_THREAD, client):
        out = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
        await scrape_chats._scrape_one_chat(aid, OWN_ID, client, FAN_UNLISTED, None,
                                            page_size=10, max_pages=1, mode="pull")
    assert client.calls == ["list_chats"], client.calls
    assert (out["chats_failed"], out["messages_inserted"]) == (0, 1), out
    for fan, want_last in ((FAN_IN, 5001), (FAN_OUT, 5002), (FAN_UNLISTED, 4500)):
        hist = await _history(aid, fan)
        got = (hist.last_message_id, hist.gap_after_id, hist.gap_before_id, hist.history_deferred_at)
        assert got == (want_last, None, None, None), (fan, got)


async def case_room_head_below_the_stored_cursor_still_lands_once():
    aid = "acc_nothread_unordered"
    await _seed(aid)
    async with get_session() as s:
        s.add(ScrapeHistory(account_id=aid, fan_id=FAN_IN, last_message_id=9000, last_scrape_at=datetime(2026, 11, 1)))
        s.add(Chat(account_id=aid, fan_id=FAN_IN, last_message_id=9000, last_message_preview="older"))
    client = _RoomsOnlyClient(ROOMS[:1])
    with _on(NO_THREAD, client):
        first = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == 5001)
                            .values(body="marker"))
        again = await scrape_chats._automation_scrape_chats(aid, {}, run_id=2)
    assert client.calls == ["list_chats", "list_chats"], client.calls
    assert (first["messages_inserted"], again["messages_inserted"], again["messages_seen"]) == (1, 0, 1), (first, again)
    assert await _messages(aid) == [(FAN_IN, 5001, "in", "marker")]
    async with get_session() as s:
        chat = await s.get(Chat, (aid, FAN_IN))
    assert (chat.last_message_id, chat.last_message_preview) == (5001, "hello there"), chat
    assert (await _history(aid, FAN_IN)).last_message_id == 5001


async def case_stored_head_refreshes_an_older_preview_but_never_a_newer_one():
    aid = "acc_nothread_stored_head"
    await _seed(aid)
    async with get_session() as s:
        for fan, mid, at, preview in ((FAN_IN, 5001, datetime(2026, 11, 29), "older"),
                                      (FAN_OUT, 5002, datetime(2026, 12, 1), "newer")):
            s.add(ScrapeHistory(account_id=aid, fan_id=fan, last_message_id=9000,
                                last_scrape_at=datetime(2026, 11, 1)))
            s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction="in", body="pump",
                          created_at=datetime(2026, 11, 30, 10)))
            s.add(Chat(account_id=aid, fan_id=fan, last_message_id=9000, last_message_at=at,
                       last_message_preview=preview))
    client = _RoomsOnlyClient(ROOMS)
    with _on(NO_THREAD, client):
        out = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
    assert (out["chats_failed"], out["messages_inserted"]) == (0, 0), out
    assert [m[3] for m in await _messages(aid)] == ["pump", "pump"]
    async with get_session() as s:
        got = [(c.last_message_id, c.last_message_preview)
               for c in (await s.get(Chat, (aid, FAN_IN)), await s.get(Chat, (aid, FAN_OUT)))]
    assert got == [(5001, "hello there"), (9000, "newer")], got



async def case_undated_head_never_overwrites_a_stored_chat_row():
    aid = "acc_nothread_undated_head"
    await _seed(aid)
    async with get_session() as s:
        s.add(Chat(account_id=aid, fan_id=FAN_IN, last_message_id=9000,
                   last_message_at=datetime(2026, 12, 1), last_message_preview="kept"))
    async with get_session() as s:
        await scrape_chats._upsert_chat_and_history(
            s, aid, FAN_IN, snapshot=(None, None), newest_id=5001, newest_text="undated",
            newest_at=None, head=True)
    async with get_session() as s:
        c = await s.get(Chat, (aid, FAN_IN))
        got = (c.last_message_id, c.last_message_preview)
    assert got == (9000, "kept"), got


async def case_undated_head_with_no_stored_row_still_inserts_the_chat():
    aid = "acc_nothread_undated_new"
    await _seed(aid)
    async with get_session() as s:
        await scrape_chats._upsert_chat_and_history(
            s, aid, FAN_IN, snapshot=(None, None), newest_id=5001, newest_text="undated",
            newest_at=None, head=True)
    async with get_session() as s:
        c = await s.get(Chat, (aid, FAN_IN))
        got = (c.last_message_id, c.last_message_at, c.last_message_preview) if c else None
    assert got == (5001, None, "undated"), got


async def case_rescrape_now_keeps_the_unknown_platform_reason():
    saved = platforms.for_account, msg_routes.assert_account_owned
    platforms.for_account = lambda aid: platforms.UnknownPlatform("myspace")
    msg_routes.assert_account_owned = lambda aid: None
    try:
        out = await msg_routes.rescrape_chat_now("acc_unknown_rescrape", FAN_IN)
    finally:
        platforms.for_account, msg_routes.assert_account_owned = saved
    assert (out["ok"], out["status"], out["error"]) == (False, "partial", "platform_unknown:myspace"), out


async def case_rescrape_now_refuses_before_building_a_client():
    def no_client(aid):
        raise AssertionError("client built for a refused rescrape")

    saved = platforms.for_account, ax._make_client, msg_routes.assert_account_owned
    platforms.for_account = lambda aid: NO_THREAD
    ax._make_client = no_client
    msg_routes.assert_account_owned = lambda aid: None
    try:
        await msg_routes.rescrape_chat_now("acc_nothread_rescrape", FAN_IN)
    except HTTPException as e:
        assert e.status_code == 501, e.status_code
    else:
        raise AssertionError("rescrape-now ran on a platform lacking THREAD_PEEK")
    finally:
        platforms.for_account, ax._make_client, msg_routes.assert_account_owned = saved
    assert not msg_routes._full_pulls, msg_routes._full_pulls


async def case_onlyfans_sweep_still_reads_threads():
    aid = "acc_of_control"
    await _seed(aid)
    client = _RoomsOnlyClient(ROOMS, thread_reads=True)
    with _on(platforms.ONLYFANS, client):
        out = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
    assert client.calls.count("get_messages") >= 2, client.calls
    assert out["chats_failed"] == 0, out


async def case_onlyfans_sweep_skips_unchanged_and_heals_edited_or_stale():
    from datetime import timedelta
    aid = "acc_of_skip_unchanged"
    await _seed(aid)
    now = datetime.utcnow()
    recent = now - timedelta(minutes=30)
    stale = now - timedelta(hours=7)
    rooms = [
        {"withUser": {"id": 81001, "username": "f1"}, "isMutedNotifications": False, "lastMessage": _last(101, 81001, "same")},
        {"withUser": {"id": 81002, "username": "f2"}, "isMutedNotifications": False, "lastMessage": _last(202, 81002, "new msg")},
        {"withUser": {"id": 81003, "username": "f3"}, "isMutedNotifications": False, "lastMessage": _last(301, 81003, "edited text")},
        {"withUser": {"id": 81004, "username": "f4"}, "isMutedNotifications": False, "lastMessage": _last(401, 81004, "old heal")},
        {"withUser": {"id": 81005, "username": "f5"}, "isMutedNotifications": True, "lastMessage": _last(501, 81005, "muted flip")},
    ]
    async with get_session() as s:
        s.add_all([
            Fan(account_id=aid, fan_id=81001, of_username="f1", is_muted=False),
            Fan(account_id=aid, fan_id=81002, of_username="f2", is_muted=False),
            Fan(account_id=aid, fan_id=81003, of_username="f3", is_muted=False),
            Fan(account_id=aid, fan_id=81004, of_username="f4", is_muted=False),
            Fan(account_id=aid, fan_id=81005, of_username="f5", is_muted=False),
            ScrapeHistory(account_id=aid, fan_id=81001, last_message_id=101, last_message_text="same", last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=81002, last_message_id=201, last_message_text="old", last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=81003, last_message_id=301, last_message_text="orig text", last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=81004, last_message_id=401, last_message_text="old heal", last_scrape_at=stale),
            ScrapeHistory(account_id=aid, fan_id=81005, last_message_id=501, last_message_text="muted flip", last_scrape_at=recent),
        ])
        await s.commit()

    fetched: list[int] = []

    class _TrackClient(_RoomsOnlyClient):
        def get_messages(self, chat_id, **kw) -> dict:
            fetched.append(int(chat_id))
            return super().get_messages(chat_id, **kw)

    client = _TrackClient(rooms, thread_reads=True)
    with _on(platforms.ONLYFANS, client):
        out = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
    assert out["chats_skipped"] == 1 and out["chats_scanned"] == 5, out
    assert sorted(fetched) == [81002, 81003, 81004, 81005], fetched
    h1 = await _history(aid, 81001)
    assert h1 is not None and h1.last_scrape_at == recent, "skip must not advance last_scrape_at"
    h4 = await _history(aid, 81004)
    assert h4 is not None and h4.last_scrape_at > stale, "stale chat healed and stamped"
    async with get_session() as s:
        f5 = await s.get(Fan, (aid, 81005))
    assert f5 is not None and f5.is_muted is True, f5


async def case_catch_up_scrape_never_replays_a_message_as_live():
    async def replayed(aid: str, fan: int, thread: list[dict], *, held: int, last_seen: int | None = None) -> list[dict]:
        await _seed(aid)
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fan, message_id=held, direction="in", body="held", created_at=datetime(2026, 11, 30)))
            if last_seen is not None:
                s.add(ScrapeHistory(account_id=aid, fan_id=fan, last_message_id=last_seen, last_scrape_at=datetime(2026, 11, 30)))

        class _Thread(_RoomsOnlyClient):
            def get_messages(self, chat_id, **kw) -> dict:
                return {"list": thread, "hasMore": False}

        sent: list[dict] = []
        real, events._fanout = events._fanout, lambda f, **_kw: sent.append(f) or 1
        try:
            with _on(platforms.ONLYFANS, _Thread([], thread_reads=True)):
                await scrape_chats._automation_scrape_chats(
                    aid, {"fan_ids": [fan], "source": "open_catchup", "peek_only": True}, run_id=1)
        finally:
            events._fanout = real
        async with get_session() as s:
            saved = set((await s.execute(select(Message.message_id).where(Message.account_id == aid))).scalars())
        assert {m["id"] for m in thread} <= saved, saved
        return [f for f in sent if "api2_chat_message" in f]

    answered = [_last(12, OWN_ID, "answered on OF"), _last(11, 82001, "missed"), _last(10, 82001, "held")]
    assert await replayed("acc_gap_answered", 82001, answered, held=10, last_seen=10) == []
    history = [_last(i, 82002, f"old {i}") for i in range(30, 9, -1)]
    assert await replayed("acc_gap_history", 82002, history, held=10) == []
    mass = [{**_last(11, OWN_ID, "mass copy"), "isFromQueue": True}, _last(10, 82003, "held")]
    assert await replayed("acc_gap_mass", 82003, mass, held=10, last_seen=10) == []


def case_unchanged_heal_knob_falls_back_to_default_on_a_bad_value():
    import os
    saved = os.environ.get("SCRAPE_UNCHANGED_HEAL_S")
    try:
        for raw, want in (("", 6 * 3600.0), ("nan", 6 * 3600.0), ("inf", 6 * 3600.0), ("-5", 6 * 3600.0),
                          ("junk", 6 * 3600.0), ("0", 0.0), ("120", 120.0)):
            os.environ["SCRAPE_UNCHANGED_HEAL_S"] = raw
            assert scrape_chats._unchanged_heal_s() == want, (raw, scrape_chats._unchanged_heal_s())
    finally:
        if saved is None:
            os.environ.pop("SCRAPE_UNCHANGED_HEAL_S", None)
        else:
            os.environ["SCRAPE_UNCHANGED_HEAL_S"] = saved


async def case_list_chats_page_persists_performers_for_unchanged_and_empty_chats():
    from sqlalchemy import event
    from db.engine import engine

    aid = "820000"
    await _seed(aid)
    recent = datetime.utcnow()
    old_ts = datetime(2026, 1, 1, 0, 0, 0)
    pages = [
        [
            {"withUser": {"id": 820000, "username": "self_p", "isPerformer": True},
             "isMutedNotifications": False, "lastMessage": _last(600, 820000, "same")},
            {"withUser": {"id": 82001, "username": "unchanged_p", "isPerformer": True},
             "isMutedNotifications": False, "lastMessage": _last(601, 82001, "same")},
            {"withUser": {"id": 82003, "username": "known_p", "isPerformer": True},
             "isMutedNotifications": False, "lastMessage": _last(603, 82003, "same")},
        ],
        [
            {"withUser": {"id": 82002, "username": "empty_p", "isPerformer": True},
             "isMutedNotifications": False, "lastMessage": _last(602, 82002, "new")},
            {"withUser": {"id": 82004, "username": "keep_true", "isPerformer": False},
             "isMutedNotifications": False, "lastMessage": _last(604, 82004, "same")},
            {"withUser": {"id": 82005, "username": "missing_p", "isPerformer": True},
             "isMutedNotifications": False, "lastMessage": _last(605, 82005, "new")},
        ],
    ]
    async with get_session() as s:
        s.add_all([
            Fan(account_id=aid, fan_id=820000, of_username="self_p", is_muted=False, is_performer=False,
                updated_at=old_ts),
            Fan(account_id=aid, fan_id=82001, of_username="unchanged_p", is_muted=False, is_performer=False),
            Fan(account_id=aid, fan_id=82002, of_username="empty_p", is_muted=False, is_performer=False),
            Fan(account_id=aid, fan_id=82003, of_username="known_p", is_muted=False, is_performer=True,
                updated_at=old_ts),
            Fan(account_id=aid, fan_id=82004, of_username="keep_true", is_muted=False, is_performer=True,
                updated_at=old_ts),
            ScrapeHistory(account_id=aid, fan_id=820000, last_message_id=600, last_message_text="same",
                          last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=82001, last_message_id=601, last_message_text="same",
                          last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=82002, last_message_id=500, last_message_text="old",
                          last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=82003, last_message_id=603, last_message_text="same",
                          last_scrape_at=recent),
            ScrapeHistory(account_id=aid, fan_id=82004, last_message_id=604, last_message_text="same",
                          last_scrape_at=recent),
        ])
        await s.commit()

    class _PagedRoomsClient(_RoomsOnlyClient):
        def __init__(self, page_list: list[list[dict]]):
            super().__init__([], thread_reads=True)
            self._pages = page_list
            self._idx = 0

        def list_chats(self, **kw) -> dict:
            self.calls.append("list_chats")
            if self._idx >= len(self._pages):
                return {"list": [], "hasMore": False}
            batch = self._pages[self._idx]
            self._idx += 1
            return {"list": batch, "hasMore": self._idx < len(self._pages)}

    fan_writes: list[str] = []

    def _on_sql(_conn, _cursor, stmt, *_a):
        head = stmt.lstrip().upper()
        if head.startswith(("UPDATE FANS", "INSERT INTO FANS")):
            fan_writes.append(stmt)

    client1 = _PagedRoomsClient(pages)
    event.listen(engine.sync_engine, "before_cursor_execute", _on_sql)
    try:
        with _on(platforms.ONLYFANS, client1):
            out = await scrape_chats._automation_scrape_chats(aid, {}, run_id=1)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_sql)
    assert out["chats_skipped"] == 4 and out["chats_scanned"] == 6, out
    assert len(fan_writes) == 1, fan_writes
    async with get_session() as s:
        f0 = await s.get(Fan, (aid, 820000))
        f1 = await s.get(Fan, (aid, 82001))
        f2 = await s.get(Fan, (aid, 82002))
        f3 = await s.get(Fan, (aid, 82003))
        f4 = await s.get(Fan, (aid, 82004))
        f5 = await s.get(Fan, (aid, 82005))
    assert f0 is not None and f0.is_performer is False and f0.updated_at == old_ts, (f0, f0.updated_at)
    assert f1 is not None and f1.is_performer is True, f1
    assert f2 is not None and f2.is_performer is True, f2
    assert f3 is not None and f3.is_performer is True and f3.updated_at == old_ts, (f3, f3.updated_at)
    assert f4 is not None and f4.is_performer is True and f4.updated_at == old_ts, (f4, f4.updated_at)
    assert f5 is None, f5

    fan_writes.clear()
    client2 = _PagedRoomsClient(pages)
    event.listen(engine.sync_engine, "before_cursor_execute", _on_sql)
    try:
        with _on(platforms.ONLYFANS, client2):
            await scrape_chats._automation_scrape_chats(aid, {}, run_id=2)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _on_sql)
    assert fan_writes == [], fan_writes


_harness.run()
