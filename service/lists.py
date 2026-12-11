from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import delete, select, update

from db.engine import get_session
from db.models import List as ListModel
from db.models import ListMember
import relay_cache
from auth import assert_account_owned
from audiences import (
    MASSDMEXCLUDE_LIST,
    _LIST_PAGE,
    _page_all,
)

log = logging.getLogger("of-relay.lists")
router = APIRouter()


# MASSDMEXCLUDE skips every mass send, priced or not; kind=ppv from an old client lands on the same list
_KIND_TO_NAME = {"ppv": MASSDMEXCLUDE_LIST, "dm": MASSDMEXCLUDE_LIST}


def _list_name_for(kind: str) -> str:
    name = _KIND_TO_NAME.get((kind or "dm").strip().lower())
    if name is None:
        raise HTTPException(status_code=400, detail="kind must be 'ppv' or 'dm'")
    return name


async def _system_exclude_list(s, account_id: str, name: str, *, create: bool):
    row = (await s.execute(
        select(ListModel).where(
            ListModel.account_id == account_id,
            ListModel.kind == "exclude",
            ListModel.name == name,
        ).order_by(ListModel.id).limit(1)
    )).scalar_one_or_none()
    if row is not None:
        return row
    if name == MASSDMEXCLUDE_LIST:
        legacy = (await s.execute(
            select(ListModel).where(
                ListModel.account_id == account_id,
                ListModel.kind == "exclude",
                ListModel.is_system.is_(True),
                ListModel.name != MASSDMEXCLUDE_LIST,
                ListModel.name != "MASSppvEXCLUDE",
            ).order_by(ListModel.id).limit(1)
        )).scalar_one_or_none()
        if legacy is not None:
            legacy.name = MASSDMEXCLUDE_LIST
            return legacy
    if not create:
        return None
    row = ListModel(
        account_id=account_id, name=name,
        kind="exclude", is_system=True, of_list_id=None,
    )
    s.add(row)
    await s.flush()
    return row


@router.get("/admin/do-not-mass")
async def get_do_not_mass(
    account_id: str = Query(...), fan_id: int = Query(...), kind: str = Query("dm"),
) -> dict[str, Any]:
    """Is this fan on the account's MASSDMEXCLUDE list?"""
    assert_account_owned(account_id)
    name = _list_name_for(kind)
    async with get_session() as s:
        row = await _system_exclude_list(s, account_id, name, create=False)
        if row is None:
            return {"do_not_mass": False}
        hit = (await s.execute(
            select(ListMember.fan_id).where(
                ListMember.list_id == row.id,
                ListMember.fan_id == int(fan_id),
            )
        )).first()
        return {"do_not_mass": hit is not None}


def _resolve_of_list_id(all_lists: list[dict], name: str) -> int | None:
    want = name.strip().lower()
    for lst in all_lists:
        if str(lst.get("name", "")).strip().lower() == want:
            lid = lst.get("id")
            try:
                return int(lid) if lid is not None else None
            except (TypeError, ValueError):
                return None
    return None


# Additive only: OF lists are hand-editable, local DB is authoritative just for send-time exclusion; pinning is cosmetic so a pin failure keeps ok
def _reconcile_of_pair_blocking(client, targets: list[dict]) -> dict[str, dict]:
    all_lists = _page_all(lambda off: client.get_lists(limit=_LIST_PAGE, offset=off))
    out: dict[str, dict] = {}
    for t in targets:
        name = t["name"]
        members = t.get("members") or []
        res = {"of_list_id": None, "created": False, "pinned": False,
               "added": 0, "add_failed": 0, "ok": False}
        lid = _resolve_of_list_id(all_lists, name)
        if lid is None:
            created = client.create_list(name)
            lid = created.get("id") if isinstance(created, dict) else None
            try:
                lid = int(lid) if lid is not None else None
            except (TypeError, ValueError):
                lid = None
            res["created"] = lid is not None
        res["of_list_id"] = lid
        if lid is None:
            out[name] = res
            continue
        try:
            client.set_list_pinned_to_chat(lid, True)
            res["pinned"] = True
        except Exception:
            log.warning("mass_exclude[%s]: OF pin failed (non-fatal) list=%s",
                        name, lid, exc_info=True)
        for m in members:
            try:
                client.add_user_to_list(lid, int(m))
                res["added"] += 1
            except Exception:
                res["add_failed"] += 1
                log.warning("mass_exclude[%s]: OF backfill add %s failed", name, m,
                            exc_info=True)
        res["ok"] = res["add_failed"] == 0
        out[name] = res
    return out


async def _ensure_pair_rows(s, account_id: str, *, create: bool) -> dict[str, ListModel | None]:
    dm = await _system_exclude_list(s, account_id, MASSDMEXCLUDE_LIST, create=create)
    return {MASSDMEXCLUDE_LIST: dm}


async def _snapshot_pair(s, rows: dict[str, ListModel | None]) -> dict[str, dict]:
    snap: dict[str, dict] = {}
    for name, row in rows.items():
        if row is None:
            continue
        members = [int(x) for x in (await s.execute(
            select(ListMember.fan_id).where(ListMember.list_id == int(row.id)),
        )).scalars().all()]
        snap[name] = {"local_id": int(row.id), "of_list_id": row.of_list_id,
                      "members": members}
    return snap


async def _persist_of_list_ids(updates: dict[int, int]) -> None:
    if not updates:
        return
    async with get_session() as s:
        for local_id, of_list_id in updates.items():
            await s.execute(update(ListModel).where(ListModel.id == int(local_id))
                            .values(of_list_id=int(of_list_id)))


async def _sync_do_not_mass(account_id: str, fan_id: int, name: str, *, add: bool) -> dict[str, Any]:
    async with get_session() as s:
        rows = await _ensure_pair_rows(s, account_id, create=add)
        target = rows.get(name)
        if target is None:
            return {"do_not_mass": False, "of_synced": True, "of_list_id": None}
        target_local_id = int(target.id)
        if add:
            exists = (await s.execute(select(ListMember.fan_id).where(
                ListMember.list_id == target_local_id, ListMember.fan_id == int(fan_id),
            ))).first()
            if exists is None:
                s.add(ListMember(list_id=target_local_id, fan_id=int(fan_id)))
        else:
            await s.execute(delete(ListMember).where(
                ListMember.list_id == target_local_id, ListMember.fan_id == int(fan_id),
            ))
        await s.flush()
        snap = await _snapshot_pair(s, rows)

    target_of_list_id = snap[name]["of_list_id"]
    both_synced = all(v["of_list_id"] is not None for v in snap.values())

    of_synced = True
    try:
        import automation_executor as ax
        client = await asyncio.to_thread(ax._make_client, account_id)

        # Never reconcile/create on a remove
        if not add:
            if target_of_list_id is not None:
                await asyncio.to_thread(client.remove_user_from_list, target_of_list_id, int(fan_id))
        elif both_synced:
            await asyncio.to_thread(client.add_user_to_list, target_of_list_id, int(fan_id))
        else:
            targets = [{"name": n, "members": snap[n]["members"]} for n in snap]
            result = await asyncio.to_thread(_reconcile_of_pair_blocking, client, targets)
            updates = {snap[n]["local_id"]: result[n]["of_list_id"]
                       for n in snap if result.get(n, {}).get("of_list_id") is not None}
            await _persist_of_list_ids(updates)
            target_res = result.get(name, {})
            target_of_list_id = target_res.get("of_list_id")
            of_synced = bool(target_res.get("ok"))
    except Exception:
        of_synced = False
        log.warning("mass_exclude[%s]: OF sync failed (local change kept) account=%s fan=%s",
                    name, account_id, fan_id, exc_info=True)
    try:
        relay_cache.invalidate_user(account_id, fan_id)
    except Exception:  # noqa: BLE001
        log.debug("get_user invalidation skipped", exc_info=True)

    return {"do_not_mass": add, "of_synced": of_synced, "of_list_id": target_of_list_id}


@router.post("/admin/do-not-mass")
async def add_do_not_mass(
    account_id: str = Query(...), fan_id: int = Query(...), kind: str = Query("dm"),
) -> dict[str, Any]:
    """Add a fan to MASSDMEXCLUDE — seeds the local list AND, on first use, the
    pinned OnlyFans list of the same name, backfilling existing members."""
    assert_account_owned(account_id)
    return await _sync_do_not_mass(account_id, int(fan_id), _list_name_for(kind), add=True)


@router.delete("/admin/do-not-mass")
async def remove_do_not_mass(
    account_id: str = Query(...), fan_id: int = Query(...), kind: str = Query("dm"),
) -> dict[str, Any]:
    """Take a fan off MASSDMEXCLUDE."""
    assert_account_owned(account_id)
    return await _sync_do_not_mass(account_id, int(fan_id), _list_name_for(kind), add=False)


@router.post("/admin/mass-exclude/sync")
async def sync_mass_exclude(account_id: str = Query(...)) -> dict[str, Any]:
    """Idempotent repair: ensure MASSdmEXCLUDE exists as a pinned OnlyFans list
    for the account and additively backfill it from its local members, persisting any newly-resolved of_list_id. Heals accounts stranded by a
    failed/never-run first sync (local member, of_list_id NULL, no OF list) WITHOUT
    an operator having to re-toggle a fan. Safe to run for every account on deploy —
    the local rows are seeded empty if absent, but no fan is ever added to a list the
    operator didn't populate. Returns per-list status."""
    assert_account_owned(account_id)
    async with get_session() as s:
        rows = await _ensure_pair_rows(s, account_id, create=True)
        snap = await _snapshot_pair(s, rows)

    try:
        import automation_executor as ax
        client = await asyncio.to_thread(ax._make_client, account_id)
        targets = [{"name": n, "members": snap[n]["members"]} for n in snap]
        result = await asyncio.to_thread(_reconcile_of_pair_blocking, client, targets)
    except Exception:
        log.warning("mass_exclude sync: OF unreachable account=%s", account_id, exc_info=True)
        return {"account_id": account_id, "of_synced": False, "lists": {}}

    updates = {snap[n]["local_id"]: result[n]["of_list_id"]
               for n in snap if result.get(n, {}).get("of_list_id") is not None}
    await _persist_of_list_ids(updates)
    return {
        "account_id": account_id,
        "of_synced": all(r.get("ok") for r in result.values()),
        "lists": result,
    }


