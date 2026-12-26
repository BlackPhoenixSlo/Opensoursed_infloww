#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import functools  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))

import accounts as account_registry  # noqa: E402
import cell_mode  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import events_wire as ew  # noqa: E402
import privacy_backend  # noqa: E402
import purchase_poll  # noqa: E402
import relay_cache  # noqa: E402
import relay_coalesce  # noqa: E402
import relay_hooks  # noqa: E402
import test_ws as tw  # noqa: E402
import webhook_dispatch  # noqa: E402
from automations import full_ai_catchup  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan  # noqa: E402
from privacy_ws import REFRESH_TICK_S, PrivacyWebSocket  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID, FAN, FAN_B, OTHER = tw.CREATOR, tw.FAN, tw.FAN_B, "10000009"
READS = {tw.ROOMS_1, tw.ROOMS_2}
DROP = [tw.SETTLE, ConnectionError("drop")]


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=AID, nickname=AID))
        await s.flush()
        s.add_all([Fan(account_id=AID, fan_id=int(f)) for f in (FAN, FAN_B)])


asyncio.run(_seed())


async def _quiet(*_a, **_k) -> None:
    return None


async def _sleep(delay: float) -> None:
    if delay == REFRESH_TICK_S:
        await asyncio.Future()


def _sent(sub: events._Sub) -> list[dict]:
    out = []
    while not sub.q.empty():
        item = sub.q.get_nowait()
        for frame in item if isinstance(item, events._Batch) else [item]:
            out.append(json.loads(ew.sse_out([frame]).decode().split("data: ", 1)[1]))
    return out


def _ids(frames: list[dict]) -> list[str]:
    return [str(f["api2_chat_message"]["id"]) for f in frames if "api2_chat_message" in f]


def _resyncs(frames: list[dict]) -> list[dict]:
    return [{k: v for k, v in f.items() if k != "__st"} for f in frames if "resync" in f]


@contextlib.contextmanager
def _cell(on: bool):
    env = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_CELL_ID": "s02"} if on else {}
    with patch.dict(os.environ, env), patch.object(cell_mode, "_data_gen", 3 if on else None):
        yield


async def _pump(sessions: list, rooms_seq: list[dict], *, tabs: dict[str, tuple[str, frozenset | None]] | None = None,
                cells: bool = False) -> tuple[dict[str, list[dict]], list[str]]:
    client = tw.client(rooms_seq)
    conn = tw.FakeConnect(sessions)
    started: list[str] = []
    subs = {name: events._register(scope, accounts, frozenset())
            for name, (scope, accounts) in (tabs or {"tab": ("all", frozenset({AID}))}).items()}
    privacy_backend._pool[AID] = client
    privacy_backend._loaded_at[client] = (AID, 0)
    with patch.multiple(account_registry, get_platform=lambda _aid: privacy_backend.KEY,
                        get_account=lambda aid: {"id": aid, "nickname": aid}), \
            patch.object(privacy_backend, "get_client", lambda _aid: client), \
            patch.object(privacy_backend, "PrivacyWebSocket",
                         functools.partial(PrivacyWebSocket, connect=conn, sleep=_sleep)), \
            patch.object(purchase_poll, "socket_reconnected", lambda _aid: started.append("purchase_poll")), \
            patch.object(full_ai_catchup, "reconnected", lambda _aid: started.append("full_ai_catchup")), \
            patch.multiple(webhook_dispatch, on_inbound_message=_quiet, on_inbound_image=_quiet,
                           on_inbound_tip=_quiet), \
            _cell(cells):
        task = asyncio.create_task(server._ws_pump_for_account(AID))
        try:
            await asyncio.sleep(1.0)
            assert not task.done(), f"the pump ended: {task}"
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await events_persist.stop_persist_worker()
            privacy_backend._pool.pop(AID, None)
    got = {name: _sent(sub) for name, sub in subs.items()}
    for sub in subs.values():
        await events.unsubscribe(sub.scope, sub.q)
    assert len(conn.urls) == len(sessions), f"connected {len(conn.urls)}x"
    calls = {k for k, _ in client.http.calls}
    assert calls <= READS, f"the relay read more than the rooms: {calls}"
    return got, started


BASE = tw.rooms(tw.room(FAN, 10, sender=FAN), tw.room(FAN_B, 11, sender=FAN_B))
THREE = tw.rooms(tw.room(FAN, 23, sender=FAN, unread=3), tw.room(FAN_B, 11, sender=FAN_B))
RECONNECT = [tw.HANDSHAKE + DROP, tw.HANDSHAKE]


async def case_three_missed_messages_send_the_last_one_then_one_resync_of_that_account():
    got, started = await _pump(RECONNECT, [BASE, THREE])
    assert _ids(got["tab"]) == [tw.wid(tw.oid(23))], got
    assert _resyncs(got["tab"]) == [{"resync": {}, "accounts": [AID], "__account_id": AID}], got
    kinds = [k for f in got["tab"] for k in ("api2_chat_message", "resync") if k in f]
    assert kinds == ["api2_chat_message", "resync"], kinds
    assert started == [], f"a reconnect listener ran: {started}"


async def case_a_cell_resync_carries_its_stamp():
    got, _ = await _pump(RECONNECT, [BASE, THREE], cells=True)
    assert _resyncs(got["tab"]) == [
        {"resync": {}, "accounts": [AID], "__account_id": AID, "cell": "s02", "data_gen": 3}], got


async def case_several_rooms_with_missed_messages_send_one_resync():
    both = tw.rooms(tw.room(FAN, 24, sender=FAN, unread=3), tw.room(FAN_B, 25, sender=FAN_B, unread=2))
    got, _ = await _pump(RECONNECT, [BASE, both])
    assert _ids(got["tab"]) == [tw.wid(tw.oid(24)), tw.wid(tw.oid(25))], got
    assert len(_resyncs(got["tab"])) == 1, got


async def case_one_new_message_maybe_more_behind_it_sends_one_resync():
    one = tw.rooms(tw.room(FAN, 26, sender=FAN, unread=1), tw.room(FAN_B, 11, sender=FAN_B, unread=4))
    got, _ = await _pump(RECONNECT, [BASE, one])
    assert _ids(got["tab"]) == [tw.wid(tw.oid(26))], got
    assert _resyncs(got["tab"]) == [{"resync": {}, "accounts": [AID], "__account_id": AID}], got


async def case_the_first_connect_sends_no_resync():
    got, _ = await _pump([tw.HANDSHAKE], [THREE])
    assert _ids(got["tab"]) == [] and _resyncs(got["tab"]) == [], got


async def case_a_live_message_during_the_rooms_read_does_not_hide_the_gap():
    live = tw.frame("message", tw.fan_msg(27, "third"))
    after = tw.rooms(tw.room(FAN, 27, sender=FAN, unread=3), tw.room(FAN_B, 11, sender=FAN_B))
    client_rooms = [BASE, after]
    real = tw.Client.list_chats
    walks: list[int] = []

    def slow(self, **kw):
        walks.append(1)
        if len(walks) == 2:
            time.sleep(0.3)
        return real(self, **kw)

    with patch.object(tw.Client, "list_chats", slow):
        got, _ = await _pump([tw.HANDSHAKE + DROP, tw.HANDSHAKE + [live]], client_rooms)
    assert _ids(got["tab"]) == [tw.wid(tw.oid(27))], got
    assert len(_resyncs(got["tab"])) == 1, got


async def case_only_tabs_that_may_read_the_account_get_the_resync():
    got, _ = await _pump(RECONNECT, [BASE, THREE], tabs={
        "owner": ("all", None), "reader": ("all", frozenset({AID, OTHER})), "model": (f"model:{AID}", frozenset({AID})),
        "stranger": ("all", frozenset({OTHER})), "refused": (f"model:{AID}", frozenset({OTHER})),
        "other_model": (f"model:{OTHER}", frozenset({AID, OTHER})), "badges": ("badges", frozenset({AID})),
        "money": ("money", frozenset({AID}))})
    assert {name for name, frames in got.items() if _resyncs(frames)} == {"owner", "reader", "model"}, got
    assert got["stranger"] == [] and got["refused"] == [], got


async def case_the_resync_finds_no_stale_chat_list_in_the_relay():
    seen: list[tuple] = []
    real = relay_cache.invalidate

    def track(kind, account_id=None, *a, **kw):
        seen.append((kind, account_id))
        return real(kind, account_id, *a, **kw)

    with patch.object(relay_cache, "invalidate", track):
        relay_hooks.fire_messages_missed(AID)
    assert ("list_chats", AID) in seen, seen


async def case_a_read_after_the_resync_never_joins_one_from_before_it():
    gate = asyncio.Event()

    async def before() -> str:
        await gate.wait()
        return "before"

    async def after() -> str:
        return "after"

    def read(namespace: str, aid: str, fetcher) -> asyncio.Task:
        return asyncio.create_task(relay_coalesce.coalesce((namespace, aid, int(FAN)), fetcher))

    names = ("get_messages", "list_chats")
    old = [read(n, AID, before) for n in names]
    others = [read("get_messages", OTHER, before)]
    await asyncio.sleep(0)
    relay_hooks.fire_messages_missed(AID)
    new = [read(n, AID, after) for n in names]
    others.append(read("get_messages", OTHER, after))
    await asyncio.sleep(0.05)
    gate.set()
    assert await asyncio.gather(*old) == ["before", "before"]
    assert await asyncio.gather(*new) == ["after", "after"]
    assert await asyncio.gather(*others) == ["before", "before"], "another account's flight was dropped"


async def case_a_failing_listener_costs_nothing():
    def boom(_aid: str) -> None:
        raise RuntimeError("boom")

    with patch.object(relay_hooks, "messages_missed", [boom, *relay_hooks.messages_missed]):
        got, _ = await _pump(RECONNECT, [BASE, THREE])
    assert len(_resyncs(got["tab"])) == 1, got


_harness.run()
