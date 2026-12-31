#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import os  # noqa: E402
import types  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

import accounts as account_registry  # noqa: E402
import event_transcoder as et  # noqa: E402
import events  # noqa: E402
import messages  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402
import relay_hooks  # noqa: E402
import unread_total_decide  # noqa: E402
from db.engine import engine  # noqa: E402
from test_unread_is_ours import (  # noqa: E402
    FAN, _creator, _handled, _list_read, _paths, _polling, _process_ends, _read_route, _send, _settled, _shows,
    _told, _unread, accounts_admin_api, loyalfans_poll, pump, said, server,
)
from automations import full_ai_live, welcome_chatter_for_info  # noqa: E402
from test_loyalfans_poll import S0  # noqa: E402


def _still_unread_on_the_site(p) -> None:
    p.w.chats[p.fan]["read"] = False
    assert p.w.counter > 0


@contextlib.asynccontextmanager
async def _app(p):
    with patch.dict(os.environ, ALLOW_ANONYMOUS_ADMIN="1"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://t",
                                     headers={"X-Account-Id": p.aid}) as app:
            yield app


async def _press(app, fan: int | None = None) -> None:
    got = await app.post("/api/of/v2/chats/mark-as-read" if fan is None else f"/api/of/v2/chats/{fan}/mark-as-read")
    assert got.status_code == 200 and got.json() == {"success": True}, got.text


async def _badges(p, n: int) -> None:
    await _handled(p)
    page = await asyncio.to_thread(p.client.list_chats, limit=1)
    await messages.reconcile_chats_from_of(p.aid, page["list"])
    rows = (await read_flip.mirror_unread(p.aid, page))["list"]
    row, = (r for r in rows if int(r["withUser"]["id"]) == p.one)
    assert (row["unreadMessagesCount"], row["hasUnread"]) == (n, n > 0), row
    relay_cache.invalidate("list_chats", p.aid)
    window = {"list": page["list"], "hasMore": False, "fetched_at": read_flip.now_ms(), "asked_at": read_flip.now_ms()}
    await relay_cache.get_or_fetch("list_chats", p.aid, unread_total_decide.WINDOW_KEY, ttl_seconds=300,
                                   fetcher=lambda: window)
    assert (await accounts_admin_api.fold_held_roster_window(p.aid, p.aid))["unread"] == (n > 0)
    await _shows(p, n)


async def _starts_again(p) -> None:
    await _process_ends(p)
    await engine.dispose()
    loyalfans_poll._LIVE.clear()
    messages.forget_reconciled_chat("", None)
    relay_cache.invalidate("list_chats", p.aid)
    p.ticks.parked.clear()
    server._start_account_pump(p.aid)
    await p.ticks.quiet()


async def _stays_read_until_the_fan_writes(p, second: int) -> None:
    _still_unread_on_the_site(p)
    await _badges(p, 0)
    await p.ticks.tick(8)
    await _badges(p, 0)
    await _starts_again(p)
    _still_unread_on_the_site(p)
    await p.ticks.tick(8)
    await _badges(p, 0)
    p.w.say(p.fan, second, own=True)
    await p.ticks.tick()
    await _badges(p, 0)
    p.w.say(p.fan, second + 1)
    await _list_read(p)
    await p.ticks.tick()
    await _badges(p, 1)
    await p.ticks.tick(2)
    await _badges(p, 1)


async def case_opened_or_marked_read_stays_read_through_polls_and_a_restart_until_the_fan_writes():
    async def opens(p, _app) -> None:
        await _read_route(p.client, p.aid, p.one)
        await messages.mark_chat_read(p.aid, p.one)

    async def one(p, app) -> None:
        await _press(app, p.one)

    async def every(_p, app) -> None:
        await _press(app)

    for press, asks in ((opens, [f"v1/messages/with/{pump.fan(1)}"]), (one, []), (every, [])):
        async with _polling() as p, _app(p) as app:
            p.w.say(p.fan, 20)
            await p.ticks.tick()
            await _badges(p, 1)
            before = len(_paths(p.w))
            await press(p, app)
            assert _paths(p.w)[before:] == asks, (press, _paths(p.w)[before:])
            await _shows(p, 0)
            assert _told(p.published)[-1:] in ([(p.one, 0)], [("all", 0)]), (press, p.published)
            await _stays_read_until_the_fan_writes(p, 30)


async def case_our_own_message_on_top_is_never_stored_as_the_fans():
    async def opens(p, _app) -> None:
        await messages.mark_chat_read(p.aid, p.one)

    async def one(p, app) -> None:
        await _press(app, p.one)

    async def every(_p, app) -> None:
        await _press(app)

    async def none_left(p, _app) -> None:
        await events.handle_event({"chat_messages": 0, "__account_id": p.aid})

    for press, listed in ((opens, True), (one, True), (every, True), (none_left, True), (every, False)):
        sent: list[int] = []
        async with _polling() as p, _app(p) as app:
            with patch.object(relay_hooks, "fire_outbound_sent", lambda _aid, _fan, mid, _at: sent.append(int(mid))):
                p.w.say(p.fan, 20)
                p.w.say(p.fan, 21, own=True)
                if listed:
                    await _list_read(p)
                await press(p, app)
                if listed:
                    await _shows(p, 0)
                got = [(r.message_id, r.direction) for r in await pump._rows(p.aid)]
                assert got == [], (press, listed, got)
                await _badges(p, 0)
                await p.ticks.tick(2)
                await _badges(p, 0)
                rows = await pump._rows(p.aid)
                assert [r.direction for r in rows] == ["in", "out"], (press, listed)
                assert sent == [rows[1].message_id], (press, listed, sent)
            await _stays_read_until_the_fan_writes(p, 30)


async def case_a_listed_chat_under_our_own_message_has_no_badge_until_the_fan_writes():
    after = []
    for listed in (True, False):
        async with _polling() as p:
            p.w.say(p.fan, 20)
            p.w.say(p.fan, 21, own=True)
            if listed:
                await _badges(p, 0)
            await p.ticks.tick()
            await _badges(p, 0)
        async with _polling() as p:
            p.w.say(p.fan, 20)
            p.w.say(p.fan, 21, own=True)
            if listed:
                await _list_read(p)
            p.w.say(p.fan, 22)
            await p.ticks.tick()
            await _handled(p)
            after.append(await _unread(p.aid, p.one))
    assert after[0] == after[1] > 0, after


async def case_an_id_no_chat_has_stores_nothing():
    async with _polling() as p, _app(p) as app:
        await _press(app, 987654321)
        await messages.mark_chat_read(p.aid, 987654321)
        await _press(app, 987654321)
        assert await _unread(p.aid, 987654321) is None


async def case_a_message_already_read_does_not_raise_when_it_is_handed_on_again():
    async with _creator() as (aid, _):
        await _send(said(aid, 10), said(aid, 11))
        await messages.mark_chat_read(aid, FAN)
        await _settled()
        await engine.dispose()
        await _send(said(aid, 11, replay=True), said(aid, 10))
        assert await _unread(aid) == 0
        await _send(said(aid, 12), said(aid, 12, replay=True))
        assert await _unread(aid) == 1


async def case_a_listed_chat_marked_read_before_the_poller_brings_its_message_stays_read():
    for whole in (False, True):
        async with _polling() as p, _app(p) as app:
            p.w.say(p.fan, 19)
            p.w.say(p.fan, 20)
            await _list_read(p)
            await _shows(p, 1)
            await _press(app, None if whole else p.one)
            await _shows(p, 0)
            await p.ticks.tick(2)
            await _stays_read_until_the_fan_writes(p, 30)
            assert [r.body for r in await pump._rows(p.aid)][0], "the poller's text is missing"


async def case_a_tip_marked_read_before_the_poller_brings_it_is_stored_whole_and_stays_read():
    async with _polling() as p, _app(p) as app:
        u = p.w.say(p.fan, 20)
        p.w.money[u] = {"has_tips": True, "tips_gross_value": 7.5, "media": [
            {"media_type": "image", "is_locked": False, "asset": "https://cdn.test/a.jpg",
             "media_info": {"width": 4, "height": 3}}]}
        await _list_read(p)
        await _press(app, p.one)
        stand_in, = await pump._rows(p.aid)
        assert (stand_in.sender_name, stand_in.is_tip, stand_in.raw_json) == ("", False, None), stand_in
        await p.ticks.tick(2)
        await _handled(p)
        row, = await pump._rows(p.aid)
        assert (row.sender_name, row.is_tip, row.media_count, row.direction) == ("Fan 01", True, 1, "in"), \
            (row.sender_name, row.is_tip, row.media_count)
        assert row.raw_json and row.created_at == datetime(2026, 1, 2, 3, 4, 25, 100000), row.created_at
        await _badges(p, 0)


async def case_a_chat_without_a_row_is_cleared_without_an_error():
    async with _polling() as p, _app(p) as app:
        p.w.say(p.fan, 20)
        assert await _unread(p.aid, p.one) is None
        await _press(app, p.one)
        assert await _unread(p.aid, p.one) == 0
        await _badges(p, 0)


async def _backlog(p) -> list[int]:
    p.w.say(pump.fan(6), 900, own=True)
    for _ in range(30):
        await p.ticks.tick()
        await _handled(p)
        if pump.loyalfans_backend.settled_before(p.aid) > (S0 + 100) * 1000:
            break
    else:
        raise AssertionError("the poller never settled the backlog")
    for n in range(1, 6):
        p.w.chats[pump.fan(n)]["read"] = False
    p.w.counter = 5
    return [int(p.client.fan_alias(pump.fan(n))) for n in range(1, 6)]


async def _all_listed(p, fans: list[int]) -> list[int | None]:
    page = await asyncio.to_thread(p.client.list_chats, limit=10)
    assert await messages.reconcile_chats_from_of(p.aid, page["list"]) == len(fans) + 1
    return [await _unread(p.aid, f) for f in fans]


async def _got(app, limit: int = 10, offset: int = 0) -> dict[int, int]:
    got = await app.get("/api/of/v2/chats", params={"limit": limit, "offset": offset, "refresh": "true"})
    assert got.status_code == 200, got.text
    rows = got.json()["list"]
    assert all((c["unreadMessagesCount"] > 0) == c["hasUnreadMessages"] for c in rows), rows
    return {int(c["withUser"]["id"]): c["unreadMessagesCount"] for c in rows}


async def case_the_first_list_answer_after_all_read_shows_no_badge():
    for limit, offset in ((10, 0), (50, 0), (3, 3)):
        async with _polling() as p, _app(p) as app:
            fans = await _backlog(p)
            await _press(app)
            p.w.say(pump.fan(3), 1000)
            shown = await _got(app, limit, offset)
            assert len(shown) == (3 if offset else 6), shown
            assert {f for f, n in shown.items() if n} == {f for f in shown if f == fans[2]}, (limit, offset, shown)
    async with _polling() as p, _app(p) as app:
        fans = await _backlog(p)
        assert [(await _got(app))[f] for f in fans] == [1] * 5


async def case_an_all_read_that_fails_to_store_leaves_no_mark():
    import unread_ours

    async def fails(*_a):
        raise RuntimeError("disk full")

    async with _polling() as p, _app(p) as app:
        fans = await _backlog(p)
        with patch.object(unread_ours, "write_all_read", fails), contextlib.suppress(RuntimeError):
            got = await app.post("/api/of/v2/chats/mark-as-read")
            assert got.status_code == 500, got.text
        assert account_registry.read_before(p.aid) is None
        assert [(await _got(app))[f] for f in fans] == [1] * 5


async def case_the_first_list_answer_shows_no_badge_under_our_own_message():
    async with _polling() as p, _app(p) as app:
        p.w.say(p.fan, 20)
        p.w.say(p.fan, 21, own=True)
        _still_unread_on_the_site(p)
        assert await _unread(p.aid, p.one) is None
        assert await _got(app, 1) == {p.one: 0}


async def case_all_read_covers_the_chats_that_were_never_listed():
    async with _polling() as p:
        assert await _all_listed(p, await _backlog(p)) == [1] * 5
    for restart in (False, True):
        async with _polling() as p, _app(p) as app:
            fans = await _backlog(p)
            before = len(_paths(p.w))
            await _press(app)
            assert _paths(p.w)[before:] == []
            assert [await _unread(p.aid, f) for f in fans] == [None] * 5
            if restart:
                account_registry.upsert_account(p.aid, nickname="renamed")
                await _starts_again(p)
            assert await _all_listed(p, fans) == [0] * 5
            await p.ticks.tick(8)
            assert await _all_listed(p, fans) == [0] * 5
            p.w.say(pump.fan(3), 1030)
            await p.ticks.tick()
            await _handled(p)
            assert await _all_listed(p, fans) == [0, 0, 1, 0, 0]


async def case_all_read_hides_no_fan_message_we_had_not_read():
    for sent in ("before the press", "before the press, behind a newer stored one", "after the press"):
        async with _polling() as p, _app(p) as app:
            fans = await _backlog(p)
            if sent != "after the press":
                p.w.say(p.fan, 1020)
            if sent.endswith("stored one"):
                p.w.broken["thread", p.fan] = (500, {"error": "synthetic"})
                p.w.say(pump.fan(2), 1021)
                await p.ticks.tick(4)
                await _handled(p)
                assert (await _unread(p.aid, fans[0]), await _unread(p.aid, fans[1])) == (None, 1)
            await _press(app)
            if sent == "after the press":
                p.w.say(p.fan, 1020)
            await _starts_again(p)
            p.w.broken.clear()
            assert await _all_listed(p, fans) == [1, 0, 0, 0, 0], sent
            await p.ticks.tick(8)
            await _handled(p)
            assert await _all_listed(p, fans) == [1, 0, 0, 0, 0], sent


async def case_a_backlog_message_the_poller_brings_after_all_read_is_not_new():
    async with _polling() as p, _app(p) as app:
        await _press(app)
        for second, unread in ((1, 0), (30, 1)):
            at = datetime.utcfromtimestamp(S0 + second).isoformat() + "+00:00"
            await events.handle_event({"__account_id": p.aid, "api2_chat_message": {
                "id": (S0 + second) * 1_000_000, "text": "synthetic", "createdAt": at, "fromUser": {"id": p.one}}})
            await _shows(p, unread)


async def case_a_message_that_comes_while_all_is_marked_read_is_not_lost():
    for path, first, unread in (("list", True, 2), ("poller", True, 2), ("list", False, 1), ("poller", False, 1)):
        async with _polling() as p, _app(p) as app:
            p.w.say(p.fan, 20)
            await p.ticks.tick()
            await _shows(p, 1)
            write, landed = et.of_writer.write, []

            async def lands() -> None:
                landed.append(p.w.say(p.fan, 30))
                await (_list_read(p) if path == "list" else p.ticks.tick())
                await _handled(p)

            async def around(run, *a, **k):
                this = run.__name__ == "write_all_read" and not landed
                if this and first:
                    await lands()
                out = await write(run, *a, **k)
                if this and not first:
                    await lands()
                return out

            with patch.object(read_flip, "now_ms", lambda: (S0 + 25) * 1000), \
                    patch.object(et.of_writer, "write", around):
                await _press(app)
            assert landed
            await _handled(p)
            await p.ticks.tick(2)
            await _shows(p, unread)


async def case_a_message_that_comes_while_one_chat_is_marked_read_is_not_lost():
    async with _polling() as p, _app(p) as app:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        write, landed = et.of_writer.write, []

        async def lands_after(run, *a, **k):
            out = await write(run, *a, **k)
            if run.__name__ == "write_read" and not landed:
                landed.append(p.w.say(p.fan, 21))
                await p.ticks.tick()
                await _handled(p)
            return out

        with patch.object(et.of_writer, "write", lands_after):
            await _press(app, p.one)
        assert landed
        await _badges(p, 1)


async def case_an_automations_mark_read_asks_the_site_nothing_and_its_answer_clears():
    async with _polling() as p:
        p.w.say(p.fan, 20)
        await p.ticks.tick()
        await _shows(p, 1)
        before = len(p.w.r.site.seen)
        turn = types.SimpleNamespace(cfg=types.SimpleNamespace(account_id=p.aid), client=p.client,
                                     c=types.SimpleNamespace(fan_id=p.one))
        await welcome_chatter_for_info._turn_mark_read(turn)
        await full_ai_live._after_burst(p.aid, p.one, (datetime(2100, 1, 1), 0), p.client, 1)
        assert len(p.w.r.site.seen) == before
        p.w.say(p.fan, 21, own=True)
        await p.ticks.tick()
        await _badges(p, 0)



if __name__ == "__main__":
    _harness.run()
