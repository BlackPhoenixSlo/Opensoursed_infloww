from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime
from typing import Iterable

from sqlalchemy import select

import auto_exclude_decide as aed
import of_pacing
import of_paging
import platforms
from audiences import broadcast_lock
from db.engine import get_session
from db.models import Account, List as ListModel
from send_tripwire import CellHeld

log = logging.getLogger("of-relay.audiences")

AUTO_EXCLUDE_LIST_NAME = "Auto_Exclude"
AUTO_EXCLUDE_ALT_LIST_NAME = "Auto_Exclude_B"
AUTO_EXCLUDE_KIND = "auto_exclude"


def _auto_exclude_list_blocking(client, name: str = AUTO_EXCLUDE_LIST_NAME) -> tuple[int, int | None, bool]:
    row = of_paging.find_list(client, name)
    if row is None:
        return client.create_list(name).get("id"), None, True
    count = row.get("usersCount")
    return int(row["id"]), (int(count) if isinstance(count, (int, float)) else None), False


def _auto_exclude_list_id_blocking(client, name: str = AUTO_EXCLUDE_LIST_NAME) -> int:
    return _auto_exclude_list_blocking(client, name)[0]


def _reconcile_exclude_list_blocking(client, list_id, members: set[int], ids: set[int]) -> int:
    stale = sorted(members - ids)
    _add_missing_blocking(client, list_id, members, ids)
    failed = 0
    for uid in stale:
        try:
            client.remove_user_from_list(list_id, uid)
        except CellHeld:
            raise
        except Exception:  # noqa: BLE001 — counted: failed > 0 leaves the mirror unset, so the next send swaps lists
            log.warning("auto_exclude remove failed account-list=%s uid=%s", list_id, uid)
            failed += 1
        members.discard(uid)
    return failed


def batch_add_users(client, list_id, uids: list[int]) -> tuple[list[int], list[int]]:
    return of_paging.batch_add_users(client, int(list_id), uids)


def _add_missing_blocking(client, list_id, members: set[int], ids: set[int]) -> None:
    to_add = sorted(ids - members)
    added_batch, remaining = batch_add_users(client, list_id, to_add)
    members.update(added_batch)
    add_fail = 0
    last_err: Exception | None = None
    for uid in remaining:
        try:
            client.add_user_to_list(list_id, uid)
        except Exception as e:  # noqa: BLE001 — per-user tolerance, see above
            if not of_paging.unlistable(e):
                raise
            add_fail += 1
            last_err = e
            continue
        members.add(uid)
    # Judge by coverage, not add success: an un-addable id returns in to_add every tick, so at steady state "every add failed" is routine, not systemic.
    if ids and not (ids & members):
        raise last_err or RuntimeError(
            "auto_exclude: no ids could be listed — exclude guard is empty")
    if add_fail:
        log.warning("auto_exclude partial account-list=%s added=%d skipped=%d (last=%r)",
                    list_id, len(to_add) - add_fail, add_fail, last_err)


_ae_mirrors: dict[str, aed.Mirror] = {}
_ae_refreshes: dict[str, asyncio.Task] = {}
_ae_active: dict[str, str] = {}
AE_PAGE_TRIES = 3


def _ae_swap_blocking(account_id: str, client, active_name: str, ids: set[int]) -> int:
    alt_name = aed.alt_list_name(active_name, AUTO_EXCLUDE_LIST_NAME, AUTO_EXCLUDE_ALT_LIST_NAME)
    alt_id = int(_auto_exclude_list_id_blocking(client, alt_name))
    client.clear_list(alt_id)
    alt_members: set[int] = set()
    _add_missing_blocking(client, alt_id, alt_members, ids)
    _ae_active[account_id] = alt_name
    _ae_mirrors[account_id] = aed.Mirror(alt_id, alt_members, frozenset(ids), time.time())
    return alt_id


def _ensure_exclude_mirror_blocking(account_id: str, client, ids: set[int]) -> int:
    active_name = _ae_active.get(account_id, AUTO_EXCLUDE_LIST_NAME)
    t0 = time.monotonic()
    try:
        list_id, users_count, created = _auto_exclude_list_blocking(client, active_name)
        list_id = int(list_id)
        m = _ae_mirrors.pop(account_id, None)
        if created:
            m = aed.Mirror(list_id, set(), frozenset(ids), time.time())
        elif m is not None and m.list_id != list_id:
            log.warning("auto_exclude: %s list=%s is now list=%s on OF — mirror dropped",
                        active_name, m.list_id, list_id)
            m = None
        if m is None:
            alt_id = _ae_swap_blocking(account_id, client, active_name, ids)
            log.info("auto_exclude reconcile account-list=%s mode=cold_swap prev_list=%s added=%d ms=%d",
                     alt_id, list_id, len(_ae_mirrors[account_id].members),
                     int((time.monotonic() - t0) * 1000))
            return alt_id
        if users_count is not None and users_count != len(m.members):
            log.info("auto_exclude account-list=%s usersCount=%d mirror=%d",
                     list_id, users_count, len(m.members))
        stale = m.members - ids
        n_members, n_keep = len(m.members), len(m.members & ids)
        if aed.reconcile_mode(n_members, len(stale), n_keep, can_clear=True) == "swap":
            alt_id = _ae_swap_blocking(account_id, client, active_name, ids)
            log.info("auto_exclude reconcile account-list=%s mode=swap prev_list=%s members=%d "
                     "stale=%d added=%d ms=%d", alt_id, list_id, n_members, len(stale),
                     len(_ae_mirrors[account_id].members), int((time.monotonic() - t0) * 1000))
            return alt_id
        m.guard = frozenset(ids)
        if _reconcile_exclude_list_blocking(client, list_id, m.members, ids) == 0:
            _ae_mirrors[account_id] = m
        return list_id
    except BaseException:
        _ae_mirrors.pop(account_id, None)
        raise


def _ensure_exclude_blocking(account_id: str, client, ids: set[int]) -> tuple[int, bool]:
    if of_paging.can_clear_list(account_id, client):
        return _ensure_exclude_mirror_blocking(account_id, client, ids), False
    active_name = _ae_active.get(account_id, AUTO_EXCLUDE_LIST_NAME)
    list_id = int(_auto_exclude_list_id_blocking(client, active_name))
    m = _ae_mirrors.get(account_id)
    if m is not None and m.list_id == list_id:
        m.guard = frozenset(ids)
        _add_missing_blocking(client, list_id, m.members, ids)
        return list_id, aed.refresh_due(m, time.time())
    if m is not None:
        log.warning("auto_exclude: Auto_Exclude list=%s is now list=%s on OF — mirror "
                    "dropped, crawled again", m.list_id, list_id)
        del _ae_mirrors[account_id]
    t0 = time.monotonic()
    members, truncated = of_paging.list_member_ids(
        client, list_id, list_page=platforms.for_account(account_id).list_page)
    if not truncated:
        stale = members - ids
        n_before = len(members)
        _reconcile_exclude_list_blocking(client, list_id, members, ids)
        log.info("auto_exclude reconcile account-list=%s mode=per_user members=%d stale=%d "
                 "target=%d ms=%d",
                 list_id, n_before, len(stale), len(ids), int((time.monotonic() - t0) * 1000))
        return list_id, False
    log.warning("auto_exclude: Auto_Exclude list=%s crawl incomplete (%d read in "
                "%.1fs) — incremental: adds only, stale members go in the background refresh",
                list_id, len(members), time.monotonic() - t0)
    m = _ae_mirrors[account_id] = aed.Mirror(list_id, members, frozenset(ids), time.time())
    _add_missing_blocking(client, list_id, m.members, ids)
    return list_id, True


class _ResumableLists:

    def __init__(self, client):
        self._c = client
        self.pages = 0

    def list_users_in(self, list_id, **kw):
        for i in range(AE_PAGE_TRIES):
            try:
                page = self._c.list_users_in(list_id, **kw)
            except Exception as e:  # noqa: BLE001 — retried, the last one raises
                if i == AE_PAGE_TRIES - 1 or of_pacing.retry_after(e) is not None:
                    raise
                time.sleep(1.0 + i)
                continue
            self.pages += 1
            return page

    def get_list(self, list_id):
        return self._c.get_list(list_id)


def _ae_apply_batch_blocking(client, m: aed.Mirror, kind: str, uids: list[int],
                             skip: set[int], stats: aed.RefreshStats) -> None:
    add = kind == "add"
    call = client.add_user_to_list if add else client.remove_user_from_list
    for uid in uids:
        try:
            call(m.list_id, uid)
        except Exception:  # noqa: BLE001 — refused add (deleted / blocked) or a stale member we can't drop
            skip.add(uid)
            if add:
                stats.add_fail += 1
            else:
                stats.remove_fail += 1
            continue
        if add:
            m.members.add(uid)
            stats.adds += 1
        else:
            m.members.discard(uid)
            stats.removes += 1


async def _refresh_auto_exclude(account_id: str, client) -> aed.RefreshStats | None:
    aid = str(account_id)
    m = _ae_mirrors.get(aid)
    if m is None:
        return None
    t0 = time.monotonic()
    stats = aed.RefreshStats()
    try:
        async with broadcast_lock(aid):
            snap = set(m.members)
        lists = _ResumableLists(client)
        crawled, truncated = await asyncio.to_thread(
            of_paging.list_member_ids, lists, m.list_id, max_pages=aed.REFRESH_MAX_PAGES,
            list_page=platforms.for_account(aid).list_page)
        stats.crawled, stats.crawl_s = len(crawled), round(time.monotonic() - t0, 2)
        async with broadcast_lock(aid):
            if _ae_mirrors.get(aid) is not m:
                return stats
            if truncated:
                m.members |= crawled
            else:
                m.members = crawled | (m.members - snap)
        if truncated:
            if lists.pages >= aed.REFRESH_MAX_PAGES:
                log.error("auto_exclude refresh account=%s list=%s crawl hit its %d-page backstop "
                          "(%d read) — mirror kept, reconciling observed members", aid, m.list_id,
                          aed.REFRESH_MAX_PAGES, len(crawled))
            else:
                log.warning("auto_exclude refresh account=%s list=%s crawl incomplete "
                            "(%d read in %d pages) — mirror kept, reconciling observed members",
                            aid, m.list_id, len(crawled), lists.pages)
        skip: set[int] = set()
        while True:
            async with broadcast_lock(aid):
                batch = (aed.next_batch(m.members, m.guard, aed.BATCH, skip)
                         if _ae_mirrors.get(aid) is m else None)
                if batch is not None:
                    await asyncio.to_thread(_ae_apply_batch_blocking, client, m, *batch,
                                            skip, stats)
                    stats.holds += 1
            if batch is None:
                break
            await asyncio.sleep(0)
        if not truncated and lists.pages <= of_paging.MAX_PAGES and _ae_mirrors.get(aid) is m:
            del _ae_mirrors[aid]
    finally:
        m.refreshed_at = time.time()
        stats.s = round(time.monotonic() - t0, 2)
    log.info("auto_exclude refresh account=%s list=%s members=%d %s", aid, m.list_id,
             len(m.members), stats)
    return stats


async def _run_auto_exclude_refresh(account_id: str, client) -> None:
    try:
        await of_pacing.walk(account_id, "auto_exclude", lambda: _refresh_auto_exclude(account_id, client))
    except Exception:  # noqa: BLE001 — the next due send schedules another
        log.warning("auto_exclude refresh failed account=%s", account_id, exc_info=True)


def _schedule_auto_exclude_refresh(account_id: str, client):
    aid = str(account_id)
    t = _ae_refreshes.get(aid)
    if t is not None and not t.done():
        return t
    t = asyncio.get_running_loop().create_task(_run_auto_exclude_refresh(aid, client))
    _ae_refreshes[aid] = t
    return t


async def _load_ae_active(account_id: str) -> str:
    async with get_session() as s:
        name = (await s.execute(
            select(ListModel.name).where(
                ListModel.account_id == account_id,
                ListModel.kind == AUTO_EXCLUDE_KIND,
            )
        )).scalars().first()
    if name in (AUTO_EXCLUDE_LIST_NAME, AUTO_EXCLUDE_ALT_LIST_NAME):
        return name
    return AUTO_EXCLUDE_LIST_NAME


async def _save_ae_active(account_id: str, name: str, of_list_id: int) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        if await s.get(Account, account_id) is None:
            return
        row = (await s.execute(
            select(ListModel).where(
                ListModel.account_id == account_id,
                ListModel.kind == AUTO_EXCLUDE_KIND,
            )
        )).scalars().first()
        if row is None:
            s.add(ListModel(
                account_id=account_id,
                of_list_id=int(of_list_id),
                name=name,
                kind=AUTO_EXCLUDE_KIND,
                is_system=True,
                synced_at=now,
            ))
        else:
            row.name = name
            row.of_list_id = int(of_list_id)
            row.synced_at = now


async def ensure_exclude_list(
    account_id: str,
    ids: Iterable[int],
    *,
    client=None,
    claim=None,
) -> int | None:
    idset = {int(x) for x in (ids or set())}
    if not idset:
        return None
    c = client
    if c is None:
        import automation_executor as ax
        c = await asyncio.to_thread(ax._make_client, account_id)
    aid = str(account_id)
    if aid not in _ae_active:
        _ae_active[aid] = await _load_ae_active(aid)
    prev_active = _ae_active[aid]
    with claim.preparing() if claim is not None else contextlib.nullcontext():
        list_id, refresh = await asyncio.to_thread(_ensure_exclude_blocking, aid, c, idset)
    cur_active = _ae_active.get(aid, AUTO_EXCLUDE_LIST_NAME)
    if cur_active != prev_active:
        try:
            await _save_ae_active(aid, cur_active, list_id)
        except Exception:
            _ae_active[aid] = prev_active
            _ae_mirrors.pop(aid, None)
            raise
    if refresh:
        _schedule_auto_exclude_refresh(aid, c)
    log.info("auto_exclude synced account=%s list=%s ids=%d",
             account_id, list_id, len(idset))
    return list_id
