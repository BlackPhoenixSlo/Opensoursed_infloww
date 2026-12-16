#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402

from sqlalchemy import select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import boot_defer  # noqa: E402
import accounts as account_registry  # noqa: E402
import mcp_api  # noqa: E402
import report_files  # noqa: E402
import toolbox_decide as td  # noqa: E402
import token_auth  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import OwnerToken  # noqa: E402

IDS = fx.seed_two_agencies()
CA, CB = IDS["creator_a"], IDS["creator_b"]
for _aid, _nick in ((CA, "creator_a"), (CB, "creator_b")):
    account_registry.save_meta(_aid, {"id": _aid, "nickname": _nick})

A = fx.login_owner("agency_a_owner")
B = fx.login_owner("agency_b_owner")
ANON = _harness.make_client()
WEEK = {"preset": "last_7_days"}


def _mint(client, access=None) -> dict:
    r = client.post("/admin/owner-tokens", json={"name": "clara", **({"access": access} if access else {})})
    assert r.status_code == 200, r.text
    return r.json()


READ_A, READ_B, FULL_A = _mint(A, "read"), _mint(B, "read"), _mint(A)
RA = {"Authorization": f"Bearer {READ_A['token']}"}
RB = {"Authorization": f"Bearer {READ_B['token']}"}
FA = {"Authorization": f"Bearer {FULL_A['token']}"}
_ids = iter(range(1, 10_000))


def _rpc(method, params=None, headers=RA):
    msg = {"jsonrpc": "2.0", "id": next(_ids), "method": method, **({"params": params} if params is not None else {})}
    r = ANON.post(mcp_api.PATH, content=json.dumps(msg).encode(), headers={"Content-Type": "application/json", **headers})
    assert r.status_code == 200, (method, r.status_code, r.text)
    return r.json()


def _tool(name, args=None, headers=RA):
    j = _rpc("tools/call", {"name": name, "arguments": args or {}}, headers)
    return j.get("result") or j


def case_mint_and_list_show_access() -> None:
    assert READ_A["access"] == "read" and FULL_A["access"] == "full", (READ_A, FULL_A)
    rows = {t["id"]: t["access"] for t in A.get("/admin/owner-tokens").json()["tokens"]}
    assert rows[READ_A["id"]] == "read" and rows[FULL_A["id"]] == "full", rows
    assert A.post("/admin/owner-tokens", json={"name": "x", "access": "admin"}).status_code == 422

    async def _stored():
        async with get_session() as s:
            return (await s.execute(select(OwnerToken.access).where(OwnerToken.id == READ_A["id"]))).scalar_one()
    assert asyncio.run(_stored()) == "read"


def case_read_token_cannot_mint_or_revoke() -> None:
    assert ANON.post("/admin/owner-tokens", json={"name": "next"}, headers=RA).status_code == 403
    assert ANON.delete(f"/admin/owner-tokens/{FULL_A['id']}", headers=RA).status_code == 403


def case_tools_list_is_the_read_only_set() -> None:
    names = [t["name"] for t in _rpc("tools/list")["result"]["tools"]]
    assert names == [t.name for t in td.token_tools("read")], names
    assert set(names) == td.READ_ONLY_TOOLS, set(names) ^ td.READ_ONLY_TOOLS
    assert all(t.effect == "read" for t in td.token_tools("read"))
    full = [t["name"] for t in _rpc("tools/list", headers=FA)["result"]["tools"]]
    assert "propose_plan" in full and "of_folder_create" in full, full


def case_read_tools_work() -> None:
    calls = {"creators_list": {}, "stats_per_model": {"account_id": CA}, "sync_health": {}, "report_catalogue": {},
             "report_run": {"recipe": {"dataset": "sales", "window": WEEK}},
             "fan_chat": {"account_id": CA, "fan_id": 4242}, "bot_decisions": {"account_id": CA},
             "bot_health": {"account_id": CA}}
    assert set(calls) == td.READ_ONLY_TOOLS
    for name, args in calls.items():
        res = _tool(name, args)
        assert res["isError"] is False, (name, res)
    for dataset in ("employee_sales", "chat_activity", "fan_spend"):
        res = _tool("report_run", {"recipe": {"dataset": dataset, "window": WEEK}})
        assert res["isError"] is False, (dataset, res)


def case_everything_else_refused_over_mcp() -> None:
    refused = {
        "of_folder_create": {"account_id": CA, "name": "x"}, "of_folder_add": {"account_id": CA, "list_id": 1},
        "bio_page_create": {}, "bio_link_add": {"pid": 1}, "report_file": {"recipe": {"dataset": "sales", "window": WEEK}},
        "vault_search": {"account_id": CA}, "automation_rules_list": {"account_id": CA}, "bio_pages_list": {},
        "propose_plan": {}, "plan_status": {"plan_id": "0" * 32}, "mass_send": {}, "login": {}, "register_account": {},
    }
    for name, args in refused.items():
        j = _rpc("tools/call", {"name": name, "arguments": args})
        assert "result" not in j and j["error"]["code"] == -32602, (name, j)


def case_access_is_required_in_process() -> None:
    import inspect

    for fn in (mcp_api._dispatch, mcp_api._call, mcp_api._builtins, mcp_api._listed):
        p = inspect.signature(fn).parameters["access"]
        assert p.default is inspect.Parameter.empty, fn.__name__
    creds = mcp_api.toolbox.Creds(authorization=f"Bearer {READ_A['token']}", host="testserver")
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "propose_plan", "arguments": {}}}
    try:
        asyncio.run(mcp_api._dispatch(msg, creds=creds))
        raise AssertionError("_dispatch ran without access")
    except TypeError:
        pass
    writes = ["propose_plan"] + [t.name for t in td.token_tools(td.FULL_ACCESS) if t.effect != "read"]
    for name in writes:
        r = asyncio.run(mcp_api._dispatch({**msg, "params": {"name": name, "arguments": {}}}, "read", creds))
        j = json.loads(r.body)
        assert "result" not in j and j["error"]["code"] == -32602, (name, j)
    assert {b.name for b in mcp_api._builtins("read")} == mcp_api.READ_ONLY_BUILTINS


def case_evidence_reads_other_agency_refused() -> None:
    for name, args in (("fan_chat", {"account_id": CA, "fan_id": 4242}), ("bot_decisions", {"account_id": CA}),
                       ("bot_health", {"account_id": CA})):
        res = _tool(name, args, RB)
        assert res["isError"] is True and res["structuredContent"]["error"]["status"] == 403, (name, res)


def case_direct_http_refused() -> None:
    def status(method, path, body=None):
        return ANON.request(method, path, headers=RA, **({"json": body} if body is not None else {})).status_code
    assert status("GET", "/admin/accounts") == 200
    assert status("GET", "/admin/ingest/transactions/health") == 200
    for method, path, body in (
            ("POST", "/admin/bio-pages", {"account_id": CA}),
            ("POST", "/admin/vault-ai/of-folders", {"account_id": CA, "name": "x"}),
            ("GET", f"/admin/vault-ai/items?account_id={CA}", None),
            ("POST", "/admin/reports/files", {"recipe": {"dataset": "sales", "window": WEEK}, "format": "csv"}),
            ("GET", report_files.ROUTE.replace("{file_id}", "0" * 32), None),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": ["sales"], "window": WEEK}, "format": "json"}),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": {"a": 1}, "window": WEEK}, "format": "json"}),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": "everything", "window": WEEK}, "format": "json"}),
            ("POST", "/admin/reports/run", {"recipe": "fan_spend"}),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": "sales", "window": WEEK}}),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": "sales", "window": WEEK}, "format": "csv"}),
            ("POST", "/admin/reports/run", {"recipe": {"dataset": "fan_spend", "window": WEEK}, "format": "xlsx"}),
            ("GET", f"/admin/run7-why/data?account_id={CA}", None),
            ("POST", "/api/of/v2/messages/queue", {}),
            ("GET", "/admin/owner-tokens", None)):
        assert status(method, path, body) == 403, (method, path)
    assert status("POST", "/admin/reports/run", {"recipe": {"dataset": "sales", "window": WEEK}, "format": "json"}) == 200
    assert status("GET", f"/admin/clara/bot-health?account_id={CA}") == 200


def case_own_agency_only() -> None:
    ids = [c["id"] for c in _tool("creators_list", headers=RB)["structuredContent"]["accounts"]]
    assert ids == [CB], ids
    res = _tool("stats_per_model", {"account_id": CA}, RB)
    assert res["isError"] is True and res["structuredContent"]["error"]["status"] in (403, 404), res
    rows = _tool("sync_health", headers=RB)["structuredContent"]["accounts"]
    assert {r["account_id"] for r in rows} <= {CB}, rows


def case_one_definition() -> None:
    read_routes = {(t.method, t.path) for t in td.token_tools("read")}
    assert token_auth.allowlist("read") == read_routes | token_auth.READ_EXTRA
    assert token_auth.allowlist("anything-else") == token_auth.allowlist("read")
    assert ("GET", report_files.ROUTE) not in token_auth.allowlist("read")
    run = next(t for t in td.TOOLS if t.name == "report_run")
    assert td.read_refusal(run, {"recipe": {"dataset": "sales"}, "format": "json"}) is None
    assert ("format", "json") in run.fixed
    for fmt in ({}, {"format": "csv"}, {"format": "xlsx"}):
        assert td.read_refusal(run, {"recipe": {"dataset": "sales"}, **fmt}), fmt
    for bad in (["sales"], {"x": 1}, 123, None):
        assert td.read_refusal(run, {"recipe": {"dataset": bad}, "format": "json"}), bad
    for fn, args in ((token_auth.allowlist, ()), (token_auth.allowed, ("GET", "/admin/accounts")), (td.token_tools, ())):
        try:
            fn(*args)
            raise AssertionError(f"{fn.__name__} ran without access")
        except TypeError:
            pass


def case_read_token_rollback_safe_and_side_effect_free() -> None:
    import hashlib
    import shutil
    import accounts as account_registry
    import owner_tokens
    import platforms
    from db.engine import get_session
    from db.models import Action, Employee, OwnerToken
    from sqlalchemy import func, select, update

    raw_read = RA["Authorization"].split(None, 1)[1]
    assert raw_read.startswith(owner_tokens.READ_PREFIX)
    assert owner_tokens.digest(raw_read) != hashlib.sha256(raw_read.encode()).hexdigest()

    async def check_forced_read():
        async with get_session() as s:
            await s.execute(update(OwnerToken).where(OwnerToken.token_sha256 == owner_tokens.digest(raw_read)).values(access="full"))
        owner = await token_auth.resolve(raw_read)
        assert owner is not None and owner.access == "read", owner
        async with get_session() as s:
            await s.execute(update(OwnerToken).where(OwnerToken.token_sha256 == owner_tokens.digest(raw_read)).values(access="read"))
    asyncio.run(check_forced_read())

    async def counts():
        async with get_session() as s:
            return (
                (await s.execute(select(func.count()).select_from(Action))).scalar(),
                (await s.execute(select(func.count()).select_from(Employee))).scalar(),
            )

    active_file = account_registry.ACTIVE_FILE
    had_active = active_file.exists()
    old_active = active_file.read_text() if had_active else None
    stray = account_registry.ACCOUNTS_DIR / "stray_unowned_dir"
    stray.mkdir(parents=True, exist_ok=True)
    (stray / "session_20260101.json").write_text('{"captured_at": "2026-01-01T00:00:00Z"}')
    before_counts = asyncio.run(counts())
    try:
        if active_file.exists():
            active_file.unlink()
        assert ANON.get("/admin/accounts", headers=RA).status_code == 200
        assert ANON.get("/admin/stats/per-model", params={"account_id": CA}, headers=RA).status_code == 200
        assert ANON.post("/admin/reports/run", headers=RA,
                         json={"recipe": {"dataset": "sales", "window": WEEK}, "format": "json"}).status_code == 200
        assert asyncio.run(counts()) == before_counts
        assert not active_file.exists(), "read token wrote ACTIVE_FILE"
        assert not (stray / "meta.json").exists(), "read token initialized unowned dir"
        assert not (stray / platforms.ONLYFANS.session_file).exists(), "read token wrote latest session"
    finally:
        if stray.exists():
            shutil.rmtree(stray, ignore_errors=True)
        if had_active and old_active is not None:
            active_file.write_text(old_active)


def case_every_other_route_refused() -> None:
    import re

    import server
    from starlette.routing import Route, WebSocketRoute
    from starlette.websockets import WebSocketDisconnect

    import agency_copy
    import cell_hold
    import cell_notices
    import leak_cells
    import public_links
    import restore_reconcile

    server.app.ensure_all_loaded()
    if not server._CELL_BOOT:
        for r in (cell_hold.router, restore_reconcile.router, agency_copy.router, cell_notices.router,
                  leak_cells.router, leak_cells.cell_router, public_links.router, public_links.cell_router):
            server.app.include_router(r)
    routes = list(server.app.routes)
    assert not [r for r in routes if not isinstance(r, Route)], [r for r in routes if not isinstance(r, Route)]
    assert not [r for r in routes if isinstance(r, WebSocketRoute)]
    try:
        with ANON.websocket_connect(mcp_api.PATH, headers=RA):
            raise AssertionError("a read token opened a WebSocket")
    except WebSocketDisconnect:
        pass
    allow = token_auth.allowlist("read")
    seen, let_through, swept = 0, [], set()
    for route in routes:
        if not route.methods:
            continue
        swept.add(route.path)
        path = re.sub(r"\{[^}]+\}", "1", route.path)
        for method in sorted(route.methods):
            template, _ = token_auth.matched({"type": "http", "path": path, "method": method}, server.app.routes)
            if (method, template) in allow or route.path in boot_defer.PROBE_PATHS:
                continue
            body = {} if method in ("GET", "HEAD") else {"content": b"{}"}
            r = ANON.request(method, path, headers={**RA, "Content-Type": "application/json"}, **body)
            if r.status_code != 403 or (method != "HEAD" and "not allowed with" not in r.text):
                let_through.append((method, route.path, r.status_code))
            seen += 1
    assert not let_through and seen > 100, (seen, let_through)
    for family in ("/admin/assistant/", "/admin/full-ai/", "/admin/cell-holds/", "/admin/cell/",
                   "/fleet/agency-copy", "/fleet/leak-creators", "/admin/owner-tokens"):
        assert any(p.startswith(family) for p in swept), family


_harness.run()
