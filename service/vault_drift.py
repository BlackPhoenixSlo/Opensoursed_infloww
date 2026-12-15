from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select

import automation_executor as ax
import platforms
import relay_coalesce
import vault_cache
import vault_collect
import vault_ingest
import vault_runs
from db.engine import get_session
from db.models import VaultItem
from jsonsafe import load_json
from vault_of_folders_decide import next_folder_ids, parse_folder_ids

log = logging.getLogger("of-relay.vault_drift")

CHECK_COOLDOWN_S = 60.0
LISTS_LIMIT = 50
MAX_REPAIR_FOLDERS = 5
REPAIR_MAX_PAGES = 20
ALL_MAX_PAGES = 5
PAGE_SIZE = 100
PAGE_SLEEP_S = 0.15

Counts4 = tuple[int, int, int, int]

_last_check_at: dict[str, float] = {}
_last_synced_sig: dict[str, dict[str, Counts4]] = {}
_pending_plan: dict[tuple[str, frozenset[int] | None], tuple[float, "DriftPlan"]] = {}
_all_resume_offset: dict[str, int] = {}

_PLAN_TTL_S = 120.0


def _supported_platform(account_id: str) -> bool:
    return platforms.for_account(account_id).key == "onlyfans"


def _allowed_key(allowed: set[int] | None) -> frozenset[int] | None:
    return frozenset(allowed) if allowed is not None else None


def counts4(d: dict[str, Any] | None) -> Counts4:
    if not isinstance(d, dict):
        return (0, 0, 0, 0)
    return (
        int(d.get("photosCount") or 0),
        int(d.get("videosCount") or 0),
        int(d.get("gifsCount") or 0),
        int(d.get("audiosCount") or 0),
    )


@dataclass
class DriftPlan:
    sync_all: bool = False
    all_shrank: bool = False
    drifted_folders: list[int] = field(default_factory=list)
    shrank_folders: set[int] = field(default_factory=set)
    live_all: Counts4 | None = None
    live_folders: dict[int, Counts4] = field(default_factory=dict)

    @property
    def drifted(self) -> bool:
        return self.sync_all or bool(self.drifted_folders)


def detect_drift(
    live_resp: dict[str, Any] | None,
    mirror_all: Counts4,
    mirror_folders: dict[int, Counts4],
    *,
    last_synced: dict[str, Counts4] | None = None,
    allowed: set[int] | None = None,
    active_folder_id: int | None = None,
) -> DriftPlan:
    plan = DriftPlan()
    if not isinstance(live_resp, dict):
        return plan
    seen_sig = last_synced or {}

    if allowed is None and isinstance(live_resp.get("all"), dict):
        live_all = counts4(live_resp["all"])
        plan.live_all = live_all
        if live_all != mirror_all and live_all != seen_sig.get("all"):
            plan.sync_all = any(l > m for l, m in zip(live_all, mirror_all))
            plan.all_shrank = any(l < m for l, m in zip(live_all, mirror_all))

    drifted: list[int] = []
    for f in live_resp.get("list") or []:
        if not isinstance(f, dict) or f.get("type") != "custom":
            continue
        fid = f.get("id")
        if not isinstance(fid, int):
            continue
        if allowed is not None and fid not in allowed:
            continue
        live_c = counts4(f)
        plan.live_folders[fid] = live_c
        mir_c = mirror_folders.get(fid, (0, 0, 0, 0))
        if live_c == (0, 0, 0, 0) and mir_c == (0, 0, 0, 0):
            continue
        if live_c != mir_c and live_c != seen_sig.get(str(fid)):
            drifted.append(fid)
            if any(l < m for l, m in zip(live_c, mir_c)):
                plan.shrank_folders.add(fid)

    if active_folder_id is not None and active_folder_id in drifted:
        drifted.remove(active_folder_id)
        drifted.insert(0, active_folder_id)
    plan.drifted_folders = drifted
    return plan


def reset_state(account_id: str | None = None) -> None:
    if account_id is None:
        _last_check_at.clear()
        _last_synced_sig.clear()
        _pending_plan.clear()
        _all_resume_offset.clear()
    else:
        _last_check_at.pop(account_id, None)
        _last_synced_sig.pop(account_id, None)
        _all_resume_offset.pop(account_id, None)
        for k in [k for k in _pending_plan if k[0] == account_id]:
            _pending_plan.pop(k, None)


def _record_synced(account_id: str, key: str, sig: Counts4 | None) -> None:
    if sig is None:
        return
    _last_synced_sig.setdefault(account_id, {})[key] = sig


async def _fetch_live_lists(account_id: str) -> dict[str, Any]:
    client = await asyncio.to_thread(ax._make_client, account_id)
    t0 = datetime.utcnow()
    resp = await asyncio.to_thread(
        client.vault_lists, view="main", limit=LISTS_LIMIT, offset=0, query=None,
    )
    if isinstance(resp, dict):
        key = vault_cache.vault_lists_cache_key(view="main", limit=LISTS_LIMIT, offset=0)
        try:
            await vault_cache.put(account_id, key, resp, started_at=t0)
        except Exception:  # noqa: BLE001
            pass
    return resp if isinstance(resp, dict) else {}


async def _reconcile_folder_members(account_id: str, folder_id: int, live_ids: set[int]) -> int:
    touched = 0
    async with get_session() as s:
        items = (await s.execute(
            select(VaultItem).where(
                VaultItem.account_id == account_id,
                VaultItem.removed_at.is_(None),
            )
        )).scalars().all()
        live_map = {folder_id: live_ids}
        for item in items:
            before = parse_folder_ids(item.of_folder_ids)
            after = next_folder_ids(before, item.media_id, live_map)
            if after != before:
                item.of_folder_ids = json.dumps(after)
                touched += 1
        if touched:
            await s.commit()
    return touched


async def _sync_folder(account_id: str, client: Any, folder_id: int, *, reconcile_shrink: bool) -> dict[str, Any]:
    pages = seen = new = 0
    offset = 0
    live_ids: set[int] = set()
    complete = False
    clean_rows = True
    while pages < REPAIR_MAX_PAGES:
        resp = await asyncio.to_thread(
            client.vault_media, limit=PAGE_SIZE, offset=offset, type="all", sort="desc",
            list_id=folder_id,
        )
        pages += 1
        if not isinstance(resp, dict) or not isinstance(resp.get("list"), list):
            break
        rows = resp["list"]
        has_more = resp.get("hasMore")
        if has_more not in (True, False, None):
            break
        if not rows:
            complete = has_more is False or has_more is None
            break
        written, known = await vault_runs.upsert_page(account_id, rows, folder_id=folder_id)
        if len(written) != len(rows):
            clean_rows = False
        for _m, v in written:
            live_ids.add(int(v["media_id"]))
        seen += len(written)
        new += len(written) - len(known)
        if has_more is False or (has_more is None and len(rows) < PAGE_SIZE):
            complete = True
            break
        await asyncio.sleep(PAGE_SLEEP_S)
        offset += len(rows)
    complete = complete and clean_rows
    removed = 0
    if reconcile_shrink and complete:
        removed = await _reconcile_folder_members(account_id, folder_id, live_ids)
    return {"pages": pages, "seen": seen, "new": new, "complete": complete, "removed": removed}


async def _sync_all_newest(account_id: str, client: Any, *, start_offset: int = 0) -> dict[str, Any]:
    pages = seen = new = 0
    offset = max(0, int(start_offset))
    exhausted = False
    early_known = False
    while pages < ALL_MAX_PAGES:
        resp = await asyncio.to_thread(
            client.vault_media, limit=PAGE_SIZE, offset=offset, type="all", sort="desc",
            list_id=None,
        )
        pages += 1
        if not isinstance(resp, dict) or not isinstance(resp.get("list"), list):
            break
        rows = resp["list"]
        has_more = resp.get("hasMore")
        if has_more not in (True, False, None):
            break
        if not rows:
            exhausted = has_more is False or has_more is None
            break
        written, known = await vault_runs.upsert_page(account_id, rows, folder_id=None)
        if not written:
            break
        seen += len(written)
        fresh = len(written) - len(known)
        new += fresh
        offset += len(rows)
        if has_more is False or (has_more is None and len(rows) < PAGE_SIZE):
            exhausted = True
            break
        if fresh == 0:
            early_known = True
            break
        await asyncio.sleep(PAGE_SLEEP_S)
    return {
        "pages": pages,
        "seen": seen,
        "new": new,
        "complete": exhausted,
        "early_known": early_known,
        "next_offset": offset,
    }


async def check_drift(
    account_id: str,
    mirror_counts_fn,
    *,
    allowed: set[int] | None = None,
    active_folder_id: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    if not _supported_platform(account_id):
        return {"checked": False, "drifted": False, "reason": "unsupported_platform"}
    if not await vault_ingest.has_live_mirror(account_id):
        return {"checked": False, "drifted": False, "reason": "no_mirror"}
    now = time.monotonic()
    last = _last_check_at.get(account_id)
    if not force and last is not None and now - last < CHECK_COOLDOWN_S:
        return {"checked": False, "drifted": False, "reason": "cooldown"}

    akey = _allowed_key(allowed)

    async def _run() -> dict[str, Any]:
        _last_check_at[account_id] = time.monotonic()
        live_resp = await _fetch_live_lists(account_id)
        mirror_all, mirror_folders = await mirror_counts_fn(account_id, allowed)
        plan = detect_drift(
            live_resp,
            mirror_all,
            mirror_folders,
            last_synced=_last_synced_sig.get(account_id),
            allowed=allowed,
            active_folder_id=active_folder_id,
        )
        if plan.all_shrank and not plan.sync_all:
            if _last_synced_sig.get(account_id, {}).get("all_shrank") != plan.live_all:
                _record_synced(account_id, "all_shrank", plan.live_all)
                vault_collect.request_rewarm(account_id)
        if plan.drifted:
            _pending_plan[(account_id, akey)] = (time.monotonic(), plan)
        else:
            _pending_plan.pop((account_id, akey), None)
        return {
            "checked": True,
            "drifted": plan.drifted,
            "sync_all": plan.sync_all,
            "drifted_folders": plan.drifted_folders[:MAX_REPAIR_FOLDERS],
            "total_drifted_folders": len(plan.drifted_folders),
        }

    return await relay_coalesce.coalesce(("vault_drift_check", account_id, akey), _run)


async def repair_drift(
    account_id: str,
    mirror_counts_fn,
    *,
    allowed: set[int] | None = None,
    active_folder_id: int | None = None,
) -> dict[str, Any]:
    if not _supported_platform(account_id):
        return {"repaired": False, "reason": "unsupported_platform", "new": 0, "seen": 0, "folders_repaired": []}
    if not await vault_ingest.has_live_mirror(account_id):
        return {"repaired": False, "reason": "no_mirror", "new": 0, "seen": 0, "folders_repaired": []}

    akey = _allowed_key(allowed)

    async def _run() -> dict[str, Any]:
        cached = _pending_plan.pop((account_id, akey), None)
        plan: DriftPlan | None = None
        if cached is not None and time.monotonic() - cached[0] <= _PLAN_TTL_S:
            plan = cached[1]
        if plan is None:
            last = _last_check_at.get(account_id)
            if last is not None and time.monotonic() - last < CHECK_COOLDOWN_S:
                return {"repaired": False, "reason": "cooldown", "new": 0, "seen": 0, "folders_repaired": []}
            _last_check_at[account_id] = time.monotonic()
            live_resp = await _fetch_live_lists(account_id)
            mirror_all, mirror_folders = await mirror_counts_fn(account_id, allowed)
            plan = detect_drift(
                live_resp,
                mirror_all,
                mirror_folders,
                last_synced=_last_synced_sig.get(account_id),
                allowed=allowed,
                active_folder_id=active_folder_id,
            )

        if not plan.drifted:
            return {"repaired": False, "new": 0, "seen": 0, "folders_repaired": []}

        client = await asyncio.to_thread(ax._make_client, account_id)
        total_new = 0
        total_seen = 0
        folders_repaired: list[int] = []
        incomplete_folders: list[int] = []
        all_done = False

        if plan.sync_all and allowed is None:
            start_off = _all_resume_offset.get(account_id, 0)
            r = await _sync_all_newest(account_id, client, start_offset=start_off)
            total_new += r["new"]
            total_seen += r["seen"]
            fresh_mirror_all, fresh_mirror_folders = await mirror_counts_fn(account_id, allowed)
            if fresh_mirror_all == plan.live_all or r["complete"]:
                _all_resume_offset.pop(account_id, None)
                _record_synced(account_id, "all", plan.live_all)
                all_done = True
            elif r["early_known"] and start_off == 0:
                _all_resume_offset.pop(account_id, None)
                _record_synced(account_id, "all", plan.live_all)
                vault_collect.request_rewarm(account_id)
            else:
                _all_resume_offset[account_id] = r["next_offset"]
                vault_collect.request_rewarm(account_id)
            if fresh_mirror_all != plan.live_all:
                vault_collect.request_rewarm(account_id)
            remaining = [
                fid for fid in plan.drifted_folders
                if plan.live_folders.get(fid) != fresh_mirror_folders.get(fid, (0, 0, 0, 0))
            ]
        else:
            remaining = list(plan.drifted_folders)

        if allowed is not None:
            remaining = [fid for fid in remaining if fid in allowed]

        for fid in remaining[:MAX_REPAIR_FOLDERS]:
            r = await _sync_folder(
                account_id, client, fid,
                reconcile_shrink=fid in plan.shrank_folders,
            )
            total_new += r["new"]
            total_seen += r["seen"]
            if r["complete"]:
                folders_repaired.append(fid)
                _record_synced(account_id, str(fid), plan.live_folders.get(fid))
            else:
                incomplete_folders.append(fid)
                vault_collect.request_rewarm(account_id)

        if len(remaining) > MAX_REPAIR_FOLDERS:
            vault_collect.request_rewarm(account_id)

        try:
            await vault_cache.invalidate(account_id)
        except Exception:  # noqa: BLE001
            pass

        repaired = bool(folders_repaired or all_done) and not incomplete_folders
        log.info(
            "vault_drift repaired account=%s sync_all=%s folders=%s incomplete=%s new=%d seen=%d",
            account_id, plan.sync_all, folders_repaired, incomplete_folders, total_new, total_seen,
        )
        return {
            "repaired": repaired,
            "new": total_new,
            "seen": total_seen,
            "folders_repaired": folders_repaired,
            "incomplete_folders": incomplete_folders,
        }

    return await relay_coalesce.coalesce(("vault_drift_repair", account_id, akey), _run)
