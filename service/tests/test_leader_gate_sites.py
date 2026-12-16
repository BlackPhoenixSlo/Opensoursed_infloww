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
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import create_engine, delete, insert  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import relay_leader  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
import tenant_keys  # noqa: E402
import ultra_decide as ud  # noqa: E402
import ultra_run  # noqa: E402
import platforms  # noqa: E402
from automations import full_ai_catchup, full_ai_live  # noqa: E402
from automations.full_ai_config import DEFAULTS  # noqa: E402
from db import account_purge  # noqa: E402
from db.engine import get_session, sync_database_url  # noqa: E402
from db.models import AccountAiConfig, AutomationRule, UltraPlan  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
OWNER = fx.login_owner("agency_a_owner")
KEYS = {"nanogpt": "sk-test-a", "openrouter": "sk-test-a", "deepseek": "sk-test-a", "typesafe": "sk-test-a"}

_sessions = tempfile.TemporaryDirectory()
account_registry.SESSIONS_DIR = Path(_sessions.name)
account_registry.ACCOUNTS_DIR = account_registry.SESSIONS_DIR / "accounts"
account_registry.ACTIVE_FILE = account_registry.SESSIONS_DIR / "active.json"
_SYNC = create_engine(sync_database_url())


@contextlib.contextmanager
def _role(leader: bool):
    with patch.object(relay_leader, "_leader", leader), patch.object(relay_leader, "_task", object()):
        yield


def _db() -> sqlite3.Connection:
    return sqlite3.connect(str(_harness.DB_PATH), timeout=30, isolation_level=None)


@pytest.mark.parametrize("leader", [False, True])
def test_bootstrap_starts_a_pump_only_on_the_leader(leader):
    aid = f"pump{leader}"

    async def pump(_aid):
        await asyncio.sleep(30)
        return True

    async def run():
        with _role(leader), patch.object(server, "_ws_pump_for_account", pump):
            server._restart_account_pump(aid)
            task = server._account_pumps.get(aid)
            try:
                assert (task is not None) is leader
            finally:
                server._do_stop_account_pump(aid)
    asyncio.run(run())


@pytest.mark.parametrize("leader", [False, True])
def test_full_ai_live_starts_catchup_only_on_the_leader(leader):
    async def reset():
        async with get_session() as s:
            await s.execute(delete(AutomationRule).where(AutomationRule.account_id == AID))
            await s.execute(delete(AccountAiConfig).where(AccountAiConfig.account_id == AID))
            s.add(AccountAiConfig(account_id=AID, full_ai_config_json=json.dumps({"checkpoint": DEFAULTS})))
        await tenant_keys.set_keys(IDS["agency_a_owner"], KEYS)
    asyncio.run(reset())
    calls = []
    with _role(leader), patch.object(full_ai_catchup, "start", calls.append), \
            patch.object(full_ai_catchup, "stop", lambda aid: None):
        r = OWNER.put("/admin/full-ai/mode", json={"account_id": AID, "mode": "live"})
        assert r.status_code == 200, r.text
        OWNER.put("/admin/full-ai/mode", json={"account_id": AID, "mode": "off"})
    assert calls == ([AID] if leader else []), calls


def test_recover_leaves_a_live_siblings_ultra_plans_alone():
    if send_ops._path is None:
        send_ops.install(sync_database_url())
    pid = uuid.uuid4().hex
    plan = {"summary": "sibling's", "steps": []}

    async def add():
        async with get_session() as s:
            s.add(UltraPlan(id=pid, owner_user_id=IDS["agency_a_owner"], source="mcp", plan_json=json.dumps(plan),
                            plan_sha256=ud.digest(plan, pid), status="running", step_states="[]"))

    async def status():
        async with get_session() as s:
            return (await s.get(UltraPlan, pid)).status

    asyncio.run(add())
    lock = os.path.join(send_ops._boot_dir(), f"{uuid.uuid4().hex}.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        asyncio.run(ultra_run.recover())
        assert asyncio.run(status()) == "running"
    finally:
        os.close(fd)
        os.unlink(lock)
    asyncio.run(ultra_run.recover())
    assert asyncio.run(status()) == "interrupted"


def _registered(aid: str) -> None:
    with contextlib.closing(_db()) as db:
        db.execute("INSERT OR IGNORE INTO accounts (id, nickname, is_active_default) VALUES (?, 'fresh', 0)", (aid,))
    with _SYNC.begin() as conn:
        conn.execute(insert(AccountAiConfig.__table__).values(account_id=aid))


def _fresh(aid: str) -> tuple[int, int]:
    with contextlib.closing(_db()) as db:
        return (db.execute("SELECT COUNT(*) FROM accounts WHERE id=?", (aid,)).fetchone()[0],
                db.execute("SELECT COUNT(*) FROM account_ai_config WHERE account_id=?", (aid,)).fetchone()[0])


def _unmark_elsewhere(aid: str) -> None:
    with contextlib.closing(_db()) as db:
        db.execute("DELETE FROM account_purges WHERE account_id=?", (aid,))


def test_resume_skips_an_account_re_registered_after_the_tombstone_read():
    aid = f"rereg{uuid.uuid4().hex[:8]}"
    asyncio.run(account_purge.mark(aid))
    ids = asyncio.run(account_purge.load_pending())
    assert aid in ids
    _unmark_elsewhere(aid)
    _registered(aid)
    account_registry.save_meta(aid, {"id": aid})
    asyncio.run(account_registry.resume_removals([aid]))
    assert _fresh(aid) == (1, 1)
    assert account_registry.is_account(aid)
    assert not account_purge.pending(aid)


def test_purge_keeps_data_of_an_account_re_registered_mid_purge():
    aid = f"midreg{uuid.uuid4().hex[:8]}"
    _registered(aid)
    asyncio.run(account_purge.mark(aid))
    real = asyncio.sleep

    async def sweep_wait(s, *a, **k):
        if s == 7:
            _unmark_elsewhere(aid)
            _registered(aid)
        await real(0)

    async def run():
        with patch.object(asyncio, "sleep", sweep_wait):
            await account_purge.purge_account(aid, final_sweep_delay=7)
    asyncio.run(run())
    assert _fresh(aid) == (1, 1)


def test_leader_rescan_starts_a_creator_made_live_elsewhere_and_keeps_running_loops():
    started = []

    async def live():
        return {"runs", "new"}

    with patch.object(full_ai_live, "live_accounts", live), patch.object(full_ai_catchup, "start",
                                                                         lambda aid, d: started.append((aid, d))), \
            patch.dict(full_ai_catchup._tasks, {"runs": object()}, clear=True):
        asyncio.run(full_ai_catchup.boot(0))
    assert started == [("new", 0)], started


def test_catchup_run_rescans_until_cancelled():
    scans, naps = [], []

    async def boot(delay):
        scans.append(delay)
        if len(scans) == 2:
            raise RuntimeError("db hiccup")

    async def nap(s):
        naps.append(s)
        if len(naps) == 3:
            raise asyncio.CancelledError

    with patch.object(full_ai_catchup, "boot", boot), patch.object(full_ai_catchup, "_sleep", nap):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(full_ai_catchup.run())
    assert scans == [full_ai_catchup.BOOT_DELAY_S, 0, 0], scans
    assert naps == [full_ai_catchup.RESCAN_S] * 3, naps


def _stamp_session(aid: str, body: str) -> None:
    d = account_registry.account_dir(aid)
    d.mkdir(parents=True, exist_ok=True)
    (d / platforms.ONLYFANS.session_file).write_text(body)


def test_leader_reloads_a_pump_whose_session_was_relogged_on_another_relay():
    aid = f"relog{uuid.uuid4().hex[:8]}"
    _stamp_session(aid, '{"session": "session_1.json"}')
    evicted = []

    async def pump(_aid):
        await asyncio.sleep(30)

    async def none():
        return set()

    async def nobody():
        return {}

    async def run():
        with _role(True), patch.object(server, "_ws_pump_for_account", pump), \
                patch.object(server, "_invalidate_client", lambda a=None, only=None: evicted.append(a)), \
                patch.object(server.account_registry, "list_accounts", lambda: [{"id": aid, "has_session": True}]), \
                patch.object(server.account_health, "deactivated_ids", none), \
                patch.object(server.account_health, "dead_session_map", nobody), \
                patch.object(server, "_CELLS", False):
            try:
                await server._reconcile_pumps()
                first = server._account_pumps[aid]
                await server._reconcile_pumps()
                assert server._account_pumps[aid] is first and evicted == []
                _stamp_session(aid, '{"session": "session_22.json"}')
                await server._reconcile_pumps()
                await asyncio.sleep(0)
                assert evicted == [aid] and first.cancelled()
                assert server._account_pumps[aid] is not first and not server._account_pumps[aid].done()
            finally:
                server._do_stop_account_pump(aid)
    asyncio.run(run())


def _plan_row(status: str = "running") -> str:
    if send_ops._path is None:
        send_ops.install(sync_database_url())
    pid = uuid.uuid4().hex
    plan = {"summary": "sibling's", "steps": []}

    async def add():
        async with get_session() as s:
            s.add(UltraPlan(id=pid, owner_user_id=IDS["agency_a_owner"], source="mcp", plan_json=json.dumps(plan),
                            plan_sha256=ud.digest(plan, pid), status=status, step_states="[]"))
    asyncio.run(add())
    return pid


async def _plan_status(pid: str) -> str:
    async with get_session() as s:
        return (await s.get(UltraPlan, pid)).status


SIBLING = r"""
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o644)
fcntl.flock(fd, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.readline()
"""


def test_recover_retries_and_marks_orphans_once_the_sibling_process_exits():
    pid = _plan_row()
    lock = os.path.join(send_ops._boot_dir(), f"{uuid.uuid4().hex}.lock")
    sib = subprocess.Popen([sys.executable, "-c", SIBLING, lock], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           text=True)
    try:
        assert sib.stdout.readline().strip() == "held"

        async def run():
            with patch.object(ultra_run, "RECOVER_RETRY_S", 0.05):
                assert await ultra_run.recover() == 0
                retry = ultra_run._recover_retry
                await asyncio.sleep(0.3)
                assert not retry.done() and await _plan_status(pid) == "running"
                sib.stdin.close()
                assert sib.wait(15) == 0
                await asyncio.wait_for(retry, 10)
                assert await _plan_status(pid) == "interrupted"
        asyncio.run(run())
    finally:
        if sib.poll() is None:
            sib.kill()
        with contextlib.suppress(OSError):
            os.unlink(lock)


def test_kill_switch_recovers_even_with_a_live_sibling(monkeypatch):
    pid = _plan_row()
    lock = os.path.join(send_ops._boot_dir(), f"{uuid.uuid4().hex}.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    monkeypatch.setenv("RELAY_LEADER_LOCK", "0")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        asyncio.run(ultra_run.recover())
        assert asyncio.run(_plan_status(pid)) == "interrupted"
    finally:
        os.close(fd)
        os.unlink(lock)


@pytest.mark.parametrize("broken", ["listdir", "open"])
def test_sibling_check_fails_closed_on_unreadable_boot_locks(broken):
    if send_ops._path is None:
        send_ops.install(sync_database_url())
    lock = os.path.join(send_ops._boot_dir(), f"{uuid.uuid4().hex}.lock")
    open(lock, "w").close()
    real_open = os.open

    def deny(path, *a, **k):
        if broken == "open" and str(path) == lock:
            raise PermissionError(13, "denied")
        return real_open(path, *a, **k)

    def no_list(_d):
        raise PermissionError(13, "denied")
    try:
        assert not send_ops.siblings_alive()
        with patch.object(send_ops.os, "open", deny), \
                patch.object(send_ops.os, "listdir", no_list if broken == "listdir" else os.listdir):
            assert send_ops.siblings_alive()
    finally:
        os.unlink(lock)


def test_old_purge_keeps_a_newer_removals_tombstone():
    aid = f"regen{uuid.uuid4().hex[:8]}"
    _registered(aid)
    asyncio.run(account_purge.mark(aid))
    real = asyncio.sleep

    async def sweep_wait(s, *a, **k):
        if s == 7:
            _unmark_elsewhere(aid)
            with contextlib.closing(_db()) as db:
                db.execute("INSERT INTO account_purges (account_id, requested_at) VALUES (?, '2999-01-01 00:00:00')",
                           (aid,))
        await real(0)

    async def run():
        with patch.object(asyncio, "sleep", sweep_wait):
            await account_purge.purge_account(aid, final_sweep_delay=7)
    asyncio.run(run())
    assert asyncio.run(account_purge.still_marked(aid))
    assert account_purge.pending(aid)
    asyncio.run(account_purge.clear_mark(aid))


def test_resume_waits_for_another_relays_purge_and_then_spares_the_re_registered_creator():
    aid = f"serial{uuid.uuid4().hex[:8]}"
    asyncio.run(account_purge.mark(aid))
    held = asyncio.run(account_purge._flock(account_purge.lock_path(aid)))

    async def run():
        nonlocal held
        resume = asyncio.create_task(account_registry.resume_removals([aid]))
        await asyncio.sleep(0.3)
        assert not resume.done()
        _unmark_elsewhere(aid)
        _registered(aid)
        account_registry.save_meta(aid, {"id": aid})
        os.close(held)
        held = None
        await asyncio.wait_for(resume, 10)
    try:
        asyncio.run(run())
    finally:
        if held is not None:
            os.close(held)
    assert _fresh(aid) == (1, 1)
    assert account_registry.is_account(aid)


def test_register_is_refused_while_another_relay_holds_the_tombstone():
    aid = f"other{uuid.uuid4().hex[:8]}"
    asyncio.run(account_purge.mark(aid))
    account_purge._pending.discard(aid)
    try:
        with pytest.raises(account_purge.AccountWriteConflict):
            account_registry.ensure_platform(aid, "onlyfans")
    finally:
        asyncio.run(account_purge.clear_mark(aid))
    account_registry.ensure_platform(aid, "onlyfans")


def test_cancelled_purge_lock_waiter_leaves_the_lock_free():
    aid = f"cancel{uuid.uuid4().hex[:8]}"
    held = asyncio.run(account_purge._flock(account_purge.lock_path(aid)))

    async def run():
        async def take():
            async with account_purge.purge_lock(aid):
                pass
        waiter = asyncio.create_task(take())
        await asyncio.sleep(0.2)
        waiter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await waiter
        os.close(held)
        await asyncio.sleep(0.2)
        await asyncio.wait_for(take(), 2)
    asyncio.run(run())
