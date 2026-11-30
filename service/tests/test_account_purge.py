#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import itertools  # noqa: E402
import sqlite3  # noqa: E402
from datetime import date, datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import Boolean, Date, DateTime, Float, Integer, LargeBinary, Numeric  # noqa: E402

import server  # noqa: E402
import accounts as account_registry  # noqa: E402
import accounts_admin_api  # noqa: E402
import agency_copy  # noqa: E402
import cell_hold  # noqa: E402
import creator_reservations  # noqa: E402
import restore_reconcile  # noqa: E402
import send_ops  # noqa: E402
from db import account_purge  # noqa: E402
from db.engine import sync_database_url  # noqa: E402
from db.models import Base  # noqa: E402

PATH = str(_harness.DB_PATH)
_n = itertools.count(1)


def _db() -> sqlite3.Connection:
    db = sqlite3.connect(PATH, timeout=30, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _raw_install() -> None:
    url = sync_database_url()
    with contextlib.closing(_db()) as db:
        db.execute(send_ops.DDL)
        db.execute(restore_reconcile.DDL)
        db.execute(cell_hold.DDL)
    creator_reservations.install(url)


_raw_install()


def _account_cols(table) -> list[str]:
    return [c.name for c in table.columns
            if "account" in c.name or any(fk.column.table.name == "accounts" for fk in c.foreign_keys)]


PARTNER = "purgePartner"
OVERRIDE = {("s4s_profiles", "daily_limit"): 1, ("s4s_requests", "status"): "pending",
            ("s4s_requests", "to_account_id"): PARTNER, ("s4s_schedule", "status"): "scheduled",
            ("s4s_schedule", "partner_account_id"): PARTNER, ("shifts", "status"): "scheduled",
            ("clock_events", "close_reason"): None}


def _value(col, aid: str, rows: dict, table: str):
    if (table, col.name) in OVERRIDE:
        return OVERRIDE[(table, col.name)]
    if col.name in account_purge.PURGE.get(table, ()) + account_purge.NULL.get(table, ()) \
            + account_purge.KEEP.get(table, ()):
        return aid
    fks = list(col.foreign_keys)
    if fks:
        parent = fks[0].column.table.name
        if parent == "accounts":
            return aid
        got = rows.get((parent, aid))
        if got is not None:
            return got[fks[0].column.name]
        return None if col.nullable else _dummy(col)
    return _dummy(col)


def _dummy(col):
    k = next(_n)
    t = col.type
    if isinstance(t, Boolean):
        return 0
    if isinstance(t, DateTime):
        return datetime(2026, 11, 1, 12, 0, k % 60).isoformat(" ")
    if isinstance(t, Date):
        return date(2026, 1, 1 + k % 28).isoformat()
    if isinstance(t, (Integer, Numeric)):
        return k
    if isinstance(t, Float):
        return float(k)
    if isinstance(t, LargeBinary):
        return b"x"
    return f"v{k}"


def _seed(aid: str) -> dict[tuple[str, str], dict]:
    rows: dict[tuple[str, str], dict] = {}
    failed = {}
    with contextlib.closing(_db()) as db:
        for t in Base.metadata.sorted_tables:
            if t.name in ("accounts", account_purge.TOMBSTONE):
                continue
            for _ in range(2):
                row = {c.name: _value(c, aid, rows, t.name) for c in t.columns}
                cols = ", ".join(f'"{c}"' for c in row)
                try:
                    db.execute(f'INSERT INTO "{t.name}" ({cols}) VALUES ({", ".join("?" * len(row))})',
                                     list(row.values()))
                except sqlite3.Error as e:
                    if (t.name, aid) not in rows:
                        failed[t.name] = str(e)
                    continue
                rows[(t.name, aid)] = row
        for table, (col,) in account_purge.RAW_PURGE.items():
            cols = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")') if r[3] and r[1] != col]
            vals = ["claimed" if c == "state" else f"x{next(_n)}" for c in cols]
            db.execute(f'INSERT INTO "{table}" ("{col}", {", ".join(cols)}) VALUES (?{", ?" * len(cols)})',
                       [aid, *vals])
    return rows, failed


def _insert_account(aid: str) -> None:
    with contextlib.closing(_db()) as db:
        db.execute("INSERT INTO accounts (id, nickname, is_active_default) VALUES (?, ?, 0)", (aid, f"nick {aid}"))


def _counts() -> dict[str, int]:
    with contextlib.closing(_db()) as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def _refs(aid: str) -> dict[str, int]:
    out = {}
    with contextlib.closing(_db()) as db:
        live = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        every = {t.name: tuple(_account_cols(t)) for t in Base.metadata.sorted_tables
                 if _account_cols(t) and t.name not in account_purge.KEEP}
        for table, cols in {**every, **account_purge.RAW_PURGE, "accounts": ("id",)}.items():
            if table not in live:
                continue
            where = " OR ".join(f'"{c}" = ?' for c in cols)
            n = db.execute(f'SELECT COUNT(*) FROM "{table}" WHERE {where}', [aid] * len(cols)).fetchone()[0]
            if n:
                out[table] = n
    return out


def _fk_check() -> list:
    with contextlib.closing(_db()) as db:
        return db.execute("PRAGMA foreign_key_check").fetchall()


def case_every_account_column_is_classified():
    seen, missing, double = set(), [], []
    buckets = (account_purge.PURGE, account_purge.NULL, account_purge.KEEP)
    for t in Base.metadata.sorted_tables:
        for c in _account_cols(t):
            if t.name == account_purge.TOMBSTONE:
                continue
            hits = sum(c in b.get(t.name, ()) for b in buckets)
            seen.add((t.name, c))
            if hits == 0:
                missing.append(f"{t.name}.{c}")
            elif hits > 1:
                double.append(f"{t.name}.{c}")
    assert not missing, f"classify these in db/account_purge.py PURGE/NULL/KEEP: {missing}"
    assert not double, f"classified twice: {double}"
    stale = [f"{t}.{c}" for b in buckets for t, cols in b.items() for c in cols if (t, c) not in seen]
    assert not stale, f"classified but not an account column of a metadata table: {stale}"
    meta = set(Base.metadata.tables)
    raw = {**account_purge.RAW_PURGE, **account_purge.RAW_KEEP}
    with contextlib.closing(_db()) as db:
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            if name in meta:
                continue
            cols = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")') if "account" in r[1]]
            for c in cols:
                assert c in raw.get(name, ()), f"raw table {name}.{c} is not in RAW_PURGE/RAW_KEEP"
    for t in Base.metadata.sorted_tables:
        if t.name in account_purge.PURGE:
            continue
        for fk in t.foreign_key_constraints:
            if fk.referred_table.name in account_purge.PURGE and fk.ondelete != "SET NULL":
                assert len(fk.elements) == 1, f"{t.name}: composite FK into a purged table needs explicit handling"


async def case_purge_clears_one_model_and_leaves_the_other():
    a, b = "purgeA", "purgeB"
    _insert_account(PARTNER)
    _insert_account(a)
    _insert_account(b)
    _, failed_a = _seed(a)
    _, failed_b = _seed(b)
    assert failed_a == failed_b, (failed_a, failed_b)
    assert not failed_a, f"seed these tables (OVERRIDE) so the purge is proven on them: {failed_a}"
    before_a, before_b = _refs(a), _refs(b)
    assert len(before_a) >= 80, before_a
    assert before_a.get("leak_watch_tombstone") is None
    before = _counts()
    assert _fk_check() == [], _fk_check()
    await account_purge.mark(a)
    counts = await account_purge.purge_account(a)
    assert counts, counts
    assert _refs(a) == {}, _refs(a)
    assert _refs(b) == before_b, (before_b, _refs(b))
    assert _fk_check() == [], _fk_check()
    after = _counts()
    for t in ("tracking_clicks", "list_members", "bio_links", "funnel_state", "priority_mass_recipients"):
        if before.get(t):
            assert after[t] == before[t] // 2, (t, before[t], after[t])
    for t in ("users", "employees", "proxies", "leak_watch_tombstone"):
        assert after[t] == before[t], (t, before[t], after[t])
    with contextlib.closing(_db()) as db:
        assert db.execute("SELECT COUNT(*) FROM proxies WHERE assigned_account_id IS NULL").fetchone()[0] >= 2
        assert db.execute("SELECT COUNT(*) FROM leak_watch_tombstone WHERE account_id = ?", (a,)).fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM cell_holds").fetchone()[0] == 0


async def case_purge_is_idempotent():
    a = "purgeIdem"
    _insert_account(a)
    _seed(a)
    await account_purge.mark(a)
    await account_purge.purge_account(a)
    assert _refs(a) == {}
    assert await account_purge.purge_account(a) == {}
    assert await account_purge.purge_account("neverExisted") == {}
    assert not account_purge.pending(a)
    assert _fk_check() == []


async def case_purge_clears_on_disk_state_outside_the_account_dir():
    import os
    import tempfile
    from pathlib import Path

    import proxies as proxy_registry
    import vault_stills

    aid, other = "purgeDisk", "purgeDiskOther"
    _insert_account(aid)
    _seed(aid)
    tmp = Path(tempfile.mkdtemp(prefix="purge_disk_"))
    real = (proxy_registry.REGISTRY_PATH, vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR,
            os.environ.get("BIO_FILES_DIR"))
    proxy_registry.REGISTRY_PATH = tmp / "proxies.json"
    vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR = tmp / "t", tmp / "p", tmp / "i"
    os.environ["BIO_FILES_DIR"] = str(tmp / "bio")
    try:
        proxy_registry.upsert({"label": "shared", "host": "h", "port": 1})
        proxy_registry.assign_account("shared", other)
        proxy_registry.assign_account("shared", aid)
        stills = [d / aid / "1.jpg" for d in (vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR)]
        from bio_pages import files as bio_files
        pid = bio_files.new_id(15)
        with contextlib.closing(_db()) as db:
            db.execute("INSERT INTO bio_profiles (id, owner_user_id, account_id, username) SELECT ?, owner_user_id, ?, ?"
                       " FROM bio_profiles WHERE account_id = ? LIMIT 1", (pid, aid, f"u{pid}", aid))
        stills.append(tmp / "bio" / "profiles" / pid / "a.jpg")
        for f in stills:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")
        await account_purge.mark(aid)
        await account_purge.purge_account(aid)
        assert [f for f in stills if f.parent.exists()] == [], [f for f in stills if f.parent.exists()]
        assert proxy_registry.get_for_account(aid) is None, proxy_registry.load()
        assert proxy_registry.get_for_account(other)["label"] == "shared"
    finally:
        (proxy_registry.REGISTRY_PATH, vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR,
         bio) = real
        if bio is None:
            os.environ.pop("BIO_FILES_DIR", None)
        else:
            os.environ["BIO_FILES_DIR"] = bio


def _install_route_stubs(deleted: dict, spawned: list):
    server._stop_account_pump = lambda aid: None
    server._invalidate_client = lambda aid: None
    server._kick_db_sync = lambda reason: None
    server._spawn_bg = lambda coro, name: spawned.append((name, coro))
    account_registry.get_account = lambda aid: {"id": aid} if aid not in deleted else None
    account_registry.delete_account = lambda aid: deleted.setdefault(aid, True)


CURL = ("curl 'https://onlyfans.com/api2/v2/users/me' -H 'user-id: {aid}' -H 'x-bc: abc' -H 'x-of-rev: r1' "
        "-H 'sign: 1:aa:bb:2' -H 'time: 1700000000000' -H 'user-agent: UA' -b 'sess=x'")


async def case_delete_route_tombstones_until_purge_and_boot_retry_finishes():
    aid = "4242"
    _insert_account(aid)
    _seed(aid)
    deleted, spawned = {}, []
    real = (server._stop_account_pump, server._invalidate_client, server._kick_db_sync, server._spawn_bg,
            account_registry.get_account, account_registry.delete_account)
    _install_route_stubs(deleted, spawned)
    try:
        res = await accounts_admin_api.admin_accounts_remove(aid)
        assert res == {"ok": True}, res
        assert [n for n, _ in spawned] == [f"account-purge:{aid}"], spawned
        spawned[0][1].close()
        assert _refs(aid).get(account_purge.TOMBSTONE) == 1, _refs(aid)
        assert _refs(aid).get("messages"), "purge ran before the background task"
        try:
            account_registry.ensure_platform(aid, "onlyfans")
        except account_registry.PurgePending as e:
            assert "still being cleared" in str(e)
        else:
            raise AssertionError("re-add while purge pending was allowed")
        try:
            await asyncio.to_thread(accounts_admin_api.bootstrap_session,
                                    accounts_admin_api._BootstrapBody(mode="paste-curl", curl=CURL.format(aid=aid)))
        except HTTPException as e:
            assert e.status_code == 409 and "still being cleared" in e.detail, (e.status_code, e.detail)
        else:
            raise AssertionError("bootstrap re-add while purge pending did not 409")

        account_purge._pending.clear()
        assert not account_purge.pending(aid)
        await account_purge.resume()
        assert _refs(aid) == {}, _refs(aid)
        assert not account_purge.pending(aid)
        account_registry.ensure_platform(aid, "onlyfans")
        assert _fk_check() == []
    finally:
        (server._stop_account_pump, server._invalidate_client, server._kick_db_sync, server._spawn_bg,
         account_registry.get_account, account_registry.delete_account) = real


async def case_data_cell_leaves_control_owned_grants_and_blanks_the_stub():
    aid = "purgeCell"
    _insert_account(aid)
    _seed(aid)
    with contextlib.closing(_db()) as db:
        grants = db.execute("SELECT COUNT(*) FROM user_accounts WHERE account_id = ?", (aid,)).fetchone()[0]
    assert grants
    agency_copy.install(sync_database_url(), "data")
    try:
        await account_purge.mark(aid)
        await account_purge.purge_account(aid)
        left = _refs(aid)
        frozen = {t for t in agency_copy.COPIED if t in account_purge.PURGE}
        assert set(left) - frozen == {"accounts"}, left
        assert left["user_accounts"] == grants, left
        with contextlib.closing(_db()) as db:
            assert db.execute("SELECT nickname FROM accounts WHERE id = ?", (aid,)).fetchone() == (None,)
        assert _fk_check() == []
    finally:
        with contextlib.closing(agency_copy._connect(PATH)) as db:
            agency_copy._sync(db, agency_copy._RO, {})


if __name__ == "__main__":
    _harness.run()
