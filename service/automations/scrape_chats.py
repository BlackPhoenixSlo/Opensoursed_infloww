from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import OrderedDict
from datetime import datetime
from typing import Any, Callable, Iterable, Literal, NamedTuple

from curl_cffi import requests as _cc
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import automation_executor as ax
import fanvue_backend
import platforms
from automations.scrape_chats_decide import (
    history_plan,
    hold_ascending,
    inbound_since,
    new_unread_marker,
    skip_unchanged_chat,
)
from automation_executor import _media_ids, _parse_iso, _strip_html, _to_cents
from automation_registry import register
from env_knob import env_float
from db import engine as db_engine, of_writer
from db.engine import get_session
from db.models import (CHAT_REV_BUMP, Chat, Fan, Message, ScrapeHistory, SkipList, Transaction, is_paid_ratchet,
                       raw_json_merge)
import of_call_counter
import of_pacing
import permission_cache
from of_shapes import slim_frame
from of_client import OFAPIError, OFClient, proxy_refused

log = logging.getLogger("of-relay.automation")

# OF ignores `limit` and returns fewer than asked: bound loops by message count and stop on hasMore=False.
_SCRAPE_PAGE_SIZE = 50
_SCRAPE_MAX_PAGES = 40
_SCRAPE_RECENT_CAP = 100
_SCRAPE_OLDEST_CAP = 100
_SCRAPE_CHAT_LIMIT = 100
_PAGE_SLEEP_S = 0.3


def _sweep_fail_fast() -> int:
    try:
        n = int(os.environ.get("SCRAPE_SWEEP_FAIL_FAST", "5"))
    except ValueError:
        return 5
    return n if n > 0 else 5


def _sweep_budget_s() -> float:
    try:
        return float(os.environ.get("SCRAPE_SWEEP_BUDGET_S", "900"))
    except ValueError:
        return 900.0


_KEEP_GAP = object()
_UNSET = object()
_ACTIVE_SWEEP_DIRTY: dict[int, set[tuple[str, int]]] = {}


def _mark_sweep_dirty(account_id: str, fan_id: int) -> None:
    if _ACTIVE_SWEEP_DIRTY:
        key = (str(account_id), int(fan_id))
        for dirty in _ACTIVE_SWEEP_DIRTY.values():
            dirty.add(key)


def _gap_cols(gap: tuple[int, int] | None) -> dict[str, int | None]:
    return {"gap_after_id": gap[0] if gap else None, "gap_before_id": gap[1] if gap else None}


_clock = time.monotonic

_attempted_at: dict[tuple[str, int], datetime] = {}


def _eager_history() -> bool:
    return os.environ.get("SCRAPE_EAGER_HISTORY", "").strip().lower() in ("1", "true", "yes", "on")


def _silent_mass_page(rows: list[dict], own_user_id: str) -> bool:
    return bool(rows) and all(
        str((m.get("fromUser") or {}).get("id")) == str(own_user_id) and bool(m.get("isFromQueue"))
        for m in rows)


async def local_unread_count(account_id: str, fan_id: int) -> int | None:
    async with get_session() as s:
        return (await s.execute(select(Chat.unread_count).where(
            Chat.account_id == str(account_id), Chat.fan_id == int(fan_id))
        )).scalar_one_or_none()


def _systemic_failure(e: BaseException) -> bool:
    status = of_pacing.upstream(e)[0]
    if isinstance(status, int):
        return status == 429 or 500 <= status < 600
    return proxy_refused(e) or isinstance(e, (_cc.exceptions.ConnectionError,
                                              _cc.exceptions.Timeout))




_UPSERT_MSG_CHUNK = 45
_STALE_IDS = "stale_media_ids"


def _message_row(account_id: str, fan_id: int, own_user_id: str, m: dict, *, queue_flag: bool) -> dict[str, Any] | None:
    message_id = m.get("id")
    if message_id is None:
        return None
    from_user = m.get("fromUser") or {}
    from_id = from_user.get("id")
    direction = "out" if str(from_id) == str(own_user_id) else "in"
    created_at = _parse_iso(m.get("createdAt")) or datetime.utcnow()
    price_cents = _to_cents(m.get("price"))
    media = m.get("media")
    media_ids = json.dumps(_media_ids(media))
    own_ids = json.dumps(_media_ids([{"id": x.get("id")} for x in media if isinstance(x, dict)]
                                    if isinstance(media, list) else None))
    paid = m.get("isOpened") if price_cents > 0 else None
    sender_name = (from_user.get("name") or from_user.get("username") or "")[:255]
    body = m.get("text") or ""
    raw = slim_frame(m, inbound=direction == "in", queue_flag=queue_flag)
    return {
        "account_id": str(account_id),
        "fan_id": int(fan_id),
        "message_id": int(message_id),
        "direction": direction,
        "sender_name": sender_name,
        "body": body,
        "media_ids": media_ids,
        _STALE_IDS: own_ids if own_ids != media_ids else None,
        "media_count": int(m.get("mediaCount") or 0),
        "price_cents": price_cents,
        "is_paid": paid,
        "is_tip": bool(m.get("isTip")),
        "purchased_at": _parse_iso(m.get("openedAt")) if paid else None,
        "is_unsent": bool(m.get("isUnsent")),
        "raw_json": raw,
        "created_at": created_at,
    }


def _merged_values(new: Callable[[str], Any], stale_ids: Iterable[str | None] = ()) -> dict[str, Any]:
    return {
        "body": new("body"),
        # True never reverts: writing is_paid straight through erased real sales once a purchase aged off the feed.
        "is_paid": is_paid_ratchet(new("is_paid")),
        "is_tip": new("is_tip"),
        "is_unsent": Message.is_unsent | new("is_unsent"),
        "media_count": new("media_count"),
        "price_cents": case((func.coalesce(Message.price_cents, 0) == 0, new("price_cents")),
                            else_=Message.price_cents),
        "media_ids": case((Message.media_ids.in_(["[]", *filter(None, stale_ids)]), new("media_ids")),
                          else_=Message.media_ids),
        "raw_json": raw_json_merge(new("raw_json")),
    }


_MERGED_MATCHES: dict[str, Callable[[Any, Any], bool]] = {
    "body": lambda db, new: db == new,
    "is_paid": lambda db, new: bool(db) or not new,
    "is_tip": lambda db, new: bool(db) == bool(new),
    "is_unsent": lambda db, new: bool(db) or not new,
    "media_count": lambda db, new: db == new,
    "price_cents": lambda db, new: (db or 0) != 0 or db == new,
    "media_ids": lambda db, new: db != "[]" or db == new,
    "raw_json": lambda db, new: new is None or db == new,
}


async def _upsert_message_rows(s, rows: list[dict[str, Any]]) -> None:
    for i in range(0, len(rows), _UPSERT_MSG_CHUNK):
        chunk = rows[i : i + _UPSERT_MSG_CHUNK]
        ins = sqlite_insert(Message).values([{c: v for c, v in r.items() if c != _STALE_IDS} for r in chunk])
        ex = ins.excluded
        stmt = ins.on_conflict_do_update(
            index_elements=["account_id", "fan_id", "message_id"],
            set_=_merged_values(lambda c: getattr(ex, c), [r[_STALE_IDS] for r in chunk]),
        )
        await s.execute(stmt)


async def _update_peek_message(s, row: dict[str, Any]) -> bool:
    res = await s.execute(update(Message).where(
        Message.account_id == row["account_id"], Message.fan_id == row["fan_id"],
        Message.message_id == row["message_id"],
    ).values(**_merged_values(row.__getitem__, [row[_STALE_IDS]])))
    return bool(res.rowcount)


_PAGE_SEEN_TTL_S = min(120.0, float(os.environ.get("CHATTERLY_MIRROR_SKIP_TTL_S", "90")))
_PAGE_SEEN_MAX = 4096
_PAGE_GUARD = permission_cache.TableCache(frozenset())
_SEEN_PAGE_ROWS: OrderedDict[tuple[Any, str, int, int, bool], tuple[float, int, dict[str, Any], tuple]] = OrderedDict()
_PAGE_DELETE_GEN = 0
_PAGE_DELETE_HOOKED = False


def _on_page_delete() -> None:
    global _PAGE_DELETE_GEN
    _PAGE_DELETE_GEN += 1
    _SEEN_PAGE_ROWS.clear()


async def _upsert_message(
    s, account_id: str, fan_id: int, own_user_id: str, m: dict, *, peek_head: bool = False,
) -> None:
    row = _message_row(
        account_id, fan_id, own_user_id, m,
        queue_flag=platforms.for_account(account_id).unsends_mass_by_record,
    )
    if row is None:
        return
    if peek_head and row["direction"] == "in":
        await _update_peek_message(s, row)
        return
    await _upsert_message_rows(s, [row])


async def _upsert_page(conn, items: list) -> list:
    upserts: list[dict[str, Any]] = []
    peeks: list[tuple[int, dict[str, Any]]] = []
    out: list[set[int]] = [set() for _ in items]
    for idx, batch in enumerate(items):
        for row, is_peek in batch:
            if is_peek:
                peeks.append((idx, row))
            else:
                upserts.append(row)
                out[idx].add(row["message_id"])
    if upserts:
        await _upsert_message_rows(conn, upserts)
    for idx, row in peeks:
        if await _update_peek_message(conn, row):
            out[idx].add(row["message_id"])
    return out


def _page_row_matches_db(row: dict[str, Any], ex: Any) -> bool:
    return ex.media_ids != row[_STALE_IDS] and all(
        match(getattr(ex, c), row[c]) for c, match in _MERGED_MATCHES.items())


async def _filter_unchanged_page_rows(
    aid: str, fid: int, pending: list[tuple[dict[str, Any], bool]],
) -> tuple[list[tuple[dict[str, Any], bool]], list[tuple[dict[str, Any], bool]]]:
    mids = [row["message_id"] for row, _ in pending]
    try:
        async with get_session() as s:
            existing = (await s.execute(
                select(Message.message_id, *(getattr(Message, c) for c in _MERGED_MATCHES))
                .where(Message.account_id == aid, Message.fan_id == fid, Message.message_id.in_(mids))
            )).all()
    except Exception:  # noqa: BLE001
        return pending, []
    by_id = {r.message_id: r for r in existing}
    to_write: list[tuple[dict[str, Any], bool]] = []
    already_saved: list[tuple[dict[str, Any], bool]] = []
    for item in pending:
        row, is_peek = item
        ex = by_id.get(row["message_id"])
        if ex is None:
            if not is_peek:
                to_write.append(item)
        elif _page_row_matches_db(row, ex):
            already_saved.append(item)
        else:
            to_write.append(item)
    return to_write, already_saved


async def save_thread_page(
    account_id: str, fan_id: int, own_user_id: str, rows: list[dict], *, peek_head: bool = False,
) -> None:
    aid, fid, own_str = str(account_id), int(fan_id), str(own_user_id)
    qflag = platforms.for_account(aid).unsends_mass_by_record
    global _PAGE_DELETE_HOOKED
    import read_cache
    if not _PAGE_DELETE_HOOKED:
        read_cache.register_delete_listener("messages", _on_page_delete)
        _PAGE_DELETE_HOOKED = True
    st = read_cache.stamp(("messages",), mutation_only=True, account_id=aid, fan_id=fid)
    ttl = 0.0 if permission_cache.TTL_S <= 0 else _PAGE_SEEN_TTL_S
    now_mono = time.monotonic()
    gen = _PAGE_GUARD.generation()
    dgen = _PAGE_DELETE_GEN
    db_url = db_engine.engine.url
    pending: list[tuple[dict[str, Any], bool]] = []
    hits: list[tuple] = []
    for m in rows:
        row = _message_row(aid, fid, own_str, m, queue_flag=qflag)
        if row is None:
            continue
        is_peek = bool(peek_head and row["direction"] == "in")
        if ttl > 0:
            ckey = (db_url, aid, fid, row["message_id"], is_peek)
            hit = _SEEN_PAGE_ROWS.get(ckey)
            if hit is not None and now_mono - hit[0] < ttl and hit[1] == gen and hit[2] == row and hit[3] == st:
                _SEEN_PAGE_ROWS.move_to_end(ckey)
                hits.append(ckey)
                continue
        pending.append((row, is_peek))
    if not pending:
        return
    to_write, already_saved = await _filter_unchanged_page_rows(aid, fid, pending)
    saved: set[int] = set()
    if to_write:
        try:
            saved = await of_writer.write(
                _upsert_page, to_write, key=(aid, fid),
            )
        except Exception:  # noqa: BLE001
            log.warning("chat_history_save_failed account=%s chat=%s", account_id, fan_id, exc_info=True)
            return
    st_now = read_cache.stamp(("messages",), mutation_only=True, account_id=aid, fan_id=fid)
    if ttl > 0 and _PAGE_GUARD.generation() == gen and _PAGE_DELETE_GEN == dgen and (to_write or st_now == st):
        ts = time.monotonic()
        unchanged = st_now == st
        for ckey in hits if unchanged else ():
            if (hit := _SEEN_PAGE_ROWS.get(ckey)) is not None:
                _SEEN_PAGE_ROWS[ckey] = (*hit[:3], st_now)
        for row, is_peek in already_saved if unchanged else ():
            ckey = (db_url, aid, fid, row["message_id"], is_peek)
            _SEEN_PAGE_ROWS[ckey] = (ts, gen, row, st_now)
            _SEEN_PAGE_ROWS.move_to_end(ckey)
        for row, is_peek in to_write:
            if row["message_id"] not in saved:
                continue
            ckey = (db_url, aid, fid, row["message_id"], is_peek)
            _SEEN_PAGE_ROWS[ckey] = (ts, gen, row, st_now)
            _SEEN_PAGE_ROWS.move_to_end(ckey)
        while len(_SEEN_PAGE_ROWS) > _PAGE_SEEN_MAX:
            _SEEN_PAGE_ROWS.popitem(last=False)


async def upsert_message(account_id: str, fan_id: int, own_user_id: str, m: dict) -> None:
    async with get_session() as s:
        await _upsert_message(s, account_id, fan_id, own_user_id, m)


async def _upsert_fan_identity(
    s,
    account_id: str,
    fan_id: int,
    own_user_id: str,
    with_user: dict | None,
    collected: list[dict],
    *,
    last_in_at: datetime | None,
    last_out_at: datetime | None,
    is_muted: bool | None = None,
) -> None:
    info: dict = {}
    if with_user and with_user.get("id"):
        info = with_user
    else:
        for m in collected:
            fu = m.get("fromUser") or {}
            if fu.get("id") and str(fu.get("id")) != str(own_user_id):
                info = fu
                break

    insert_extra: dict[str, Any] = {}
    if last_in_at is not None:
        insert_extra["last_message_received_at"] = last_in_at
    if last_out_at is not None:
        insert_extra["last_message_sent_at"] = last_out_at

    update_set: dict[str, Any] = {"updated_at": datetime.utcnow()}
    for col, val in (
        ("of_username", info.get("username")),
        ("of_display_name", info.get("name")),
        ("avatar_url", info.get("avatar")),
    ):
        if val is not None:
            update_set[col] = val
    if last_in_at is not None:
        update_set["last_message_received_at"] = case(
            (Fan.last_message_received_at.is_(None) | (Fan.last_message_received_at < last_in_at), last_in_at),
            else_=Fan.last_message_received_at,
        )
    if last_out_at is not None:
        update_set["last_message_sent_at"] = case(
            (Fan.last_message_sent_at.is_(None) | (Fan.last_message_sent_at < last_out_at), last_out_at),
            else_=Fan.last_message_sent_at,
        )
    if is_muted is not None:
        insert_extra["is_muted"] = bool(is_muted)
        update_set["is_muted"] = bool(is_muted)
    if str(fan_id) != str(account_id) and str(fan_id) != str(own_user_id):
        identities: list[dict] = []
        if (
            isinstance(with_user, dict)
            and (not with_user.get("id") or str(with_user.get("id")) == str(fan_id))
            and str(with_user.get("id") or "") != str(own_user_id)
        ):
            identities.append(with_user)
        for m in collected:
            fu = m.get("fromUser")
            if (
                isinstance(fu, dict)
                and fu.get("id")
                and str(fu.get("id")) != str(own_user_id)
                and str(fu.get("id")) == str(fan_id)
            ):
                identities.append(fu)
        if any(ident.get("isPerformer") is True for ident in identities):
            insert_extra["is_performer"] = True
            update_set["is_performer"] = True
    from automations._common import source_self_heal_set
    update_set.update(source_self_heal_set(
        info.get("subscribedOn"), info.get("subscribedBy")))

    stmt = (
        sqlite_insert(Fan)
        .values(
            account_id=str(account_id),
            fan_id=int(fan_id),
            of_username=info.get("username"),
            of_display_name=info.get("name"),
            avatar_url=info.get("avatar"),
            source=(
                "fan" if info.get("subscribedOn") else
                "creator_we_follow" if info.get("subscribedBy") else
                "onlyfans"
            ),
            **insert_extra,
        )
        .on_conflict_do_update(
            index_elements=["account_id", "fan_id"],
            set_=update_set,
        )
    )
    await s.execute(stmt)

    if is_muted is not None:
        await _reconcile_muted_skip(s, account_id, fan_id, bool(is_muted))


def _mute_writes(
    want_muted: bool,
    cur_muted: bool | None,
    cur_source: str | None,
    skip_reason: str | None,
) -> tuple[bool, Literal["upsert", "delete"] | None]:
    from automations._common import MUTED_CREATOR_REASON, OF_RESTRICTED_REASON
    need_fan = cur_muted is not None and bool(cur_muted) != want_muted
    if want_muted:
        skip_action: Literal["upsert", "delete"] | None = (
            "upsert"
            if (cur_source or "") == "creator_we_follow"
            and skip_reason not in (MUTED_CREATOR_REASON, OF_RESTRICTED_REASON)
            else None
        )
    else:
        skip_action = "delete" if skip_reason == MUTED_CREATOR_REASON else None
    return need_fan, skip_action


async def _read_mute_state(s, account_id: str, fan_id: int) -> tuple[bool | None, str | None, str | None]:
    aid, fid = str(account_id), int(fan_id)
    cur_muted, cur_source, skip_reason = (await s.execute(select(
        select(Fan.is_muted).where(Fan.account_id == aid, Fan.fan_id == fid).scalar_subquery(),
        select(Fan.source).where(Fan.account_id == aid, Fan.fan_id == fid).scalar_subquery(),
        select(SkipList.reason).where(SkipList.account_id == aid, SkipList.fan_id == fid).scalar_subquery(),
    ))).one()
    return cur_muted, cur_source, skip_reason


async def _apply_mute_skip(s, account_id: str, fan_id: int, action: Literal["upsert", "delete"] | None) -> None:
    if action is None:
        return
    from automations._common import MUTED_CREATOR_REASON, OF_RESTRICTED_REASON
    aid, fid = str(account_id), int(fan_id)
    if action == "upsert":
        now = datetime.utcnow()
        await s.execute(
            sqlite_insert(SkipList)
            .values(account_id=aid, fan_id=fid, reason=MUTED_CREATOR_REASON, added_at=now)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"reason": MUTED_CREATOR_REASON, "added_at": now},
                where=(SkipList.reason.is_(None) | (SkipList.reason != OF_RESTRICTED_REASON)),
            )
        )
    else:
        await s.execute(
            delete(SkipList).where(
                SkipList.account_id == aid,
                SkipList.fan_id == fid,
                SkipList.reason == MUTED_CREATOR_REASON,
            )
        )


async def _reconcile_muted_skip(s, account_id: str, fan_id: int, is_muted: bool) -> None:
    _, cur_source, skip_reason = await _read_mute_state(s, account_id, fan_id)
    _, action = _mute_writes(is_muted, None, cur_source, skip_reason)
    await _apply_mute_skip(s, account_id, fan_id, action)


def _history_matches(snapshot: tuple[int | None, tuple[int, int] | None]):
    cursor, gap = snapshot
    return (
        ScrapeHistory.last_message_id.is_(cursor)
        & ScrapeHistory.gap_after_id.is_(gap[0] if gap else None)
        & ScrapeHistory.gap_before_id.is_(gap[1] if gap else None)
    )


async def _upsert_chat_and_history(
    s,
    account_id: str,
    fan_id: int,
    *,
    snapshot: tuple[int | None, tuple[int, int] | None],
    newest_id: int | None,
    newest_text: str | None,
    newest_at: datetime | None,
    deferred: bool = False,
    new_unread: bool = False,
    gap: tuple[int, int] | None = None,
    head: bool = False,
) -> bool | None:
    if newest_id and newest_id != snapshot[0]:
        insert = sqlite_insert(Chat).values(
            account_id=str(account_id),
            fan_id=int(fan_id),
            last_message_id=newest_id,
            last_message_at=newest_at,
            last_message_preview=newest_text,
            **({"unread_count": 1} if new_unread else {}),
        )
        if head and newest_at is None:
            chat_stmt = insert.on_conflict_do_nothing(index_elements=["account_id", "fan_id"])
        else:
            chat_stmt = insert.on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={
                    "last_message_id": newest_id,
                    "last_message_at": newest_at,
                    "last_message_preview": newest_text,
                    "rev": CHAT_REV_BUMP,
                },
                where=((Chat.last_message_at.is_(None)) | (Chat.last_message_at <= newest_at)) if head else (
                    (Chat.last_message_id.is_(None))
                    | (Chat.last_message_id < newest_id)
                ),
            )
        await s.execute(chat_stmt)
        import messages as _messages_mod
        _messages_mod.forget_reconciled_chat(str(account_id), int(fan_id))

    now = datetime.utcnow()
    _mark_sweep_dirty(account_id, fan_id)
    if deferred:
        hist_stmt = (
            sqlite_insert(ScrapeHistory)
            .values(account_id=str(account_id), fan_id=int(fan_id),
                    last_scrape_at=now, history_deferred_at=now)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"],
                set_={"last_scrape_at": now, "history_deferred_at": now},
                where=_history_matches(snapshot),
            )
        )
        return (await s.execute(hist_stmt.returning(ScrapeHistory.gap_before_id.is_not(None)))).scalar_one_or_none()

    hist_stmt = (
        sqlite_insert(ScrapeHistory)
        .values(
            account_id=str(account_id),
            fan_id=int(fan_id),
            last_message_id=newest_id,
            last_message_text=newest_text,
            last_scrape_at=now,
            history_deferred_at=None,
            **_gap_cols(gap),
        )
        .on_conflict_do_update(
            index_elements=["account_id", "fan_id"],
            set_={
                "last_message_id": newest_id,
                **({"last_message_text": newest_text} if newest_text is not None else {}),
                "last_scrape_at": now,
                "history_deferred_at": None,
                **_gap_cols(gap),
            },
            where=_history_matches(snapshot),
        )
    )
    return (await s.execute(hist_stmt.returning(ScrapeHistory.gap_before_id.is_not(None)))).scalar_one_or_none()


class _RecentEnd(NamedTuple):
    rows: list[dict]
    deferred: bool
    reached: bool
    rate_limited: bool


async def _fetch_recent_end(
    client: OFClient, chat_id: int, *,
    last_seen_id: int | None, page_size: int, cap: int, max_pages: int,
    defer_if: Callable[[list[dict]], bool] | None = None,
    before_id: int | None = None, stop_on_429: bool = False,
    deadline: float | None = None,
) -> _RecentEnd:
    collected: list[dict] = []
    cursor: int | None = before_id
    pages = 0
    deferred = reached = False
    while pages < max_pages and len(collected) < cap:
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            break
        try:
            resp = await asyncio.to_thread(
                client.get_messages, chat_id,
                limit=page_size, order="desc", before_id=cursor, peek=True,
            )
        except Exception as e:
            if not stop_on_429 or (not collected and before_id is None) or of_pacing.upstream(e)[0] != 429:
                raise
            return _RecentEnd(collected, deferred, False, True)
        rows = resp.get("list") or []
        if not rows:
            reached = True
            break
        has_more = bool(resp.get("hasMore"))
        if pages == 0:
            deferred = has_more and defer_if is not None and defer_if(rows)
        pages += 1
        stop = full = False
        for i, m in enumerate(rows):
            mid = m.get("id")
            if mid is None:
                continue
            if last_seen_id is not None and int(mid) <= int(last_seen_id):
                stop = True
                break
            collected.append(m)
            if len(collected) >= cap:
                full = i < len(rows) - 1
                break
        if stop or (not has_more and not full):
            reached = True
            break
        if deferred or not has_more:
            break
        cursor = rows[-1].get("id")
        if cursor is None:
            break
        await asyncio.sleep(_PAGE_SLEEP_S)
    return _RecentEnd(collected, deferred, reached, False)


async def _fetch_oldest_end(
    client: OFClient, chat_id: int, *,
    page_size: int, cap: int, max_pages: int,
) -> list[dict]:
    collected: list[dict] = []
    offset = 0
    pages = 0
    while pages < max_pages and len(collected) < cap:
        resp = await asyncio.to_thread(
            client.get_messages, chat_id,
            limit=page_size, order="asc", offset=offset,
        )
        rows = resp.get("list") or []
        if not rows:
            break
        pages += 1
        for m in rows:
            if m.get("id") is None:
                continue
            collected.append(m)
            if len(collected) >= cap:
                break
        if not resp.get("hasMore"):
            break
        offset += len(rows)
        await asyncio.sleep(_PAGE_SLEEP_S)
    return collected


async def _stamp_scrape_history(account_id: str, fan_id: int, *, gone: bool = False,
                                clear_deferred: bool = False, gap: Any = _KEEP_GAP,
                                snapshot: tuple[int | None, tuple[int, int] | None] | None = None,
                                session=None) -> bool | None:
    now = datetime.utcnow()
    set_ = ({"last_scrape_at": now, "history_deferred_at": None} if gone or clear_deferred
            else {"last_scrape_at": now})
    gap_cols = {} if gap is _KEEP_GAP else _gap_cols(gap)
    set_.update(gap_cols)
    stmt = (
        sqlite_insert(ScrapeHistory)
        .values(account_id=str(account_id), fan_id=int(fan_id), last_scrape_at=now, **gap_cols)
        .on_conflict_do_update(
            index_elements=["account_id", "fan_id"],
            set_=set_,
            where=_history_matches(snapshot) if snapshot is not None else None,
        )
        .returning(ScrapeHistory.gap_before_id.is_not(None))
    )
    _mark_sweep_dirty(account_id, fan_id)
    if session is not None:
        return (await session.execute(stmt)).scalar_one_or_none()
    async with get_session() as s:
        return (await s.execute(stmt)).scalar_one_or_none()


class ScrapeChunk(NamedTuple):
    inserted: int
    seen: int
    rate_limited: bool
    gap_left: bool
    history_saved: bool


def _scrape_chunk_result(inserted: int, seen: int, rate_limited: bool,
                         saved_gap_left: bool | None) -> ScrapeChunk:
    return ScrapeChunk(inserted, seen, rate_limited, saved_gap_left is not False, saved_gap_left is not None)


async def _scrape_one_chat(
    account_id: str,
    own_user_id: str,
    client: OFClient,
    chat_id: int,
    with_user: dict | None,
    *,
    page_size: int,
    max_pages: int,
    recent_cap: int = _SCRAPE_RECENT_CAP,
    oldest_cap: int = _SCRAPE_OLDEST_CAP,
    is_muted: bool | None = None,
    may_defer: bool = False,
    of_unread: bool | None = None,
    mode: Literal["sweep", "peek", "pull"] = "sweep",
    after_click_at: datetime | None = None,
    deadline: float | None = None,
    last_message: dict | None = None,
    prefetched_hist: Any = _UNSET,
    fill_gap: bool = True,
) -> ScrapeChunk:
    fan_id = int(chat_id)
    lacks = platforms.for_account(account_id).lacks
    no_thread = platforms.Lack.THREAD_PEEK in lacks
    unread_gate = mode == "sweep" and platforms.Lack.HISTORY_UNREAD_GATE not in lacks and not no_thread
    may_defer = may_defer and not no_thread
    head = [last_message] if no_thread and (last_message or {}).get("id") is not None else []

    if prefetched_hist is not _UNSET:
        if prefetched_hist is None:
            last_seen_id, was_deferred, gap = None, False, None
        else:
            last_seen_id, _last_scrape_at, deferred_at, gap_after, gap_before = prefetched_hist
            was_deferred = deferred_at is not None
            gap = ((gap_after, gap_before)
                   if gap_before is not None and gap_after is not None else None)
        if last_seen_id is None and unread_gate and after_click_at is None and not was_deferred:
            async with get_session() as s:
                hist = await s.get(ScrapeHistory, (str(account_id), fan_id))
                last_seen_id = hist.last_message_id if hist else None
                was_deferred = hist is not None and hist.history_deferred_at is not None
                gap = ((hist.gap_after_id, hist.gap_before_id)
                       if hist is not None and hist.gap_before_id is not None
                       and hist.gap_after_id is not None else None)
    else:
        async with get_session() as s:
            hist = await s.get(ScrapeHistory, (account_id, fan_id))
            last_seen_id = hist.last_message_id if hist else None
            was_deferred = hist is not None and hist.history_deferred_at is not None
            gap = ((hist.gap_after_id, hist.gap_before_id)
                   if hist is not None and hist.gap_before_id is not None
                   and hist.gap_after_id is not None else None)

    snapshot = last_seen_id, gap
    first_scrape = last_seen_id is None
    defer_if: Callable[[list[dict]], bool] | None = None
    n_start = await local_unread_count(account_id, fan_id) if first_scrape and unread_gate else None
    plan = history_plan(first_scrape=first_scrape, unread_gate=unread_gate, was_deferred=was_deferred,
                        local_unread=n_start, of_unread=of_unread, after_click=after_click_at is not None)
    n_now = n_start
    if may_defer and first_scrape:
        async with get_session() as s:
            engaged = (await s.execute(
                select(Message.message_id).where(
                    Message.account_id == str(account_id), Message.fan_id == fan_id,
                    Message.direction == "in").limit(1)
            )).first() is not None
            engaged = engaged or (await s.execute(
                select(Transaction.id).where(
                    Transaction.account_id == str(account_id), Transaction.fan_id == fan_id,
                    Transaction.amount_cents > 0).limit(1)
            )).first() is not None
        if not engaged:
            defer_if = lambda rows: _silent_mass_page(rows, own_user_id)  # noqa: E731
    if plan == "page1":
        defer_if = lambda rows: True  # noqa: E731
    if no_thread:
        walk = _RecentEnd(head, deferred=False, reached=True, rate_limited=False)
        gap = None
    else:
        walk = await _fetch_recent_end(
            client, chat_id,
            last_seen_id=last_seen_id, page_size=page_size,
            cap=recent_cap, max_pages=max_pages, defer_if=defer_if,
            stop_on_429=mode == "pull", deadline=deadline,
        )
    collected, deferred = walk.rows, walk.deferred
    rate_limited = walk.rate_limited

    if first_scrape:
        if mode != "sweep" and not walk.reached and not deferred and collected:
            gap = (0, min(int(m["id"]) for m in collected))
    elif not walk.reached and collected:
        gap = (gap[0] if gap else last_seen_id, min(int(m["id"]) for m in collected))
    elif gap and not rate_limited and fill_gap:
        filled = await _fetch_recent_end(
            client, chat_id, last_seen_id=gap[0], before_id=gap[1], page_size=page_size,
            cap=recent_cap, max_pages=max_pages, stop_on_429=mode == "pull", deadline=deadline,
        )
        rate_limited = filled.rate_limited
        have = {int(m["id"]) for m in collected}
        collected = collected + [m for m in filled.rows if int(m["id"]) not in have]
        if filled.reached:
            gap = None
        elif filled.rows:
            gap = (gap[0], min(int(m["id"]) for m in filled.rows))

    needs_oldest = first_scrape and not walk.reached and not deferred and mode == "sweep"
    if needs_oldest:
        deferred = plan != "both_ends"
        if not deferred:
            newer_inbound = inbound_since(collected, fan_id, after_click_at)
            await asyncio.sleep(_PAGE_SLEEP_S)
            n_now = await local_unread_count(account_id, fan_id) if unread_gate else None
            deferred = hold_ascending(unread_gate=unread_gate, local_unread=n_now, initial_unread=n_start,
                                      of_unread=of_unread, after_click=after_click_at is not None,
                                      newer_inbound=newer_inbound)
            if not deferred and unread_gate and after_click_at is None and of_unread is None:
                async with get_session() as s:
                    cur_hist = await s.get(ScrapeHistory, (str(account_id), fan_id))
                    if cur_hist is not None and cur_hist.history_deferred_at is not None:
                        deferred = True

    if needs_oldest and not deferred:
        oldest = await _fetch_oldest_end(
            client, chat_id,
            page_size=page_size, cap=oldest_cap, max_pages=max_pages,
        )
        if collected:
            after_id = max((int(m["id"]) for m in oldest), default=0)
            before_id = min(int(m["id"]) for m in collected)
            if after_id + 1 < before_id and platforms.for_account(account_id).adjacent_message_ids:
                gap = (after_id, before_id)
        seen_ids = {int(m["id"]) for m in collected if m.get("id") is not None}
        for m in oldest:
            mid = m.get("id")
            if mid is not None and int(mid) not in seen_ids:
                seen_ids.add(int(mid))
                collected.append(m)

    if not collected:
        if is_muted is None:
            saved_gap_left = await _stamp_scrape_history(
                account_id, fan_id, clear_deferred=not may_defer,
                gap=gap, snapshot=snapshot,
            )
        else:
            want_muted = bool(is_muted)
            async with get_session() as s:
                saved_gap_left = await _stamp_scrape_history(
                    account_id, fan_id, clear_deferred=not may_defer,
                    gap=gap, snapshot=snapshot, session=s,
                )
                if saved_gap_left is not None:
                    cur_muted, cur_source, skip_reason = await _read_mute_state(s, account_id, fan_id)
                    need_fan, skip_action = _mute_writes(want_muted, cur_muted, cur_source, skip_reason)
                    if need_fan:
                        await s.execute(
                            update(Fan)
                            .where(Fan.account_id == str(account_id), Fan.fan_id == fan_id)
                            .values(is_muted=want_muted)
                        )
                    await _apply_mute_skip(s, account_id, fan_id, skip_action)
        return _scrape_chunk_result(0, 0, rate_limited, saved_gap_left)

    ids = [int(m["id"]) for m in collected if m.get("id") is not None]
    newest_id = 0 if no_thread else last_seen_id or 0
    newest_at: datetime | None = None
    newest_text: str | None = None
    last_in_at: datetime | None = None
    last_out_at: datetime | None = None
    for m in collected:
        mid = int(m["id"]) if m.get("id") is not None else 0
        at = _parse_iso(m.get("createdAt"))
        from_id = (m.get("fromUser") or {}).get("id")
        is_out = str(from_id) == str(own_user_id)
        if mid > newest_id:
            newest_id = mid
            newest_at = at
            newest_text = _strip_html(m.get("text") or "")[:200]
        if at is not None:
            if is_out:
                last_out_at = at if last_out_at is None else max(last_out_at, at)
            else:
                last_in_at = at if last_in_at is None else max(last_in_at, at)

    async with get_session() as s:
        existing = set()
        if ids:
            res = await s.execute(
                select(Message.message_id).where(
                    Message.account_id == account_id,
                    Message.fan_id == fan_id,
                    Message.message_id.in_(ids),
                )
            )
            existing = {r[0] for r in res}
        inserted = sum(1 for i in ids if i not in existing)

        await _upsert_fan_identity(
            s, account_id, fan_id, own_user_id, with_user, collected if first_scrape else walk.rows,
            last_in_at=last_in_at, last_out_at=last_out_at,
            is_muted=is_muted,
        )
        qflag = platforms.for_account(account_id).unsends_mass_by_record
        batch = [
            row for m in collected
            if not (no_thread and int(m["id"]) in existing)
            and (row := _message_row(account_id, fan_id, own_user_id, m, queue_flag=qflag)) is not None
        ]
        if batch:
            await _upsert_message_rows(s, batch)
        from attribution import adopt_thread_placeholders
        await adopt_thread_placeholders(s, account_id=str(account_id),
                                        fan_id=int(fan_id))
        saved_gap_left = await _upsert_chat_and_history(
            s, account_id, fan_id,
            snapshot=snapshot, newest_id=newest_id, newest_text=newest_text, newest_at=newest_at,
            deferred=deferred, gap=gap, head=no_thread,
            new_unread=new_unread_marker(deferred=deferred, unread_gate=unread_gate,
                                         local_unread=n_now, of_unread=of_unread),
        )

    return _scrape_chunk_result(inserted, len(collected), rate_limited, saved_gap_left)


_UNCHANGED_HEAL_S = 6 * 3600.0


def _unchanged_heal_s() -> float:
    return env_float("SCRAPE_UNCHANGED_HEAL_S", _UNCHANGED_HEAL_S, 0.0)


DEFERRED_HISTORY_CALLER = "auto:scrape_chats:deferred_history"


class _Target(NamedTuple):
    chat_id: int
    with_user: dict | None
    is_muted: bool | None
    of_unread: bool | None
    last_message: dict | None


@register("scrape_chats")
async def _automation_scrape_chats(
    account_id: str, payload: dict, *, run_id: int
) -> dict:
    full = not (payload.get("chat_ids") or payload.get("fan_ids"))
    token = fanvue_backend.PRIORITY.set(fanvue_backend.P3) if full else None
    try:
        return await _scrape_chats(account_id, payload, run_id=run_id)
    finally:
        if token is not None:
            fanvue_backend.PRIORITY.reset(token)


async def _scrape_chats(account_id: str, payload: dict, *, run_id: int) -> dict:
    client = await asyncio.to_thread(ax._make_client, account_id)
    own_user_id = client.user_id

    def _limit(name: str, default: int) -> int:
        v = int(payload.get(name) or 0)
        return v if v > 0 else default
    page_size = _limit("page_size", _SCRAPE_PAGE_SIZE)
    max_pages = _limit("max_pages", _SCRAPE_MAX_PAGES)
    recent_cap = _limit("recent_cap", _SCRAPE_RECENT_CAP)
    oldest_cap = _limit("oldest_cap", _SCRAPE_OLDEST_CAP)

    explicit = payload.get("chat_ids") or payload.get("fan_ids")
    after_click_at = _parse_iso(payload.get("after_click_at")) if explicit else None
    if "after_click_at" in payload and after_click_at is None:
        raise ValueError("after_click_at requires an explicit scrape and an ISO timestamp")
    targets: list[_Target] = []
    if explicit:
        targets = [_Target(int(c), None, None, None, None) for c in explicit]
    else:
        # OF /chats returns ~10 per page regardless of limit: paginate by offset until limit or hasMore is false.
        limit = int(payload.get("limit") or _SCRAPE_CHAT_LIMIT)
        seen_chat_ids: set[int] = set()
        performer_ids: set[int] = set()
        offset = 0
        for _ in range(_SCRAPE_MAX_PAGES):
            if len(targets) >= limit:
                break
            page = await asyncio.to_thread(
                client.list_chats, limit=_SCRAPE_PAGE_SIZE, offset=offset,
                order="recent",
                # Full withUser incl. subscribedOn/subscribedBy so the fan source can be classified and self-healed.
                skip_users=None,
            )
            rows = page.get("list") or []
            if not rows:
                break
            for ch in rows:
                wu = ch.get("withUser") or {}
                cid = wu.get("id") or ch.get("id")
                if cid is None or int(cid) in seen_chat_ids:
                    continue
                seen_chat_ids.add(int(cid))
                if (
                    isinstance(wu, dict)
                    and wu.get("isPerformer") is True
                    and str(cid) != str(account_id)
                    and str(cid) != str(own_user_id)
                ):
                    performer_ids.add(int(cid))
                # isMutedNotifications is on the top-level chat object, not withUser.
                targets.append(_Target(int(cid), wu, bool(ch.get("isMutedNotifications")),
                                       bool(ch.get("hasUnread"))
                                       or int(ch.get("unreadMessagesCount") or 0) > 0,
                                       ch.get("lastMessage")))
            offset += len(rows)
            if page.get("hasMore") is False:
                break
        if performer_ids:
            from automations._skiplist import persist_performer_ids
            await persist_performer_ids(account_id, performer_ids, now=datetime.utcnow())
        targets = targets[:limit]

    chats_scanned = 0
    chats_skipped = 0
    chats_failed = 0
    chats_broken = 0
    broken_err: Exception | None = None
    systemic_run = 0
    fail_fast = _sweep_fail_fast()
    may_defer = not payload and not _eager_history()
    mode = "peek" if payload.get("peek_only") else "sweep"
    messages_inserted = 0
    messages_seen = 0
    deferred_ids: set[int] = set()
    budget_s = 0.0 if explicit else _sweep_budget_s()
    started = _clock()
    chats_left = 0
    hist_map: dict[int, tuple[int | None, datetime | None, datetime | None, int | None, int | None]] = {}
    hist_text_map: dict[int, str | None] = {}
    fan_muted_map: dict[int, bool | None] = {}
    dirty_fans: set[tuple[str, int]] = set()
    dirty_key = id(dirty_fans)
    _ACTIVE_SWEEP_DIRTY[dirty_key] = dirty_fans
    try:
        if targets:
            target_ids = [t.chat_id for t in targets]
            async with get_session() as s:
                for i in range(0, len(target_ids), 500):
                    chunk_ids = target_ids[i:i + 500]
                    stmt = select(
                        ScrapeHistory.fan_id, ScrapeHistory.last_message_id,
                        ScrapeHistory.last_scrape_at, ScrapeHistory.history_deferred_at,
                        ScrapeHistory.gap_after_id, ScrapeHistory.gap_before_id,
                        ScrapeHistory.last_message_text,
                        *(() if explicit else (Fan.is_muted,)),
                    )
                    if not explicit:
                        stmt = stmt.outerjoin(
                            Fan, (Fan.account_id == ScrapeHistory.account_id) & (Fan.fan_id == ScrapeHistory.fan_id),
                        )
                    for row in (await s.execute(stmt.where(
                        ScrapeHistory.account_id == str(account_id),
                        ScrapeHistory.fan_id.in_(chunk_ids),
                    ))).all():
                        hist_map[int(row[0])] = (row[1], row[2], row[3], row[4], row[5])
                        hist_text_map[int(row[0])] = row[6]
                        if not explicit:
                            fan_muted_map[int(row[0])] = row[7]
            if budget_s > 0:
                last = {fid: h[1] for fid, h in hist_map.items() if h[1] is not None}
                for t in targets:
                    tried = _attempted_at.get((account_id, t.chat_id))
                    if tried is not None and (last.get(t.chat_id) is None or tried > last[t.chat_id]):
                        last[t.chat_id] = tried
                targets.sort(key=lambda t: (t.chat_id in last, last.get(t.chat_id) or datetime.min))
            if explicit:
                deferred_ids = {fid for fid, h in hist_map.items() if h[2] is not None}
        no_thread = platforms.Lack.THREAD_PEEK in platforms.for_account(account_id).lacks
        heal_s = _unchanged_heal_s()
        sweep_now = datetime.utcnow()
        for n, target in enumerate(targets):
            chat_id = target.chat_id
            if budget_s > 0 and n and _clock() - started >= budget_s:
                chats_left = len(targets) - n
                log.info("scrape_sweep_budget account=%s stopped after %ds: %d of %d chats left",
                         account_id, int(budget_s), chats_left, len(targets))
                break
            try:
                is_dirty = (str(account_id), chat_id) in dirty_fans
                h = None if is_dirty else hist_map.get(chat_id)
                if h is not None and not no_thread:
                    lm_text = (_strip_html(target.last_message.get("text") or "")[:200]
                               if isinstance(target.last_message, dict) and target.last_message.get("text") is not None
                               else None)
                    if skip_unchanged_chat(
                        mode=mode,
                        explicit=bool(explicit),
                        last_seen_id=h[0],
                        last_message=target.last_message,
                        last_scrape_at=h[1],
                        was_deferred=h[2] is not None,
                        has_gap=h[3] is not None and h[4] is not None,
                        hist_last_text=hist_text_map.get(chat_id),
                        last_message_text=lm_text,
                        fan_is_muted=fan_muted_map.get(chat_id),
                        target_is_muted=target.is_muted,
                        now=sweep_now,
                        heal_interval_s=heal_s,
                    ):
                        chats_skipped += 1
                        chats_scanned += 1
                        systemic_run = 0
                        continue
                extra_kw: dict[str, Any] = {}
                if not is_dirty:
                    extra_kw["prefetched_hist"] = h
                with (of_call_counter.caller(DEFERRED_HISTORY_CALLER) if chat_id in deferred_ids
                      else contextlib.nullcontext()):
                    chunk = await _scrape_one_chat(
                        account_id, own_user_id, client, chat_id, target.with_user,
                        page_size=page_size, max_pages=max_pages,
                        recent_cap=recent_cap, oldest_cap=oldest_cap,
                        is_muted=target.is_muted, may_defer=may_defer, of_unread=target.of_unread,
                        mode=mode, after_click_at=after_click_at, last_message=target.last_message,
                        **extra_kw,
                    )
                    ins, seen = chunk[:2]
                    history_saved = getattr(chunk, "history_saved", True)
                    if not history_saved and not is_dirty and not no_thread and not getattr(chunk, "rate_limited", False):
                        chunk = await _scrape_one_chat(
                            account_id, own_user_id, client, chat_id, target.with_user,
                            page_size=page_size, max_pages=max_pages,
                            recent_cap=recent_cap, oldest_cap=oldest_cap,
                            is_muted=target.is_muted, may_defer=may_defer, of_unread=target.of_unread,
                            mode=mode, after_click_at=after_click_at, last_message=target.last_message,
                        )
                        ins += chunk[0]
                        seen = max(seen, chunk[1])
                        history_saved = getattr(chunk, "history_saved", True)
                messages_inserted += ins
                messages_seen += seen
                chats_scanned += 1
                systemic_run = 0
                if history_saved:
                    _attempted_at.pop((account_id, chat_id), None)
                else:
                    _attempted_at[(account_id, chat_id)] = datetime.utcnow()
            except Exception as e:
                chats_failed += 1
                status = getattr(getattr(e, "response", None), "status_code", None)
                # 404 = fan gone, not transient: stamp scrape_history so autoscrape stops re-enqueueing the chat every pass.
                if isinstance(e, OFAPIError) and status == 404:
                    log.info("scrape_chat_gone account=%s chat=%s (404 — fan gone; "
                             "stamping scrape_history)", account_id, chat_id)
                    _attempted_at.pop((account_id, chat_id), None)
                    try:
                        await _stamp_scrape_history(account_id, int(chat_id), gone=True)
                    except Exception:
                        log.warning("stamp_scrape_history failed account=%s chat=%s",
                                    account_id, chat_id, exc_info=True)
                else:
                    chats_broken += 1
                    broken_err = e
                    _attempted_at[(account_id, chat_id)] = datetime.utcnow()
                    systemic_run = systemic_run + 1 if _systemic_failure(e) else 0
                    log.warning(
                        "scrape_chat_failed account=%s chat=%s",
                        account_id, chat_id, exc_info=True,
                    )
                    if not payload and ((not chats_scanned and chats_broken >= fail_fast)
                                        or systemic_run >= fail_fast):
                        break
            await asyncio.sleep(_PAGE_SLEEP_S)
    finally:
        _ACTIVE_SWEEP_DIRTY.pop(dirty_key, None)

    out = {
        "targets": len(targets),
        "chats_scanned": chats_scanned,
        "chats_skipped": chats_skipped,
        "chats_failed": chats_failed,
        "messages_inserted": messages_inserted,
        "messages_seen": messages_seen,
    }
    if chats_left:
        out["budget_stopped"] = True
        out["chats_left"] = chats_left
    if chats_broken and not chats_scanned:
        if payload and len(targets) == 1 and broken_err is not None:
            raise broken_err
        raise RuntimeError(f"{'full sweep' if not payload else 'scrape'} scraped 0 of {len(targets)} chats: "
                           f"{chats_broken} failed of the first {chats_failed} of {len(targets)}")
    if not payload:
        if systemic_run >= fail_fast:
            raise RuntimeError(f"full sweep stopped after {systemic_run} systemic failures in a row: "
                               f"scraped {chats_scanned} of {len(targets)}")
        out["full_sweep"] = True
    return out


@register("scrape_fan")
async def _automation_scrape_fan(
    account_id: str, payload: dict, *, run_id: int
) -> dict:
    if not (payload.get("chat_ids") or payload.get("fan_ids")):
        return {"skipped": "no_fan_ids"}
    return await _automation_scrape_chats(account_id, payload, run_id=run_id)
