from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

os.environ["LOGIN_DEVICES"] = "1"

import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import actor_token  # noqa: E402
import agency_copy  # noqa: E402
import auth  # noqa: E402
import chatters  # noqa: E402
import employees  # noqa: E402
import login_throttle  # noqa: E402
import token_auth  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, UserAccount  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER, CHATTER, AID, A2 = IDS["agency_a_owner"], IDS["chatter_a"], IDS["creator_a"], "1000011"
AUTH_TABLES = ("users", "chatters", "chatter_users", "user_accounts", "chatter_account_access", "login_sessions",
               "employees", "owner_tokens", "agency_copy_version", "agency_copy_missing_owners")
FUTURE = "2999-01-01 00:00:00.000000"

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _count(_conn, _cursor, statement, params, *_a):
    _sql.append((statement, params))


def _auth_reads(fn):
    _sql.clear()
    out = fn()
    return out, [q for q, _p in _sql if q.lstrip().upper().startswith("SELECT")
                 and any(f"FROM {t}" in q or f"JOIN {t}" in q for t in AUTH_TABLES)]


def _elsewhere(*statements: tuple) -> None:
    code = ("import json,sqlite3,sys\n"
            "c=sqlite3.connect(sys.argv[1],timeout=10)\n"
            "[c.execute(q,p) for q,*p in json.loads(sys.argv[2])]\n"
            "c.commit()\n"
            "c.close()\n")
    subprocess.run([sys.executable, "-c", code, str(_harness.DB_PATH), json.dumps(statements)], check=True, timeout=30)


def _unrelated() -> None:
    _elsewhere(("UPDATE accounts SET color = color || '0' WHERE id = ?", IDS["creator_b"]))


async def _seed():
    async with get_session() as s:
        s.add(Account(id=A2, nickname="creator_a2", color="#aaaaaa"))
    async with get_session() as s:
        s.add(UserAccount(user_id=OWNER, account_id=A2))
    assert await employees.get_or_create_mirror_employee(CHATTER, OWNER, display_name="a", color=None)


asyncio.run(_seed())


def _login(kind: str, name: str):
    from fastapi.testclient import TestClient
    login_throttle.reset()
    client = TestClient(_harness.make_client().app, client=("203.0.113.9", 50000))
    r = client.post({"owner": "/auth/login", "chatter": "/chatter/login"}[kind],
                    json={"username": name, "password": fx.PASSWORD})
    assert r.status_code == 200, r.text
    return client


def _me(client) -> dict | None:
    r = client.get("/chatter/me")
    assert r.status_code == 200, r.text
    return r.json()


def _creators(client) -> set[str]:
    return {a["account_id"] for a in client.get("/chatter/me/accounts").json()}


def _folder_status(client, aid: str) -> int:
    return client.get(f"/chatter/me/folder-access?account_id={aid}").status_code


@contextlib.contextmanager
def _put_back(*statements: tuple):
    try:
        yield
    finally:
        _elsewhere(*statements)


def _load(cid: str):
    return asyncio.run(chatters.load_identity(cid))


def case_chatter_identity_is_one_statement_with_the_same_answer():
    entry, sent = _auth_reads(lambda: _load(CHATTER))
    assert len(sent) == 1, f"cold identity ran {len(sent)} statements"
    me = entry.identity
    assert (me.id, me.owner_user_ids, set(me.account_ids)) == (CHATTER, frozenset({OWNER}), {AID, A2})
    with sqlite3.connect(_harness.DB_PATH) as db:
        mirrors = dict(db.execute("SELECT user_id, id FROM employees WHERE chatter_id = ?", (CHATTER,)).fetchall())
    assert mirrors and me.mirror_ids == mirrors
    assert _load("nobody") is None


def case_identity_plan_uses_indexes():
    _sql.clear()
    _load(CHATTER)
    statement, params = _sql[-1]
    with sqlite3.connect(_harness.DB_PATH) as db:
        plan = [r[3] for r in db.execute(f"EXPLAIN QUERY PLAN {statement}", params)]
    assert plan and not [p for p in plan if p.startswith("SCAN")], plan


def case_chatter_and_owner_request_counts():
    for client, path in ((_login("chatter", "chatter_a"), f"/chatter/me/folder-access?account_id={AID}"),
                         (_login("owner", "agency_a_owner"), "/auth/me")):
        client.get(path)
        _unrelated()
        for want, label in ((1, "cold, after another process's commit"), (0, "warm"), (0, "warm again")):
            r, sent = _auth_reads(lambda: client.get(path))
            assert r.status_code == 200, r.text
            assert len(sent) == want, f"{path} {label}: {len(sent)} auth reads, want {want}: {sent}"


def case_mirror_employee_comes_with_the_identity():
    import agency_context
    import permission_cache
    me = _load(CHATTER).identity
    reset = chatters._request_chatter.set(me)
    try:
        permission_cache.invalidate()

        async def ids():
            async with get_session() as s:
                return (await employees.mirror_id(s, CHATTER, OWNER),
                        (await agency_context.agency_context(account_id=AID)).employee_id)
        got, sent = _auth_reads(lambda: asyncio.run(ids()))
    finally:
        chatters._request_chatter.reset(reset)
    assert got == (me.mirror_ids[OWNER],) * 2
    assert not [q for q in sent if "FROM employees" in q], sent


def _ask_as(me, mirrors: dict, fn):
    me.mirror_ids = mirrors
    reset = chatters._request_chatter.set(me)
    try:
        return asyncio.run(fn())
    finally:
        chatters._request_chatter.reset(reset)


def case_own_mirror_id_beats_the_cache_and_is_never_stored_there():
    import permission_cache
    me = _load(CHATTER).identity
    real, stale, key = me.mirror_ids[OWNER], 424242, ("mirror_emp", CHATTER, OWNER)

    async def existing():
        async with get_session() as s:
            return await employees.existing_employee_id(s, CHATTER, [OWNER], None)

    async def created():
        return await employees.get_or_create_mirror_employee(CHATTER, OWNER, display_name="a", color=None)

    def ask(mirror: int, fn):
        return _ask_as(me, {OWNER: mirror}, fn)
    for fn in (existing, created):
        permission_cache.invalidate()
        permission_cache.store(key, stale, permission_cache.generation())
        assert ask(real, fn) == real, f"{fn.__name__}: a cached id beat the one this request read"
        permission_cache.invalidate()
        assert ask(stale, fn) == stale
        assert permission_cache.get(key) is None, f"{fn.__name__}: an id read before the generation was stored"
        assert asyncio.run(fn()) == real == permission_cache.get(key)


def case_agency_context_never_serves_an_older_identitys_mirror():
    import agency_context
    import permission_cache
    me = _load(CHATTER).identity
    real, stale, key = me.mirror_ids[OWNER], 424242, ("mirror_emp", CHATTER, OWNER)

    async def single():
        return (await agency_context.agency_context(account_id=AID)).employee_id

    async def in_session():
        async with get_session() as s:
            return (await agency_context.agency_context(account_id=AID, db_session=s)).employee_id

    async def every():
        async with get_session() as s:
            return (await agency_context.agency_contexts(db_session=s))[0].employee_id

    async def resolved():
        return await employees.resolve_chatter_employee_id(CHATTER, {OWNER}, AID, display_name="a", color=None)

    wrong = []
    for fn in (single, in_session, every, resolved):
        permission_cache.invalidate()
        permission_cache.store(key, stale, permission_cache.generation())
        if _ask_as(me, {OWNER: real}, fn) != real:
            wrong.append(f"{fn.__name__}: a cached id beat the one this request read")
        permission_cache.invalidate()
        assert _ask_as(me, {OWNER: stale}, fn) == stale
        if permission_cache.get(key) is not None:
            wrong.append(f"{fn.__name__}: an id read before the generation was stored")
        if _ask_as(me, {OWNER: real}, fn) != real:
            wrong.append(f"{fn.__name__}: an older identity's Employee was served to a newer one")
        permission_cache.invalidate()
        assert _ask_as(me, {}, fn) == real
        assert permission_cache.get(key) == real, f"{fn.__name__}: an id read from the DB was not stored"
    assert not wrong, wrong


def case_chatter_revocation_from_another_process_is_instant():
    for col, bad, good in (("sessions_valid_after", FUTURE, None), ("is_active", 0, 1)):
        c = _login("chatter", "chatter_a")
        assert _me(c)["chatter_id"] == CHATTER and _me(c)
        with _put_back((f"UPDATE chatters SET {col} = ? WHERE id = ?", good, CHATTER)):
            _elsewhere((f"UPDATE chatters SET {col} = ? WHERE id = ?", bad, CHATTER))
            assert _folder_status(c, AID) == 401, f"{col}: refused chatter was served"
    c = _login("chatter", "chatter_a")
    assert _me(c) and _me(c)
    _elsewhere(("UPDATE login_sessions SET revoked_at = ? WHERE kind = 'chatter' AND principal_id = ?",
                "2026-01-01 00:00:00.000000", CHATTER))
    assert _folder_status(c, AID) == 401, "a revoked device was served"


def case_creator_and_agency_removal_from_another_process_is_instant():
    c = _login("chatter", "chatter_a")
    assert _creators(c) == {AID, A2} and _folder_status(c, A2) == 200
    now = "2026-01-01 00:00:00.000000"
    with _put_back(("DELETE FROM chatter_account_access WHERE chatter_id = ?", CHATTER)):
        _elsewhere(("INSERT INTO chatter_account_access (chatter_id, user_id, account_id, created_at)"
                    " VALUES (?, ?, ?, ?)", CHATTER, OWNER, AID, now))
        assert _folder_status(c, A2) == 403, "an un-assigned Creator was served"
        assert _creators(c) == {AID}
    assert _folder_status(c, A2) == 200
    with sqlite3.connect(_harness.DB_PATH) as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(user_accounts)")]
        row = db.execute("SELECT * FROM user_accounts WHERE user_id = ? AND account_id = ?", (OWNER, A2)).fetchone()
    with _put_back((f"INSERT INTO user_accounts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", *row)):
        _elsewhere(("DELETE FROM user_accounts WHERE user_id = ? AND account_id = ?", OWNER, A2))
        assert _folder_status(c, A2) == 403, "a Creator its Agency lost was served"
    assert _folder_status(c, A2) == 200
    with sqlite3.connect(_harness.DB_PATH) as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(chatter_users)")]
        row = db.execute("SELECT * FROM chatter_users WHERE chatter_id = ?", (CHATTER,)).fetchone()
    with _put_back((f"INSERT INTO chatter_users ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", *row)):
        _elsewhere(("DELETE FROM chatter_users WHERE chatter_id = ?", CHATTER))
        assert _folder_status(c, AID) == 403, "a chatter off the Agency was served"


def case_folder_revoke_is_instant_here_and_from_another_process():
    c, owner = _login("chatter", "chatter_a"), _login("owner", "agency_a_owner")
    path, api = f"/chatter/me/folder-access?account_id={AID}", f"/admin/chatters/{CHATTER}/folder-access"

    def grant(ids):
        r = owner.put(api, json={"account_id": AID, "folders": [{"folder_id": i, "folder_name": f"f{i}"} for i in ids]})
        assert r.status_code == 200, r.text
    grant([12, 13])
    c.get(path)
    before = c.get(path).json()
    grant([13])
    after = c.get(path).json()
    assert "f12" in json.dumps(before) and "f12" not in json.dumps(after), (before, after)
    _elsewhere(("UPDATE chatter_folder_access SET folder_name = 'moved', folder_id = 14 WHERE chatter_id = ?", CHATTER))
    assert "f13" not in json.dumps(c.get(path).json())
    _elsewhere(("DELETE FROM chatter_folder_access WHERE chatter_id = ?", CHATTER))


def case_logout_and_api_restriction_are_instant():
    here, there = _login("chatter", "chatter_a"), _login("chatter", "chatter_a")
    assert _me(there) and _me(there)
    owner = _login("owner", "agency_a_owner")
    for ids, want in (([AID], 403), ([], 200)):
        r = owner.put(f"/admin/chatters/{CHATTER}/account-access", json={"account_ids": ids})
        assert r.status_code == 200, r.text
        assert _folder_status(there, A2) == want
    assert here.post("/auth/sessions/revoke-others").status_code == 200
    assert _folder_status(there, AID) == 401, "a logged-out device was served"
    assert _folder_status(here, AID) == 200
    for kind, name, path in (("chatter", "chatter_a", "/chatter"), ("owner", "agency_a_owner", "/auth")):
        c = _login(kind, name)
        assert c.get(f"{path}/me").json() and c.get(f"{path}/me").json()
        jar = dict(c.cookies)
        assert c.post(f"{path}/logout").status_code < 300
        c.cookies.update(jar)
        assert c.get(f"{path}/me").json() is None, f"{kind}: a replayed cookie was served after logout"


def case_owner_revocation_from_another_process_is_instant():
    owner = _login("owner", "agency_a_owner")
    assert owner.get("/auth/me").json()["user_id"] == OWNER
    _elsewhere(("UPDATE login_sessions SET revoked_at = ? WHERE kind = 'user' AND principal_id = ?", FUTURE, OWNER))
    assert owner.get("/auth/me").json() is None, "a revoked owner device was served"


@contextlib.contextmanager
def _cell(role: str):
    env = {k: os.environ.get(k) for k in ("OI_CELL_ROLE", "OI_CELL_ACTOR_KEY_FILE")}
    held = agency_copy._held
    with tempfile.TemporaryDirectory() as t:
        actor_token.new_key(Path(t))
        os.environ.update(OI_CELL_ROLE="control", OI_CELL_ACTOR_KEY_FILE=str(Path(t) / "actor_ed25519.pem"))
        actor_token.configure("acme")
        actor_token.ROLE, actor_token.DATA = role, role == "data"
        agency_copy._held = (held[0], 5, *held[2:])
        try:
            yield
        finally:
            for k, v in env.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
            agency_copy._held = held
            actor_token.configure("")


def _pass(kind: str, pid: str, **kw):
    req = SimpleNamespace(cookies={actor_token.COOKIE: actor_token.mint(kind, pid, ggen=5, **kw)}, method="GET",
                          url=SimpleNamespace(path="/admin/accounts"), state=SimpleNamespace())

    async def ask():
        auth._request_user.set(None)
        req.state = SimpleNamespace(oi_actor=None)
        refused = await actor_token.resolve(req)
        if refused is not None:
            return json.loads(refused.body)["detail"]["error"], None
        if kind == "chatter" and req.state.oi_actor is not None:
            return None, await actor_token.chatter_identity(req.state.oi_actor)
        return None, auth.get_request_user()
    return lambda: asyncio.run(ask())


def _counts(ask, cold: int, label: str):
    ask()
    _unrelated()
    for want in (cold, 0, 0):
        (why, who), sent = _auth_reads(ask)
        assert why is None and who is not None, (label, why)
        assert len(sent) == want, f"{label}: {len(sent)} auth reads, want {want}: {sent}"
    return who


def case_data_cell_pass_counts_and_instant_refusal():
    _elsewhere(("CREATE TABLE IF NOT EXISTS agency_copy_missing_owners (user_id TEXT PRIMARY KEY, since TEXT NOT NULL)",))
    with _cell("data"):
        own, imp, chat = _pass("user", OWNER), _pass("user", IDS["agency_master"], eff_id=OWNER), _pass("chatter", CHATTER)
        who = _counts(own, 1, "owner pass")
        assert (who.id, set(who.account_ids)) == (OWNER, {AID, A2})
        assert _counts(imp, 2, "impersonation pass").id == OWNER
        assert set(_counts(chat, 1, "chatter pass").account_ids) == {AID, A2}

        with _put_back(("DELETE FROM agency_copy_missing_owners",)):
            _elsewhere(("INSERT INTO agency_copy_missing_owners VALUES (?, 'x')", OWNER))
            assert own()[0] == imp()[0] == "actor_revoked", "an owner Control no longer lists was served"
        assert own()[0] is None
        for col in ("actors_valid_after", "sessions_valid_after"):
            for table, pid, ask, refused in (("users", OWNER, own, ("actor_revoked", None)),
                                             ("chatters", CHATTER, chat, (None, None))):
                with _put_back((f"UPDATE {table} SET {col} = NULL WHERE id = ?", pid)):
                    _elsewhere((f"UPDATE {table} SET {col} = ? WHERE id = ?", FUTURE, pid))
                    assert ask() == refused, f"{table}.{col}: a revoked pass was served"
                assert ask()[1] is not None


def case_control_grant_gen_is_read_once_per_commit():
    _elsewhere(("CREATE TABLE IF NOT EXISTS agency_copy_version (epoch INTEGER NOT NULL, version INTEGER NOT NULL,"
                " grant_gen INTEGER NOT NULL)",))
    with sqlite3.connect(_harness.DB_PATH) as db:
        if not db.execute("SELECT 1 FROM agency_copy_version").fetchone():
            db.execute("INSERT INTO agency_copy_version (epoch, version, grant_gen) VALUES (1, 1, 5)")
        db.execute("UPDATE agency_copy_version SET grant_gen = 5")
    with _cell("control"):
        ask = _pass("chatter", CHATTER)
        _counts(ask, 2, "chatter pass on Control")
        _elsewhere(("UPDATE agency_copy_version SET grant_gen = 6",))
        assert ask() == (None, None), "a pass older than Control's grant_gen was served"


def case_bearer_token_is_one_statement_and_dies_at_once():
    raw = fx.mint_token(_login("owner", "agency_a_owner"))
    raw = raw if isinstance(raw, str) else raw["token"]

    def ask():
        return asyncio.run(token_auth.resolve(raw))
    first = ask()
    assert (first.user_id, first.account_ids) == (OWNER, frozenset({AID, A2}))
    _unrelated()
    for want in (1, 0):
        got, sent = _auth_reads(ask)
        assert got == first and len(sent) == want, (want, sent)
    _elsewhere(("UPDATE owner_tokens SET revoked_at = ? WHERE id = ?", "2026-01-01 00:00:00.000000", first.token_id))
    assert ask() is None, "a revoked token was served"


_harness.run()
