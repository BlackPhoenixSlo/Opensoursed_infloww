#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import io  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from uuid import uuid4 as _uuid4  # noqa: E402
from datetime import datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402 — the OF-client seam
import vault_ai_api as api  # noqa: E402
import server  # noqa: E402
import vault_cache  # noqa: E402
import vault_ingest  # noqa: E402
from fansly_shim import FanslyShimClient  # noqa: E402
from fanvue_shim import FanvueShimClient  # noqa: E402
from of_client import OFClient  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, VaultFolder, VaultFolderItem, VaultItem  # noqa: E402

_MINE = "acc_mine"
_THEIRS = "acc_theirs"
_FRESH = "acc_never_collected"
_PLATFORM = {"acc_up_of": "onlyfans", "acc_up_fansly": "fansly", "acc_up_fanvue": "fanvue",
             "acc_up_fanvue_other": "fanvue", "acc_up_tomb": "onlyfans",
             "acc_up_fanvue_mine": "fanvue"}

_TEST_ACCOUNTS = {_MINE, _THEIRS, _FRESH, *_PLATFORM}
account_registry.get_account = (
    lambda a: {"id": a, "nickname": a} if a in _TEST_ACCOUNTS else None
)
account_registry.list_accounts = (
    lambda: [{"id": a, "nickname": a} for a in sorted(_TEST_ACCOUNTS)]
)
account_registry.is_account = lambda aid: aid in _TEST_ACCOUNTS
account_registry.get_platform = lambda aid: _PLATFORM.get(aid, "onlyfans")



class _FakeOF:

    def __init__(self):
        self.timeout_s = 5.0
        self.built_for: list[str] = []
        self.calls: list[tuple] = []
        self.next_list_id = 5001

    def reset(self) -> None:
        self.built_for.clear()
        self.calls.clear()

    def make_client(self, account_id, *_a, **_k):
        self.built_for.append(str(account_id))
        return self

    def create_vault_list(self, name):
        self.calls.append(("create_vault_list", name))
        self.next_list_id += 1
        return {"id": self.next_list_id, "name": name}

    def add_media_to_vault_list(self, list_id, media_ids):
        self.calls.append(("add_media_to_vault_list", int(list_id), list(media_ids)))
        return {"success": True}

    def remove_media_from_vault_list(self, list_id, media_ids):
        self.calls.append(("remove_media_from_vault_list", int(list_id), list(media_ids)))
        return {"id": int(list_id)}

    def hide_vault_media(self, media_ids):
        self.calls.append(("hide_vault_media", list(media_ids)))
        return {"success": True}

    def vault_list_media(self, *_a, **_k):
        return {"list": [], "hasMore": False}

    def touched(self) -> bool:
        return bool(self.built_for or self.calls)


_OF = _FakeOF()
ax._make_client = _OF.make_client  # type: ignore[assignment]


async def _route_refused(coro) -> dict | None:
    try:
        await coro
    except HTTPException as e:
        assert e.status_code == 404, \
            f"expected the guard's 404, got {e.status_code}: {e.detail!r}"
        return e.detail if isinstance(e.detail, dict) else {"error": str(e.detail)}
    return None


async def _seed_item(account_id: str, media_id: int) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        if await s.get(VaultItem, (account_id, media_id)) is not None:
            return
        s.add(VaultItem(
            account_id=account_id, media_id=media_id, kind="photo",
            raw_json=json.dumps({"id": media_id}), created_at=now, updated_at=now,
            last_seen_run_id=1, search_text="photo", tags="[]", of_folder_ids="[]",
        ))
        await s.commit()


async def _seed_folder(account_id: str, name: str) -> int:
    async with get_session() as s:
        f = VaultFolder(account_id=account_id, name=name, created_by="operator")
        s.add(f)
        await s.commit()
        return f.id


async def _seed_member(account_id: str, folder_id: int, media_id: int) -> None:
    async with get_session() as s:
        s.add(VaultFolderItem(account_id=account_id, folder_id=folder_id,
                              media_id=media_id))
        await s.commit()


async def _refused(account_id: str, media_ids: list[int]) -> dict | None:
    try:
        await api._reject_foreign_media(account_id, media_ids)
    except HTTPException as e:
        assert e.status_code == 404, f"expected 404, got {e.status_code}"
        return e.detail if isinstance(e.detail, dict) else {"error": str(e.detail)}
    return None



async def case_foreign_id_is_refused():
    await _seed_item(_MINE, 11)
    await _seed_item(_THEIRS, 99)

    detail = await _refused(_MINE, [99])

    assert detail is not None, "another model's media id must not reach OnlyFans"
    assert detail.get("error") == "not_in_mirror", f"got {detail!r}"
    assert detail.get("media_ids") == [99], f"the offending id is reported: {detail!r}"


async def case_own_ids_pass():
    await _seed_item(_MINE, 11)
    await _seed_item(_MINE, 12)

    assert await _refused(_MINE, [11, 12]) is None, \
        "the account's own media must go through"


async def case_partial_selection_is_refused_whole():
    for mid in range(20, 29):
        await _seed_item(_MINE, mid)
    await _seed_item(_THEIRS, 999)

    detail = await _refused(_MINE, [*range(20, 29), 999])

    assert detail is not None, "one foreign id poisons the batch"
    assert detail.get("media_ids") == [999], \
        f"only the foreign id is named, got {detail.get('media_ids')!r}"


async def case_uncollected_account_is_let_through():
    async with get_session() as s:
        rows = (await s.execute(
            select(VaultItem).where(VaultItem.account_id == _FRESH)
        )).scalars().all()
        assert rows == [], "this case needs an account with no mirror at all"

    assert await _refused(_FRESH, [11, 99, 12345]) is None, (
        "an account that has never been collected is served live from OnlyFans; "
        "the guard cannot judge its media and must not break foldering for it")


async def case_empty_list_is_not_an_error():
    assert await _refused(_MINE, []) is None, "nothing to check is not a refusal"


async def case_a_hidden_media_is_still_ours():
    await _seed_item(_MINE, 31)
    now = datetime.utcnow()
    async with get_session() as s:
        row = await s.get(VaultItem, (_MINE, 31))
        row.removed_at = now
        await s.commit()

    assert await _refused(_MINE, [31]) is None, \
        "a hidden media is still this model's media"



async def case_route_of_folder_create_refuses():
    await _seed_item(_MINE, 41)
    await _seed_item(_THEIRS, 941)
    _OF.reset()

    detail = await _route_refused(api.create_of_folder(
        {"account_id": _MINE, "name": "beach", "media_ids": [41, 941]}))

    assert detail is not None, "create-with-media must refuse a foreign id"
    assert detail.get("error") == "not_in_mirror", f"got {detail!r}"
    assert not _OF.touched(), (
        "the refusal has to land BEFORE the folder is created — an empty folder "
        f"on her OnlyFans is litter the operator clears by hand; OF saw {_OF.calls!r}")


async def case_route_of_folder_add_refuses():
    await _seed_item(_MINE, 42)
    await _seed_item(_THEIRS, 942)
    _OF.reset()

    detail = await _route_refused(api.add_to_of_folder(
        7001, {"account_id": _MINE, "media_ids": [42, 942]}))

    assert detail is not None, "add-to-OF-folder must refuse a foreign id"
    assert not _OF.touched(), f"nothing may reach OF, saw {_OF.calls!r}"


# OF has no unhide: the one refusal that cannot be walked back
async def case_route_hide_refuses():
    await _seed_item(_THEIRS, 943)
    _OF.reset()

    detail = await _route_refused(api.hide_item(943, {"account_id": _MINE}))

    assert detail is not None, "hiding another model's media must be refused"
    assert not _OF.touched(), (
        "a hide that reached OnlyFans cannot be undone by anything in this "
        f"codebase or its UI; OF saw {_OF.calls!r}")


async def case_route_publish_refuses():
    fid = await _seed_folder(_MINE, "poisoned")
    await _seed_item(_MINE, 45)
    await _seed_item(_THEIRS, 945)
    await _seed_member(_MINE, fid, 45)
    await _seed_member(_MINE, fid, 945)
    _OF.reset()

    detail = await _route_refused(api.publish_folder_to_of(
        fid, {"account_id": _MINE}))

    assert detail is not None, "a poisoned folder must not publish"
    assert detail.get("media_ids") == [945], f"the offending id is named: {detail!r}"
    assert not _OF.touched(), f"nothing may reach OF, saw {_OF.calls!r}"


async def case_route_of_folder_create_passes_own_ids():
    await _seed_item(_MINE, 46)
    await _seed_item(_MINE, 47)
    _OF.reset()

    out = await api.create_of_folder(
        {"account_id": _MINE, "name": "sunset", "media_ids": [46, 47]})

    assert out.get("added") == 2, f"our own ids must reach OF, got {out!r}"
    assert ("add_media_to_vault_list", out["id"], [46, 47]) in _OF.calls, \
        f"the ids OF received are the ids we sent: {_OF.calls!r}"


async def case_route_of_folder_remove_refuses():
    await _seed_item(_MINE, 48)
    await _seed_item(_THEIRS, 948)
    _OF.reset()

    detail = await _route_refused(api.remove_from_of_folder(
        7002, {"account_id": _MINE, "media_ids": [48, 948]}))

    assert detail is not None, "remove-from-OF-folder must refuse a foreign id"
    assert not _OF.touched(), f"nothing may reach OF, saw {_OF.calls!r}"


async def case_route_of_folder_remove_passes_own_ids():
    await _seed_item(_MINE, 48)
    await _seed_item(_MINE, 49)
    _OF.reset()

    out = await api.remove_from_of_folder(
        7002, {"account_id": _MINE, "media_ids": [48, "49"]})

    assert out == {"account_id": _MINE, "list_id": 7002, "removed": 2}, out
    assert _OF.calls == [("remove_media_from_vault_list", 7002, [48, 49])], _OF.calls


async def case_client_removes_from_folder():
    import of_client
    c = of_client.OFClient.__new__(of_client.OFClient)
    sent = []
    c.request_json = lambda method, path, **kw: sent.append((method, path, kw)) or {"id": 7}
    assert c.remove_media_from_vault_list(7, ["48", 49]) == {"id": 7}
    assert sent == [("DELETE", f"{of_client.API_BASE}/vault/lists/7/media",
                     {"json_body": {"mediaIds": [48, 49]}})], sent


def _of_client(existing):
    c = OFClient.__new__(OFClient)
    c.vault_media_lookup_hash = lambda *_a, **_k: existing
    return c


def _fansly_client(mid: int, *, readback: bool = True):
    def request(method, path, **_kw):
        if path == "/media/upload/create":
            return {"id": "up1", "parts": [{"index": 0, "uploadUrl": "https://s3.invalid/p0"}], "partSize": 1 << 20}
        if path == "/media/upload/up1":
            return {"status": FanslyShimClient._UPLOAD_STATUS_READY, "mediaId": str(mid)}
        if path == "/media":
            return [{"id": str(mid), "type": 1, "width": 10, "height": 10}] if readback else []
        return {}

    session = SimpleNamespace(put=lambda *_a, **_k: SimpleNamespace(ok=True, headers={"ETag": "e0"}),
                              close=lambda: None, proxies={})
    c = FanslyShimClient.__new__(FanslyShimClient)
    c._request, c._upload_session, c.timeout = request, lambda: session, 30
    c.http = SimpleNamespace(proxies={})
    return c


def _fanvue_client(account_id: str):
    uuid = str(_uuid4())

    def request(method, path, **_kw):
        return {"uploadId": "up1", "partSize": 1 << 20, "mediaUuid": uuid} if method == "POST" else {"status": "ready"}

    c = FanvueShimClient.__new__(FanvueShimClient)
    c._account_id, c._request, c._put_part = account_id, request, lambda *_a: "e0"
    c.api = SimpleNamespace(clock=lambda: 0.0, sleep=lambda _s: None)
    c._get = lambda *_a, **_k: {"uuid": uuid, "mediaType": "image", "status": "ready",
                                "variants": [{"variantType": "main", "url": "https://cdn.invalid/m.jpg"}]}
    return c


async def _route_upload(account_id: str, client) -> dict:
    from starlette.datastructures import Headers, UploadFile

    async def no_invalidate(_aid):
        return 0

    saved = server._get_client, server._current_aid, vault_cache.invalidate
    server._get_client, server._current_aid = (lambda *a, **k: client), (lambda: account_id)
    vault_cache.invalidate = no_invalidate
    try:
        return await server.of_upload_media(UploadFile(
            io.BytesIO(b"img"), filename="fresh.jpg", headers=Headers({"content-type": "image/jpeg"})))
    finally:
        server._get_client, server._current_aid, vault_cache.invalidate = saved


async def _filed(account_id: str, folder: int, media_id: int) -> bool:
    _OF.reset()
    out = await api.add_to_of_folder(folder, {"account_id": account_id, "media_ids": [media_id]})
    return out["added"] == 1 and _OF.calls == [("add_media_to_vault_list", folder, [media_id])]


async def case_a_fresh_upload_files_into_a_folder_on_every_platform():
    uploads = {
        "acc_up_of": lambda: _of_client({"id": 700, "type": "video"}),
        "acc_up_fansly": lambda: _fansly_client(701),
        "acc_up_fanvue": lambda: _fanvue_client("acc_up_fanvue"),
    }
    for i, (aid, client) in enumerate(uploads.items()):
        await _seed_item(aid, 600 + i)
        out = await _route_upload(aid, client())
        fresh = int(out["vault_id"])

        assert await _filed(aid, 7100 + i, fresh), (aid, out, _OF.calls)
        async with get_session() as s:
            row = await s.get(VaultItem, (aid, fresh))
        assert row is not None and row.removed_at is None, aid
        assert row.kind == ("video" if aid == "acc_up_of" else "photo"), (aid, row.kind)


async def case_an_of_dedupe_hit_keyed_media_id_files_too():
    aid = "acc_up_of"
    await _seed_item(aid, 710)
    out = await _route_upload(aid, _of_client({"mediaId": "711", "type": "video"}))
    assert out["vault_id"] == "711" and await _filed(aid, 7150, 711), out


async def case_fanvue_media_uploaded_by_another_model_is_still_refused():
    mine, theirs = "acc_up_fanvue_mine", "acc_up_fanvue_other"
    await _seed_item(mine, 801)
    await _seed_item(theirs, 802)
    alias = int((await _route_upload(theirs, _fanvue_client(theirs)))["vault_id"])
    _OF.reset()

    detail = await _route_refused(api.add_to_of_folder(7200, {"account_id": mine, "media_ids": [801, alias]}))

    assert detail is not None and detail.get("error") == "not_in_mirror", detail
    assert detail.get("media_ids") == [alias] and not _OF.touched(), (detail, _OF.calls)
    async with get_session() as s:
        assert await s.get(VaultItem, (mine, alias)) is None, "the seed belongs to the uploader only"
        assert await s.get(VaultItem, (theirs, alias)) is not None


async def case_uploads_without_a_matching_readback_seed_nothing():
    aid = "acc_up_of"
    await _seed_item(aid, 900)
    claim = {"vault_id": None, "ready": True, "send_with": [{"processId": "p1"}], "deduped": False,
             "claim": {"processId": "p1"}}
    out = await _route_upload(aid, SimpleNamespace(upload_media=lambda *_a, **_k: claim))
    assert out == claim, "the response is upload_media's answer, unchanged"
    await _route_upload(aid, _of_client({"id": 902, "isHidden": True}))
    await _route_upload("acc_up_fansly", _fansly_client(905, readback=False))
    async with get_session() as s:
        ids = set((await s.execute(select(VaultItem.media_id)
                                   .where(VaultItem.account_id.in_([aid, "acc_up_fansly"])))).scalars())
    assert not ids & {902, 905}, ids


async def case_a_seed_never_overwrites_a_collected_row():
    aid = "acc_up_fansly"
    await _seed_item(aid, 950)
    await _seed_item(aid, 951)
    async with get_session() as s:
        row = await s.get(VaultItem, (aid, 950))
        row.description, row.removed_at = "described", datetime(2026, 1, 1)
        await s.commit()

    await _route_upload(aid, _fansly_client(950))

    async with get_session() as s:
        row = await s.get(VaultItem, (aid, 950))
    assert (row.description, row.removed_at, row.kind) == ("described", datetime(2026, 1, 1), "photo"), row


async def case_a_never_collected_account_gets_no_seed():
    await _route_upload(_FRESH, _of_client({"id": 960, "type": "video"}))
    async with get_session() as s:
        n = await s.scalar(select(func.count()).select_from(VaultItem).where(VaultItem.account_id == _FRESH))
    assert n == 0, "one seeded row would flip the grid off the live read and make the guard refuse the rest"
    assert await _refused(_FRESH, [960, 961]) is None


async def case_an_all_tombstoned_account_stays_on_the_live_read_and_keeps_refusing_unknown_ids():
    aid = "acc_up_tomb"
    await _seed_item(aid, 970)
    async with get_session() as s:
        (await s.get(VaultItem, (aid, 970))).removed_at = datetime(2026, 1, 1)
        await s.commit()

    await _route_upload(aid, _of_client({"id": 971, "type": "video"}))

    async with get_session() as s:
        assert await s.get(VaultItem, (aid, 971)) is None, "a seed here flips the grid onto one tile"
    assert not await vault_ingest.has_live_mirror(aid)
    assert await _refused(aid, [971]) is not None


async def _seed_fixtures():
    async with get_session() as s:
        for aid in (_MINE, _THEIRS, _FRESH, *_PLATFORM):
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid, nickname=aid, color="#aaaaaa"))
        await s.commit()


_harness.run(
    _seed_fixtures,
    case_foreign_id_is_refused,
    case_own_ids_pass,
    case_partial_selection_is_refused_whole,
    case_uncollected_account_is_let_through,
    case_empty_list_is_not_an_error,
    case_a_hidden_media_is_still_ours,
    case_route_of_folder_create_refuses,
    case_route_of_folder_add_refuses,
    case_route_hide_refuses,
    case_route_publish_refuses,
    case_route_of_folder_create_passes_own_ids,
    case_route_of_folder_remove_refuses,
    case_route_of_folder_remove_passes_own_ids,
    case_client_removes_from_folder,
    case_a_fresh_upload_files_into_a_folder_on_every_platform,
    case_an_of_dedupe_hit_keyed_media_id_files_too,
    case_fanvue_media_uploaded_by_another_model_is_still_refused,
    case_uploads_without_a_matching_readback_seed_nothing,
    case_a_seed_never_overwrites_a_collected_row,
    case_a_never_collected_account_gets_no_seed,
    case_an_all_tombstoned_account_stays_on_the_live_read_and_keeps_refusing_unknown_ids,
)
