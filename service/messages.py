from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import and_, false, func, literal, or_, select, text, union_all, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

import csv_export
import platforms
from db.engine import get_session
from db.models import CHAT_REV_BUMP, Account, Chat, Employee, Fan, MassRun, Message, MessageMedia, Transaction
from events import js_safe_id
from isotime import parse_iso
from attribution_backfill import TRACKED_STATUSES
from auth import assert_account_owned, assert_employee_filter_owned, clamp_account_filter
from agency_context import read_agency_user_id
from stats_window import parse_date as _parse_date, report_scope_ids
from of_coerce import json_list
from of_shapes import DIM_KEYS, media_urls, slim_frame
from side_effect_gate import raise_if_refused
from messages_query import (  # noqa: F401 — some re-exported (tests: messages._collapsed_mass_rows)
    _CSV_HEADER, _apply_dashboard_filters, _collapsed_mass_rows, _csv_query, _csv_row, _page, _page_query,
    _paid_row,
)
from messages_unsent import (  # noqa: F401 — re-exported (server, automations, tests import from here)
    _queue_body_and_stamp, _queue_id_of, mark_mass_runs_unsent,
    mark_queue_copies_unsent, mark_queue_unsent, mark_unsent,
)

if TYPE_CHECKING:
    from read_flip import Fence


log = logging.getLogger("of-relay.messages")
router = APIRouter()


def row_to_dict(
    m: Message, media: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "account_id": m.account_id,
        "fan_id": js_safe_id(m.fan_id),
        "message_id": js_safe_id(m.message_id),
        "direction": m.direction,
        "sender_name": m.sender_name,
        "body": m.body,
        "media_ids": json_list(m.media_ids),
        "media": media or [],
        "media_count": m.media_count,
        "price_cents": m.price_cents,
        "is_paid": m.is_paid,
        "is_tip": m.is_tip,
        "is_unsent": m.is_unsent,
        "unsent_by_employee_id": m.unsent_by_employee_id,
        "unsent_reason": m.unsent_reason,
        "unsent_at": m.unsent_at.isoformat() if m.unsent_at else None,
        "is_promise": m.is_promise,
        "promise_due_date": (
            m.promise_due_date.isoformat() if m.promise_due_date else None
        ),
        "purchased_at": m.purchased_at.isoformat() if m.purchased_at else None,
        "sent_by_employee_id": m.sent_by_employee_id,
        "temp_id": m.temp_id,
        "mass_run_id": m.mass_run_id,
        "funnel_step": m.funnel_step,
        "automation_kind": m.automation_kind,
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "ingested_at": m.ingested_at.isoformat() if m.ingested_at else None,
    }



def _as_pos_int(v: Any) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


# Dims never come from Message.raw_json: the WS event carries only the media id.
def extract_media_dims(media: dict) -> tuple[int | None, int | None]:
    if not isinstance(media, dict):
        return (None, None)
    for container_key in ("files", "info"):
        container = media.get(container_key)
        if not isinstance(container, dict):
            continue
        for k in DIM_KEYS:
            sub = container.get(k)
            if isinstance(sub, dict):
                w = _as_pos_int(sub.get("width"))
                h = _as_pos_int(sub.get("height"))
                if w and h:
                    return (w, h)
    return (_as_pos_int(media.get("width")), _as_pos_int(media.get("height")))


def _media_duration_ms(media: dict) -> int | None:
    if not isinstance(media, dict):
        return None
    dur = media.get("duration")
    if dur is None:
        files = media.get("files")
        if isinstance(files, dict) and isinstance(files.get("full"), dict):
            dur = files["full"].get("duration")
    try:
        secs = float(dur)
    except (TypeError, ValueError):
        return None
    return int(secs * 1000) if secs > 0 else None


def _media_to_dict(mm: MessageMedia) -> dict[str, Any]:
    return {
        "id": mm.media_id,
        "type": mm.type,
        "width": mm.width,
        "height": mm.height,
        "thumb_url": mm.thumb_url,
        "source_url": mm.source_url,
        "duration_ms": mm.duration_ms,
    }


async def _load_media_for_messages(
    s: AsyncSession, account_id: str, fan_id: int, message_ids: list[int],
) -> dict[int, list[dict[str, Any]]]:
    if not message_ids:
        return {}
    import copy
    import read_cache
    tables = ("message_media",)
    any_key = ("msg_media_any", account_id)
    a_hit, has_any = read_cache.get(tables, any_key, s=s)
    if not a_hit:
        ast = read_cache.stamp(tables)
        has_any = (await s.execute(
            select(MessageMedia.fan_id).where(MessageMedia.account_id == account_id).limit(1)
        )).first() is not None
        read_cache.store(tables, any_key, has_any, ast, s=s)
    if not has_any:
        return {}
    sorted_ids = tuple(sorted(set(message_ids)))
    ckey = ("msg_media_page", account_id, int(fan_id), sorted_ids)
    hit, cached = read_cache.get(tables, ckey, s=s)
    if not hit:
        st = read_cache.stamp(tables)
        rows = (
            await s.execute(
                select(MessageMedia).where(
                    MessageMedia.account_id == account_id,
                    MessageMedia.fan_id == fan_id,
                    MessageMedia.message_id.in_(sorted_ids),
                )
            )
        ).scalars().all()
        cached = {}
        for mm in rows:
            cached.setdefault(mm.message_id, []).append(_media_to_dict(mm))
        read_cache.store(tables, ckey, cached, st, s=s)
    return {mid: copy.deepcopy(items) for mid, items in cached.items()}


async def reconcile_rest_media(
    s: AsyncSession, account_id: str, fan_id: int, of_messages: list[dict],
) -> None:
    by_msg: dict[int, list[dict]] = {}
    for m in of_messages or []:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        media = m.get("media")
        if isinstance(mid, int) and isinstance(media, list) and media:
            by_msg[mid] = media
    if not by_msg:
        return
    existing = set(
        (
            await s.execute(
                select(Message.message_id).where(
                    Message.account_id == account_id,
                    Message.fan_id == fan_id,
                    Message.message_id.in_(list(by_msg.keys())),
                )
            )
        ).scalars()
    )
    if not existing:
        return
    now = datetime.utcnow()
    wrote = False
    for mid, media in by_msg.items():
        if mid not in existing:
            continue
        for item in media:
            if not isinstance(item, dict) or not isinstance(item.get("id"), int):
                continue
            w, h = extract_media_dims(item)
            thumb_url, source_url = media_urls(item)
            ins = sqlite_insert(MessageMedia).values(
                account_id=account_id,
                fan_id=fan_id,
                message_id=mid,
                media_id=item["id"],
                type=item.get("type"),
                width=w,
                height=h,
                thumb_url=thumb_url,
                source_url=source_url,
                duration_ms=_media_duration_ms(item),
                updated_at=now,
            )
            stmt = ins.on_conflict_do_update(
                index_elements=["account_id", "fan_id", "message_id", "media_id"],
                set_={
                    # A REST refresh lacking dims must not null a value a client PATCH stored.
                    "type": func.coalesce(ins.excluded.type, MessageMedia.type),
                    "width": func.coalesce(ins.excluded.width, MessageMedia.width),
                    "height": func.coalesce(ins.excluded.height, MessageMedia.height),
                    "thumb_url": func.coalesce(
                        ins.excluded.thumb_url, MessageMedia.thumb_url
                    ),
                    "source_url": func.coalesce(
                        ins.excluded.source_url, MessageMedia.source_url
                    ),
                    "duration_ms": func.coalesce(
                        ins.excluded.duration_ms, MessageMedia.duration_ms
                    ),
                    "updated_at": now,
                },
            )
            await s.execute(stmt)
            wrote = True
    if wrote:
        await s.commit()


async def stamp_rest_media_dims(
    account_id: str, fan_id: int, of_messages: list[dict],
) -> None:
    if not of_messages:
        return
    need_db: dict[int, list[dict]] = {}
    for m in of_messages:
        if not isinstance(m, dict):
            continue
        media = m.get("media")
        if not isinstance(media, list):
            continue
        for item in media:
            if not isinstance(item, dict):
                continue
            w, h = extract_media_dims(item)
            if w and h:
                item["width"], item["height"] = w, h
            else:
                item.setdefault("width", None)
                item.setdefault("height", None)
                mid = item.get("id")
                if isinstance(mid, int):
                    need_db.setdefault(mid, []).append(item)
    if not need_db:
        return
    async with get_session() as s:
        rows = (
            await s.execute(
                select(
                    MessageMedia.media_id,
                    MessageMedia.width,
                    MessageMedia.height,
                ).where(
                    MessageMedia.account_id == account_id,
                    MessageMedia.media_id.in_(list(need_db.keys())),
                )
            )
        ).all()
        for media_id, w, h in rows:
            if w and h:
                for item in need_db.get(media_id, []):
                    item["width"], item["height"] = w, h


async def persist_rest_media_dims(
    account_id: str, fan_id: int, of_messages: list[dict],
) -> None:
    if not of_messages:
        return
    try:
        async with get_session() as s:
            await reconcile_rest_media(s, account_id, fan_id, of_messages)
    except Exception:  # noqa: BLE001
        log.debug(
            "persist_rest_media_dims failed account=%s fan=%s",
            account_id, fan_id, exc_info=True,
        )




# Route order matters: the literal `mark-read` segment is declared before int-param routes, and this one before the parametric `{account_id}/{fan_id}` that would shadow it.
@router.get("/admin/paid-messages")
async def list_paid_messages(
    request: Request,
    from_: str = Query(..., alias="from", description="ISO date or datetime; required"),
    to: str = Query(..., description="ISO date or datetime; required"),
    account_id: str | None = Query(None),
    employee_id: int | None = Query(None, description="Filters on sent_by_employee_id"),
    status: str = Query("all", pattern="^(paid|unpaid|all)$"),
    type_: str = Query("paid", alias="type", pattern="^(paid|free|all)$"),
    direction: str = Query("out", pattern="^(out|in|any)$"),
    fan_id: int | None = Query(None, description="Exact filter on Message.fan_id"),
    fan_query: str | None = Query(None, description="Substring match on fan username/display name; ≥2 chars"),
    collapse_mass: bool = Query(
        True,
        description="Collapse each mass broadcast's per-fan rows into one "
        "'sent to N fans' summary row (JSON only). Auto-disabled when a single "
        "fan or a fan_query is in scope.",
    ),
    format: str = Query("json", pattern="^(json|csv)$"),
    limit: int = Query(50, ge=1, le=100),
    q: str | None = None,
    min_price_cents: int | None = None,
    max_price_cents: int | None = None,
    unsent_only: bool = False,
    sender_type: str = "any",
    kind: str = "all",
    before_sent_at: str | None = Query(
        None,
        description="Keyset cursor (primary): ISO send-time of the last row on "
        "the previous page. Paired with before_id as the tiebreaker.",
    ),
    before_id: int | None = Query(
        None,
        description="Keyset cursor (tiebreaker): message_id of the last row on "
        "the previous page. With before_sent_at, paginates by (sent_at, "
        "message_id) DESC; alone, falls back to legacy message_id-only paging.",
    ),
) -> Any:
    """Paginated message list — newest first by send TIME.

    Ordered/paginated on a `(sent_at, message_id)` DESC keyset (message_id
    is the tiebreaker), so collapsed mass-broadcast summaries — which carry a
    synthetic 5e15-band message_id — interleave with normal rows by their real
    send time instead of pinning to page 1.

    Defaults preserve the original PPV-tab semantics: `type=paid`,
    `direction=out`. The All-Messages tab drops both filters by passing
    `type=all&direction=any`; the per-fan deep link adds `fan_id=<id>`.

    Reads `messages` directly. JSON path joins `fans` for display
    name/avatar and `employees` for the sender label. No `transactions`
    join — this endpoint is messages-only by design (see Phase E
    synthesis §3, T-PAIDMSG).

    `purchased_at` may be NULL even when `is_paid=true` — the WS pump
    sometimes lags writing the timestamp. We forward the NULL as-is so
    the UI can render "just paid" without lying with a fabricated time.

    Message dashboard filters (Infloww's): `q` searches the message text,
    `min_price_cents`/`max_price_cents` bound the price, `unsent_only` keeps
    the unsent, `sender_type=employee|automation` splits hand-sent from
    automation-sent (`crm` = either; rows sent outside the CRM have neither),
    `kind=direct|mass` is the Direct vs mass tab (mass =
    rows on a `mass_run`; an OF-native blast only counts once
    POST /admin/messages/detect-mass has tagged it). JSON rows carry
    `reply_seconds` (see `_message_columns`) and the unsent fields; mass
    summaries carry their local `purchased_count` / `earnings_cents`.

    `format=csv` returns a streaming `text/csv` download (50k row cap,
    truncation sentinel + `X-Row-Count` header). `limit`/`before_id` are
    ignored in CSV mode — the export reflects the filter set, not the
    current page.
    """
    if fan_query is not None and len(fan_query) < 2:
        raise HTTPException(status_code=400, detail="fan_query must be 2+ chars")
    if q is not None and not 2 <= len(q) <= 200:
        raise HTTPException(status_code=400, detail="q must be 2-200 chars")
    if (min_price_cents or 0) < 0 or (max_price_cents or 0) < 0:
        raise HTTPException(status_code=400, detail="prices must be >= 0")
    if sender_type not in ("any", "crm", "employee", "automation"):
        raise HTTPException(status_code=400, detail="sender_type must be any|crm|employee|automation")
    if kind not in ("all", "direct", "mass"):
        raise HTTPException(status_code=400, detail="kind must be all|direct|mass")
    filters = dict(
        text_query=q, min_price_cents=min_price_cents, max_price_cents=max_price_cents,
        unsent_only=unsent_only, sender_type=sender_type,
    )
    account_ids, _ = await report_scope_ids(account_id)
    # Without this a chatter could read any employee's messages via ?employee_id=.
    await assert_employee_filter_owned(employee_id)
    start = _parse_date(from_, field="from", request=request)
    end = _parse_date(to, field="to", request=request)

    if format == "csv":
        nick_map: dict[str, str] = {}
        async with get_session() as s:
            nick_rows = (await s.execute(select(Account.id, Account.nickname))).all()
            for ar in nick_rows:
                nick_map[ar.id] = ar.nickname or ""

        q = _csv_query(
            start=start, end=end,
            account_ids=account_ids, employee_id=employee_id,
            status=status, type_=type_, direction=direction,
            fan_query=fan_query, fan_id=fan_id,
            kind=kind, **filters,
        )
        filename = (f"messages_{csv_export.safe_filename_part(from_)}"
                    f"_to_{csv_export.safe_filename_part(to)}.csv")
        # Sentinel line is 16 cells vs the 17-column header; kept so exports stay byte-identical.
        return csv_export.download(
            filename, lambda s2: csv_export.query_rows(s2, q), _CSV_HEADER,
            lambda row: _csv_row(row, nick_map), truncated_width=16,
        )

    do_collapse = (collapse_mass and fan_id is None and not fan_query and direction != "in"
                   and kind != "direct")

    before_dt: datetime | None = None
    if before_sent_at:
        try:
            before_dt = datetime.fromisoformat(before_sent_at)
        except ValueError as e:
            raise HTTPException(
                status_code=400, detail=f"invalid before_sent_at: {e}"
            ) from e
    before: tuple[datetime, int] | None = (
        (before_dt, before_id) if before_dt is not None and before_id is not None else None
    )

    import read_cache

    def _copy_page(p: dict[str, Any]) -> dict[str, Any]:
        return {**p, "rows": [{**r, "fan": dict(r["fan"])} for r in p["rows"]]}

    scoped_ids = None if account_ids is None else tuple(sorted(set(account_ids)))
    scope_aid = scoped_ids[0] if scoped_ids is not None and len(scoped_ids) == 1 else None
    pm_tables = (
        ("messages", "fans", "employees", "mass_runs", "mass_message_funnels", "mass_broadcast_cache", "transactions.core")
        if do_collapse else ("messages", "fans", "employees")
    )
    pm_key = (
        "paid_messages", scoped_ids, start, end, employee_id, status, type_, direction,
        fan_id, fan_query, do_collapse, limit, q, min_price_cents, max_price_cents,
        unsent_only, sender_type, kind, before, before_id,
    )
    hit, cached = read_cache.get(pm_tables, pm_key, account_id=scope_aid)
    if hit:
        return _copy_page(cached)
    st = read_cache.stamp(pm_tables, account_id=scope_aid)

    async with get_session() as s:
        accounts = account_ids if account_ids is not None else (await s.execute(select(Account.id))).scalars().all()
        rows = (await s.execute(_page_query(
            accounts=accounts, start=start, end=end, employee_id=employee_id,
            status=status, type_=type_, direction=direction,
            fan_query=fan_query, fan_id=fan_id, kind=kind, skip_mass=do_collapse,
            before=before, before_id=before_id, limit=limit, **filters,
        ))).all() if accounts else []

        mass_rows: list[dict[str, Any]] = []
        if do_collapse:
            mass_rows = await _collapsed_mass_rows(
                s=s, start=start, end=end, account_ids=account_ids,
                employee_id=employee_id, type_=type_,
                before=before, limit=limit, **filters,
            )

    body_cap = 200 if type_ == "paid" else 2000
    out = _page([_paid_row(r, body_cap) for r in rows], mass_rows, limit)
    read_cache.store(pm_tables, pm_key, _copy_page(out), st, account_id=scope_aid)
    return out


SEED_WHERE_SQL = (
    "(message_id < :mass_base OR message_id >= :tip_base OR created_at >= :floor) "
    "AND is_unsent = FALSE"
)


def seed_where_params() -> dict[str, Any]:
    from attribution import _MASS_PLACEHOLDER_BASE
    from transaction_ingest import _TIP_MSG_ID_BASE
    return {
        "mass_base": _MASS_PLACEHOLDER_BASE,
        "tip_base": _TIP_MSG_ID_BASE,
        "floor": datetime.utcnow() - timedelta(hours=1),
    }


def seed_where() -> tuple[Any, ...]:
    p = seed_where_params()
    return (
        # Age cutoff only for the mass-placeholder band [5e15, 6e15); tip rows (>=6e15) are permanent synthetic history, never age out.
        or_(
            Message.message_id < p["mass_base"],
            Message.message_id >= p["tip_base"],
            Message.created_at >= p["floor"],
        ),
        # Unsent bubble is gone from OF; the seed has no media, so it would repaint as an empty locked shell.
        Message.is_unsent.is_(False),
    )


def has_expiring_placeholder(rows: Any) -> bool:
    from attribution import _MASS_PLACEHOLDER_BASE
    from transaction_ingest import _TIP_MSG_ID_BASE
    return any(_MASS_PLACEHOLDER_BASE <= int(r.message_id) < _TIP_MSG_ID_BASE for r in rows)


@router.get("/admin/messages/{account_id}/{fan_id}")
async def list_messages(
    account_id: str,
    fan_id: int,
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = Query(None, description="Return messages with message_id < this"),
) -> dict[str, Any]:
    """Paginated timeline — newest first.

    Cursor is the last seen `message_id`. Ordering by message_id DESC
    means the PK (account_id, fan_id, message_id) covers both the filter
    and the sort, no separate sort step needed.

    Mass-send optimistic placeholders (`attribution._MASS_PLACEHOLDER_BASE`
    band) are served only while fresh (≤1h): they exist to bridge the
    send→delivery window, but a placeholder that was never reconciled — or
    whose broadcast was auto-unsent on OF — would otherwise seed the chat
    pane forever, since its synthetic id sits above every real OF id and the
    client's fresh-page merge can't retire it. The chat UI is this endpoint's
    only consumer, and the OF fetch is the truth for anything older."""
    assert_account_owned(account_id)
    import copy
    import read_cache
    tables = ("messages", "message_media")
    ckey = ("list_messages", account_id, fan_id, limit, before_id)
    hit, cached = read_cache.get(tables, ckey, account_id=account_id, fan_id=fan_id)
    if hit:
        return copy.deepcopy(cached)
    st = read_cache.stamp(tables, account_id=account_id, fan_id=fan_id)
    async with get_session() as s:
        q = (
            select(Message)
            .where(Message.account_id == account_id, Message.fan_id == fan_id)
            .where(*seed_where())
            .order_by(Message.message_id.desc())
            .limit(limit)
        )
        if before_id is not None:
            q = q.where(Message.message_id < before_id)
        rows = (await s.execute(q)).scalars().all()
        media_by_msg = await _load_media_for_messages(
            s, account_id, fan_id, [m.message_id for m in rows]
        )
        items = [row_to_dict(m, media_by_msg.get(m.message_id, [])) for m in rows]
        next_before = items[-1]["message_id"] if len(items) == limit else None
        out = {
            "messages": items,
            "limit": limit,
            "next_before_id": next_before,
        }
        if not has_expiring_placeholder(rows):
            read_cache.store(tables, ckey, copy.deepcopy(out), st, account_id=account_id, fan_id=fan_id)
        return out


@router.get("/admin/messages/{account_id}/{fan_id}/attribution")
async def list_message_attribution(
    account_id: str,
    fan_id: int,
    since_id: int | None = Query(None, description="Only return rows with message_id >= this"),
    limit: int = Query(200, ge=1, le=200),
) -> dict[str, Any]:
    """Map message_id → sender employee for outbound bubbles.

    LEFT JOIN messages.sent_by_employee_id → employees.id. Deleted
    employees (ON DELETE SET NULL on sent_by_employee_id, or rows that
    never had an employee captured) produce NULL display_name; we emit
    `display_name=null` so the UI's "render only if truthy" guard skips
    them — never the literal string "null"."""
    assert_account_owned(account_id)
    import copy
    import read_cache
    async with get_session() as s:
        agency_id = await read_agency_user_id(account_id, db_session=s)
        tables = ("messages", "employees", "mass_runs")
        ckey = ("list_message_attribution", account_id, fan_id, agency_id, since_id, limit)
        hit, cached = read_cache.get(tables, ckey, s=s, account_id=account_id, fan_id=fan_id)
        if hit:
            return copy.deepcopy(cached)
        st = read_cache.stamp(tables, account_id=account_id, fan_id=fan_id)
        q = (
            select(
                Message.message_id,
                Message.sent_by_employee_id,
                Message.automation_kind,
                Message.sender_name,
                Employee.id.label("employee_id"),
                Employee.display_name,
                Employee.color,
                Message.unsent_at,
                Message.unsent_reason,
                Message.created_at,
                Message.mass_run_id,
                func.json_extract(Message.raw_json, "$.queueId").label("queue_id"),
            )
            .select_from(Message)
            .outerjoin(Employee, and_(Employee.id == Message.sent_by_employee_id, Employee.user_id == agency_id)
                       if agency_id is not None else false())
            .where(
                Message.account_id == account_id,
                Message.fan_id == fan_id,
                Message.direction == "out",
            )
        )
        if since_id is not None:
            q = q.where(Message.message_id >= since_id)
        q = q.order_by(Message.message_id.desc()).limit(limit)
        rows = (await s.execute(q)).all()
        by_run, by_queue = await _mass_runs_for(s, account_id, rows, agency_id)

    by_msg_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        run = by_run.get(r.mass_run_id) or by_queue.get(_as_int(r.queue_id))
        employee_id, display_name, color = r.employee_id, r.display_name, r.color
        kind = r.automation_kind
        if run is not None and r.sent_by_employee_id is None and not kind:
            kind = run.automation_kind or "send_mass_message"
            employee_id, display_name, color = run.employee_id, run.display_name, run.color
        by_msg_id[str(r.message_id)] = {
            "employee_id": employee_id,
            "display_name": display_name,
            "automation_kind": kind,
            "sender_name": r.sender_name,
            "color": color,
            "unsent_at": r.unsent_at.isoformat() if r.unsent_at else None,
            "unsent_reason": r.unsent_reason,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
    out = {"by_msg_id": by_msg_id}
    read_cache.store(tables, ckey, copy.deepcopy(out), st, account_id=account_id, fan_id=fan_id)
    return out


def _as_int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


async def _mass_runs_for(s: AsyncSession, account_id: str, rows: list,
                         agency_id: str | None) -> tuple[dict, dict]:
    # LIST-audience and automation blasts never stamp mass_run_id on the per-fan copies; OF's queueId on the copy is the run's queue_id.
    loose = [r for r in rows if r.sent_by_employee_id is None and not r.automation_kind]
    run_ids = {r.mass_run_id for r in loose if r.mass_run_id is not None}
    queue_ids = {q for r in loose if r.mass_run_id is None and (q := _as_int(r.queue_id)) is not None}
    if not run_ids and not queue_ids:
        return {}, {}
    starter = (and_(Employee.id == MassRun.started_by_employee_id, Employee.user_id == agency_id)
               if agency_id is not None else false())
    found = (await s.execute(
        select(MassRun.id, MassRun.queue_id, MassRun.automation_kind,
               Employee.id.label("employee_id"),
               Employee.display_name, Employee.color)
        .outerjoin(Employee, starter)
        .where(MassRun.account_id == account_id,
               or_(MassRun.id.in_(run_ids), MassRun.queue_id.in_(queue_ids)))
    )).all()
    return ({r.id: r for r in found if r.id in run_ids},
            {r.queue_id: r for r in found if r.queue_id in queue_ids})


_RECONCILE_TTL_S = min(120.0, float(os.environ.get("CHATTERLY_MIRROR_SKIP_TTL_S", "90")))
_RECONCILE_MAX = 4096
_RECONCILE_TABLES = ("chats", "messages")
_RECONCILE_GUARD = None
_RECONCILED_CHATS: dict[tuple[Any, str, int], tuple[float, int, int, tuple, tuple]] = {}
_CHAT_EPOCHS: dict[tuple[str, int], int] = {}
_RECONCILE_SEQ = 0
_RECONCILE_GLOBAL_GEN = 0
_RECONCILE_DELETE_HOOKED = False


def forget_reconciled_chat(account_id: str, fan_id: int | None = None) -> None:
    global _RECONCILE_SEQ, _RECONCILE_GLOBAL_GEN
    aid = str(account_id)
    if fan_id is None:
        _RECONCILE_GLOBAL_GEN += 1
        _RECONCILED_CHATS.clear()
        return
    fid = int(fan_id)
    _RECONCILE_SEQ += 1
    if len(_CHAT_EPOCHS) >= _RECONCILE_MAX:
        _CHAT_EPOCHS.clear()
        _RECONCILE_GLOBAL_GEN += 1
        _RECONCILED_CHATS.clear()
    _CHAT_EPOCHS[(aid, fid)] = _RECONCILE_SEQ
    from db import engine as db_engine
    _RECONCILED_CHATS.pop((db_engine.engine.url, aid, fid), None)


class _ChatFp(NamedTuple):
    lm_id: Any
    from_id: Any
    text: str
    created_at: Any
    raw: Any
    unread: int
    head: Any
    fenced: bool
    keep_newer: bool


def _chat_fp(own: str, c: dict, *, queue_flag: bool, fenced: bool, keep_newer: bool) -> tuple[int, _ChatFp] | None:
    from read_flip import Head
    fan_id = (c.get("withUser") or {}).get("id")
    if fan_id is None:
        return None
    fid = int(fan_id)
    lm = c.get("lastMessage") or {}
    lm_id = lm.get("id")
    from_id = (lm.get("fromUser") or {}).get("id")
    raw = None
    if lm_id is not None and from_id is not None:
        raw = slim_frame(lm, inbound=str(from_id) != own, queue_flag=queue_flag)
    head = Head.from_row(c)
    return fid, _ChatFp(
        lm_id, from_id, lm.get("text") or "", lm.get("createdAt"), raw,
        int(c.get("unreadMessagesCount") or 0), head, fenced, keep_newer,
    )


async def _filter_unchanged_reconcile(
    own: str,
    dirty_chats: list[dict],
    dirty_fps: list[tuple[int, int, _ChatFp]],
    fence: Fence | None,
    keep_newer: bool,
) -> tuple[list[dict], list[tuple[int, int, _ChatFp]], list[tuple[int, int, _ChatFp]]]:
    from attribution import is_mass_placeholder_msg_id, is_synthetic_msg_id, mass_placeholder_msg_id_clause
    from read_flip import unread_is_ours
    fan_ids, ours = [fid for fid, _, _ in dirty_fps], unread_is_ours(own)
    try:
        async with get_session() as s:
            chat_rows = (await s.execute(
                select(Chat.fan_id, Chat.unread_count, Chat.last_message_id)
                .where(Chat.account_id == own, Chat.fan_id.in_(fan_ids))
            )).all()
            chat_map = {r.fan_id: (r.unread_count, r.last_message_id) for r in chat_rows}
            need_chat: list[bool] = []
            for fid, _, fp in dirty_fps:
                cur = chat_map.get(fid)
                if cur is None:
                    need_chat.append(True)
                    continue
                if fence is not None:
                    need_chat.append(False)
                    continue
                cur_unread, cur_mid = cur
                head_mid = fp.head.last_message_id if fp.head else None
                is_synth = cur_mid is not None and is_synthetic_msg_id(cur_mid)
                unread_diff = not ours and cur_unread != fp.unread and (
                    not (keep_newer and head_mid is not None)
                    or cur_mid is None or is_synth or cur_mid <= head_mid
                )
                head_diff = head_mid is not None and (cur_mid is None or is_synth or cur_mid < head_mid)
                need_chat.append(unread_diff or head_diff)
            if any(need_chat):
                return dirty_chats, dirty_fps, []
            msg_ids: set[int] = set()
            msg_fids: set[int] = set()
            outbound_fids: set[int] = set()
            for fid, _, fp in dirty_fps:
                if fp.lm_id is not None and fp.from_id is not None:
                    msg_ids.add(int(fp.lm_id))
                    msg_fids.add(fid)
                    if str(fp.from_id) == own:
                        outbound_fids.add(fid)
            existing_msgs: set[tuple[int, int]] = set()
            stub_fans: set[int] = set()
            if msg_ids or outbound_fids:
                all_fids = msg_fids | outbound_fids
                conds = []
                if msg_ids:
                    conds.append(Message.message_id.in_(msg_ids))
                if outbound_fids:
                    conds.append(and_(Message.fan_id.in_(outbound_fids), mass_placeholder_msg_id_clause(Message.message_id)))
                for mf, mm in (await s.execute(
                    select(Message.fan_id, Message.message_id).where(
                        Message.account_id == own, Message.fan_id.in_(all_fids), or_(*conds)
                    )
                )).all():
                    existing_msgs.add((mf, mm))
                    if is_mass_placeholder_msg_id(mm):
                        stub_fans.add(mf)
    except Exception:  # noqa: BLE001
        return dirty_chats, dirty_fps, []
    write_chats: list[dict] = []
    write_fps: list[tuple[int, int, _ChatFp]] = []
    unchanged_fps: list[tuple[int, int, _ChatFp]] = []
    for c, item in zip(dirty_chats, dirty_fps):
        fid, _, fp = item
        lm_id, from_id = fp.lm_id, fp.from_id
        needs_msg = (lm_id is not None and from_id is not None and (fid, int(lm_id)) not in existing_msgs
                     and not ours)
        needs_stub = lm_id is not None and from_id is not None and str(from_id) == own and fid in stub_fans
        if needs_msg or needs_stub:
            write_chats.append(c)
            write_fps.append(item)
        else:
            unchanged_fps.append(item)
    return write_chats, write_fps, unchanged_fps


async def reconcile_chats_from_of(account_id: str, of_chats: list[dict], fence: Fence | None = None, *,
                                  keep_newer_unread: bool = False) -> int:
    # OF's unreadMessagesCount is read-state truth; a fence (read_flip.capture, pre-fetch) lets read_flip settle unread+head, else keep_newer_unread keeps ours for a DM stored after OF's snapshot.
    import time
    import permission_cache
    from db import engine as db_engine, of_writer  # noqa: PLC0415
    import read_flip  # noqa: PLC0415
    own = str(account_id)
    queue_flag = platforms.for_account(own).unsends_mass_by_record
    ttl = 0.0 if permission_cache.TTL_S <= 0 else _RECONCILE_TTL_S
    now_mono = time.monotonic()
    global _RECONCILE_GUARD, _RECONCILE_DELETE_HOOKED
    if _RECONCILE_GUARD is None:
        _RECONCILE_GUARD = permission_cache.TableCache(frozenset())
    import read_cache
    if not _RECONCILE_DELETE_HOOKED:
        read_cache.register_delete_listener("chats", lambda: forget_reconciled_chat("", None))
        read_cache.register_delete_listener("messages", lambda: forget_reconciled_chat("", None))
        _RECONCILE_DELETE_HOOKED = True
    pgen = _RECONCILE_GUARD.generation()
    ggen = _RECONCILE_GLOBAL_GEN
    db_url = db_engine.engine.url
    valid_count = 0
    dirty_chats: list[dict] = []
    dirty_fps: list[tuple[int, int, _ChatFp]] = []
    for c in of_chats:
        parsed = _chat_fp(own, c, queue_flag=queue_flag, fenced=fence is not None, keep_newer=keep_newer_unread)
        if parsed is None:
            continue
        valid_count += 1
        fid, fp = parsed
        ep = _CHAT_EPOCHS.get((own, fid), 0)
        if ttl > 0:
            hit = _RECONCILED_CHATS.get((db_url, own, fid))
            if (
                hit is not None and now_mono - hit[0] < ttl and hit[1] == pgen and hit[2] == ep and hit[3] == fp
                and hit[4] == read_cache.stamp(_RECONCILE_TABLES, mutation_only=True, account_id=own, fan_id=fid)
            ):
                continue
        dirty_chats.append(c)
        dirty_fps.append((fid, ep, fp))
    adopted: dict[int, int] = {}
    stubbed: set[int] = set()
    if dirty_chats:
        st0 = {fid: read_cache.stamp(_RECONCILE_TABLES, mutation_only=True, account_id=own, fan_id=fid)
               for fid, _, _ in dirty_fps}
        write_chats, write_fps, unchanged_fps = await _filter_unchanged_reconcile(
            own, dirty_chats, dirty_fps, fence, keep_newer_unread,
        )
        if write_chats:
            try:
                _, adopted, stubbed = await of_writer.write(_reconcile_chats, (own, write_chats, fence, keep_newer_unread))
            except Exception:
                log.warning("reconcile_chats_from_of(%s) failed — best-effort", account_id,
                            exc_info=True)
                return 0
        cacheable = [*unchanged_fps, *write_fps]
        written = {fid for fid, _, _ in write_fps}
        if ttl > 0 and _RECONCILE_GUARD.generation() == pgen and _RECONCILE_GLOBAL_GEN == ggen:
            ts = time.monotonic()
            if len(_RECONCILED_CHATS) + len(cacheable) > _RECONCILE_MAX:
                _RECONCILED_CHATS.clear()
            for fid, ep, fp in cacheable:
                if fid in adopted or fid in stubbed or _CHAT_EPOCHS.get((own, fid), 0) != ep:
                    continue
                st = read_cache.stamp(_RECONCILE_TABLES, mutation_only=True, account_id=own, fan_id=fid)
                if fid in written or st == st0[fid]:
                    _RECONCILED_CHATS[(db_url, own, fid)] = (ts, pgen, ep, fp, st)
    await _sync_mutes(own, of_chats)
    if fence is not None:
        await read_flip.follow_platform_unread(own, of_chats,
                                               dataclasses.replace(fence, revs={**fence.revs, **adopted}), "inbox")
    return valid_count


_MUTE_SEEN: dict[tuple[str, int], bool] = {}


async def _sync_mutes(own: str, of_chats: list[dict]) -> None:
    # OF sends no event for a mute made in its own app; the listed row is the only signal (owe-reply badge reads Fan.is_muted).
    from db import of_writer  # noqa: PLC0415
    changed: dict[int, bool] = {}
    for c in of_chats:
        fan_id, muted = (c.get("withUser") or {}).get("id"), c.get("isMutedNotifications")
        if fan_id is not None and isinstance(muted, bool) and _MUTE_SEEN.get((own, int(fan_id))) is not muted:
            changed[int(fan_id)] = muted
    if not changed:
        return
    try:
        moved = await of_writer.write(_write_mutes, (own, changed))
    except Exception:  # noqa: BLE001 — best-effort cache of OF; the next list read retries
        log.warning("sync_mutes_failed account=%s", own, exc_info=True)
        return
    if len(_MUTE_SEEN) > _RECONCILE_MAX:
        _MUTE_SEEN.clear()
    _MUTE_SEEN.update({(own, f): m for f, m in changed.items()})
    if moved:
        import accounts_admin_api  # noqa: PLC0415
        accounts_admin_api.amber_refresh(own)


async def _write_mutes(conn, items: list) -> list:
    out = []
    for own, changed in items:
        moved = 0
        for muted in (True, False):
            fans = [f for f, m in changed.items() if m is muted]
            for chunk in _chunks(fans, _CHAT_INSERT_CHUNK):
                res = await conn.execute(update(Fan).where(
                    Fan.account_id == own, Fan.fan_id.in_(chunk), Fan.is_muted.is_not(muted)).values(is_muted=muted))
                moved += res.rowcount or 0
        out.append(moved)
    return out


_MSG_INSERT_CHUNK = 50
_CHAT_INSERT_CHUNK = 80


def _chunks(rows: list[dict], size: int):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


async def _reconcile_chats(conn, items: list) -> list:
    from attribution import (
        adopt_thread_placeholders,
        mass_placeholder_msg_id_clause,
        synthetic_msg_id_clause,
    )
    import accounts
    from read_flip import Head, starts_read, unread_is_ours
    from unread_ours import seeded_heads

    out = []
    for own, of_chats, fence, keep_newer in items:
        msgs, rows, outbound = [], [], []
        ours = unread_is_ours(own)
        read_before = accounts.read_before(own) if ours else None
        queue_flag = platforms.for_account(own).unsends_mass_by_record
        for c in of_chats:
            fan_id = (c.get("withUser") or {}).get("id")
            if fan_id is None:
                continue
            fan_id = int(fan_id)
            lm = c.get("lastMessage") or {}
            lm_id = lm.get("id")
            from_id = (lm.get("fromUser") or {}).get("id")
            # do_nothing: never clobber a fuller row the WS/scrape wrote.
            if lm_id is not None and from_id is not None:
                direction = "out" if str(from_id) == own else "in"
                if not ours:
                    msgs.append(dict(account_id=own, fan_id=fan_id, message_id=int(lm_id),
                                     direction=direction, body=(lm.get("text") or ""),
                                     created_at=parse_iso(lm.get("createdAt"), utc=False) or datetime.utcnow(),
                                     raw_json=slim_frame(lm, inbound=direction == "in", queue_flag=queue_flag)))
                # Fastest place we see OF's real id for an un-echoed optimistic send (scrape is hours behind).
                if direction == "out":
                    outbound.append(fan_id)
            head = Head.from_row(c)
            read = ours and starts_read(own, c, read_before)
            rows.append(dict(account_id=own, fan_id=fan_id,
                             unread_count=0 if read else int(c.get("unreadMessagesCount") or 0),
                             **(head._asdict() if head else dict.fromkeys(Head._fields))))
        for chunk in _chunks(msgs, _MSG_INSERT_CHUNK):
            await conn.execute(sqlite_insert(Message).values(chunk).on_conflict_do_nothing(
                index_elements=["account_id", "fan_id", "message_id"]))
        held: list[int] = []
        if outbound and fence is not None:
            # The Message insert above holds the write lock, so these revs stay current until commit.
            now = dict((await conn.execute(select(Chat.fan_id, Chat.rev).where(
                Chat.account_id == own, Chat.fan_id.in_(outbound)))).all())
            held = [f for f in outbound if not (f in fence.revs and now.get(f) == fence.revs[f])]
            outbound = [f for f in outbound if f in fence.revs and now.get(f) == fence.revs[f]]
        adopted: dict[int, int] = {}
        stub_fans: set[int] = set()
        if outbound:
            stub_fans = set((await conn.execute(select(Message.fan_id).distinct().where(
                Message.account_id == own,
                Message.fan_id.in_(outbound),
                mass_placeholder_msg_id_clause(Message.message_id),
            ))).scalars())
            if stub_fans:
                s = AsyncSession(bind=conn, expire_on_commit=False)
                try:
                    for fan_id in outbound:
                        if fan_id in stub_fans:
                            await adopt_thread_placeholders(s, account_id=own, fan_id=fan_id)
                    await s.flush()
                finally:
                    await s.close()
                if fence is not None:
                    # Adoption is this fetch's own write: the follow below runs from the rev it left, not a stranger's.
                    adopted = dict((await conn.execute(select(Chat.fan_id, Chat.rev).where(
                        Chat.account_id == own, Chat.fan_id.in_(list(stub_fans))))).all())
        if rows and (fence is not None or ours):
            for chunk in _chunks(rows, _CHAT_INSERT_CHUNK):
                await conn.execute(
                    sqlite_insert(Chat).values(chunk).on_conflict_do_nothing(index_elements=["account_id", "fan_id"]))
        if rows and fence is None:
            settled = [] if ours else rows
            guarded = [r for r in settled if keep_newer and r["last_message_id"] is not None]
            unread = [{k: r[k] for k in ("account_id", "fan_id", "unread_count")}
                      for r in settled if not (keep_newer and r["last_message_id"] is not None)]
            for chunk in _chunks(unread, _CHAT_INSERT_CHUNK):
                ins = sqlite_insert(Chat).values(chunk)
                await conn.execute(ins.on_conflict_do_update(
                    index_elements=["account_id", "fan_id"],
                    set_={"unread_count": ins.excluded.unread_count, "rev": CHAT_REV_BUMP},
                    where=Chat.unread_count.is_not(ins.excluded.unread_count)))
            for chunk in _chunks(guarded, _CHAT_INSERT_CHUNK):
                ins = sqlite_insert(Chat).values(chunk)
                ex = ins.excluded
                synthetic = synthetic_msg_id_clause(Chat.last_message_id)
                await conn.execute(ins.on_conflict_do_update(
                    index_elements=["account_id", "fan_id"],
                    set_={"unread_count": ex.unread_count, "rev": CHAT_REV_BUMP},
                    where=and_(
                        Chat.unread_count.is_not(ex.unread_count),
                        or_(Chat.last_message_id.is_(None),
                            ~synthetic & (Chat.last_message_id <= ex.last_message_id),
                            synthetic & or_(Chat.last_message_at.is_(None),
                                            Chat.last_message_at <= ex.last_message_at)))))
            # Such a chat keeps the head its unread came with until a message is counted (event_transcoder._write_dms).
            waiting = await seeded_heads(conn, own, [r["fan_id"] for r in rows]) if ours else {}
            last = [r for r in rows if r["last_message_id"] is not None and r["fan_id"] not in waiting]
            for chunk in _chunks(last, _CHAT_INSERT_CHUNK):
                ins = sqlite_insert(Chat).values(chunk)
                ex = ins.excluded
                newer = Chat.last_message_id < ex.last_message_id
                if keep_newer:
                    synthetic = synthetic_msg_id_clause(Chat.last_message_id)
                    newer = or_(~synthetic & newer,
                                synthetic & or_(Chat.last_message_at.is_(None), Chat.last_message_at < ex.last_message_at))
                await conn.execute(ins.on_conflict_do_update(
                    index_elements=["account_id", "fan_id"],
                    set_={"last_message_id": ex.last_message_id, "last_message_at": ex.last_message_at,
                          "last_message_preview": ex.last_message_preview, "rev": CHAT_REV_BUMP},
                    where=or_(Chat.last_message_id.is_(None), newer)))
        out.append((len(rows), adopted, stub_fans | set(held)))
    return out


@router.post("/admin/messages/{account_id}/{fan_id}/mark-read")
async def mark_chat_read(account_id: str, fan_id: int) -> dict[str, Any]:
    """LOCAL read-marker — zeroes `chats.unread_count` for this pair. Does NOT call OF.

    The inbox calls this on every chat open (OF may already consider it read), so a chat read
    without a reply flips from blue (unread) to orange (owe reply). Answers once the write is
    queued, not committed: the open must never wait on the DB writer, and the row is a
    best-effort cache of OF that the next OF read corrects."""
    assert_account_owned(account_id)
    # Read state goes through the OF-cache writer, in order with this chat's queued DMs.
    from db import of_writer  # noqa: PLC0415
    import read_flip  # noqa: PLC0415
    from unread_ours import write_read  # noqa: PLC0415
    key, at = (account_id, int(fan_id)), read_flip.now_ms()
    forget_reconciled_chat(account_id, int(fan_id))
    clear = write_read if read_flip.unread_is_ours(account_id) else _clear_unread
    of_writer.submit(clear, key, key=key).add_done_callback(
        lambda fut: _after_clear(account_id, fan_id, fut, at))
    return {"account_id": account_id, "fan_id": fan_id, "queued": True}


def _after_clear(account_id: str, fan_id: int, fut: asyncio.Future, at: int) -> None:
    if fut.cancelled():
        return
    if (exc := fut.exception()) is not None:
        log.warning("local mark-read failed account=%s fan=%s: %s", account_id, fan_id, exc)
        return
    if fut.result():
        # Roster unread badge is a 5-min OF cache only the WS pump busts; a read isn't a message, so bust it.
        import relay_cache  # noqa: PLC0415 — defer; avoids an import cycle at module load
        relay_cache.invalidate("roster_count", account_id)
        import read_flip  # noqa: PLC0415
        if read_flip.unread_is_ours(account_id):
            read_flip.ours_cleared(account_id, int(fan_id), at)


async def _clear_unread(conn, items: list) -> list:
    out = []
    for account_id, fan_id in items:
        res = await conn.execute(
            update(Chat)
            .where(Chat.account_id == account_id, Chat.fan_id == fan_id, Chat.unread_count > 0)
            .values(unread_count=0, rev=CHAT_REV_BUMP)
        )
        changed = (res.rowcount or 0) > 0
        if changed:
            forget_reconciled_chat(account_id, fan_id)
        out.append(changed)
    return out


_full_pulls: dict[tuple[str, int], asyncio.Task] = {}
_PULL_WAIT_S = 8.0
_PULL_MAX_CHUNKS = 20
_PULL_BUDGET_S = 60.0


class PullResult(NamedTuple):
    inserted: int
    seen: int
    complete: bool
    rate_limited: bool = False
    gone: bool = False
    session_expired: bool = False


def _of_user_gone(e: BaseException) -> bool:
    import of_pacing  # noqa: PLC0415
    from of_paging import UNLISTABLE  # noqa: PLC0415

    status, body, _ = of_pacing.upstream(e)
    return status == 404 and UNLISTABLE[404] in f"{body} {e}"


async def mark_fan_gone(account_id: str, fan_id: int) -> None:
    now = datetime.utcnow()
    account_id, fan_id = str(account_id), int(fan_id)
    known = or_(
        select(Fan.fan_id).where(Fan.account_id == account_id, Fan.fan_id == fan_id).exists(),
        select(Message.fan_id).where(Message.account_id == account_id, Message.fan_id == fan_id).exists(),
    )
    async with get_session() as s:
        await s.execute(
            sqlite_insert(Fan)
            .from_select(["account_id", "fan_id", "of_gone_at"],
                         select(literal(account_id), literal(fan_id), literal(now)).where(known))
            .on_conflict_do_update(index_elements=["account_id", "fan_id"], set_={"of_gone_at": now})
        )


async def _pull_whole_history(account_id: str, fan_id: int, *, budget_s: float = _PULL_BUDGET_S,
                              max_chunks: int = _PULL_MAX_CHUNKS) -> PullResult:
    from automation_executor import _make_client, _scrape_one_chat, _SCRAPE_MAX_PAGES, _SCRAPE_PAGE_SIZE  # noqa: PLC0415
    import of_pacing  # noqa: PLC0415

    from account_health import is_session_dead_error, mark_session_dead, still_current  # noqa: PLC0415

    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s

    async def pull() -> PullResult:
        inserted = seen = 0
        try:
            client = await asyncio.to_thread(_make_client, account_id)
            for _ in range(max_chunks):
                if loop.time() >= deadline:
                    break
                chunk = await _scrape_one_chat(
                    account_id, client.user_id, client, fan_id, None,
                    page_size=_SCRAPE_PAGE_SIZE, max_pages=_SCRAPE_MAX_PAGES,
                    mode="pull", deadline=deadline,
                )
                inserted += chunk.inserted
                seen += chunk.seen
                if chunk.rate_limited:
                    return PullResult(inserted, seen, False, rate_limited=True)
                if not chunk.history_saved:
                    continue
                if loop.time() < deadline and not chunk.gap_left:
                    return PullResult(inserted, seen, True)
                if not chunk.seen:
                    break
        except Exception as exc:
            if _of_user_gone(exc):
                await mark_fan_gone(account_id, fan_id)
                return PullResult(inserted, seen, False, gone=True)
            status = of_pacing.upstream(exc)[0]
            if status == 429:
                return PullResult(inserted, seen, False, rate_limited=True)
            dead = is_session_dead_error(exc)
            has_verdict = hasattr(platforms.for_account(account_id).backend, "session_dead_reason")
            if dead and has_verdict:
                await mark_session_dead(account_id, dead, current=still_current(exc))
            if dead or (status in (401, "session_retired") and not has_verdict):
                return PullResult(inserted, seen, False, session_expired=True)
            raise
        return PullResult(inserted, seen, False)

    return await of_pacing.walk(account_id, "chat_refresh", pull)


def _pull_done(key: tuple[str, int], task: asyncio.Task) -> None:
    _full_pulls.pop(key, None)
    if not task.cancelled() and task.exception() is not None:
        log.warning("chat_history_pull_failed account=%s chat=%s", *key, exc_info=task.exception())


def _get_or_start_chat_pull(account_id: str, fan_id: int, *, new_budget_s: float = _PULL_BUDGET_S,
                            new_max_chunks: int = _PULL_MAX_CHUNKS) -> asyncio.Task[PullResult]:
    key = (str(account_id), int(fan_id))
    task = _full_pulls.get(key)
    if task is None:
        task = asyncio.create_task(_pull_whole_history(*key, budget_s=new_budget_s, max_chunks=new_max_chunks),
                                   name=f"chat-pull-{account_id}-{fan_id}")
        _full_pulls[key] = task
        task.add_done_callback(lambda t: _pull_done(key, t))
    return task


async def pull_chat(account_id: str, fan_id: int, *, budget_s: float = _PULL_BUDGET_S,
                    max_chunks: int = _PULL_MAX_CHUNKS) -> PullResult:
    task = _get_or_start_chat_pull(account_id, fan_id, new_budget_s=budget_s, new_max_chunks=max_chunks)
    return await asyncio.shield(task)


@router.post("/admin/messages/{account_id}/{fan_id}/rescrape-now")
async def rescrape_chat_now(account_id: str, fan_id: int) -> dict[str, Any]:
    """Re-scrape ONE fan's chat from OF into the local DB — the chat ↻ refresh.

    Commits bounded chunks of history. Returns `complete` when the tracked gap
    is filled, `partial` when the pull stops early, `gone` when OF says the fan's
    account is deleted, or `pending` while it is still running. Only `complete`
    returns ok=true."""
    assert_account_owned(account_id)
    if platforms.unknown_refusal(account_id) is None:
        raise_if_refused(platforms.lack_refusal(account_id, platforms.Lack.THREAD_PEEK), "Chat history refresh",
                         account_id=account_id)
    task = _get_or_start_chat_pull(account_id, fan_id, new_max_chunks=_PULL_MAX_CHUNKS)
    done, _ = await asyncio.wait({task}, timeout=_PULL_WAIT_S)
    if not done:
        return {"account_id": account_id, "fan_id": fan_id, "ok": False, "status": "pending"}
    exc = task.exception()
    if exc is not None:
        return {"account_id": account_id, "fan_id": fan_id, "ok": False, "status": "partial", "error": str(exc)}
    r = task.result()
    status = "gone" if r.gone else "session_expired" if r.session_expired else "complete" if r.complete else "partial"
    return {"account_id": account_id, "fan_id": fan_id, "ok": r.complete,
            "status": status, "inserted": r.inserted, "seen": r.seen}


@router.post("/admin/messages/detect-mass")
async def detect_mass(
    account_id: str | None = Query(
        None, description="Scope to one account; omit for every account the principal owns"
    ),
    gap_seconds: int = Query(180, ge=10, le=3600, description="Max gap between consecutive sends in one burst"),
    min_recipients: int = Query(5, ge=2, le=10000, description="Min distinct fans for a burst to count as mass"),
    dry_run: bool = Query(False, description="Report what would be tagged without writing"),
) -> dict[str, Any]:
    """Retro-tag OF-native mass blasts the WS pump stored as per-fan rows.

    Sessionizes untagged outbound rows (`mass_run_id IS NULL` AND
    `automation_kind IS NULL`) into bursts and stamps a synthetic MassRun on
    each, so the Messages list collapses them into one "MASS · sent to N" row.
    Idempotent — only touches rows not already tied to a run. See
    mass_detect.py for the burst rule."""
    from mass_detect import detect_mass_bursts

    account_ids = clamp_account_filter(account_id)
    return await detect_mass_bursts(
        account_ids=account_ids,
        gap_seconds=gap_seconds,
        min_recipients=min_recipients,
        dry_run=dry_run,
    )


async def local_mass_sales(
    s: AsyncSession,
    account_id: str,
    *,
    runs: dict[int, int],
    queues: dict[int, int],
    since: datetime | None,
) -> dict[int, tuple[int, int]]:
    if not runs and not queues:
        return {}
    refunded = (
        select(Transaction.id)
        .where(
            Transaction.account_id == Message.account_id,
            Transaction.fan_id == Message.fan_id,
            Transaction.message_id == Message.message_id,
            Transaction.status.notin_(TRACKED_STATUSES),
        )
        .exists()
    )
    per: dict[int, dict[int, int]] = {}
    base = [
        Message.account_id == account_id,
        Message.direction == "out",
        Message.funnel_step.is_(None),
        or_(Message.is_paid.is_(True), Message.purchased_at.is_not(None)),
        ~refunded,
    ]
    if since is not None:
        base.append(Message.created_at >= since)

    branches = []
    if runs:
        run_ids = list(runs)
        for i in range(0, len(run_ids), 400):
            branches.append(
                select(
                    Message.fan_id,
                    Message.price_cents,
                    Message.mass_run_id,
                    literal(None).label("raw_json"),
                ).where(
                    *base,
                    Message.mass_run_id.is_not(None),
                    Message.mass_run_id.in_(run_ids[i:i + 400]),
                )
            )

    if queues:
        is_sqlite = s.get_bind().dialect.name == "sqlite"
        queue_pred = (
            text("messages.raw_json GLOB '*queueId*'")
            if is_sqlite
            else Message.raw_json.like("%queueId%")
        )
        branches.append(
            select(
                Message.fan_id,
                Message.price_cents,
                literal(None).label("mass_run_id"),
                Message.raw_json,
            ).where(
                *base,
                Message.mass_run_id.is_(None),
                queue_pred,
            )
        )

    if not branches:
        return {}
    stmt = branches[0] if len(branches) == 1 else union_all(*branches)
    for fan_id, price_cents, mass_run_id, raw_json in (await s.execute(stmt)).all():
        if mass_run_id is not None:
            key = runs.get(int(mass_run_id))
        else:
            qid = _queue_id_of(raw_json)
            key = queues.get(qid) if qid is not None else None
        if key is None:
            continue
        fans = per.setdefault(key, {})
        fans[int(fan_id)] = max(fans.get(int(fan_id), 0), int(price_cents or 0))

    return {key: (len(fans), sum(fans.values())) for key, fans in per.items()}
