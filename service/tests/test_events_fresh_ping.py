#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
from contextlib import contextmanager  # noqa: E402

import accounts  # noqa: E402
import events  # noqa: E402
import events_wire as ew  # noqa: E402
import shared_refresher  # noqa: E402

A, B, C, D = "9501", "9502", "9503", "9504"
OWNER = "owner-f"
HB = 0.4
STEP = 0.1
SPAN = 1.2


class _Req:
    headers: dict = {}

    async def is_disconnected(self) -> bool:
        return False


@contextmanager
def _setup(on: bool, at_ms: dict[str, int]):
    old = (events._HEARTBEAT_S, shared_refresher.ENABLED, dict(shared_refresher._at_ms), accounts.is_watcher)
    events._HEARTBEAT_S = HB
    shared_refresher.ENABLED = on
    shared_refresher._at_ms.clear()
    shared_refresher._at_ms.update(at_ms)
    accounts.is_watcher = lambda aid: False
    events._subs.clear()
    events._ring = events.ed.Rings(events._EPOCH)
    try:
        yield
    finally:
        events._HEARTBEAT_S, shared_refresher.ENABLED, at, accounts.is_watcher = old
        shared_refresher._at_ms.clear()
        shared_refresher._at_ms.update(at)
        events._subs.clear()


async def _open(gen) -> bytes:
    assert await gen.__anext__() == ew.CONNECTED
    head = await gen.__anext__()
    assert head.startswith(b"event: ping\n") and b"\nid: " in head, head
    return await gen.__anext__()


def _pings(chunks: list[bytes]) -> list[dict]:
    out = []
    for raw in chunks:
        if raw.startswith(b": ping\n\n"):
            line = raw.split(b"\n")[3]
            assert line.startswith(b"data: "), raw
            out.append(json.loads(line[len(b"data: "):]))
    return out


async def _drive(on: bool, *, tab: bool = True, clamp=frozenset({A, B}), frames: bool = True, span: float = SPAN,
                 other_tab=frozenset({C})) -> list[tuple[float, bytes]]:
    other = await events.subscribe("all", accounts=other_tab, tab=True)
    gen = events.sse_stream(_Req(), "all", accounts=clamp, agencies=frozenset({OWNER}), tab=tab)
    assert _pings([await _open(gen)]), "a ping right after the head"
    t0 = time.monotonic()
    got: list[tuple[float, bytes]] = []

    async def read():
        while True:
            chunk = await gen.__anext__()
            got.append((time.monotonic() - t0, chunk))

    reader = asyncio.create_task(read())
    n = 0
    while time.monotonic() - t0 < span:
        if frames:
            n += 1
            await events.broadcast({"api2_chat_message": {"id": n, "fromUser": {"id": 1}}, "__account_id": A})
        await asyncio.sleep(STEP)
    reader.cancel()
    try:
        await reader
    except asyncio.CancelledError:
        pass
    await gen.aclose()
    await events.unsubscribe("all", other)
    return got


async def case_on_busy_stream_still_pings_with_fresh():
    with _setup(True, {A: 111, C: 333, D: 444}):
        got = await _drive(True)
        pings = _pings([c for _, c in got])
        assert sum(1 for c in got if not c[1].startswith(b": ping")) >= 8, "frames flowed all along"
        assert len(pings) >= 2, (len(pings), got)
        assert set(pings[0]) - {"id"} == {"ts", "__st"} and set(pings[1]) - {"id"} == {"ts", "__st"}, pings
        if len(pings) >= 3:
            assert pings[2]["fresh"] == {A: 111}, pings


async def case_on_first_frame_is_a_ping_with_fresh_and_badge():
    import unread_total
    old = (unread_total.ENABLED, dict(unread_total._v), dict(unread_total._shown))
    unread_total.ENABLED = True
    unread_total._v.update({A: 3, C: 9})
    unread_total._shown.update({A: {}, C: {}})
    try:
        with _setup(True, {A: 111, C: 333}):
            other = await events.subscribe("all", accounts=frozenset({C}), tab=True)
            gen = events.sse_stream(_Req(), "all", accounts=frozenset({A, B}), agencies=frozenset({OWNER}), tab=True)
            t0 = time.monotonic()
            first = await _open(gen)
            assert time.monotonic() - t0 < HB / 4, "at connect, not after a heartbeat"
            ping = _pings([first])
            assert ping and set(ping[0]) == {"ts", "fresh", "badge", "id", "__st"}, first
            assert ping[0]["fresh"] == {A: 111} and ping[0]["badge"] == {A: 3}, ping
            assert first == ew.ping(ping[0]["ts"], {A: 111}, {A: 3}, ping[0]["id"]), "the heartbeat ping's own bytes"
            await gen.aclose()
            await events.unsubscribe("all", other)
    finally:
        unread_total.ENABLED = old[0]
        unread_total._v.clear()
        unread_total._v.update(old[1])
        unread_total._shown.clear()
        unread_total._shown.update(old[2])


async def case_off_first_frame_is_a_plain_ping():
    with _setup(False, {A: 111}):
        gen = events.sse_stream(_Req(), "all", accounts=frozenset({A}), agencies=frozenset({OWNER}), tab=True)
        t0 = time.monotonic()
        first = await _open(gen)
        assert time.monotonic() - t0 < HB / 4, "at connect, not after a heartbeat"
        ping = _pings([first])
        assert ping and set(ping[0]) == {"ts", "id", "__st"} and first == ew.ping(ping[0]["ts"], eid=ping[0]["id"]), first
        await gen.aclose()


async def case_off_busy_stream_pings_as_today():
    with _setup(False, {A: 111}):
        got = await _drive(False)
        assert sum(1 for c in got if not c[1].startswith(b": ping")) >= 8, "frames flowed all along"
        assert _pings([c for _, c in got]) == [], got


async def case_off_quiet_stream_ping_is_todays_bytes():
    with _setup(False, {A: 111}):
        got = await _drive(False, frames=False, span=2.5)
        pings = [(t, c) for t, c in got if c.startswith(b": ping")]
        assert pings, got
        head = events.ed.head_id(events._ring)
        for t, c in pings:
            ts = _pings([c])[0]["ts"]
            assert c == ew.ping(ts, eid=head), c
            assert c == b': ping\n\nevent: ping\ndata: ' + json.dumps({"ts": ts, "id": head, "__st": int(ts * 1000)}, separators=(",", ":")).encode() + b'\nid: ' + head.encode() + b'\n\n', c
        assert pings[0][0] >= HB, "never before a heartbeat of silence"


async def case_on_quiet_stream_pings_deltas_only():
    with _setup(True, {A: 111, B: 222}):
        other = await events.subscribe("all", accounts=frozenset({C}), tab=True)
        gen = events.sse_stream(_Req(), "all", accounts=frozenset({A, B}), agencies=frozenset({OWNER}), tab=True)
        try:
            first = _pings([await _open(gen)])[0]
            assert first["fresh"] == {A: 111, B: 222}, first
            second = _pings([await gen.__anext__()])[0]
            assert set(second) == {"ts", "id", "__st"}, second
            shared_refresher._at_ms[A] = 999
            third = _pings([await gen.__anext__()])[0]
            assert third["fresh"] == {A: 999}, third
            fourth = _pings([await gen.__anext__()])[0]
            assert fourth["fresh"] == {A: 999, B: 222}, fourth
            fifth = _pings([await gen.__anext__()])[0]
            assert set(fifth) == {"ts", "id", "__st"}, fifth
        finally:
            await gen.aclose()
            await events.unsubscribe("all", other)


async def case_fresh_holds_only_tracked_creators_in_the_clamp():
    with _setup(True, {A: 111, B: 222, C: 333, D: 444}):
        other = await events.subscribe("all", accounts=frozenset({A, C}), tab=True)
        gen = events.sse_stream(_Req(), "all", accounts=frozenset({A, D}), agencies=frozenset({OWNER}), tab=False)
        try:
            first = _pings([await _open(gen)])[0]
            assert first["fresh"] == {A: 111}, first
        finally:
            await gen.aclose()
            await events.unsubscribe("all", other)


async def case_on_with_nothing_confirmed_carries_empty_fresh():
    with _setup(True, {}):
        gen = events.sse_stream(_Req(), "all", accounts=frozenset({A, B}), agencies=frozenset({OWNER}), tab=True)
        try:
            first = _pings([await _open(gen)])[0]
            assert first["fresh"] == {}, first
        finally:
            await gen.aclose()


async def case_ping_writes_no_ring_entry():
    with _setup(True, {A: 111}):
        ring = events._ring
        got = await _drive(True, frames=False, span=1.5)
        assert _pings([c for _, c in got]), got
        assert events._ring is ring and ring.seq == 0 and not ring.rings, "a ping is no event"


def case_wire_ping():
    assert ew.ping(1700000000.5) == b': ping\n\nevent: ping\ndata: {"ts":1700000000.5,"__st":1700000000500}\n\n'
    assert ew.ping(1700000000.5, {A: 111}) == (
        b': ping\n\nevent: ping\ndata: {"ts":1700000000.5,"fresh":{"9501":111},"__st":1700000000500}\n\n')
    assert ew.ping(1.0, {}) == b': ping\n\nevent: ping\ndata: {"ts":1.0,"fresh":{},"__st":1000}\n\n'
    assert ew.ping(1.0, eid="e1.7") == b': ping\n\nevent: ping\ndata: {"ts":1.0,"id":"e1.7","__st":1000}\nid: e1.7\n\n'
    assert ew.head("e1.7", 5) == b'event: ping\ndata: {"id":"e1.7","__st":5}\nid: e1.7\n\n'


async def _first_ping(scope: str, *, chatter: str | None = None) -> dict:
    gen = events.sse_stream(_Req(), scope, accounts=frozenset({A, B}), agencies=frozenset({OWNER}), tab=True,
                            chatter=chatter)
    try:
        ping = _pings([await _open(gen)])
        assert ping, "a ping right after the head"
        return ping[0]
    finally:
        await gen.aclose()


async def case_bound_chatter_ping_carries_no_badge_version_of_a_bound_creator():
    import split_inbox
    import unread_total
    old = (unread_total.ENABLED, dict(unread_total._v), dict(unread_total._shown), split_inbox.bound_cached)
    unread_total.ENABLED = True
    unread_total._v.update({A: 3, B: 5})
    unread_total._shown.update({A: {}, B: {}})
    split_inbox.bound_cached = lambda chatter, aid: chatter == "ch-bound" and aid == A
    try:
        with _setup(True, {A: 111, B: 222}):
            for scope in ("badges", f"model:{A}", "all"):
                assert (await _first_ping(scope, chatter="ch-bound"))["badge"] == {B: 5}, scope
                assert (await _first_ping(scope, chatter="ch-free"))["badge"] == {A: 3, B: 5}, scope
                assert (await _first_ping(scope))["badge"] == {A: 3, B: 5}, scope
    finally:
        unread_total.ENABLED = old[0]
        unread_total._v.clear()
        unread_total._v.update(old[1])
        unread_total._shown.clear()
        unread_total._shown.update(old[2])
        split_inbox.bound_cached = old[3]


_harness.run()
