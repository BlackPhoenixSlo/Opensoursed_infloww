from __future__ import annotations

import asyncio
import logging
import time
import weakref
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Annotated, Any, Callable, Literal, Sequence

from curl_cffi import requests as curl_requests
from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel, BeforeValidator, Field

import audit_log
import of_pacing
import platforms
from accounts import UUID_SHAPE
from attribution import is_synthetic_msg_id
import tx_rollup
from auth import assert_account_owned
from of_coerce import cents_or_zero
from of_client import OFAPIError
from relay_host import load_client as _load_client
from relay_shim import media_vault_id, vault_id
from side_effect_gate import refuse_if_platform_lacks

log = logging.getLogger("of-relay.vault_sends")
router = APIRouter()


def _only_ids(raw: Any) -> Any:
    return [i for x in raw if (i := vault_id(x))] if isinstance(raw, list) else raw


_MediaIds = Annotated[list[int], BeforeValidator(_only_ids)]


class _VaultSendBody(BaseModel):
    account_id: str
    fan_id: int
    media_ids: _MediaIds = Field(default_factory=list)
    message_id: int | None = None
    price_cents: int = Field(0, ge=0, description="PPV price in cents (0 = free send)")


@router.post("/admin/vault/sends")
async def admin_vault_sends_create(body: _VaultSendBody = Body(...)) -> dict[str, Any]:
    """Record vault sends for positive media ids, merging repeats when a message id is supplied."""
    assert_account_owned(body.account_id)
    if body.message_id is not None:
        item = _VaultBackfillItem(message_id=body.message_id, media_ids=body.media_ids, price_cents=body.price_cents)
        inserted, _, _ = await _upsert_sends(body.account_id, body.fan_id, [item])
        return {"ok": True, "inserted": inserted}
    from db.engine import get_session
    from db.models import VaultSend
    if not body.media_ids:
        return {"ok": True, "inserted": 0}
    async with get_session() as s:
        for mid in body.media_ids:
            s.add(VaultSend(
                account_id=body.account_id,
                fan_id=body.fan_id,
                media_id=mid,
                price_cents=body.price_cents,
            ))
        await s.commit()
    return {"ok": True, "inserted": len(body.media_ids)}


class _VaultBackfillItem(BaseModel):
    message_id: int
    media_ids: _MediaIds = Field(default_factory=list)
    price_cents: int = Field(0, ge=0)
    was_purchased: bool | None = None
    sent_at: str | None = Field(None, description="OF's createdAt (ISO); the row's sent_at when inserted.")


class _VaultBackfillBody(BaseModel):
    account_id: str
    fan_id: int
    items: list[_VaultBackfillItem] = Field(default_factory=list)


async def _existing_sends(s, account_id: str, fan_id: int, msg_ids: set[int]) -> dict[tuple[int, int], list[tuple[int, bool | None]]]:
    from db.models import VaultSend
    from sqlalchemy import select

    existing: dict[tuple[int, int], list[tuple[int, bool | None]]] = {}
    if msg_ids:
        res = await s.execute(
            select(VaultSend.id, VaultSend.media_id, VaultSend.message_id, VaultSend.was_purchased)
            .where(
                VaultSend.account_id == account_id,
                VaultSend.fan_id == fan_id,
                VaultSend.message_id.in_(msg_ids),
            ),
        )
        for row_id, mid, msg, bought in res.all():
            if msg is not None:
                existing.setdefault((mid, msg), []).append((row_id, bought))
    return existing


def _plan_sends(items: list[_VaultBackfillItem], existing) -> tuple[dict[tuple[int, int], dict[str, Any]], set[int], int, int]:
    flip: set[int] = set()
    pending: dict[tuple[int, int], dict[str, Any]] = {}
    updated = skipped = 0
    for item in items:
        sent_at = _parse_of_iso(item.sent_at)
        for mid in item.media_ids:
            key = (mid, item.message_id)
            if key in pending:
                if item.was_purchased:
                    pending[key]["was_purchased"] = True
                skipped += 1
                continue
            rows = existing.get(key)
            if rows is not None:
                todo = {rid for rid, bought in rows if bought is not True} if item.was_purchased else set()
                if todo - flip:
                    updated += 1
                    flip |= todo
                else:
                    skipped += 1
                continue
            pending[key] = {
                "media_id": mid,
                "message_id": item.message_id,
                "price_cents": item.price_cents,
                "was_purchased": item.was_purchased,
                **({"sent_at": sent_at} if sent_at else {}),
            }
    return pending, flip, updated, skipped


_VAULT_SEND_CHUNK = 80


async def _upsert_sends(account_id: str, fan_id: int, items: list[_VaultBackfillItem]) -> tuple[int, int, int]:
    from db.engine import get_session
    from db.of_writer import immediate_session
    from db.models import VaultSend
    from sqlalchemy import insert, update

    msg_ids = {it.message_id for it in items}
    async with get_session() as s:
        pending, flip, updated, skipped = _plan_sends(items, await _existing_sends(s, account_id, fan_id, msg_ids))
    if not pending and not flip:
        return 0, updated, skipped
    async with immediate_session() as s:
        pending, flip, updated, skipped = _plan_sends(items, await _existing_sends(s, account_id, fan_id, msg_ids))
        if pending:
            now = datetime.utcnow()
            rows = [{"account_id": account_id, "fan_id": fan_id, **f, "sent_at": f.get("sent_at", now)}
                    for f in pending.values()]
            for i in range(0, len(rows), _VAULT_SEND_CHUNK):
                await s.execute(insert(VaultSend).values(rows[i : i + _VAULT_SEND_CHUNK]))
        if flip:
            await s.execute(update(VaultSend).where(VaultSend.id.in_(flip)).values(was_purchased=True))
    return len(pending), updated, skipped


@router.post("/admin/vault/sends/backfill")
async def admin_vault_sends_backfill(body: _VaultBackfillBody = Body(...)) -> dict[str, Any]:
    """Bulk-insert vault-send rows from chat history. The frontend calls
    this whenever a chat opens — every outgoing message with media that
    DOESN'T already have a vault_send row gets one. Idempotent: existing
    rows are detected via (account_id, fan_id, media_id, message_id) and
    skipped, so it's safe to fire on every chat-open without dupes. An
    existing row the item shows bought (`was_purchased` true) flips to
    bought (`updated`); a bought row never flips back.

    This is how we cover historical sends (pre-tracking), without
    requiring a one-off backfill job."""
    assert_account_owned(body.account_id)
    if not body.items:
        return {"ok": True, "inserted": 0, "updated": 0, "skipped": 0}
    pairs = [
        (mid, item.message_id, bool(item.was_purchased))
        for item in body.items
        for mid in item.media_ids
    ]
    if not pairs:
        return {"ok": True, "inserted": 0, "updated": 0, "skipped": 0}
    import read_cache
    tables = ("vault_sends",)
    kkey = ("vault_sends_known", body.account_id, body.fan_id)
    hit, known = read_cache.get(tables, kkey, mutation_only=True, account_id=body.account_id, fan_id=body.fan_id)
    if hit and all((mid, msg_id) in known and (not bought or known[(mid, msg_id)]) for mid, msg_id, bought in pairs):
        return {"ok": True, "inserted": 0, "updated": 0, "skipped": len(pairs)}
    st = read_cache.stamp(tables, mutation_only=True, account_id=body.account_id, fan_id=body.fan_id)
    inserted, updated, skipped = await _upsert_sends(body.account_id, body.fan_id, body.items)
    if updated == 0:
        cur_hit, cur_known = read_cache.get(tables, kkey, mutation_only=True, account_id=body.account_id, fan_id=body.fan_id)
        merged = dict(cur_known) if cur_hit else {}
        for mid, msg_id, bought in pairs:
            pair = (mid, msg_id)
            merged[pair] = bool(merged.get(pair) or bought)
        if len(merged) <= 2000:
            read_cache.store(tables, kkey, merged, st, mutation_only=True, account_id=body.account_id, fan_id=body.fan_id)
    out: dict[str, Any] = {"ok": True, "inserted": inserted, "updated": updated, "skipped": skipped}
    if inserted or updated:
        out["history"] = await _fan_history(account_id=body.account_id, fan_id=body.fan_id)
    return out


def _parse_of_iso(s: Any) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _session_user_id(account_id: str, client: Any) -> int | str | None:
    platform = platforms.for_account(account_id)
    if platforms.Lack.WALL_MEDIA in platform.lacks:
        return None
    s = str(client.user_id)
    if platform.creator_id_is_uuid:
        return s if UUID_SHAPE.fullmatch(s) else None
    if not (s.isascii() and s.isdigit()):
        return None
    n = int(s)
    return n if n > 0 else None


@router.get("/admin/vault/wall-media")
async def admin_vault_wall_media(
    request: Request,
    account_id: str = Query(...),
    pages: int = Query(5, ge=1, le=20, description="Max OF /posts pages to walk per call."),
    limit: int = Query(50, ge=1, le=50, description="Posts per page."),
    force: bool = Query(False, description="Force a re-scan from the top, ignoring the cached watermarks. UI's '↻ refresh' button."),
) -> dict[str, Any]:
    """Aggregate every vault media id ever posted on this model's wall,
    backed by SQLite (`wall_media` + `wall_scan_state`) so subsequent
    calls are O(diff-since-last-scan) instead of the old 5-page
    (~250-post) re-walk every hour.

    Two operating modes (state per-account in `wall_scan_state`):
      • Backfill: walks BACKWARD from `oldest_post_published_at` using
        OF's beforePublishTime cursor. Used until we hit the bottom of
        the post feed; `pages` per call so creators with thousands of
        posts amortize the walk over several picker opens.
      • Refresh: once `fully_backfilled=True`, walks FORWARD from the
        top and stops at the post matching `newest_post_published_at`.
        Usually a single page round-trip — creators rarely post 50
        wall items between picker opens.

    Returns the UNION of every media_id we've ever recorded for this
    account plus scan status. `has_more=true` means DB coverage is
    incomplete (older history remains) — the frontend uses it to
    optionally trigger another fetch in the background.

    The Creator's own id comes from the session the Relay holds
    (`client.user_id`), never a `/users/me` call. The OF httpx calls
    (`client.user_posts(...)`) are blocking; we run each via
    `asyncio.to_thread` so the event loop stays responsive — the up-to-5 sequential page walks otherwise
    froze SSE / webhooks for the full duration (observed 13.5s in the
    wild). `request.is_disconnected()` checks between pages so a folder
    switch mid-walk frees the per-account proxy slot promptly."""
    from db.engine import get_session
    from db.models import WallMedia, WallScanState
    from sqlalchemy import func, select
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    client = _load_client(account_id)
    my_id = _session_user_id(account_id, client)
    if my_id is None:
        refuse_if_platform_lacks(account_id, "list_posts", "wall media")
        raise HTTPException(status_code=500, detail="Could not resolve current user id from /users/me")

    async with get_session() as s:
        state = (await s.execute(
            select(WallScanState).where(WallScanState.account_id == account_id)
        )).scalar_one_or_none()
        if force and state is not None:
            state.newest_post_published_at = None
            state.oldest_post_published_at = None
            state.fully_backfilled = False
            await s.flush()
        prev_newest = state.newest_post_published_at if state else None
        prev_oldest = state.oldest_post_published_at if state else None
        prev_backfilled = bool(state.fully_backfilled) if state else False
        prev_total = int(state.scanned_posts_total) if state else 0
        prev_scan_at = state.last_scan_at if state else None

    if prev_newest is None and prev_oldest is None:
        mode = "first"
        before: str | None = None
        stop_forward_at: datetime | None = None
    elif prev_backfilled:
        mode = "refresh"
        before = None
        stop_forward_at = prev_newest
    else:
        mode = "backfill"
        before = (
            f"{prev_oldest.timestamp():.6f}"
            if prev_oldest is not None else None
        )
        stop_forward_at = None

    new_rows: list[dict[str, Any]] = []
    seen_media_in_call: set[int] = set()
    scanned = 0
    page_newest_ts: datetime | None = None
    page_oldest_ts: datetime | None = None
    hit_known_top = False
    of_has_more = False
    pins_lead = platforms.for_account(account_id).pins_lead_wall
    failed: Exception | None = None
    for _ in range(pages):
        if await request.is_disconnected():
            raise HTTPException(status_code=499, detail="client disconnected")
        try:
            resp = await asyncio.to_thread(
                client.user_posts,
                my_id,
                limit=limit,
                skip_users="all",
                format="infinite",
                before_publish_time=before,
            )
        except (OFAPIError, curl_requests.exceptions.RequestException) as e:
            failed = e
            break
        posts = resp.get("list", []) if isinstance(resp, dict) else []
        if not posts:
            break
        scanned += len(posts)
        for post in posts:
            pid = post.get("id")
            posted_at = _parse_of_iso(post.get("postedAt") or post.get("postedAtPrecise"))
            pinned = pins_lead and bool(post.get("isPinned"))
            if posted_at and not pinned and (page_newest_ts is None or posted_at > page_newest_ts):
                page_newest_ts = posted_at
            if posted_at and not pinned and (page_oldest_ts is None or posted_at < page_oldest_ts):
                page_oldest_ts = posted_at
            if mode == "refresh" and stop_forward_at and posted_at and posted_at <= stop_forward_at:
                hit_known_top = hit_known_top or not pinned
                continue
            try:
                post_price_cents = int(round(float(post.get("price") or 0) * 100))
            except (TypeError, ValueError):
                post_price_cents = 0
            if post_price_cents < 0:
                post_price_cents = 0
            for m in (post.get("media") or []):
                mid = m.get("id")
                if isinstance(mid, int) and mid > 0 and mid not in seen_media_in_call:
                    seen_media_in_call.add(mid)
                    new_rows.append({
                        "account_id": account_id,
                        "media_id": mid,
                        "post_id": int(pid) if isinstance(pid, int) else None,
                        "post_published_at": posted_at,
                        "price_cents": post_price_cents,
                    })
        of_has_more = bool(resp.get("hasMore"))
        if hit_known_top:
            break
        if not of_has_more:
            break
        before = resp.get("tailMarker")
        if not before:
            break

    if failed is not None and not scanned and mode == "first":
        status, body, _ = of_pacing.upstream(failed)
        raise HTTPException(status_code=502, detail={"upstream_status": status if status is not None else "network",
                                                     "upstream_body": (body or str(failed))[:2000]}) from failed

    now = datetime.utcnow()
    new_fully_backfilled = prev_backfilled
    if failed is None and (mode == "first" or (mode == "backfill" and not of_has_more)):
        new_fully_backfilled = not of_has_more

    new_newest = page_newest_ts
    if prev_newest is not None and (new_newest is None or prev_newest > new_newest):
        new_newest = prev_newest
    new_oldest = page_oldest_ts
    if prev_oldest is not None and (new_oldest is None or prev_oldest < new_oldest):
        new_oldest = prev_oldest

    incomplete_refresh = mode == "refresh" and failed is not None
    progress = {} if incomplete_refresh else {
        "newest_post_published_at": new_newest,
        "last_scan_at": now,
        "scanned_posts_total": prev_total + scanned,
    }
    scan_state = {"oldest_post_published_at": new_oldest, "fully_backfilled": new_fully_backfilled, **progress}

    from db import account_purge
    from db.models import Account

    if (mode == "refresh" and not new_rows
            and (new_newest, new_oldest, new_fully_backfilled) == (prev_newest, prev_oldest, prev_backfilled)):
        account_purge.check_write(account_id)
        last_scan_at = prev_scan_at if incomplete_refresh else now
    else:
        async with account_purge.write_guard(account_id), get_session() as s:
            await s.execute(
                sqlite_insert(Account)
                .values(id=account_id, is_active_default=False)
                # wall_media FKs accounts.id, which may not exist if import_legacy never ran.
                .on_conflict_do_nothing(index_elements=["id"])
            )
            if new_rows:
                ins = sqlite_insert(WallMedia).values(new_rows)
                await s.execute(
                    ins.on_conflict_do_update(
                        index_elements=["account_id", "media_id"],
                        # MAX keeps the paid signal for media seen in both a free and a paid wall post.
                        set_={"price_cents": func.max(WallMedia.price_cents, ins.excluded.price_cents)},
                    )
                )
            last_scan_at, new_newest = (await s.execute(
                sqlite_insert(WallScanState)
                .values(account_id=account_id, **scan_state)
                .on_conflict_do_update(index_elements=["account_id"], set_=scan_state)
                .returning(WallScanState.last_scan_at, WallScanState.newest_post_published_at)
            )).one()

    import read_cache
    wm_tables = ("wall_media",)
    wm_key = ("wall_media_all", account_id)
    hit, cached = read_cache.get(wm_tables, wm_key)
    if hit:
        media_ids, media_prices = list(cached[0]), dict(cached[1])
    else:
        st = read_cache.stamp(wm_tables)
        async with get_session() as s:
            all_rows = (await s.execute(
                select(WallMedia.media_id, WallMedia.price_cents)
                .where(WallMedia.account_id == account_id)
            )).all()
        media_ids = sorted({int(mid) for mid, _ in all_rows})
        media_prices = {
            str(int(mid)): int(cents)
            for mid, cents in all_rows
            if cents and int(cents) > 0
        }
        read_cache.store(wm_tables, wm_key, (tuple(media_ids), dict(media_prices)), st)
    return {
        "media_ids": media_ids,
        "media_prices": media_prices,
        "scanned_posts": scanned,
        "new_media_count": len(new_rows),
        "has_more": not new_fully_backfilled,
        "fully_backfilled": new_fully_backfilled,
        "incomplete": failed is not None,
        "mode": mode,
        "last_scan_at": last_scan_at.isoformat() + "Z" if last_scan_at else None,
        "newest_post_published_at": new_newest.isoformat() + "Z" if new_newest else None,
        "oldest_post_published_at": new_oldest.isoformat() + "Z" if new_oldest else None,
    }


@router.get("/admin/vault/fan-history")
async def admin_vault_fan_history(
    account_id: str = Query(...),
    fan_id: int = Query(...),
) -> dict[str, Any]:
    """Per-media send history for ONE fan. Drives the vault-picker's
    'sent / purchased / unseen' badges with an O(1) lookup per tile.

    Returns:
      by_media: { "<media_id>": { send_count, last_sent_at,
                                  last_price_cents, was_purchased,
                                  last_purchase_at, total_paid_cents,
                                  last_message_id } }

    `was_purchased` mirrors the column on vault_sends — true once a
    transaction with the same message_id is observed.
    `last_purchase_at` / `total_paid_cents` come from joining the
    transactions table (kind in {message, ppv}) on message_id."""
    return await _fan_history(account_id, fan_id)


async def _fan_history(account_id: str, fan_id: int) -> dict[str, Any]:
    import copy
    import read_cache
    tables = ("vault_sends", "messages.unsent", "transactions.core", "accounts")
    key = ("vault_fan_history", account_id, fan_id)
    hit, cached = read_cache.get(tables, key, account_id=account_id, fan_id=fan_id)
    if hit:
        return copy.deepcopy(cached)
    st = read_cache.stamp(tables, account_id=account_id, fan_id=fan_id)
    from db.engine import get_session
    from db.models import Message, Transaction, VaultSend
    from sqlalchemy import select
    unsent = select(Message.message_id).where(
        Message.account_id == VaultSend.account_id,
        Message.fan_id == VaultSend.fan_id,
        Message.message_id == VaultSend.message_id,
        Message.is_unsent.is_(True),
    ).exists()
    async with get_session() as s:
        currency = (await tx_rollup.ledger(s, [account_id])).of(account_id)
        sends_res = await s.execute(
            select(VaultSend, unsent)
            .where(VaultSend.account_id == account_id, VaultSend.fan_id == fan_id)
            .order_by(VaultSend.sent_at.desc(), VaultSend.message_id.desc(), VaultSend.id.desc()),
        )
        rows = sends_res.all()
        sends = [snd for snd, _gone in rows]
        gone_ids = {snd.id for snd, gone in rows if gone}
        if not sends:
            out = {"by_media": {}, "currency": currency}
            read_cache.store(tables, key, copy.deepcopy(out), st, account_id=account_id, fan_id=fan_id)
            return out

        msg_ids = {s.message_id for s in sends if s.message_id is not None}
        tx_by_msg: dict[int, list[tuple[Any, int | None, Any]]] = {}
        if msg_ids:
            tx_tables = ("transactions.core",)
            any_key = ("tx_msg_any", account_id)
            a_hit, has_tx = read_cache.get(tx_tables, any_key)
            if not a_hit:
                ast = read_cache.stamp(tx_tables)
                has_tx = (await s.execute(
                    select(Transaction.id).where(
                        Transaction.account_id == account_id,
                        Transaction.message_id.is_not(None),
                    ).limit(1)
                )).first() is not None
                read_cache.store(tx_tables, any_key, has_tx, ast)
            if has_tx:
                sorted_mids = tuple(sorted(msg_ids))
                tkey = ("tx_for_msgs", account_id, fan_id, sorted_mids)
                t_hit, tx_rows = read_cache.get(tx_tables, tkey)
                if not t_hit:
                    tst = read_cache.stamp(tx_tables)
                    res = (await s.execute(
                        select(Transaction.id, Transaction.message_id, Transaction.amount_cents, Transaction.occurred_at)
                        .where(
                            Transaction.account_id == account_id,
                            Transaction.fan_id == fan_id,
                            Transaction.message_id.in_(sorted_mids),
                        ),
                    )).all()
                    tx_rows = tuple((tid, mid, amt, occ) for tid, mid, amt, occ in res if mid is not None)
                    read_cache.store(tx_tables, tkey, tx_rows, tst)
                for tid, mid, amt, occ in tx_rows:
                    tx_by_msg.setdefault(mid, []).append((tid, amt, occ))

        by_media: dict[str, dict[str, Any]] = {}
        seen_messages: dict[int, set[int]] = defaultdict(set)
        seen_transactions: dict[int, set[int]] = defaultdict(set)
        live_media: set[int] = set()
        for snd in sends:
            entry = by_media.setdefault(str(snd.media_id), {
                "send_count": 0,
                "last_sent_at": None,
                "last_price_cents": 0,
                "was_purchased": False,
                "last_purchase_at": None,
                "total_paid_cents": 0,
                "last_message_id": None,
            })
            if snd.id not in gone_ids:
                if snd.media_id not in live_media:
                    live_media.add(snd.media_id)
                    entry["last_message_id"] = (None if snd.message_id is None or is_synthetic_msg_id(snd.message_id)
                                                else str(snd.message_id))
                    entry["last_sent_at"] = snd.sent_at.isoformat() if snd.sent_at else None
                    entry["last_price_cents"] = snd.price_cents or 0
                messages = seen_messages[snd.media_id]
                if snd.message_id is None:
                    entry["send_count"] += 1
                elif snd.message_id not in messages:
                    entry["send_count"] += 1
                    messages.add(snd.message_id)
            if snd.was_purchased:
                entry["was_purchased"] = True
            if snd.message_id is None:
                continue
            transactions = seen_transactions[snd.media_id]
            for tid, amt, occ in tx_by_msg.get(snd.message_id, []):
                if tid in transactions:
                    continue
                transactions.add(tid)
                entry["was_purchased"] = True
                entry["total_paid_cents"] += amt or 0
                iso = occ.isoformat() if occ else None
                if iso and (entry["last_purchase_at"] is None or iso > entry["last_purchase_at"]):
                    entry["last_purchase_at"] = iso
        by_media = {k: e for k, e in by_media.items() if e["send_count"] or e["was_purchased"]}
        out = {"by_media": by_media, "currency": currency}
        read_cache.store(tables, key, copy.deepcopy(out), st, account_id=account_id, fan_id=fan_id)
        return out



SYNC_FRESH = timedelta(days=7)
SYNC_FAIL_COOLDOWN = timedelta(hours=1)
SYNC_RECENT_WINDOW_PAGES = 10
SYNC_PAGE_LIMIT = 50
SYNC_WALK_KIND = "fan_media_sync"
BOUGHT_WALK_KIND = "fan_bought_check"
BOUGHT_FAIL_S = 3600.0
BOUGHT_REMEMBERED = 20_000
_BOUGHT_FAILED: dict[tuple[str, int], float] = {}
_BOUGHT_BUSY: set[str] = set()
_SYNC_LOCKS: weakref.WeakValueDictionary[tuple[str, int], asyncio.Lock] = weakref.WeakValueDictionary()


def _sync_lock(account_id: str, fan_id: int) -> asyncio.Lock:
    key = (account_id, fan_id)
    lock = _SYNC_LOCKS.get(key)
    if lock is None:
        lock = _SYNC_LOCKS.setdefault(key, asyncio.Lock())
    return lock


class _FanHistorySyncBody(BaseModel):
    account_id: str
    fan_id: int
    bought_only: bool = Field(False, description="Idle check: at most one OF page of the Fan's purchases, never waits")


def _sync_due(synced_at: datetime | None, last_attempt_at: datetime | None, now: datetime) -> bool:
    failed = last_attempt_at is not None and (synced_at is None or last_attempt_at > synced_at)
    if failed and now - last_attempt_at < SYNC_FAIL_COOLDOWN:
        return False
    return synced_at is None or now - synced_at >= SYNC_FRESH


def _sync_item(m: Any, creator_id: str) -> _VaultBackfillItem | None:
    if not isinstance(m, dict):
        return None
    sender = m.get("fromUser")
    if isinstance(sender, dict) and sender.get("id") is not None and str(sender["id"]) != creator_id:
        return None
    msg_id = vault_id(m)
    media_ids = [i for x in (m.get("media") or []) if (i := media_vault_id(x))]
    if msg_id is None or not media_ids:
        return None
    price = max(cents_or_zero(m.get("price")), 0)
    return _VaultBackfillItem(
        message_id=msg_id, media_ids=media_ids, price_cents=price,
        was_purchased=bool(m.get("isOpened")) if price > 0 else None,
        sent_at=m.get("createdAt") if isinstance(m.get("createdAt"), str) else None,
    )


async def _walk_fan_media(account_id: str, fan_id: int, client: Any,
                          creator_id: str) -> tuple[list[_VaultBackfillItem], int, bool]:
    def page(cursor: Any) -> Any:
        return client.chat_media(fan_id, limit=SYNC_PAGE_LIMIT, from_user=creator_id, skip_users="all", last_id=cursor)

    async def run() -> tuple[list[_VaultBackfillItem], int, bool]:
        items: list[_VaultBackfillItem] = []
        cursor: Any = None
        cursors: set[str] = set()
        pages = 0
        more = False
        while pages < SYNC_RECENT_WINDOW_PAGES:
            resp = await asyncio.to_thread(page, cursor)
            pages += 1
            rows = resp.get("list") if isinstance(resp, dict) else None
            if not isinstance(rows, list):
                raise ValueError(f"chat media page {pages}: no list")
            items.extend(it for it in (_sync_item(m, creator_id) for m in rows) if it is not None)
            more = bool(resp.get("hasMore"))
            cursor = resp.get("nextLastId")
            if not more:
                break
            if not isinstance(cursor, (str, int)) or isinstance(cursor, bool) or cursor == "" or str(cursor) in cursors:
                raise ValueError(f"chat media page {pages}: invalid cursor")
            cursors.add(str(cursor))
        return items, pages, not more

    return await of_pacing.walk(account_id, SYNC_WALK_KIND, run)


async def _check_bought(account_id: str, fan_id: int, read_at: Sequence[datetime | None]) -> Literal["checked", "skipped", "busy", "failed"]:
    key = (account_id, fan_id)
    now = datetime.utcnow()
    if (platforms.for_account(account_id) is not platforms.ONLYFANS
            or any(at is not None and now - at < SYNC_FRESH for at in read_at)):
        return "skipped"
    if account_id in _BOUGHT_BUSY or _sync_lock(account_id, fan_id).locked() or of_pacing.cooling(account_id):
        return "busy"
    if time.monotonic() < _BOUGHT_FAILED.get(key, 0.0):
        return "failed"
    _BOUGHT_BUSY.add(account_id)
    if len(_BOUGHT_FAILED) >= BOUGHT_REMEMBERED:
        _BOUGHT_FAILED.clear()
    _BOUGHT_FAILED[key] = time.monotonic() + BOUGHT_FAIL_S
    try:
        client = _load_client(account_id)
        creator_id = _session_user_id(account_id, client)
        if creator_id is None:
            return "failed"

        async def run() -> Any:
            return await asyncio.to_thread(client.chat_media, fan_id, limit=SYNC_PAGE_LIMIT,
                                           from_user=str(creator_id), skip_users="all", purchased=1)

        resp = await of_pacing.walk(account_id, BOUGHT_WALK_KIND, run)
        rows = resp.get("list") if isinstance(resp, dict) else None
        if not isinstance(rows, list):
            raise ValueError("purchased chat media: no list")
        parsed = [it for it in (_sync_item(m, str(creator_id)) for m in rows) if it is not None]
        if rows and not parsed:
            raise ValueError("purchased chat media: no row parsed")
        items = [it.model_copy(update={"was_purchased": True}) for it in parsed if it.price_cents > 0]
        if items:
            await _upsert_sends(account_id, fan_id, items)
        await _stamp_sync(account_id, fan_id, bought_checked_at=datetime.utcnow())
        _BOUGHT_FAILED.pop(key, None)
        return "checked"
    except Exception as e:  # noqa: BLE001
        log.info("fan_bought_check_failed account=%s fan=%s err=%s", account_id, fan_id, type(e).__name__)
        return "failed"
    finally:
        _BOUGHT_BUSY.discard(account_id)


async def ingest_chat_media_page(
    account_id: str,
    fan_id: int,
    creator_id: str,
    payload: Any,
    *,
    first_page: bool,
) -> None:
    rows = payload.get("list") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return
    items = [it for it in (_sync_item(m, creator_id) for m in rows) if it is not None]
    if items:
        await _upsert_sends(account_id, fan_id, items)
    lock = _sync_lock(account_id, fan_id)
    if first_page and not payload.get("hasMore") and not lock.locked():
        async with lock:
            await _write_sync(account_id, fan_id, datetime.utcnow(), pages=1, complete=True)


async def ingest_route_page(account_id: str, fan_id: int, payload: Any, client: Callable[[], Any], *,
                            from_user: int | str | None, purchased: int | None, opened: int | None,
                            offset: int, last_id: str | None) -> None:
    if purchased is not None or opened is not None or offset != 0 or from_user is None:
        return
    creator_id = _session_user_id(account_id, client())
    if creator_id is not None and str(from_user) == str(creator_id):
        await ingest_chat_media_page(account_id, fan_id, str(creator_id), payload, first_page=last_id is None)


async def _write_sync(account_id: str, fan_id: int, now: datetime, *, pages: int | None = None,
                      complete: bool | None = None) -> None:
    vals: dict[str, Any] = {"last_attempt_at": now}
    if pages is not None:
        vals.update(synced_at=now, pages=pages, complete=bool(complete))
    await _stamp_sync(account_id, fan_id, **vals)


async def _stamp_sync(account_id: str, fan_id: int, **vals: Any) -> None:
    from db.engine import get_session
    from db.models import FanMediaSync
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    async with get_session() as s:
        await s.execute(
            sqlite_insert(FanMediaSync)
            .values(account_id=account_id, fan_id=fan_id, **vals)
            .on_conflict_do_update(index_elements=["account_id", "fan_id"], set_=vals)
        )
        await s.commit()


@router.post("/admin/vault/fan-history/sync")
async def admin_vault_fan_history_sync(request: Request, body: _FanHistorySyncBody = Body(...)) -> dict[str, Any]:
    """GET /admin/vault/fan-history's body (`history`), after first filling `vault_sends` from OF's chat
    gallery when this Fan was not synced in 7 days (`synced: true`). Synced recently, or a failed walk
    within the hour: no OF call (`cached: true`). A failed walk returns the local history (`synced: false`).
    `bought_only`: reads one page of the Fan's purchases instead, and skips (`cached: true`) when it would wait
    (a failed read: `cached: false`);
    `busy: true` = skipped only because something else is running, ask again soon."""
    assert_account_owned(body.account_id)
    from db.engine import get_session
    from db.models import FanMediaSync
    from sqlalchemy import select

    if body.bought_only:
        audit_log.skip(request)
        async with get_session() as s:
            row = (await s.execute(select(FanMediaSync.synced_at, FanMediaSync.bought_checked_at).where(
                FanMediaSync.account_id == body.account_id, FanMediaSync.fan_id == body.fan_id))).first()
        result = await _check_bought(body.account_id, body.fan_id, row or ())
        return {"history": await _fan_history(body.account_id, body.fan_id),
                "synced": result == "checked", "cached": result in ("skipped", "busy"), "busy": result == "busy"}

    async with _sync_lock(body.account_id, body.fan_id):
        async with get_session() as s:
            row = (await s.execute(select(FanMediaSync.synced_at, FanMediaSync.last_attempt_at).where(
                FanMediaSync.account_id == body.account_id, FanMediaSync.fan_id == body.fan_id,
            ))).first()
        now = datetime.utcnow()
        if row is not None and not _sync_due(row[0], row[1], now):
            return {"history": await _fan_history(body.account_id, body.fan_id), "synced": False, "cached": True}
        walk = None
        try:
            client = _load_client(body.account_id)
            creator_id = _session_user_id(body.account_id, client)
            if creator_id is not None:
                walk = await _walk_fan_media(body.account_id, body.fan_id, client, str(creator_id))
        except Exception as e:  # noqa: BLE001
            log.info("fan_media_sync_failed account=%s fan=%s err=%s", body.account_id, body.fan_id,
                     type(e).__name__)
            await _write_sync(body.account_id, body.fan_id, now)
        if walk is None:
            return {"history": await _fan_history(body.account_id, body.fan_id), "synced": False, "cached": False}
        items, pages, complete = walk
        inserted, updated, _ = await _upsert_sends(body.account_id, body.fan_id, items) if items else (0, 0, 0)
        await _write_sync(body.account_id, body.fan_id, now, pages=pages, complete=complete)
    return {
        "history": await _fan_history(body.account_id, body.fan_id), "synced": True, "cached": False,
        "inserted": inserted, "updated": updated, "pages": pages, "complete": complete,
    }
