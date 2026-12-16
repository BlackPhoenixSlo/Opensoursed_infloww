#!/usr/bin/env python3
import _harness  # MUST be first: binds temp DB

_harness.bootstrap()
_harness.reports_see_db_accounts()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import select  # noqa: E402

from fastapi import Request  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import client_addr  # noqa: E402
import report_files  # noqa: E402
import server  # noqa: E402
import toolbox  # noqa: E402
import toolbox_decide as td  # noqa: E402
import vault_jev_rules  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Transaction, VaultItem  # noqa: E402

IDS = fx.seed_two_agencies()
CA, CB = IDS["creator_a"], IDS["creator_b"]


async def _seed() -> None:
    async with get_session() as s:
        for aid, cents in ((CA, 1000), (CB, 700)):
            s.add(Transaction(account_id=aid, fan_id=11, kind="tip", amount_cents=cents,
                              occurred_at=datetime.utcnow() - timedelta(days=1),
                              status="cleared", currency="USD", source="ledger"))
asyncio.run(_seed())
for _aid, _nick in ((CA, "creator_a"), (CB, "creator_b")):
    account_registry.save_meta(_aid, {"id": _aid, "nickname": _nick})

A = fx.login_owner("agency_a_owner")
B = fx.login_owner("agency_b_owner")


TOK_A, TOK_B = fx.mint_token(A), fx.mint_token(B)
CREDS_A = toolbox.Creds(authorization=f"Bearer {TOK_A}")
BY_NAME = {t.name: t for t in td.TOOLS}
CREDS_B = toolbox.Creds(authorization=f"Bearer {TOK_B}")
WEEK = {"preset": "last_7_days"}


def _call(tool, args=None, creds=CREDS_A):
    t = BY_NAME[tool] if isinstance(tool, str) else tool
    return asyncio.run(toolbox.call(t, args or {}, creds))


def _status(out) -> int:
    return out["error"]["status"] if "error" in out else 200


async def _whoami(request: Request):
    u = auth.get_request_user()
    return {"user": u.username if u else None}


async def _addr(request: Request):
    return {"addr": str(client_addr.client_address(request))}


WHOAMI = td.Tool("zz_whoami", "test", "GET", "/admin/zz-toolbox/whoami", td.NoArgs, "read", open=td.Open("/creators"))
ADDR = td.Tool("zz_addr", "test", "GET", "/admin/zz-toolbox/addr", td.NoArgs, "read")


async def _outer(request: Request):
    who = request.query_params["inner"]
    creds = {"a": CREDS_A, "none": toolbox.Creds(), "self": toolbox.Creds.from_request(request)}[who]
    before = auth.get_request_user().username
    inner = await toolbox.call(WHOAMI, {}, creds)
    return {"before": before, "inner": inner, "after": auth.get_request_user().username}


@contextlib.contextmanager
def _allowed(*tools):
    saved = td.TOOLS
    td.TOOLS = saved + tools
    try:
        yield
    finally:
        td.TOOLS = saved


for _p, _fn in (("/admin/zz-toolbox/whoami", _whoami), ("/admin/zz-toolbox/addr", _addr),
                ("/admin/zz-toolbox/outer", _outer)):
    server.app.add_api_route(_p, _fn, methods=["GET"])


def case_identity_isolated_both_ways() -> None:
    with _allowed(WHOAMI):
        for inner, want in (("a", {"user": "agency_a_owner"}), ("self", {"user": "agency_b_owner"})):
            r = B.get("/admin/zz-toolbox/outer", params={"inner": inner})
            assert r.status_code == 200, r.text
            j = r.json()
            assert j["before"] == j["after"] == "agency_b_owner", j
            assert {k: v for k, v in j["inner"].items() if k != "open_url"} == want, j
    j = B.get("/admin/zz-toolbox/outer", params={"inner": "none"}).json()
    assert j["inner"]["error"]["status"] == 401 and j["after"] == "agency_b_owner", j


def _a_page() -> str:
    r = A.post("/admin/bio-pages", json={"username": f"a_page_{len(_PAGES)}", "display_name": "A"})
    assert r.status_code == 201, r.text
    _PAGES.append(r.json()["profile"]["id"])
    return _PAGES[-1]


_PAGES: list[str] = []


def case_every_tool_runs_as_owner() -> None:
    args = {"creators_list": {}, "stats_per_model": {"account_id": CA}, "vault_search": {"account_id": CA},
            "of_folders_list": {"account_id": CA}, "describe_all_status": {"account_id": CA},
            "describe_all_plan": {"account_id": CA}, "automation_kinds": {}, "automation_rules_list": {"account_id": CA}, "bio_pages_list": {},
            "report_catalogue": {}, "report_run": {"recipe": {"dataset": "sales", "window": WEEK}},
            "sync_health": {}, "fan_chat": {"account_id": CA, "fan_id": 4242}, "bot_decisions": {"account_id": CA},
            "bot_health": {"account_id": CA},
            "report_file": {"recipe": {"dataset": "sales", "window": WEEK}}, "bio_page_get": {"pid": _a_page()}}
    reads = {n for n, t in BY_NAME.items() if t.effect == "read"}
    assert set(args) == reads, reads ^ set(args)
    for name, a in args.items():
        out = _call(name, a)
        assert "error" not in out, (name, out)
        assert out["open_url"] and out["open_url"].startswith("/"), (name, out)
    ids = [c["id"] for c in _call("creators_list")["accounts"]]
    assert ids == [CA], ids
    rows = _call("report_run", args["report_run"])
    assert rows["data_only"]["rows"] and rows["row_count"] == 1 and rows["truncated"] is False, rows


def case_cross_agency_refused() -> None:
    for name in ("stats_per_model", "vault_search", "of_folders_list", "describe_all_status",
                 "describe_all_plan", "automation_rules_list"):
        for aid in (CB, "1999999"):
            out = _call(name, {"account_id": aid})
            assert _status(out) in (403, 404), (name, aid, out)
    for name in ("report_run", "report_file"):
        for who in (CB, "creator_b"):
            out = _call(name, {"recipe": {"dataset": "sales", "window": WEEK, "creators": [who]}})
            assert _status(out) == 400 and "creators" in out["error"]["detail"]["errors"], (name, who, out)
    assert CB not in str(_call("creators_list")) and CB not in str(_call("bio_pages_list"))
    assert CB not in str(_call("stats_per_model")) and CB not in str(_call("automation_rules_list"))
    sales = _call("report_run", {"recipe": {"dataset": "sales", "window": WEEK, "metrics": ["gross"]}})
    assert "creator_b" not in str(sales) and "creator_a" in str(sales), sales
    assert _status(_call("vault_search", {"account_id": CA}, CREDS_B)) == 403
    assert [c["id"] for c in _call("creators_list", {}, CREDS_B)["accounts"]] == [CB]


def _jev(lane5="free", **kw):
    return {"_jev": {"v": vault_jev_rules.VERSION, "status": "ok", "lane5": lane5, "state": {},
                     "breasts_bare": "n", "crotch_bare": "n", "penetration": "n", "tags": {"toy_any": "n"}, **kw}}


_FLAGS_CLEAN = {"underwear_visible": True, "vulva_vis": "covered", "breasts_vis": "covered", "anus_vis": "not_in_frame"}


def case_not_nude() -> None:
    clip = {"kind": "video", "vv": vault_jev_rules.VIDEO_VERSION, "frames": []}
    rows = {
        8801: ("photo", _jev(), True),
        8802: ("video", _jev(**clip), True),
        8803: ("photo", _jev("$10"), False),
        8804: ("photo", _jev("review"), False),
        8805: ("photo", _jev(tags={"toy_any": "y"}), False),
        8806: ("photo", _jev(v="v7"), False),
        8807: ("photo", _jev(status="failed"), False),
        8808: ("video", _jev(kind="video", vv="old", frames=[]), False),
        8809: ("photo", {"description": "x"}, False),
        8810: ("photo", None, False),
        8811: ("photo", _jev(crotch_bare="unsure"), False),
        8812: ("photo", {**_jev(), "breasts_vis": "bare"}, False),
        8813: ("photo", {**_jev(), "breasts_vis": "covered", "vulva_vis": "not_in_frame"}, True),
        8814: ("photo", {**_jev(), **_FLAGS_CLEAN, "clothing_state": "fully_nude"}, False),
        8815: ("photo", {**_jev(), "_settled": ["dressed_but_bare"]}, False),
        8816: ("photo", {**_jev(), **_FLAGS_CLEAN, "clothing_state": "lingerie_on"}, True),
    }

    async def seed() -> None:
        now = datetime.utcnow()
        async with get_session() as s:
            for mid, (kind, ai, _) in rows.items():
                s.add(VaultItem(account_id=CA, media_id=mid, kind=kind, raw_json=json.dumps({"id": mid}),
                                created_at=now, updated_at=now, last_seen_run_id=1, search_text="nudetest",
                                tags="[]", of_folder_ids="[]", ai_fields_json=json.dumps(ai) if ai else None))
    asyncio.run(seed())
    got = {r["id"] for r in _call("vault_search", {"account_id": CA, "query": "nudetest", "not_nude": True})["data_only"]["list"]}
    assert got == {m for m, (_, _, ok) in rows.items() if ok}, got
    short = _call("vault_search", {"account_id": CA, "query": "nudetest", "not_nude": True, "limit": 2})["data_only"]
    assert [r["id"] for r in short["list"]] == [8816] and short["hasMore"] is True, short
    every = {r["id"] for r in _call("vault_search", {"account_id": CA, "query": "nudetest"})["data_only"]["list"]}
    assert every == set(rows), every


def case_current_sql() -> None:
    clip = {"kind": "video", "vv": vault_jev_rules.VIDEO_VERSION, "frames": []}
    blobs = [_jev(), _jev("$10"), _jev(**clip), _jev(v="v7"), _jev(status="failed"), _jev(kind="video"),
             _jev(kind="video", vv="old", frames=[]), _jev(kind="video", vv=vault_jev_rules.VIDEO_VERSION),
             _jev(state=None), _jev(state=[]), {"_jev": {k: v for k, v in _jev()["_jev"].items() if k != "lane5"}},
             {"_jev": "ok"}, {"description": "_jev"}, None, "{not json \"_jev\""]
    rows = {8820 + i: b for i, b in enumerate(blobs)}

    async def run() -> set[int]:
        now = datetime.utcnow()
        async with get_session() as s:
            for mid, b in rows.items():
                s.add(VaultItem(account_id=CA, media_id=mid, kind="photo", raw_json="{}", created_at=now,
                                updated_at=now, last_seen_run_id=1, search_text="jevcur", tags="[]",
                                of_folder_ids="[]", ai_fields_json=b if isinstance(b, str) or b is None
                                else json.dumps(b)))
        async with get_session() as s:
            return set((await s.execute(select(VaultItem.media_id).where(
                VaultItem.media_id.in_(rows), vault_jev_rules.current_sql(VaultItem.ai_fields_json)))).scalars())
    want = {m for m, b in rows.items() if isinstance(b, dict) and vault_jev_rules.current(b)}
    assert want == {8820, 8821, 8822}, want
    assert asyncio.run(run()) == want


def _spy_send():
    sent = []
    real = toolbox._send

    async def spy(t, req, creds):
        sent.append(req)
        return await real(t, req, creds)
    toolbox._send = spy
    return sent, real


def case_args_refused() -> None:
    sent, real = _spy_send()
    try:
        for name, a, field in (("creators_list", {"x": 1}, "x"), ("vault_search", {}, "account_id"),
                               ("vault_search", {"account_id": CA, "limit": 31}, "limit"),
                               ("report_file", {"recipe": {}, "format": "pdf"}, "format")):
            out = _call(name, a)
            assert out["error"]["status"] == 422 and field in out["error"]["detail"]["errors"], (name, out)
    finally:
        toolbox._send = real
    assert sent == [], sent


def case_send_refused() -> None:
    send = td.Tool("zz_send", "test", "POST", "/admin/reports/run", td.ReportArgs, "send",
                   model_text=("recipe",), text_kind="mass")
    sent, real = _spy_send()
    try:
        out = _call(send, {"recipe": {"dataset": "sales", "window": WEEK}})
    finally:
        toolbox._send = real
    assert out["error"] == {"status": 403, "detail": toolbox.SEND_REFUSED} and sent == [], out


def case_shaping_limits() -> None:
    keep = BY_NAME["vault_search"]
    lst = td.Tool("t", "t", "GET", "/x", td.NoArgs, "read", shape=td.Shape(rows="items"))
    out = td.shape_result(lst, 200, {"items": [{"n": i} for i in range(120)]})
    assert len(out["items"]) == 50 and out["row_count"] == 120 and out["truncated"] is True, out
    out = td.shape_result(lst, 200, {"items": [{"n": 1}]})
    assert out["row_count"] == 1 and out["truncated"] is False
    rep = BY_NAME["report_run"]
    out = td.shape_result(rep, 200, {"rows": [[i] for i in range(250)], "row_count": 900, "truncated": True})
    assert len(out["data_only"]["rows"]) == 200 and out["row_count"] == 900 and out["truncated"] is True
    assert "row_count" not in out["data_only"], out.keys()
    out = td.shape_result(lst, 200, {"items": [{"s": "x" * 600}], "note": "y" * 900})
    assert out["items"][0]["s"] == "x" * 500 + "…" and len(out["note"]) == 501, out
    assert out["truncated"] is True and out["row_count"] == 1, out
    one = td.Tool("o", "o", "GET", "/x", td.NoArgs, "read")
    out = td.shape_result(one, 200, {"a": {"b": ["z" * 501]}})
    assert out["a"]["b"][0] == "z" * 500 + "…" and out["truncated"] is True, out
    assert "truncated" not in td.shape_result(one, 200, {"a": "z" * 500}), "nothing cut, nothing claimed"
    out = td.shape_result(keep, 200, {"list": [{"id": 1}], "hasMore": True})
    assert out["truncated"] is True and out["row_count"] == 1, out
    assert td.shape_result(keep, 200, {"list": [{"id": 1}], "hasMore": False})["truncated"] is False
    out = td.shape_result(lst, 200, {"items": [{"s": "x" * 499, "t": "z" * 499} for _ in range(50)]})
    assert td._size(out) <= td.MAX_CHARS + 100 and len(out["items"]) < 50 and out["truncated"] is True
    big = td.Tool("b", "b", "GET", "/x", td.NoArgs, "read")
    out = td.shape_result(big, 200, {f"k{i}": "x" * 400 for i in range(100)})
    assert out["error"]["status"] == 413, out
    out = td.shape_result(keep, 200, {"list": [{"id": 1, "secret": 2, "_ai": {"tags": ["a"], "x": 1}}]})
    assert out["data_only"]["list"] == [{"id": 1, "_ai": {"tags": ["a"]}}], out
    assert td.shape_result(lst, 403, {"detail": "not your account"}) == \
        {"error": {"status": 403, "detail": "not your account"}}
    assert td.shape_result(lst, 500, "") == {"error": {"status": 500, "detail": "request failed"}}
    assert td.shape_result(lst, 400, {"detail": "bad", "errors": {"a": "b"}})["error"]["detail"] == \
        {"detail": "bad", "errors": {"a": "b"}}
    chat = BY_NAME["fan_chat"]
    msgs = [{"at": f"2026-12-14T10:00:{i:02d}Z", "id": 100 + i, "from": "fan", "text": "w" * 499} for i in range(60)]
    shaped = td.shape_result(chat, 200, {"messages": msgs, "hasMore": False, "older_before": None})
    kept = shaped["data_only"]["messages"]
    assert kept and kept[-1]["id"] == 159 and kept[0]["id"] > 100, (kept[0], kept[-1])
    assert shaped["truncated"] is True and shaped["data_only"]["hasMore"] is True
    assert shaped["data_only"]["older_before"] == f"{kept[0]['at']}|{kept[0]['id']}"


def case_open_url_host() -> None:
    os.environ.pop("APP_PUBLIC_URL", None)
    fwd = toolbox.Creds(authorization=f"Bearer {TOK_A}", forwarded_host="app.example.com", forwarded_proto="https")
    assert _call("creators_list", {}, fwd)["open_url"] == "https://app.example.com/creators"
    assert _call("creators_list")["open_url"] == "/creators"
    out = _call("report_run", {"recipe": {"dataset": "fan_spend", "window": WEEK}}, fwd)
    assert out["open_url"] == "https://app.example.com/analytics/fan-reports", out["open_url"]
    for bad in ("evil.com/x", "a b", "@evil.com"):
        c = toolbox.Creds(authorization=f"Bearer {TOK_A}", forwarded_host=bad)
        assert _call("creators_list", {}, c)["open_url"] == "/creators", bad
    os.environ["APP_PUBLIC_URL"] = "https://agency.example.org/"
    try:
        assert _call("creators_list", {}, fwd)["open_url"] == "https://agency.example.org/creators"
    finally:
        os.environ.pop("APP_PUBLIC_URL")
    r = B.get("/admin/zz-toolbox/outer", params={"inner": "self"},
              headers={"Host": "relay.internal:8000", "X-Forwarded-Host": "app.example.com",
                       "X-Forwarded-Proto": "https"})
    assert r.json()["inner"]["open_url"] == "https://app.example.com/creators", r.json()
    r = B.get("/admin/zz-toolbox/outer", params={"inner": "self"}, headers={"Host": "relay.internal:8000"})
    assert r.json()["inner"]["open_url"] == "/creators", r.json()
    fwd_self = toolbox.Creds(authorization=f"Bearer {TOK_A}", host="relay.internal:8000",
                             forwarded_host="app.example.com", forwarded_proto="https")
    assert _call("bio_pages_list", {}, fwd_self)["public_base"] == "https://app.example.com/p"
    assert _call("bio_pages_list", {}, toolbox.Creds(authorization=f"Bearer {TOK_A}", host="direct.example:8000")
                 )["public_base"] == "http://direct.example:8000/p"


def case_client_address_passed() -> None:
    with _allowed(ADDR):
        out = asyncio.run(toolbox.call(ADDR, {}, toolbox.Creds(authorization=f"Bearer {TOK_A}",
                                                               client_host="203.0.113.7")))
    assert out["addr"] == "203.0.113.7", out


def case_report_file_scoped() -> None:
    fwd = toolbox.Creds(authorization=f"Bearer {TOK_A}", forwarded_host="app.example.com", forwarded_proto="https")
    out = _call("report_file", {"recipe": {"dataset": "sales", "window": WEEK, "metrics": ["gross"]}}, fwd)
    assert out["download_url"].startswith("https://app.example.com/admin/reports/files/"), out
    assert out["filename"].startswith("sales_") and out["filename"].endswith(".csv") and out["expires_in_s"] == 900
    path = out["download_url"].removeprefix("https://app.example.com")
    client = _harness.make_client()
    r = client.get(path, headers={"Authorization": f"Bearer {TOK_A}"})
    lines = r.text.splitlines()
    assert r.status_code == 200 and lines[:2] == ["Creator,Gross ($)", "creator_a,10.0"] \
        and all(x.startswith("# ") for x in lines[2:]), r.text
    assert 'attachment; filename="sales_' in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    assert A.get(path).status_code == 200
    assert B.get(path).status_code == 404 and client.get(path, headers={"Authorization": f"Bearer {TOK_B}"}).status_code == 404
    assert _harness.make_client().get(path).status_code == 401
    assert client.get("/admin/reports/files/nope", headers={"Authorization": f"Bearer {TOK_A}"}).status_code == 404
    real = report_files._clock
    report_files._clock = lambda: real() + report_files.TTL_S + 1
    try:
        assert client.get(path, headers={"Authorization": f"Bearer {TOK_A}"}).status_code == 404
    finally:
        report_files._clock = real
    x = _call("report_file", {"recipe": {"dataset": "sales", "window": WEEK}, "format": "xlsx"})
    assert x["filename"].endswith(".xlsx") and x["download_url"].startswith("/admin/reports/files/"), x


def case_report_file_refused_keeps_own() -> None:
    saved = dict(report_files._files)
    report_files._files.clear()
    real = (report_files.MAX_BYTES, report_files.MAX_BYTES_PER_USER)
    report_files.MAX_BYTES, report_files.MAX_BYTES_PER_USER = 100, 60
    try:
        a = report_files.put("A", "a.csv", "text/csv", b"a" * 10)
        b = report_files.put("B", "b.csv", "text/csv", b"b" * 60)
        c = report_files.put("C", "c.csv", "text/csv", b"c" * 25)
        try:
            report_files.put("A", "a2.csv", "text/csv", b"a" * 20)
            raise AssertionError("put past MAX_BYTES accepted")
        except report_files.Full:
            pass
        assert all(report_files.get(f.id, f.user_id) is f for f in (a, b, c)), "a refused put dropped a file"
        b2 = report_files.put("B", "b2.csv", "text/csv", b"b" * 5)
        assert report_files.get(b.id, "B") is None and report_files.get(b2.id, "B") is b2
    finally:
        report_files.MAX_BYTES, report_files.MAX_BYTES_PER_USER = real
        report_files._files.clear()
        report_files._files.update(saved)


def case_report_file_caps() -> None:
    saved = dict(report_files._files)
    report_files._files.clear()
    try:
        first = report_files.put("u1", "a.csv", "text/csv", b"1")
        for _ in range(report_files.MAX_PER_USER):
            report_files.put("u1", "a.csv", "text/csv", b"1")
        mine = [f for f in report_files._files.values() if f.user_id == "u1"]
        assert len(mine) == report_files.MAX_PER_USER and report_files.get(first.id, "u1") is None
        report_files._files.clear()
        others = [report_files.put(f"v{i}", "b.csv", "text/csv", b"2") for i in range(report_files.MAX_FILES)]
        try:
            report_files.put("u1", "a.csv", "text/csv", b"1")
            raise AssertionError("put past MAX_FILES evicted another user's file")
        except report_files.Full:
            pass
        assert all(report_files.get(f.id, f.user_id) is f for f in others)
        report_files._files.pop(others[0].id)
        mine1 = report_files.put("u1", "a.csv", "text/csv", b"1")
        mine2 = report_files.put("u1", "a.csv", "text/csv", b"1")
        assert report_files.get(mine1.id, "u1") is None and report_files.get(mine2.id, "u1") is mine2
        assert all(report_files.get(f.id, f.user_id) is f for f in others[1:])
        report_files._files.clear()
        cap = report_files.MAX_BYTES_PER_USER
        n_full = report_files.MAX_BYTES // cap
        fillers = [report_files.put(f"w{i}", "c.csv", "text/csv", b"x" * cap) for i in range(n_full)]
        try:
            report_files.put("u3", "c.csv", "text/csv", b"x")
            raise AssertionError("put past MAX_BYTES evicted another user's file")
        except report_files.Full:
            pass
        new = report_files.put("w0", "c.csv", "text/csv", b"x" * cap)
        assert report_files.get(fillers[0].id, "w0") is None and report_files.get(new.id, "w0") is new
        assert all(report_files.get(f.id, f.user_id) is f for f in fillers[1:])
        try:
            report_files.put("u4", "d.csv", "text/csv", b"x" * (cap + 1))
            raise AssertionError("over MAX_BYTES_PER_USER accepted")
        except report_files.TooLarge:
            pass
        report_files._files.clear()
        f = report_files.put("u5", "e.csv", "text/csv", b"z")
        assert len(f.id) >= 32 and report_files.get(f.id, "u6") is None and report_files.get(f.id, "u5") is f
    finally:
        report_files._files.clear()
        report_files._files.update(saved)


_harness.run()
