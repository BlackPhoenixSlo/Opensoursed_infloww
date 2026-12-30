from __future__ import annotations

import _harness
_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import delete, select, update  # noqa: E402

import automation_executor as ax  # noqa: E402
import vault_ai_api as api  # noqa: E402
import vault_cache  # noqa: E402
import vault_drift  # noqa: E402
import vault_mirror  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, VaultItem  # noqa: E402

AID = "acc_vault_drift"
U1 = 101
U2 = 202


def _media(mid: int, folders=(), kind: str = "photo") -> dict:
    return {
        "id": mid,
        "type": kind,
        "createdAt": "2026-12-01T10:00:00+00:00",
        "files": {"thumb": {"url": f"https://cdn2.onlyfans.com/t/{mid}.jpg"}},
        "listStates": [{"id": f, "type": "custom", "name": f"U{f}", "hasMedia": True} for f in folders],
    }


class _FakeOF:
    def __init__(self, lists_resp: dict, items: list[dict], *, force_has_more: bool = False):
        self.lists_resp = lists_resp
        self.items = items
        self.force_has_more = force_has_more
        self.list_calls = 0
        self.media_calls: list[tuple] = []

    def vault_lists(self, **_kw):
        self.list_calls += 1
        return self.lists_resp

    def vault_media(self, *, limit=100, offset=0, type="all", sort="desc", list_id=None, **_kw):  # noqa: A002
        self.media_calls.append((offset, list_id, sort))
        rows = [
            m for m in self.items
            if list_id is None or any(ls["id"] == list_id for ls in m.get("listStates", []))
        ]
        page = rows[offset:offset + limit]
        has_more = self.force_has_more or (offset + limit < len(rows))
        return {"list": page, "hasMore": has_more}


async def _reset(mirror_items=()) -> None:
    for state in (vault_drift._last_check_at, vault_drift._last_synced_sig, vault_drift._pending_plan,
                  vault_drift._all_resume_offset):
        state.clear()
    async with get_session() as s:
        if await s.get(Account, AID) is None:
            s.add(Account(id=AID))
        await s.execute(delete(VaultItem).where(VaultItem.account_id == AID))
        for m in mirror_items:
            await s.execute(vault_mirror.upsert_stmt(vault_mirror.row_values(AID, m)))
        await s.commit()
    await vault_cache.invalidate(AID)


def _use(of: _FakeOF, allowed: set[int] | None = None) -> None:
    api.assert_account_owned = lambda _aid: None
    ax._make_client = lambda _aid, *a, **k: of  # type: ignore[assignment]
    async def _allow(_aid: str):
        return allowed
    api.allowed_folder_ids_for_chatter = _allow


async def _call(account_id: str, *, of_folder_id: int | None = None, repair: bool = False, force: bool = False):
    return await api.check_vault_drift(account_id=account_id, of_folder_id=of_folder_id, repair=repair, force=force)


async def case_of_folders_counts_from_of_folder_ids():
    await _reset([_media(1, folders=[U1]), _media(2, folders=[])])
    async with get_session() as s:
        await s.execute(
            update(VaultItem)
            .where(VaultItem.account_id == AID, VaultItem.media_id == 2)
            .values(of_folder_ids=json.dumps([U1]))
        )
        await s.commit()
    _use(_FakeOF({}, []))
    res = await api.list_of_folders_from_mirror(account_id=AID)
    u1 = next(f for f in res["list"] if f["id"] == U1)
    assert u1["photosCount"] == 2 and u1["mediaCount"] == 2, u1


async def case_all_grew_syncs_newest_and_skips_resolved_folder():
    await _reset([_media(1, folders=[U1])])
    of = _FakeOF(
        lists_resp={
            "all": {"photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
            "hasMore": False,
        },
        items=[_media(2, folders=[U1]), _media(1, folders=[U1])],
    )
    _use(of)
    chk = await _call(AID)
    assert chk["checked"] is True and chk["drifted"] is True and chk["sync_all"] is True, chk
    assert of.list_calls == 1 and of.media_calls == []

    rep = await _call(AID, repair=True)
    assert rep["repaired"] is True and rep["new"] == 1, rep
    assert rep["folders_repaired"] == [] and of.media_calls == [(0, None, "desc")], (rep, of.media_calls)


async def case_folder_grew_with_old_media_walks_folder_and_suppresses_loop():
    await _reset([_media(1, folders=[]), _media(2, folders=[])])
    of = _FakeOF(
        lists_resp={
            "all": {"photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 3, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
            "hasMore": False,
        },
        items=[_media(1, folders=[U1]), _media(2, folders=[U1])],
    )
    _use(of)
    chk = await _call(AID, of_folder_id=U1)
    assert chk["drifted"] is True and chk["drifted_folders"] == [U1], chk
    rep = await _call(AID, of_folder_id=U1, repair=True)
    assert rep["repaired"] is True and rep["folders_repaired"] == [U1], rep

    chk2 = await _call(AID, of_folder_id=U1, force=True)
    assert chk2["checked"] is True and chk2["drifted"] is False, chk2

    of.lists_resp["list"][0]["photosCount"] = 4
    chk3 = await _call(AID, of_folder_id=U1, force=True)
    assert chk3["checked"] is True and chk3["drifted"] is True, chk3


async def case_folder_shrink_reconciles_only_when_complete():
    await _reset([_media(1, folders=[U1]), _media(2, folders=[U1])])
    of = _FakeOF(
        lists_resp={
            "all": {"photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 1, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
            "hasMore": False,
        },
        items=[_media(1, folders=[U1])],
    )
    _use(of)
    chk = await _call(AID)
    assert chk["drifted"] is True, chk
    await _call(AID, repair=True)
    async with get_session() as s:
        m2 = await s.get(VaultItem, (AID, 2))
    assert json.loads(m2.of_folder_ids) == [], m2.of_folder_ids


async def case_capped_walk_never_strips_membership():
    await _reset([_media(1, folders=[U1]), _media(2, folders=[U1])])
    old_max = vault_drift.REPAIR_MAX_PAGES
    vault_drift.REPAIR_MAX_PAGES = 1
    try:
        of = _FakeOF(
            lists_resp={
                "all": {"photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
                "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 1, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
                "hasMore": False,
            },
            items=[_media(1, folders=[U1])],
            force_has_more=True,
        )
        _use(of)
        await _call(AID)
        await _call(AID, repair=True)
        async with get_session() as s:
            m2 = await s.get(VaultItem, (AID, 2))
        assert json.loads(m2.of_folder_ids) == [U1], m2.of_folder_ids
    finally:
        vault_drift.REPAIR_MAX_PAGES = old_max


async def case_cooldown_and_restricted_chatter():
    await _reset([_media(1, folders=[U1])])
    of = _FakeOF(
        lists_resp={
            "all": {"photosCount": 5, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [
                {"id": U1, "name": "U1", "type": "custom", "photosCount": 1, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
                {"id": U2, "name": "U2", "type": "custom", "photosCount": 9, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            ],
            "hasMore": False,
        },
        items=[_media(1, folders=[U1])],
    )
    _use(of, allowed={U1})
    try:
        await _call(AID, of_folder_id=U2)
        raise AssertionError("expected 403 for disallowed folder")
    except HTTPException as e:
        assert e.status_code == 403
    chk = await _call(AID, of_folder_id=U1)
    assert chk["checked"] is True and chk["drifted"] is False, chk
    chk2 = await _call(AID, of_folder_id=U1)
    assert chk2["checked"] is False and chk2["reason"] == "cooldown", chk2


async def case_incomplete_page_never_wipes_and_short_page_advances_by_len():
    await _reset([_media(1, folders=[U1]), _media(2, folders=[U1]), _media(3, folders=[U1])])

    class _EmptyHasMoreOF(_FakeOF):
        def vault_media(self, **_kw):
            return {"list": [], "hasMore": "true"}

    _use(_EmptyHasMoreOF(
        lists_resp={
            "all": {"photosCount": 3, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 1, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
            "hasMore": False,
        },
        items=[],
    ))
    await _call(AID)
    bad_rep = await _call(AID, repair=True)
    assert bad_rep["repaired"] is False and bad_rep["incomplete_folders"] == [U1], bad_rep
    async with get_session() as s:
        for mid in (1, 2, 3):
            assert json.loads((await s.get(VaultItem, (AID, mid))).of_folder_ids) == [U1]

    await _reset([_media(1, folders=[U1]), _media(2, folders=[U1]), _media(3, folders=[U1])])
    offsets: list[int] = []

    class _ShortPageOF(_FakeOF):
        def vault_media(self, *, offset=0, **_kw):
            offsets.append(offset)
            if offset == 0:
                return {"list": [_media(1, folders=[U1])], "hasMore": True}
            return {"list": [_media(2, folders=[U1])], "hasMore": False}

    _use(_ShortPageOF(
        lists_resp={
            "all": {"photosCount": 3, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [{"id": U1, "name": "U1", "type": "custom", "photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}],
            "hasMore": False,
        },
        items=[],
    ))
    await _call(AID)
    await _call(AID, repair=True)
    assert offsets == [0, 1], offsets
    async with get_session() as s:
        assert json.loads((await s.get(VaultItem, (AID, 1))).of_folder_ids) == [U1]
        assert json.loads((await s.get(VaultItem, (AID, 2))).of_folder_ids) == [U1]
        assert json.loads((await s.get(VaultItem, (AID, 3))).of_folder_ids) == []


async def case_repair_coalesce_scoped_and_cooldown_and_platform_guards():
    import platforms
    import vault_collect

    await _reset([_media(1, folders=[U1]), _media(2, folders=[U2])])
    entered = asyncio.Event()
    release = asyncio.Event()
    loop = asyncio.get_running_loop()

    class _BlockingOF(_FakeOF):
        def vault_media(self, *, list_id=None, **kw):
            if list_id == U2:
                loop.call_soon_threadsafe(entered.set)
                fut = asyncio.run_coroutine_threadsafe(release.wait(), loop)
                fut.result(timeout=3.0)
            return super().vault_media(list_id=list_id, **kw)

    of = _BlockingOF(
        lists_resp={
            "all": {"photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            "list": [
                {"id": U1, "name": "U1", "type": "custom", "photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
                {"id": U2, "name": "U2", "type": "custom", "photosCount": 2, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
            ],
            "hasMore": False,
        },
        items=[_media(1, folders=[U1]), _media(2, folders=[U2]), _media(3, folders=[U1]), _media(4, folders=[U2])],
    )
    _use(of, allowed=None)
    await vault_drift.check_drift(AID, api._mirror_counts_for_drift, allowed=None)
    await vault_drift.check_drift(AID, api._mirror_counts_for_drift, allowed={U1}, force=True)
    owner_task = asyncio.create_task(vault_drift.repair_drift(AID, api._mirror_counts_for_drift, allowed=None))
    await entered.wait()
    chatter_res = await vault_drift.repair_drift(AID, api._mirror_counts_for_drift, allowed={U1})
    release.set()
    owner_res = await owner_task
    assert chatter_res["folders_repaired"] == [U1], chatter_res
    assert U2 in owner_res["folders_repaired"], owner_res

    direct_cooled = await vault_drift.repair_drift(AID, api._mirror_counts_for_drift, allowed=None)
    assert direct_cooled["repaired"] is False and direct_cooled["reason"] == "cooldown", direct_cooled

    _use(of, allowed={U1})
    try:
        await _call(AID, of_folder_id=U1, force=True)
        raise AssertionError("expected 403 for restricted force=True")
    except HTTPException as e:
        assert e.status_code == 403

    from types import SimpleNamespace
    real_for_account = platforms.for_account
    try:
        platforms.for_account = lambda _aid: SimpleNamespace(key="fanvue")
        non_of = await vault_drift.check_drift(AID, api._mirror_counts_for_drift)
        assert non_of["checked"] is False and non_of["reason"] == "unsupported_platform", non_of
    finally:
        platforms.for_account = real_for_account

    await _reset([_media(1, folders=[U1])])
    old_all_max = vault_drift.ALL_MAX_PAGES
    rewarms: list[str] = []
    real_rewarm = vault_collect.request_rewarm
    vault_drift.ALL_MAX_PAGES = 1
    vault_collect.request_rewarm = lambda aid: rewarms.append(aid)
    try:
        of_cap = _FakeOF(
            lists_resp={
                "all": {"photosCount": 3, "videosCount": 0, "gifsCount": 0, "audiosCount": 0},
                "list": [],
                "hasMore": False,
            },
            items=[_media(2, folders=[])],
            force_has_more=True,
        )
        _use(of_cap)
        chk_cap = await _call(AID)
        assert chk_cap["drifted"] is True and chk_cap["sync_all"] is True
        await _call(AID, repair=True)
        assert AID in rewarms, rewarms
        chk_again = await _call(AID, force=True)
        assert chk_again["drifted"] is True and chk_again["sync_all"] is True, chk_again
    finally:
        vault_drift.ALL_MAX_PAGES = old_all_max
        vault_collect.request_rewarm = real_rewarm


async def main() -> None:
    for fn in (
        case_of_folders_counts_from_of_folder_ids,
        case_all_grew_syncs_newest_and_skips_resolved_folder,
        case_folder_grew_with_old_media_walks_folder_and_suppresses_loop,
        case_folder_shrink_reconciles_only_when_complete,
        case_capped_walk_never_strips_membership,
        case_cooldown_and_restricted_chatter,
        case_incomplete_page_never_wipes_and_short_page_advances_by_len,
        case_repair_coalesce_scoped_and_cooldown_and_platform_guards,
    ):
        await fn()
        print(f"PASS {fn.__name__}")


if __name__ == "__main__":
    asyncio.run(main())
