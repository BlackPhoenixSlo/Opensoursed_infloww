#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import queue  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from _sse import is_head, next_non_ping  # noqa: E402

import events  # noqa: E402
import events_decide as ed  # noqa: E402
import events_ring_store as rs  # noqa: E402
import events_wire as ew  # noqa: E402

rs.SCAN_S = 0.05
A, B = "9101", "9102"
OWNER = "owner-1"
SERVICE = Path(__file__).resolve().parents[1]
RELAY = r"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, "tests")
import _harness
_harness.bootstrap()
import events
from _sse import next_non_ping


class Req:
    headers = {}

    async def is_disconnected(self):
        return False


def say(**kw):
    print("@" + json.dumps(kw), flush=True)


def parsed(raw):
    out = {}
    for line in raw.decode().split("\n"):
        if line and not line.startswith(":"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


async def main():
    events.sidecar_path = lambda suffix: Path(sys.argv[1])
    await events.attach_ring()
    say(resumed=events.ring_resumed(), head=events.ed.head_id(events._ring))
    gen = None
    while True:
        cmd = (await asyncio.to_thread(sys.stdin.readline)).split()
        if not cmd:
            break
        if cmd[0] == "pub":
            q = await events.subscribe("all")
            await events.broadcast({"api2_chat_message": {"id": int(cmd[1])}, "__account_id": "9101"})
            while (f := await asyncio.wait_for(q.get(), 5))["api2_chat_message"]["id"] != int(cmd[1]):
                pass
            await events.unsubscribe("all", q)
            say(id=f.eid)
        elif cmd[0] == "open":
            gen = events.sse_stream(Req(), "all", agencies=frozenset({"o"}), last_event_id=cmd[1])
            got = []
            while not got or got[-1].get("event") != "ping":
                got.append(parsed(await asyncio.wait_for(next_non_ping(gen), 5)))
            say(frames=[[f.get("event"), f.get("id")] for f in got[1:]])
        elif cmd[0] == "next":
            f = parsed(await asyncio.wait_for(next_non_ping(gen), 5))
            say(frame=[f.get("event"), f.get("id")])
        elif cmd[0] == "takeover":
            say(resynced=events.new_epoch_unless_ring_resumed())
        elif cmd[0] == "state":
            say(resumed=events.ring_resumed(), head=events.ed.head_id(events._ring))
    await events.close_ring()


asyncio.run(main())
"""


class _Req:
    headers: dict = {}

    async def is_disconnected(self) -> bool:
        return False


def _parse(raw: bytes) -> dict:
    out: dict = {}
    for line in raw.decode().split("\n"):
        if line and not line.startswith(":"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


async def _frames(gen, n: int) -> list[dict]:
    return [_parse(await next_non_ping(gen)) for _ in range(n)]


def _stream(last: str | None = None, **kw):
    return events.sse_stream(_Req(), "all", accounts=frozenset({A, B}), agencies=frozenset({OWNER}), last_event_id=last, **kw)


async def _ended(gen) -> bool:
    try:
        await next_non_ping(gen)
    except StopAsyncIteration:
        return True
    return False


def _msg(aid: str, mid: int) -> dict:
    return {"api2_chat_message": {"id": mid}, "__account_id": aid}


def _mids(frame: dict) -> list[int]:
    if frame.get("event") != "batch":
        return [json.loads(frame["data"])["api2_chat_message"]["id"]]
    return [m["data"]["api2_chat_message"]["id"] for m in json.loads(frame["data"])]


def _seq(eid: str) -> int:
    return int(eid.partition(".")[2])


async def _settled() -> None:
    async with asyncio.timeout(5):
        while events._in_publish_order:
            await asyncio.sleep(0.005)


async def _next(q: asyncio.Queue):
    return await asyncio.wait_for(q.get(), 5)


async def _say(*evs: dict) -> None:
    for ev in evs:
        await events.broadcast(ev)
    await _settled()


def _forget() -> None:
    events._store = None
    events._subs.clear()
    events._in_publish_order.clear()
    events._stall = None
    events._ring = ed.Rings(rs.new_epoch())


async def _boot(path: Path, lead: bool = True) -> None:
    real = events.sidecar_path
    events.sidecar_path = lambda suffix: path
    try:
        await events.attach_ring()
    finally:
        events.sidecar_path = real
    assert events._store is not None, "the relay attached to its ring store"
    if lead and not events.ring_resumed():
        epoch = events._ring.epoch
        events.new_epoch_unless_ring_resumed()
        async with asyncio.timeout(5):
            while events._ring.epoch == epoch:
                await asyncio.sleep(0.005)


async def _outside(store: rs.Store) -> None:
    await asyncio.to_thread(store.leaving.join, 3)


async def _kill(store: rs.Store) -> None:
    store._dead = True
    store._q.put(rs._STOP)
    await asyncio.to_thread(store._thread.join, 3)
    for fd in (store._in, store._out):
        os.close(fd)
    store._in = store._out = None


async def _stop(clean: bool = True) -> None:
    store = events._store
    if store is not None:
        if clean:
            await events.close_ring()
        else:
            await _kill(store)
    _forget()


def _locks(path: Path, kind: str) -> list[str]:
    return sorted(p.name for p in path.parent.glob(f"{path.name}.{kind}*"))


@contextlib.asynccontextmanager
async def _relay():
    _forget()
    path = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    try:
        await _boot(path)
        yield path
    finally:
        await _stop()


class _Sibling:
    def __init__(self, path: Path):
        self.rows: list[tuple[int, dict]] = []
        self.epochs: list[str] = []
        self.gaps = 0
        self.store = rs.Store(path, self._got, lambda _s: None)

    def _got(self, _store, read: rs.Read) -> None:
        self.epochs.append(read.epoch)
        self.gaps += read.gap
        self.rows.extend((seq, dict(f)) for seq, f in read.rows)

    async def start(self) -> str:
        epoch = (await asyncio.to_thread(self.store.load)).epoch
        self.store.start(asyncio.get_running_loop())
        if self.store.resumed:
            return epoch
        self.store.lead_a_new_epoch()
        async with asyncio.timeout(5):
            while not self.epochs:
                await asyncio.sleep(0.005)
        return self.epochs[-1]

    def say(self, ev: dict) -> None:
        frame = ew.Frame(ev)
        frame.t = time.monotonic()
        self.store.put(frame)

    async def heard(self, n: int) -> None:
        async with asyncio.timeout(5):
            while len(self.rows) < n:
                await asyncio.sleep(0.005)

    async def stop(self) -> None:
        await asyncio.to_thread(self.store.finish, 3)


async def case_a_clean_restart_keeps_the_epoch_and_replays_only_what_was_missed():
    async with _relay() as path:
        gen = _stream()
        hello, head = await _frames(gen, 2)
        assert hello == {} and is_head(head), (hello, head)
        await _say(_msg(A, 1))
        (f1,) = await _frames(gen, 1)
        await gen.aclose()
        await _say(_msg(A, 2), _msg(B, 3))
        epoch, seq = events._ring.epoch, events._ring.seq

        await _stop()
        await _boot(path)
        assert events.ring_resumed()
        assert (events._ring.epoch, events._ring.seq) == (epoch, seq)

        gen = _stream(f1["id"])
        got = await _frames(gen, 3)
        assert got[0] == {} and _mids(got[1]) == [2, 3], got
        assert is_head(got[2], f"{epoch}.{seq}"), got
        await _say(_msg(A, 4))
        (f4,) = await _frames(gen, 1)
        assert f4["id"] == f"{epoch}.{seq + 1}", "ids go on under the same epoch"
        await gen.aclose()


async def case_a_caught_up_tab_gets_nothing_and_no_resync_after_a_restart():
    async with _relay() as path:
        await _say(_msg(A, 1), _msg(A, 2))
        head = ed.head_id(events._ring)
        await _stop()
        await _boot(path)
        gen = _stream(head)
        got = await _frames(gen, 2)
        assert got[0] == {} and is_head(got[1], head), got
        await gen.aclose()


async def case_a_killed_relay_may_have_lost_queued_frames_so_its_ring_is_not_resumed():
    async with _relay() as path:
        await _say(_msg(A, 1), _msg(A, 2))
        old = ed.head_id(events._ring)
        assert len(_locks(path, "w")) == 1
        await _stop(clean=False)
        await _boot(path)
        assert not events.ring_resumed() and events._ring.epoch != old.partition(".")[0] and not events._ring.rings
        assert len(_locks(path, "w")) == 1 and len(_locks(path, "o")) == 1, "the dead relay's marks are gone"
        gen = _stream(old)
        got = await _frames(gen, 3)
        assert got[1].get("event") == "resync" and is_head(got[2]), got
        await gen.aclose()


async def case_a_frame_published_while_shutting_down_is_committed_before_a_clean_exit():
    async with _relay() as path:
        await _say(_msg(A, 1))
        head = ed.head_id(events._ring)
        await events.broadcast(_msg(A, 2))
        await _stop()
        assert not _locks(path, "w") and not _locks(path, "o")
        await _boot(path)
        assert events.ring_resumed()
        gen = _stream(head)
        got = await _frames(gen, 3)
        assert _mids(got[1]) == [2], got
        await gen.aclose()


async def case_overlap_a_follower_hears_the_leader_and_takes_over_without_a_resync():
    _forget()
    path = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    leader = _Sibling(path)
    old_epoch = await leader.start()
    try:
        await _boot(path)
        assert events.ring_resumed(), "a live leader's ring is resumed by the relay that starts beside it"
        epoch = events._ring.epoch
        assert epoch == old_epoch

        q = await events.subscribe("all")
        leader.say(_msg(A, 1))
        got = [await _next(q)]
        await events.broadcast(_msg(B, 2))
        got.append(await _next(q))
        leader.say(_msg(A, 3))
        got.append(await _next(q))
        assert [f["api2_chat_message"]["id"] for f in got] == [1, 2, 3], ("live order", got)
        ids = [f.eid for f in got]
        assert all(i.startswith(epoch + ".") for i in ids), ids
        assert [_seq(i) for i in ids] == sorted({_seq(i) for i in ids}), ids
        await leader.heard(3)
        assert [r[1]["api2_chat_message"]["id"] for r in leader.rows] == [1, 2, 3], "the leader's tabs hear the follower"
        await events.unsubscribe("all", q)

        leader.say(_msg(A, 4))
        await leader.heard(4)
        cut_at = f"{epoch}.{leader.rows[-1][0]}"
        async with asyncio.timeout(5):
            while ed.head_id(events._ring) != cut_at:
                await asyncio.sleep(0.005)
        gen = _stream(ids[0])
        got = await _frames(gen, 3)
        assert got[0] == {} and _mids(got[1]) == [2, 3, 4] and is_head(got[2], cut_at), (got, cut_at)

        await leader.stop()
        assert events.new_epoch_unless_ring_resumed() == 0, "takeover skips the blanket resync"
        assert events._subs and not any(s.lost or s.cut for s in events._subs.values()), "no stream was told to resync"
        await _say(_msg(A, 5))
        (f5,) = await _frames(gen, 1)
        assert f5["id"] == f"{epoch}.{_seq(cut_at) + 1}", f5
        await gen.aclose()
    finally:
        await _stop()


async def case_overlap_a_killed_leader_ends_the_epoch_for_the_follower():
    async with _relay() as path:
        leader = _Sibling(path)
        await leader.start()
        assert leader.store.resumed
        epoch = events._ring.epoch
        gen = _stream()
        await _frames(gen, 2)
        await _kill(leader.store)
        async with asyncio.timeout(5):
            while events._ring.epoch == epoch:
                await asyncio.sleep(0.01)
        assert not events.ring_resumed()
        assert await _ended(gen), "the stream is cut, so the tab reconnects and resyncs"
        offline = ed.head_id(events._ring)
        events.new_epoch_unless_ring_resumed()
        async with asyncio.timeout(5):
            while ed.head_id(events._ring).partition(".")[0] == offline.partition(".")[0]:
                await asyncio.sleep(0.01)
        for old in (f"{epoch}.0", offline):
            gen = _stream(old)
            got = await _frames(gen, 2)
            assert got[1].get("event") == "resync", ("a takeover without continuity ends offline cursors too", got)
            await gen.aclose()


async def case_overlap_a_tab_cut_ahead_of_the_followers_copy_waits_instead_of_resyncing():
    async with _relay() as path:
        leader = _Sibling(path)
        await leader.start()
        old_tail, rs.TAIL_S = rs.TAIL_S, 30.0
        try:
            await _say(_msg(A, 1))
            leader.say(_msg(A, 2))
            await leader.heard(2)
            ahead = f"{events._ring.epoch}.{leader.rows[-1][0]}"
            gen = _stream(ahead)
            got = await _frames(gen, 2)
            assert got[0] == {} and is_head(got[1], ahead), got
            await gen.aclose()
        finally:
            rs.TAIL_S = old_tail
            await leader.stop()


async def case_overlap_ids_are_unique_and_ordered_across_two_writers():
    async with _relay() as path:
        other = _Sibling(path)
        await other.start()
        q = await events.subscribe("all")
        n = 100

        def flood() -> None:
            for i in range(n):
                other.say(_msg(A, 1000 + i))

        t = threading.Thread(target=flood)
        t.start()
        for i in range(n):
            await events.broadcast(_msg(B, i))
            if i % 10 == 0:
                await asyncio.sleep(0)
        await asyncio.to_thread(t.join)
        await _settled()
        await other.heard(2 * n)
        got = []
        async with asyncio.timeout(5):
            while len(got) < 2 * n:
                got.append(await q.get())
        seqs = [_seq(f.eid) for f in got]
        assert seqs == sorted(set(seqs)) and len(seqs) == 2 * n, "no id twice, none out of order"
        assert seqs == [s for s, _ in other.rows], "both relays hold the same order"
        mine = [f["api2_chat_message"]["id"] for f in got if f["__account_id"] == B]
        assert mine == list(range(n)), "a relay's own frames keep their publish order"
        await events.unsubscribe("all", q)
        await other.stop()


async def case_a_cursor_older_than_the_ring_resyncs_after_a_restart():
    async with _relay() as path:
        await _say(_msg(A, 0))
        first = ed.head_id(events._ring)
        await _say(*(_msg(A, i) for i in range(1, ed.RING_MAX + 2)))
        await _stop()
        await _boot(path)
        assert events.ring_resumed()
        gen = _stream(first)
        got = await _frames(gen, 2)
        assert got[0] == {} and got[1].get("event") == "resync", got
        await gen.aclose()


async def case_a_cursor_below_the_trimmed_rows_resyncs_and_one_above_resumes():
    old = rs.KEEP, rs.TRIM_EVERY
    rs.KEEP, rs.TRIM_EVERY = 40, 10
    try:
        async with _relay() as path:
            for i in range(100):
                await _say(_msg(str(5000 + i), i))
            epoch, seq = events._ring.epoch, events._ring.seq
            await _stop()
            await _boot(path)
            floor = events._ring.floor
            assert 0 < floor <= seq - rs.KEEP + rs.TRIM_EVERY and events._ring.seq == seq
            everyone = lambda last: events.sse_stream(_Req(), "all", agencies=frozenset({OWNER}), last_event_id=last)  # noqa: E731
            gen = everyone(f"{epoch}.{floor - 1}")
            got = await _frames(gen, 2)
            assert got[1].get("event") == "resync", got
            await gen.aclose()
            gen = everyone(f"{epoch}.{floor}")
            got = await _frames(gen, 2)
            assert got[1].get("event") != "resync" and len(_mids(got[1])) == seq - floor, got
            await gen.aclose()
    finally:
        rs.KEEP, rs.TRIM_EVERY = old


async def case_a_relay_that_fell_behind_the_trim_cuts_its_streams_and_refuses_old_cursors():
    old = rs.KEEP, rs.TRIM_EVERY
    rs.KEEP, rs.TRIM_EVERY = 5, 5
    try:
        async with _relay() as path:
            await _say(_msg(A, 100))
            gen = _stream()
            _, head = await _frames(gen, 2)
            mark = events.ring_mark()
            store = events._store
            hold = threading.Event()
            real = store._write
            store._write = lambda *a: (hold.wait(5), real(*a))[1]
            store.wake()
            other = _Sibling(path)
            await other.start()
            for i in range(30):
                other.say(_msg(A, i))
            await other.heard(30)
            hold.set()
            async with asyncio.timeout(5):
                while not events._ring.floor:
                    await asyncio.sleep(0.01)
            assert await _ended(gen), "no frame from past the hole reaches the stream before it is cut"
            assert events._ring.floor > _seq(head["id"])
            assert ed.ended_since(events._ring, mark[1], lambda f: False), "a revocation may sit in the hole"
            gen = _stream(head["id"])
            got = await _frames(gen, 2)
            assert got[1].get("event") == "resync", got
            await gen.aclose()
            await other.stop()
    finally:
        rs.KEEP, rs.TRIM_EVERY = old


async def case_a_corrupt_store_starts_a_new_epoch_and_keeps_working():
    async with _relay() as path:
        await _say(_msg(A, 1))
        old = ed.head_id(events._ring)
        await _stop()
        for tail in ("-wal", "-shm"):
            Path(f"{path}{tail}").unlink(missing_ok=True)
        path.write_bytes(b"not a database" * 400)
        await _boot(path)
        assert not events.ring_resumed() and events._ring.epoch != old.partition(".")[0]
        gen = _stream(old)
        got = await _frames(gen, 3)
        assert got[1].get("event") == "resync" and is_head(got[2]), got
        await _say(_msg(A, 2))
        (f,) = await _frames(gen, 1)
        assert f["id"] == ed.head_id(events._ring), f
        await gen.aclose()


async def case_a_garbled_row_starts_a_new_epoch():
    async with _relay() as path:
        await _say(_msg(A, 1))
        epoch = events._ring.epoch
        await _stop()
        db = sqlite3.connect(path)
        db.execute("UPDATE ring SET frame = '[1'")
        db.commit()
        db.close()
        await _boot(path)
        assert not events.ring_resumed() and events._ring.epoch != epoch and not events._ring.rings


async def case_an_empty_store_file_is_a_cold_start():
    _forget()
    path = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    path.write_bytes(b"")
    try:
        await _boot(path, lead=False)
        assert not events.ring_resumed() and events._ring.seq == 0
        q = await events.subscribe("all")
        epoch = events._ring.epoch
        assert events.new_epoch_unless_ring_resumed() == 1 and events._subs[q].cut, "no ring to follow: takeover resyncs"
        await _say(_msg(A, 1))
        assert events._ring.seq == 1 and events._ring.epoch != epoch
    finally:
        await _stop()


async def case_a_ring_nobody_kept_alive_or_from_another_home_is_not_resumed():
    async with _relay() as path:
        await _say(_msg(A, 1))
        epoch = events._ring.epoch
        await _stop()
        db = sqlite3.connect(path)
        db.execute("UPDATE meta SET v = ? WHERE k = 'alive_at'", (repr(time.time() - rs.RESUME_MAX_S - 1),))
        db.commit()
        db.close()
        await _boot(path)
        assert not events.ring_resumed() and events._ring.epoch != epoch and not events._ring.rings
        await _say(_msg(A, 2))
        epoch = events._ring.epoch
        await _stop()

        had = os.environ.get("OI_CELL_ID")
        os.environ["OI_CELL_ID"] = "s-other"
        try:
            await _boot(path)
            assert not events.ring_resumed() and events._ring.epoch != epoch
        finally:
            if had is None:
                del os.environ["OI_CELL_ID"]
            else:
                os.environ["OI_CELL_ID"] = had


async def case_a_stalled_store_hands_ids_back_to_ram_and_tells_the_sibling():
    old_stall = events.STALL_S
    events.STALL_S = 0.2
    try:
        async with _relay() as path:
            other = _Sibling(path)
            await other.start()
            epoch = events._ring.epoch
            q = await events.subscribe("all")
            sub = events._subs[q]
            store = events._store
            hold = threading.Event()
            real = store._write
            store._write = lambda *a: (hold.wait(5), real(*a))[1]
            await events.broadcast(_msg(A, 1))
            await events.broadcast(_msg(A, 2))
            async with asyncio.timeout(5):
                got = [await q.get(), await q.get()]
            assert events._store is None and sub.cut and events._ring.epoch != epoch
            assert [f["api2_chat_message"]["id"] for f in got] == [1, 2]
            assert [f.eid for f in got] == [f"{events._ring.epoch}.1", f"{events._ring.epoch}.2"]
            await _outside(store)
            hold.set()
            async with asyncio.timeout(5):
                while not other.gaps:
                    await asyncio.sleep(0.01)
            assert other.epochs[-1] not in (epoch, events._ring.epoch), "the sibling stops trusting the old ring"
            late = _Sibling(path)
            await late.start()
            assert not late.store.resumed, "a relay that still publishes outside the ring keeps it from being resumed"
            await events.unsubscribe("all", q)
            await late.stop()
            await other.stop()
    finally:
        events.STALL_S = old_stall


async def case_a_failed_write_detaches_and_delivers_what_was_waiting():
    async with _relay():
        q = await events.subscribe("all")
        store = events._store

        def boom(*_a):
            raise sqlite3.OperationalError("disk I/O error")

        store._write = boom
        await events.broadcast(_msg(A, 1))
        async with asyncio.timeout(5):
            f = await q.get()
        assert events._store is None and events._subs[q].cut and f.eid == f"{events._ring.epoch}.1"
        await events.broadcast(_msg(A, 2))
        assert q.get_nowait().eid == f"{events._ring.epoch}.2"
        await events.unsubscribe("all", q)


async def case_the_kill_switch_leaves_ids_in_ram_and_ends_the_ring_it_bypassed():
    async with _relay() as path:
        await _say(_msg(A, 1))
        epoch = events._ring.epoch
        await _stop()
        os.environ["SSE_RING_PERSIST"] = "0"
        real = events.sidecar_path
        events.sidecar_path = lambda suffix: path
        try:
            await events.attach_ring()
            assert events._store is None and not events.ring_resumed()
        finally:
            events.sidecar_path = real
            del os.environ["SSE_RING_PERSIST"]
        await _boot(path)
        assert not events.ring_resumed() and events._ring.epoch != epoch


async def case_a_busy_store_is_left_alone_and_this_relay_stays_outside_it():
    old_busy, rs.BUSY_S = rs.BUSY_S, 0.2
    try:
        async with _relay() as path:
            await _say(_msg(A, 1))
            await _stop()
            db = sqlite3.connect(path, isolation_level=None)
            db.execute("BEGIN IMMEDIATE")
            real = events.sidecar_path
            events.sidecar_path = lambda suffix: path
            try:
                await events.attach_ring()
            finally:
                events.sidecar_path = real
            assert events._store is None
            assert db.execute("SELECT count(*) FROM ring").fetchone()[0] == 1, "a locked store is not deleted"
            db.execute("ROLLBACK")
            db.close()
            await _boot(path)
            assert not events.ring_resumed(), "frames went out beside the ring"
    finally:
        rs.BUSY_S = old_busy


async def case_an_unreadable_store_a_sibling_still_writes_is_not_deleted():
    _forget()
    path = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    other = _Sibling(path)
    await other.start()
    other.say(_msg(A, 1))
    await other.heard(1)
    seen = other.gaps
    db = sqlite3.connect(path)
    db.execute("UPDATE ring SET frame = '[1'")
    db.commit()
    db.close()
    real = events.sidecar_path
    events.sidecar_path = lambda suffix: path
    try:
        await events.attach_ring()
    finally:
        events.sidecar_path = real
    assert events._store is None and path.exists()
    assert other.gaps == seen, "the sibling keeps its epoch until the outsider's mark is found"
    async with asyncio.timeout(5):
        while other.gaps == seen:
            await asyncio.sleep(0.01)
    await other.stop()


async def case_a_frame_published_after_a_pending_one_never_overtakes_it():
    async with _relay():
        q = await events.subscribe("all")
        await events.broadcast(_msg(A, 1))
        await events.broadcast({"chat_typing": {"fan_id": 7}, "__account_id": A})
        await events.broadcast(_msg(A, 2), ring=False)
        assert await events.broadcast({"deploy_notice": {"in": 5}, "__relay_notice": ed.RELAY_NOTICE}) == 1
        assert q.empty(), "nothing is delivered before the first frame has its id"
        got = [await _next(q) for _ in range(4)]
        assert [ed.first_key(f) for f in got] == ["api2_chat_message", "chat_typing", "api2_chat_message", "deploy_notice"], got
        assert [getattr(f, "eid", None) for f in got] == [f"{events._ring.epoch}.1", None, None, None]
        await events.unsubscribe("all", q)

        gen = _stream()
        await _frames(gen, 2)
        events.publish_state("sessions_revoked", agency=OWNER)
        await events.broadcast({"chat_typing": {"fan_id": 7}, "__account_id": A})
        (f,) = await _frames(gen, 1)
        assert f.get("event") == "sessions_revoked", f
        assert await _ended(gen), "nothing follows a revocation into the stream"


async def case_a_stream_told_to_resync_gets_the_resync_before_the_next_frame():
    _forget()
    gen = _stream()
    await _frames(gen, 2)
    waiting = asyncio.create_task(next_non_ping(gen))
    await asyncio.sleep(0.05)
    assert events.mark_all_resync() == 1
    await events.broadcast(_msg(A, 1))
    first = _parse(await waiting)
    assert first.get("event") == "resync", first
    (f,) = await _frames(gen, 1)
    assert _mids(f) == [1]
    await gen.aclose()
    _forget()


async def case_a_frame_published_after_the_ring_closed_ends_the_epoch_for_the_next_boot():
    async with _relay() as path:
        await _say(_msg(A, 1))
        epoch = events._ring.epoch
        store = events._store
        await events.close_ring()
        assert not _locks(path, "w")
        q = await events.subscribe("all")
        assert await events.broadcast(_msg(A, 2)) == 1 and events._store is None
        assert q.get_nowait().eid == f"{events._ring.epoch}.1" and events._ring.epoch != epoch
        assert len(_locks(path, "w")) == 1
        await _outside(store)
        _forget()
        await _boot(path, lead=False)
        assert not events.ring_resumed() and events._ring.epoch != epoch


async def case_a_publish_still_running_at_shutdown_ends_the_epoch_for_the_next_boot():
    old_finish, events.FINISH_S = events.FINISH_S, 0.2
    try:
        async with _relay() as path:
            await _say(_msg(A, 1))
            store = events._store
            slow = events._spawn(asyncio.sleep(30), "slow publish")
            await events.close_ring()
            assert events._store is None and len(_locks(path, "w")) == 1
            slow.cancel()
            await _outside(store)
            _forget()
            await _boot(path, lead=False)
            assert not events.ring_resumed()
    finally:
        events.FINISH_S = old_finish


async def case_a_ring_no_leader_ever_wrote_to_is_not_resumed():
    _forget()
    path = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    try:
        await _boot(path, lead=False)
        await _say(_msg(A, 1))
        await _stop()
        await _boot(path, lead=False)
        assert not events.ring_resumed(), "the leader beside the first follower may never have written here"
    finally:
        await _stop()


async def case_a_cut_stream_stops_before_its_replay():
    async with _relay():
        await _say(_msg(A, 1))
        cursor = ed.head_id(events._ring)
        await _say(_msg(A, 2))
        gen = _stream(cursor)
        assert _parse(await anext(gen)) == {}
        events.cut_streams()
        assert await _ended(gen), "a cut stream sends no prepared frame"


async def case_a_cut_stream_gets_no_new_cursor_from_its_heartbeat():
    async with _relay():
        gen = _stream()
        await _frames(gen, 2)
        events._detach("test")
        ping = _parse(await anext(gen))
        assert ping.get("event") == "ping" and "id" not in ping, ping
        assert await _ended(gen)
        _forget()


async def case_a_grant_read_under_another_epoch_opens_no_stream():
    async with _relay():
        await _say(_msg(A, 1))
        mark = events.ring_mark()
        assert mark == (events._ring.epoch, 1)
        gen = _stream(granted_at=mark)
        await _frames(gen, 2)
        await gen.aclose()
        events._detach("test")
        assert await _ended(_stream(granted_at=mark)), "a revocation may have gone by unseen"
        _forget()


async def case_a_cursor_that_is_not_a_number_resyncs():
    async with _relay():
        for bad in ("²", "9" * 5000, "x"):
            gen = _stream(f"{events._ring.epoch}.{bad}")
            got = await _frames(gen, 2)
            assert got[1].get("event") == "resync", (bad, got)
            await gen.aclose()


async def case_unringed_frames_never_reach_the_store():
    async with _relay() as path:
        q = await events.subscribe("all")
        await events.broadcast({"chat_typing": {"fan_id": 7}, "__account_id": A})
        assert q.get_nowait().eid is None and not events._in_publish_order
        assert await events.broadcast(_msg(A, 1), ring=False) == 1
        assert q.get_nowait().eid is None
        await _say(_msg(A, 2))
        assert (await q.get()).eid == f"{events._ring.epoch}.1"
        db = sqlite3.connect(path)
        assert db.execute("SELECT count(*) FROM ring").fetchone()[0] == 1
        db.close()
        await events.unsubscribe("all", q)


async def case_a_publish_counts_the_streams_it_will_reach():
    async with _relay():
        q = await events.subscribe("all", accounts=frozenset({A}))
        assert await events.broadcast(_msg(A, 1)) == 1
        assert await events.broadcast(_msg(B, 2)) == 0
        await _settled()
        await events.unsubscribe("all", q)


class _Proc:
    def __init__(self, ring: Path):
        self.p = subprocess.Popen([sys.executable, "-c", RELAY, str(ring)], cwd=SERVICE, text=True,
                                  env={k: v for k, v in os.environ.items() if not k.startswith(("OI_", "RELAY_", "SSE_"))},
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines: queue.Queue[dict] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.hello = self.lines.get(timeout=60)

    def _read(self) -> None:
        for line in self.p.stdout:
            if line.startswith("@"):
                self.lines.put(json.loads(line[1:]))

    def ask(self, cmd: str) -> dict:
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()
        return self.lines.get(timeout=30)

    def exit(self) -> None:
        self.p.stdin.close()
        assert self.p.wait(15) == 0


def case_overlap_two_real_relay_processes_hand_one_ring_over_twice():
    ring = Path(tempfile.mkdtemp(prefix="sse_ring_")) / "chatterly.sse_ring.db"
    procs: list[_Proc] = []
    try:
        old = _Proc(ring)
        procs.append(old)
        assert old.hello["resumed"] is False
        assert old.ask("takeover") == {"resynced": 0}
        until = time.monotonic() + 15
        while (state := old.ask("state"))["head"] == old.hello["head"] and time.monotonic() < until:
            time.sleep(0.05)
        epoch = state["head"].partition(".")[0]
        assert epoch != old.hello["head"].partition(".")[0], "the first leader starts the epoch followers may resume"
        first, second = old.ask("pub 1")["id"], old.ask("pub 2")["id"]
        assert (first, second) == (f"{epoch}.1", f"{epoch}.2")

        nxt = _Proc(ring)
        procs.append(nxt)
        assert nxt.hello == {"resumed": True, "head": second}
        assert nxt.ask(f"open {first}")["frames"] == [["api2_chat_message", second], ["ping", second]]
        third = old.ask("pub 3")["id"]
        assert nxt.ask("next")["frame"] == ["api2_chat_message", third], "the follower's tab hears the old leader live"
        fourth = nxt.ask("pub 4")["id"]
        assert [_seq(i) for i in (third, fourth)] == [3, 4] and fourth.startswith(epoch)
        assert nxt.ask("next")["frame"] == ["api2_chat_message", fourth]

        old.exit()
        assert nxt.ask("takeover") == {"resynced": 0}
        assert nxt.ask("pub 5")["id"] == f"{epoch}.5"
        assert nxt.ask("next")["frame"] == ["api2_chat_message", f"{epoch}.5"], "the tab stayed open across the takeover"

        canon = _Proc(ring)
        procs.append(canon)
        assert canon.hello == {"resumed": True, "head": f"{epoch}.5"}
        assert canon.ask(f"open {third}")["frames"] == [["batch", f"{epoch}.5"], ["ping", f"{epoch}.5"]]
        nxt.exit()
        assert canon.ask("takeover") == {"resynced": 0}
        assert canon.ask("pub 6")["id"] == f"{epoch}.6"
        canon.exit()

        again = _Proc(ring)
        procs.append(again)
        assert again.hello == {"resumed": True, "head": f"{epoch}.6"}, "a plain stop then start keeps the ring too"
        assert again.ask(f"open {epoch}.6")["frames"] == [["ping", f"{epoch}.6"]]

        beside = _Proc(ring)
        procs.append(beside)
        assert beside.hello == {"resumed": True, "head": f"{epoch}.6"}
        again.p.kill()
        again.p.wait(15)
        until = time.monotonic() + 15
        while (state := beside.ask("state"))["head"].startswith(epoch) and time.monotonic() < until:
            time.sleep(0.2)
        assert state["resumed"] is False and not state["head"].startswith(epoch), "a killed relay ends the epoch"
        assert beside.ask(f"open {epoch}.6")["frames"][0] == ["resync", None]
        beside.exit()

        after = _Proc(ring)
        procs.append(after)
        assert after.hello == {"resumed": True, "head": state["head"]}
        after.p.kill()
        after.p.wait(15)
        cold = _Proc(ring)
        procs.append(cold)
        assert cold.hello["resumed"] is False, "nothing resumes a ring whose only relay was killed"
        cold.exit()
    finally:
        for r in procs:
            if r.p.poll() is None:
                r.p.kill()


def case_decide_ring_takes_the_stores_seq_and_keeps_the_floor():
    st = ed.Rings("e", 10, floor=4)
    st = ed.decide_ring(st, ed.Published(_msg(A, 1), 17))
    assert (st.seq, st.floor, st.rings[A][-1][0]) == (17, 4, 17)
    st = ed.decide_ring(st, ed.Published(_msg(A, 2)))
    assert st.seq == 18
    everything = lambda _k: True  # noqa: E731
    assert isinstance(ed.replay(st, "e.3", everything, everything, ed.Knobs(0, 0, 0))[0], ed.Resync)
    assert not isinstance(ed.replay(st, "e.4", everything, everything, ed.Knobs(0, 0, 0))[0], ed.Resync)
    assert ed.ended_since(st, 3, everything) and not ed.ended_since(st, 4, everything)


_harness.run()
