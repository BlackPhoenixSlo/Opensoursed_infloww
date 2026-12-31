from __future__ import annotations

import _harness

_harness.bootstrap()

import ast  # noqa: E402
import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

os.environ["LOGIN_DEVICES"] = "1"

import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402
from sqlalchemy import text  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import clock_api  # noqa: E402
import commit_cache  # noqa: E402
import employees  # noqa: E402
import split_inbox_api  # noqa: E402
import token_auth  # noqa: E402
import vault_ai_api  # noqa: E402
from db import commit_watch, of_writer  # noqa: E402
from db.engine import engine, get_session  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER, CHATTER, AID, OTHER = IDS["agency_a_owner"], IDS["chatter_a"], IDS["creator_a"], IDS["creator_b"]
HARMLESS = "UPDATE accounts SET color = :v WHERE id = :a"
FOLDERS = ("chatter_folder_access",)

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _seen(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _raw(*statements: tuple) -> None:
    with sqlite3.connect(_harness.DB_PATH, timeout=10) as db:
        for q, *p in statements:
            db.execute(q, p)
    db.close()


def _elsewhere(*statements: tuple) -> None:
    code = ("import json,sqlite3,sys\nc=sqlite3.connect(sys.argv[1],timeout=10)\n"
            "[c.execute(q,p) for q,*p in json.loads(sys.argv[2])]\nc.commit()\nc.close()\n")
    subprocess.run([sys.executable, "-c", code, str(_harness.DB_PATH), json.dumps(statements)], check=True, timeout=30)


class _Probe:
    def __init__(self, *tables: str):
        self.tables, self.loads = tables, 0

    async def _load(self):
        self.loads += 1
        return self.loads

    async def reloads(self, write) -> int:
        await self.read()
        before = self.loads
        await write()
        await self.read()
        return self.loads - before

    async def read(self):
        return await commit_cache.read(("t", "probe", self.tables), self._load, self.tables)


async def _own(q: str, **p) -> None:
    async with get_session() as s:
        await s.execute(text(q), p)


async def _own_locked_first(q: str, **p) -> None:
    async with of_writer.immediate() as conn:
        await conn.execute(text(q), p)


async def _own_autocommit(q: str, **p) -> None:
    async with engine.connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text(q), p)


OWN = (_own, _own_locked_first, _own_autocommit)


async def case_an_unrelated_own_commit_keeps_the_entry():
    for i, write in enumerate(OWN):
        probe = _Probe(*FOLDERS)
        n = await probe.reloads(lambda: write(HARMLESS, v=f"#00000{i}", a=OTHER))
        assert n == 0, f"{write.__name__} cost {n} reloads"


async def case_a_write_to_a_named_table_reloads_at_once():
    grant = ("INSERT INTO chatter_folder_access (chatter_id, account_id, folder_id, created_at) "
             "VALUES ('{c}', '{a}', {f}, '2026-01-01')")
    sql = [grant.format(c=CHATTER, a=AID, f=f) for f in range(1, 6)]
    probe = _Probe(*FOLDERS)
    for write, q in zip(OWN, sql):
        assert await probe.reloads(lambda: write(q)) == 1, write.__name__

    async def raw():
        _raw((sql[3],))

    async def other_process():
        _elsewhere((sql[4],))
    assert await probe.reloads(raw) == 1
    assert await probe.reloads(other_process) == 1
    assert await probe.reloads(lambda: _own("DELETE FROM chatter_folder_access")) == 1


async def case_cascades_and_triggers_count_as_writes():
    async def with_chatter(cid: str):
        await _own("INSERT INTO chatters (id, username, password, is_active, created_at, last_seen_at) "
                   "VALUES (:i, :i, 'x', 1, '2026-01-01', '2026-01-01')", i=cid)
        await _own("INSERT INTO chatter_users (chatter_id, user_id, created_at) VALUES (:c, :u, '2026-01-01')", c=cid, u=OWNER)
    await with_chatter("nsq2-gone")
    links = _Probe("chatter_users")
    assert await links.reloads(lambda: _own("UPDATE chatters SET color = '#1' WHERE id = 'nsq2-gone'")) == 0
    assert await links.reloads(lambda: _own("DELETE FROM chatters WHERE id = 'nsq2-gone'")) == 1, "ON DELETE CASCADE"

    await _own("CREATE TRIGGER nsq2_t AFTER UPDATE ON accounts BEGIN UPDATE chatter_users SET created_at = created_at; END")
    try:
        assert await links.reloads(lambda: _own(HARMLESS, v="#222222", a=OTHER)) == 1, "trigger made after the first commit"
    finally:
        await _own("DROP TRIGGER nsq2_t")
    await links.read()
    assert await links.reloads(lambda: _own(HARMLESS, v="#333333", a=OTHER)) == 0


async def case_a_rolled_back_or_uncertain_write_never_hides_one():
    probe = _Probe(*FOLDERS)

    async def rolled_back():
        async with engine.connect() as conn:
            await conn.execute(text("DELETE FROM chatter_folder_access"))
            await conn.rollback()
    assert await probe.reloads(rolled_back) == 0

    async def cte():
        async with get_session() as s:
            await s.execute(text(HARMLESS), {"v": "#444444", "a": OTHER})
            await s.execute(text("WITH x AS (SELECT 1) DELETE FROM chatter_folder_access WHERE folder_id IN (SELECT * FROM x)"))
    assert await probe.reloads(cte) == 1


def case_statement_targets():
    c = commit_watch.classify
    assert c("SELECT 1") is c("  pragma x") is c("WITH a AS (SELECT 1) SELECT * FROM a") is None
    assert c('INSERT INTO "chats" (a) VALUES (1)') == c("UPDATE OR IGNORE Chats SET a = 1") == {("chats", False)}
    assert c("DELETE FROM main.chats") == c("INSERT OR REPLACE INTO chats VALUES (1)") == c("REPLACE INTO chats VALUES (1)") \
        == {("chats", True)}
    assert c("INSERT INTO perf.perf_events VALUES (1)") is None
    for odd in ("CREATE TABLE x (a)", "/* hi */ DELETE FROM chats", "WITH a AS (SELECT 1) DELETE FROM chats", "VACUUM"):
        assert c(odd) == {commit_watch.ANY}, odd
    assert commit_watch.dml_targets("BEGIN INSERT INTO a VALUES (1) ON CONFLICT DO UPDATE SET b = 1; DELETE FROM c; END") \
        == {("a", False), ("c", True)}


async def case_another_writers_commit_inside_ours_is_not_taken_for_ours():
    real, probe, landed = commit_cache._peek, _Probe(*FOLDERS), []

    def foreign():
        db = sqlite3.connect(_harness.DB_PATH, timeout=0, isolation_level=None)
        try:
            db.execute("UPDATE chatters SET color = ?", (f"f{len(landed)}",))
            landed.append(1)
        except sqlite3.OperationalError:
            landed.append(0)
        finally:
            db.close()

    for write in (_own, _own_autocommit):
        for nth in (1, 2):
            for first in (True, False):
                calls = 0

                def peek():
                    nonlocal calls
                    calls += 1
                    if calls != nth:
                        return real()
                    if first:
                        foreign()
                    out = real()
                    if not first:
                        foreign()
                    return out

                async def raced():
                    commit_cache._peek = peek
                    try:
                        await write(HARMLESS, v="#555555", a=OTHER)
                    finally:
                        commit_cache._peek = real
                n = await probe.reloads(raced)
                assert calls == 2 and n == landed[-1], (write.__name__, nth, first, calls, landed[-1], n)
    assert landed == [0, 0, 1, 1, 1, 1, 1, 1], landed


async def case_an_error_while_attributing_never_fails_the_write():
    real, probe = commit_cache._reached, _Probe(*FOLDERS)

    def broken(_wrote):
        raise RuntimeError("no schema")
    commit_cache._reached = broken
    try:
        assert await probe.reloads(lambda: _own(HARMLESS, v="#666666", a=OTHER)) == 1
    finally:
        commit_cache._reached = real
    async with get_session() as s:
        assert (await s.execute(text("SELECT color FROM accounts WHERE id = :a"), {"a": OTHER})).scalar() == "#666666"


async def case_never_older_than_the_db_while_both_sides_write():
    stop, wrong, hits = threading.Event(), [], 0
    db = sqlite3.connect(_harness.DB_PATH, timeout=10, isolation_level=None, check_same_thread=False)

    async def color():
        async with get_session() as s:
            return (await s.execute(text("SELECT color FROM chatters WHERE id = :c"), {"c": CHATTER})).scalar()

    async def ours():
        i = 0
        while not stop.is_set():
            i += 1
            await _own_locked_first(HARMLESS, v=f"#{i:06d}", a=OTHER)

    writers = [asyncio.create_task(ours()) for _ in range(3)]
    loads = 0

    async def counted():
        nonlocal loads
        loads += 1
        return await color()
    try:
        for i in range(150):
            await asyncio.to_thread(db.execute, "UPDATE chatters SET color = ? WHERE id = ?", (f"r{i}", CHATTER))
            for _ in range(4):
                got = await commit_cache.read(("t", "color"), counted, ("chatters",))
                hits += 1
                if got != f"r{i}":
                    wrong.append((i, got))
                await asyncio.sleep(0)
    finally:
        stop.set()
        await asyncio.gather(*writers)
        db.close()
    assert not wrong, wrong[:5]
    print(f"      {hits} reads, {loads} loads while both sides wrote")


def _cached_reads() -> list[str]:
    keys: dict[tuple, str] = {}
    for path in Path(commit_cache.__file__).parent.rglob("*.py"):
        if "tests" in path.parts or "commit_cache" not in (src := path.read_text()):
            continue
        assert "from commit_cache import" not in src and "import commit_cache as" not in src, f"{path}: not seen below"
        for fn in ast.walk(ast.parse(src)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            assigned = {t.id: a.value for a in ast.walk(fn) if isinstance(a, ast.Assign)
                        for t in a.targets if isinstance(t, ast.Name)}
            for call in ast.walk(fn):
                if (isinstance(call, ast.Call) and ast.unparse(call.func) == "commit_cache.read"
                        and (at := (path, call.lineno)) not in keys):
                    key = call.args[0]
                    keys[at] = (assigned[key.id] if isinstance(key, ast.Name) else key).elts[0].value
    return sorted(keys.values())


async def case_every_cached_read_names_every_table_it_reads():
    _raw(("CREATE TABLE IF NOT EXISTS agency_copy_missing_owners (user_id TEXT PRIMARY KEY, since TEXT NOT NULL)",),
         ("CREATE TABLE IF NOT EXISTS agency_copy_version (grant_gen INTEGER NOT NULL)",))
    await _own("INSERT INTO chatter_folder_access (chatter_id, account_id, folder_id, created_at) "
               "VALUES (:c, :a, 1, '2026-01-01')", c=CHATTER, a=AID)
    got: dict[str, tuple] = {}
    real = commit_cache.read

    async def spy(key, load, tables):
        got[key[0]] = (load, tables)
        return await real(key, load, tables)
    commit_cache.read = spy
    try:
        await auth._get_owner_session(OWNER, 1, copied=True)
        await chatters.cached_identity(CHATTER)
        await token_auth.resolve("nope")
        await actor_token.committed_gen()
        await employees.may_act_as(SimpleNamespace(id=OWNER, is_admin=False), 1)
        signed_in = chatters._request_chatter.set((await chatters.cached_identity(CHATTER)).identity)
        try:
            await chatters.me()
            await chatters.me_accounts()
            assert (await chatters.me_folder_access(AID)).restricted
            await clock_api._status()
            await split_inbox_api.get_split_inbox(AID)
            await vault_ai_api.visible_ids(AID, [1])
            await vault_ai_api.is_hidden_vault_media(AID, 1)
        finally:
            chatters._request_chatter.reset(signed_in)
    finally:
        commit_cache.read = real
    assert sorted(got) == (cached := _cached_reads()), f"driven {sorted(got)}, in service/ {cached}"
    with sqlite3.connect(_harness.DB_PATH) as db:
        real_tables = {n for n, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name, (load, tables) in got.items():
            _sql.clear()
            await load()
            read: set[str] = set()

            def note(action, a, _b, _db, _c):
                if action == sqlite3.SQLITE_READ and a in real_tables:
                    read.add(a)
                return sqlite3.SQLITE_OK
            db.set_authorizer(note)
            for q, p in _sql:
                db.execute(f"EXPLAIN {q}", p)
            db.set_authorizer(None)
            assert read and read <= set(tables) <= real_tables, f"{name}: reads {sorted(read)}, names {tables}"


def main() -> None:
    for name, case in list(globals().items()):
        if name.startswith("case_"):
            r = case()
            if asyncio.iscoroutine(r):
                asyncio.run(r)
            print(f"  ok  {name[5:]}")
    print("PASS test_nsq2_commit_tables")


if __name__ == "__main__":
    main()
