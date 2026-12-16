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
            with x._cell(self.sid, True):
                inner = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
                r = await inner.handle_async_request(request)
                body = await r.aread()
                hdrs = [(k, v) for k, v in r.headers.multi_items() if k not in ("content-encoding", "content-length")]
                return httpx.Response(r.status_code, headers=hdrs, content=body)
        async with _locks.setdefault(id(asyncio.get_running_loop()), asyncio.Lock()):
            return await asyncio.create_task(go(), context=contextvars.Context())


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


def case_18_bearer_to_legacy_cell_reads_as_actor_writes_refused() -> None:
    tok = _bearer()

    def old(doc):
        doc["cells"]["s03"]["legacy"] = True
    with _control(), _placed(old):
        asked.clear()
        heard.clear()
        got = _mcp(tok, "creators_list", {})["structuredContent"]
        to03 = [h for sid, h in heard if sid == "s03"]
        to02 = [h for sid, h in heard if sid == "s02"]
        asked.clear()
        wrote = _mcp(tok, "of_folder_create", {"account_id": x.B, "name": "Legacy"})
    assert "accounts" in got and _ids(got["accounts"], "id") == sorted([x.A, x.B]), (got, asked)
    assert to02 and not any(h.get("authorization") for h in to02), to02
    assert to03 and not any(h.get("authorization") for h in to03), to03
    claims, why = x.actor_token.verify(to03[0]["cookie"].split("=", 1)[1])
    assert claims is not None and claims.accounts == frozenset({x.B}), (claims, why)
    assert asked == [] and "legacy_cell_token_write" in json.dumps(wrote), (asked, wrote)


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


if __name__ == "__main__":
    _harness.run()
