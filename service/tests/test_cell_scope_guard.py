from __future__ import annotations

import _harness

import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

_harness.bootstrap()

OWNED, STRAY, UNREGISTERED = "900539700124344320", "900539700124344321", "900539700124344322"
_placement = Path(tempfile.mkdtemp()) / "placement.json"
_placement.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-26T10:00:00Z", "by": "fleet.py",
    "min_cell_proto": 1,
    "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
              "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"}},
    "accounts": {f"onlyfans:{OWNED}": "s02", f"onlyfans:{UNREGISTERED}": "s02"}}))
os.environ.update({"OI_CELL_MAP": str(_placement), "OI_CELL_ID": "s02", "OI_CELL_ROLE": "data",
                   "OI_ACCOUNTS": f"onlyfans:{OWNED},onlyfans:{UNREGISTERED}", "OI_EPOCH": "1",
                   "ALLOW_ANONYMOUS_ADMIN": "1"})

from types import SimpleNamespace  # noqa: E402
from unittest.mock import Mock  # noqa: E402

from pytest import MonkeyPatch  # noqa: E402

import proxies as proxy_registry  # noqa: E402
import accounts as account_registry  # noqa: E402
import cell_mode  # noqa: E402
import leak_tracker  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Action, Chat  # noqa: E402

client = _harness.make_client()
import server  # noqa: E402
import auth  # noqa: E402
import fansly_backend  # noqa: E402
import privacy_backend  # noqa: E402
import accounts_admin_api  # noqa: E402
import employees  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cell_scope_scan as scan  # noqa: E402

account_registry.list_accounts = lambda include_watchers=False: [
    {"id": a, "platform": "onlyfans", "has_session": True} for a in (OWNED, STRAY)]
account_registry.translate_on = lambda account_id: account_id == OWNED
accounts_admin_api._get_request_user = lambda: SimpleNamespace(user_id="u1", account_ids={OWNED, STRAY})
_DOC = json.loads(scan.SCOPE.read_text())


def _error(r) -> str | None:
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail.get("error") if isinstance(detail, dict) else None


def case_live_routes_equal_json_rows():
    from fastapi.routing import APIRoute
    live = {f"{m} {r.path}" for r in server.app.routes if isinstance(r, APIRoute) for m in r.methods}
    rows = {k for k, v in _DOC["routes"].items() if "cells" in v["hint"].get("profiles", ["cells"])}
    assert live == rows, {"no row": sorted(live - rows)[:10], "row, no route": sorted(rows - live)[:10]}
    assert not [r for r in server.app.routes if not isinstance(r, APIRoute)], "docs/mounts serve unguarded"


def case_route_without_a_row_is_refused():
    server.app.add_api_route("/api/of/__cell_scope_no_row", lambda: {"ok": True}, methods=["GET"])
    r = client.get("/api/of/__cell_scope_no_row")
    assert r.status_code == 403 and _error(r) == "cell_scope_closed", (r.status_code, r.text[:300])
    assert r.json()["detail"]["route"] == "GET /api/of/__cell_scope_no_row"


def case_closed_row_and_untagged_fanin_are_refused():
    closed = [k for k, v in _DOC["routes"].items() if v["scope"] == "closed" and k.startswith("GET /admin/")]
    fanin = [k for k, v in _DOC["routes"].items()
             if v["scope"] == "fanin" and k not in cell_mode.FANIN and v["partial"] != "fail"]
    assert "GET /admin/login/remote/queue" in closed, closed
    r = client.get("/admin/login/remote/queue")
    assert r.status_code == 403 and _error(r) == "cell_scope_closed", (r.status_code, r.text[:300])
    assert fanin == [], fanin
    route = "POST /api/of/__cell_scope_untagged_fanin"
    server.app.add_api_route("/api/of/__cell_scope_untagged_fanin", lambda: {"ok": True}, methods=["POST"])
    orig = cell_mode.scope_rows()
    with MonkeyPatch.context() as mp:
        mp.setattr(cell_mode, "scope_rows", lambda: {
            **orig, route: {"scope": "fanin", "key": "body", "auth": "session", "partial": "mark"},
        })
        r = client.post("/api/of/__cell_scope_untagged_fanin", json={})
    assert r.status_code == 403 and _error(r) == "cell_scope_closed", (r.status_code, r.text[:300])
    assert r.json()["detail"]["route"] == route
    assert sorted(k for k, v in _DOC["routes"].items() if v["scope"] == "fanin" and k in cell_mode.FANIN) == sorted(
        cell_mode.FANIN), "each Phase 01 fan-in has a fanin row"


def case_fanvue_oauth_rejects_unknown_links_on_cells():
    r = client.get("/admin/fanvue/oauth/callback", params={"state": "s02.unknown", "code": "c"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/creators?fanvue_link_error=expired"
    r = client.get("/admin/fanvue/link/s02.unknown")
    assert r.status_code == 404, r.text


def case_proxy_delete_routes_to_explicit_cell():
    registry = proxy_registry.REGISTRY_PATH
    proxy_registry.REGISTRY_PATH = _placement.parent / "proxies.json"
    try:
        path = "/admin/proxies/w42-missing-proxy"
        r = client.delete(path)
        assert r.status_code == 403 and _error(r) == "cell_scope_target_required", r.text[:300]
        r = client.delete(path, params={"cell": "s02"}, headers={"X-Cell-Expect": "s02.1"})
        assert r.status_code == 403 and _error(r) == "cell_scope_target_required", r.text[:300]
        r = client.delete(path, headers={"X-Cell-Id": "s02", "X-Cell-Expect": "s02.1"})
        assert r.status_code == 404, (r.status_code, r.text[:300])
    finally:
        proxy_registry.REGISTRY_PATH = registry


def case_img_routes_by_its_creator():
    u = "https://example.invalid/a.jpg"
    r = client.get("/img", params={"u": u, "account_id": OWNED})
    assert r.status_code == 400 and r.json()["detail"] == "host not allowed", (r.status_code, r.text[:300])
    r = client.get("/img", params={"u": u, "account_id": STRAY})
    assert r.status_code == 409 and _error(r) == "not_owner", (r.status_code, r.text[:300])
    for query_id, header_id in ((OWNED, STRAY), (STRAY, OWNED)):
        r = client.get("/img", params={"u": u, "account_id": query_id}, headers={"X-Account-Id": header_id})
        assert r.status_code == 400 and _error(r) == "account_conflict", (r.status_code, r.text[:300])


def case_small_tools_route_by_their_creator():
    for path, kw in (("/admin/translate", {"json": {"texts": []}}),
                     ("/admin/vault/cache/invalidate", {}),
                     ("/admin/full-ai/prepare-content", {"json": {"account_id": STRAY}}),
                     ("/admin/vault-ai/standard-folders/sync", {"json": {"account_id": STRAY}})):
        r = client.post(path, headers={"X-Account-Id": STRAY}, **kw)
        assert r.status_code == 409 and _error(r) == "not_owner", (path, r.status_code, r.text[:300])
    for params in ({}, {"account_id": OWNED}, {"accounts": OWNED}):
        r = client.post("/admin/translate", params=params, json={"texts": []})
        assert r.status_code == 403 and _error(r) == "cell_scope_creator_required", r.text[:300]
    r = client.post("/admin/translate", headers={"X-Account-Id": OWNED}, json={"texts": []})
    assert r.status_code == 200, r.text[:300]


def case_docs_are_off_in_cell_mode():
    for path in ("/docs", "/openapi.json", "/redoc"):
        assert client.get(path).status_code == 404, path


async def _seed_chats() -> None:
    async with get_session() as s:
        for aid in (OWNED, STRAY):
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid))
        await s.flush()
        for aid, fan in ((OWNED, 11), (STRAY, 12)):
            if await s.get(Chat, (aid, fan)) is None:
                s.add(Chat(account_id=aid, fan_id=fan, last_message_id=fan, last_message_at=datetime(2026, 11, 26),
                           last_message_preview="hi", unread_count=1))


def _tags(row: dict, ok: bool = True) -> None:
    assert row["platform"] == "onlyfans" and row["account_id"] == OWNED and row["ok"] is ok, row
    assert isinstance(row["as_of"], int) and row["as_of"] > 1_700_000_000_000, row


async def case_the_three_fanin_reads_tag_rows_and_name_missing_accounts():
    await _seed_chats()
    r = client.get("/admin/accounts")
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert [a["id"] for a in body["accounts"]] == [OWNED], body["accounts"]
    _tags(body["accounts"][0])
    assert body["partial"] == [f"onlyfans:{UNREGISTERED}"], body["partial"]

    r = client.get("/admin/chats/recent?limit=10")
    body = r.json()
    assert r.status_code == 200 and [c["__accountId"] for c in body["list"]] == [OWNED], body
    _tags(body["list"][0])
    assert body["partial"] == [f"onlyfans:{UNREGISTERED}"], body["partial"]
    r = client.get(f"/admin/chats/recent?account_id={OWNED}")
    assert r.json()["partial"] == [], r.json()

    r = client.get(f"/admin/screens/inbox?accounts={OWNED},{UNREGISTERED}&deadline_ms=0")
    body = r.json()
    assert r.status_code == 200, r.text[:300]
    per = [a for a in body["answers"] if a.get("accountId")]
    assert per and {a["account_id"] for a in per} == {OWNED, UNREGISTERED}, per
    assert all(a["ok"] is ("status" not in a) for a in per), per
    head = [a for a in body["answers"] if a.get("read") == "accounts"]
    assert head and [x["id"] for x in head[0]["body"]["accounts"]] == [OWNED], head
    assert f"onlyfans:{UNREGISTERED}" in body["partial"], body["partial"]


async def case_inbox_etag_follows_the_fanin_rewrite():
    import shared_refresher
    await _seed_chats()
    url = f"/admin/screens/inbox?accounts={OWNED}"
    with MonkeyPatch.context() as mp:
        mp.setattr(shared_refresher, "ENABLED", False)
        first = client.get(url)
        tag = first.headers.get("etag")
        assert first.status_code == 200 and tag and first.json()["partial"] == [f"onlyfans:{OWNED}"], first.text[:300]
        again = client.get(url, headers={"If-None-Match": tag})
        assert again.status_code == 304 and again.headers.get("etag") == tag, (again.status_code, again.headers)
        mp.setattr(auth, "require_actor_account_ids", frozenset)
        moved = client.get(url, headers={"If-None-Match": tag})
    assert moved.status_code == 200 and moved.json()["partial"] == [], (moved.status_code, moved.text[:300])
    assert moved.headers.get("etag") not in (None, tag), moved.headers


def case_agency_write_on_data_cell_refused_control_allowed():
    assert _DOC["routes"]["POST /admin/shifts"]["scope"] == "agency" == _DOC["routes"]["GET /auth/me"]["scope"]
    path = "/admin/shifts"
    r = client.post(path, json={})
    assert r.status_code == 403 and _error(r) == "agency_write_on_data_cell", (r.status_code, r.text[:300])
    assert _error(client.get("/auth/me")) is None, "agency reads stay open on a data cell"
    os.environ["OI_CELL_ROLE"] = "control"
    try:
        assert _error(client.post(path, json={})) not in ("agency_write_on_data_cell", "cell_scope_closed")
    finally:
        os.environ["OI_CELL_ROLE"] = "data"


async def case_control_answers_audit_for_a_creator_it_does_not_hold():
    assert _DOC["routes"]["GET /admin/audit"]["scope"] == "model"
    async with get_session() as s:
        s.add(Action(account_id=STRAY, action="clock.in", target_type="clock_event", target_id="1"))
    path = f"/admin/audit?account_id={STRAY}"
    r = client.get(path)
    assert r.status_code == 409 and _error(r) == "not_owner", "a data Cell still answers only its own Creators"
    os.environ["OI_CELL_ROLE"] = "control"
    try:
        r = client.get(path)
        assert r.status_code == 200 and [a["action"] for a in r.json()["actions"]] == ["clock.in"], r.text[:300]
        assert _error(client.get(f"/admin/automation-rules?account_id={STRAY}")) == "not_owner"
        with MonkeyPatch.context() as mp:
            mp.setattr(employees, "get_request_user", lambda: SimpleNamespace(id="u1", is_admin=False, account_ids={OWNED}))
            assert client.get(path).json()["actions"] == [], "Control keeps the agency's own Creator scope"
    finally:
        os.environ["OI_CELL_ROLE"] = "data"


def case_agency_jobs_tick_only_on_control():
    agency = [k for k, v in _DOC["jobs"].items() if v["scope"] == "agency"]
    assert agency == ["clock-in-missed", "leak-watch-sync", "leak-watch-tombstones", "public-link-backfill"], agency
    assert not cell_mode.runs_job("clock-in-missed") and cell_mode.runs_job("pump-supervisor")
    assert not cell_mode.runs_job("no-such-job"), "a job without a Cell scope row must not run"
    os.environ["OI_CELL_ROLE"] = "control"
    try:
        assert cell_mode.runs_job("clock-in-missed")
    finally:
        os.environ["OI_CELL_ROLE"] = "data"
    src = Path(server.__file__).read_text()
    at = src.index('first_after_s=60), "clock-in-missed")')
    assert 'cell_mode.runs_job("clock-in-missed")' in src[max(0, at - 300):at], "clock-in tick not gated"
    os.environ["LEAK_TRACKER_URL"] = "https://tracker.example.test"
    try:
        assert not leak_tracker.jobs_on(), "the Leak watch sync never starts in a Cell"
    finally:
        os.environ.pop("LEAK_TRACKER_URL")
    for job in ("leak-watch-sync", "leak-watch-tombstones"):
        at = src.index(f'"{job}")')
        assert "leak_tracker.jobs_on()" in src[max(0, at - 400):at], f"{job} not gated"


def case_pasted_session_scope_is_single_creator():
    with tempfile.TemporaryDirectory() as tmp, MonkeyPatch.context() as monkeypatch:
        placement = json.loads(_placement.read_text())
        placement["intake"] = "s02"
        placement["accounts"]["fansly:1234567"] = "s02"
        placement["accounts"]["privacy:7654321"] = "s02"
        path = Path(tmp) / "placement.json"
        path.write_text(json.dumps(placement))
        monkeypatch.setenv("OI_CELL_MAP", str(path))
        monkeypatch.setenv("OI_CELL_INSTANCE", "b1:fixture")
        monkeypatch.setenv("OI_ACCOUNTS", os.environ["OI_ACCOUNTS"] + ",fansly:1234567,privacy:7654321")
        monkeypatch.setattr(auth, "_actor_account_ids", lambda: frozenset({OWNED, "1234567", "7654321"}))
        monkeypatch.setattr(proxy_registry, "require_proxy", Mock())
        monkeypatch.setattr(privacy_backend, "creator_id", lambda _: "7654321")
        monkeypatch.setattr(accounts_admin_api, "post_bootstrap_hooks", Mock())
        monkeypatch.setattr(fansly_backend, "prove", Mock(side_effect=lambda s: ({"id": s["accountId"]}, s)))
        monkeypatch.setattr(privacy_backend, "prove", Mock(side_effect=lambda s: ({"id": privacy_backend.creator_id(s)}, s)))
        for backend in (fansly_backend, privacy_backend):
            monkeypatch.setattr(backend, "save", Mock())

        def post(platform, aid, header=None):
            return client.post(f"/admin/session/{platform}",
                               json={"accountId": aid, "token": "inert-fixture", "user_agent": "fixture"},
                               headers={"X-Account-Id": header} if header else {})

        for platform, placed in (("fansly", "1234567"), ("privacy", "7654321")):
            for header in (None, placed):
                response = post(platform, placed, header)
                assert response.status_code == 200 and response.json()["account_id"] == placed, response.text
            if platform == "privacy":
                monkeypatch.setattr(privacy_backend, "creator_id", lambda _: "1111111")
            response = post(platform, "1111111", "1111111")
            assert response.status_code == 200 and response.json()["account_id"] == "1111111", response.text
            assert _error(post(platform, placed, "1111111")) == "account_conflict"
            assert _error(post(platform, OWNED, OWNED)) == "platform_collision"
            assert _DOC["routes"][f"POST /admin/session/{platform}"]["scope"] == "model"

        monkeypatch.setenv("OI_CELL_ID", "s01")
        wrong_cell = post("fansly", "1234567")
        assert wrong_cell.status_code == 409 and _error(wrong_cell) == "not_owner"
        monkeypatch.setenv("OI_CELL_ID", "s02")
        monkeypatch.setattr(auth, "_actor_account_ids", frozenset)
        denied = post("fansly", "1234567")
        assert denied.status_code == 403
        monkeypatch.delenv("ALLOW_ANONYMOUS_ADMIN")
        anonymous = post("fansly", "1234567")
        assert anonymous.status_code == 401
        for backend in (fansly_backend, privacy_backend):
            assert backend.prove.call_count == backend.save.call_count == 3


async def case_nudge_bulk_enforces_cell_ownership():
    await _seed_chats()
    for ids in ([STRAY], [OWNED, STRAY]):
        r = client.put("/admin/nudge-config/bulk", json={"account_ids": ids, "config": {"enabled": False}})
        assert r.status_code == 409 and _error(r) == "not_owner", (ids, r.status_code, r.text[:300])
    r = client.put("/admin/nudge-config/bulk", json={"account_ids": [OWNED], "config": {"enabled": False}})
    assert r.status_code == 200, (r.status_code, r.text[:300])
    body = r.json()
    assert body["count"] == 1 and [a["account_id"] for a in body["applied"]] == [OWNED], body


_harness.run()
