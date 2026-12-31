from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request
from sqlalchemy import and_, case, func, literal, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import automation_executor as ax
import commit_cache
import img_wire
from of_coerce import int_or_none as _int_or_none
import of_chat_vault_slim
import vault_ai_vision
import vault_cache
import vault_ai_vision_decide
import vault_collect
import vault_collect_plan
import vault_drift
import vault_frames
import vault_mirror
import vault_of_folders
import relay_coalesce
from side_effect_gate import refuse_if_platform_lacks
import vault_ingest
import vault_jev_flags
import vault_jev_manual
import vault_jev_rules
import vault_pack_picker
import vault_runs
import vault_stills
import vault_harvest_terms
import vault_tags
import vault_folder_prices
import vault_settings
import vault_internal_folders
from vault_category_icons import router as category_icons_router
from auth import assert_account_owned
from chatters import allowed_folder_ids_for_chatter
from db.engine import get_session
from db.of_writer import immediate_session
from db.models import (
    VaultCacheRun, VaultFolder, VaultFolderItem, VaultItem, VaultOfQueryLog, list_states_text,
)
from jsonsafe import load_json
from vault_mirror import in_of_folders

log = logging.getLogger("of-relay.vault_ai_api")

# Patch the originals on vault_ai_vision: patching a re-export here does not change what the sweep calls.
_describe_running = vault_ai_vision._describe_running
describe_all = vault_ai_vision.describe_all
describe_one = vault_ai_vision.describe_one

_MAX_HIDE_PER_CALL = vault_of_folders._MAX_HIDE_PER_CALL
_OF_HIDE_CHUNK = vault_of_folders._OF_HIDE_CHUNK
_mirror_ai_folders_to_of = vault_of_folders._mirror_ai_folders_to_of
_readback_membership = vault_of_folders._readback_membership
publish_folder_to_of = vault_of_folders.publish_folder_to_of
apply_folder_plan = vault_of_folders.apply_folder_plan
hide_duplicates = vault_of_folders.hide_duplicates
_reject_foreign_media = vault_of_folders._reject_foreign_media
create_of_folder = vault_of_folders.create_of_folder
add_to_of_folder = vault_of_folders.add_to_of_folder
remove_from_of_folder = vault_of_folders.remove_from_of_folder

router = APIRouter()

_PAGE = 100                # OF vault/media caps limit at 100
_MAX_PAGES = 200          # 20k-item backstop so a stuck hasMore can't loop forever
_PAGE_SLEEP_S = 0.15      # pacing: automations bypass the relay's priority lane
_SOFT_DENY = {"list": [], "hasMore": False, "source": "mirror"}


async def visible_ids(account_id: str, media_ids) -> set[int]:
    ids = {int(m) for m in media_ids}
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is None or not ids:
        return ids
    return set(await commit_cache.read(
        ("visible_ids", account_id, allowed, frozenset(ids)), lambda: _load_visible_ids(account_id, ids, allowed),
        ("vault_items",)))


async def _load_visible_ids(account_id: str, ids: set[int], allowed: frozenset[int]) -> frozenset[int]:
    async with get_session() as s:
        return frozenset(m for (m,) in (await s.execute(
            select(VaultItem.media_id).where(
                VaultItem.account_id == account_id, VaultItem.media_id.in_(ids),
                vault_mirror.visible_to(allowed))
        )).all())


async def is_hidden_vault_media(account_id: str, media_id: int) -> bool:
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is None:
        return False
    return await commit_cache.read(
        ("hidden_media", account_id, allowed, media_id), lambda: _load_hidden(account_id, media_id, allowed),
        ("vault_items",))


async def _load_hidden(account_id: str, media_id: int, allowed: frozenset[int]) -> bool:
    async with get_session() as s:
        return (await s.scalar(select(VaultItem.media_id).where(
            VaultItem.account_id == account_id, VaultItem.media_id == media_id,
            ~vault_mirror.visible_to(allowed),
        ))) is not None


async def assert_media_visible(account_id: str, *media_ids: int) -> None:
    ids = {int(m) for m in media_ids}
    if ids - await visible_ids(account_id, ids):
        raise HTTPException(status_code=404, detail="not_found")


async def assert_owner_scope(account_id: str) -> None:
    if await allowed_folder_ids_for_chatter(account_id) is not None:
        raise HTTPException(status_code=403, detail={"error": "folder_not_allowed"})


async def assert_folder_visible(account_id: str, folder_id: int) -> None:
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and folder_id not in allowed:
        raise HTTPException(status_code=403, detail={"error": "folder_not_allowed"})


_warm_progress: dict[str, dict[str, Any]] = {}

async def _warm_store(client: Any, account_id: str, phase: str,
                      targets: list[tuple[Path, str]]) -> None:
    total = len(targets)
    _warm_progress[account_id] = {"phase": phase, "warmed": 0, "warm_total": total}
    for n, (path, url) in enumerate(targets, 1):
        if not path.is_file():
            data = await asyncio.to_thread(vault_stills.fetch_bytes_sync, client, url)
            if data:
                vault_stills.write(path, data)
        if n % 10 == 0 or n == total:
            _warm_progress[account_id] = {"phase": phase, "warmed": n,
                                          "warm_total": total}


def _paced_call():
    called = False

    async def call(fn: Any, **kw: Any) -> Any:
        nonlocal called
        if called:
            await asyncio.sleep(_PAGE_SLEEP_S)
        called = True
        return await asyncio.to_thread(fn, **kw)
    return call


class _Sweep:

    def __init__(self, client: Any, account_id: str, run_id: int) -> None:
        self.client, self.account_id, self.run_id = client, account_id, run_id
        self.seen: set[int] = set()
        self.warmed: set[int] = set()
        self.pages = 0
        self.videos: dict[int, tuple[datetime, str, float]] = {}

    async def batch(self, written: list) -> None:
        thumbs: list[tuple[int, str]] = []
        stills: list[tuple[int, str]] = []
        drm_posters: list[tuple[int, list[str]]] = []
        fresh: set[int] = set()
        for m, vals in written:
            mid = vals["media_id"]
            self.seen.add(mid)
            if mid in self.warmed or mid in fresh:
                continue
            fresh.add(mid)
            if vals.get("thumb_url"):
                thumbs.append((mid, vals["thumb_url"]))
            # The full-FRAME preview, warmed while the listed URL is still signed: a lazy miss later costs an OF re-lookup.
            still = vault_frames.describe_image_of(
                m.get("files") if isinstance(m.get("files"), dict) else {})
            if still:
                stills.append((mid, still))
            if m.get("type") == "video":
                vurl = vault_frames.video_url(m)
                if vurl:
                    self.videos[mid] = (vals.get("created_at") or datetime.min, vurl,
                                        float(m.get("duration") or 0))
                else:
                    # DRM: no sliceable mp4, so OF poster frames are the hover preview.
                    pf = vault_frames.poster_frames(m)
                    if pf:
                        drm_posters.append((mid, pf))
        aid = self.account_id
        await _warm_store(self.client, aid, "thumbs",
                          [(vault_stills.thumb_path(aid, mid), u) for mid, u in thumbs])
        await _warm_store(self.client, aid, "images",
                          [(vault_stills.image_path(aid, mid), u) for mid, u in stills])
        await _warm_store(self.client, aid, "posters",
                          [(vault_stills.poster_path(aid, mid, idx), u)
                           for mid, frames in drm_posters for idx, u in enumerate(frames)])
        paths: dict[int, list[Path]] = {}
        for mid, _ in thumbs:
            paths.setdefault(mid, []).append(vault_stills.thumb_path(aid, mid))
        for mid, _ in stills:
            paths.setdefault(mid, []).append(vault_stills.image_path(aid, mid))
        for mid, frames in drm_posters:
            paths.setdefault(mid, []).extend(vault_stills.poster_path(aid, mid, i) for i in range(len(frames)))
        # A fetch that came back empty (expired signature's 403) is retried when the walk meets the media again.
        self.warmed |= {mid for mid in fresh if all(p.is_file() for p in paths.get(mid, ()))}
        _warm_progress.pop(aid, None)

    async def page(self, items: list, folder_id: int | None = None) -> None:
        written, _ = await vault_runs.upsert_page(self.account_id, items, self.run_id,
                                                  folder_id=folder_id)
        await self.batch(written)
        self.pages += 1
        await self.progress()

    async def progress(self) -> None:
        n = len(self.seen)
        await vault_runs.update_run(self.run_id, pages_done=self.pages, total_seen=n,
                                    upserted=n, phase="media")


COLLECT_PAUSE_EVERY = 2000
COLLECT_PAUSE_TIMEOUT_S = 1800  # an ask nobody answers stops the walk (manual_running is not held forever)


class _Gate:

    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.decision: str | None = None


_paused: dict[str, _Gate] = {}


async def _ask_to_continue(account_id: str, run_id: int, sweep: _Sweep) -> str:
    gate = _paused[account_id] = _Gate()
    try:
        n = len(sweep.seen)
        await vault_runs.update_run(run_id, status="paused", phase="paused",
                                    pages_done=sweep.pages, total_seen=n, upserted=n)
        try:
            await asyncio.wait_for(gate.event.wait(), COLLECT_PAUSE_TIMEOUT_S)
        except asyncio.TimeoutError:
            return "timeout"
        return gate.decision or "stop"
    finally:
        _paused.pop(account_id, None)


def _stopped_error(n: int, answer: str) -> str:
    if answer == "timeout":
        return (f"stopped at {n} items: no answer to continue collecting "
                f"in {round(COLLECT_PAUSE_TIMEOUT_S / 60)} min")
    return f"stopped by operator at {n} items"


async def _run_collect(account_id: str, run_id: int, *, pause_every: int | None = None) -> None:
    every = COLLECT_PAUSE_EVERY if pause_every is None else pause_every
    try:
        # The button wins over the background collector: stop its walk of this account first.
        await vault_collect.preempt(account_id)
        client = await asyncio.to_thread(ax._make_client, account_id)
        call = _paced_call()
        sweep = _Sweep(client, account_id, run_id)

        try:
            folders = vault_ai_vision_decide.rail_folder_ids(
                [{"list": await vault_collect.folder_list(account_id, client, call)}])
        except Exception as e:  # noqa: BLE001 — the folders are a head start, not the walk
            log.warning("vault_collect: folder list failed account=%s run=%s: %s",
                        account_id, run_id, e)
            folders = []
        plan = vault_collect_plan.CollectPlan(folders, max_pages=_MAX_PAGES, page=_PAGE)
        since = 0
        stopped = None
        while (step := plan.next()) is not None:
            if step.kind == "folder":
                try:
                    t0 = datetime.utcnow()
                    resp = await call(client.vault_media, limit=_PAGE, offset=step.offset,
                                      type="all", list_id=step.list_id, sort="desc",
                                      field="recent", query=None, before_publish_date=None)
                    if step.offset == 0:
                        await vault_collect.cache_picker_head(account_id, step.list_id, resp, t0)
                    items = (resp or {}).get("list") or []
                    if items:
                        await sweep.page(items, folder_id=step.list_id)
                except Exception as e:  # noqa: BLE001 — one bad folder (OF or a warm) must not cost the walk
                    log.warning("vault_collect: folder %s page failed account=%s run=%s: %s",
                                step.list_id, account_id, run_id, e)
                    plan.skip_folder()
                    continue
            else:
                resp = await call(client.vault_media, limit=_PAGE, offset=step.offset,
                                  type="all", sort=step.kind)
                items = (resp or {}).get("list") or []
                if items:
                    await sweep.page(items)
            plan.feed(step, [m.get("id") for m in items if isinstance(m, dict)],
                      bool((resp or {}).get("hasMore")))
            if every > 0 and len(sweep.seen) - since >= every and plan.next() is not None:
                answer = await _ask_to_continue(account_id, run_id, sweep)
                if answer != "continue":
                    stopped = _stopped_error(len(sweep.seen), answer)
                    log.info("vault_collect %s account=%s run=%s", stopped, account_id, run_id)
                    break
                since = len(sweep.seen)
                await vault_runs.update_run(run_id, status="running", phase="media")

        videos = sorted(sweep.videos.values(), key=lambda v: v[0], reverse=True)
        await vault_runs.update_run(run_id, status="running", phase="warming")
        warmed = 0
        _warm_progress[account_id] = {"phase": "warming", "warmed": 0, "warm_total": len(videos)}
        for _, vurl, vdur in videos:
            try:
                await asyncio.to_thread(vault_frames.warm_one_sync, client, vurl, vdur)
            except Exception:  # noqa: BLE001
                log.warning("warm dispatch failed", exc_info=True)
            warmed += 1
            _warm_progress[account_id] = {
                "phase": "warming", "warmed": warmed, "warm_total": len(videos),
            }
            await asyncio.sleep(0.02)
        _warm_progress.pop(account_id, None)

        if stopped:
            phase, error = vault_runs.STOPPED, stopped
        elif plan.gap:
            phase, error = vault_runs.UNVERIFIED, vault_runs.GAP_ERROR
        elif plan.capped:
            phase, error = "done", vault_runs.capped_error(_MAX_PAGES)
        else:
            phase, error = "done", None
        total = len(sweep.seen)
        await vault_runs.update_run(run_id, status="done", phase=phase,
                                    pages_done=sweep.pages,
                                    total_seen=total, upserted=total, error=error,
                                    finished_at=datetime.utcnow())
        log.info("vault_collect done account=%s run=%s items=%s", account_id, run_id, total)
    except Exception as e:  # noqa: BLE001
        log.exception("vault_collect failed account=%s run=%s", account_id, run_id)
        try:
            await vault_runs.update_run(run_id, status="error", error=str(e)[:500],
                                        finished_at=datetime.utcnow())
        except Exception:  # noqa: BLE001
            pass
    finally:
        vault_runs.manual_running.discard(account_id)
        _warm_progress.pop(account_id, None)


@router.post("/admin/vault-ai/collect")
async def start_collect(account_id: str = Query(...)) -> dict[str, Any]:
    """Kick off a full-vault mirror sweep in the background."""
    assert_account_owned(account_id)
    run_id = await claim_collect(account_id)
    asyncio.create_task(_run_collect(account_id, run_id))
    return {"account_id": account_id, "run_id": run_id, "status": "running"}


def _answer_pause(account_id: str, decision: str) -> dict[str, Any]:
    gate = _paused.get(account_id)
    if gate is None or gate.decision is not None:
        raise HTTPException(status_code=409, detail={"error": "collect_not_paused"})
    gate.decision = decision
    gate.event.set()
    return {"account_id": account_id, "status": decision}


@router.post("/admin/vault-ai/collect/continue")
async def continue_collect(account_id: str = Query(...)) -> dict[str, Any]:
    """A paused Collect (every COLLECT_PAUSE_EVERY new items) walks on. 409 when none is paused."""
    assert_account_owned(account_id)
    return _answer_pause(account_id, "continue")


@router.post("/admin/vault-ai/collect/stop")
async def stop_collect(account_id: str = Query(...)) -> dict[str, Any]:
    """A paused Collect stops walking OF, warms what it has and ends done, phase stopped (not a walk).
    409 when none is paused."""
    assert_account_owned(account_id)
    return _answer_pause(account_id, "stop")


async def claim_collect(account_id: str) -> int:
    if account_id in vault_runs.manual_running:
        raise HTTPException(status_code=409, detail={"error": "collect_already_running"})
    vault_runs.manual_running.add(account_id)
    # Cached bodies hold time-signed urls: serving one after expiry hands the picker links that 403.
    try:
        await vault_cache.invalidate(account_id)
    except Exception:  # noqa: BLE001
        log.warning("vault_cache invalidate failed for %s", account_id, exc_info=True)
    async with get_session() as s:
        run = VaultCacheRun(account_id=account_id, status="running", phase="media")
        s.add(run)
        await s.commit()
        return run.id


def _run_status(row: VaultCacheRun, account_id: str) -> str:
    # manual_running is process-local: a running/paused row for an account nobody runs is orphaned by a restart.
    if row.status in ("running", "paused") and account_id not in vault_runs.manual_running:
        return "interrupted"
    return row.status


@router.get("/admin/vault-ai/collect/status")
async def collect_status(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    async with get_session() as s:
        row = await vault_runs.latest_manual_run(s, account_id)
    if row is None:
        return {"account_id": account_id, "run": None}
    warm = _warm_progress.get(account_id)
    # A restricted chatter gets the run's state, never whole-vault totals (they leak the size of folders it may not see).
    allowed = await allowed_folder_ids_for_chatter(account_id)
    return {
        "account_id": account_id,
        "run": {
            "id": row.id,
            "status": _run_status(row, account_id),
            "phase": (warm or {}).get("phase") or row.phase,
            "total_seen": row.total_seen if allowed is None else None,
            "upserted": row.upserted if allowed is None else None,
            "pages_done": row.pages_done if allowed is None else None,
            "error": row.error if allowed is None else None,   # the cap's text names the vault's size
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "running": account_id in vault_runs.manual_running,
            "warmed": (warm or {}).get("warmed") if allowed is None else None,
            "warm_total": (warm or {}).get("warm_total") if allowed is None else None,
        },
    }


@router.get("/admin/vault-ai/cache/summary")
async def cache_summary(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    import read_cache_load

    async def _count() -> int:
        async with get_session() as s:
            return int((await s.execute(
                select(func.count()).select_from(VaultItem)
                .where(VaultItem.account_id == account_id, VaultItem.removed_at.is_(None),
                       vault_mirror.visible_to(allowed)))).scalar_one() or 0)

    async def _runs() -> tuple[VaultCacheRun | None, bool]:
        async with get_session() as s:
            return await vault_runs.latest_manual_run(s, account_id), await vault_runs.full_walk_done(s, account_id)

    scope = None if allowed is None else frozenset(allowed)
    count = await read_cache_load.load(("vault_items",), ("vault_summary_count", account_id, scope), _count)
    last, complete = await read_cache_load.load(("vault_cache_runs",), ("vault_summary_runs", account_id), _runs)
    return {
        "account_id": account_id,
        "count": count,
        "complete": complete,
        "running": account_id in vault_runs.manual_running,
        "last_run": None if last is None else {
            "id": last.id, "status": _run_status(last, account_id),
            "total_seen": last.total_seen if allowed is None else None,
            "finished_at": last.finished_at.isoformat() if last.finished_at else None,
        },
    }


_SYNC_MAX_PAGES = 5  # Refresh reads at most 500 media from OF; a bigger change is Collect's job


async def _sync_from_of(account_id: str, of_folder_id: int | None) -> dict[str, Any]:
    client = await asyncio.to_thread(ax._make_client, account_id)
    pages = seen = new = 0
    offset = 0
    while pages < _SYNC_MAX_PAGES:
        resp = await asyncio.to_thread(
            client.vault_media, limit=_PAGE, offset=offset, type="all", sort="desc",
            list_id=of_folder_id,
        )
        pages += 1
        # Newest first: a page with nothing new means the rest is mirrored. A folder is read whole (within the cap): a media moved INTO it is old.
        written, known = await vault_runs.upsert_page(account_id, (resp or {}).get("list") or [],
                                                      folder_id=of_folder_id)
        if not written:
            break
        seen += len(written)
        fresh = len(written) - len(known)
        new += fresh
        if not (resp or {}).get("hasMore") or (of_folder_id is None and fresh == 0):
            break
        await asyncio.sleep(_PAGE_SLEEP_S)
        offset += _PAGE
    return {"pages": pages, "seen": seen, "new": new}


@router.post("/admin/vault-ai/sync")
async def sync_from_of(account_id: str = Query(...), of_folder_id: int | None = Query(None)) -> dict[str, Any]:
    """Vault Pro's Refresh: what OnlyFans holds NOW. Drops the relay's OF listing cache (folders and media, so the
    next /api/of/v2/vault/* read goes to OF), then, when the grid reads the mirror, pages OF's live listing newest
    first (the open folder's, if any) and upserts it, so new media and folder membership show without a full
    Collect. Concurrent presses for one account and folder share one OF walk. A restricted chatter: a folder outside
    its own is 403; on All only the cache drop runs (All's walk and its seen/new counts are whole-vault: null)."""
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and of_folder_id is not None and of_folder_id not in allowed:
        raise HTTPException(status_code=403, detail={"error": "folder_not_allowed"})
    try:
        await vault_cache.invalidate(account_id)
    except Exception:  # noqa: BLE001 — invalidate degrades on its own; never fail the refresh on it
        log.warning("vault_cache invalidate failed for %s", account_id, exc_info=True)
    if allowed is not None and of_folder_id is None:
        return {"account_id": account_id, "mirror": None, "pages": 0, "seen": None, "new": None}
    if not await vault_ingest.has_live_mirror(account_id):
        return {"account_id": account_id, "mirror": False, "pages": 0, "seen": 0, "new": 0}
    try:
        r = await relay_coalesce.coalesce(("vault_sync", account_id, of_folder_id),
                                          lambda: _sync_from_of(account_id, of_folder_id))
    except Exception as e:  # noqa: BLE001 — OF unreachable: the grid still reloads what it has
        log.warning("vault sync failed account=%s folder=%s: %s", account_id, of_folder_id, e)
        raise HTTPException(status_code=502, detail=f"vault sync failed: {e}"[:300]) from None
    return {"account_id": account_id, "mirror": True, **r}


@router.post("/admin/vault-ai/check-drift")
async def check_vault_drift(
    account_id: str = Query(...),
    of_folder_id: int | None = Query(None),
    repair: bool = Query(False),
    force: bool = Query(False),
) -> dict[str, Any]:
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and of_folder_id is not None and of_folder_id not in allowed:
        raise HTTPException(status_code=403, detail={"error": "folder_not_allowed"})
    if force and allowed is not None:
        raise HTTPException(status_code=403, detail={"error": "folder_not_allowed"})
    try:
        if repair:
            r = await vault_drift.repair_drift(
                account_id, _mirror_counts_for_drift,
                allowed=allowed, active_folder_id=of_folder_id,
            )
            return {"account_id": account_id, **r}
        r = await vault_drift.check_drift(
            account_id, _mirror_counts_for_drift,
            allowed=allowed, active_folder_id=of_folder_id, force=force,
        )
        return {"account_id": account_id, **r}
    except Exception as e:  # noqa: BLE001
        log.warning("vault drift check failed account=%s repair=%s: %s", account_id, repair, e)
        raise HTTPException(status_code=502, detail=f"vault drift check failed: {e}"[:300]) from None



def _still_wire(request: Request) -> tuple[int | None, str | None, bool]:
    width = img_wire.parse_width_param(request.query_params.get("w"))
    fit = img_wire.parse_fit_param(request.query_params.get("fit")) if width is not None else None
    want_webp = width is not None and img_wire.is_enabled() and img_wire.accepts_webp(request.headers.get("accept"))
    return width, fit, want_webp


@router.get("/admin/vault-ai/thumb")
async def vault_thumb(
    request: Request,
    account_id: str = Query(...),
    media_id: int = Query(...),
    stored: bool = Query(False),
):
    """The 300px square — the grid + picker tile."""
    assert_account_owned(account_id)
    await assert_media_visible(account_id, media_id)
    width, fit, want_webp = _still_wire(request)
    return await vault_stills.serve(
        account_id, media_id, vault_stills.thumb_path(account_id, media_id),
        vault_frames.pick_thumb, stored=stored, width=width, fit=fit, want_webp=want_webp)


@router.get("/admin/vault-ai/image")
async def vault_image(request: Request, account_id: str = Query(...), media_id: int = Query(...)):
    """The FULL-FRAME image (~960x1280) — the review UI shows THIS, never the
    /thumb crop.

    /thumb is a 300x300 centre-crop of a 3:4 portrait: its top and bottom are
    gone, so a waistband or genitalia at the frame edge is invisible in it. That
    crop is exactly what made the vision model over-report `fully_nude`, and an
    operator judging the square would make the same mistake — they'd be
    correcting a flag against less of the picture than the model that set it saw.
    `_describe_image_of` picks the same variant the model was given, so the
    reviewer sees precisely the frame the reading was made on."""
    assert_account_owned(account_id)
    await assert_media_visible(account_id, media_id)
    width, fit, want_webp = _still_wire(request)
    return await vault_stills.serve(
        account_id, media_id, vault_stills.image_path(account_id, media_id),
        vault_frames.pick_image, width=width, fit=fit, want_webp=want_webp)


@router.get("/admin/vault-ai/poster")
async def vault_poster(
    request: Request,
    account_id: str = Query(...), media_id: int = Query(...), i: int = Query(0, ge=0),
):
    """Frame `i` of a DRM video's hover slideshow. The cache fills as you browse;
    Collect just pre-warms the whole vault.

    Takes no caller-supplied url. It used to accept `u=` so a hover over an
    UN-collected clip could still fill the store, gated by a host check that
    accepted any hostname containing both "cdn" and "onlyfans" — so
    `cdn.onlyfans.attacker.com` passed and the route fetched it with the
    account's own authenticated client. The parameter earned nothing: `serve`
    already resolves an unknown media by id straight from OF, which is both the
    safe source and the one that survives an expired signature."""
    assert_account_owned(account_id)
    await assert_media_visible(account_id, media_id)
    width, fit, want_webp = _still_wire(request)
    return await vault_stills.serve(
        account_id, media_id, vault_stills.poster_path(account_id, media_id, i),
        vault_frames.pick_poster(i), width=width, fit=fit, want_webp=want_webp)


def _ai_fields_view(item: VaultItem) -> dict[str, Any] | None:
    ai = load_json(item.ai_fields_json, None)
    if not isinstance(ai, dict):
        return None
    # a clip's per-frame Jev answers (~10 KB, server-side only) and the picks' undo record: never sent
    jev = ai.get(vault_jev_rules.JEV_KEY)
    if isinstance(jev, dict) and ("frames" in jev or "undo" in jev):
        ai = {**ai, vault_jev_rules.JEV_KEY: {k: v for k, v in jev.items() if k not in ("frames", "undo")}}
    return {k: v for k, v in ai.items() if k not in ("description", "tags")}


def _overlay(item: VaultItem, manual_order: int | None = None) -> dict[str, Any]:
    try:
        base = json.loads(item.raw_json) if item.raw_json else {"id": item.media_id, "type": item.kind}
    except Exception:  # noqa: BLE001
        base = {"id": item.media_id, "type": item.kind}
    has_still = vault_mirror.has_still(item.kind)
    base = of_chat_vault_slim.slim_media(vault_cache._compact(base), has_stable_thumb=has_still)
    base["_ai"] = {
        "describe_status": item.describe_status,
        "description": item.description,
        "video_description": item.video_description,
        "tags": load_json(item.tags, []),
        "explicitness_tier": item.explicitness_tier,
        "story_suitable": item.story_suitable,
        "tip_vault_flag": item.tip_vault_flag,
        "suggested_caption": item.suggested_caption,
        "suggested_price_cents": item.suggested_price_cents,
        "manual_order": item.manual_order if manual_order is None else manual_order,
        "review_state": item.review_state,
        "suggested_script": item.suggested_script,
    }
    ai = _ai_fields_view(item)
    if ai is not None:
        base["_ai"]["fields"] = ai
    base["_ai"]["jev_picks"] = vault_jev_manual.stored(item.operator_overrides_json)
    base["_ai"]["jev_ai"] = vault_jev_manual.ai_reading((ai or {}).get(vault_jev_rules.JEV_KEY))
    # Stable, signature-free cached-thumb URL (self-heals on miss). Frontend
    # prefers this over the expiring OF url so tiles never break.
    #
    # Only for a kind that HAS a still. Its presence is the browser's whole
    # answer to "is there a picture" — every tile surface renders it and asks
    # nothing else — so stamping it on a voice note is not a harmless extra
    # field, it is an instruction to fetch a picture that cannot exist. See
    # `vault_mirror.has_still` for what that used to cost per paint.
    if has_still:
        base["_thumb"] = f"/admin/vault-ai/thumb?account_id={item.account_id}&media_id={item.media_id}"
    return base


def _listing_where(type: str | None, query: str | None, tags: list[str]) -> list:
    out: list = []
    if type and type != "all":
        out.append(VaultItem.kind == type)
    q = (query or "").strip().lower()
    if q:
        like = f"%{q}%"
        out.append(
            func.lower(func.coalesce(vault_tags.corrected_search_text(), "")).like(like)
            | func.lower(func.coalesce(VaultItem.description, "")).like(like)
            | func.lower(func.coalesce(VaultItem.tags, "")).like(like)
            | (~vault_tags._overridden("description") & func.lower(func.coalesce(VaultItem.video_description, "")).like(like))
            # of_terms = OF's own vault-search matches (harvested by /search-of),
            # folded per item as a JSON array e.g. ["ass","boobs"]. OF indexes
            # hidden caption/content text the media dict never exposes, so this
            # is the ONLY way our local search becomes a superset of OF's.
            | func.lower(func.coalesce(VaultItem.of_terms, "")).like(like)
        )
    out.extend(vault_tags.tags_where(tags))
    return out


def _not_nude():
    # No reading, an old one or `review` is not "not nude" (absence != safe).
    ai = func.coalesce(VaultItem.ai_fields_json, "")
    ai_ok = case((func.json_valid(ai), ai), else_=literal("{}"))
    j = lambda path: func.json_extract(ai_ok, f"$._jev.{path}")  # noqa: E731
    body_n = [j(k) == "n" for k in vault_jev_rules.BODY]
    not_bare = [func.coalesce(func.json_extract(ai_ok, f"$.{r}"), "") != "bare" for r in vault_ai_brief.VIS_REGIONS]
    unsettled = func.json_type(ai_ok, f"$.{vault_ai_brief.SETTLED_KEY}").is_(None)
    return (vault_jev_rules.current_sql(VaultItem.ai_fields_json) & (j("lane5") == "free")
            & (func.coalesce(j("tags.toy_any"), "") != "y") & and_(*body_n, *not_bare, unsettled))


@router.get("/admin/vault-ai/items")
async def local_items(
    account_id: str = Query(...),
    type: str = Query("all"),
    query: str | None = Query(None),
    sort: str = Query("newest"),
    internal_folder_id: int | None = Query(None),
    of_folder_id: int | None = Query(None),
    tags: list[str] | None = Query(None),
    not_nude: bool = Query(False),
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Read the LOCAL mirror. Same {list, hasMore} shape as /api/of/v2/vault/media
    so the frontend swaps data source transparently. Search is a local LIKE-scan
    (instant). `internal_folder_id` filters to an internal folder and orders by
    its per-folder manual_order: 0 first, 1,2,3… from front, then unpinned by
    date, then …-3,-2,-1 (so -1 is dead last). `tags` (repeatable): only items
    carrying every one of them (`vault_tags.tag_match`, the grid's tag chips). `not_nude`: only
    media Jev currently reads as nothing bare, no toy (`_not_nude`) and the describe/flags passes don't
    dispute (`vault_ai_brief.free_vetoed`, applied to the SQL page: a page may come back short, `hasMore`
    still follows the SQL page)."""
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and (internal_folder_id is not None or of_folder_id is None
                                or of_folder_id not in allowed):
        return dict(_SOFT_DENY, list=[])
    import copy
    import read_cache
    parsed_tags = vault_tags.parse_tags(tags)
    tables = ("vault_items", "vault_folder_items")
    cache_key = (
        "vault_local_items", account_id, type, query, sort,
        internal_folder_id, of_folder_id, tuple(parsed_tags), not_nude, limit, offset,
    )
    hit, cached = read_cache.get(tables, cache_key)
    if hit:
        return copy.deepcopy(cached)
    st = read_cache.stamp(tables)
    where = _listing_where(type, query, parsed_tags) + ([_not_nude()] if not_nude else [])

    def _apply_common(st):
        return st.where(*where) if where else st

    def _shown(item: VaultItem) -> bool:
        if not not_nude:
            return True
        fields = load_json(item.ai_fields_json, None)
        jev = (fields or {}).get(vault_jev_rules.JEV_KEY)
        return (not vault_ai_brief.free_vetoed(fields)
                and isinstance(jev, dict) and vault_jev_rules.body_free(jev))

    out: list[dict[str, Any]] = []
    mo = VaultFolderItem.manual_order

    async def _append_ordered_page(s, stmt) -> bool:
        stmt = _apply_common(stmt)
        stmt = stmt.order_by(*vault_internal_folders.listing_order(mo, VaultItem.created_at, VaultItem.media_id)
                             ).limit(limit + 1).offset(offset)
        page = stmt.with_only_columns(VaultItem.media_id, mo).subquery()
        page_order = page.c.manual_order
        hydrated = (select(VaultItem, page_order)
                    .join(page, (VaultItem.account_id == account_id)
                          & (VaultItem.media_id == page.c.media_id))
                    .order_by(*vault_internal_folders.listing_order(page_order, VaultItem.created_at,
                                                                    VaultItem.media_id)))
        pairs = (await s.execute(hydrated)).all()
        for item, m_ord in pairs[:limit]:
            if _shown(item):
                out.append(_overlay(item, m_ord))
        return len(pairs) > limit

    async with get_session() as s:
        if internal_folder_id is not None:
            stmt = (
                select(VaultItem, mo)
                .join(
                    VaultFolderItem,
                    (VaultFolderItem.account_id == VaultItem.account_id)
                    & (VaultFolderItem.media_id == VaultItem.media_id),
                )
                .where(
                    VaultItem.account_id == account_id,
                    VaultItem.removed_at.is_(None),
                    VaultFolderItem.folder_id == internal_folder_id,
                )
            )
            has_more = await _append_ordered_page(s, stmt)
        elif of_folder_id is not None:
            stmt = (
                select(VaultItem, mo)
                .outerjoin(
                    VaultFolderItem,
                    (VaultFolderItem.account_id == VaultItem.account_id)
                    & (VaultFolderItem.media_id == VaultItem.media_id)
                    & (VaultFolderItem.folder_id == of_folder_id),
                )
                .where(
                    VaultItem.account_id == account_id,
                    VaultItem.removed_at.is_(None),
                    in_of_folders([of_folder_id]),
                )
            )
            has_more = await _append_ordered_page(s, stmt)
        else:
            stmt = select(VaultItem).where(
                VaultItem.account_id == account_id, VaultItem.removed_at.is_(None)
            )
            stmt = _apply_common(stmt)
            old = sort == "oldest"
            stmt = stmt.order_by(
                VaultItem.created_at.asc() if old else VaultItem.created_at.desc(),
                # media_id breaks created_at ties: a page boundary on equal timestamps must not repeat or skip items.
                VaultItem.media_id.asc() if old else VaultItem.media_id.desc(),
            ).limit(limit + 1).offset(offset)
            rows = (await s.execute(stmt)).scalars().all()
            has_more = len(rows) > limit
            for item in rows[:limit]:
                if _shown(item):
                    out.append(_overlay(item))
    res = {"list": out, "hasMore": has_more, "source": "mirror"}
    read_cache.store(tables, cache_key, copy.deepcopy(res), st)
    return res



def _chip_scope(account_id: str, of_folder_id: int | None) -> list:
    out = [VaultItem.account_id == account_id, VaultItem.removed_at.is_(None)]
    if of_folder_id is not None:
        out.append(in_of_folders([of_folder_id]))
    return out


@router.get("/admin/vault-ai/tag-facets")
async def tag_facets(
    account_id: str = Query(...),
    type: str = Query("all"),
    query: str | None = Query(None),
    of_folder_id: int | None = Query(None),
    tags: list[str] | None = Query(None),
) -> dict[str, Any]:
    """The grid's tag chips: the top `vault_tags.FACET_LIMIT` tags with item counts over what the grid
    shows now (type, search, open OF folder, the chips already picked), plus `total`, the items matching
    all of it — the size of a "save as folder". One SELECT, folded in Python; no per-tag query. Same chatter gate as the
    listing: a restricted chatter gets chips only inside an allowed OF folder."""
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    picked = vault_tags.parse_tags(tags)
    if allowed is not None and (of_folder_id is None or of_folder_id not in allowed):
        return {"tags": [], "total": 0, "selected": picked}
    where = _chip_scope(account_id, of_folder_id) + _listing_where(type, query, picked)
    async with get_session() as s:
        rows = (await s.execute(vault_tags.facet_rows_stmt(where))).all()
    return {"tags": [{"tag": t, "count": n} for t, n in vault_tags.count_facets(rows)],
            "total": len(rows), "selected": picked}


@router.post("/admin/vault-ai/folders/from-tags")
async def folder_from_tags(payload: dict = Body(...)) -> dict[str, Any]:
    """"Save as folder": an INTERNAL folder holding exactly what the grid shows under the picked chips
    (same filters as the listing: tags AND, plus type / search / open OF folder), resolved here from the
    mirror, never from client ids — the grid holds one page, the result may be thousands.

    `created_by="operator"`, so vault_scripts' reaper (created_by="vault_ai_script" AND `AI-`) never
    retires it. No OF write: publishing it is the existing /folders/{id}/publish. The name defaults to
    the tags joined and never lands on an existing live folder name (`vault_tags.unique_name`).
    A pack rung's name (`vault_internal_folders.reserved_name`): 400 `reserved_name`.
    Owner scope: a folder-limited chatter is refused (403) as for the folder plan. More than
    `vault_tags.FOLDER_MAX_ITEMS` matches: 400 `too_many_items` with the count, nothing written."""
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    await assert_owner_scope(account_id)
    if payload.get("ai_media"):
        raise HTTPException(status_code=400, detail={
            "error": "ai_media_removed",
            "message": "AI media view was removed. Reload Vault Pro and try again.",
        })
    picked = vault_tags.parse_tags(payload.get("tags") or [])
    if not picked:
        raise HTTPException(status_code=400, detail={"error": "tags_required"})
    raw_folder = payload.get("of_folder_id")
    try:
        of_folder_id = int(raw_folder) if raw_folder not in (None, "") else None
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail={"error": "bad_of_folder_id"}) from None
    name = str(payload.get("name") or "").strip()[:120] or vault_tags.default_folder_name(picked)
    # A pack rung's name: the picker would read this folder as its rung.
    if vault_internal_folders.reserved_name(name):
        raise HTTPException(status_code=400, detail={
            "error": "reserved_name",
            "message": f"{name} is a pack rung's name; the Feet pack owns it."})
    where = _chip_scope(account_id, of_folder_id) + _listing_where(
        str(payload.get("type") or "all"), payload.get("query"), picked)
    async with get_session() as s:
        ids = [int(m) for m in (await s.execute(
            select(VaultItem.media_id).where(*where)
            .order_by(VaultItem.created_at.desc(), VaultItem.media_id.desc())
        )).scalars().all()]
        if not ids:
            raise HTTPException(status_code=400, detail={"error": "no_items"})
        if len(ids) > vault_tags.FOLDER_MAX_ITEMS:
            raise HTTPException(status_code=400, detail={
                "error": "too_many_items", "count": len(ids), "cap": vault_tags.FOLDER_MAX_ITEMS,
                "message": f"{len(ids):,} items match; a saved folder holds at most "
                           f"{vault_tags.FOLDER_MAX_ITEMS:,}. Pick another chip or filter to narrow it."})
        used = set((await s.execute(select(VaultFolder.name).where(
            VaultFolder.account_id == account_id, VaultFolder.deleted_at.is_(None),
            VaultFolder.created_by.notin_(vault_internal_folders.RETIRED_CREATORS)))).scalars().all())
        folder = VaultFolder(account_id=account_id, name=vault_tags.unique_name(name, used),
                             created_by=vault_pack_picker.CREATED_BY)
        s.add(folder)
        await s.flush()
        await s.execute(sqlite_insert(VaultFolderItem), [
            {"account_id": account_id, "folder_id": folder.id, "media_id": m} for m in ids])
        await s.commit()
        folder_id, saved_name = folder.id, folder.name
    log.info("vault tag folder account=%s folder=%s tags=%s items=%d", account_id, folder_id, picked, len(ids))
    return {"account_id": account_id, "folder_id": folder_id, "name": saved_name,
            "tags": picked, "items": len(ids)}


_BUILTIN_FOLDER_NAMES = {
    "posts", "stories", "streams", "messages", "uploads",
    "tips", "archived", "purchased",
}


_KIND_COUNT_KEY = {
    "photo": "photosCount", "video": "videosCount",
    "gif": "gifsCount", "audio": "audiosCount",
}


async def _mirror_counts_snapshot(
    account_id: str, allowed: set[int] | None,
) -> tuple[vault_drift.Counts4, list[dict[str, Any]]]:
    folders: dict[Any, dict[str, Any]] = {}
    names: dict[Any, str] = {}
    all_counts = {"photosCount": 0, "videosCount": 0, "gifsCount": 0, "audiosCount": 0}
    async with get_session() as s:
        states = list_states_text(VaultItem.raw_json)
        rows = (
            await s.execute(
                select(VaultItem.of_folder_ids, states, VaultItem.kind, func.count(), func.min(VaultItem.created_at))
                .where(VaultItem.account_id == account_id, VaultItem.removed_at.is_(None))
                .group_by(VaultItem.of_folder_ids, states, VaultItem.kind)
            )
        ).all()

    def _bump(fid: Any, kind: str | None, n: int, name: str = "") -> None:
        f = folders.get(fid)
        if f is None:
            f = folders[fid] = {
                "id": fid, "name": name or names.get(fid, ""), "type": "custom",
                "photosCount": 0, "videosCount": 0, "gifsCount": 0,
                "audiosCount": 0, "hasMedia": True,
            }
        elif not f["name"] and (name or names.get(fid)):
            f["name"] = name or names.get(fid, "")
        k = _KIND_COUNT_KEY.get(kind or "")
        if k:
            f[k] += n

    oldest_first = sorted(rows, key=lambda r: r[4])
    for fids_raw, raw, kind, n, _ in oldest_first:
        k = _KIND_COUNT_KEY.get(kind or "")
        if k:
            all_counts[k] += n
        list_states = load_json(raw, []) or []
        for ls in list_states:
            if isinstance(ls, dict) and ls.get("id") is not None and ls.get("name"):
                names.setdefault(ls["id"], str(ls["name"]))
        if fids_raw is not None:
            custom_ids = load_json(fids_raw, []) or []
            for fid in custom_ids:
                if fid is not None:
                    _bump(fid, kind, n)
            for ls in list_states:
                if not isinstance(ls, dict) or not ls.get("hasMedia"):
                    continue
                nm = (ls.get("name") or "").strip().lower()
                if nm in _BUILTIN_FOLDER_NAMES and ls.get("id") is not None:
                    _bump(ls["id"], kind, n, ls.get("name") or "")
        else:
            for ls in list_states:
                if not isinstance(ls, dict) or not ls.get("hasMedia"):
                    continue
                fid = ls.get("id")
                if fid is not None:
                    _bump(fid, kind, n, ls.get("name") or "")

    out: list[dict[str, Any]] = []
    for f in folders.values():
        if allowed is not None and f["id"] not in allowed:
            continue
        if not f["name"] and f["id"] in names:
            f["name"] = names[f["id"]]
        f["mediaCount"] = (
            f["photosCount"] + f["videosCount"] + f["gifsCount"] + f["audiosCount"]
        )
        f["builtin"] = (f["name"] or "").strip().lower() in _BUILTIN_FOLDER_NAMES
        out.append(f)
    out.sort(key=lambda x: (x["name"] or "").lower())
    return vault_drift.counts4(all_counts), out


async def _mirror_counts_for_drift(
    account_id: str, allowed: set[int] | None,
) -> tuple[vault_drift.Counts4, dict[int, vault_drift.Counts4]]:
    all_c, folders = await _mirror_counts_snapshot(account_id, allowed)
    by_id = {
        int(f["id"]): vault_drift.counts4(f)
        for f in folders
        if not f.get("builtin") and isinstance(f.get("id"), int)
    }
    return all_c, by_id


@router.get("/admin/vault-ai/of-folders")
async def list_of_folders_from_mirror(account_id: str = Query(...)) -> dict[str, Any]:
    """OF folders derived from the mirror — counts match the grid's of_folder_ids
    with no OF call."""
    assert_account_owned(account_id)
    allowed = await allowed_folder_ids_for_chatter(account_id)
    _, out = await _mirror_counts_snapshot(account_id, allowed)
    return {"list": out, "source": "mirror"}


router.include_router(vault_internal_folders.router)

router.include_router(category_icons_router)




@router.get("/admin/vault-ai/settings")
async def get_vault_settings(account_id: str = Query(...)) -> dict[str, Any]:
    """`{"folder_price_final": bool, "standard_folders": bool, "solo_sequences": bool}`. Owner scope (403 for a
    folder-limited chatter)."""
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    assert_account_owned(account_id)
    await assert_owner_scope(account_id)
    return {"account_id": account_id, **await vault_settings.load(account_id)}


@router.put("/admin/vault-ai/settings")
async def put_vault_settings(payload: dict = Body(...)) -> dict[str, Any]:
    """Set any of the switches (JSON booleans); a key left out keeps its value. Owner scope."""
    account_id = str(payload.get("account_id") or "")
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    assert_account_owned(account_id)
    await assert_owner_scope(account_id)
    changes = {k: payload[k] for k in vault_settings.KEYS if k in payload}
    if not changes or not all(isinstance(v, bool) for v in changes.values()):
        raise HTTPException(status_code=400, detail={"error": "bad_setting", "keys": list(vault_settings.KEYS)})
    return {"account_id": account_id, **await vault_settings.put(account_id, **changes)}




@router.get("/admin/vault-ai/folder-prices")
async def list_folder_prices(account_id: str = Query(...)) -> dict[str, Any]:
    """The account's priced folders, `{"list": [{"ref", "price_cents"}]}` sorted by ref (`vf:<id>` /
    `of:<id>`, `vault_folder_prices`). Owner scope: a folder-limited chatter is refused (403)."""
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    assert_account_owned(account_id)
    await assert_owner_scope(account_id)
    prices = await vault_folder_prices.load(account_id)
    return {"list": [{"ref": r, "price_cents": c} for r, c in sorted(prices.items())]}


@router.post("/admin/vault-ai/folder-prices")
async def set_folder_price(payload: dict = Body(...)) -> dict[str, Any]:
    """Set (`price_cents` in [$10, $200], whole cents) or clear (`price_cents: null`) one folder's price.
    `ref` is `vf:<id>` (a live internal folder of this account, else 404) or `of:<OF list id>`. Owner
    scope as the folder plan (403 for a folder-limited chatter). Writes our DB only, never OF. 400s:
    account_id_required, bad_ref, bad_price (with min / max)."""
    account_id = str(payload.get("account_id") or "")
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    assert_account_owned(account_id)
    await assert_owner_scope(account_id)
    ref = vault_folder_prices.parse_ref(payload.get("ref"))
    if ref is None:
        raise HTTPException(status_code=400, detail={"error": "bad_ref"})
    raw = payload.get("price_cents")
    cents = None if raw is None else vault_folder_prices.parse_cents(raw)
    if raw is not None and cents is None:
        raise HTTPException(status_code=400, detail={
            "error": "bad_price", "min": vault_folder_prices.MIN_CENTS, "max": vault_folder_prices.MAX_CENTS})
    if ref.startswith("vf:"):
        async with get_session() as s:
            live = (await s.execute(select(VaultFolder.id, VaultFolder.created_by).where(
                VaultFolder.account_id == account_id, VaultFolder.id == int(ref[3:]),
                VaultFolder.deleted_at.is_(None)))).first()
        if live is None or live[1] in vault_internal_folders.RETIRED_CREATORS:
            raise HTTPException(status_code=404, detail="not_found")
        from vault_standard_rules import parse_key, REVIEW
        standard = parse_key(live[1])
        if cents is not None and standard and standard[1] == REVIEW:
            raise HTTPException(status_code=400, detail={"error": "review_category_not_priceable"})
    await vault_folder_prices.put(account_id, ref, cents)
    return {"account_id": account_id, "ref": ref, "price_cents": cents}


@router.post("/admin/vault-ai/reorder")
async def reorder(payload: dict = Body(...)) -> dict[str, Any]:
    """Set manual_order for media. If `folder_id` is given, order is per-folder
    (on vault_folder_items); otherwise it's the global order (on vault_items).
    `order` = [{media_id, manual_order}]. manual_order: 0 first, 1,2,3… front,
    -1 last, -2,-3… back, null = normal."""
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    folder_id = payload.get("folder_id")
    order = payload.get("order") or []
    allowed = await allowed_folder_ids_for_chatter(account_id)
    if allowed is not None and folder_id is not None and _int_or_none(folder_id) not in allowed:
        raise HTTPException(status_code=404, detail="not_found")
    rows: list[tuple[int, int | None]] = []
    for r in order:
        mid = _int_or_none(r.get("media_id")) if isinstance(r, dict) else None
        if mid is None:
            continue
        mo = r.get("manual_order")
        rows.append((mid, int(mo) if mo is not None and str(mo).lstrip("-").isdigit() else None))
    await assert_media_visible(account_id, *(mid for mid, _ in rows))
    n = 0
    async with get_session() as s:
        internal_folder = None
        of_members: set[int] | None = None
        if folder_id is not None:
            fid_int = int(folder_id)
            internal_folder = (await s.execute(select(VaultFolder.id, VaultFolder.created_by).where(
                VaultFolder.account_id == account_id, VaultFolder.id == fid_int))).first()
            if internal_folder is not None and internal_folder[1] in vault_internal_folders.RETIRED_CREATORS:
                raise HTTPException(status_code=404, detail="not_found")
            if internal_folder is None and rows:
                from vault_of_folders_decide import parse_folder_ids
                item_rows = (await s.execute(select(VaultItem.media_id, VaultItem.of_folder_ids).where(
                    VaultItem.account_id == account_id,
                    VaultItem.media_id.in_([mid for mid, _ in rows])))).all()
                of_members = {int(mid) for mid, raw in item_rows if fid_int in parse_folder_ids(raw)}
        for mid, mo in rows:
            # Upsert: an OF-folder item has no membership row, so insert the order row if missing.
            if folder_id is not None:
                fid_int = int(folder_id)
                if internal_folder is not None:
                    res = await s.execute(
                        update(VaultFolderItem)
                        .where(VaultFolderItem.account_id == account_id,
                               VaultFolderItem.folder_id == fid_int,
                               VaultFolderItem.media_id == mid)
                        .values(manual_order=mo)
                    )
                    if not res.rowcount:
                        continue
                else:
                    if of_members is not None and mid not in of_members:
                        continue
                    await s.execute(
                        sqlite_insert(VaultFolderItem)
                        .values(account_id=account_id, folder_id=fid_int,
                                media_id=mid, manual_order=mo)
                        .on_conflict_do_update(
                            index_elements=["account_id", "folder_id", "media_id"],
                            set_={"manual_order": mo},
                        )
                    )
            else:
                await s.execute(
                    update(VaultItem)
                    .where(VaultItem.account_id == account_id, VaultItem.media_id == mid)
                    .values(manual_order=mo)
                )
            n += 1
        await s.commit()
    return {"account_id": account_id, "folder_id": folder_id, "updated": n}



def _unknown_category() -> HTTPException:
    return HTTPException(status_code=400, detail={
        "error": "unknown_category",
        "known": sorted(vault_pack_picker.CATEGORIES)})


@router.get("/admin/vault-ai/pack-candidates")
async def pack_candidates(
    account_id: str = Query(...),
    category: str = Query("feet"),
    limit: int = Query(600),
) -> dict[str, Any]:
    """Every candidate for a category, each carrying the rung it is filed on now.

    The client renders these with `mirrorFullSrc` (/image), never /thumb: the
    thumb is a 300x300 centre-crop of a 3:4 portrait, and feet sit at exactly the
    edge it discards. Judging from the square means judging from less of the
    picture than the vision model saw.
    """
    assert_account_owned(account_id)
    try:
        cat = vault_pack_picker.category(category)
    except vault_pack_picker.UnknownCategory:
        raise _unknown_category() from None
    allowed = await allowed_folder_ids_for_chatter(account_id)
    return {"account_id": account_id,
            **await vault_pack_picker.candidates(account_id, cat, limit=limit, allowed=allowed)}


@router.post("/admin/vault-ai/pack-triage")
async def pack_triage(payload: dict = Body(...)) -> dict[str, Any]:
    """Save the operator's verdicts. Creates the rung folders on first save.

    Folders are `created_by="operator"` and `of_list_id` stays NULL — publishing
    to her real OnlyFans vault is a separate, explicit call.
    """
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    try:
        cat = vault_pack_picker.category(payload.get("category") or "feet")
        verdicts = vault_pack_picker.normalise_verdicts(cat, payload.get("verdicts") or [])
    except vault_pack_picker.UnknownCategory:
        raise _unknown_category() from None
    except vault_pack_picker.UnknownRung as e:
        raise HTTPException(status_code=400, detail={
            "error": "unknown_rung", "rung": str(e)}) from None
    except vault_pack_picker.InvalidMediaIds as e:
        raise HTTPException(status_code=400, detail={
            "error": "invalid_media_ids", "media_ids": e.media_ids}) from None
    if not verdicts:
        raise HTTPException(status_code=400, detail={"error": "verdicts_required"})
    await assert_media_visible(account_id, *verdicts)

    folders = await vault_internal_folders.triage_or_400(
        account_id, cat, verdicts, allowed=await allowed_folder_ids_for_chatter(account_id))
    return {
        "account_id": account_id,
        "category": cat.name,
        "saved": len(verdicts),
        "rejected": sum(1 for r in verdicts.values() if r is None),
        "folders": folders,
    }



import vault_ai_brief  # noqa: E402  (canonical FLAG_KEYS + flags_known)
import vault_ai_fix  # noqa: E402  (the flags grading loop)

router.include_router(vault_of_folders.plan_router)


router.include_router(vault_ai_vision.flags_router)


def _media_id(payload: dict) -> int:
    try:
        return int(payload.get("media_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail={"error": "media_id_required"})


@router.get("/admin/vault-ai/flags-review")
async def flags_review_queue(account_id: str = "", limit: int = 120,
                             only_iffy: bool = False) -> dict[str, Any]:
    """Items for the operator to check, most valuable first.

    The flags pass has been wrong in a different direction after every prompt
    change, and each reversal was invisible to every automatic check and
    obvious to a human in seconds. So looking is part of the product.

    Returns EVERYTHING by default, suspects first. `only_iffy` narrows to the
    nominated ones, and is off by default because the nomination was measured
    and is not good enough to hide things behind: on the graded vault it flags 40 items
    to catch 11 of the 24 that are actually wrong — 28% precision, 46% recall.
    Filtering on that would quietly hide thirteen real errors, which is worse
    than a longer list. The reasons are a SORT ORDER and a set of badges; they
    are not a substitute for looking.
    """
    assert_account_owned(account_id)
    return await vault_ai_fix.review_queue(account_id, limit=limit,
                                           version=vault_ai_vision._FLAGS_VERSION,
                                           only_iffy=only_iffy,
                                           allowed=await allowed_folder_ids_for_chatter(account_id))


@router.post("/admin/vault-ai/flags-review/grade")
async def flags_review_grade(payload: dict = Body(...)) -> dict[str, Any]:
    """Record one verdict: corrections locked, everything else CONFIRMED.

    Body: `{account_id, media_id, corrections?:{region:state}, note?}`.
    Confirming is not a no-op — it is the evidence `flags-accuracy` runs on,
    and without it "the operator agreed" and "nobody looked" are the same
    record.
    """
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    media_id = _media_id(payload)
    await assert_media_visible(account_id, media_id)
    res = await vault_ai_fix.record_grade(
        account_id, media_id,
        corrections=payload.get("corrections") or {},
        version=vault_ai_vision._FLAGS_VERSION, note=str(payload.get("note") or ""))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res)
    return res


@router.get("/admin/vault-ai/flags-accuracy")
async def flags_accuracy(account_id: str = "") -> dict[str, Any]:
    """How often the model agrees with the operator, on THIS vault.

    Counted only over items graded at the CURRENT prompt version. Mixing
    versions measures nothing, and counting ungraded items as correct is how a
    100% gets reported on a vault nobody has checked.
    """
    assert_account_owned(account_id)
    return await vault_ai_fix.flags_accuracy(account_id,
                                             version=vault_ai_vision._FLAGS_VERSION,
                                             allowed=await allowed_folder_ids_for_chatter(account_id))


router.include_router(vault_of_folders.of_router)


router.include_router(vault_ai_vision.describe_router)


# OF's vault search matches server-side on hidden data and returns no tags, only the id list.
_OF_SEARCH_TTL_S = 7 * 24 * 3600
_OF_SEARCH_PAGE = 100
_OF_SEARCH_MAX_PAGES = 30
# A row stamped at the old 240 cap was truncated: re-ask OF. A real 240 stamped since is trusted.
_OF_SEARCH_LEGACY_CAP = 240
_OF_SEARCH_LEGACY_BEFORE = datetime(2026, 11, 15)



async def _harvest_query(account_id: str, q: str, client: Any = None,
                         call: Any = None) -> dict[str, Any]:
    q = (q or "").strip().lower()
    if not q:
        return {"query": q, "count": 0, "source": "empty", "ids": []}
    now = datetime.utcnow()
    async with get_session() as s:
        logrow = await s.get(VaultOfQueryLog, (account_id, q))
    if (logrow and (now - logrow.fetched_at).total_seconds() < _OF_SEARCH_TTL_S
            and not (logrow.match_count == _OF_SEARCH_LEGACY_CAP
                     and logrow.fetched_at < _OF_SEARCH_LEGACY_BEFORE)):
        async with get_session() as s:
            ids = [
                r[0] for r in (
                    await s.execute(
                        select(VaultItem.media_id).where(
                            VaultItem.account_id == account_id,
                            # the whole JSON-quoted term: "ace" never matches "lace"
                            func.lower(func.coalesce(VaultItem.of_terms, "")).like(f"%{json.dumps(q)}%"),
                        )
                    )
                ).all()
            ]
        return {"query": q, "ids": ids, "count": len(ids), "source": "cache"}

    if client is None:
        try:
            client = await asyncio.to_thread(ax._make_client, account_id)
        except Exception:  # noqa: BLE001
            return {"query": q, "ids": [], "count": 0, "source": "no_client"}
    call = call or _paced_call()
    matched: list[int] = []
    offset = 0
    complete = True
    for _ in range(_OF_SEARCH_MAX_PAGES):
        try:
            resp = await call(
                client.vault_media, limit=_OF_SEARCH_PAGE, offset=offset, type="all", sort="desc", query=q,
            )
        except Exception:  # noqa: BLE001
            complete = False
            break
        items = (resp or {}).get("list") or []
        if not items:
            break
        matched += [int(it["id"]) for it in items if it.get("id") is not None]
        if not (resp or {}).get("hasMore"):
            break
        offset += _OF_SEARCH_PAGE

    async with get_session() as s:
        for mid in matched:
            item = await s.get(VaultItem, (account_id, mid))
            if item is None:
                continue
            terms = set(load_json(item.of_terms, []))
            if q in terms:
                continue
            terms.add(q)
            new_search = ((item.search_text or "") + " " + q).strip().lower()
            await s.execute(
                update(VaultItem)
                .where(VaultItem.account_id == account_id, VaultItem.media_id == mid)
                .values(of_terms=json.dumps(sorted(terms)), search_text=new_search)
            )
        if complete:
            await s.execute(
                sqlite_insert(VaultOfQueryLog)
                .values(account_id=account_id, query=q, match_count=len(matched), fetched_at=now)
                .on_conflict_do_update(
                    index_elements=["account_id", "query"],
                    set_={"match_count": len(matched), "fetched_at": now},
                )
            )
        await s.commit()
    return {"query": q, "ids": matched, "count": len(matched),
            "source": "of" if complete else "of_partial"}


@router.post("/admin/vault-ai/search-of")
async def search_of(payload: dict = Body(...)) -> dict[str, Any]:
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    r = await _harvest_query(account_id, str(payload.get("query") or ""))
    ok = await visible_ids(account_id, r.get("ids") or [])
    ids = [i for i in r.get("ids") or [] if i in ok]
    r = {**r, "ids": ids, "count": len(ids)}
    return {"account_id": account_id, **r}


_kw_running: set[str] = set()
_kw_progress: dict[str, dict[str, Any]] = {}


async def _harvest_terms_for(account_id: str) -> list[str]:
    async with get_session() as s:
        rows = (await s.execute(
            select(VaultItem.ai_fields_json).where(
                VaultItem.account_id == account_id, VaultItem.removed_at.is_(None),
                VaultItem.ai_fields_json.is_not(None))
        )).scalars().all()
    return vault_harvest_terms.harvest_terms(load_json(r, None) for r in rows)


async def _run_harvest_keywords(account_id: str) -> None:
    try:
        client = await asyncio.to_thread(ax._make_client, account_id)
        terms = await _harvest_terms_for(account_id)
        total = len(terms)
        done = 0
        matches = 0
        _kw_progress[account_id] = {"total": total, "done": 0, "matches": 0}
        call = _paced_call()
        for kw in terms:
            r = await _harvest_query(account_id, kw, client=client, call=call)
            matches += int(r.get("count") or 0)
            done += 1
            _kw_progress[account_id] = {"total": total, "done": done, "matches": matches}
            await asyncio.sleep(0.1)
        log.info("harvest_keywords done account=%s matches=%s", account_id, matches)
    except Exception:  # noqa: BLE001
        log.exception("harvest_keywords failed account=%s", account_id)
    finally:
        _kw_running.discard(account_id)


@router.post("/admin/vault-ai/harvest-keywords")
async def harvest_keywords(payload: dict = Body(...)) -> dict[str, Any]:
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    if account_id in _kw_running:
        raise HTTPException(status_code=409, detail={"error": "harvest_already_running"})
    _kw_running.add(account_id)
    asyncio.create_task(_run_harvest_keywords(account_id))
    return {"account_id": account_id, "status": "running"}


@router.get("/admin/vault-ai/harvest-keywords/status")
async def harvest_keywords_status(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    progress = _kw_progress.get(account_id)
    if progress is not None and await allowed_folder_ids_for_chatter(account_id) is not None:
        progress = {**progress, "matches": None}
    return {
        "account_id": account_id,
        "running": account_id in _kw_running,
        "progress": progress,
    }



from vault_ai_effective import effective_value, locked_fields as _locked_fields, normalize_tags  # noqa: E402

_EDITABLE_FIELDS = (
    "description", "tags", "explicitness_tier", "suggested_caption", "suggested_script",
    # The exposure flags, editable wherever an item is editable rather than
    # only inside the review modal. They decide the folder, the price and
    # whether something may be mass-sent, so an operator who spots a wrong one
    # while doing something else should be able to fix it there and then. Same
    # override+lock contract as `description`: the edit wins at read time and a
    # forced re-flag skips it.
    *vault_ai_brief.VIS_REGIONS,
    *vault_ai_brief.OVER_KEYS.values(),
    # Operator-set PPV price for this media, in CENTS. The AI never writes this
    # (vision classifies explicitness_tier instead — PLAN correction #3); it is
    # purely an operator choice, and the Composer prices an attachment set at the
    # MAX suggested price across the selection.
    "suggested_price_cents",
    "jev",
)


def _item_edit_view(item: VaultItem, locked: list[str]) -> dict[str, Any]:
    fields = _ai_fields_view(item)
    raw_tags = effective_value(item, "tags", default=[])
    tags = raw_tags if isinstance(raw_tags, list) else normalize_tags(raw_tags)
    return {
        "media_id": item.media_id,
        "id": item.media_id,
        "kind": item.kind,
        "description": effective_value(item, "description"),
        "video_description": item.video_description,
        "tags": tags,
        "explicitness_tier": effective_value(item, "explicitness_tier"),
        "suggested_caption": effective_value(item, "suggested_caption"),
        "suggested_script": effective_value(item, "suggested_script"),
        "suggested_price_cents": effective_value(item, "suggested_price_cents"),
        "describe_status": item.describe_status,
        "locked_fields": locked,
        "fields": fields,
        "jev_picks": vault_jev_manual.stored(item.operator_overrides_json),
        "jev_ai": vault_jev_manual.ai_reading((fields or {}).get(vault_jev_rules.JEV_KEY)),
    }


@router.patch("/admin/vault-ai/items/{media_id}")
async def edit_item(media_id: int, payload: dict = Body(...)) -> dict[str, Any]:
    """Override + lock one or more editable fields on a mirror item.

    Body: `{account_id, fields: {description?, tags?, explicitness_tier?,
    suggested_caption?, suggested_script?}}`. Each supplied field is written to
    `operator_overrides_json`, added to `locked_fields_json`, and projected into
    the same-named legacy column (contract §3 + §6c). Returns the updated row
    (read via effective_value) and the full locked-field list.
    """
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    fields = payload.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise HTTPException(status_code=400, detail={"error": "fields_required"})
    edits = {k: fields[k] for k in _EDITABLE_FIELDS if k in fields}
    if not edits:
        raise HTTPException(status_code=400, detail={"error": "no_editable_fields"})
    await assert_media_visible(account_id, media_id)

    async with immediate_session() as s:
        item = await s.get(VaultItem, (account_id, media_id))
        if item is None:
            raise HTTPException(
                status_code=404, detail={"error": "not_in_mirror", "media_id": media_id}
            )
        col_vals = _edit_values(item, edits)
        await s.execute(
            update(VaultItem)
            .where(VaultItem.account_id == account_id, VaultItem.media_id == media_id)
            .values(**col_vals)
        )
    from vault_standard_folders import after_analysis
    await after_analysis(account_id, media_id)
    async with get_session() as s:
        item = await s.get(VaultItem, (account_id, media_id))
        locked_out = sorted(_locked_fields(item))
        view = _item_edit_view(item, locked_out)
    return {"item": view, "locked": locked_out}


def _edit_values(item: VaultItem, edits: dict[str, Any]) -> dict[str, Any]:
    overrides = load_json(item.operator_overrides_json, {}) or {}
    locked = set(load_json(item.locked_fields_json, []) or [])
    edits = dict(edits)
    jev_patch = None
    if "jev" in edits:
        try:
            jev_patch = vault_jev_manual.check(edits.pop("jev"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail={"error": "bad_jev_pick", "field": str(e)})
    col_vals: dict[str, Any] = {}
    flag_edits: dict[str, Any] = {}
    for field, raw in edits.items():
        if field == "tags":
            ov: Any = normalize_tags(raw)
            col_vals["tags"] = json.dumps(ov)
        elif field == "suggested_price_cents":
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                ov = None
            else:
                try:
                    ov = max(0, int(float(raw)))
                except (TypeError, ValueError):
                    raise HTTPException(
                        status_code=400,
                        detail={"error": "bad_price", "field": field},
                    )
            col_vals[field] = ov
        elif field in vault_ai_brief.VIS_REGIONS:
            if raw not in vault_ai_brief.VIS_STATES:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "bad_region_state", "field": field,
                            "allowed": list(vault_ai_brief.VIS_STATES)})
            ov = raw
            flag_edits[field] = raw
        elif field in vault_ai_brief.OVER_KEYS.values():
            ov = str(raw).strip()[:60] if raw else None
            flag_edits[field] = ov
        elif raw is None:
            ov = None
            col_vals[field] = None
        else:
            ov = str(raw)
            col_vals[field] = ov
        overrides[field] = ov
        locked.add(field)
    if flag_edits:
        merged = load_json(item.ai_fields_json, {}) or {}
        for k, v in flag_edits.items():
            if v is None:
                merged.pop(k, None)
            else:
                merged[k] = v
        col_vals["ai_fields_json"] = json.dumps(merged, ensure_ascii=False,
                                                default=str)
    if jev_patch is not None:
        _jev_edit(item, jev_patch, overrides, locked, col_vals,
                  keep_tier=vault_jev_flags.TIER_COLUMN in edits)
    col_vals["operator_overrides_json"] = json.dumps(overrides, ensure_ascii=False)
    col_vals["locked_fields_json"] = json.dumps(sorted(locked))
    if {"tags", "description", "notes"} & edits.keys():
        col_vals["search_text"] = vault_tags.rebuild_search_text(item, col_vals)
    return col_vals


def _jev_edit(item: VaultItem, patch: dict[str, Any], overrides: dict[str, Any], locked: set[str],
              col_vals: dict[str, Any], *, keep_tier: bool = False) -> None:
    picks = vault_jev_manual.merged(vault_jev_manual.stored(overrides), patch)
    if picks:
        overrides[vault_jev_manual.PICKS_KEY] = picks
    else:
        overrides.pop(vault_jev_manual.PICKS_KEY, None)
    set_ = {k for k, v in patch.items() if v is not None}
    if set_ & {*vault_jev_manual.LANE_PICKS, "lane"}:
        unlock = [*vault_ai_brief.VIS_REGIONS]
    else:
        unlock = ["anus_vis"] if "butt" in set_ else []
    if "lane" in set_ and not keep_tier:
        unlock.append(vault_jev_flags.TIER_COLUMN)
    for k in unlock:
        locked.discard(k)
        overrides.pop(k, None)
    fields = load_json(col_vals.get("ai_fields_json") or item.ai_fields_json, {}) or {}
    key = vault_jev_rules.JEV_KEY
    old = fields.get(key)
    new = vault_jev_manual.overlay(old, picks, vault_jev_manual.kind_of(old, item.kind))
    if new is None:
        fields.pop(key, None)
    else:
        fields[key] = new
    was = vault_jev_flags.reading(old)
    retracted = (was is not None and vault_jev_flags.reading(new) is None and isinstance(old, dict)
                 and old.get("made") == vault_jev_manual.MANUAL)
    if retracted:
        for k in (*was, "_flags_v", "_flags_model"):
            if k not in locked:
                fields.pop(k, None)
    fields = vault_jev_flags.apply(fields, fields.get(key), locked)
    col_vals["ai_fields_json"] = json.dumps(fields, ensure_ascii=False, default=str)
    if vault_jev_flags.TIER_COLUMN not in locked:
        tier = None if retracted else item.explicitness_tier
        col_vals[vault_jev_flags.TIER_COLUMN] = vault_jev_flags.column_tier(fields, tier, locked)


def _import_edits(item: VaultItem, meta: dict[str, Any]) -> dict[str, Any]:
    """An import's per-file details as `_edit_values` edits.

    `meta` is `vault_upload.parse_meta`'s shape (`{hashtags, tag_creators,
    price_cents, ...}`, already normalised) and is trusted as such. Hashtags
    and tagged creators (as `@handle`) are ADDED to the item's tags rather than
    replacing them — a re-import of media the AI has already described must not
    wipe its tags — and they go FIRST: the stored list is capped at 12, and an
    item that already had 12 tags would otherwise keep all of its own and drop
    every one the operator just typed. `notes` is not an edit (it has no
    override+lock contract); `apply_import_meta` writes it as a plain column."""
    add = [*(meta.get("hashtags") or []),
           *("@" + h for h in (meta.get("tag_creators") or []))]
    edits: dict[str, Any] = {}
    if add:
        have = effective_value(item, "tags", default=[]) or []
        if isinstance(have, str):
            have = load_json(have, []) or []
        edits["tags"] = [*add, *(have if isinstance(have, list) else [])]
    if meta.get("price_cents") is not None:
        edits["suggested_price_cents"] = meta["price_cents"]
    return edits


IMPORT_META_NO_ROW = ("this model's vault is not synced here yet, so there was "
                      "no vault row to save them on")


async def apply_import_meta(account_id: str, metas: dict[int, dict]) -> dict[str, Any]:
    applied = 0
    why: list[str] = []
    async with get_session() as s:
        for media_id, meta in (metas or {}).items():
            item = await s.get(VaultItem, (account_id, int(media_id)))
            if item is None or not isinstance(meta, dict):
                why.append(IMPORT_META_NO_ROW)
                continue
            try:
                edits = _import_edits(item, meta)
                col_vals = _edit_values(item, edits) if edits else {}
            except HTTPException as e:
                log.warning("vault import: details for media=%s not applied: %s",
                            media_id, e.detail)
                why.append(f"a value was refused ({e.detail})")
                continue
            if notes := meta.get("notes"):
                col_vals["notes"] = notes
            if not col_vals:
                continue
            await s.execute(
                update(VaultItem)
                .where(VaultItem.account_id == account_id,
                       VaultItem.media_id == int(media_id))
                .values(**col_vals))
            applied += 1
        await s.commit()
    return {"applied": applied, "skipped": len(why),
            "why": "; ".join(dict.fromkeys(why)) or None}


@router.post("/admin/vault-ai/items/{media_id}/hide")
async def hide_item(media_id: int, payload: dict = Body(...)) -> dict[str, Any]:
    """Remove ONE media from the real OF vault (operator-confirmed).

    Same mechanism the duplicates sweep uses — OF's own "Remove selected items
    from vault" (`PUT /vault/media/hidden`) via `of_client.hide_vault_media`: the
    media is HIDDEN, not destroyed, so anything already attached to a sent PPV or
    a live post keeps working. **OF exposes no unhide**, so the UI must confirm
    before calling this.

    Unlike /duplicates/hide there is no cluster to re-derive — the operator is
    pointing at one specific item — so the guards are ownership of the account
    and membership of the media: hiding cannot be undone, and a details drawer
    left open across a model switch pointed this at another model's media id.
    """
    account_id = str(payload.get("account_id") or "")
    assert_account_owned(account_id)
    if not account_id:
        raise HTTPException(status_code=400, detail={"error": "account_id_required"})
    await vault_of_folders._reject_foreign_media(account_id, [int(media_id)])

    refuse_if_platform_lacks(account_id, "hide_vault_media", "remove from vault")
    client = await asyncio.to_thread(ax._make_client, account_id)
    try:
        await asyncio.to_thread(client.hide_vault_media, [int(media_id)])
    except Exception as e:  # noqa: BLE001
        log.warning("vault item hide failed account=%s media=%s",
                    account_id, media_id, exc_info=True)
        raise HTTPException(status_code=502, detail={
            "error": "of_hide_failed", "detail": str(e)[:300],
            "media_id": int(media_id)})

    now = datetime.utcnow()
    async with get_session() as s:
        await s.execute(
            update(VaultItem)
            .where(VaultItem.account_id == account_id,
                   VaultItem.media_id == int(media_id))
            .values(removed_at=now)
        )
        await s.commit()
    try:
        await vault_cache.invalidate(account_id)
    except Exception:  # noqa: BLE001
        pass
    log.info("vault item hidden account=%s media=%s", account_id, media_id)
    return {"ok": True, "media_id": int(media_id), "hidden": True}
