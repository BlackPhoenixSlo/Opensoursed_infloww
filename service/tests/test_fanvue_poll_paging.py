#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_poll_paging_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
from datetime import timedelta  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import badge_reads  # noqa: E402
import fanvue_backend  # noqa: E402
import of_ws  # noqa: E402
import read_flip  # noqa: E402
import secrets_store  # noqa: E402
import unread_total  # noqa: E402
import webhook_dispatch  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db import of_writer  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Message  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import _THREAD_DAY, FakeFanvue, _Response, _uuid  # noqa: E402
import fanvue_client  # noqa: E402
import fanvue_poll  # noqa: E402
from fanvue_client import BATCH_CHATS_PER_POINT, MASS_HISTORY_ROWS_PER_POINT, P3, WINDOW_S  # noqa: E402
from fanvue_poll import CURSOR_FILENAME, TICK_S, UNREAD_EVERY_S  # noqa: E402
from fanvue_shim import PAGE_MAX  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
P2_ROOM = 70
AT = _THREAD_DAY + timedelta(days=40)

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
CLOCK = SkippedSleep()
_metered: list[tuple[float, str, str, object]] = []
_in_purse: list[bool] = []
_blocking: list[bool] = []
_overdrawn: list[bool] = []
_ends: list[float | None] = []
_flavor = threading.local()
_real_request = fanvue_client.FanvueClient.request


def _tagged_request(self, *a, **kw):
    purse = fanvue_client.PURSE.get()
    _flavor.optional = purse is not None and not purse.blocking
    return _real_request(self, *a, **kw)


fanvue_client.FanvueClient.request = _tagged_request


class _Metered:
    def __init__(self, inner) -> None:
        self._inner = inner

    def request(self, method, url, **kw):
        body = kw.get("json") or kw.get("data") or kw.get("params")
        body = json.loads(body) if isinstance(body, (str, bytes)) else body
        path = urlsplit(url).path
        purse = fanvue_client.PURSE.get()
        blocking = purse is not None and not getattr(_flavor, "optional", True)
        _blocking.append(blocking)
        _in_purse.append(blocking or purse is not None and _cost(path, body) <= purse.left)
        _overdrawn.append(blocking and _cost(path, body) > purse.left)
        _metered.append((CLOCK.now(), method.upper(), path, body))
        actor = fanvue_backend.get_client(A).api.admission()._buckets.get("actor")
        _ends.append(actor and actor.ends)
        return self._inner.request(method, url, **kw)

    def __getattr__(self, name):
        return getattr(self._inner, name)


fanvue_backend.transport = _Metered(FAKE.transport())
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
fanvue_backend.cdn = FAKE.cdn
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

_hooked: list[tuple] = []


async def _on_inbound(account_id, fan_id, message_id):
    _hooked.append((account_id, fan_id, message_id))


async def _on_image(account_id, fan_id, message_id, has_media=True):
    pass


webhook_dispatch.on_inbound_message = _on_inbound  # type: ignore[assignment]
webhook_dispatch.on_inbound_image = _on_image  # type: ignore[assignment]

_frames: list[dict] = []
_dropping: set[str] = set()
_real_broadcast = server._broadcast_event


async def _recording_broadcast(event):
    _frames.append(event)
    if (event.get("api2_chat_message") or {}).get("text") not in _dropping:
        await _real_broadcast(event)


server._broadcast_event = _recording_broadcast


class _Ticker:
    def __init__(self) -> None:
        self.asked: list[float] = []
        self.metered_from = 0
        self._parked = asyncio.Event()
        self._go = asyncio.Event()

    async def sleep(self, s: float) -> None:
        self.asked.append(s)
        CLOCK.sleep(s)
        self._parked.set()
        await self._go.wait()
        self._go.clear()

    async def parked(self) -> None:
        await asyncio.wait_for(self._parked.wait(), 60)
        self._parked.clear()

    async def tick(self) -> None:
        self._go.set()
        await self.parked()
        await _drain()


_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t.get_name() != "of-writer"
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


@contextlib.asynccontextmanager
async def _pumping():
    async with get_session() as s:
        if await s.get(Account, A) is None:
            s.add(Account(id=A, nickname="Nova"))
    CLOCK.sleep(WINDOW_S)
    ticker = _Ticker()
    ticker.metered_from = len(_metered)
    fanvue_backend.poll_sleep = ticker.sleep
    _frames.clear()
    _hooked.clear()
    of_writer.start()
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        await _drain()
        yield ticker
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await of_writer.stop()


def _poller():
    return of_ws._LIVE_PUMPS[A]


def _frame_ids() -> list[int]:
    return [f["api2_chat_message"]["id"] for f in _frames if "api2_chat_message" in f]


def _fan(uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", uuid)


def _msg(uuid: str) -> int | None:
    return fanvue_ids.lookup(A, "message", uuid)


def _new_fan(n: int) -> str:
    fan = _uuid(0xF, n)
    FAKE.add_fan(A, fan, f"fan_{n:x}", f"Fan {n:x}")
    return fan


def _thread_reads(calls: list, fan: str) -> list[dict]:
    return [c[3] for c in calls if c[0] == "GET" and c[1] == f"/v1/chats/{fan}/messages"]


async def _row_counts(ids: list[int | None]) -> dict[int, int]:
    async with get_session() as s:
        got = (await s.execute(select(Message.message_id, func.count()).where(
            Message.account_id == A, Message.message_id.in_([i for i in ids if i is not None]))
            .group_by(Message.message_id))).all()
    return {mid: n for mid, n in got}


def _cursor_file() -> Path:
    return account_registry.account_dir(A) / CURSOR_FILENAME


def _cursor(fan_uuid: str) -> int | None:
    got = json.loads(_cursor_file().read_text())["cursors"].get(str(_fan(fan_uuid)))
    return max(got["edge"]) if got else None


@contextlib.contextmanager
def _batch_fails_for(fan: str):
    real = FAKE._batch

    def failing(c, body):
        r = real(c, body)
        got = r.json()
        if fan not in got.get("byChat", {}):
            return r
        got["byChat"][fan] = {"error": "internal"}
        return _Response(r.status_code, got)

    FAKE._batch = failing
    try:
        yield
    finally:
        FAKE._batch = real


async def case_a_has_more_chat_a_failed_chat_and_a_mass_chat_are_each_read_alone_unmarked_and_end_complete():
    more_fan, fail_fan, mass_fan = _new_fan(0x21), _new_fan(0x22), _new_fan(0x23)
    burst = [_uuid(0x108, i) for i in range(2 * PAGE_MAX + 5)]
    failed, mass = _uuid(0x108, 0x200), _uuid(0x108, 0x201)
    async with _pumping() as ticker:
        for i, u in enumerate(burst):
            FAKE.add_message(A, more_fan, u, AT + timedelta(seconds=i), from_creator=False, text=f"burst {i}")
        FAKE.add_message(A, fail_fan, failed, AT, from_creator=False, text="in a failed batch")
        FAKE._append(A, mass_fan, mass, AT, from_creator=True, text="to everyone", type="BROADCAST")
        start = len(FAKE.calls)
        with _batch_fails_for(fail_fan):
            await ticker.tick()
        await ticker.tick()
        calls = FAKE.calls[start:]
        assert _poller()._solo == {}, _poller()._solo
    reads = {f: _thread_reads(calls, f) for f in (more_fan, fail_fan, mass_fan)}
    assert [q["markAsRead"] for qs in reads.values() for q in qs] == ["false"] * 4, reads
    assert len(reads[more_fan]) == 2 and all("sentBefore" in q for q in reads[more_fan]), reads[more_fan]
    assert (len(reads[fail_fan]), len(reads[mass_fan])) == (1, 1), reads
    live = [_msg(u) for u in burst] + [_msg(failed)]
    assert sorted(_frame_ids()) == sorted(live), (len(_frame_ids()), len(live))
    assert sorted(m for _a, _f, m in _hooked) == sorted(live), len(_hooked)
    assert await _row_counts(live + [_msg(mass)]) == {m: 1 for m in live + [_msg(mass)]}
    assert (_cursor(more_fan), _cursor(fail_fan), _cursor(mass_fan)) == (_msg(burst[-1]), _msg(failed), _msg(mass))


async def case_b_an_off_page_chat_marked_unread_shows_unread_after_the_next_60_s_unread_read():
    unread_total.ENABLED = True
    try:
        await _off_page_marked_unread()
    finally:
        unread_total.ENABLED = False


async def _off_page_marked_unread():
    target = _new_fan(0x30)
    FAKE.add_message(A, target, _uuid(0x109, 0), AT + timedelta(hours=1), from_creator=False, text="read later")
    async with _pumping() as ticker:
        await ticker.tick()
        await _seed_chat(target)
        assert await _unread(target) == 1
        FAKE._read_all(FAKE.creators[A], target)
        await ticker.tick()
        await ticker.tick()
        for i in range(PAGE_MAX + 2):
            fan = _new_fan(0x100 + i)
            FAKE.add_message(A, fan, _uuid(0x109, 0x100 + i), AT + timedelta(hours=2, seconds=i), from_creator=True,
                             text="pushes the target off the first page")
        for _ in range(3):
            await ticker.tick()
        listed = fanvue_backend.get_client(A).list_chats(limit=PAGE_MAX)["list"]
        assert _fan(target) not in {r["withUser"]["id"] for r in listed}, "the target is still on the first page"
        assert await _unread(target) == 0
        FAKE.creators[A].marked_unread.add(target)
        before = _unread_reads()
        await ticker.tick()
        assert _unread_reads() == before and await _unread(target) == 0, "the unread read ran inside 60 s"
        CLOCK.sleep(60)
        await ticker.tick()
        assert _unread_reads() == before + 1
        assert await _unread(target) == 1, await _unread(target)
        truth = FAKE._unread_counts(FAKE.creators[A]).json()
        counts = [f["chat_messages"] for f in _frames if "chat_messages" in f]
        assert counts and counts[-1] == truth["unreadChatsCount"] > 0, (counts, truth)
        assert badge_reads._counter.get(A) == truth["unreadChatsCount"], (badge_reads._counter.get(A), truth)


async def _seed_chat(fan: str) -> None:
    row = next(r for r in fanvue_backend.get_client(A).list_chats(limit=PAGE_MAX)["list"]
               if r["withUser"]["id"] == _fan(fan))
    head = read_flip.Head.from_row(row)
    async with get_session() as s:
        s.add(Chat(account_id=A, fan_id=_fan(fan), last_message_id=head.last_message_id,
                   last_message_at=head.last_message_at, unread_count=row["unreadMessagesCount"]))
        await s.commit()


def _unread_reads() -> int:
    return sum(1 for c in FAKE.calls if c[:2] == ("GET", "/v1/chats/unread"))


async def _unread(fan: str) -> int | None:
    async with get_session() as s:
        return (await s.execute(select(Chat.unread_count).where(
            Chat.account_id == A, Chat.fan_id == _fan(fan)))).scalar()


def _cost(path: str, body) -> int:
    if path == "/v1/chats/messages/batch":
        return min(20, max(1, -(-len(body["chatUuids"]) // BATCH_CHATS_PER_POINT)))
    if path == "/v1/chats/mass-messages":
        return -(-int(body["size"]) // MASS_HISTORY_ROWS_PER_POINT)
    return 1


def _windows(metered: list[tuple[float, str, str, object]]) -> list[tuple[float, int, list]]:
    out: list[tuple[float, int, list]] = []
    for at, _method, path, body in metered:
        if not path.startswith("/v1/"):
            continue
        if not out or at >= out[-1][0] + WINDOW_S:
            out.append((at, 0, []))
        start, spent, calls = out[-1]
        out[-1] = (start, spent + _cost(path, body), calls + [(at, path)])
    return out


async def case_c_an_hour_never_spends_past_p2_and_unused_p3_defers_into_the_next_window_and_idles_at_30_s():
    steady = [_new_fan(0x300 + i) for i in range(12)]
    bursts = [_new_fan(0x400 + i) for i in range(6)]
    masses = [_new_fan(0x500 + i) for i in range(40)]
    live: list[str] = []
    mass_rows: list[str] = []
    base = AT + timedelta(days=10)
    async with _pumping() as ticker:
        start_skip, asked = CLOCK.skipped, len(ticker.asked)
        t0 = CLOCK.now()
        await ticker.tick()
        for n in range(30):
            at = base + timedelta(seconds=10 * n)
            for k in range(4):
                u = _uuid(0x10B, n * 16 + k)
                FAKE.add_message(A, steady[(n * 4 + k) % len(steady)], u, at, from_creator=False, text=f"steady {n}")
                live.append(u)
            if n == 10:
                spike_at = CLOCK.now()
                for b, fan in enumerate(bursts):
                    for i in range(5 * PAGE_MAX):
                        u = _uuid(0x10C, b * 1000 + i)
                        FAKE.add_message(A, fan, u, at + timedelta(milliseconds=i), from_creator=False, text="spike")
                        live.append(u)
                for m, fan in enumerate(masses):
                    u = _uuid(0x10D, m)
                    FAKE._append(A, fan, u, at, from_creator=True, text="mass", type="BROADCAST")
                    mass_rows.append(u)
            await ticker.tick()
        while CLOCK.now() - t0 < 3600:
            await ticker.tick()
        assert _poller()._solo == {}, _poller()._solo
        waited = CLOCK.skipped - start_skip - sum(ticker.asked[asked:])
        metered = _metered[ticker.metered_from:]
    assert abs(waited) < 1e-6, f"an admit waited {waited:.1f} s: the poller blocked on its share"
    windows = _windows(metered)
    assert max(spent for _s, spent, _c in windows) <= P2_ROOM, [spent for _s, spent, _c in windows]
    spike = next(i for i, (s, _n, _c) in enumerate(windows) if s <= spike_at < s + WINDOW_S or s > spike_at)
    solo = {f"/v1/chats/{f}/messages" for f in bursts + masses}
    in_window = [sum(1 for _at, p in calls if p in solo) for _s, _n, calls in windows]
    assert in_window[spike] and in_window[spike + 1], ("no continuation deferred into the next window", in_window)
    busy = [i for i, n in enumerate(in_window) if n]
    assert busy == list(range(spike, busy[-1] + 1)), ("a window with room skipped the deferred reads", in_window)
    assert sum(in_window) <= sum(P2_ROOM for _ in busy), in_window
    assert ticker.asked[-10:] == [30.0] * 10 and TICK_S in ticker.asked, ticker.asked
    ids = [_msg(u) for u in live]
    assert None not in ids, sum(i is None for i in ids)
    stored = [*ids, *(_msg(u) for u in mass_rows)]
    got = await _row_counts(stored)
    assert got == {m: 1 for m in stored}, {m: got.get(m) for m in stored if got.get(m) != 1}
    assert sorted(m for _a, _f, m in _hooked) == sorted(ids), (len(_hooked), len(ids))


async def case_d_two_messages_in_one_ms_across_a_page_boundary_keep_their_aliases_on_re_read():
    fan = _new_fan(0x40)
    small, big = _uuid(0x106, 0x500), _uuid(0x106, 0x501)
    newer = [_uuid(0x106, 0x600 + i) for i in range(PAGE_MAX - 1)]
    at = AT + timedelta(days=20)
    async with _pumping() as ticker:
        FAKE.add_message(A, fan, small, at, from_creator=False, text="tie, smaller uuid")
        FAKE.add_message(A, fan, big, at, from_creator=False, text="tie, larger uuid")
        for i, u in enumerate(newer):
            FAKE.add_message(A, fan, u, at + timedelta(seconds=i + 1), from_creator=False, text=f"newer {i}")
        await ticker.tick()
        await ticker.tick()
        first = (_msg(small), _msg(big))
        again = fanvue_backend.get_client(A).thread_page(_fan(fan), before_ms=fanvue_ids.sent_ms(first[1]) + 1)[0]
    assert fanvue_ids.sent_ms(first[0]) == fanvue_ids.sent_ms(first[1]) and first[0] < first[1], first
    assert [r["id"] for r in again if r["id"] in first] == list(first), again
    ids = [*first, *(_msg(u) for u in newer)]
    assert sorted(_frame_ids()) == sorted(ids), len(_frame_ids())
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_admission_refusal_does_not_spend_gap_attempts():
    fan = _new_fan(0x72)
    at = AT + timedelta(days=33)
    missing = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F2), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    async with _pumping():
        poll = _poller()
        wait = poll._pending[missing] = fanvue_poll._Wait(_fan(fan), fanvue_ids.sent_ms(missing), None, False, sent=2, gap=True)
        real = poll._thread

        def shed(*args):
            raise fanvue_client.FanvueRateLimited("GET", "/v1/chats/{fan}/messages", None, "admission_shed")

        poll._thread = shed
        try:
            for _ in range(3):
                CLOCK.sleep(60)
                assert [frame async for frame in poll._sweep(set())] == []
        finally:
            poll._thread = real
        assert wait.gap_reads == 0


async def case_a_permanent_404_gap_is_dropped_and_never_starves_a_later_gap():
    first, second = _new_fan(0x73), _new_fan(0x74)
    at = AT + timedelta(days=34)
    gone = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F3), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    later = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F4),
                                sent_at_ms=fanvue_ids.iso_ms((at + timedelta(seconds=1)).isoformat()))
    async with _pumping():
        poll = _poller()
        poll._pending[gone] = fanvue_poll._Wait(_fan(first), fanvue_ids.sent_ms(gone), None, False, sent=2, gap=True)
        waiting = poll._pending[later] = fanvue_poll._Wait(_fan(second), fanvue_ids.sent_ms(later), None, False,
                                                          sent=2, gap=True)
        real = poll._thread
        read: list[int] = []

        def thread(fan, before_ms):
            read.append(fan)
            if fan == _fan(first):
                raise fanvue_client.FanvueNotFound("GET", "/v1/chats/{fan}/messages", 404)
            return real(fan, before_ms)

        poll._thread = thread
        try:
            for _ in range(6):
                CLOCK.sleep(60)
                assert [frame async for frame in poll._sweep(set())] == []
        finally:
            poll._thread = real
        assert gone not in poll._pending
        assert read.count(_fan(first)) == 1 and _fan(second) in read, read
        assert waiting.gap_reads >= 1


async def case_an_upstream_gap_failure_counts_and_lets_later_gaps_run():
    first, second = _new_fan(0x75), _new_fan(0x76)
    at = AT + timedelta(days=35)
    broken = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F5), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    later = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F6),
                                sent_at_ms=fanvue_ids.iso_ms((at + timedelta(seconds=1)).isoformat()))
    async with _pumping():
        poll = _poller()
        wait = poll._pending[broken] = fanvue_poll._Wait(_fan(first), fanvue_ids.sent_ms(broken), None, False,
                                                         sent=2, gap=True)
        poll._pending[later] = fanvue_poll._Wait(_fan(second), fanvue_ids.sent_ms(later), None, False, sent=2, gap=True)
        real = poll._thread
        read: list[int] = []

        def thread(fan, before_ms):
            read.append(fan)
            if fan == _fan(first):
                raise fanvue_client.FanvueUnavailable("GET", "/v1/chats/{fan}/messages", 503)
            return real(fan, before_ms)

        poll._thread = thread
        try:
            CLOCK.sleep(60)
            assert [frame async for frame in poll._sweep(set())] == []
        finally:
            poll._thread = real
        mine = [f for f in read if f in (_fan(first), _fan(second))]
        assert wait.gap_reads == 1 and mine == [_fan(first), _fan(second)], (wait.gap_reads, read)
        poll._pending.pop(broken, None)
        poll._pending.pop(later, None)


async def case_a_429_on_a_gap_backs_off_uncharged_and_the_next_sweep_reads_the_later_gap_first():
    first, second = _new_fan(0x77), _new_fan(0x78)
    at = AT + timedelta(days=36)
    limited = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F7), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    later = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F8),
                                sent_at_ms=fanvue_ids.iso_ms((at + timedelta(seconds=1)).isoformat()))
    async with _pumping():
        poll = _poller()
        wait = poll._pending[limited] = fanvue_poll._Wait(_fan(first), fanvue_ids.sent_ms(limited), None, False,
                                                          sent=2, gap=True)
        waiting = poll._pending[later] = fanvue_poll._Wait(_fan(second), fanvue_ids.sent_ms(later), None, False,
                                                          sent=2, gap=True)
        real = poll._thread
        read: list[int] = []

        def thread(fan, before_ms):
            read.append(fan)
            if fan == _fan(first):
                raise fanvue_client.FanvueRateLimited("GET", "/v1/chats/{fan}/messages", 429)
            return real(fan, before_ms)

        poll._thread = thread
        try:
            for _ in range(2):
                CLOCK.sleep(60)
                assert [frame async for frame in poll._sweep(set())] == []
        finally:
            poll._thread = real
        mine = [f for f in read if f in (_fan(first), _fan(second))]
        assert mine == [_fan(first), _fan(second), _fan(first)], read
        assert wait.gap_reads == 0 and waiting.gap_reads == 1, (wait.gap_reads, waiting.gap_reads)
        poll._pending.pop(limited, None)
        poll._pending.pop(later, None)


async def case_a_gap_that_429s_every_sweep_still_lets_rotation_run_and_expires_within_8_sweeps():
    fan = _new_fan(0x79)
    at = AT + timedelta(days=37)
    limited = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F9), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    async with _pumping():
        poll = _poller()
        poll._pending[limited] = fanvue_poll._Wait(_fan(fan), fanvue_ids.sent_ms(limited), None, False, sent=2, gap=True)
        real = poll._thread

        def thread(f, before_ms):
            if f == _fan(fan):
                raise fanvue_client.FanvueRateLimited("GET", "/v1/chats/{fan}/messages", 429)
            return real(f, before_ms)

        poll._thread = thread
        rotated, swept = 0, 0
        try:
            while limited in poll._pending and swept < 8:
                CLOCK.sleep(60)
                before = poll._rotated_at
                assert [frame async for frame in poll._sweep(set())] == []
                rotated += poll._rotated_at != before
                swept += 1
                assert [frame async for frame in poll._settle()] == []
        finally:
            poll._thread = real
            poll._pending.pop(limited, None)
        assert rotated == swept and swept < 8, (rotated, swept)


async def case_a_gap_the_provider_429s_every_sweep_still_advances_rotation_and_expires_within_8_sweeps():
    fan = _new_fan(0x7A)
    at = AT + timedelta(days=38)
    limited = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7FA), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    async with _pumping():
        poll = _poller()
        poll._pending[limited] = fanvue_poll._Wait(_fan(fan), fanvue_ids.sent_ms(limited), None, False, sent=2, gap=True)
        FAKE.fail(429, {"error": "rate_limited"}, path=f"/v1/chats/{fan}/messages", headers={"Retry-After": "1"},
                  times=50)
        rotated, swept = 0, 0
        try:
            while limited in poll._pending and swept < 8:
                CLOCK.sleep(60)
                before = poll._rotated_at
                assert [frame async for frame in poll._sweep(set())] == []
                rotated += poll._rotated_at != before
                swept += 1
                assert [frame async for frame in poll._settle()] == []
        finally:
            poll._pending.pop(limited, None)
            FAKE._fails[:] = [f for f in FAKE._fails if f[0] != f"/v1/chats/{fan}/messages"]
        assert rotated == swept and swept < 8, (rotated, swept)


async def case_a_local_admission_shed_on_a_gap_never_charges_it():
    fan = _new_fan(0x7B)
    at = AT + timedelta(days=39)
    shed = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7FB), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    async with _pumping():
        poll = _poller()
        wait = poll._pending[shed] = fanvue_poll._Wait(_fan(fan), fanvue_ids.sent_ms(shed), None, False, sent=2, gap=True)
        reads = len(FAKE.requests)
        try:
            with patch.object(fanvue_client.Admission, "try_admit", lambda *_a, **_k: None):
                for _ in range(fanvue_poll.GAP_MAX_READS * fanvue_poll.GAP_LIMITED_PER_READ + 1):
                    CLOCK.sleep(60)
                    assert [frame async for frame in poll._sweep(set())] == []
            assert (wait.limited, wait.gap_reads, len(FAKE.requests)) == (0, 0, reads), (wait, FAKE.requests[reads:])
            assert shed in poll._pending
        finally:
            poll._pending.pop(shed, None)


async def case_a_missing_gap_expires_without_pinning_the_chat_cursor():
    from fanvue_poll import _Wait

    fan = _new_fan(0x71)
    at = AT + timedelta(days=32)
    missing = fanvue_ids.to_alias(A, "message", _uuid(0x106, 0x7F0), sent_at_ms=fanvue_ids.iso_ms(at.isoformat()))
    later = _uuid(0x106, 0x7F1)
    async with _pumping() as ticker:
        _poller()._pending[missing] = _Wait(_fan(fan), fanvue_ids.sent_ms(missing), None, False, sent=2, gap=True)
        FAKE.add_message(A, fan, later, at + timedelta(minutes=1), from_creator=False, text="later than the gap")
        await ticker.tick()
        await ticker.tick()
        assert _cursor(fan) == _msg(later), (_cursor(fan), _msg(later), _poller()._solo)
        assert missing in _poller()._pending, _poller()._pending
        for _ in range(3):
            CLOCK.sleep(60)
            await ticker.tick()
        assert missing not in _poller()._pending, _poller()._pending[missing]
    assert str(missing) not in json.loads(_cursor_file().read_text())["gaps"]


async def case_e_a_durable_gap_is_swept_each_minute_until_its_row_commits():
    fan = _new_fan(0x41)
    FAKE.add_message(A, fan, _uuid(0x106, 0x700), AT + timedelta(days=30), from_creator=False, text="anchor")
    held_at = AT + timedelta(days=29, hours=12)
    held = _uuid(0x106, 0x6FF)
    FAKE.add_message(A, fan, held, held_at, from_creator=False, text="a gap from before the restart")
    async with _pumping() as ticker:
        await ticker.tick()
    alias = fanvue_ids.to_alias(A, "message", held, sent_at_ms=fanvue_ids.iso_ms(held_at.isoformat()))
    async with get_session() as s:
        await s.execute(Message.__table__.delete().where(Message.account_id == A, Message.message_id == alias))
    from automations import scrape_chats
    scrape_chats._SEEN_PAGE_ROWS.clear()
    doc = json.loads(_cursor_file().read_text())
    doc["gaps"] = {str(alias): [_fan(fan), fanvue_ids.sent_ms(alias)]}
    _cursor_file().write_text(json.dumps(doc))
    path = f"/v1/chats/{fan}/messages"
    FAKE.fail(503, {"error": "unavailable"}, path=path, times=1)
    async with _pumping() as ticker:
        start = len(FAKE.calls)
        await ticker.tick()
        assert await _row_counts([alias]) == {}, "the failed sweep stored the row"
        await ticker.tick()
        assert len(_thread_reads(FAKE.calls[start:], fan)) == 0, "the gap was swept again inside a minute"
        CLOCK.sleep(60)
        await ticker.tick()
        await ticker.tick()
        sweeps = _thread_reads(FAKE.calls[start:], fan)
    assert [q["markAsRead"] for q in sweeps] == ["false"] and "sentBefore" in sweeps[0], sweeps
    assert await _row_counts([alias]) == {alias: 1}
    assert json.loads(_cursor_file().read_text())["gaps"] == {}
    assert alias not in _frame_ids() and _hooked == [], (_frame_ids(), _hooked)


async def case_f_a_lone_smaller_sibling_landing_after_the_larger_committed_is_recovered_once():
    fan = _new_fan(0x42)
    small, big = _uuid(0x106, 0x800), _uuid(0x106, 0x801)
    at = AT + timedelta(days=40)
    async with _pumping() as ticker:
        FAKE.add_message(A, fan, big, at, from_creator=False, text="larger uuid, first to land")
        await ticker.tick()
        await ticker.tick()
        assert _cursor(fan) == _msg(big)
        FAKE.add_message(A, fan, small, at, from_creator=False, text="smaller uuid, same ms, late")
        await ticker.tick()
        assert _msg(small) is None, "the head did not move, yet the chat was read"
        CLOCK.sleep(30)
        await ticker.tick()
        await ticker.tick()
        await ticker.tick()
    assert sorted(_frame_ids()) == sorted([_msg(big), _msg(small)]), _frame_ids()
    assert sorted(m for _a, _f, m in _hooked) == sorted([_msg(big), _msg(small)]), _hooked
    assert await _row_counts([_msg(big), _msg(small)]) == {_msg(big): 1, _msg(small): 1}


async def case_g_a_live_row_whose_frames_never_commit_becomes_a_gap_the_sweep_commits_once():
    fan = _new_fan(0x43)
    at = AT + timedelta(days=50)
    lost = _uuid(0x106, 0x901)
    async with _pumping() as ticker:
        FAKE.add_message(A, fan, _uuid(0x106, 0x900), at, from_creator=False, text="anchor g")
        await ticker.tick()
        await ticker.tick()
        _dropping.add("frames lost")
        try:
            FAKE.add_message(A, fan, lost, at + timedelta(seconds=1), from_creator=False, text="frames lost")
            for _ in range(4):
                await ticker.tick()
            CLOCK.sleep(60)
            await ticker.tick()
            await ticker.tick()
        finally:
            _dropping.clear()
    alias = _msg(lost)
    assert _frame_ids().count(alias) == 2, _frame_ids()
    assert await _row_counts([alias]) == {alias: 1}, _thread_reads(FAKE.calls, fan)
    assert json.loads(_cursor_file().read_text())["gaps"] == {}
    assert alias not in [m for _a, _f, m in _hooked], _hooked


async def case_h_a_walk_cut_by_a_restart_resumes_down_to_the_durable_cursor_and_lands_every_row():
    known, cold = _new_fan(0x50), _new_fan(0x51)
    at = AT + timedelta(days=60)
    anchor = _uuid(0x10E, 0)
    FAKE.add_message(A, known, anchor, at, from_creator=False, text="anchor h")
    async with _pumping() as ticker:
        await ticker.tick()
    assert _cursor(known) == _msg(anchor)
    burst = {f: [_uuid(0x10E, 0x1000 * (k + 1) + i) for i in range(120)] for k, f in enumerate((known, cold))}
    async with _pumping() as ticker:
        for k, (f, us) in enumerate(burst.items()):
            for i, u in enumerate(us):
                FAKE.add_message(A, f, u, at + timedelta(minutes=1 + k, seconds=i), from_creator=False, text=f"h {i}")
        for f in burst:
            FAKE.fail(503, {"error": "unavailable"}, path=f"/v1/chats/{f}/messages", times=50)
        try:
            await ticker.tick()
            assert all(_msg(us[-1]) for us in burst.values()) and not all(_msg(us[0]) for us in burst.values())
        finally:
            FAKE._fails.clear()
    async with _pumping() as ticker:
        for _ in range(4):
            await ticker.tick()
    ids = [_msg(u) for us in burst.values() for u in us]
    assert None not in ids, sum(i is None for i in ids)
    got = await _row_counts(ids)
    assert got == {m: 1 for m in ids}, len(got)
    assert _cursor(known) == _msg(burst[known][-1]) and _cursor(cold) == _msg(burst[cold][-1])


async def case_i_a_mass_hidden_behind_a_later_dm_is_stored_whether_the_batch_is_short_or_full():
    short, full = _new_fan(0x52), _new_fan(0x53)
    at = AT + timedelta(days=70)
    for f, u in ((short, _uuid(0x10F, 0)), (full, _uuid(0x10F, 1))):
        FAKE.add_message(A, f, u, at, from_creator=False, text="anchor i")
    mass_short, mass_full = _uuid(0x10F, 0x10), _uuid(0x10F, 0x11)
    dms = [_uuid(0x10F, 0x100 + i) for i in range(PAGE_MAX + 10)]
    async with _pumping() as ticker:
        await ticker.tick()
        t = at + timedelta(minutes=1)
        FAKE.add_mass(A, _uuid(0x10F, 0x20), t, text="to everyone i")
        FAKE._append(A, short, mass_short, t, from_creator=True, text="to everyone i", type="BROADCAST")
        FAKE.add_message(A, short, _uuid(0x10F, 0x30), t + timedelta(seconds=5), from_creator=False, text="dm after")
        for i, u in enumerate(dms):
            if i == len(dms) - 5:
                FAKE._append(A, full, mass_full, t + timedelta(seconds=i), from_creator=True, text="to everyone i",
                             type="BROADCAST")
            FAKE.add_message(A, full, u, t + timedelta(seconds=i, milliseconds=1), from_creator=False, text=f"dm {i}")
        for _ in range(3):
            await ticker.tick()
    stored = [_msg(mass_short), _msg(mass_full), _msg(_uuid(0x10F, 0x30)), *(_msg(u) for u in dms)]
    assert None not in stored, stored[:2]
    assert await _row_counts(stored) == {m: 1 for m in stored}
    assert _msg(mass_short) not in _frame_ids() and _msg(mass_full) not in _frame_ids()


async def case_k_a_full_batch_page_without_has_more_holds_the_cursor_and_walks():
    fan = _new_fan(0x54)
    at = AT + timedelta(days=80)
    FAKE.add_message(A, fan, _uuid(0x110, 0), at, from_creator=False, text="anchor k")
    rows = [_uuid(0x110, 0x100 + i) for i in range(PAGE_MAX + 20)]
    real = FAKE._batch

    def no_more(c, body):
        r = real(c, body)
        got = r.json()
        for v in got.get("byChat", {}).values():
            v.pop("hasMore", None)
        return _Response(r.status_code, got)

    async with _pumping() as ticker:
        await ticker.tick()
        for i, u in enumerate(rows):
            FAKE.add_message(A, fan, u, at + timedelta(minutes=1, seconds=i), from_creator=False, text=f"k {i}")
        FAKE._batch = no_more
        try:
            for _ in range(3):
                await ticker.tick()
        finally:
            FAKE._batch = real
    ids = [_msg(u) for u in rows]
    assert None not in ids, sum(i is None for i in ids)
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_m_a_failed_unread_count_is_retried_next_tick_not_a_minute_later():
    async with _pumping() as ticker:
        CLOCK.sleep(UNREAD_EVERY_S)
        FAKE.fail(503, {"error": "unavailable"}, path="/v1/chats/unread", times=1)
        before = _unread_reads()
        await ticker.tick()
        assert _unread_reads() == before + 1
        await ticker.tick()
        assert _unread_reads() == before + 2, "the failed unread count waited a full interval"


def _budget(lo: int, hi: int) -> list[tuple[int, int]]:
    out: list[tuple[float | None, int, int]] = []
    for (_at, _method, path, body), base, ends in zip(_metered[lo:hi], _in_purse[lo:hi], _ends[lo:hi]):
        if not path.startswith("/v1/"):
            continue
        if not out or ends != out[-1][0]:
            out.append((ends, 0, 0))
        start, spent, total = out[-1]
        cost = _cost(path, body)
        out[-1] = (start, spent + cost * base, total + cost)
    return [(b, t) for _s, b, t in out]


@contextlib.contextmanager
def _p3_taken():
    real = fanvue_client._Bucket._free

    def free(self):
        got = real(self)
        got[P3] = 0
        return got

    fanvue_client._Bucket._free = free
    try:
        yield
    finally:
        fanvue_client._Bucket._free = real


async def _worst_minutes(ticker, n: int, tag: int, at) -> list[str]:
    fans = [_new_fan(tag * 0x100 + i) for i in range(70)]
    rows: list[str] = []
    for tick in range(6 * n):
        t = at + timedelta(seconds=10 * tick)
        if tick % 6 == 0:
            FAKE.add_mass(A, _uuid(tag, 0xF000 + tick), t, text="mass l")
        for k, fan in enumerate(fans[(tick % 2) * 10:][:60]):
            if tick % 6 == 0 and k < 5:
                FAKE._append(A, fan, _uuid(tag, 0xE000 + tick * 8 + k), t, from_creator=True, text="mass l",
                             type="BROADCAST")
            for i in range(PAGE_MAX + 5 if k < 2 else 1):
                u = _uuid(tag, tick * 0x400 + k * 0x40 + i % 0x40 + (i // 0x40) * 0x10000)
                FAKE.add_message(A, fan, u, t + timedelta(milliseconds=10 * i + 1), from_creator=False, text="l")
                if k == 3:
                    FAKE.add_chat_media(A, fan, _uuid(tag + 1, tick * 0x400 + k * 0x40 + i), u, fan, t)
                rows.append(u)
        if tick % 6 == 3:
            FAKE.fail(400, {"error": "invalid_since"}, path="/v1/chats/messages/batch", times=1)
        await ticker.tick()
    return rows


async def case_l_worst_case_minutes_spend_at_most_37_base_points_and_spare_only_from_unused_p3():
    at = AT + timedelta(days=100)
    async with _pumping() as ticker:
        start_skip, asked = CLOCK.skipped, len(ticker.asked)
        first = len(_metered)
        with _p3_taken():
            rows = await _worst_minutes(ticker, 3, 0x120, at)
        mark = len(_metered)
        rows += await _worst_minutes(ticker, 3, 0x130, at + timedelta(minutes=10))
        last = len(_metered)
        for _ in range(60):
            await ticker.tick()
        waited = CLOCK.skipped - start_skip - sum(ticker.asked[asked:])
    assert abs(waited) < 1e-6, f"an admit waited {waited:.1f} s"
    assert not any(_overdrawn[first:last]), "a blocking attempt was sent from an empty purse"
    windows = _budget(first, mark)
    assert max(b for b, _t in windows) <= 37 and max(t for _b, t in windows) <= 40, windows
    windows = _budget(mark, last)
    assert max(b for b, _t in windows) <= 37 and max(t for _b, t in windows) <= P2_ROOM, windows
    assert max(t for _b, t in windows) > 40, ("spare never used with P3 free", windows)
    ids = [_msg(u) for u in rows]
    assert None not in ids, sum(i is None for i in ids)


async def case_n_optional_reads_never_wait_on_a_stale_spare_reading():
    fan = _new_fan(0x55)
    at = AT + timedelta(days=200)
    rows = [_uuid(0x111, i) for i in range(2 * PAGE_MAX)]
    api = fanvue_backend.get_client(A).api
    real = type(api).spare
    async with _pumping() as ticker:
        start_skip, asked = CLOCK.skipped, len(ticker.asked)
        for i, u in enumerate(rows):
            FAKE.add_message(A, fan, u, at + timedelta(seconds=i), from_creator=False, text=f"n {i}")
        type(api).spare = lambda self, *a: 10_000
        try:
            for _ in range(4):
                bucket = api.admission()._buckets["actor"]
                bucket._roll(api.clock())
                bucket.ends = bucket.ends or api.clock() + WINDOW_S
                bucket.external = max(0, bucket.limit - sum(bucket.used) - 3)
                await ticker.tick()
        finally:
            type(api).spare = real
        for _ in range(12):
            await ticker.tick()
        waited = CLOCK.skipped - start_skip - sum(ticker.asked[asked:])
    assert abs(waited) < 1e-6, f"an optional read waited {waited:.1f} s"
    ids = [_msg(u) for u in rows]
    assert None not in ids and await _row_counts(ids) == {m: 1 for m in ids}


async def case_o_an_empty_first_inbox_still_pages_past_the_first_page():
    real = FAKE._chats
    empty = [True]

    def first_empty(c, q):
        if empty[0] and not q.get("filter"):
            return _Response(200, {"data": [], "nextCursor": None, "total": 0})
        return real(c, q)

    at = AT + timedelta(days=300)
    fans = [_new_fan(0x600 + i) for i in range(PAGE_MAX + 5)]
    FAKE._chats = first_empty
    try:
        async with _pumping() as ticker:
            empty[0] = False
            for i, f in enumerate(fans):
                FAKE.add_message(A, f, _uuid(0x112, i), at + timedelta(seconds=i), from_creator=False, text="o")
            for _ in range(12):
                await ticker.tick()
            landed = [_msg(_uuid(0x112, i)) for i in range(len(fans))]
    finally:
        FAKE._chats = real
    assert None not in landed and await _row_counts(landed) == {m: 1 for m in landed}
    assert set(landed) <= {m for _a, _f, m in _hooked}, "a new chat's first message did not go out live"


async def case_p_a_chat_tied_at_the_first_page_edge_is_found_by_the_list_rotation():
    at = AT + timedelta(days=400)
    for i in range(PAGE_MAX):
        FAKE.add_message(A, _new_fan(0x700 + i), _uuid(0x113, i), at, from_creator=False, text="tie p")
    late = _new_fan(0x7FF)
    async with _pumping() as ticker:
        await ticker.tick()
        FAKE.add_message(A, late, _uuid(0x113, 0xFFF), at, from_creator=False, text="tied at rank 51")
        listed = fanvue_backend.get_client(A).list_chats(limit=PAGE_MAX)["list"]
        assert _fan(late) not in {r["withUser"]["id"] for r in listed}
        for _ in range(9):
            await ticker.tick()
    alias = _msg(_uuid(0x113, 0xFFF))
    assert alias is not None and await _row_counts([alias]) == {alias: 1}
    assert alias in _frame_ids(), "the tied first message did not go out live"


async def _tick_until(ticker, hit: asyncio.Event) -> None:
    for _ in range(12):
        ticker._go.set()
        waits = [asyncio.ensure_future(ticker._parked.wait()), asyncio.ensure_future(hit.wait())]
        await asyncio.wait(waits, timeout=60, return_when=asyncio.FIRST_COMPLETED)
        for w in waits:
            w.cancel()
        if hit.is_set():
            return
        ticker._parked.clear()
        await _drain()
    raise AssertionError("the crash point was never reached")


async def case_q_a_kill_after_the_final_walk_page_drops_its_floor_still_lands_the_tail_on_restart():
    cold = _new_fan(0x56)
    at = AT + timedelta(days=500)
    rows = [_uuid(0x114, i) for i in range(120)]
    killed = asyncio.Event()
    real = fanvue_poll.FanvuePoller._take

    async def take(self, got, heads):
        if any(r["id"] == _msg(rows[0]) for rs in got.values() for r in rs):
            killed.set()
            await asyncio.Event().wait()
        return await real(self, got, heads)

    async with _pumping() as ticker:
        for i, u in enumerate(rows):
            FAKE.add_message(A, cold, u, at + timedelta(seconds=i), from_creator=False, text=f"q {i}")
        fanvue_poll.FanvuePoller._take = take
        try:
            await _tick_until(ticker, killed)
        finally:
            fanvue_poll.FanvuePoller._take = real
    assert str(_fan(cold)) in json.loads(_cursor_file().read_text())["walks"], "the floor was dropped before the rows"
    async with _pumping() as ticker:
        for _ in range(4):
            await ticker.tick()
    ids = [_msg(u) for u in rows]
    assert None not in ids, sum(i is None for i in ids)
    assert await _row_counts(ids) == {m: 1 for m in ids}
    assert json.loads(_cursor_file().read_text())["walks"] == {} and _cursor(cold) == _msg(rows[-1])


async def case_r_a_429_retry_is_never_sent_from_an_empty_purse_and_is_retried_next_tick():
    async with _pumping() as ticker:
        CLOCK.sleep(UNREAD_EVERY_S)
        FAKE.fail(429, {"error": "rate_limited"}, path="/v1/chats/unread", headers={"Retry-After": "1"}, times=1)
        before, lo = _unread_reads(), len(_metered)
        await ticker.tick()
        assert _unread_reads() == before + 1, "the 429 retry was sent past its one-point purse"
        await ticker.tick()
        assert _unread_reads() == before + 2, "the 429 unread count waited a full interval"
        hi = len(_metered)
    assert not any(_overdrawn[lo:hi]), [c[2] for c, o in zip(_metered[lo:hi], _overdrawn[lo:hi]) if o]
    unread = [b for c, b in zip(_metered[lo:hi], _blocking[lo:hi]) if c[2] == "/v1/chats/unread"]
    assert unread == [True, False], ("the same-minute retry took a second base point", unread)


async def case_s_a_same_ms_sibling_just_off_a_full_page_is_read_before_the_cursor_passes_its_ms():
    fan = _new_fan(0x57)
    at = AT + timedelta(days=510)
    edge, sibling = _uuid(0x115, 0x21), _uuid(0x115, 0x20)
    newer = [_uuid(0x115, 0x100 + i) for i in range(PAGE_MAX - 1)]
    async with _pumping() as ticker:
        FAKE.add_message(A, fan, _uuid(0x115, 0x10), at - timedelta(seconds=1), from_creator=False, text="anchor s")
        FAKE.add_message(A, fan, edge, at, from_creator=False, text="edge s")
        await ticker.tick()
        await ticker.tick()
        assert _cursor(fan) == _msg(edge)
        FAKE.add_message(A, fan, sibling, at, from_creator=False, text="same ms, smaller uuid, late s")
        for i, u in enumerate(newer):
            FAKE.add_message(A, fan, u, at + timedelta(seconds=i + 1), from_creator=False, text=f"newer s {i}")
        for _ in range(3):
            await ticker.tick()
    ids = [_msg(sibling), *(_msg(u) for u in newer)]
    assert None not in ids, ids[0]
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_t_a_mass_in_the_committed_edge_ms_behind_a_later_dm_is_stored():
    fan = _new_fan(0x58)
    at = AT + timedelta(days=520)
    edge, mass, dm = _uuid(0x116, 0x1), _uuid(0x116, 0x10), _uuid(0x116, 0x20)
    async with _pumping() as ticker:
        FAKE.add_message(A, fan, _uuid(0x116, 0), at - timedelta(seconds=1), from_creator=False, text="anchor t")
        FAKE.add_message(A, fan, edge, at, from_creator=False, text="edge t")
        await ticker.tick()
        await ticker.tick()
        assert _cursor(fan) == _msg(edge)
        FAKE.add_mass(A, _uuid(0x116, 0x30), at - timedelta(seconds=1), text="to everyone t")
        FAKE._append(A, fan, mass, at, from_creator=True, text="to everyone t", type="BROADCAST")
        FAKE.add_message(A, fan, dm, at + timedelta(seconds=5), from_creator=False, text="dm after t")
        for _ in range(3):
            await ticker.tick()
    stored = [_msg(mass), _msg(dm)]
    assert None not in stored, stored
    assert await _row_counts(stored) == {m: 1 for m in stored}
    assert _msg(mass) not in _frame_ids()


async def case_u_only_the_first_batch_of_a_tick_may_block():
    known, cold = _new_fan(0x59), _new_fan(0x5A)
    at = AT + timedelta(days=530)
    async with _pumping() as ticker:
        FAKE.add_message(A, known, _uuid(0x117, 0), at, from_creator=False, text="anchor u")
        FAKE.add_message(A, known, _uuid(0x117, 1), at + timedelta(seconds=1), from_creator=False, text="edge u")
        await ticker.tick()
        await ticker.tick()
        FAKE.add_message(A, known, _uuid(0x117, 2), at + timedelta(minutes=1), from_creator=False, text="known u")
        FAKE.add_message(A, cold, _uuid(0x117, 3), at + timedelta(minutes=1), from_creator=False, text="cold u")
        lo = len(_metered)
        await ticker.tick()
        hi = len(_metered)
    batches = [b for c, b in zip(_metered[lo:hi], _blocking[lo:hi]) if c[2] == "/v1/chats/messages/batch"]
    assert batches == [True, False], batches
    ids = [_msg(_uuid(0x117, 2)), _msg(_uuid(0x117, 3))]
    assert None not in ids and await _row_counts(ids) == {m: 1 for m in ids}


async def case_v_a_solo_that_keeps_failing_does_not_starve_later_solos_or_sweeps():
    bad, good, late = _new_fan(0x5B), _new_fan(0x5C), _new_fan(0x5D)
    at = AT + timedelta(days=540)
    big, small = _uuid(0x118, 0x801), _uuid(0x118, 0x800)
    rows = {f: [_uuid(0x118, 0x1000 * (k + 1) + i) for i in range(PAGE_MAX + 10)] for k, f in enumerate((good, bad))}
    async with _pumping() as ticker:
        FAKE.add_message(A, late, big, at, from_creator=False, text="larger uuid v")
        await ticker.tick()
        await ticker.tick()
        FAKE.add_message(A, late, small, at, from_creator=False, text="smaller uuid v, same ms, late")
        for k, (f, us) in enumerate(rows.items()):
            for i, u in enumerate(us):
                FAKE.add_message(A, f, u, at + timedelta(minutes=1, seconds=i + k), from_creator=False, text=f"v {i}")
        FAKE.fail(503, {"error": "unavailable"}, path=f"/v1/chats/{bad}/messages", times=100)
        try:
            CLOCK.sleep(30)
            for _ in range(3):
                await ticker.tick()
            assert None not in [_msg(u) for u in rows[good]], "a failing solo starved the next one"
            assert _msg(small) is not None, "the sweep did not run"
            assert set(_poller()._solo) == {_fan(bad)}, _poller()._solo
        finally:
            FAKE._fails.clear()
        for _ in range(3):
            await ticker.tick()
    ids = [_msg(small), *(_msg(u) for us in rows.values() for u in us)]
    assert None not in ids, sum(i is None for i in ids)
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_w_a_shed_batch_leaves_its_chats_to_the_next_tick_batch_not_to_solo_reads():
    known, cold = _new_fan(0x5E), _new_fan(0x5F)
    at = AT + timedelta(days=550)
    real = fanvue_client.Admission.try_admit
    async with _pumping() as ticker:
        FAKE.add_message(A, known, _uuid(0x119, 0), at, from_creator=False, text="anchor w")
        FAKE.add_message(A, known, _uuid(0x119, 1), at + timedelta(seconds=1), from_creator=False, text="edge w")
        await ticker.tick()
        await ticker.tick()
        FAKE.add_message(A, known, _uuid(0x119, 2), at + timedelta(minutes=1), from_creator=False, text="known w")
        FAKE.add_message(A, cold, _uuid(0x119, 3), at + timedelta(minutes=1), from_creator=False, text="cold w")
        start = len(FAKE.calls)
        fanvue_client.Admission.try_admit = lambda self, prio, plan, *a, **kw: (
            None if plan.path_template == "/v1/chats/messages/batch" else real(self, prio, plan, *a, **kw))
        try:
            await ticker.tick()
        finally:
            fanvue_client.Admission.try_admit = real
        assert await _row_counts([_msg(_uuid(0x119, 3))]) == {}, "the shed batch was read"
        assert _fan(cold) not in _poller()._solo, "the shed batch turned its chats into solo reads"
        await ticker.tick()
        calls = FAKE.calls[start:]
    assert _thread_reads(calls, cold) == [], _thread_reads(calls, cold)
    ids = [_msg(_uuid(0x119, 2)), _msg(_uuid(0x119, 3))]
    assert None not in ids and await _row_counts(ids) == {m: 1 for m in ids}


async def case_x_a_finished_walk_keeps_its_floor_until_its_last_rows_commit():
    cold = _new_fan(0x60)
    at = AT + timedelta(days=560)
    rows = [_uuid(0x11A, i) for i in range(120)]
    async with _pumping() as ticker:
        for i, u in enumerate(rows):
            FAKE.add_message(A, cold, u, at + timedelta(seconds=i), from_creator=False,
                             text="x tail" if i < 20 else f"x {i}")
        _dropping.add("x tail")
        try:
            await ticker.tick()
            await ticker.tick()
            assert _fan(cold) not in _poller()._solo, _poller()._solo
            assert await _row_counts([_msg(rows[0])]) == {}
        finally:
            _dropping.clear()
    assert str(_fan(cold)) in json.loads(_cursor_file().read_text())["walks"], "the floor went before the tail landed"
    async with _pumping() as ticker:
        for _ in range(4):
            await ticker.tick()
    ids = [_msg(u) for u in rows]
    assert None not in ids, sum(i is None for i in ids)
    assert await _row_counts(ids) == {m: 1 for m in ids}


async def case_y_a_cold_chat_shed_behind_a_busy_known_chat_goes_first_next_tick():
    known, cold = _new_fan(0x61), _new_fan(0x62)
    at = AT + timedelta(days=570)
    real = fanvue_client.Admission.try_admit
    async with _pumping() as ticker:
        FAKE.add_message(A, known, _uuid(0x11B, 0), at, from_creator=False, text="anchor y")
        FAKE.add_message(A, known, _uuid(0x11B, 1), at + timedelta(seconds=1), from_creator=False, text="edge y")
        await ticker.tick()
        await ticker.tick()
        FAKE.add_message(A, cold, _uuid(0x11B, 2), at + timedelta(minutes=1), from_creator=False, text="cold y")
        fanvue_client.Admission.try_admit = lambda self, prio, plan, *a, **kw: (
            None if plan.path_template == "/v1/chats/messages/batch" else real(self, prio, plan, *a, **kw))
        try:
            for i in range(4):
                FAKE.add_message(A, known, _uuid(0x11B, 10 + i), at + timedelta(minutes=2 + i), from_creator=False,
                                 text=f"known y {i}")
                if i == 2:
                    FAKE.add_message(A, cold, _uuid(0x11B, 3), at + timedelta(minutes=2 + i, seconds=1),
                                     from_creator=False, text="cold y again")
                await ticker.tick()
            served = await _row_counts([_msg(_uuid(0x11B, 2)), _msg(_uuid(0x11B, 3))])
            await ticker.tick()
        finally:
            fanvue_client.Admission.try_admit = real
    assert served == {_msg(_uuid(0x11B, 2)): 1, _msg(_uuid(0x11B, 3)): 1}, ("the cold batch shed behind the known chat", served)
    ids = [_msg(_uuid(0x11B, 10 + i)) for i in range(4)]
    assert None not in ids and await _row_counts(ids) == {m: 1 for m in ids}


_harness.run()
