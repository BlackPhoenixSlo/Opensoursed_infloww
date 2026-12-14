from __future__ import annotations

import json
import logging

from sqlalchemy import delete, func, select

import vault_settings
from db.engine import get_session
from db.of_writer import immediate_session
from db.models import Account, VaultAccountSetting, VaultFolder, VaultFolderItem, VaultItem
from vault_ai_effective import overrides
from vault_standard_rules import PREFIX, REVIEW, categories, classify, key, parse_key

log = logging.getLogger(__name__)
BATCH = 250


class CategoryMediaType(ValueError):

    def __init__(self, kind: str) -> None:
        super().__init__("category_media_type")
        self.kind = kind


async def _ensure(s, account_id: str, review_only: bool) -> dict[str, VaultFolder]:
    query = select(VaultFolder).where(VaultFolder.account_id == account_id,
        VaultFolder.deleted_at.is_(None), VaultFolder.created_by.startswith(PREFIX))
    if review_only:
        query = query.where(VaultFolder.created_by.in_([key("photo", REVIEW), key("video", REVIEW)]))
    rows = (await s.scalars(query)).all()
    by_key = {r.created_by: r for r in rows}
    for kind, group in (("photo", "Photos"), ("video", "Videos")):
        for slug, label in categories(kind):
            if review_only and slug != REVIEW:
                continue
            marker = key(kind, slug)
            if marker not in by_key:
                folder = VaultFolder(account_id=account_id, name=f"{group} / {label}", created_by=marker)
                s.add(folder)
                by_key[marker] = folder
    await s.flush()
    return by_key


async def _place(s, account_id: str, folders: dict, items: list) -> None:
    if not items:
        return
    ids = [i.media_id for i in items]
    folder_ids = [f.id for f in folders.values()]
    rows = (await s.execute(select(VaultFolderItem.media_id, VaultFolderItem.folder_id).where(
        VaultFolderItem.account_id == account_id, VaultFolderItem.media_id.in_(ids),
        VaultFolderItem.folder_id.in_(folder_ids)))).all()
    existing: dict[int, set[int]] = {}
    for mid, fid in rows:
        existing.setdefault(mid, set()).add(fid)
    for item in items:
        wanted = {folders[marker].id for slug in classify(item)
                  if (marker := key(item.kind, slug)) in folders}
        current = existing.get(item.media_id, set())
        if current - wanted:
            await s.execute(delete(VaultFolderItem).where(
                VaultFolderItem.account_id == account_id, VaultFolderItem.media_id == item.media_id,
                VaultFolderItem.folder_id.in_(current - wanted)))
        for fid in wanted - current:
            s.add(VaultFolderItem(account_id=account_id, media_id=item.media_id, folder_id=fid))


async def sync(account_id: str, media_ids: list[int] | None = None) -> int:
    if not await vault_settings.on(account_id, "standard_folders"):
        return 0
    after, count = -1, 0
    # No unique name constraint on legacy folders: BEGIN IMMEDIATE before the first read serializes creation across workers.
    while True:
        async with immediate_session() as s:
            if await s.scalar(select(Account.id).where(Account.id == account_id)) is None:
                raise ValueError("account_not_found")
            settings = await s.get(VaultAccountSetting, account_id)
            if settings is None or not settings.standard_folders:
                return count
            folders = await _ensure(s, account_id, settings.hide_standard_folders)
            q = select(VaultItem).where(VaultItem.account_id == account_id, VaultItem.media_id > after)
            if media_ids is not None:
                q = q.where(VaultItem.media_id.in_(media_ids))
            items = list((await s.scalars(q.order_by(VaultItem.media_id).limit(BATCH))).all())
            await _place(s, account_id, folders, items)
        count += len(items)
        if len(items) < BATCH:
            return count
        after = items[-1].media_id


# A placement failure must not fail a successful paid description into inviting a second payment; refresh retries placement.
async def after_analysis(account_id: str, media_id: int) -> None:
    try:
        await sync(account_id, [media_id])
    except Exception:
        log.exception("Standard folder placement failed account=%s media=%s; refresh retries", account_id, media_id)


async def listing(account_id: str) -> dict:
    settings = await vault_settings.load(account_id)
    if not settings["standard_folders"] or settings["hide_standard_folders"]:
        return {"list": [], "pending": 0}
    async with get_session() as s:
        rows = (await s.execute(select(VaultFolder.id, VaultFolder.created_by, func.count(VaultItem.media_id))
            .outerjoin(VaultFolderItem, (VaultFolderItem.folder_id == VaultFolder.id)
                       & (VaultFolderItem.account_id == account_id))
            .outerjoin(VaultItem, (VaultItem.media_id == VaultFolderItem.media_id)
                       & (VaultItem.account_id == account_id) & VaultItem.removed_at.is_(None))
            .where(VaultFolder.account_id == account_id, VaultFolder.deleted_at.is_(None),
                   VaultFolder.created_by.startswith(PREFIX))
            .group_by(VaultFolder.id, VaultFolder.created_by))).all()
        pending = await s.scalar(select(func.count()).select_from(VaultItem).where(
            VaultItem.account_id == account_id, VaultItem.removed_at.is_(None),
            VaultItem.kind.in_(("photo", "video")),
            (VaultItem.describe_status.is_(None) | (VaultItem.describe_status != "described"))))
    by_key = {marker: (fid, n) for fid, marker, n in rows}
    result = []
    for kind in ("photo", "video"):
        for slug, label in categories(kind):
            found = by_key.get(key(kind, slug))
            if found:
                result.append({"id": found[0], "kind": kind, "slug": slug, "name": label,
                               "items": found[1], "priceable": slug != REVIEW})
    return {"list": result, "pending": pending or 0}


async def remember(s, account_id: str, folder: VaultFolder, ids: list[int], included: bool) -> None:
    parsed = parse_key(folder.created_by)
    if parsed is None:
        return
    items = list((await s.scalars(select(VaultItem).where(
        VaultItem.account_id == account_id, VaultItem.media_id.in_(ids)).with_for_update())).all())
    if included and any(item.kind != parsed[0] for item in items):
        raise CategoryMediaType(parsed[0])
    for item in items:
        ov = dict(overrides(item))
        choices = dict(ov.get("_standard_folders") or {})
        choices[folder.created_by] = included
        if included and parsed[1] != REVIEW:
            choices[key(parsed[0], REVIEW)] = False
        ov["_standard_folders"] = choices
        item.operator_overrides_json = json.dumps(ov)
