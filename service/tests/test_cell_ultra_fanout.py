#!/usr/bin/env python3
from __future__ import annotations

import _cell_cross_reads as x

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import contextvars  # noqa: E402
import json  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

import _harness  # noqa: E402
import cell_fanout  # noqa: E402
import mcp_api  # noqa: E402
import server  # noqa: E402
import toolbox  # noqa: E402
import toolbox_decide as td  # noqa: E402

RELAYS = {"http://127.0.0.1:2": "s02", "http://127.0.0.1:3": "s03"}
CTL_ENV = {**x._CELL_ENV, "OI_CELL_ROLE": "control", "OI_CELL_ID": "ctl", "OI_ACCOUNTS": ""}
WINDOW = {"from": x.FROM, "to": x.TO}
RECIPE = {"dataset": "sales", "window": WINDOW, "metrics": ["gross"], "group_by": ["creator"]}
if not any(getattr(r, "path", "") == "/auth/actor" for r in server.app.routes):
    server.app.include_router(x.actor_token.router())
x.os.environ.update({"OI_CELL_ROLE": "control", "OI_CELL_ACTOR_KEY_FILE": str(x._tmp / "keys" / "actor_ed25519.pem")})
x.actor_token.configure("acme")
x.os.environ.pop("OI_CELL_ACTOR_KEY_FILE")
x.os.environ["OI_CELL_ROLE"] = "data"
x._SESSIONS["ctl"] = x._tmp / "ctl"
(x._SESSIONS["ctl"] / "accounts").mkdir(parents=True)
with x.ENGINE.begin() as _c:
    _c.execute(text("CREATE TABLE IF NOT EXISTS agency_copy_version (epoch INTEGER NOT NULL, version INTEGER NOT NULL,"
                    " grant_gen INTEGER NOT NULL)"))
    _c.execute(text("INSERT INTO agency_copy_version SELECT 1, 1, 1 WHERE NOT EXISTS (SELECT 1 FROM agency_copy_version)"))

asked: list[tuple[str, str, str]] = []
heard: list[tuple[str, httpx.Headers]] = []
down: set[str] = set()
legacy: set[str] = set()
_locks: dict[int, asyncio.Lock] = {}


class _CellTransport(httpx.AsyncBaseTransport):
    def __init__(self, sid: str):
        self.sid = sid

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        asked.append((self.sid, request.method, request.url.path))
        heard.append((self.sid, request.headers))
        if self.sid in down:
            raise httpx.ConnectError("down", request=request)
        await request.aread()

        async def go() -> httpx.Response:
            with _legacy_cell(self.sid) if self.sid in legacy else x._cell(self.sid, True):
                inner = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
                r = await inner.handle_async_request(request)
                body = await r.aread()
                hdrs = [(k, v) for k, v in r.headers.multi_items() if k not in ("content-encoding", "content-length")]
                return httpx.Response(r.status_code, headers=hdrs, content=body)
        async with _locks.setdefault(id(asyncio.get_running_loop()), asyncio.Lock()):
            return await asyncio.create_task(go(), context=contextvars.Context())


@contextlib.contextmanager
def _legacy_cell(sid: str):
    accts = ",".join(f"onlyfans:{a}" for a in x.CELLS[sid])
    with x._env(sid, OI_CELL_ID=sid, OI_ACCOUNTS=accts, OI_EPOCH="1"):
        x.actor_token.DATA = False
        front = x.cell_mode._front.set(True)
        try:
            yield
        finally:
            x.cell_mode._front.reset(front)


cell_fanout._client = lambda base, timeout: httpx.AsyncClient(base_url=base, timeout=timeout,
                                                              transport=_CellTransport(RELAYS[base]))


@contextlib.contextmanager
def _control():
    with x._env("ctl", **CTL_ENV):
        x.actor_token.DATA = False
        yield


def _box():
    return x._env()


def _creds(user=x.OWNER) -> toolbox.Creds:
    return toolbox.Creds(cookie=f"{x.auth.COOKIE_NAME}={x.auth._make_cookie(user)}")


def _tool(name: str, args: dict, creds: toolbox.Creds | None = None) -> dict:
    t = next(t for t in td.TOOLS if t.name == name)
    return asyncio.run(toolbox.call(t, args, creds or _creds()))


def _both(name: str, args: dict) -> tuple[dict, dict]:
    with _box():
        box = _tool(name, args)
    with _control():
        asked.clear()
        ctl = _tool(name, args)
    return box, ctl


def _ids(rows, key="account_id") -> list[str]:
    return sorted(str(r[key]) for r in rows)


def case_13_creators_list() -> None:
    box, ctl = _both("creators_list", {})
    assert _ids(box["accounts"], "id") == sorted([x.A, x.B]), box
    assert _ids(ctl["accounts"], "id") == _ids(box["accounts"], "id") and "unavailable" not in ctl, ctl
    assert ctl["row_count"] == box["row_count"] == 2, ctl


def case_14_sync_health() -> None:
    box, ctl = _both("sync_health", {})
    assert _ids(ctl["accounts"]) == _ids(box["accounts"]) == sorted([x.A, x.B]), (box, ctl)
    assert ctl["overall_status"] == box["overall_status"], (box, ctl)
    down.add("s03")
    try:
        with _control():
            part = _tool("sync_health", {})
    finally:
        down.clear()
    assert part["overall_status"] == "red" and part["unavailable"] == [{"cell": "s03", "status": None}], part
    assert _ids(part["accounts"]) == [x.A], part


def case_14_health_never_green_when_partial() -> None:
    ok = httpx.Response(200, json={"overall_status": "green", "as_of": "t", "accounts": []})
    merged = cell_fanout.merge("/admin/ingest/transactions/health", [("s02", ok), ("s03", httpx.ConnectError("x"))])
    assert merged.json()["overall_status"] == "red" and merged.json()["unavailable"][0]["cell"] == "s03", merged.json()
    none = cell_fanout.merge("/admin/ingest/transactions/health", [("s02", httpx.ConnectError("x"))])
    assert none.status_code == 503 and none.json()["detail"]["cells"] == ["s02"], none.json()


def _money(rows) -> list[tuple[str, int]]:
    return [(r["account_id"], r["total_revenue_cents"]) for r in rows]


def case_15_stats_per_model() -> None:
    box, ctl = _both("stats_per_model", WINDOW)
    assert _money(box["per_model"]) == [(x.B, 2000), (x.A, 1000)], box["per_model"]
    assert _money(ctl["per_model"]) == _money(box["per_model"]), ctl["per_model"]


def case_15_report_run() -> None:
    box, ctl = _both("report_run", {"recipe": RECIPE})
    assert box["data_only"]["rows"] == [["n1", 20.0], ["n0", 10.0]], box
    assert ctl["data_only"] == box["data_only"], (box, ctl)
    assert _report_asks() == ["s02", "s03"], asked
    one = {**RECIPE, "creators": [x.A]}
    box1, ctl1 = _both("report_run", {"recipe": one})
    assert _report_asks() == ["s02"], asked
    assert ctl1["data_only"] == box1["data_only"] and box1["data_only"]["rows"] == [["n0", 10.0]], (box1, ctl1)
    fans = {"dataset": "fan_spend", "window": WINDOW, "metrics": ["total"], "group_by": ["creator", "fan"]}
    boxf, ctlf = _both("report_run", {"recipe": fans})
    assert boxf["data_only"]["rows"] and ctlf["data_only"] == boxf["data_only"], (boxf, ctlf)


def case_15_report_down_cell_named() -> None:
    down.add("s03")
    try:
        with _control():
            out = _tool("report_run", {"recipe": RECIPE})
    finally:
        down.clear()
    assert out["data_only"]["rows"] == [["n0", 10.0]], out
    assert any("s03" in n for n in out["data_only"]["notes"]), out


def case_15_report_names_from_holding_cell() -> None:
    import report_cells

    def body(ids):
        return {"frm": x.FROM, "to": x.TO, "tz": "UTC", "ids": ids, "currency": "USD", "mixed": False, "cells": [],
                "notes": [], "subtotals": None, "names": {"creator": [[x.A, "n0" if x.A in ids else x.A],
                                                                      [x.B, "n1" if x.B in ids else x.B]]}}

    async def fake(doc, sid, raw, headers, *, merge):
        return body([x.A] if sid == "s02" else [x.B])
    async def no_actor(_doc):
        return {}
    real, report_cells._ask = report_cells._ask, fake
    actor, cell_fanout.actor_cookie = cell_fanout.actor_cookie, no_actor
    try:
        with _control():
            p = asyncio.run(report_cells.merged(RECIPE))
    finally:
        report_cells._ask, cell_fanout.actor_cookie = real, actor
    assert p.names["creator"] == {x.A: "n0", x.B: "n1"}, p.names


@contextlib.contextmanager
def _placed(edit):
    real = cell_fanout.placement

    def placed():
        doc = json.loads(json.dumps(real()))
        edit(doc)
        return doc
    cell_fanout.placement = placed
    try:
        yield
    finally:
        cell_fanout.placement = real


def case_14_no_data_cell_is_not_green() -> None:
    def drop(doc):
        for row in doc["cells"].values():
            row["role"] = "control" if row.get("role") == "data" else row.get("role")
    with _control(), _placed(drop):
        asked.clear()
        out = _tool("sync_health", {})
    assert asked == [] and (out.get("error") or {}).get("status") == 503 and "overall_status" not in out, out


def case_parts_refused_on_box() -> None:
    with _box():
        x.client.cookies.clear()
        x.client.cookies.set(x.auth.COOKIE_NAME, x.auth._make_cookie(x.OWNER))
        r = x.client.post("/admin/reports/run", json={"recipe": RECIPE, "format": "parts"})
    assert r.status_code == 422, (r.status_code, r.text[:200])


def _bearer() -> str:
    with _box():
        x.client.cookies.clear()
        x.client.cookies.set(x.auth.COOKIE_NAME, x.auth._make_cookie(x.OWNER))
        r = x.client.post("/admin/owner-tokens", json={"name": "legacy"})
        assert r.status_code == 200, r.text
        return r.json()["token"]


def _mcp(tok: str, name: str, args: dict) -> dict:
    x.client.cookies.clear()
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    r = x.client.post(mcp_api.PATH, content=json.dumps(msg).encode(),
                      headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _old(proto: int):
    def edit(doc):
        doc["cells"]["s03"]["legacy"] = True
        doc["min_cell_proto"] = proto
    return edit


class _Vault:
    def create_vault_list(self, name):
        return {"id": 7, "name": name}


@contextlib.contextmanager
def _of_ok():
    import vault_of_folders
    real = vault_of_folders.ax._make_client
    vault_of_folders.ax._make_client = lambda _aid: _Vault()
    try:
        yield
    finally:
        vault_of_folders.ax._make_client = real


def _vias() -> list:
    with x.ENGINE.begin() as c:
        return [r[0] for r in c.execute(text("SELECT via FROM actions WHERE action LIKE 'POST /admin/vault-ai/of-folders%'"
                                             " ORDER BY id"))]


def case_18_bearer_to_legacy_cell_reads_and_writes_as_on_box() -> None:
    tok = _bearer()
    with _box(), _of_ok():
        box = _mcp(tok, "of_folder_create", {"account_id": x.B, "name": "Legacy"})
    box_vias = _vias()
    legacy.add("s03")
    try:
        with _control(), _placed(_old(3)), _of_ok():
            asked.clear()
            heard.clear()
            got = _mcp(tok, "creators_list", {})["structuredContent"]
            to03 = [h for sid, h in heard if sid == "s03"]
            to02 = [h for sid, h in heard if sid == "s02"]
            asked.clear()
            heard.clear()
            wrote = _mcp(tok, "of_folder_create", {"account_id": x.B, "name": "Legacy"})
            wrote_to = [(a[0], a[1]) for a in asked]
            cookie = next(h for sid, h in heard if sid == "s03")["cookie"]
    finally:
        legacy.clear()
    assert "accounts" in got and _ids(got["accounts"], "id") == sorted([x.A, x.B]), (got, asked)
    assert to02 and all(h.get("authorization") == f"Bearer {tok}" for h in to02), to02
    assert to03 and not any(h.get("authorization") for h in to03), to03
    claims, why = x.actor_token.verify(cookie.split("=", 1)[1])
    assert claims is not None and claims.accounts == frozenset({x.B}) and claims.tok == (claims.tok[0], "legacy", "full"), (
        claims, why)
    assert wrote_to == [("s03", "POST")] and wrote == box and "error" not in wrote["structuredContent"], (wrote_to, wrote, box)
    assert _vias()[len(box_vias):] == box_vias[-1:] == ["token legacy"], (box_vias, _vias())


def case_18_old_proto_legacy_cell_refuses_token_writes() -> None:
    tok = _bearer()
    for edit in (_old(1), _old(2)):
        with _control(), _placed(edit):
            asked.clear()
            wrote = _mcp(tok, "of_folder_create", {"account_id": x.B, "name": "Legacy"})
        assert asked == [] and "legacy_cell_token_write" in json.dumps(wrote), (asked, wrote)


@contextlib.contextmanager
def _old_relay():
    real = x.actor_token.verify

    def old(raw, now=None):
        try:
            v = json.loads(x.actor_token._unb64(raw.split(".")[0])).get("v")
        except ValueError:
            v = None
        return (None, "actor_invalid") if v != 1 else real(raw, now)
    x.actor_token.verify = old
    try:
        yield
    finally:
        x.actor_token.verify = real


def case_18_old_relay_refuses_tok_cookie_keeps_plain() -> None:
    folder = {"account_id": x.B, "name": "Legacy"}
    got = {}
    for name, tok in (("tok", (1, "legacy", "full")), ("plain", None)):
        actor = x.actor_token.mint("user", x.OWNER, ggen=1, accounts=frozenset({x.B}), tok=tok)
        with _legacy_cell("s03"), _old_relay(), _of_ok():
            x.client.cookies.clear()
            got[name] = x.client.post("/admin/vault-ai/of-folders", json=folder,
                                      headers={"X-Account-Id": x.B, "Cookie": f"{x.actor_token.COOKIE}={actor}"})
    assert got["tok"].status_code == 401 and "actor_invalid" in got["tok"].text, got["tok"].text
    assert got["plain"].status_code == 200, got["plain"].text


def _token(access: str) -> tuple[str, tuple[int, str, str]]:
    with _box():
        x.client.cookies.clear()
        x.client.cookies.set(x.auth.COOKIE_NAME, x.auth._make_cookie(x.OWNER))
        r = x.client.post("/admin/owner-tokens", json={"name": access, "access": access})
        assert r.status_code == 200, r.text
        rows = x.client.get("/admin/owner-tokens").json()
    row = next(t for t in (rows.get("tokens") if isinstance(rows, dict) else rows) if t["name"] == access)
    return r.json()["token"], (row["id"], access, access)


def _same(method: str, path: str, body: dict | None, access: str = "full", user: str = x.OWNER):
    raw, tok = _token(access)
    if user != x.OWNER:
        with x.ENGINE.begin() as c:
            c.execute(text("UPDATE owner_tokens SET user_id = :u WHERE id = :i"), {"u": user, "i": tok[0]})
    hdr = {"X-Account-Id": x.B} if body is not None else {}
    with _box():
        x.client.cookies.clear()
        box = x.client.request(method, path, json=body, headers={**hdr, "Authorization": f"Bearer {raw}"})
    with _legacy_cell("s03"):
        x.client.cookies.clear()
        actor = x.actor_token.mint("user", user, ggen=1, accounts=frozenset({x.B}), tok=tok)
        cell = x.client.request(method, path, json=body, headers={**hdr, "Cookie": f"{x.actor_token.COOKIE}={actor}"})
    return box, cell


def case_18_legacy_cell_token_limits_as_on_box() -> None:
    import token_auth
    folder = {"account_id": x.B, "name": "Legacy"}
    for why, args, want in (
            ("read-only", ("POST", "/admin/vault-ai/of-folders", folder, "read"), token_auth.REFUSED),
            ("shape", ("POST", "/admin/vault-ai/of-folders", {**folder, "extra": 1}), token_auth.WRITE_REFUSED),
            ("token-refused route", ("POST", "/api/of/live-window/session", {}), None),
            ("admin-only route", ("GET", "/admin/users", None, "full", x.MASTER), token_auth.REFUSED)):
        box, cell = _same(*args)
        assert box.status_code == cell.status_code == 403, (why, box.status_code, box.text, cell.status_code, cell.text)
        assert box.json() == cell.json() and (want is None or want in json.dumps(cell.json())), (why, box.text, cell.text)


def _report_asks() -> list[str]:
    return sorted({a[0] for a in asked if a[2] == "/admin/reports/run"})


def _file(creds: toolbox.Creds) -> tuple[dict, bytes]:
    made = _tool("report_file", {"recipe": RECIPE, "format": "csv"}, creds)
    x.client.cookies.clear()
    x.client.cookies.set(x.auth.COOKIE_NAME, x.auth._make_cookie(x.OWNER))
    r = x.client.get(made["download_url"].removeprefix("http://testserver"))
    assert r.status_code == 200, (r.status_code, r.text[:200])
    return made, r.content


def case_15_19_report_file() -> None:
    with _box():
        box, box_body = _file(_creds())
    with _control():
        asked.clear()
        ctl, ctl_body = _file(_creds())
    assert _report_asks() == ["s02", "s03"], asked
    assert box["bytes"] == len(box_body) and box_body.count(b"\n") > 2, box_body
    assert ctl_body == box_body and ctl["bytes"] == box["bytes"], (box_body, ctl_body)


def case_16_single_creator() -> None:
    for name, args in (("stats_per_model", {**WINDOW, "account_id": x.A}), ("fan_chat", {"account_id": x.A, "fan_id": 7}),
                       ("automation_rules_list", {"account_id": x.B}), ("bot_decisions", {"account_id": x.A})):
        box, ctl = _both(name, args)
        assert "error" not in box, (name, box)
        assert "error" not in ctl, (name, ctl)
        want = "s02" if args["account_id"] == x.A else "s03"
        assert [a[0] for a in asked] == [want], (name, asked)
        if name == "stats_per_model":
            assert _money(ctl["per_model"]) == _money(box["per_model"]) == [(x.A, 1000)], ctl
        if name == "fan_chat":
            assert ctl["data_only"]["messages"] == box["data_only"]["messages"], (box, ctl)


def case_writes_once() -> None:
    with _control():
        asked.clear()
        out = _tool("of_folder_create", {"account_id": x.B, "name": "Fanout"})
    assert [(a[0], a[1]) for a in asked] == [("s03", "POST")], (asked, out)
    with _control():
        asked.clear()
        _tool("bio_pages_list", {})
    assert asked == [], asked


def case_18_mcp_bearer() -> None:
    with _box():
        x.client.cookies.clear()
        x.client.cookies.set(x.auth.COOKIE_NAME, x.auth._make_cookie(x.OWNER))
        r = x.client.post("/admin/owner-tokens", json={"name": "mcp"})
        assert r.status_code == 200, r.text
        tok = r.json()["token"]
    hdr = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
    out = {}
    for mode, env in (("box", _box), ("ctl", _control)):
        with env():
            x.client.cookies.clear()
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "creators_list", "arguments": {}}}
            r = x.client.post(mcp_api.PATH, content=json.dumps(msg).encode(), headers=hdr)
            assert r.status_code == 200, r.text
            out[mode] = r.json()["result"]["structuredContent"]
    assert _ids(out["ctl"]["accounts"], "id") == _ids(out["box"]["accounts"], "id") == sorted([x.A, x.B]), out


def case_f1_master_bearer_mixed_fleet_stays_agency_scoped() -> None:
    with x.ENGINE.begin() as c:
        c.execute(text("UPDATE users SET is_admin = 1 WHERE id = :u"), {"u": x.OWNER})
        c.execute(text("INSERT OR IGNORE INTO users (id, username, password, created_at, last_seen_at, is_admin)"
                       " VALUES ('u-other', 'other', 'x', '2026-01-01', '2026-01-01', 0)"))
        c.execute(text("INSERT OR IGNORE INTO accounts (id, nickname, is_active_default) VALUES ('950839700124344399', 'foreign', 0)"))
        c.execute(text("INSERT OR IGNORE INTO user_accounts (user_id, account_id, created_at)"
                       " VALUES ('u-other', '950839700124344399', '2026-01-01')"))
    (x._SESSIONS["s02"] / "accounts" / "950839700124344399").mkdir(parents=True, exist_ok=True)
    (x._SESSIONS["s02"] / "accounts" / "950839700124344399" / "meta.json").write_text(
        json.dumps({"id": "950839700124344399", "nickname": "foreign"}))
    try:
        tok = _bearer()
        def mixed(doc):
            doc["cells"]["s03"]["legacy"] = True
            doc["accounts"]["onlyfans:950839700124344399"] = "s02"
        with _control(), _placed(mixed):
            with x._env("s02", **{**x._CELL_ENV, "OI_ACCOUNTS": f"onlyfans:{x.A},onlyfans:950839700124344399"}):
                pass
            got = _mcp(tok, "creators_list", {})["structuredContent"]
        assert "950839700124344399" not in _ids(got["accounts"], "id"), got
    finally:
        with x.ENGINE.begin() as c:
            c.execute(text("UPDATE users SET is_admin = 0 WHERE id = :u"), {"u": x.OWNER})
            c.execute(text("DELETE FROM user_accounts WHERE account_id = '950839700124344399'"))
            c.execute(text("DELETE FROM accounts WHERE id = '950839700124344399'"))


def case_f2_legacy_parts_excludes_revoked_creator() -> None:
    import report_recipe as rr
    from agency_context import AgencyContext
    tok = x.actor_token.mint("user", x.OWNER, ggen=1, accounts=frozenset({x.A}))
    ctx = AgencyContext(agency_user_id=x.OWNER, employee_id=None, is_owner=True, is_master=False)
    with x._env("s02", **{**x._CELL_ENV, "OI_ACCOUNTS": f"onlyfans:{x.A},onlyfans:{x.B}"}):
        token = x.cell_mode._front.set(True)
        utok = x.auth._request_user.set(x.auth.AuthedUser(x.OWNER, "owner", frozenset({x.A}), False))
        try:
            p = asyncio.run(rr.parts(ctx, RECIPE, merge=True))
        finally:
            x.auth._request_user.reset(utok)
            x.cell_mode._front.reset(token)
    assert p.ids == [x.A] and list(p.names["creator"]) == [x.A], (p.ids, p.names)
    assert tok


def case_f6_control_owned_creator_included_in_fanout_and_reports() -> None:
    import account_health
    import shutil
    asyncio.run(account_health.clear_session_dead(x.B))
    src = x._SESSIONS["s02"] / "accounts" / x.A
    dst = x._SESSIONS["ctl"] / "accounts" / x.A
    if not dst.exists():
        shutil.copytree(src, dst)
    def on_ctl(doc):
        doc["cells"].pop("s02", None)
        doc["accounts"][f"onlyfans:{x.A}"] = "ctl"
        doc["cells"]["ctl"] = {"role": "control", "relay": "127.0.0.1:1", "epoch": 1}
    try:
        with x._env("ctl", **{**CTL_ENV, "OI_ACCOUNTS": f"onlyfans:{x.A}"}), _placed(on_ctl):
            x.actor_token.DATA = False
            asked.clear()
            accts = _tool("creators_list", {})
            rep_all = _tool("report_run", {"recipe": RECIPE})
            asked.clear()
            rep_one = _tool("report_run", {"recipe": {**RECIPE, "creators": [x.A]}})
        assert _ids(accts["accounts"], "id") == sorted([x.A, x.B]), accts
        assert sorted(rep_all["data_only"]["rows"]) == sorted([["n0", 10.0], ["n1", 20.0]]), rep_all
        assert rep_one["data_only"]["rows"] == [["n0", 10.0]] and asked == [], (rep_one, asked)
    finally:
        if dst.exists():
            shutil.rmtree(dst)


def case_f8_active_subs_source_matches_box_on_mixed_cells() -> None:
    r_a = httpx.Response(200, json={"active_subs_source": "subscription_expires_at",
                                    "per_model": [{"account_id": x.A, "total_revenue_cents": 1000,
                                                   "active_subs_count": 5, "arpu_cents": 200, "currency": "USD"}]})
    r_b = httpx.Response(200, json={"active_subs_source": "transactions_31d",
                                    "per_model": [{"account_id": x.B, "total_revenue_cents": 2000,
                                                   "active_subs_count": 4, "arpu_cents": 500, "currency": "USD"}]})
    merged = cell_fanout.merge("/admin/stats/per-model", [("s02", r_a), ("s03", r_b)]).json()
    by_id = {r["account_id"]: r for r in merged["per_model"]}
    assert merged["active_subs_source"] == "subscription_expires_at"
    assert by_id[x.A]["active_subs_count"] == 5 and by_id[x.A]["arpu_cents"] == 200
    assert by_id[x.B]["active_subs_count"] == 0 and by_id[x.B]["arpu_cents"] is None, by_id[x.B]


def case_f9_f10_report_eur_reask_and_window_mismatch() -> None:
    import report_cells
    import report_recipe as rr

    eur = {"frm": x.FROM, "to": x.TO, "tz": "UTC", "ids": [x.A], "currency": "USD", "native_currency": "EUR",
           "mixed": False, "cells": [], "notes": [], "subtotals": [{"currency": "EUR", "cents": 500}],
           "names": {"creator": [[x.A, "n0"]]}}
    empty = {"frm": x.FROM, "to": x.TO, "tz": "UTC", "ids": [], "currency": "USD", "native_currency": "USD",
             "mixed": False, "cells": [], "notes": [], "subtotals": None, "names": {"creator": []}}
    skew = {**empty, "frm": "2026-10-31"}

    async def fail_reask(doc, sid, raw, headers, *, merge, **kw):
        if not merge:
            raise cell_fanout.CellDown("down on re-ask")
        return eur if sid == "s02" else empty

    async def skewed(doc, sid, raw, headers, *, merge, **kw):
        return eur if sid == "s02" else skew

    async def no_actor(_doc):
        return {}

    real_ask, real_actor = report_cells._ask, cell_fanout.actor_cookie
    cell_fanout.actor_cookie = no_actor
    try:
        report_cells._ask = fail_reask
        with _control():
            try:
                asyncio.run(report_cells.merged(RECIPE))
                raise AssertionError("expected 503 when EUR one-Creator re-ask fails")
            except rr.RecipeError as e:
                assert e.status == 503, e
        report_cells._ask = skewed
        with _control():
            p = asyncio.run(report_cells.merged(RECIPE))
        assert any("s03" in n for n in p.notes), p.notes
    finally:
        report_cells._ask, cell_fanout.actor_cookie = real_ask, real_actor


def case_f11_parts_requires_control_token_and_guards_concurrency() -> None:
    import report_recipe as rr
    with x._cell("s02", True):
        x.client.cookies.clear()
        x.client.cookies.set(x.actor_token.COOKIE, x.actor_token.mint("user", x.OWNER, ggen=1))
        r = x.client.post("/admin/reports/run", json={"recipe": RECIPE, "format": "parts"})
        assert r.status_code == 403, (r.status_code, r.text[:200])
        rr._running.add(f"s02:{x.OWNER}")
        try:
            r2 = x.client.post("/admin/reports/run", json={"recipe": RECIPE, "format": "parts"},
                               headers={"X-Cell-Internal": x.actor_token.mint_service("report_parts")})
        finally:
            rr._running.discard(f"s02:{x.OWNER}")
        assert r2.status_code == 429, (r2.status_code, r2.text[:200])


def case_f12_f13_f16_f17_fanout_guards() -> None:
    seen_timeouts: list[tuple[str, httpx.Timeout]] = []
    real_ask = cell_fanout.ask

    async def spy_ask(doc, sid, method, path, *, headers, params=None, json=None, timeout=cell_fanout.ASK_TIMEOUT):
        seen_timeouts.append((path, timeout))
        return httpx.Response(200, json={"ok": True})

    send_tool = next(t for t in td.TOOLS if t.effect == "send")
    cell_fanout.ask = spy_ask
    try:
        with _control():
            _tool("fan_chat", {"account_id": x.A, "fan_id": 7})
            asyncio.run(cell_fanout.send(
                send_tool,
                td.Request(send_tool.method, send_tool.path, {}, None, {"X-Account-Id": x.A}),
                _creds(),
            ))
    finally:
        cell_fanout.ask = real_ask
    assert seen_timeouts[0][1] == cell_fanout.ASK_TIMEOUT, seen_timeouts
    assert seen_timeouts[1][1] == cell_fanout.SEND_TIMEOUT, seen_timeouts

    bad_html = httpx.Response(200, text="<html>oops</html>")
    bad_shape = httpx.Response(200, json={"unexpected": 1})
    res = cell_fanout.merge("/admin/accounts", [("s02", bad_html), ("s03", bad_shape)])
    assert res.status_code == 503, (res.status_code, res.text)

    scopes = cell_fanout.cell_mode.scope_rows()
    for t in td.TOOLS:
        if "account_id" not in t.args.model_json_schema().get("required", ()):
            sc = (scopes.get(f"{t.method} {t.path}") or {}).get("scope")
            assert (sc in ("agency", "public", "cell_local")
                    or (t.method == "GET" and t.path in cell_fanout.MERGED)
                    or t.path == "/admin/reports/run"), (t.name, sc)

    doc = {"cells": {"s02": {"role": "data"}, "s03": {"role": "data"}},
           "accounts": {f"onlyfans:{x.A}": "s02", f"fansly:{x.A}": "s03"}}
    assert cell_fanout.owner(doc, x.A) == "s02"
    ambig = {"cells": {"s02": {"role": "data"}, "s03": {"role": "data"}},
             "accounts": {"fansly:999999999999999999": "s02", "fanvue:999999999999999999": "s03"}}
    try:
        cell_fanout.owner(ambig, "999999999999999999")
        raise AssertionError("expected CellDown on ambiguous multi-platform placement")
    except cell_fanout.CellDown:
        pass


def case_af1_af4_report_partitions_creators_and_spans_legacy_plus_modern() -> None:
    import account_health
    asyncio.run(account_health.clear_session_dead(x.B))
    def mixed(doc):
        doc["cells"]["s03"]["legacy"] = True
    with _control(), _placed(mixed):
        asked.clear()
        out = _tool("report_run", {"recipe": {**RECIPE, "creators": [x.A, x.B]}})
    assert sorted(out["data_only"]["rows"]) == sorted([["n0", 10.0], ["n1", 20.0]]), (out, asked)


def case_af2_fanout_enforces_control_grants_before_dispatch_and_on_merge() -> None:
    utok = x.auth._request_user.set(x.auth.AuthedUser(x.OWNER, "owner", frozenset({x.A}), False))
    try:
        with _control():
            asked.clear()
            r = asyncio.run(cell_fanout.send(
                next(t for t in td.TOOLS if t.name == "fan_chat"),
                td.Request("GET", "/admin/chats/7/messages", {"account_id": x.B}, None, {"X-Account-Id": x.B}),
                _creds(),
            ))
        assert r.status_code == 403 and asked == [], (r.status_code, asked)
    finally:
        x.auth._request_user.reset(utok)
    res = cell_fanout.merge(
        "/admin/accounts",
        [("s02", httpx.Response(200, json={"accounts": [{"id": x.A}, {"id": x.B}], "watchers": []}))],
        allowed=frozenset({x.A}),
    ).json()
    assert [a["id"] for a in res["accounts"]] == [x.A], res


def case_af8_af9_send_carries_op_id_and_post_connect_write_is_uncertain() -> None:
    import ultra_decide as ud
    write_tool = next(t for t in td.TOOLS if t.effect == "write" and t.name == "of_folder_create")
    real_ask = cell_fanout.ask
    async def timeout_ask(*a, **kw):
        raise httpx.ReadTimeout("slow")
    async def conn_ask(*a, **kw):
        raise httpx.ConnectError("down")
    try:
        cell_fanout.ask = timeout_ask
        with _control():
            r_unc = asyncio.run(cell_fanout.send(
                write_tool, td.Request("POST", write_tool.path, {}, {"name": "x"}, {"X-Account-Id": x.A}), _creds()))
        assert ud.outcome("write", td.shape_result(write_tool, r_unc.status_code, r_unc.json())) == "uncertain", r_unc.json()
        cell_fanout.ask = conn_ask
        with _control():
            r_fail = asyncio.run(cell_fanout.send(
                write_tool, td.Request("POST", write_tool.path, {}, {"name": "x"}, {"X-Account-Id": x.A}), _creds()))
        assert ud.outcome("write", td.shape_result(write_tool, r_fail.status_code, r_fail.json())) == "failed", r_fail.json()
    finally:
        cell_fanout.ask = real_ask

    seen_headers: list[dict[str, str]] = []
    send_tool = next(t for t in td.TOOLS if t.name == "post_create")
    real_send, real_plan = toolbox._send, toolbox._plan_send
    async def cap_send(t, req, creds):
        seen_headers.append(dict(req.headers))
        return 200, {"id": 1}
    async def allow_plan(*a, **kw):
        return True
    toolbox._send, toolbox._plan_send = cap_send, allow_plan
    try:
        asyncio.run(toolbox.call(send_tool, {"account_id": x.A, "text": "hi"}, _creds(),
                                 plan_step="p1:s1", plan_owner=x.OWNER))
    finally:
        toolbox._send, toolbox._plan_send = real_send, real_plan
    assert seen_headers and seen_headers[0].get("X-Op-Id") == "ultra:p1:s1", seen_headers


if __name__ == "__main__":
    _harness.run()
