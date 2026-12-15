import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic.migration import MigrationContext  # noqa: E402
from alembic.operations import Operations  # noqa: E402

import permissions  # noqa: E402
import settings_schema  # noqa: E402
from _agency_fixtures import login_chatter, login_owner, seed_two_agencies, store_blob  # noqa: E402
from db import training_models  # noqa: E402
from db.models import Base  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
MIGRATION = "db.migrations.versions.20261214_0600_training_mode"
TABLES = ("training_configs", "training_sessions", "training_messages", "training_evaluations",
          "training_notes", "training_supervisors", "training_assignments")

IDS = seed_two_agencies()
OWNER_A = login_owner("agency_a_owner")


def _mirror(chatter: str, owner: str) -> int:
    import employees

    async def go():
        return await employees.get_or_create_mirror_employee(IDS[chatter], IDS[owner], display_name=chatter,
                                                             color="#bbbbbb")
    return asyncio.run(go())


TRAINEE_EID = _mirror("chatter_a", "agency_a_owner")


def _roles(enforce: bool, assignments: dict[int, str]) -> dict:
    return {"enforce": enforce, "roles": [], "assignments": {str(k): v for k, v in assignments.items()}}


store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))
TRAINEE = login_chatter("chatter_a")
CLOSED = ("/admin/accounts", "/admin/messages/1000001/5", "/api/of/v2/users/me", "/admin/full-ai/config",
          "/admin/vault?account_id=1000001", "/admin/employees")


def _assert_fenced(client):
    from training.fence import DETAIL
    hits = []
    for path in CLOSED:
        r = client.get(path)
        assert r.status_code == 403, (path, r.status_code, r.text[:200])
        hits.append(DETAIL in r.text)
    assert sum(hits) >= 4, hits
    pages = client.get("/admin/settings/applied").json()
    assert sorted(pages["permissions"]["pages"]) == ["/training"], pages.get("permissions")


def case_trainee_fenced_with_enforcement_off():
    _assert_fenced(TRAINEE)


def case_trainee_fenced_with_enforcement_on():
    store_blob(IDS["agency_a_owner"], "roles", _roles(True, {TRAINEE_EID: "trainee"}))
    try:
        _assert_fenced(login_chatter("chatter_a"))
    finally:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))


def case_mixed_chatter_refused_in_every_agency_whatever_creator_it_names():
    from training.fence import DETAIL
    eid_a = _mirror("chatter_ab", "agency_a_owner")
    a, b = IDS["creator_a"], IDS["creator_b"]
    store_blob(IDS["agency_b_owner"], "roles", _roles(False, {_mirror("chatter_ab", "agency_b_owner"): "chatter"}))
    ab = login_chatter("chatter_ab")
    of_b = (("/admin/full-ai/config", {"x-account-id": b}), (f"/admin/messages/{b}/5", {}),
            (f"/admin/messages/{b}/5", {"x-account-id": b}), ("/admin/paid-messages", {"x-account-id": b}),
            ("/admin/paid-messages", {}), ("/api/of/v2/users/me", {"x-account-id": b}))
    before = [ab.get(p, headers=h).status_code for p, h in of_b]
    assert 403 not in before, before
    store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee", eid_a: "trainee"}))
    try:
        of_a = ((f"/admin/messages/{a}/5", {}), (f"/admin/messages/{a}/5", {"x-account-id": b}),
                ("/api/of/v2/users/me", {}), ("/admin/full-ai/config", {}),
                ("/admin/full-ai/config", {"x-account-id": f"{a},{b}"}), ("/admin/paid-messages", {"x-account-id": a}))
        for path, headers in of_a + of_b:
            r = ab.get(path, headers=headers)
            assert r.status_code == 403 and DETAIL in r.text, (path, headers, r.status_code, r.text[:200])
        for path in ("/admin/full-ai/config", "/admin/paid-messages"):
            r = ab.get(path, params={"account_id": b})
            assert r.status_code == 403 and DETAIL in r.text, (path, r.status_code, r.text[:200])
        for enforce in (False, True):
            store_blob(IDS["agency_a_owner"], "roles", _roles(enforce, {TRAINEE_EID: "trainee", eid_a: "trainee"}))
            r = login_chatter("chatter_ab").get("/admin/paid-messages", headers={"x-account-id": b})
            assert r.status_code == 403 and DETAIL in r.text, (enforce, r.status_code, r.text[:200])
    finally:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))
    assert [ab.get(p, headers=h).status_code for p, h in of_b] == before
    store_blob(IDS["agency_b_owner"], "roles", _roles(False, {}))


def case_trainee_reaches_only_sign_in_chatter_routes():
    me = TRAINEE.get("/chatter/me")
    assert me.status_code == 200
    body = me.json()
    assert body["owners"] and all(o["accounts"] == [] and o.get("username", "") == "" for o in body["owners"]), body
    for path in ("/chatter/me/accounts", f"/chatter/me/folder-access?account_id={IDS['creator_a']}"):
        r = TRAINEE.get(path)
        assert r.status_code == 403, (path, r.status_code, r.text[:200])


def case_trainee_fence_fails_closed_on_context_lookup_error():
    from fastapi import HTTPException
    async def boom(*_a, **_k):
        raise HTTPException(status_code=503, detail="mirror employee unavailable")
    with patch.object(permissions, "_route_inputs", boom):
        r = TRAINEE.get("/admin/messages/1000001/5")
        assert r.status_code == 503, (r.status_code, r.text[:200])


def case_login_preserves_multiple_set_cookie_headers():
    import actor_token, auth, chatters
    from _agency_fixtures import PASSWORD
    old = auth._ACTOR
    auth._ACTOR = actor_token
    try:
        c = _harness.make_client()
        r = c.post("/chatter/login", json={"username": "chatter_a", "password": PASSWORD})
        assert r.status_code == 200
        cookies = r.headers.get_list("set-cookie")
        assert any(f"{chatters.COOKIE_NAME}=" in x for x in cookies) and any(f"{actor_token.COOKIE}=" in x for x in cookies), cookies
        body = r.json()
        assert body["owners"] and all(o["accounts"] == [] and o["username"] == "" for o in body["owners"]), body
        me = c.get("/chatter/me", headers={"Accept-Encoding": "gzip"})
        assert me.status_code == 200
        assert all(o["accounts"] == [] and o["username"] == "" for o in me.json()["owners"])
        o = _harness.make_client()
        ro = o.post("/auth/sign-in", json={"username": "agency_a_owner", "password": PASSWORD})
        assert ro.status_code == 200
        oc = ro.headers.get_list("set-cookie")
        assert any(f"{auth.COOKIE_NAME}=" in x for x in oc) and any(f"{actor_token.COOKIE}=" in x for x in oc), oc
    finally:
        auth._ACTOR = old


def case_trainer_owner_and_regular_chatter_not_fenced():
    from training.fence import DETAIL
    store_blob(IDS["agency_b_owner"], "roles", _roles(False, {_mirror("chatter_b", "agency_b_owner"): "trainer"}))
    try:
        for who in (login_chatter("chatter_b"), OWNER_A, login_owner("agency_b_owner")):
            pages = (who.get("/admin/settings/applied").json().get("permissions") or {}).get("pages")
            assert pages != ["/training"], pages
            r = who.get("/admin/accounts")
            assert DETAIL not in r.text, r.text[:200]
    finally:
        store_blob(IDS["agency_b_owner"], "roles", _roles(False, {}))


def _add_chatter(name: str, owner: str) -> str:
    import uuid
    from datetime import datetime
    from db.engine import get_session
    from db.models import Chatter, ChatterUser
    from _agency_fixtures import PASSWORD
    cid, now = uuid.uuid4().hex, datetime.utcnow()

    async def go():
        async with get_session() as s:
            s.add(Chatter(id=cid, username=name, password=PASSWORD, display_name=name, color="#bbbbbb",
                          created_at=now, last_seen_at=now))
        async with get_session() as s:
            s.add(ChatterUser(chatter_id=cid, user_id=IDS[owner], created_at=now))
    asyncio.run(go())
    IDS[name] = cid
    return cid


def case_trainer_and_regular_chatter_beside_a_trainee_unchanged():
    from training.fence import DETAIL
    _add_chatter("trainer_a", "agency_a_owner")
    _add_chatter("regular_a", "agency_a_owner")
    trainer_eid = _mirror("trainer_a", "agency_a_owner")
    clients = (login_chatter("trainer_a"), login_chatter("regular_a"))
    a, b = IDS["creator_a"], IDS["creator_b"]
    probes = (("/admin/accounts", None), ("/admin/accounts", b), ("/chatter/me/accounts", b),
              ("/admin/full-ai/config", a), ("/admin/full-ai/config", b), ("/api/of/v2/users/me", b))

    def snap():
        out = []
        for c in clients:
            for path, acct in probes:
                r = c.get(path, params={"account_id": acct} if acct else None)
                out.append((path, acct, r.status_code, r.text[:200] if r.status_code >= 400 else None))
        return out
    try:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {trainer_eid: "trainer"}))
        before = snap()
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee", trainer_eid: "trainer"}))
        after = snap()
        assert after == before, [(x, y) for x, y in zip(before, after) if x != y]
        assert not any(DETAIL in (row[3] or "") for row in after), after
        for c in clients:
            assert c.get("/admin/settings/applied").json()["permissions"]["pages"] != ["/training"]
    finally:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))


def case_built_in_trainee_and_trainer_roles():
    roles = settings_schema.BUILT_IN_ROLE_DEFAULTS
    assert roles["trainee"] == {"name": "Trainee", "scope": "self", "pages": ("/training",)}
    assert roles["trainer"] == {"name": "Trainer", "scope": "all", "pages": ("/training",)}
    assert {"trainee", "trainer"} <= settings_schema.BUILT_IN_ROLE_IDS
    assert permissions.TRAINEE_PAGES == frozenset({"/training"})


def case_training_flag_default_on_and_off_per_agency():
    assert "training" in settings_schema.FLAGS and "training" in settings_schema.DEFAULT_ON_FLAGS
    owner_b = login_owner("agency_b_owner")
    for who in (OWNER_A, TRAINEE, owner_b):
        assert who.get("/admin/settings/applied").json()["flags"]["training"] is True
    store_blob(IDS["agency_a_owner"], "flags", {"training": False})
    try:
        for who in (OWNER_A, TRAINEE):
            assert who.get("/admin/settings/applied").json()["flags"]["training"] is False
        assert owner_b.get("/admin/settings/applied").json()["flags"]["training"] is True
    finally:
        store_blob(IDS["agency_a_owner"], "flags", {})


def _count_fence_reads():
    import contextvars
    import sys
    import agency_context
    import employees
    import settings_api
    inside = contextvars.ContextVar("inside_fence", default=False)
    counts = {"sessions": 0, "blobs": 0}
    engine_mod = sys.modules["db.engine"]
    real_refusal, real_session, real_blob = permissions.route_refusal, engine_mod.get_session, settings_api.applied_blob

    async def refusal(*a, **k):
        token = inside.set(True)
        try:
            return await real_refusal(*a, **k)
        finally:
            inside.reset(token)

    def session(*a, **k):
        counts["sessions"] += inside.get()
        return real_session(*a, **k)

    async def blob(*a, **k):
        counts["blobs"] += inside.get()
        return await real_blob(*a, **k)
    return counts, (patch.object(permissions, "route_refusal", refusal),
                    *(patch.object(m, "get_session", session) for m in (engine_mod, permissions, agency_context, employees)),
                    patch.object(settings_api, "applied_blob", blob))


def case_no_trainee_agency_reads_roles_from_cache_and_new_trainee_is_fenced_next_request():
    from contextlib import ExitStack
    from training.fence import DETAIL
    store_blob(IDS["agency_b_owner"], "roles", _roles(False, {}))
    eid_b = _mirror("chatter_b", "agency_b_owner")
    chatter_b = login_chatter("chatter_b")
    path = f"/admin/full-ai/config?account_id={IDS['creator_b']}"
    counts, patches = _count_fence_reads()
    try:
        with ExitStack() as stack:
            for one in patches:
                stack.enter_context(one)
            assert DETAIL not in chatter_b.get(path).text
            counts.update(sessions=0, blobs=0)
            for _ in range(2):
                assert DETAIL not in chatter_b.get(path).text
            assert counts == {"sessions": 0, "blobs": 0}, counts
            store_blob(IDS["agency_b_owner"], "roles", _roles(False, {eid_b: "trainee"}))
            counts.update(sessions=0, blobs=0)
            r = chatter_b.get(path)
            assert r.status_code == 403 and DETAIL in r.text, (r.status_code, r.text[:200])
            assert counts == {"sessions": 2, "blobs": 1}, counts
            counts.update(sessions=0, blobs=0)
            r = chatter_b.get(path)
            assert r.status_code == 403 and DETAIL in r.text, (r.status_code, r.text[:200])
            assert counts == {"sessions": 0, "blobs": 0}, counts
    finally:
        store_blob(IDS["agency_b_owner"], "roles", _roles(False, {}))


def _route_table() -> set[tuple[str, str]]:
    import server
    from fastapi.routing import APIRoute
    keys = set(json.loads((SERVICE / "cell_scope.json").read_text())["routes"])
    out = {tuple(k.split(" ", 1)) for k in keys if k.split(" ", 1)[0] not in ("WS", "MOUNT")}
    out |= {(m, r.path) for r in server.app.routes if isinstance(r, APIRoute) for m in r.methods}
    return out


OWNER_ONLY = "owner-only endpoint — chatter sessions cannot"
NOT_YOURS = "not your account"
ALLOWED_TEMPLATES = {"/chatter/me", "/chatter/logout", "/chatter/login", "/auth/me", "/auth/logout", "/livez",
                     "/admin/settings/applied"}


def case_route_table_sweep_every_other_route_refuses_a_trainee_with_enforcement_off_and_on():
    from training.fence import DETAIL, allowed
    routes = _route_table()
    paths = {p for _, p in routes}
    for needle in ("/api/cell/", "/admin/assistant/", "/admin/full-ai/"):
        assert any(needle in p for p in paths), needle
    let_in = {p for p in paths if allowed(re.sub(r"\{[^}]+\}", "1", p))}
    assert let_in <= ALLOWED_TEMPLATES | {p for p in let_in if p.startswith(("/admin/training", "/hire/"))}, \
        let_in - ALLOWED_TEMPLATES
    try:
        for enforce in (False, True):
            store_blob(IDS["agency_a_owner"], "roles", _roles(enforce, {TRAINEE_EID: "trainee"}))
            trainee = login_chatter("chatter_a")
            bad, fenced = [], 0
            for method, path in sorted(routes):
                if method in ("HEAD", "OPTIONS") or path in let_in:
                    continue
                body = {} if method == "GET" else {"content": b"{}", "headers": {"content-type": "application/json"}}
                r = trainee.request(method, re.sub(r"\{[^}]+\}", "1", path), **body)
                fenced += DETAIL in r.text
                if r.status_code != 403 or not (DETAIL in r.text or OWNER_ONLY in r.text or NOT_YOURS in r.text):
                    bad.append((method, path, r.status_code, r.text[:80]))
            assert not bad, (enforce, bad[:20])
            assert fenced > len(routes) // 2, (enforce, fenced)
    finally:
        store_blob(IDS["agency_a_owner"], "roles", _roles(False, {TRAINEE_EID: "trainee"}))


def case_models_and_harness_schema_hold_every_training_table():
    assert set(TABLES) <= set(Base.metadata.tables)
    assert {m.__tablename__ for m in vars(training_models).values()
            if isinstance(m, type) and issubclass(m, Base) and m is not Base} == set(TABLES)
    import server  # noqa: F401
    from db.engine import sync_database_url
    names = sa.inspect(sa.create_engine(sync_database_url())).get_table_names()
    assert set(TABLES) <= set(names), set(TABLES) - set(names)


def _columns(insp, table):
    return {c["name"]: c["nullable"] for c in insp.get_columns(table)}


def case_migration_builds_the_model_schema_and_is_a_noop_when_present():
    mod = importlib.import_module(MIGRATION)
    assert mod.down_revision == "0190_vault_hide_standard_folders"
    eng = sa.create_engine("sqlite://")
    with eng.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
            mod.upgrade()
        insp = sa.inspect(conn)
        assert set(insp.get_table_names()) == set(TABLES)
        for t in TABLES:
            model = Base.metadata.tables[t]
            assert _columns(insp, t) == {c.name: c.nullable for c in model.columns}, t
            assert {i["name"] for i in insp.get_indexes(t)} == {i.name for i in model.indexes}, t
    created = []
    fake_op = SimpleNamespace(get_bind=lambda: None, create_table=lambda *a, **k: created.append(a[0]),
                              create_index=lambda *a, **k: created.append(a[0]))
    with patch.object(mod, "op", fake_op), \
            patch.object(mod.sa, "inspect", lambda _b: SimpleNamespace(has_table=lambda _t: True)):
        mod.upgrade()
    assert created == []


def case_migration_downgrade_leaves_twins_tables_alone():
    mod = importlib.import_module(MIGRATION)
    assert set(mod.TWIN_REVISIONS) == {"0130_training_mode", "0131_training_evaluations",
                                       "0150_training_coaching", "0154_training_assignments"}
    assert mod.revision not in mod.TWIN_REVISIONS
    dropped = []
    fake_op = SimpleNamespace(get_bind=lambda: None, drop_table=dropped.append)
    inspected = SimpleNamespace(has_table=lambda _t: True)
    for revs, want in ((["0190_vault_hide_standard_folders", mod.revision, "0150_training_coaching"], []),
                       (["0190_vault_hide_standard_folders", mod.revision], sorted(TABLES))):
        dropped.clear()
        script = SimpleNamespace(walk_revisions=lambda revs=revs: [SimpleNamespace(revision=r) for r in revs])
        with patch.object(mod, "op", fake_op), patch.object(mod, "context", SimpleNamespace(script=script)), \
                patch.object(mod.sa, "inspect", lambda _b: inspected):
            mod.downgrade()
        assert sorted(dropped) == want, (revs, dropped)


def case_cell_scope_and_own_data_list_every_training_table():
    import own_data
    tables = json.loads((SERVICE / "cell_scope.json").read_text())["tables"]
    for t in TABLES:
        assert tables[t]["scope"] == "agency", (t, tables.get(t))
        cols = set(own_data.TABLES[t][1].split())
        assert cols == set(Base.metadata.tables[t].columns.keys()), t


_harness.run()
