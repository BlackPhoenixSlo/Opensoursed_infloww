#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import types  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import event_transcode_decide as td  # noqa: E402
import event_transcoder as et  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import messages  # noqa: E402
import platforms  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402
import relay_hooks  # noqa: E402
import send_ops  # noqa: E402
import sends_inflight  # noqa: E402
import unread_total_decide  # noqa: E402
from attribution import mass_placeholder_message_id, write_outbound_attribution  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Chat, Message  # noqa: E402
from transaction_ingest import _TIP_MSG_ID_BASE  # noqa: E402

_harness.make_client()
import accounts_admin_api  # noqa: E402
import server  # noqa: E402

with patch.object(_harness, "run", lambda *_a: None):
    import test_loyalfans_poll_pump as pump
    from test_loyalfans_send import Mail
import loyalfans_client  # noqa: E402
import loyalfans_poll  # noqa: E402

T0 = datetime(2026, 1, 2, 3, 4, 5)
FAN = 700001


def _iso(second: int) -> str:
    return (T0 + timedelta(seconds=second)).isoformat() + "+00:00"


def said(aid: str, mid: int, *, fan: int = FAN, replay: bool = False) -> dict:
    return {"api2_chat_message": {"id": mid, "text": f"fan {mid}", "createdAt": _iso(mid),
                                  "fromUser": {"id": fan, "name": "Fan"}},
            "__account_id": aid, **({td.REPLAY: True} if replay else {})}


def answered(aid: str, mid: int, *, fan: int = FAN, replay: bool = False) -> dict:
    return {"api2_chat_message": {"id": mid, "text": f"creator {mid}", "createdAt": _iso(mid),
                                  "chatUserId": fan, "toUser": {"id": fan}},
            "__account_id": aid, **({td.REPLAY: True} if replay else {})}


def _at(frame: dict, second: int) -> dict:
    frame["api2_chat_message"]["createdAt"] = _iso(second)
    return frame


def site_row(aid: str, mid: int, unread: int, *, fan: int = FAN, own: bool = False,
             at: str | None = None) -> dict:
    return {"id": str(fan), "withUser": {"id": fan}, "unreadMessagesCount": unread, "hasUnreadMessages": unread > 0,
            "hasUnread": unread > 0, "isMutedNotifications": False, "canSendMessage": True,
            "lastMessage": {"id": mid, "text": f"row {mid}", "createdAt": at or _iso(mid),
                            "fromUser": {"id": aid if own else fan}}}


async def _settled() -> None:
    async with asyncio.timeout(10):
        while pending := [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            await asyncio.wait(pending)


@contextlib.contextmanager
def _on(platform):
    with patch.multiple(platforms, ALL=(*platforms.ALL, platform), _BY_KEY={**platforms._BY_KEY, platform.key: platform}), \
            patch.multiple(account_registry, get_platform=lambda _aid: platform.key,
                           get_account=lambda a: {"id": a, "nickname": a}), \
            patch.object(relay_hooks, "first_per_message", lambda *_a: False):
        yield


async def _account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid, nickname=aid))


async def _send(*frames: dict) -> None:
    for f in frames:
        await et.transcode(f)
    await _settled()


async def _unread(aid: str, fan: int = FAN) -> int | None:
    async with get_session() as s:
        return (await s.execute(select(Chat.unread_count).where(
            Chat.account_id == aid, Chat.fan_id == fan))).scalar_one_or_none()


async def _rev(aid: str) -> int:
    async with get_session() as s:
        return (await s.get(Chat, (aid, FAN))).rev


async def _stored(aid: str) -> list[int]:
    async with get_session() as s:
        return list((await s.execute(select(Message.message_id).where(Message.account_id == aid))).scalars())


class _NoCalls:
    def __getattr__(self, name):
        raise AssertionError(f"the platform was called: {name}")


def _ours() -> platforms.Platform:
    backend = types.ModuleType("ours_backend")
    backend.get_client = lambda _aid: _NoCalls()
    backend.settled_before = lambda _aid: None
    return platforms.Platform("unread_is_ours_test", "Ours", "ours_session.json", backend, frozenset(platforms.Lack),
                              "remote_login_ours", open_kinds=frozenset(), unread_is_ours=True)


_aids = iter(range(92000, 93000))


@contextlib.asynccontextmanager
async def _creator():
    aid, published = str(next(_aids)), []
    await _account(aid)
    with _on(_ours()), patch.object(messages, "assert_account_owned", lambda _a: None), \
            patch.object(events, "publish", published.append):
        try:
            yield aid, published
        finally:
            await _settled()
            relay_cache.invalidate("list_chats", aid)


def _told(published: list[dict]) -> list[tuple]:
    return [(e["chat_read_changed"]["fan_id"], e["chat_read_changed"]["unread"])
            for e in published if "chat_read_changed" in e]


async def _listed(aid: str, *rows: dict) -> list[tuple]:
    out = (await read_flip.mirror_unread(aid, {"list": list(rows)}))["list"]
    return [(r["unreadMessagesCount"], r["hasUnreadMessages"], r["hasUnread"]) for r in out]


async def _counter(aid: str, n: int) -> None:
    await events.handle_event({"chat_messages": n, "__account_id": aid})
    await _settled()


def _message(aid: str, mid: int, *, own: bool = False) -> dict:
    return site_row(aid, mid, 0, own=own)["lastMessage"]


async def _refetched(aid: str, *rows: dict, **asked) -> dict:
    client = types.SimpleNamespace(user_id=aid, get_messages=lambda *_a, **_k: {"list": list(rows), "hasMore": False})
    return await _read_route(client, aid, FAN, **asked)


async def _read_route(client, aid: str, fan: int, **asked) -> dict:
    with patch.object(server, "_get_client", lambda: client), patch.object(server, "_current_aid", lambda: aid):
        return await server.get_messages(fan, **{"limit": 10, "order": "desc", "before_id": None, "refresh": False,
                                                 **asked})


async def _walked_today(aid: str) -> list:
    out: list = []

    async def step(what) -> None:
        await what
        await _settled()
        out.append(await _unread(aid))

    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 1, 2)]))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 1, 0)]))
    await step(_send(said(aid, 10)))
    await step(_send(said(aid, 10)))
    await step(_send(said(aid, 11, replay=True)))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 9, 0)], keep_newer_unread=True))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 11, 5)], keep_newer_unread=True))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 11, 1)]))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 12, 0)]))
    await step(_send(said(aid, 12)))
    await step(_send(said(aid, 13)))
    await step(events.handle_event({"chat_messages": 0, "__account_id": aid}))
    await step(_send(answered(aid, 14)))
    await step(_send(said(aid, 15), answered(aid, 14)))
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 16, 3, own=True)]))
    await step(_send(answered(aid, 16)))
    fence = await read_flip.capture(aid)
    await step(messages.reconcile_chats_from_of(aid, [site_row(aid, 16, 7, own=True)], fence))
    page = {"list": [site_row(aid, 15, 4)]}
    seen = await read_flip.mirror_unread(aid, page)
    out.append((seen is page, seen["list"][0]["unreadMessagesCount"], seen["list"][0]["hasUnread"]))
    published: list = []
    with patch.object(events, "publish", published.append):
        await step(messages.mark_chat_read(aid, FAN))
    out.append(published)
    return out


TODAY = [2, 0, 1, 1, 2, 2, 5, 1, 0, 0, 1, 1, 0, 1, 3, 3, 7]


async def case_the_other_platforms_keep_todays_numbers():
    for n, key in enumerate(("onlyfans", "fansly", "privacy", "fanvue")):
        aid = str(91000 + n)
        await _account(aid)
        with _on(platforms._BY_KEY[key]), patch.object(messages, "assert_account_owned", lambda _a: None):
            got = await _walked_today(aid)
        overlay = (False, 7, True) if key == "fanvue" else (True, 4, True)
        assert got == [*TODAY, overlay, 0, []], (key, got)


async def case_a_stored_fan_message_raises():
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        assert await _unread(aid) == 1
        await _send(said(aid, 11))
        assert await _unread(aid) == 2
        assert await _listed(aid, site_row(aid, 11, 0)) == [(2, True, True)]


async def case_the_list_stores_no_message():
    async with _creator() as (aid, _):
        rows = [site_row(aid, 10, 0)]
        await messages.reconcile_chats_from_of(aid, rows)
        assert await _stored(aid) == [] and await _unread(aid) == 0
        messages.forget_reconciled_chat("", None)
        with patch.object(messages, "_reconcile_chats", None):
            assert await messages.reconcile_chats_from_of(aid, rows) == 1, "the skipped row queued a write again"
        await _send(said(aid, 10))
        assert await _unread(aid) == 1
        answer = [site_row(aid, 11, 0, own=True)]
        await messages.reconcile_chats_from_of(aid, answer)
        messages.forget_reconciled_chat("", None)
        with patch.object(messages, "_reconcile_chats", None):
            assert await messages.reconcile_chats_from_of(aid, answer) == 1, "the skipped answer queued a write again"
        assert await _stored(aid) == [10], "the list stored the creator's own row"
    aid = str(next(_aids))
    await _account(aid)
    with _on(platforms._BY_KEY["onlyfans"]):
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 10, 0)])
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 11, 0, own=True)])
        assert await _stored(aid) == [10, 11]
        await _settled()


async def case_a_list_read_still_pairs_our_placeholder_with_the_stored_answer():
    async with _creator() as (aid, _):
        await _send(answered(aid, 11))
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=FAN, message_id=mass_placeholder_message_id(2), direction="out",
                          body="creator 11", created_at=T0 + timedelta(seconds=11)))
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 11, 0, own=True)])
        assert await _stored(aid) == [11]


async def case_a_replay_of_a_stored_message_does_not_raise_again():
    async with _creator() as (aid, _):
        await _send(said(aid, 10), said(aid, 10, replay=True))
        assert await _unread(aid) == 1
        await _send(said(aid, 11, replay=True))
        assert await _unread(aid) == 2, "a replay whose row never committed raises"


async def case_a_fan_message_older_than_the_stored_answer_does_not_raise():
    async with _creator() as (aid, _):
        await _send(answered(aid, 8), answered(aid, 11), said(aid, 10))
        assert await _unread(aid) == 0
        await _send(said(aid, 12))
        assert await _unread(aid) == 1


async def case_a_made_up_row_or_a_message_taken_back_is_no_answer():
    for mid, gone in ((mass_placeholder_message_id(1), False), (_TIP_MSG_ID_BASE + 1, False), (11, True)):
        async with _creator() as (aid, _):
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=FAN, message_id=mid, direction="out", body="no answer",
                              is_unsent=gone, created_at=T0 + timedelta(seconds=11)))
            await _send(said(aid, 10))
            assert await _unread(aid) == 1, (mid, gone)


async def case_in_the_same_second_the_higher_id_is_the_later_one():
    for first, then, n in ((said, answered, 0), (answered, said, 1)):
        async with _creator() as (aid, _):
            await _send(first(aid, 12), _at(then(aid, 13), 12))
            assert await _unread(aid) == n, (first, then)
        async with _creator() as (aid, _):
            await _send(first(aid, 12), _at(then(aid, 11), 12))
            assert await _unread(aid) == 1 - n, (first, then)
    async with _creator() as (aid, _):
        await _send(_at(answered(aid, 13), 11), answered(aid, 11), _at(said(aid, 12), 11))
        assert await _unread(aid) == 0, "the lower of two answers was taken for the newest"


async def case_a_read_row_in_the_list_clears_nothing():
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        for newer in (False, True):
            for row in (site_row(aid, 10, 0), site_row(aid, 11, 0), site_row(aid, 12, 0, own=True)):
                await messages.reconcile_chats_from_of(aid, [row], keep_newer_unread=newer)
                assert await _unread(aid) == 1, (newer, row)
        async with get_session() as s:
            assert (await s.get(Chat, (aid, FAN))).last_message_id == 12, "the preview stopped moving"
        messages.forget_reconciled_chat("", None)
        with patch.object(messages, "_reconcile_chats", None):
            assert await messages.reconcile_chats_from_of(aid, [site_row(aid, 12, 0, own=True)]) == 1, \
                "a list read that changes nothing queued a write"


async def case_an_unread_row_in_the_list_raises_nothing_and_seeds_only_a_missing_chat():
    async with _creator() as (aid, _):
        bare = {**site_row(aid, 1, 4, fan=FAN + 1), "lastMessage": None}
        for newer in (False, True):
            await messages.reconcile_chats_from_of(aid, [site_row(aid, 10, 3), bare], keep_newer_unread=newer)
            assert (await _unread(aid), await _unread(aid, FAN + 1)) == (3, 4)
            await messages.reconcile_chats_from_of(aid, [site_row(aid, 10, 5), {**bare, "unreadMessagesCount": 6}],
                                                   keep_newer_unread=newer)
            assert (await _unread(aid), await _unread(aid, FAN + 1)) == (3, 4), newer


async def case_a_list_read_between_receipt_and_commit_shows_unread():
    async with _creator() as (aid, _):
        await _send(said(aid, 9))
        await messages.mark_chat_read(aid, FAN)
        await _settled()
        gate, write = asyncio.Event(), et.of_writer.write

        async def parked(*a, **k):
            await gate.wait()
            return await write(*a, **k)

        row = {**site_row(aid, 10, 0), "withUser": {"id": str(FAN)}}
        row["lastMessage"] = {**row["lastMessage"], "id": "10", "fromUser": {"id": str(FAN)}}
        with patch.object(et.of_writer, "write", parked):
            await events.handle_event(said(aid, 10))
            await asyncio.sleep(0)
            assert await _unread(aid) == 0
            assert await _listed(aid, {**row, "unreadMessagesCount": 5}) == [(1, True, True)]
            gate.set()
            await _settled()
        assert await _unread(aid) == 1
        assert await _listed(aid, row) == [(1, True, True)]
        with patch.object(events_persist, "queued_message_ids", lambda _aid: {12, 13}):
            await _send(said(aid, 11))
            assert await _listed(aid, site_row(aid, 12, 0)) == [(2, True, True)]
            await messages.mark_chat_read(aid, FAN)
            await _settled()
            assert await _listed(aid, site_row(aid, 13, 0, own=True)) == [(0, False, False)]


async def case_open_clears_and_tells_the_browsers_without_a_call():
    async with _creator() as (aid, published):
        await _send(said(aid, 10))
        await messages.mark_chat_read(aid, FAN)
        await _settled()
        assert await _unread(aid) == 0
        assert _told(published) == [(FAN, 0)], published
        assert await _listed(aid, site_row(aid, 10, 1)) == [(0, False, False)]
        await messages.mark_chat_read(aid, FAN)
        await _settled()
        assert len(_told(published)) == 1, "an open of a read chat told the browsers again"


async def case_an_answer_on_the_site_clears_even_when_its_row_was_there():
    async with _creator() as (aid, published):
        await _send(said(aid, 10), answered(aid, 11))
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)], published
        await _send(answered(aid, 11))
        assert len(_told(published)) == 1, "an answer in a read chat told the browsers again"
        await _send(said(aid, 12))
        await _refetched(aid, _message(aid, 13, own=True), peek=True)
        await _settled()
        assert await _stored(aid) == [10, 11, 12, 13] and await _unread(aid) == 1
        await _send(answered(aid, 13, replay=True))
        assert await _unread(aid) == 1, "a replay of a stored answer cleared"
        rev = await _rev(aid)
        await _send(answered(aid, 13))
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)] * 2, published
        assert await _rev(aid) > rev


async def case_a_refetch_that_shows_the_message_clears_without_holding_the_answer():
    async with _creator() as (aid, published):
        await _send(said(aid, 10))
        gate, write = asyncio.Event(), et.of_writer.write

        async def parked(*a, **k):
            await gate.wait()
            return await write(*a, **k)

        with patch.object(et.of_writer, "write", parked):
            page = await asyncio.wait_for(_refetched(aid, _message(aid, 10), _message(aid, 9)), 10)
            assert [m["id"] for m in page["list"]] == [10, 9] and await _unread(aid) == 1
            gate.set()
            await _settled()
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)], published
        rev = await _rev(aid)
        await _refetched(aid, _message(aid, 10), _message(aid, 9))
        await _settled()
        assert await _rev(aid) == rev and len(_told(published)) == 1, "a refetch of a read chat changed something"


async def case_a_read_that_shows_the_chatter_nothing_new_clears_nothing():
    async with _creator() as (aid, published):
        await _send(said(aid, 10))
        rows = [_message(aid, 10), _message(aid, 9)]
        for what, got, asked in (("peek", rows, {"peek": True}), ("older page", rows, {"before_id": 12}),
                                 ("ascending", rows, {"order": "asc"}), ("empty page", [], {}),
                                 ("newest message missing", rows[1:], {})):
            await _refetched(aid, *got, **asked)
            await _settled()
            assert await _unread(aid) == 1 and not _told(published), (what, published)
        failing = types.SimpleNamespace(user_id=aid, get_messages=lambda *_a, **_k: 1 / 0)
        try:
            await _read_route(failing, aid, FAN)
        except Exception:
            await _settled()
        else:
            raise AssertionError("the failed read answered")
        assert await _unread(aid) == 1 and not _told(published), published


async def case_a_refetch_on_the_other_platforms_writes_no_unread():
    for n, key in enumerate(("onlyfans", "fansly", "privacy", "fanvue")):
        aid, published = str(91100 + n), []
        await _account(aid)
        with _on(platforms._BY_KEY[key]), patch.object(events, "publish", published.append):
            await _send(said(aid, 10))
            before = await _rev(aid)
            await _refetched(aid, _message(aid, 10), _message(aid, 9))
            await _settled()
            assert (await _unread(aid), await _rev(aid), published) == (1, before, []), (key, published)


async def case_an_answer_and_its_clear_are_one_write():
    async with _creator() as (aid, published):
        await _send(said(aid, 10))
        write, left = et.of_writer.write, [True]

        async def one_works(run, *a, **k):
            if not left or not left.pop():
                raise RuntimeError("disk full")
            return await write(run, *a, **k)

        with patch.object(et.of_writer, "write", one_works):
            await _send(answered(aid, 11))
        assert await _stored(aid) == [10, 11]
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)], published


async def case_an_answer_whose_clear_failed_is_not_stored_and_its_replay_clears():
    async with _creator() as (aid, published):
        await _send(said(aid, 10))
        with patch.object(et, "clear_answered", side_effect=RuntimeError("disk full")):
            await _send(answered(aid, 11))
        assert await _stored(aid) == [10] and await _unread(aid) == 1 and not _told(published)
        await _send(answered(aid, 11, replay=True))
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)], published


async def case_an_answer_older_than_the_newest_fan_message_does_not_clear():
    async with _creator() as (aid, published):
        await _send(said(aid, 12), answered(aid, 11))
        assert await _unread(aid) == 1 and not _told(published), published


async def case_counter_zero_clears_all_and_one_clears_none():
    async with _creator() as (other, _), _creator() as (aid, published):
        await _send(said(other, 10), said(aid, 10), said(aid, 11, fan=FAN + 1))
        await _counter(aid, 1)
        assert [await _unread(aid, f) for f in (FAN, FAN + 1)] == [1, 1] and not published
        rev = await _rev(aid)
        await _counter(aid, 0)
        assert [await _unread(aid, f) for f in (FAN, FAN + 1)] == [0, 0] and await _rev(aid) > rev
        assert await _unread(other) == 1
        assert _told(published) == [("all", 0)], published
        await _counter(aid, 0)
        assert len(published) == 1, "nothing changed, yet the browsers were told"


async def case_counter_zero_keeps_a_message_that_came_after_it_was_asked():
    async with _creator() as (aid, _):
        late = said(aid, 11, fan=FAN + 1)
        late["api2_chat_message"]["createdAt"] = datetime.utcnow().isoformat() + "+00:00"
        await _send(said(aid, 10), late)
        await _counter(aid, 0)
        assert [await _unread(aid, f) for f in (FAN, FAN + 1)] == [0, 1]


async def case_counter_zero_keeps_a_listed_chat_whose_message_is_newer_than_the_count():
    async with _creator() as (aid, _):
        now = datetime.utcnow().isoformat() + "+00:00"
        bare = {**site_row(aid, 1, 4, fan=FAN + 2), "lastMessage": None}
        await messages.reconcile_chats_from_of(
            aid, [site_row(aid, 10, 1), site_row(aid, 11, 1, fan=FAN + 1, at=now), bare])
        await _counter(aid, 0)
        assert [await _unread(aid, f) for f in (FAN, FAN + 1, FAN + 2)] == [0, 1, 0]


async def case_the_counters_lag_covers_its_slowest_request():
    slowest = 2 * (loyalfans_client.DEFAULT_TIMEOUT_S + loyalfans_client.REFRESH_TIMEOUT_S)
    assert read_flip.COUNTER_LAG_MS > slowest * 1000


async def case_a_fault_in_the_platform_lookup_is_not_taken_for_the_sites_unread():
    with patch.object(platforms, "for_account", side_effect=OSError("meta.json")):
        try:
            read_flip.unread_is_ours("1")
        except OSError:
            return
    raise AssertionError("the fault read as: the site keeps the unread")


async def case_unread_survives_a_restart():
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        await engine.dispose()
        messages.forget_reconciled_chat("", None)
        relay_cache.invalidate("list_chats", aid)
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 10, 0)])
        assert await _listed(aid, site_row(aid, 10, 0)) == [(1, True, True)]


async def case_badge_and_waiting_mark_equal_the_list():
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        rows = [site_row(aid, 10, 0), site_row(aid, 8, 1, fan=FAN + 1)]
        await messages.reconcile_chats_from_of(aid, rows)
        await messages.mark_chat_read(aid, FAN + 1)
        await _settled()
        window = {"list": rows, "hasMore": False, "fetched_at": read_flip.now_ms(), "asked_at": read_flip.now_ms()}
        await relay_cache.get_or_fetch("list_chats", aid, unread_total_decide.WINDOW_KEY, ttl_seconds=300,
                                       fetcher=lambda: window)
        assert await _listed(aid, *rows) == [(1, True, True), (0, False, False)]
        assert (await accounts_admin_api.fold_held_roster_window(aid, aid))["unread"] == 1
        since = (await accounts_admin_api._watch([aid], None, set()))[aid].get("waiting_since")
        assert since == unread_total_decide.created_ms(rows[0]), since


async def case_chat_detail_shows_our_unread():
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        client = types.SimpleNamespace(get_chat=lambda _c: site_row(aid, 10, 0))
        with patch.object(server, "_get_client", lambda: client), patch.object(server, "_current_aid", lambda: aid):
            assert (await server.of_get_chat(FAN))["unreadMessagesCount"] == 1
            await messages.mark_chat_read(aid, FAN)
            await _settled()
            assert (await server.of_get_chat(FAN))["unreadMessagesCount"] == 0


def _paths(w) -> list[str]:
    return [key.split("/api/", 1)[1].split("?")[0] for key in w.r.site.calls()]


ASKED = {"v2/messages", "v1/messages/unread", "v1/messages/unread/counter", "v2/messages/send-message"}


@contextlib.asynccontextmanager
async def _polling():
    try:
        async with pump._pumping() as (w, client, ticks, _hooked):
            flagged = dataclasses.replace(platforms._BY_KEY[pump.KEY], unread_is_ours=True)
            published: list[dict] = []
            account_registry.upsert_account(client.account_id, platform=pump.KEY)
            with patch.dict(platforms._BY_KEY, {pump.KEY: flagged}), \
                    patch.object(messages, "assert_account_owned", lambda _a: None), \
                    patch.object(events, "publish", published.append):
                yield types.SimpleNamespace(w=w, client=client, ticks=ticks, published=published,
                                            aid=client.account_id, fan=pump.fan(1),
                                            one=int(client.fan_alias(pump.fan(1))))
                assert not (odd := {x for x in set(_paths(w)) - ASKED if not x.startswith("v1/messages/with/")}), odd
    finally:
        await _settled()


async def _shows(p, n: int) -> None:
    async def there() -> bool:
        return not events_persist.queued_message_ids(p.aid) and await _unread(p.aid, p.one) == n
    await pump._until(there, f"unread {n}, has {await _unread(p.aid, p.one)}")


async def _handled(p) -> None:
    async def none_queued() -> bool:
        return not events_persist.queued_message_ids(p.aid)
    await pump._until(none_queued, "an empty queue")


async def _list_read(p) -> None:
    page = await asyncio.to_thread(p.client.list_chats, limit=1)
    assert await messages.reconcile_chats_from_of(p.aid, page["list"]) == 1


async def _process_ends(p) -> None:
    task = server._account_pumps[p.aid]
    server._stop_account_pump(p.aid)
    await asyncio.gather(task, return_exceptions=True)


async def case_a_chat_the_list_stored_before_the_poller_counts_each_message_once():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await _list_read(p)
        await _shows(p, 1)
        await p.ticks.tick()
        await _handled(p)
        await _shows(p, 1)
        p.w.say(p.fan, 21)
        await _list_read(p)
        await p.ticks.tick()
        await _handled(p)
        await _shows(p, 2)


async def case_the_list_first_then_the_messages_counts_each_once():
    for listed, burst, want in (((10,), (10,), 1), ((10,), (10, 11), 2), ((11,), (10, 11), 2),
                                ((10, 11), (10, 11), 2), ((9, 10), (10,), 2), ((9, 10), (10, 11), 3)):
        for at_once in (True, False):
            async with _creator() as (aid, _):
                for mid in listed:
                    await messages.reconcile_chats_from_of(aid, [site_row(aid, mid, 1)], keep_newer_unread=mid % 2 == 0)
                if at_once:
                    await _send(*(said(aid, mid) for mid in burst))
                else:
                    for mid in burst:
                        await _send(said(aid, mid))
                got = await _unread(aid)
                assert got == want, (listed, burst, at_once, got)
                async with get_session() as s:
                    assert (await s.get(Chat, (aid, FAN))).last_message_id == burst[-1]


async def case_an_older_read_or_answer_leaves_the_unread_the_list_brought_with_a_newer_message():
    async with _creator() as (aid, published):
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 12, 1)])
        await _refetched(aid, _message(aid, 11), _message(aid, 10))
        await _settled()
        await _send(answered(aid, 9))
        assert await _unread(aid) == 1 and not _told(published), published
        await _refetched(aid, _message(aid, 12), _message(aid, 11))
        await _settled()
        assert await _unread(aid) == 0 and _told(published) == [(FAN, 0)], published
    async with _creator() as (aid, _):
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 12, 1)])
        await _send(answered(aid, 13))
        assert await _unread(aid) == 0
    async with _creator() as (aid, _):
        await _send(said(aid, 10))
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 12, 1)])
        await _send(answered(aid, 11))
        assert await _unread(aid) == 0, "a head the list moved is not in our count"
        await _send(said(aid, 12))
        assert await _unread(aid) == 1


async def case_a_replay_leaves_the_sites_flag_of_a_listed_chat():
    async with _creator() as (aid, _):
        await messages.reconcile_chats_from_of(aid, [site_row(aid, 10, 1)])
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=FAN, message_id=8, direction="in", body="fan 8",
                          created_at=T0 + timedelta(seconds=8)))
        await _send(said(aid, 8, replay=True))
        assert await _unread(aid) == 1


async def case_a_failed_save_then_a_list_read_then_the_retry_raises():
    async with _polling() as p:
        write, failed = et.of_writer.write, []

        async def first_fails(run, *a, **k):
            if run is et._write_dms and not failed:
                await _list_read(p)
                failed.append(run)
                raise RuntimeError("disk full")
            return await write(run, *a, **k)

        with patch.object(et.of_writer, "write", first_fails):
            p.w.say(p.fan, 20)
            await p.ticks.tick()
            await _handled(p)
            assert failed
            await p.ticks.tick()
            await _shows(p, 1)


async def case_a_process_end_before_the_commit_then_a_list_read_still_raises():
    async with _polling() as p:
        write = et.of_writer.write

        async def never_commits(run, *a, **k):
            if run is et._write_dms:
                raise RuntimeError("the process ended")
            return await write(run, *a, **k)

        with patch.object(et.of_writer, "write", never_commits):
            uid = p.w.say(p.fan, 20)
            await p.ticks.tick()
            await _handled(p)
            await _process_ends(p)
        path, = loyalfans_poll._LIVE
        assert uid in json.loads(path.read_bytes())["handed"]
        assert await pump._rows(p.aid) == []
        loyalfans_poll._LIVE.clear()
        await _list_read(p)
        assert not await _unread(p.aid, p.one)
        p.ticks.parked.clear()
        server._start_account_pump(p.aid)
        await p.ticks.quiet()
        await _shows(p, 1)


async def case_an_older_page_read_in_the_background_hides_no_fan_message():
    async with _creator() as (aid, _):
        await _refetched(aid, _message(aid, 12), peek=True)
        await _refetched(aid, _message(aid, 11), peek=True, before_id=12)
        await _settled()
        stored = await _stored(aid)
        await _send(said(aid, 11), said(aid, 12))
        assert await _unread(aid) == 2, f"stored by the background reads: {stored}"
    aid = str(next(_aids))
    await _account(aid)
    with _on(platforms._BY_KEY["onlyfans"]):
        await _refetched(aid, _message(aid, 11), peek=True, before_id=12)
        await _settled()
        assert await _stored(aid) == [11], "the other platforms stopped storing older pages"


async def case_the_list_names_the_creator_under_an_answer_sent_on_the_site():
    aid = "SYNTHETIC-creator-uid-000000000000000000000d4"
    await _account(aid)
    key = (10, 0, "recent", None, None, None)
    with _on(_ours()), patch.object(messages, "assert_account_owned", lambda _a: None), \
            patch.object(events, "publish", lambda _e: None):
        async def page():
            return {"list": [site_row(aid, 10, 0)], "hasMore": False}

        try:
            await relay_cache.get_or_fetch("list_chats", aid, key, ttl_seconds=60, fetcher=page)
            await _send(answered(aid, 11))
            last = relay_cache.peek("list_chats", aid, key)["list"][0]["lastMessage"]
            assert (last["id"], last["fromUser"]["id"]) == (11, aid), last
            move = et.reply_window_patcher(aid, FAN, {"id": 12, "text": "ours", "createdAt": _iso(12)})
            assert move is not None, "our own reply no longer moves the cached window"
            window = move(unread_total_decide.WINDOW_KEY, {"list": [site_row(aid, 10, 0)], "hasMore": False})
            assert window["list"][0]["lastMessage"]["fromUser"]["id"] == aid, window
        finally:
            await _settled()
            relay_cache.invalidate("list_chats", aid)


async def case_a_landed_reply_moves_the_cached_window_on_fanvue_and_onlyfans():
    key = unread_total_decide.WINDOW_KEY
    for platform, aid, me in (("fanvue", "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000001"),
                              ("onlyfans", "91100", 91100)):
        async def page():
            return {"list": [site_row(aid, 9, 0, fan=FAN + 1), site_row(aid, 10, 2)], "hasMore": False}

        with _on(platforms._BY_KEY[platform]), patch.object(accounts_admin_api, "amber_refresh", lambda _a: None):
            try:
                await relay_cache.get_or_fetch("list_chats", aid, key, ttl_seconds=60, fetcher=page)
                read_flip.reply_landed(aid, FAN, {"id": 12, "text": "ours", "createdAt": _iso(12),
                                                  "fromUser": {"id": me}})
                window = relay_cache.peek("list_chats", aid, key)
                assert window is not None, (platform, "the landed reply busted the window instead of moving it")
                top = window["list"][0]
                assert (top["withUser"]["id"], top["lastMessage"]["id"], top["unreadMessagesCount"]) == (FAN, 12, 0), \
                    (platform, top)
            finally:
                relay_cache.invalidate("list_chats", aid)


async def case_a_message_opened_before_the_poller_hands_it_on_stays_read():
    async with _polling() as p:
        uid = p.w.say(p.fan, 20)
        await _read_route(p.client, p.aid, p.one)

        async def stored() -> bool:
            return len(await pump._rows(p.aid)) > 0
        await pump._until(stored, "the row of the open")
        await _list_read(p)
        await messages.mark_chat_read(p.aid, p.one)
        await _shows(p, 0)
        await p.ticks.tick(2)
        await _handled(p)
        live, = loyalfans_poll._LIVE.values()
        assert uid in live.state.handed
        await _shows(p, 0)


async def case_an_answer_whose_save_failed_still_clears_after_a_list_read():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        write, failed = et.of_writer.write, []

        async def first_fails(run, *a, **k):
            if run is et._write_echo_ours and not failed:
                await _list_read(p)
                failed.append(await _unread(p.aid, p.one))
                raise RuntimeError("disk full")
            return await write(run, *a, **k)

        with patch.object(et.of_writer, "write", first_fails):
            p.w.say(p.fan, 21, own=True)
            await p.ticks.tick()
            await _handled(p)
            assert failed == [1], failed
            await p.ticks.tick()
            await _shows(p, 0)
        assert [r.direction for r in await pump._rows(p.aid)] == ["in", "out"]


async def case_our_own_text_clears_when_a_peek_stored_its_row_first():
    with patch.object(pump, "Town", Mail):
        async with _polling() as p:
            p.client._sleep = lambda _s: None
            p.w.say(p.fan, 20)
            await p.ticks.tick()
            await _shows(p, 1)
            with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": f"{p.aid}:send_message:fan={p.one}"}):
                got, _ = await asyncio.to_thread(
                    send_ops.dispatch, pump.KEY, p.aid, "peek-first", "composer", str(p.one), "d",
                    lambda: p.client.send_message(p.one, "hi"), ledger=True)
            await p.ticks.tick()
            live, = loyalfans_poll._LIVE.values()
            assert [(s.alias, s.stage) for s in live.state.sent.values()] == [(got["id"], loyalfans_poll._Stage.HELD)]
            await _read_route(p.client, p.aid, p.one, peek=True)

            async def stored() -> bool:
                return got["id"] in await _stored(p.aid)
            await pump._until(stored, "the row of the peek")
            await write_outbound_attribution(
                account_id=p.aid, fan_id=p.one, message_id=got["id"], body="hi", media_ids=[], price_cents=0,
                sent_by_employee_id=None, created_at=datetime.utcnow())
            assert not sends_inflight.pending(p.aid, p.one) and await _unread(p.aid, p.one) == 1
            await p.ticks.tick(2)
            await _shows(p, 0)
            assert [r.direction for r in await pump._rows(p.aid)] == ["in", "out"] and len(p.w.posts) == 1


async def case_a_process_end_before_the_answers_commit_then_a_list_read_still_clears():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        write = et.of_writer.write

        async def never_commits(run, *a, **k):
            if run is et._write_echo_ours:
                raise RuntimeError("the process ended")
            return await write(run, *a, **k)

        with patch.object(et.of_writer, "write", never_commits):
            uid = p.w.say(p.fan, 21, own=True)
            await p.ticks.tick()
            await _handled(p)
            await _process_ends(p)
        path, = loyalfans_poll._LIVE
        assert uid in json.loads(path.read_bytes())["handed"]
        loyalfans_poll._LIVE.clear()
        await _list_read(p)
        assert await _unread(p.aid, p.one) == 1
        p.ticks.parked.clear()
        server._start_account_pump(p.aid)
        await p.ticks.quiet()
        await _shows(p, 0)
        assert [r.direction for r in await pump._rows(p.aid)] == ["in", "out"]


async def case_a_message_that_lands_in_an_open_chat_is_read_by_its_refetch():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        await _read_route(p.client, p.aid, p.one)
        await messages.mark_chat_read(p.aid, p.one)
        await _shows(p, 0)
        p.w.say(p.fan, 21)
        await p.ticks.tick()
        await _shows(p, 1)
        await _read_route(p.client, p.aid, p.one)
        await _shows(p, 0)
        await _list_read(p)
        await p.ticks.tick(2)
        await _handled(p)
        await _shows(p, 0)
        assert _told(p.published) == [(p.one, 0)] * 2, p.published


async def case_a_message_that_lands_behind_the_page_stays_unread():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        loop, asked = asyncio.get_running_loop(), []

        async def lands() -> None:
            p.w.say(p.fan, 21)
            await p.ticks.tick()
            await _shows(p, 2)

        def behind(*a, **k) -> dict:
            page = p.client.get_messages(*a, **k)
            asyncio.run_coroutine_threadsafe(lands(), loop).result(30)
            asked.append(len(page["list"]))
            return page

        written, write = [], et.of_writer.write

        async def noting(run, *a, **k):
            out = await write(run, *a, **k)
            written.append((run.__name__, out))
            return out

        with patch.object(et.of_writer, "write", noting):
            await _read_route(types.SimpleNamespace(user_id=p.aid, get_messages=behind), p.aid, p.one)

            async def tried() -> bool:
                return ("write_seen", False) in written
            await pump._until(tried, f"the refused clear, has {written}")
        assert asked and await _unread(p.aid, p.one) == 2 and not _told(p.published), p.published


async def case_end_to_end_through_the_poller():
    async with _polling() as p:
        async def shows(n: int) -> None:
            await _shows(p, n)
            newest = (await pump._rows(p.aid))[-1]
            assert p.w.chats[p.fan]["read"], "the poller's own read no longer marks the site's row"
            row = site_row(p.aid, newest.message_id, 0, fan=p.one, own=newest.direction == "out",
                           at=newest.created_at.isoformat() + "+00:00")
            await messages.reconcile_chats_from_of(p.aid, [row])
            assert await _listed(p.aid, row) == [(n, n > 0, n > 0)]

        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await shows(1)
        await messages.mark_chat_read(p.aid, p.one)
        await shows(0)
        p.w.say(p.fan, 21)
        await p.ticks.tick()
        await shows(1)
        p.w.say(p.fan, 22, own=True)
        await p.ticks.tick()
        await shows(0)
        p.w.say(p.fan, 23)
        await p.ticks.tick()
        await shows(1)
        p.w.creator_reads_on_the_site(p.fan)
        await p.ticks.tick(8)
        await shows(0)
        assert ("all", 0) in _told(p.published), p.published


if __name__ == "__main__":
    _harness.run()
