import _harness

_harness.bootstrap()

import os
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.schema import CreateTable
from sqlalchemy.pool import StaticPool

import auth
import chatters
import funnels_api
from db.engine import stamp_funnel_owners, get_session
from db.models import Account, Base, FunnelAccountMedia, FunnelState, MassMessageFunnel, MassRun, User, UserAccount
from db.schema_catchup import catch_up_schema
from automations import send_mass_message as smm
from funnels_api import (
    FunnelCreate, FunnelMediaBody, FunnelUpdate,
    create_funnel, delete_funnel, delete_funnel_media,
    get_funnel, get_funnel_media, list_funnels, put_funnel_media, update_funnel,
)

_STEP = {"step": 1, "check_intervals_min": [2], "messages": ["hey there"]}


async def _seed_owner(uid: str, aid: str) -> auth.AuthedUser:
    async with get_session() as s:
        s.add(User(id=uid, username=f"owner_{uid}", password="x", is_admin=False))
        s.add(Account(id=aid))
        s.add(UserAccount(user_id=uid, account_id=aid))
    return auth.AuthedUser(uid, f"owner_{uid}", frozenset({aid}), is_admin=False)


async def case_funnels_are_scoped_per_agency_owner():
    u_a = await _seed_owner("ag_a", "acc_fa")
    u_b = await _seed_owner("ag_b", "acc_fb")

    tok = auth._request_user.set(u_a)
    try:
        created = await create_funnel(FunnelCreate(
            name="shared_name_funnel",
            opening_message="hi from A",
            steps=[_STEP],
        ))
        fid = created["id"]
        listed_a = await list_funnels()
        assert any(f["id"] == fid for f in listed_a["funnels"])
        assert (await get_funnel(fid))["id"] == fid
    finally:
        auth._request_user.reset(tok)

    tok = auth._request_user.set(u_b)
    try:
        listed_b = await list_funnels()
        assert all(f["id"] != fid for f in listed_b["funnels"]), listed_b

        created_b = await create_funnel(FunnelCreate(
            name="shared_name_funnel",
            opening_message="hi from B",
            steps=[_STEP],
        ))
        assert created_b["id"] != fid

        for fn in (
            lambda: get_funnel(fid),
            lambda: update_funnel(fid, FunnelUpdate(opening_message="hijack")),
            lambda: delete_funnel(fid),
            lambda: get_funnel_media(fid, "acc_fb"),
            lambda: put_funnel_media(fid, "acc_fb", FunnelMediaBody(opening_media_ids=[1])),
            lambda: delete_funnel_media(fid, "acc_fb"),
        ):
            try:
                await fn()
                raise AssertionError("cross-agency funnel access must raise 404")
            except HTTPException as exc:
                assert exc.status_code == 404, exc
    finally:
        auth._request_user.reset(tok)

    async with get_session() as s:
        assert await smm._resolve_funnel(s, {"funnel_id": fid}, "acc_fb") is None
        resolved_a = await smm._resolve_funnel(s, {"funnel_id": fid}, "acc_fa")
        assert resolved_a is not None and resolved_a.id == fid

    async with get_session() as s:
        shared = MassMessageFunnel(user_id=None, name="global_template", opening_message="hi", steps_json="[]")
        s.add(shared)
        await s.flush()
        shared_id = shared.id

    tok = auth._request_user.set(u_b)
    try:
        assert (await get_funnel(shared_id))["id"] == shared_id
        saved = await put_funnel_media(shared_id, "acc_fb", FunnelMediaBody(opening_media_ids=[1]))
        assert saved["opening_media_ids"] == [1], saved
        assert (await delete_funnel_media(shared_id, "acc_fb"))["cleared"]
        for fn in (
            lambda: update_funnel(shared_id, FunnelUpdate(opening_message="vandal")),
            lambda: delete_funnel(shared_id),
        ):
            try:
                await fn()
                raise AssertionError("non-admin write on ownerless funnel must raise 403")
            except HTTPException as exc:
                assert exc.status_code == 403, exc
    finally:
        auth._request_user.reset(tok)



def _chatter(cid: str, owners: set[str], accounts: set[str]) -> chatters.ChatterIdentity:
    return chatters.ChatterIdentity(cid, cid, None, None, frozenset(owners), frozenset(accounts))


async def _noop():
    return None


async def _raises(status: int, call) -> None:
    try:
        await call()
    except HTTPException as exc:
        assert exc.status_code == status, exc
    else:
        raise AssertionError(f"expected {status}")


async def case_chatter_media_on_shared_funnel_and_account_rule():
    await _seed_owner("ag_c", "acc_fc")
    await _seed_owner("ag_d", "acc_fd")
    async with get_session() as s:
        shared = MassMessageFunnel(user_id=None, name="shared_for_chatter", opening_message="hi", steps_json="[]")
        c_own = MassMessageFunnel(user_id="ag_c", name="c_only", opening_message="hi", steps_json="[]")
        s.add_all([shared, c_own])
        await s.flush()
        shared_id, c_id = shared.id, c_own.id

    tok = chatters._request_chatter.set(_chatter("ch_cd", {"ag_c", "ag_d"}, {"acc_fc", "acc_fd"}))
    try:
        with patch.object(funnels_api, "require_opt_in_page", lambda *_a, **_k: _noop()):
            saved = await put_funnel_media(shared_id, "acc_fd", FunnelMediaBody(opening_media_ids=[7]))
            assert saved["opening_media_ids"] == [7], saved
            await _raises(404, lambda: put_funnel_media(c_id, "acc_fd", FunnelMediaBody(opening_media_ids=[7])))
        await _raises(404, lambda: get_funnel_media(c_id, "acc_fd"))
        assert (await get_funnel_media(c_id, "acc_fc"))["funnel_id"] == c_id
        on_d = {f["id"] for f in (await list_funnels(account_id="acc_fd"))["funnels"]}
        on_c = {f["id"] for f in (await list_funnels(account_id="acc_fc"))["funnels"]}
        assert shared_id in on_d and c_id not in on_d, on_d
        assert {shared_id, c_id} <= on_c, on_c
    finally:
        chatters._request_chatter.reset(tok)


async def case_admin_create_without_owner_is_shared():
    admin = auth.AuthedUser("adm_f", "adm_f", frozenset(), is_admin=True)
    tok = auth._request_user.set(admin)
    try:
        shared = await create_funnel(FunnelCreate(name="admin_shared", opening_message="hi", steps=[_STEP]))
        owned = await create_funnel(FunnelCreate(
            name="admin_for_c", opening_message="hi", steps=[_STEP], owner_user_id="ag_c"))
    finally:
        auth._request_user.reset(tok)
    async with get_session() as s:
        assert (await s.get(MassMessageFunnel, shared["id"])).user_id is None
        assert (await s.get(MassMessageFunnel, owned["id"])).user_id == "ag_c"


async def case_name_lookup_prefers_owned_then_shared():
    await _seed_owner("ag_n", "acc_fn")
    await _seed_owner("ag_m", "acc_fm")
    async with get_session() as s:
        s.add(Account(id="acc_orphan"))
        shared = MassMessageFunnel(user_id=None, name="dup_name", opening_message="shared", steps_json="[]")
        mine = MassMessageFunnel(user_id="ag_n", name="dup_name", opening_message="mine", steps_json="[]")
        other = MassMessageFunnel(user_id="ag_m", name="m_only", opening_message="m", steps_json="[]")
        s.add_all([shared, mine, other])
        await s.flush()
        ids = shared.id, mine.id
    async with get_session() as s:
        assert (await smm._resolve_funnel(s, {"funnel_name": "dup_name"}, "acc_fn")).id == ids[1]
        assert (await smm._resolve_funnel(s, {"funnel_name": "dup_name"}, "acc_fm")).id == ids[0]
        assert (await smm._resolve_funnel(s, {"funnel_name": "dup_name"}, "acc_orphan")).id == ids[0]
        assert await smm._resolve_funnel(s, {"funnel_name": "m_only"}, "acc_fn") is None
        assert await smm._resolve_funnel(s, {"funnel_name": "m_only"}, "acc_orphan") is None


async def case_deleting_an_agency_that_ran_a_funnel_detaches_its_runs():
    await _seed_owner("ag_gone", "acc_fgone")
    async with get_session() as s:
        fn = MassMessageFunnel(user_id="ag_gone", name="gone_funnel", opening_message="hi", steps_json="[]")
        s.add(fn)
        await s.flush()
        run = MassRun(account_id="acc_fgone", funnel_id=fn.id)
        s.add(run)
        await s.flush()
        fid, rid = fn.id, run.id
    tok = auth._request_user.set(auth.AuthedUser("master-f", "master", frozenset(), is_admin=True))
    try:
        await auth.admin_delete_user(
            "ag_gone", auth.DeleteUserBody(confirm="delete", admin_password="test-admin-password"))
    finally:
        auth._request_user.reset(tok)
    async with get_session() as s:
        assert await s.get(MassMessageFunnel, fid) is None
        assert (await s.get(MassRun, rid)).funnel_id is None


async def case_mass_send_refuses_another_agencys_funnel():
    import mass_queue_api
    import server
    await _seed_owner("ag_q", "acc_fq")
    await _seed_owner("ag_r", "acc_fr")
    async with get_session() as s:
        fn = MassMessageFunnel(user_id="ag_q", name="q_only", opening_message="hi", steps_json="[]")
        s.add(fn)
        await s.flush()
        fid = fn.id
    posts = []

    class _Fake:
        def send_mass_message(self, text, **kw):
            posts.append(text)
            return {"id": 1}

    async def _open(*_a, **_k):
        return "acc_fr", None, None

    orig = (server._resolve_account_id, server._get_client, mass_queue_api._open_mass_run)
    server._resolve_account_id = lambda _req: "acc_fr"
    server._get_client = lambda: _Fake()
    mass_queue_api._open_mass_run = _open
    try:
        await _raises(404, lambda: mass_queue_api.of_send_or_schedule_mass(
            None, mass_queue_api._MassScheduleBody(text="x", user_ids=[1, 2], funnel_id=fid)))
    finally:
        server._resolve_account_id, server._get_client, mass_queue_api._open_mass_run = orig
    assert posts == []


def _fresh_db() -> tuple[Path, object]:
    path = Path(tempfile.mkdtemp()) / "funnels.db"
    eng = create_engine(f"sqlite:///{path}", poolclass=StaticPool)
    Base.metadata.create_all(eng, tables=[t for t in Base.metadata.sorted_tables if t.name != "perf_events"])
    return path, eng


def _exec(eng, *stmts) -> None:
    with eng.begin() as conn:
        for st in stmts:
            conn.exec_driver_sql(st)


def _owners(eng) -> dict[str, str | None]:
    with eng.connect() as conn:
        return dict(conn.exec_driver_sql("SELECT name, user_id FROM mass_message_funnels").all())


_FUNNEL_ROW = ("INSERT INTO mass_message_funnels (id, name, opening_message, media_indices, steps_json, "
               "created_at, updated_at) VALUES ({id}, '{name}', 'hi', '[]', '[]', '2026-01-01', '2026-01-01')")


def case_owner_backfill_runs_once_and_ignores_admins():
    _, eng = _fresh_db()
    _exec(eng,
          "INSERT INTO users (id, username, password, is_admin) VALUES ('own_a', 'a', 'x', 0), "
          "('own_b', 'b', 'x', 0), ('adm', 'adm', 'x', 1)",
          "INSERT INTO accounts (id, is_active_default) VALUES ('ca', 1), ('cb', 1)",
          "INSERT INTO user_accounts (user_id, account_id) VALUES ('own_a', 'ca'), ('adm', 'ca'), ('own_b', 'cb')",
          _FUNNEL_ROW.format(id=1, name="ran_by_a"), _FUNNEL_ROW.format(id=2, name="never_run"),
          "INSERT INTO mass_runs (account_id, funnel_id, audience_filter, recipient_count, status, started_at) "
          "VALUES ('ca', 1, '{}', 0, 'ok', '2026-01-01')")
    stamp_funnel_owners(eng)
    assert _owners(eng) == {"ran_by_a": "own_a", "never_run": None}, _owners(eng)
    _exec(eng, "INSERT INTO mass_runs (account_id, funnel_id, audience_filter, recipient_count, status, started_at) "
               "VALUES ('cb', 2, '{}', 0, 'ok', '2026-01-02')")
    stamp_funnel_owners(eng)
    assert _owners(eng)["never_run"] is None, _owners(eng)


def _single_agency_db():
    _, eng = _fresh_db()
    _exec(eng,
          "INSERT INTO users (id, username, password, is_admin) VALUES ('solo', 's', 'x', 0), ('adm', 'adm', 'x', 1)",
          "INSERT INTO mass_message_funnels (id, user_id, name, opening_message, media_indices, steps_json, "
          "created_at, updated_at) VALUES (9, 'solo', 'strokes', 'hi', '[]', '[]', '2026-01-01', '2026-01-01')",
          _FUNNEL_ROW.format(id=1, name="strokes"), _FUNNEL_ROW.format(id=2, name="seeded"))
    return eng


def case_single_agency_box_claims_shared_funnels_but_a_data_cell_does_not():
    eng = _single_agency_db()
    stamp_funnel_owners(eng)
    assert _owner_rows(eng) == {1: None, 2: "solo", 9: "solo"}, _owner_rows(eng)

    eng = _single_agency_db()
    with patch.dict(os.environ, {"OI_CELL_MAP": "/nonexistent", "OI_CELL_ROLE": "data"}):
        stamp_funnel_owners(eng)
    assert _owner_rows(eng) == {1: None, 2: None, 9: "solo"}, _owner_rows(eng)

    _, eng = _fresh_db()
    _exec(eng, "INSERT INTO users (id, username, password, is_admin) VALUES ('x1', 'x1', 'x', 0), ('x2', 'x2', 'x', 0)",
          _FUNNEL_ROW.format(id=1, name="seeded"))
    stamp_funnel_owners(eng)
    assert _owner_rows(eng) == {1: None}, _owner_rows(eng)


async def case_sole_agency_claims_funnels_seeded_after_first_boot():
    from contextlib import asynccontextmanager
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import seeds.funnels as seed_mod

    path, eng = _fresh_db()
    stamp_funnel_owners(eng)
    aeng = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    @asynccontextmanager
    async def _session():
        async with factory() as s:
            yield s
            await s.commit()

    with patch.object(seed_mod, "get_session", _session):
        assert await seed_mod.seed_defaults_once() == ["strokes"]
    await aeng.dispose()
    assert _owners(eng) == {"strokes": None}, _owners(eng)
    _exec(eng, "INSERT INTO users (id, username, password, is_admin) VALUES ('solo', 's', 'x', 0)")
    stamp_funnel_owners(eng)
    assert _owners(eng) == {"strokes": "solo"}, _owners(eng)


def _owner_rows(eng) -> dict[int, str | None]:
    with eng.connect() as conn:
        return dict(conn.exec_driver_sql("SELECT id, user_id FROM mass_message_funnels").all())


_OLD_FUNNELS = (
    "CREATE TABLE mass_message_funnels (id INTEGER NOT NULL PRIMARY KEY, user_id VARCHAR, "
    "name VARCHAR NOT NULL{inline}, description TEXT, opening_message TEXT NOT NULL, vault_folder VARCHAR, "
    "media_indices TEXT NOT NULL, opening_vault_folder VARCHAR, opening_media_indices TEXT, "
    "steps_json TEXT NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
)

_OLD_CHILDREN = (
    "INSERT INTO mass_message_funnels (id, name, opening_message, media_indices, steps_json, created_at, updated_at) "
    "VALUES (1, 'strokes', 'hi', '[]', '[]', '2026-01-01', '2026-01-01');"
    "INSERT INTO accounts (id, is_active_default) VALUES ('acc', 1);"
    "INSERT INTO funnel_account_media (funnel_id, account_id, opening_media_ids, steps_media_json) "
    "VALUES (1, 'acc', '[1]', '{}');"
    "INSERT INTO mass_runs (id, account_id, funnel_id, audience_filter, recipient_count, status, started_at) "
    "VALUES (5, 'acc', 1, '{}', 1, 'running', '2026-01-01');"
    "INSERT INTO funnel_state (mass_run_id, fan_id, current_step, check_count, status) "
    "VALUES (5, 77, 1, 0, 'pending');"
)


def case_catchup_rebuilds_global_name_unique_with_fks_back_on():
    for inline, extra in ((" UNIQUE", None),
                          ("", "CREATE UNIQUE INDEX ix_mass_message_funnels_name ON mass_message_funnels (name)")):
        path = Path(tempfile.mkdtemp()) / "old.db"
        raw = sqlite3.connect(path)
        raw.execute(_OLD_FUNNELS.format(inline=inline))
        if extra:
            raw.execute(extra)
        for table in (Account, FunnelAccountMedia, MassRun, FunnelState):
            raw.execute(str(CreateTable(table.__table__).compile(dialect=sqlite_dialect.dialect())))
        raw.executescript(_OLD_CHILDREN)
        raw.commit()
        raw.close()
        eng = create_engine(f"sqlite:///{path}", poolclass=StaticPool)
        with eng.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        catch_up_schema(eng, perf=False)
        with eng.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1, (inline, extra)
            for table in ("mass_message_funnels", "funnel_account_media", "funnel_state", "mass_runs"):
                assert conn.exec_driver_sql(f"SELECT COUNT(*) FROM {table}").scalar() == 1, (table, inline, extra)
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == [], (inline, extra)
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            for owner in ("u1", "u2"):
                conn.exec_driver_sql(
                    "INSERT INTO mass_message_funnels (user_id, name, opening_message, media_indices, steps_json, "
                    f"created_at, updated_at) VALUES ('{owner}', 'strokes', 'hi', '[]', '[]', '2026-01-01', '2026-01-01')")
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")


_harness.run()
