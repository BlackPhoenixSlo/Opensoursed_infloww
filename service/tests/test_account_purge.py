#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import itertools  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from datetime import date, datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import Boolean, Date, DateTime, Float, Integer, LargeBinary, Numeric  # noqa: E402

import server  # noqa: E402
import auth  # noqa: E402
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace  # noqa: E402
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

_sessions = tempfile.TemporaryDirectory()
account_registry.SESSIONS_DIR = Path(_sessions.name)
account_registry.ACCOUNTS_DIR = account_registry.SESSIONS_DIR / "accounts"
account_registry.ACTIVE_FILE = account_registry.SESSIONS_DIR / "active.json"


PATH = str(_harness.DB_PATH)
_n = itertools.count(1)


def _db() -> sqlite3.Connection:
    db = sqlite3.connect(PATH, timeout=30, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("ATTACH DATABASE ? AS perf", (str(_harness.perf_path(_harness.DB_PATH)),))
    return db


def _tables(db: sqlite3.Connection) -> set[str]:
    return {r[0] for s in ("main", "perf") for r in db.execute(f"SELECT name FROM {s}.sqlite_master WHERE type='table'")}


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
            ("clock_events", "close_reason"): None,
            ("relay_events", "kind"): "notice", ("fan_reply_controls", "mode"): "ai"}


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
        names = _tables(db)
        return {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}


def _refs(aid: str) -> dict[str, int]:
    out = {}
    with contextlib.closing(_db()) as db:
        live = _tables(db)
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
        for col in t.columns:
            if any(fk.column.table.name == "accounts" and fk.ondelete == "SET NULL" for fk in col.foreign_keys):
                assert (col.name in account_purge.NULL.get(t.name, ())
                        or col.name in t.info.get("purge_account_cols", ())), (t.name, col.name)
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
    assert before_a.get("proxies"), before_a
    before = _counts()
    assert _fk_check() == [], _fk_check()
    await account_purge.mark(a)
    counts = await account_purge.purge_account(a, final_sweep_delay=0)
    assert counts, counts
    assert _refs(a) == {}, _refs(a)
    assert _refs(b) == before_b, (before_b, _refs(b))
    assert _fk_check() == [], _fk_check()
    after = _counts()
    for t in ("tracking_clicks", "list_members", "bio_links", "funnel_state", "priority_mass_recipients"):
        if before.get(t):
            assert after[t] == before[t] // 2, (t, before[t], after[t])
    for t in ("users", "employees", "proxies", "clock_events", "leak_watch_tombstone"):
        assert after[t] == before[t], (t, before[t], after[t])
    with contextlib.closing(_db()) as db:
        assert db.execute("SELECT COUNT(*) FROM clock_events WHERE account_id IS NULL").fetchone()[0] >= 2
        assert db.execute("SELECT COUNT(*) FROM proxies WHERE assigned_account_id IS NULL").fetchone()[0] >= 2
        assert db.execute("SELECT COUNT(*) FROM leak_watch_tombstone WHERE account_id = ?", (a,)).fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM cell_holds").fetchone()[0] == 0


async def case_purge_is_idempotent():
    a = "purgeIdem"
    _insert_account(a)
    _seed(a)
    await account_purge.mark(a)
    await account_purge.purge_account(a, final_sweep_delay=0)
    assert _refs(a) == {}
    assert await account_purge.purge_account(a, final_sweep_delay=0) == {}
    assert await account_purge.purge_account("neverExisted", final_sweep_delay=0) == {}
    assert not account_purge.pending(a)
    assert _fk_check() == []


async def _remove_and_add_again(aid: str) -> None:
    await account_purge.mark(aid)
    await account_purge.purge_account(aid, final_sweep_delay=0)
    _insert_account(aid)


async def case_a_creator_added_again_gives_no_two_fans_one_alias():
    import fanvue_ids

    aid, other = "purgeAlias", "purgeAliasOther"
    _insert_account(aid)
    old = fanvue_ids.to_alias(aid, "fan", "old-fan")
    kept = fanvue_ids.to_alias(other, "fan", "old-fan")
    await _remove_and_add_again(aid)
    try:
        fanvue_ids.to_uuid(aid, "fan", old)
    except fanvue_ids.UnknownAlias:
        pass
    else:
        raise AssertionError("a removed Creator's alias still names her fan")
    first = fanvue_ids.to_alias(aid, "fan", "new-fan")
    second = fanvue_ids.to_alias(aid, "fan", "old-fan")
    assert first != second, "two fans share one alias"
    assert [fanvue_ids.to_uuid(aid, "fan", a) for a in (first, second)] == ["new-fan", "old-fan"]
    assert fanvue_ids._by_key[other, "fan", "old-fan"] == kept, "the purge forgot another Creator's aliases"


async def case_a_creator_added_again_never_hands_out_a_number_of_her_first_life():
    import fanvue_ids
    import loyalfans_backend  # noqa: F401
    import loyalfans_ids

    for aid, alias, name in (("purgeLifeFv", fanvue_ids.to_alias, fanvue_ids.to_uuid),
                             ("purgeLifeLf", lambda a, _, fan: int(loyalfans_ids.fan_alias(a, fan)),
                              lambda a, _, n: loyalfans_ids.fan_uid(a, n))):
        _insert_account(aid)
        with patch.object(fanvue_ids, "_clock", lambda: 1_800_000_000):
            old = {alias(aid, "fan", f"old-{n}") for n in range(5)}
        await _remove_and_add_again(aid)
        with patch.object(fanvue_ids, "_clock", lambda: 1_800_000_001):
            new = {alias(aid, "fan", f"new-{n}") for n in range(5)}
        assert len(old) == len(new) == 5 and not old & new, (aid, old & new)
        for number in old:
            try:
                got = name(aid, "fan", number)
            except (fanvue_ids.UnknownAlias, loyalfans_ids.UnknownAlias):
                continue
            raise AssertionError(f"{number} of the first life now names {got}")


async def case_a_creator_added_again_starts_a_fresh_loyalfans_poll():
    import loyalfans_backend
    import loyalfans_poll

    aid = "purgePoll"
    _insert_account(aid)
    path = account_registry.account_dir(aid) / loyalfans_backend.POLL_FILENAME
    old = loyalfans_poll._LIVE[path] = loyalfans_poll._Live(state=loyalfans_poll._State(aid, 1, 1))
    old.doc = old.state.doc()
    old.write(path)
    await _remove_and_add_again(aid)
    assert path not in loyalfans_poll._LIVE and not path.exists()
    old.doc = {**old.doc, "floor": 2}
    old.write(path)
    assert not path.exists(), "a late save of the removed Creator's poller came back"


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
        account_registry.upsert_account(other, platform="fansly")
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
        await account_registry.resume_removals([aid])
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


async def case_delete_denies_other_owner_before_side_effects():
    aid = "123456789012345678"
    account_registry.save_meta(aid, {"id": aid, "platform": "fansly"})
    with contextlib.closing(_db()) as db:
        db.execute("INSERT INTO users (id, username, password) VALUES ('other', 'other', 'test-credential')")
    client = _harness.make_client()
    login = await asyncio.to_thread(client.post, "/auth/login", json={"username": "other", "password": "test-credential"})
    assert login.status_code == 200
    with patch.object(accounts_admin_api, "_stop_account_pump") as stop, \
            patch.object(accounts_admin_api, "_invalidate_client"), \
            patch.object(account_registry, "delete_account", return_value=False), \
            patch.object(account_purge, "mark", side_effect=AssertionError("Delete attempted to mark an unowned Creator")):
        response = await asyncio.to_thread(client.delete, f"/admin/accounts/{aid}")
    assert response.status_code == 403
    stop.assert_not_called()
    assert account_registry.is_account(aid)
    assert not account_purge.pending(aid)


async def case_delete_route_tombstones_until_purge_and_boot_retry_finishes():
    aid = "4242"
    _insert_account(aid)
    _seed(aid)
    deleted, spawned = {}, []
    real = (server._stop_account_pump, server._invalidate_client, server._kick_db_sync, server._spawn_bg,
            account_registry.get_account, account_registry.delete_account)
    _install_route_stubs(deleted, spawned)
    with contextlib.closing(_db()) as db:
        db.execute("DELETE FROM user_accounts WHERE account_id = ?", (aid,))
        db.execute("INSERT INTO users (id, username, password) VALUES ('bootstrap-owner', 'bootstrap-owner', 'test-credential')")
    client = _harness.make_client()
    login = await asyncio.to_thread(client.post, "/auth/login", json={"username": "bootstrap-owner", "password": "test-credential"})
    assert login.status_code == 200
    token = auth._request_user.set(auth.AuthedUser("owner", "owner", frozenset({aid})))
    try:
        res = await accounts_admin_api.admin_accounts_remove(aid)
        assert res == {"ok": True}, res
        assert [n for n, _ in spawned] == [f"account-purge:{aid}"], spawned
        spawned[0][1].close()
        assert _refs(aid).get(account_purge.TOMBSTONE) == 1, _refs(aid)
        assert _refs(aid).get("messages"), "purge ran before the background task"
        try:
            account_registry.ensure_platform(aid, "onlyfans")
        except account_purge.AccountWriteConflict as e:
            assert not isinstance(e, account_registry.PlatformCollision)
            assert "still being cleared" in str(e)
        else:
            raise AssertionError("re-add while purge pending was allowed")
        with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network call")):
            response = await asyncio.to_thread(client.post, "/admin/session/bootstrap",
                                               json={"mode": "paste-curl", "curl": CURL.format(aid=aid)})
        assert response.status_code == 409 and "still being cleared" in response.json()["detail"], response.text

        account_purge._pending.clear()
        assert not account_purge.pending(aid)
        import platforms
        import transaction_ingest
        account_registry.save_meta(aid, {"id": aid})
        (account_registry.account_dir(aid) / platforms.SESSION_FILES[0]).write_text("{}")
        await account_purge.load_pending()
        assert aid not in await transaction_ingest.live_account_ids()
        account_registry.delete_account = real[-1]
        await account_registry.resume_removals(await account_purge.load_pending())
        assert not account_registry.account_dir(aid).exists()
        assert _refs(aid) == {}, _refs(aid)
        assert not account_purge.pending(aid)
        account_registry.ensure_platform(aid, "onlyfans")
        assert _fk_check() == []
    finally:
        auth._request_user.reset(token)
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
        await account_purge.purge_account(aid, final_sweep_delay=0)
        left = _refs(aid)
        frozen = {t for t in agency_copy.COPIED if t in account_purge.PURGE or t in account_purge.NULL}
        assert set(left) - frozen == {"accounts"}, left
        assert left["user_accounts"] == grants, left
        with contextlib.closing(_db()) as db:
            assert db.execute("SELECT nickname FROM accounts WHERE id = ?", (aid,)).fetchone() == (None,)
        assert _fk_check() == []
    finally:
        with contextlib.closing(agency_copy._connect(PATH)) as db:
            agency_copy._sync(db, agency_copy._RO, {})


async def case_shared_creator_refuses_removal():
    aid = "purgeShared"
    _insert_account(aid)
    with contextlib.closing(_db()) as db:
        for uid in ("shared-a", "shared-b"):
            db.execute("INSERT INTO users (id, username, password) VALUES (?, ?, 'x')", (uid, uid))
            db.execute("INSERT INTO user_accounts (user_id, account_id) VALUES (?, ?)", (uid, aid))
    token = auth._request_user.set(auth.AuthedUser("shared-a", "shared-a", frozenset({aid})))
    try:
        account_registry.save_meta(aid, {"id": aid})
        with patch.object(accounts_admin_api, "_stop_account_pump") as stop, \
                patch.object(accounts_admin_api, "_invalidate_client"), \
                patch.object(account_purge, "mark", side_effect=AssertionError("Delete attempted to mark a shared Creator")):
            try:
                await accounts_admin_api.admin_accounts_remove(aid)
            except HTTPException as e:
                assert e.status_code == 409
            else:
                raise AssertionError("Delete accepted a shared Creator")
        stop.assert_not_called()
        assert account_registry.is_account(aid)
        assert _refs(aid)["user_accounts"] == 2
        assert not account_purge.pending(aid)
    finally:
        auth._request_user.reset(token)


async def case_concurrent_grant_is_refused_during_delete():
    from db.repo import ensure_user_account_link

    aid, first, second = "purgeConcurrent", "concurrent-a", "concurrent-b"
    account_registry.save_meta(aid, {"id": aid})
    _insert_account(aid)
    with contextlib.closing(_db()) as db:
        for uid in (first, second):
            db.execute("INSERT INTO users (id, username, password) VALUES (?, ?, 'x')", (uid, uid))
    await ensure_user_account_link(first, aid)
    grant = auth.GrantAccountBody(account_id=aid, admin_password="test")

    async def drop_watches(**kwargs):
        async def _master_grant():
            mt = auth._request_user.set(auth.AuthedUser("master", "master", frozenset({aid}), is_admin=True))
            try:
                return await auth.admin_grant_user_account(second, grant)
            finally:
                auth._request_user.reset(mt)

        for insert in (_master_grant,
                       lambda: ensure_user_account_link(second, aid)):
            try:
                await insert()
            except account_purge.AccountWriteConflict as e:
                assert "still being cleared" in str(e)
            else:
                raise AssertionError("grant succeeded after DELETE checked ownership")

    tasks = []
    token = auth._request_user.set(auth.AuthedUser(first, first, frozenset({aid})))
    try:
        with patch.object(auth, "_assert_admin_password"), \
                patch("leak_tracker.drop_watches", side_effect=drop_watches), \
                patch.object(server, "_spawn_bg", side_effect=lambda coro, name: tasks.append(coro)):
            assert await accounts_admin_api.admin_accounts_remove(aid) == {"ok": True}
        assert _refs(aid)["user_accounts"] == 1
        await tasks.pop()
        assert _refs(aid) == {}
    finally:
        auth._request_user.reset(token)
        for task in tasks:
            task.close()


async def case_chunk_never_deletes_a_reused_rowid():
    with contextlib.closing(_db()) as db:
        db.execute("CREATE TABLE purge_rowid_test (account_id TEXT)")
        db.execute("INSERT INTO purge_rowid_test VALUES ('old')")
    connect = account_purge.engine.connect
    replaced = False

    @contextlib.asynccontextmanager
    async def replaced_after_read():
        nonlocal replaced
        async with connect() as conn:
            yield conn
        if replaced:
            return
        replaced = True
        with contextlib.closing(_db()) as db:
            db.execute("DELETE FROM purge_rowid_test")
            db.execute("INSERT INTO purge_rowid_test VALUES ('replacement')")

    with patch.object(account_purge, "engine", SimpleNamespace(connect=replaced_after_read, begin=account_purge.engine.begin)):
        await account_purge._chunked("purge_rowid_test", "account_id = :a", "old", "DELETE FROM purge_rowid_test")
    with contextlib.closing(_db()) as db:
        expected = [("replacement",)] if replaced else []
        assert db.execute("SELECT account_id FROM purge_rowid_test").fetchall() == expected
        db.execute("DROP TABLE purge_rowid_test")


async def case_resume_retries_and_keeps_rows_until_session_removed():
    from of_client import DEFAULT_TIMEOUT_S, OFClient

    aid = "purgeRecover"
    account_registry.save_meta(aid, {"id": aid})
    _insert_account(aid)
    await account_purge.mark(aid)

    attempts = []

    async def purge(purge_id, *, final_sweep_delay):
        assert final_sweep_delay > DEFAULT_TIMEOUT_S
        assert not account_registry.is_account(aid)
        assert account_purge.pending(aid)
        attempts.append(purge_id)
        if len(attempts) == 1:
            raise OSError("database unavailable")
        return {}

    remove = account_registry.delete_account
    calls = []

    def fail_once(account_id):
        calls.append(account_id)
        return remove(account_id) if len(calls) > 1 else False

    with patch.object(OFClient, "SIGNED_WAIT_S", DEFAULT_TIMEOUT_S), \
            patch.object(account_registry, "delete_account", side_effect=fail_once), \
            patch.object(account_registry, "clear_creator_files", new_callable=AsyncMock), \
            patch.object(account_purge, "purge_account", side_effect=purge) as db_purge, \
            patch.object(asyncio, "sleep", new_callable=AsyncMock) as backoff:
        await account_registry.resume_removals([aid])
    assert calls == [aid, aid, aid]
    assert backoff.await_count == 2
    assert attempts == [aid, aid] and db_purge.await_count == 2
    await account_purge.purge_account(aid, final_sweep_delay=0)


async def case_final_sweep_waits_for_inflight_rows():
    from of_client import DEFAULT_TIMEOUT_S

    aid = "purgeLate"
    _insert_account(aid)
    await account_purge.mark(aid)

    async def late_write(delay):
        assert delay > DEFAULT_TIMEOUT_S
        assert account_purge.pending(aid)
        with contextlib.closing(_db()) as db:
            db.execute("""INSERT INTO messages (account_id, fan_id, message_id, direction, created_at, ingested_at,
                       sender_name, body, media_ids, media_count, price_cents, is_tip, is_unsent, is_promise)
                       VALUES (?, 1, 909090, 'out', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '', '', '[]', 0, 0, 0, 0, 0)""", (aid,))
        assert _refs(aid)["messages"] == 1

    with patch.object(asyncio, "sleep", side_effect=late_write) as wait:
        await account_purge.purge_account(aid, final_sweep_delay=DEFAULT_TIMEOUT_S + 1)
    wait.assert_awaited_once()
    assert _refs(aid) == {}


async def case_late_wall_scan_cannot_recreate_purged_creator():
    from threading import Event

    import vault_sends_api

    aid = "543219"
    _insert_account(aid)
    account_registry.save_meta(aid, {"id": aid})
    started, release = Event(), Event()

    def posts(*args, **kwargs):
        started.set()
        assert release.wait(15)
        return {"list": [{"id": 5, "media": [{"id": 4242}]}]}

    client = SimpleNamespace(user_id=aid, user_posts=posts)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    with patch.object(vault_sends_api, "_load_client", return_value=client):
        scan = asyncio.create_task(vault_sends_api.admin_vault_wall_media(request, aid, 1, 50, False))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            await account_purge.mark(aid)
            account_registry.remove_pending_session(aid)
            await account_purge.purge_account(aid, final_sweep_delay=0)
        finally:
            release.set()
        try:
            await scan
        except account_purge.AccountWriteConflict:
            pass
        else:
            raise AssertionError("wall scan committed after the purge")
    assert _refs(aid) == {}
    with contextlib.closing(_db()) as db:
        try:
            db.execute("INSERT INTO wall_media (account_id, media_id) VALUES (?, 4242)", (aid,))
        except sqlite3.IntegrityError as e:
            assert "FOREIGN KEY" in str(e)
        else:
            raise AssertionError("wall media accepted without a Creator")


async def case_late_fan_upserts_cannot_recreate_purged_creator():
    import fans

    aid = "purgeLateFan"
    account_registry.save_meta(aid, {"id": aid})
    with contextlib.closing(_db()) as db:
        db.execute("INSERT INTO users (id, username, password) VALUES ('fan-owner', 'fan-owner', 'test-credential')")
    client = _harness.make_client()
    login = await asyncio.to_thread(client.post, "/auth/login", json={"username": "fan-owner", "password": "test-credential"})
    assert login.status_code == 200
    token = auth._request_user.set(auth.AuthedUser("fan-owner", "fan-owner", frozenset({aid})))
    try:
        assert (await fans.get_fan(aid, 1))["fan_id"] == 1
        with contextlib.closing(_db()) as db:
            db.execute("INSERT INTO user_accounts (user_id, account_id) VALUES ('fan-owner', ?)", (aid,))
        await account_purge.mark(aid)
        updated = await asyncio.to_thread(client.patch, f"/admin/fans/{aid}/1", json={"language": "de"})
        assert updated.status_code == 200 and updated.json()["language"] == "de", updated.text
        response = await asyncio.to_thread(client.get, f"/admin/fans/{aid}/2")
        assert response.status_code == 409, response.text
        assert _refs(aid)["fans"] == 1
        account_registry.remove_pending_session(aid)
        await account_purge.purge_account(aid, final_sweep_delay=0)
        for write in (lambda: fans.get_fan(aid, 2),
                      lambda: fans.update_fan(aid, 3, fans.FanUpdateBody(language="es"))):
            try:
                await write()
            except (HTTPException, account_purge.AccountWriteConflict):
                pass
        assert _refs(aid) == {}, "fan upsert recreated the purged Creator"
        account_registry.save_meta(aid, {"id": aid})
        assert (await fans.update_fan(aid, 4, fans.FanUpdateBody(language="es")))["language"] == "es"
    finally:
        auth._request_user.reset(token)


async def case_late_events_drop_only_unwritable_creators():
    from db import of_writer
    from db.repo import insert_events, log

    removed, live = "purgeLateEvents", "liveLateEvents"
    for aid in (removed, live):
        account_registry.save_meta(aid, {"id": aid})
    def row(aid, event_id):
        return {"account_id": aid, "source": "of_ws", "event_type": "test",
                "provider_event_id": event_id, "payload": {}}

    of_writer.start()
    try:
        await insert_events([row(removed, "before-removal")])
        assert _refs(removed)["event_inbox"] == 1
        await account_purge.mark(removed)
        await insert_events([row(removed, "while-pending")])
        await account_purge.clear_mark(removed)
        assert _refs(removed)["event_inbox"] == 2, "rolled-back removal lost a live inbox event"
        await account_purge.mark(removed)
        account_registry.remove_pending_session(removed)
        await account_purge.purge_account(removed, final_sweep_delay=0)
        with patch.object(log, "warning") as warn:
            await insert_events([row(removed, "after-purge"), row(live, "live"), row(None, "unscoped")])
            await insert_events([row(removed, "still-removed")])
            warn.assert_called_once()
        assert _refs(removed) == {}, "event recreated the purged Creator"
        assert _refs(live)["event_inbox"] == 1
        with contextlib.closing(_db()) as db:
            assert db.execute("SELECT account_id FROM event_inbox WHERE provider_event_id = 'unscoped'").fetchone() == (None,)
        account_registry.save_meta(removed, {"id": removed})
        await insert_events([row(removed, "re-added")])
        assert _refs(removed)["event_inbox"] == 1
    finally:
        await of_writer.stop()


if __name__ == "__main__":
    from of_client import OFClient

    with patch.object(OFClient, "SIGNED_WAIT_S", -1):
        _harness.run()
