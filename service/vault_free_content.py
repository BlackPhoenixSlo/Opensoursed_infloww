from __future__ import annotations

import logging
import asyncio
import re
from contextlib import contextmanager
from urllib.parse import urlsplit

from sqlalchemy import delete, exists, insert, literal, select

from db.engine import get_session
from db.models import VaultFolder, VaultFolderItem, VaultItem

NAME = "Approved free content"
CREATED_BY = "agency_approved_free"
log = logging.getLogger(__name__)


async def ensure_folder(account_id: str) -> int:
    predicate = (VaultFolder.account_id == account_id, VaultFolder.created_by == CREATED_BY,
                 VaultFolder.deleted_at.is_(None))
    async with get_session() as s:
        existing = (await s.execute(select(VaultFolder.id).where(*predicate))).scalar_one_or_none()
        if existing is not None:
            return int(existing)
        res = await s.execute(insert(VaultFolder).from_select(
            ["account_id", "name", "created_by"],
            select(literal(account_id), literal(NAME), literal(CREATED_BY)).where(
                ~exists(select(VaultFolder.id).where(*predicate)))))
        folder_id = (await s.execute(select(VaultFolder.id).where(*predicate))).scalar_one()
        if res.rowcount:
            await s.execute(delete(VaultFolderItem).where(
                VaultFolderItem.account_id == account_id, VaultFolderItem.folder_id == folder_id))
        await s.commit()
    return int(folder_id)


async def approved_ids(account_id: str, media_ids: list[int] | None = None) -> set[int]:
    if media_ids == []:
        return set()
    query = (select(VaultFolderItem.media_id)
             .join(VaultFolder, VaultFolder.id == VaultFolderItem.folder_id)
             .join(VaultItem, (VaultItem.account_id == VaultFolderItem.account_id)
                   & (VaultItem.media_id == VaultFolderItem.media_id))
             .where(VaultFolder.account_id == account_id, VaultFolderItem.account_id == account_id,
                    VaultFolder.created_by == CREATED_BY, VaultFolder.deleted_at.is_(None),
                    VaultItem.removed_at.is_(None)))
    if media_ids is not None:
        query = query.where(VaultFolderItem.media_id.in_(media_ids))
    async with get_session() as s:
        return set((await s.execute(query)).scalars())


class UnapprovedFreeContent(Exception):
    pass


async def require_approved(account_id: str, media_ids: list[int]) -> None:
    if not media_ids:
        return
    try:
        approved = await approved_ids(account_id, media_ids)
    except Exception as exc:
        log.exception("free content approval unreadable account=%s", account_id)
        raise UnapprovedFreeContent() from exc
    if set(media_ids) - approved:
        raise UnapprovedFreeContent()


@contextmanager
def sending(account_id: str):
    from of_client import OUTBOUND_WRITE_GUARD
    loop = asyncio.get_running_loop()

    def check(aid, method, url, body):
        if method != "POST" or not re.fullmatch(r"/api2/v2/chats/\d+/messages", urlsplit(url).path):
            return
        if str(aid) != str(account_id) or not isinstance(body, dict):
            raise UnapprovedFreeContent()
        ids = body.get("previews") if float(body.get("price") or 0) > 0 else body.get("mediaFiles")
        if ids:
            asyncio.run_coroutine_threadsafe(require_approved(account_id, list(ids)), loop).result()

    token = OUTBOUND_WRITE_GUARD.set(check)
    try:
        yield
    finally:
        OUTBOUND_WRITE_GUARD.reset(token)
