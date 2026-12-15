from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import json  # noqa: E402

from sqlalchemy import select  # noqa: E402

import _cell_cross_reads as x  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
import split_inbox  # noqa: E402
from _cell_cross_reads import A, B, C, MASTER, SERVICE, _cell, _env, client  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import SavedReply, SavedReplySequence, UserSetting  # noqa: E402
from xlsx_io import write_xlsx  # noqa: E402

ROUTES = ("POST /admin/saved-replies/copy", "PATCH /admin/split-inbox", "PUT /admin/nudge-config/bulk")


def _req(method: str, path: str, user: str = MASTER, **kw):
    client.cookies.clear()
    if cell_mode.cells_on():
        client.cookies.set(actor_token.COOKIE, x.ACTOR[user])
    else:
        client.cookies.set(auth.COOKIE_NAME, auth._make_cookie(user))
    return client.request(method, path, **kw)


def _ok(r) -> dict:
    assert r.status_code == 200, (r.status_code, r.text[:400])
    return r.json()


def _refused(r, error: str) -> dict:
    assert r.status_code in (403, 409) and r.json()["detail"]["error"] == error, (r.status_code, r.text[:400])
    return r.json()["detail"]


def _run(coro):
    return asyncio.run(coro)


async def _seed_scripts() -> None:
    async with get_session() as s:
        s.add(SavedReply(account_id=A, title="w136 loose", text="hello"))
        for step in (1, 2):
            s.add(SavedReply(account_id=A, title=f"w136 step {step}", text=f"s{step}", script_id="w136seq",
                             script_step=step))
        s.add(SavedReplySequence(account_id=A, name="w136seq", description="d", position=1))


async def _scripts(aid: str) -> list[tuple]:
    async with get_session() as s:
        rows = (await s.execute(select(SavedReply).where(
            SavedReply.account_id == aid, SavedReply.title.like("w136%")).order_by(SavedReply.title))).scalars()
        seqs = (await s.execute(select(SavedReplySequence.name).where(
            SavedReplySequence.account_id == aid, SavedReplySequence.name == "w136seq"))).scalars().all()
        return [(r.title, r.text, r.script_id, r.script_step) for r in rows] + [("seq", *seqs)]


_run(_seed_scripts())


def case_routes_open_on_data_cells() -> None:
    rows = json.loads((SERVICE / "cell_scope.json").read_text())["routes"]
    assert all(rows[k]["partial"] == "fail" for k in ROUTES), [rows[k] for k in ROUTES]
    assert rows["GET /admin/saved-replies/import-template"]["scope"] == "cell_local"
    assert rows["PUT /admin/split-inbox/default"]["scope"] == "agency"


def case_copy_lands_on_another_cell_from_carried_replies() -> None:
    with _cell("s02"):
        source = _ok(_req("POST", "/admin/saved-replies/copy-source", json={"account_id": A}))
    assert {r["title"] for r in source["replies"]} >= {"w136 loose", "w136 step 1", "w136 step 2"}, source
    assert all(r["account_id"] == A for r in source["replies"])
    body = {"from_account_ids": [A], "to_account_ids": [B], **source}
    with _cell("s03"):
        got = _ok(_req("POST", "/admin/saved-replies/copy", json=body))
    with _env():
        direct = _ok(_req("POST", "/admin/saved-replies/copy", json={"from_account_ids": [A], "to_account_ids": [C]}))
    assert got == direct and got["copied"] == len(source["replies"]), (got, direct)
    want = _run(_scripts(A))
    assert _run(_scripts(B)) == want == _run(_scripts(C)), want
    with _cell("s03"):
        assert _ok(_req("POST", "/admin/saved-replies/copy", json=body))["copied"] == 0


def case_copy_refuses_creators_of_another_cell() -> None:
    with _cell("s02"):
        source = _ok(_req("POST", "/admin/saved-replies/copy-source", json={"account_id": A}))
        assert _refused(_req("POST", "/admin/saved-replies/copy", json={
            "from_account_ids": [A], "to_account_ids": [B], **source}), "not_owner")["accounts"] == [B]
        _refused(_req("POST", "/admin/saved-replies/copy-source", json={"account_id": B}), "not_owner")
    with _cell("s03"):
        assert _refused(_req("POST", "/admin/saved-replies/copy", json={
            "from_account_ids": [A], "to_account_ids": [C]}), "not_owner")["accounts"] == [A]
        r = _req("POST", "/admin/saved-replies/copy", json={
            "from_account_ids": [B], "to_account_ids": [C], **source})
        assert r.status_code == 422, (r.status_code, r.text[:300])


def case_copy_rejects_carried_data_in_single_box_and_filters_reserved_rows_in_cells() -> None:
    with _cell("s02"):
        source = _ok(_req("POST", "/admin/saved-replies/copy-source", json={"account_id": A}))
    reply = {**source["replies"][0], "title": "w136 reserved", "script_id": "FM1", "script_step": 1}
    body = {"from_account_ids": [A], "to_account_ids": [B], "replies": [reply]}
    with _env():
        response = _req("POST", "/admin/saved-replies/copy", json=body)
    assert response.status_code == 422, response.text
    with _cell("s03"):
        assert _ok(_req("POST", "/admin/saved-replies/copy", json=body))["copied"] == 0
    assert all(r[0] != "w136 reserved" for r in _run(_scripts(B)))


def case_split_inbox_group_edit_per_cell() -> None:
    with _cell("s03"):
        configs = _ok(_req("PATCH", "/admin/split-inbox", json={"account_ids": [B, C], "group_count": 2}))["configs"]
    assert {a: c["group_count"] for a, c in configs.items()} == {B: 2, C: 2}, configs
    with _cell("s02"):
        assert _refused(_req("PATCH", "/admin/split-inbox", json={"account_ids": [A, B], "group_count": 2}),
                        "not_owner")["accounts"] == [B]
        _refused(_req("PATCH", "/admin/split-inbox", json={"account_ids": [A], "group_count": 3, "as_default": True}),
                 "agency_write_on_data_cell")
        _refused(_req("PUT", "/admin/split-inbox/default", json={"configs": configs}), "agency_write_on_data_cell")
        assert _ok(_req("GET", f"/admin/split-inbox?account_id={A}"))["config"]["group_count"] != 3


async def _read_default() -> dict:
    async with get_session() as s:
        raw = (await s.execute(select(UserSetting.config_json).where(
            UserSetting.user_id == MASTER, UserSetting.tab == split_inbox.DEFAULT_TAB))).scalar_one()
    return split_inbox.parse(raw)


def case_control_can_patch_split_inbox_and_save_the_default() -> None:
    with _env(**{**x._CELL_ENV, "OI_CELL_ROLE": "control", "OI_CELL_ID": "ctl"}):
        body = {"account_ids": [A], "group_count": 4, "as_default": True}
        result = _ok(_req("PATCH", "/admin/split-inbox", json=body))
    assert result["configs"][A]["group_count"] == 4
    assert _run(_read_default())["group_count"] == 4


def case_split_inbox_default_from_cell_configs() -> None:
    configs = {B: {"group_count": 3, "assignments": {}, "chatter_groups": {}},
               C: {"group_count": 3, "assignments": {"9": 2}, "chatter_groups": {}}}
    with _env():
        default = _ok(_req("PUT", "/admin/split-inbox/default", json={"configs": configs}))["default"]
    assert default == {"group_count": 3, "assignments": {}, "chatter_groups": {}}, default

    assert _run(_read_default())["group_count"] == 3
    with _env():
        r = _req("PUT", "/admin/split-inbox/default", json={"configs": {B: {"group_count": 99}}})
    assert r.status_code == 422, (r.status_code, r.text[:300])


def case_import_lands_on_the_owning_cell() -> None:
    xlsx = write_xlsx([["name", "text", "note"], ["w136 imported", "hi there", ""]], "Tag 1")
    files = {"file": ("s.xlsx", xlsx, "application/octet-stream")}
    with _cell("s03"):
        assert _ok(_req("POST", f"/admin/saved-replies/import?account_id={B}", files=files))["success_count"] == 1
    with _cell("s02"):
        _refused(_req("POST", f"/admin/saved-replies/import?account_id={B}", files=files), "not_owner")
    assert ("w136 imported", "hi there", None, None) in _run(_scripts(B))
    assert ("w136 imported", "hi there", None, None) not in _run(_scripts(A))


def case_import_template_on_any_cell() -> None:
    for sid in ("s02", "s03"):
        with _cell(sid):
            for q in ("", f"?account_id={x.CELLS[sid][0]}"):
                r = _req("GET", f"/admin/saved-replies/import-template{q}")
                assert r.status_code == 200 and r.content[:2] == b"PK", (sid, q, r.status_code, r.text[:200])


def case_nudge_bulk_apply_per_cell() -> None:
    with _cell("s03"):
        got = _ok(_req("PUT", "/admin/nudge-config/bulk", json={"account_ids": [B, C], "config": {"enabled": False, "delay_minutes": 7}}))
    assert got["count"] == 2 and {r["account_id"] for r in got["applied"]} == {B, C}, got
    with _cell("s02"):
        assert _refused(_req("PUT", "/admin/nudge-config/bulk", json={"account_ids": [A, B], "config": {"enabled": False}}),
                        "not_owner")["accounts"] == [B]


_harness.run()
