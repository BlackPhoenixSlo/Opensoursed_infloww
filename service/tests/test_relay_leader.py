#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

import pytest

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import fcntl  # noqa: E402
import os  # noqa: E402
import queue  # noqa: E402
import signal  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

import automation_executor as ax  # noqa: E402
import boot_defer  # noqa: E402
import proxies  # noqa: E402
import relay_drain  # noqa: E402
import relay_leader  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
from _cell_probe import cell_probe  # noqa: E402
from db import account_purge  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
LEADER_TASKS = {"pump-supervisor", "automation-exec", "tx-ingest-supervisor", "tx-ingest-fast-poll", "vault-sweep",
                "sqlite-optimize", "wal-trim", "proxy-rebalance", "account-purge-resume", "fanvue-webhook-replay"}
RELAY = r"""
import asyncio, os, sys, time
sys.path.insert(0, "tests")
import _harness
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + sys.argv[1]
os.environ["CHATTERLY_DB_URL"] = "sqlite:///" + sys.argv[1]
_harness.bootstrap()
import server

async def always():
    return server._Boot(is_test=False)

async def boot_db(b):
    pass

async def recover(b):
    print("recover", flush=True)

async def leader(b):
    print("leader", flush=True)

async def side_loops(**_k):
    pass

async def main():
    server._boot_always, server._boot_db, server._boot_recover, server._boot_leader = always, boot_db, recover, leader
    server._start_side_loops = side_loops
    await server._start_event_pumps()
    print("ready", flush=True)
    await asyncio.to_thread(sys.stdin.readline)

asyncio.run(main())
"""


def _reset_leader() -> None:
    if relay_leader._fd is not None:
        os.close(relay_leader._fd)
    relay_leader._leader, relay_leader._fd, relay_leader._task, relay_leader._stopping = False, None, None, False


@pytest.fixture(autouse=True)
def _fresh_leader():
    _reset_leader()
    yield
    _reset_leader()


class Relay:
    def __init__(self, db: Path):
        self.p = subprocess.Popen([sys.executable, "-c", RELAY, str(db)], cwd=SERVICE, text=True,
                                  env={k: v for k, v in os.environ.items() if not k.startswith(("OI_", "RELAY_"))},
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines: queue.Queue[tuple[str, float]] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.p.stdout:
            self.lines.put((line.strip(), time.monotonic()))

    def next(self, timeout: float) -> tuple[str, float]:
        return self.lines.get(timeout=timeout)

    def quiet(self, s: float) -> bool:
        with contextlib.suppress(queue.Empty):
            self.lines.get(timeout=s)
            return False
        return True

    def exit(self) -> None:
        if not self.p.stdin.closed:
            self.p.stdin.close()
        assert self.p.wait(15) == 0


def test_two_relays_one_leader_and_the_waiter_takes_over_within_2s(tmp_path):
    db = tmp_path / "chatterly.db"
    a = Relay(db)
    b = None
    try:
        assert [a.next(30)[0] for _ in range(3)] == ["ready", "recover", "leader"]
        assert (tmp_path / relay_leader.FILE).exists()
        b = Relay(db)
        assert b.next(30)[0] == "ready"
        assert b.quiet(1.0), "a second relay led while the first still held the lock"
        a.exit()
        gone = time.monotonic()
        (first, t1), (second, _) = b.next(5), b.next(5)
        assert (first, second) == ("recover", "leader")
        assert t1 - gone < 2.0, f"takeover took {t1 - gone:.2f}s"
    finally:
        for r in (a, b):
            if r is not None and r.p.poll() is None:
                r.p.kill()


async def _no_side_loops(**_k) -> None:
    pass


@contextlib.contextmanager
def _boot(tmp_path: Path, b: server._Boot):
    calls: list[str] = []

    async def always():
        return b

    async def recover(_b):
        calls.append("recover")

    async def leader(_b):
        calls.append("leader")

    with patch.object(server, "_boot_always", always), patch.object(server, "_boot_recover", recover), \
            patch.object(server, "_boot_leader", leader), patch.object(server, "_boot_db", lambda _b: asyncio.sleep(0)), \
            patch.object(server, "_start_side_loops", _no_side_loops), \
            patch.object(server, "sync_database_url", lambda: f"sqlite:///{tmp_path / 'chatterly.db'}"):
        yield calls


def _lock(path: Path) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _free(path: Path) -> bool:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_non_leader_serves_sends_and_runs_no_loops_until_it_takes_the_lock(tmp_path):
    lock = tmp_path / relay_leader.FILE
    names: set[str] = set()
    keep = send_ops._path

    async def run():
        held = _lock(lock)
        try:
            with cell_probe.boot_stubs(server, names, lock=str(lock), executor=True), \
                    patch.object(proxies, "REGISTRY_PATH", tmp_path / "proxies.json"):
                send_ops._path = None
                await cell_probe.startup(server)()
                await asyncio.sleep(0.3)
                assert send_ops._path, "the always group did not install the send ledger"
                assert server.livez() == {"ok": True, "leader": False}
                assert names and not names & LEADER_TASKS, names
                op = uuid.uuid4().hex
                assert send_ops._claim("onlyfans", "acct", op, "composer", "fan-" + op, "dig", None) is None
                os.close(held)
                held = None
                await asyncio.wait_for(relay_leader._task, 10)
                assert relay_leader.is_leader() and server.livez()["leader"] is True
                assert LEADER_TASKS <= names, sorted(LEADER_TASKS - names)
        finally:
            if held is not None:
                os.close(held)
            await boot_defer.stop()

    try:
        asyncio.run(run())
    finally:
        send_ops._path = keep


@pytest.mark.parametrize("when", ["before_wait", "while_waiting"])
def test_terminating_relay_never_keeps_the_lock(tmp_path, when):
    lock = tmp_path / relay_leader.FILE
    led: list[bool] = []

    async def on_acquire():
        led.append(True)

    async def run():
        if when == "before_wait":
            with patch.object(send_ops, "_terminating", True):
                relay_leader.start(str(lock), on_acquire)
                await asyncio.wait_for(relay_leader._task, 5)
            return
        held = _lock(lock)
        relay_leader.start(str(lock), on_acquire)
        await asyncio.sleep(0.2)
        with patch.object(send_ops, "_terminating", True):
            os.close(held)
            await asyncio.wait_for(relay_leader._task, 5)

    asyncio.run(run())
    assert led == [] and not relay_leader.is_leader() and relay_leader._fd is None
    assert _free(lock), "a terminating relay kept the leader lock"


@pytest.mark.parametrize("when", ["before_wait", "while_waiting"])
def test_draining_waiter_holds_off_and_leads_once_the_drain_is_released(tmp_path, when):
    lock = tmp_path / relay_leader.FILE
    led: list[bool] = []

    async def on_acquire():
        led.append(True)

    async def run():
        held = None if when == "before_wait" else _lock(lock)
        with patch.object(relay_drain, "_state", "draining"):
            relay_leader.start(str(lock), on_acquire)
            await asyncio.sleep(0.2)
            if held is not None:
                os.close(held)
            await asyncio.sleep(1.0)
            assert led == [] and not relay_leader.is_leader() and not relay_leader._task.done()
            assert _free(lock), "a draining relay took the leader lock"
        await asyncio.wait_for(relay_leader._task, 5)

    asyncio.run(run())
    assert led == [True] and relay_leader.is_leader()
    assert not _free(lock)


def test_unusable_lock_is_retried_until_it_works(tmp_path):
    lock = tmp_path / "later" / relay_leader.FILE
    led: list[bool] = []

    async def on_acquire():
        led.append(True)

    async def run():
        relay_leader.start(str(lock), on_acquire)
        await asyncio.sleep(0.3)
        assert not relay_leader._task.done(), "the relay gave up on an unusable lock"
        lock.parent.mkdir()
        await asyncio.wait_for(relay_leader._task, 10)

    asyncio.run(run())
    assert led == [True] and relay_leader.is_leader()


def test_unusable_lock_retry_stops_on_sigterm(tmp_path):
    lock = tmp_path / "never" / relay_leader.FILE

    async def on_acquire():
        raise AssertionError("led without a lock")

    async def run():
        relay_leader.start(str(lock), on_acquire)
        await asyncio.sleep(0.3)
        with patch.object(send_ops, "_terminating", True):
            await asyncio.wait_for(relay_leader._task, 10)

    asyncio.run(run())
    assert not relay_leader.is_leader()


@pytest.mark.parametrize("boom", [RuntimeError("recover failed"), asyncio.CancelledError(), KeyboardInterrupt()])
def test_failed_takeover_exits_nonzero_still_holding_the_lock(tmp_path, boom):
    lock = tmp_path / relay_leader.FILE
    codes: list[int] = []

    async def on_acquire():
        raise boom

    async def run():
        relay_leader.start(str(lock), on_acquire)
        await asyncio.wait_for(relay_leader._task, 5)

    assert not hasattr(relay_leader, "_exit")
    with patch.object(os, "_exit", codes.append):
        asyncio.run(run())
    assert codes and codes[0] != 0
    assert not _free(lock), "a failed takeover let the lock go before the process died"


@pytest.mark.parametrize("why", ["sigterm", "shutdown"])
def test_takeover_cancelled_by_orderly_shutdown_does_not_exit(tmp_path, why):
    lock = tmp_path / relay_leader.FILE
    codes: list[int] = []

    async def on_acquire():
        if why == "sigterm":
            send_ops._terminating = True
        else:
            relay_leader.stop()
        raise asyncio.CancelledError()

    async def run():
        relay_leader.start(str(lock), on_acquire)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(relay_leader._task, 5)

    try:
        with patch.object(os, "_exit", codes.append):
            asyncio.run(run())
    finally:
        send_ops._terminating = False
    assert codes == []


@pytest.mark.parametrize("inline", ["kill_switch", "test_mode"])
def test_inline_boot_failure_still_fails_startup(tmp_path, inline):
    async def boom(_b):
        raise RuntimeError("recover failed")

    async def run():
        env = {"RELAY_LEADER_LOCK": "0"} if inline == "kill_switch" else {}
        with patch.dict(os.environ, env), _boot(tmp_path, server._Boot(is_test=inline == "test_mode")), \
                patch.object(server, "_boot_recover", boom), patch.object(os, "_exit") as ex:
            with pytest.raises(RuntimeError, match="recover failed"):
                await server._start_event_pumps()
            ex.assert_not_called()

    asyncio.run(run())


def test_kill_switch_runs_every_group_at_boot_without_a_lock_file(tmp_path):
    async def run():
        with patch.dict(os.environ, RELAY_LEADER_LOCK="0"), _boot(tmp_path, server._Boot(is_test=False)) as calls:
            await server._start_event_pumps()
            assert calls == ["recover", "leader"]
            assert server.livez() == {"ok": True, "leader": True}

    asyncio.run(run())
    assert not (tmp_path / relay_leader.FILE).exists()


def test_test_mode_runs_every_group_at_boot_without_a_lock_file(tmp_path):
    async def run():
        with _boot(tmp_path, server._Boot(is_test=True)) as calls:
            await server._start_event_pumps()
            assert calls == ["recover", "leader"]
            assert relay_leader.is_leader()

    asyncio.run(run())
    assert not (tmp_path / relay_leader.FILE).exists()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50123)),
                             base_url="http://test")


def _undrain() -> None:
    if relay_drain._release is not None:
        relay_drain._release.cancel()
    relay_drain._state, relay_drain._drained, relay_drain._waited_s = "idle", False, 0.0
    relay_drain._wait = relay_drain._release = None
    ax._draining = ax._final = False
    ax._drain_t0 = None


def test_readyz_goes_red_on_drain_while_livez_stays_green():
    async def run():
        async with _client() as c:
            assert (await c.get("/readyz")).status_code == 200
            with patch.object(ax, "DRAIN_S", 0.2), patch.object(ax, "DRAIN_FLOOR_S", 0.05):
                assert (await c.post("/_local/drain")).status_code == 200
            assert (await c.get("/readyz")).status_code == 503
            assert (await c.get("/livez")).status_code == 200

    try:
        asyncio.run(run())
    finally:
        _undrain()


def test_readyz_goes_red_after_sigterm_while_livez_stays_green():
    seen: list[int] = []
    prev = signal.signal(signal.SIGTERM, lambda sig, frame: seen.append(sig))

    async def run():
        await server._close_streams_on_term()
        async with _client() as c:
            assert (await c.get("/readyz")).status_code == 200
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.sleep(0.05)
            assert seen == [signal.SIGTERM]
            assert (await c.get("/readyz")).status_code == 503
            assert (await c.get("/livez")).status_code == 200

    try:
        asyncio.run(run())
    finally:
        signal.signal(signal.SIGTERM, prev)
        send_ops._terminating = False
        _undrain()


@pytest.mark.parametrize("path", boot_defer.PROBE_PATHS)
def test_probes_ignore_a_bad_bearer_token(path):
    async def run():
        async with _client() as c:
            r = await c.get(path, headers={"Authorization": "Bearer ifw_bogus"})
            assert r.status_code == 200, (r.status_code, r.text)

    asyncio.run(run())


def test_recovery_rereads_purges_at_acquisition(tmp_path):
    gone, still = (str(900000 + n) for n in range(2))
    calls: list[list[str]] = []

    async def resume(ids, **_kw):
        calls.append(list(ids))

    async def run():
        await server.db_init()
        await account_purge.mark(gone)
        await account_purge.mark(still)
        b = server._Boot(is_test=False, db_ok=True, purges=await account_purge.load_pending())
        assert {gone, still} <= set(b.purges)
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as c, c:
            c.execute(f"DELETE FROM {account_purge.TOMBSTONE} WHERE account_id=?", (gone,))

        async def always():
            return b

        async def leader(_b):
            pass

        with patch.object(server, "_boot_always", always), patch.object(server, "_boot_leader", leader), \
                patch.object(server, "_boot_db", lambda _b: asyncio.sleep(0)), \
                patch.object(server, "_sync_proxy_pool", lambda: None), \
                patch.object(server, "_start_side_loops", _no_side_loops), \
                patch.object(relay_leader, "lock_path", lambda _url: str(tmp_path / relay_leader.FILE)), \
                patch.object(server.account_registry, "resume_removals", resume), \
                patch.object(proxies, "REGISTRY_PATH", tmp_path / "proxies.json"):
            await server._start_event_pumps()
            await asyncio.wait_for(relay_leader._task, 10)
            for _ in range(50):
                if calls:
                    break
                await asyncio.sleep(0.02)
        assert calls and gone not in calls[0] and still in calls[0], calls
        assert not account_purge.pending(gone) and account_purge.pending(still)
        await account_purge.clear_mark(still)

    asyncio.run(run())


def test_lock_path_scopes_non_default_dbs_and_keeps_chatterly_compat(tmp_path):
    assert relay_leader.lock_path(f"sqlite:///{tmp_path / 'chatterly.db'}") == str(tmp_path / relay_leader.FILE)
    a = relay_leader.lock_path(f"sqlite:///{tmp_path / 'a.db'}")
    b = relay_leader.lock_path(f"sqlite:///{tmp_path / 'b.db'}")
    assert a != b and a.endswith("relay-leader-a.db.lock") and b.endswith("relay-leader-b.db.lock")


def test_leader_flag_stays_false_until_takeover_completes(tmp_path):
    lock = tmp_path / relay_leader.FILE
    seen_during: list[tuple[bool, bool]] = []

    async def on_acquire():
        seen_during.append((relay_leader.is_leader(), relay_leader.is_follower()))

    async def run():
        relay_leader.start(str(lock), on_acquire)
        await asyncio.wait_for(relay_leader._task, 5)
        assert seen_during == [(False, False)]
        assert relay_leader.is_leader() is True and relay_leader.is_follower() is False

    asyncio.run(run())


def test_readyz_goes_red_when_boot_or_db_failed():
    async def run():
        async with _client() as c:
            assert (await c.get("/readyz")).status_code == 200
            server._boot_failed = True
            try:
                assert (await c.get("/readyz")).status_code == 503
            finally:
                server._boot_failed = False
            send_ops.mark_db_failed()
            try:
                assert (await c.get("/readyz")).status_code == 503
            finally:
                send_ops._db_failed = False
            assert (await c.get("/readyz")).status_code == 200

    asyncio.run(run())


def test_cross_process_stamp_propagates_kill_switch_and_deactivation():
    import account_health
    import runtime_switches
    aid = f"xproc{uuid.uuid4().hex[:8]}"

    async def run():
        await server.db_init()
        await runtime_switches.load()
        await account_health.load_write_gate()
        assert runtime_switches.on("FULL_AI_CHAT_OFF") is False
        assert account_health.refuses_writes(aid) is False
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as c, c:
            c.execute("INSERT OR REPLACE INTO runtime_switches (name, value_json, updated_by, updated_at)"
                      " VALUES ('FULL_AI_CHAT_OFF', 'true', 'sibling', '2026-12-16T00:00:00')")
            c.execute("INSERT OR REPLACE INTO account_health (account_id, deactivated_at)"
                      " VALUES (?, '2026-12-16 00:00:00')", (aid,))
        try:
            with patch.object(send_ops, "has_other_boot_locks", lambda: True):
                assert runtime_switches.on("FULL_AI_CHAT_OFF") is True
                assert account_health.refuses_writes(aid) is True
                assert await account_health.is_deactivated(aid) is True
        finally:
            await runtime_switches.set_override("FULL_AI_CHAT_OFF", None, by="test")
            await account_health.activate(aid)

    asyncio.run(run())


def test_takeover_reloads_switches_write_gate_and_resyncs_sse(tmp_path):
    import account_health
    import events
    import fanvue_ids
    import runtime_switches
    aid = f"take{uuid.uuid4().hex[:8]}"

    async def run():
        await server.db_init()
        await runtime_switches.load()
        await account_health.load_write_gate()
        sub = events._register("all", frozenset({aid}), frozenset(), tab=True)
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as c, c:
            c.execute("INSERT OR REPLACE INTO runtime_switches (name, value_json, updated_by, updated_at)"
                      " VALUES ('FULL_AI_CHAT_OFF', 'true', 'sibling', '2026-12-16T00:00:00')")
            c.execute("INSERT OR REPLACE INTO account_health (account_id, deactivated_at)"
                      " VALUES (?, '2026-12-16 00:00:00')", (aid,))
        b = server._Boot(is_test=False, db_ok=True, purges=[])
        fanvue_ids._remember(aid, "user", "purged-by-the-old-leader", 1)

        async def always():
            return b

        async def leader(_b):
            events.new_epoch_unless_ring_resumed()

        try:
            with patch.object(server, "_boot_always", always), patch.object(server, "_boot_leader", leader), \
                    patch.object(server, "_boot_db", lambda _b: asyncio.sleep(0)), \
                    patch.object(server, "_boot_recover", lambda _b: asyncio.sleep(0)), \
                    patch.object(server, "_start_side_loops", _no_side_loops), \
                    patch.object(relay_leader, "lock_path", lambda _url: str(tmp_path / relay_leader.FILE)):
                await server._start_event_pumps()
                await asyncio.wait_for(relay_leader._task, 10)
            assert runtime_switches.on("FULL_AI_CHAT_OFF") is True
            assert account_health.refuses_writes(aid) is True
            assert sub.lost is True and sub.cut is False
            assert not fanvue_ids._by_key and not fanvue_ids._by_alias
        finally:
            await events.unsubscribe("all", sub.q)
            await runtime_switches.set_override("FULL_AI_CHAT_OFF", None, by="test")
            await account_health.activate(aid)

    asyncio.run(run())
