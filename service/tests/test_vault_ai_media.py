#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import json  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import accounts as account_registry  # noqa: E402
import vault_ai_media  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (Account, User, UserAccount, VaultFolder, VaultFolderItem,  # noqa: E402
                       VaultItem)

AID, OTHER, SMALL = "accM", "accN", "accS"
_orig_get_account = account_registry.get_account
account_registry.get_account = (
    lambda a: {"id": a, "nickname": a} if a in (AID, OTHER, SMALL) else _orig_get_account(a))

vault_ai_media.LIMITS = {"photo": 3, "video": 2}
T0 = datetime(2026, 1, 1)
AI = {105, 107, 108, 203, 204}


def _item(aid: str, mid: int, kind: str, minute: int, *, folders=(), removed=False, described=False,
          tags=None, names=None, fields=None) -> VaultItem:
    raw = {"id": mid, "type": kind,
           "listStates": [{"id": f, "type": "custom", "name": (names or {}).get(f, f"f{f}"), "hasMedia": True}
                          for f in folders]}
    return VaultItem(account_id=aid, media_id=mid, kind=kind, raw_json=json.dumps(raw),
                     ai_fields_json=json.dumps(fields) if fields is not None else None,
                     of_folder_ids=json.dumps(list(folders)), created_at=T0 + timedelta(minutes=minute),
                     tags=json.dumps(tags) if tags is not None else None,
                     describe_status="described" if described else None,
                     removed_at=datetime(2026, 2, 1) if removed else None)


async def case_seed():
    uid = uuid.uuid4().hex
    async with get_session() as s:
        s.add(User(id=uid, username="ownerm", password="secretpw"))
        s.add_all([Account(id=AID, nickname="M"), Account(id=OTHER, nickname="N"), Account(id=SMALL, nickname="S")])
    async with get_session() as s:
        s.add_all([UserAccount(user_id=uid, account_id=a) for a in (AID, OTHER, SMALL)])
        s.add_all([
            _item(AID, 101, "photo", 1, folders=[7], tags=["old"]),
            _item(AID, 102, "photo", 2, folders=[7], described=True, tags=["old"]),
            _item(AID, 103, "photo", 3, folders=[8]),
            _item(AID, 104, "photo", 4, folders=[8], described=True),
            _item(AID, 105, "photo", 5, folders=[7], described=True, tags=["new"]),
            _item(AID, 107, "photo", 5, folders=[9], tags=["new"]),
            _item(AID, 108, "photo", 5),
            _item(AID, 106, "photo", 60, removed=True),
            _item(AID, 109, "photo", 6, folders=[40], names={40: "❌CUSTOMS"}),
            _item(AID, 110, "photo", 7, described=True, fields={"partner_visible": True, "people_count": 2}),
            _item(AID, 111, "photo", 6),
            _item(AID, 201, "video", 11, folders=[7], described=True),
            _item(AID, 202, "video", 12),
            _item(AID, 203, "video", 13, folders=[7], described=True),
            _item(AID, 204, "video", 14, tags=["new"]),
            _item(AID, 205, "video", 61, removed=True),
            _item(AID, 301, "gif", 70),
            _item(AID, 302, "audio", 71),
            *[_item(OTHER, 900 + i, "photo", 80 + i) for i in range(3)],
            _item(SMALL, 401, "photo", 1),
            _item(SMALL, 402, "video", 2, described=True),
        ])
        s.add(VaultFolder(id=61, account_id=AID, name="Customs"))
        s.add(VaultFolder(id=62, account_id=AID, name="Gone custom", deleted_at=datetime(2026, 2, 1)))
    async with get_session() as s:
        s.add(VaultFolderItem(account_id=AID, folder_id=61, media_id=111))
        s.add(VaultFolderItem(account_id=AID, folder_id=62, media_id=105))
    await seed_pre_enforcement_install()


def _login():
    c = _harness.make_client()
    r = c.post("/auth/login", json={"username": "ownerm", "password": "secretpw"})
    assert r.status_code == 200, (r.status_code, r.text)
    return c


def _ids(c, **params) -> set[int]:
    r = c.get("/admin/vault-ai/items", params={"account_id": AID, **params})
    assert r.status_code == 200, (r.status_code, r.text)
    return {m["id"] for m in r.json()["list"]}


async def case_rule():
    assert await vault_ai_media.ids(AID) == AI, await vault_ai_media.ids(AID)
    assert await vault_ai_media.ids(OTHER) == {900, 901, 902}, "each Creator's own newest"
    assert await vault_ai_media.ids(SMALL) == {401, 402}, "fewer than the limit: all of them"
    assert await vault_ai_media.ids("nobody") == set()
    assert vault_ai_media.TOTAL == 1500, "the owner's numbers: 1,000 photos + 500 videos"
    _keep, out = await vault_ai_media.walk(AID, whole=True)
    assert out == {109: "custom_folder", 111: "custom_folder", 110: "other_person"}, out


def case_reason():
    r = vault_ai_media.reason
    states = [{"name": "Customs", "hasMedia": False}, {"name": "On the menu", "hasMedia": True}]
    assert vault_ai_media.of_folder_names(json.dumps(states)) == ["On the menu"]
    for name in ("Custom DR", "❌CUSTOMS", "#Custom", "Customs Videos", "SCHOOL GIRL|CUSTOME|CHAIR"):
        assert r([name], False, {}) == "custom_folder", name
    assert r(["Costume party", "Messages", "Posts"], False, {}) is None, "costume is not custom"
    assert r([], True, {}) == "custom_folder", "our own folder named custom"
    assert r([], False, {"people_count": 2}) == "other_person"
    assert r([], False, {"acts": ["blowjob"]}) == "other_person", "a partner act"
    assert r([], False, {"people_count": 1, "partner_visible": False}) is None
    assert r([], False, {}) is None, "undescribed: stays, so the describer reaches it"


def case_listing():
    c = _login()
    assert _ids(c, ai_media=1) == AI, _ids(c, ai_media=1)
    assert _ids(c, ai_media=1, type="video") == {203, 204}
    assert _ids(c, ai_media=1, type="photo") == {105, 107, 108}
    assert _ids(c, ai_media=1, type="gif") == set(), "a gif is never AI media"
    assert _ids(c, ai_media=1, of_folder_id=7) == {105, 203}, "it narrows the open folder"
    assert _ids(c, ai_media=1, of_folder_id=8) == set(), "a folder of old media only"
    assert _ids(c, ai_media=1, tags="new") == {105, 107, 204}
    everything = _ids(c)
    assert everything == {101, 102, 103, 104, 105, 107, 108, 109, 110, 111, 201, 202, 203, 204, 301, 302}, everything
    assert _ids(c, ai_media=0) == everything, "off: OnlyFans media, the whole vault"


def case_folder_counts():
    c = _login()
    r = c.get("/admin/vault-ai/of-folders", params={"account_id": AID, "ai_media": 1})
    assert r.status_code == 200, r.text
    got = {f["id"]: (f["photosCount"], f["videosCount"]) for f in r.json()["list"]}
    assert got == {7: (1, 1), 9: (1, 0)}, got
    whole = c.get("/admin/vault-ai/of-folders", params={"account_id": AID}).json()["list"]
    assert {f["id"]: (f["photosCount"], f["videosCount"]) for f in whole} == {7: (3, 2), 8: (2, 0), 9: (1, 0),
                                                                             40: (1, 0)}


def case_tag_chips():
    c = _login()
    f = c.get("/admin/vault-ai/tag-facets", params={"account_id": AID, "ai_media": 1}).json()
    assert {t["tag"]: t["count"] for t in f["tags"]} == {"new": 3}, f
    assert f["total"] == 5, f
    whole = c.get("/admin/vault-ai/tag-facets", params={"account_id": AID}).json()
    assert {t["tag"]: t["count"] for t in whole["tags"]} == {"new": 3, "old": 2}, whole


def case_summary():
    c = _login()
    r = c.get("/admin/vault-ai/ai-media/summary", params={"account_id": AID})
    assert r.status_code == 200, r.text
    assert r.json() == {"account_id": AID, "photos": 3, "videos": 2, "total": 5, "described": 2,
                        "described_photos": 1, "described_videos": 1, "photo_limit": 3, "video_limit": 2,
                        "left_out_customs": 2, "left_out_other_person": 1}, r.json()
    small = c.get("/admin/vault-ai/ai-media/summary", params={"account_id": SMALL}).json()
    assert (small["described_photos"], small["photos"]) == (0, 1), small
    assert (small["described_videos"], small["videos"]) == (1, 1), small
    with patch("vault_ai_api.allowed_folder_ids_for_chatter", AsyncMock(return_value=frozenset({40}))):
        restricted = c.get("/admin/vault-ai/ai-media/summary", params={"account_id": AID}).json()
    assert (restricted["total"], restricted["described"]) == (0, 0), restricted
    assert (restricted["left_out_customs"], restricted["left_out_other_person"]) == (1, 0), restricted
    assert c.get("/admin/vault-ai/ai-media/summary", params={"account_id": "nope"}).status_code in (403, 404)


async def case_partial_upsert_preserves_custom_list_states():
    import vault_runs
    aid = "accVaultAiPartial"
    async with get_session() as s:
        s.add(Account(id=aid))
        await s.commit()
    full_item = {
        "id": 701, "type": "photo", "createdAt": "2026-12-10T10:00:00+00:00",
        "listStates": [{"id": 40, "name": "Customs", "hasMedia": True}],
    }
    await vault_runs.upsert_page(aid, [full_item])
    assert 701 not in await vault_ai_media.ids(aid)
    partial_item = {"id": 701, "type": "photo", "createdAt": "2026-12-10T10:00:00+00:00"}
    await vault_runs.upsert_page(aid, [partial_item], folder_id=40)
    assert 701 not in await vault_ai_media.ids(aid), "partial refresh without listStates must keep Customs exclusion"


_harness.run(
    case_seed,
    case_rule,
    case_reason,
    case_listing,
    case_folder_counts,
    case_tag_chips,
    case_summary,
    case_partial_upsert_preserves_custom_list_states,
)
