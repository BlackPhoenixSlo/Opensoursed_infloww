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
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import subprocess  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import proxies  # noqa: E402
import send_ops  # noqa: E402

OWNER = fx.seed_two_agencies()["agency_a_owner"]

SERVICE = Path(__file__).resolve().parents[1]
SIBLING = r"""
import os, sys
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + sys.argv[1]
os.environ["CHATTERLY_DB_URL"] = "sqlite:///" + sys.argv[1]
os.environ["CHATTERLY_TEST_MODE"] = "1"
for k in ("OI_CELL_MAP", "OI_ACCOUNTS", "OI_EPOCH"):
    os.environ.pop(k, None)
sys.path.insert(0, os.getcwd())
import send_ops, send_tripwire
send_ops.install("sqlite:///" + sys.argv[1])
print(send_ops.BOOT_ID, flush=True)
for line in sys.stdin:
    cmd, op = line.split()
    if cmd == "claim":
        assert send_ops._claim("onlyfans", "acct", op, "composer", "fan-" + op, "dig", None) is None
    else:
        send_ops._finish("acct", op, "sent", send_tripwire.Budget(op, lambda: None), {"id": 7})
    print("ok", flush=True)
"""


def _url(db: Path) -> str:
    return f"sqlite:///{db}"


def _state(db: Path, op: str) -> str:
    with contextlib.closing(sqlite3.connect(db)) as c:
        return c.execute("SELECT state FROM send_ops WHERE op_id=?", (op,)).fetchone()[0]


def _insert_claim(db: Path, op: str, boot: str | None) -> None:
    with contextlib.closing(sqlite3.connect(db)) as c, c:
        c.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, created_at, updated_at,"
                  " boot_id) VALUES ('acct', ?, 'composer', ?, 'd', 'claimed', '2026-12-15', '2026-12-15', ?)",
                  (op, f"fan-{op}", boot))


class Sibling:
    def __init__(self, db: Path):
        env = {k: v for k, v in os.environ.items() if not k.startswith("OI_")}
        self.p = subprocess.Popen([sys.executable, "-c", SIBLING, str(db)], cwd=SERVICE, env=env, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.boot = self.p.stdout.readline().strip()
        assert self.boot

    def do(self, cmd: str, op: str) -> None:
        self.p.stdin.write(f"{cmd} {op}\n")
        self.p.stdin.flush()
        assert self.p.stdout.readline().strip() == "ok"

    def exit(self) -> None:
        if not self.p.stdin.closed:
            self.p.stdin.close()
        assert self.p.wait(10) == 0


@contextlib.contextmanager
def _ledger(tmp: Path):
    db = tmp / "chatterly.db"
    keep = send_ops._path
    try:
        send_ops.install(_url(db))
        yield db
    finally:
        send_ops._path = keep


def _cols(db: Path) -> set[str]:
    with contextlib.closing(sqlite3.connect(db)) as c:
        return {r[1] for r in c.execute("PRAGMA table_info(send_ops)")}


def test_install_migrates_a_legacy_table_to_exactly_the_ddl_columns(tmp_path):
    fresh, legacy = tmp_path / "fresh.db", tmp_path / "legacy" / "chatterly.db"
    legacy.parent.mkdir()
    with contextlib.closing(sqlite3.connect(fresh)) as c:
        c.execute(send_ops.DDL)
    with contextlib.closing(sqlite3.connect(legacy)) as c:
        c.execute("CREATE TABLE send_ops (account TEXT NOT NULL, op_id TEXT NOT NULL, kind TEXT NOT NULL,"
                  " target TEXT NOT NULL, digest TEXT NOT NULL, epoch INTEGER, data_gen INTEGER, state TEXT NOT NULL,"
                  " upstream_id TEXT, result TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,"
                  " updated_at TEXT NOT NULL, resolved_by TEXT, resolved_at TEXT, PRIMARY KEY (account, op_id))")
    with _ledger(legacy.parent):
        pass
    assert {"boot_id", "claimed_at"} <= _cols(fresh)
    assert _cols(legacy) == _cols(fresh)


def test_a_live_siblings_claim_stays_claimed_and_lands(tmp_path):
    with _ledger(tmp_path) as db:
        a = Sibling(db)
        try:
            a.do("claim", "op-live")
            send_ops.install(_url(db))
            assert send_ops.recover_orphans() == 0
            assert _state(db, "op-live") == "claimed"
            a.do("finish", "op-live")
            assert _state(db, "op-live") == "sent"
        finally:
            a.exit()


def test_a_dead_siblings_claim_and_unscoped_rows_turn_uncertain_but_not_mine(tmp_path):
    with _ledger(tmp_path) as db:
        a = Sibling(db)
        a.do("claim", "op-dead")
        a.exit()
        _insert_claim(db, "op-legacy", None)
        _insert_claim(db, "op-mine", send_ops.BOOT_ID)
        locks = tmp_path / "relay-boot" / "chatterly.db"
        assert len(list(locks.glob("*.lock"))) == 2
        assert send_ops.recover_orphans() == 2
        assert [_state(db, op) for op in ("op-dead", "op-legacy", "op-mine")] == ["uncertain", "uncertain", "claimed"]
        assert [p.name for p in locks.glob("*.lock")] == [f"{send_ops.BOOT_ID}.lock"]


def test_a_claim_whose_lock_file_is_gone_stays_claimed(tmp_path):
    with _ledger(tmp_path) as db:
        a = Sibling(db)
        try:
            a.do("claim", "op-unlinked")
            (tmp_path / "relay-boot" / "chatterly.db" / f"{a.boot}.lock").unlink()
            _insert_claim(db, "op-legacy", None)
            assert send_ops.recover_orphans() == 1
            assert [_state(db, op) for op in ("op-unlinked", "op-legacy")] == ["claimed", "uncertain"]
            a.do("finish", "op-unlinked")
            assert _state(db, "op-unlinked") == "sent"
        finally:
            a.exit()


def test_a_claim_made_by_a_sibling_that_dies_during_recovery_turns_uncertain(tmp_path):
    with _ledger(tmp_path) as db:
        a = Sibling(db)
        real = send_ops._take_dead

        def late_claim_then_die(d, boot):
            if boot == a.boot and a.p.poll() is None:
                a.do("claim", "op-late")
                a.exit()
            return real(d, boot)

        with patch.object(send_ops, "_take_dead", late_claim_then_die):
            assert send_ops.recover_orphans() == 1
        assert a.p.returncode == 0
        assert _state(db, "op-late") == "uncertain"
        assert not (tmp_path / "relay-boot" / "chatterly.db" / f"{a.boot}.lock").exists()


def test_a_read_only_lock_is_probed_and_an_unreadable_one_counts_as_alive(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root opens a mode-000 file")
    with _ledger(tmp_path) as db:
        locks = tmp_path / "relay-boot" / "chatterly.db"
        a, b = Sibling(db), Sibling(db)
        try:
            a.do("claim", "op-a")
            b.do("claim", "op-b")
            (locks / f"{a.boot}.lock").chmod(0o444)
            (locks / f"{b.boot}.lock").chmod(0o000)
            assert send_ops.recover_orphans() == 0
            a.exit()
            b.exit()
            _insert_claim(db, "op-legacy", None)
            assert send_ops.recover_orphans() == 2
            assert [_state(db, op) for op in ("op-a", "op-b", "op-legacy")] == ["uncertain", "claimed", "uncertain"]
            assert not (locks / f"{a.boot}.lock").exists()
        finally:
            (locks / f"{b.boot}.lock").chmod(0o644)
            a.exit()
            b.exit()


def test_boot_always_leaves_holds_and_plans_for_recover():
    import cell_hold
    import cell_mode
    import server
    import ultra_run
    from _send_kill_cell import AID, SYNC_URL, cells
    from db.engine import get_session
    from db.models import UltraPlan

    plan = uuid.uuid4().hex[:32]
    db = _harness.DB_PATH

    def meta() -> tuple[int, int]:
        with contextlib.closing(sqlite3.connect(db)) as c:
            return c.execute("SELECT data_gen, last_data_gen FROM cell_meta").fetchone()

    def restore_holds() -> list[tuple[str, str, str]]:
        with contextlib.closing(sqlite3.connect(db)) as c:
            return c.execute("SELECT platform, account, op FROM cell_holds WHERE why='restore' AND set_by='boot'"
                             " AND released_at IS NULL").fetchall()

    async def run():
        await server.db_init()
        async with get_session() as s:
            s.add(UltraPlan(id=plan, owner_user_id=OWNER, source="ui", status="running", plan_json="{}",
                            plan_sha256="x", step_states=json.dumps([])))
        cell_mode.install_meta(SYNC_URL)
        cell_hold.open_store(SYNC_URL)
        with contextlib.closing(sqlite3.connect(db)) as c, c:
            c.execute("UPDATE cell_meta SET data_gen=2, last_data_gen=1")
        try:
            with cells(), patch.dict(os.environ, OI_CELL_ID="c1"), \
                    patch.object(proxies, "REGISTRY_PATH", Path(tempfile.mkdtemp()) / "proxies.json"):
                b = await server._boot_always()
                await server._boot_db(b)
                assert cell_hold._path is not None and send_ops._path is not None
                assert cell_mode.data_gen() == 2
                assert meta() == (2, 1) and restore_holds() == []
                async with get_session() as s:
                    assert (await s.get(UltraPlan, plan)).status == "running"
                await server._boot_recover(b)
                assert restore_holds() == [("onlyfans", AID, "data_gen 1->2")]
            async with get_session() as s:
                assert (await s.get(UltraPlan, plan)).status != "running"
            assert plan not in ultra_run._TASKS
        finally:
            with contextlib.closing(sqlite3.connect(db)) as c, c:
                c.execute("UPDATE cell_holds SET released_by='test', released_at='2026-12-15'"
                          " WHERE released_at IS NULL")
                c.execute("UPDATE cell_meta SET data_gen=1, last_data_gen=1")
            cell_mode.install_meta(SYNC_URL)

    asyncio.run(run())


def test_cell_hold_blocks_readiness_and_automations_until_boot_completes_and_recovers_foreign(tmp_path):
    import cell_hold
    import cell_mode
    from _send_kill_cell import AID, SYNC_URL, cells

    async def run():
        with _ledger(tmp_path) as db:
            _insert_claim(db, "op-restored-nolock", "deadboot999")
            with cells(), patch.dict(os.environ, OI_CELL_ID="c1", OI_CELL_OWNER_MARK=""):
                cell_mode.install_meta(f"sqlite:///{db}")
                cell_hold.open_store(f"sqlite:///{db}")
                try:
                    assert cell_hold.boot_ready() is False
                    assert send_ops.readiness("c1")["ready"] is False
                    assert cell_hold.held(AID) is not None
                    with contextlib.closing(sqlite3.connect(db)) as c, c:
                        c.execute("UPDATE cell_meta SET data_gen=2, last_data_gen=1")
                    cell_mode.install_meta(f"sqlite:///{db}")
                    await cell_hold.boot(f"sqlite:///{db}")
                    assert cell_hold.boot_ready() is True
                    assert send_ops.readiness("c1")["ready"] is True
                    assert _state(db, "op-restored-nolock") == "uncertain"
                finally:
                    cell_hold._path = None
                    cell_hold._booted = True

    asyncio.run(run())


def test_ultra_recover_spares_plan_started_during_query_await():
    import ultra_run
    from db.engine import get_session
    from db.models import UltraPlan
    import server

    plan_id = f"race-{uuid.uuid4().hex[:8]}"

    async def run():
        await server.db_init()
        async with get_session() as s:
            s.add(UltraPlan(id=plan_id, owner_user_id=OWNER, source="ui", status="running", plan_json="{}",
                            plan_sha256="x", step_states=json.dumps([])))
        orig_get = ultra_run.get_session

        @contextlib.asynccontextmanager
        async def racing_session():
            async with orig_get() as s:
                orig_exec = s.execute
                async def exec_and_register(*a, **kw):
                    res = await orig_exec(*a, **kw)
                    ultra_run._TASKS[plan_id] = object()
                    return res
                s.execute = exec_and_register
                yield s

        try:
            with patch.object(ultra_run, "get_session", racing_session):
                n = await ultra_run._recover_rows()
            assert n == 0
            async with get_session() as s:
                assert (await s.get(UltraPlan, plan_id)).status == "running"
        finally:
            ultra_run._TASKS.pop(plan_id, None)
            async with get_session() as s:
                row = await s.get(UltraPlan, plan_id)
                if row is not None:
                    await s.delete(row)

    asyncio.run(run())


def test_ultra_recover_skips_this_processes_running_and_planning_plans():
    import server
    import ultra_plan
    import ultra_run
    from db.engine import get_session
    from db.models import UltraPlan

    running, planning, orphan = (uuid.uuid4().hex[:32] for _ in range(3))

    async def run():
        await server.db_init()
        async with get_session() as s:
            for pid, status in ((running, "running"), (planning, "planning"), (orphan, "running")):
                s.add(UltraPlan(id=pid, owner_user_id=OWNER, source="ui", status=status, plan_json="{}",
                                plan_sha256="x", step_states="[]"))
        with patch.dict(ultra_run._TASKS, {running: None}), patch.dict(ultra_plan._TASKS, {planning: None}):
            assert await ultra_run.recover() >= 1
        async with get_session() as s:
            return tuple([(await s.get(UltraPlan, pid)).status for pid in (running, planning, orphan)])

    assert asyncio.run(run()) == ("running", "planning", "interrupted")


def test_a_siblings_cleanup_between_create_and_lock_cannot_orphan_my_lock(tmp_path):
    keep_path, real_flock = send_ops._path, send_ops.fcntl.flock
    boot_dir = tmp_path / "relay-boot" / "chatterly.db"
    sibling_ran: list[int] = []

    def flock(fd, op):
        if op == send_ops.fcntl.LOCK_EX and not sibling_ran:
            sibling_ran.append(1)
            with patch.object(send_ops, "BOOT_ID", "sibling"):
                send_ops.recover_orphans()
        return real_flock(fd, op)

    with patch.dict(send_ops._boot_locks):
        try:
            with patch.object(send_ops.fcntl, "flock", flock):
                send_ops.install(_url(tmp_path / "chatterly.db"))
            mine = send_ops._boot_locks[str(boot_dir)]
            assert sibling_ran
            assert os.fstat(mine).st_ino == (boot_dir / f"{send_ops.BOOT_ID}.lock").stat().st_ino
            assert send_ops._take_dead(str(boot_dir), send_ops.BOOT_ID) is None
        finally:
            if (fd := send_ops._boot_locks.get(str(boot_dir))) is not None:
                os.close(fd)
            send_ops._path = keep_path
