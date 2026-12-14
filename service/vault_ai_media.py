from __future__ import annotations

import json
import re
from typing import Any, Collection, Iterable

from sqlalchemy import and_, case, func, select
from sqlalchemy.sql.elements import ColumnElement

import vault_ai_brief
import vault_jev_rules
import vault_mirror
import vault_scripts
from db.engine import get_session
from db.models import VaultFolder, VaultFolderItem, VaultItem

LIMITS: dict[str, int] = {"photo": 1000, "video": 500}
TOTAL = sum(LIMITS.values())

CUSTOM_WORD = re.compile(r"custom", re.IGNORECASE)
REASONS = ("custom_folder", "other_person")


def custom_name(name: Any) -> bool:
    return isinstance(name, str) and bool(CUSTOM_WORD.search(name))


def of_folder_names(states_json: str | None) -> list[str]:
    try:
        states = json.loads(states_json) if states_json else []
    except (TypeError, ValueError):
        return []
    if not isinstance(states, list):
        return []
    return [s["name"] for s in states if isinstance(s, dict) and s.get("hasMedia") and isinstance(s.get("name"), str)]


_STATES = func.json_extract(vault_jev_rules.json_or_empty(VaultItem.raw_json), "$.listStates")


def reason(of_names: Iterable[str], in_custom_vf: bool, fields: dict) -> str | None:
    if in_custom_vf or any(custom_name(n) for n in of_names):
        return "custom_folder"
    return "other_person" if vault_scripts.partner_evidence(fields) else None


async def _custom_vf_items(s, account_id: str) -> set[int]:
    rows = (await s.execute(
        select(VaultFolderItem.media_id, VaultFolder.name)
        .join(VaultFolder, and_(VaultFolder.id == VaultFolderItem.folder_id,
                                VaultFolder.account_id == VaultFolderItem.account_id))
        .where(VaultFolderItem.account_id == account_id, VaultFolder.deleted_at.is_(None)))).all()
    return {int(m) for m, name in rows if custom_name(name)}


async def walk(account_id: str, *, whole: bool = False) -> tuple[set[int], dict[int, str]]:
    keep: set[int] = set()
    out: dict[int, str] = {}
    async with get_session() as s:
        custom_vf = await _custom_vf_items(s, account_id)
        for kind, n in LIMITS.items():
            got = 0
            result = await s.stream(
                select(VaultItem.media_id, _STATES, VaultItem.ai_fields_json)
                .where(VaultItem.account_id == account_id, VaultItem.removed_at.is_(None), VaultItem.kind == kind)
                .order_by(VaultItem.created_at.desc(), VaultItem.media_id.desc()))
            try:
                async for mid, states, fields_json in result:
                    if got >= n and not whole:
                        break
                    mid = int(mid)
                    why = reason(of_folder_names(states), mid in custom_vf, vault_ai_brief.load_fields(fields_json))
                    if why is not None:
                        out[mid] = why
                    elif got < n:
                        keep.add(mid)
                        got += 1
            finally:
                await result.close()
    return keep, out


async def ids(account_id: str) -> set[int]:
    return (await walk(account_id))[0]


def member(account_id: str, media_ids: Collection[int]) -> ColumnElement[bool]:
    return and_(VaultItem.account_id == account_id, VaultItem.removed_at.is_(None),
                VaultItem.media_id.in_(sorted(int(m) for m in media_ids)))


async def in_ai_media(account_id: str) -> ColumnElement[bool]:
    return member(account_id, await ids(account_id))


async def summary(account_id: str, allowed_folders: Collection[int] | None = None) -> dict[str, int]:
    described = func.sum(case((VaultItem.describe_status == "described", 1), else_=0))
    keep, out = await walk(account_id)
    visible = vault_mirror.visible_to(allowed_folders)
    async with get_session() as s:
        rows = (await s.execute(
            select(VaultItem.kind, func.count(), described)
            .where(member(account_id, keep), visible).group_by(VaultItem.kind))).all()
        if allowed_folders is not None and out:
            visible_skipped = await s.scalars(select(VaultItem.media_id).where(member(account_id, out), visible))
            out = {mid: out[mid] for mid in visible_skipped}
    by_kind = {str(k): (int(n or 0), int(d or 0)) for k, n, d in rows}
    photos, videos = by_kind.get("photo", (0, 0)), by_kind.get("video", (0, 0))
    return {"photos": photos[0], "videos": videos[0], "total": photos[0] + videos[0],
            "described": photos[1] + videos[1], "described_photos": photos[1], "described_videos": videos[1],
            "photo_limit": LIMITS["photo"], "video_limit": LIMITS["video"],
            "left_out_customs": sum(1 for v in out.values() if v == "custom_folder"),
            "left_out_other_person": sum(1 for v in out.values() if v == "other_person")}
