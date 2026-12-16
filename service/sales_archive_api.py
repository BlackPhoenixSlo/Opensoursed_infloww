from __future__ import annotations

import asyncio
import csv
import gzip
import hashlib
import io
import json
import re
from collections.abc import AsyncIterator, Iterator
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select

import account_health
import accounts as account_registry
import cell_mode
import sales_archive
from auth import agency_account_ids, split_account_ids
from chatters import get_request_chatter as _get_request_chatter
from csv_export import safe_cell
from db.engine import engine, get_session
from db.models import Account, CreatorSalesArchive
from relay_host import get_request_user as _get_request_user
from stats_window import live_only

router = APIRouter()

_BACKUP_WRITERS = {
    "creator_months": sales_archive.csv_creator_months,
    "chatter_months": sales_archive.csv_chatter_months,
    "sales": sales_archive.csv_sales,
}


def _require_enabled() -> None:
    if not sales_archive.enabled():
        raise HTTPException(status_code=404, detail="Not Found")


def _require_owner():
    user = _get_request_user()
    if user is None:
        if _get_request_chatter() is not None:
            raise HTTPException(status_code=403, detail="owner required")
        raise HTTPException(status_code=401, detail="sign in required")
    return user


def _backup_owner_tag(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:16]


def _backup_writer(kind: str):
    writer = _BACKUP_WRITERS.get(kind)
    if writer is None:
        raise HTTPException(status_code=404, detail="unknown backup kind")
    return writer


def _parse_utc(raw: str, field: str) -> datetime:
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise HTTPException(status_code=422, detail=f"invalid {field}")
    return dt


async def _owner_ids(user, account_id: str | None) -> list[str]:
    async with get_session() as s:
        owned = await agency_account_ids(s, user.id)
    if user.account_ids is not None:
        owned = owned & set(user.account_ids)
    if (cell_owned := cell_mode.owned_set()) is not None:
        owned = owned & cell_owned
    requested = split_account_ids(account_id)
    if requested:
        if any(a not in owned for a in requested):
            raise HTTPException(status_code=403, detail="not your account")
        scoped = requested
    else:
        scoped = sorted(owned)
    return scoped


async def _creator_states(ids: list[str]) -> dict[str, str]:
    live = set(await live_only(ids))
    gone = [a for a in ids if a not in live]
    off = await account_health.deactivated_ids() if gone else set()
    return {a: "live" if a in live else "deactivated" if a in off else "disconnected" for a in ids}


def _csv_stream_response(
    chunks: Iterator[bytes] | AsyncIterator[bytes], filename: str, *, owner_tag: str | None = None,
) -> StreamingResponse:
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    if owner_tag is not None:
        headers["X-Backup-Owner"] = owner_tag
    return StreamingResponse(chunks, media_type="text/csv", headers=headers)


async def _live_csv_chunks(
    kind: str, states: dict[str, str], as_of: datetime | None = None, chunk_size: int = 65536,
) -> AsyncIterator[bytes]:
    writer = _BACKUP_WRITERS[kind]
    cutoff = as_of or datetime.utcnow()
    buf = io.StringIO()
    out = csv.writer(buf)

    def write_row(row: list[Any]) -> bytes | None:
        out.writerow([safe_cell(v) for v in row])
        if buf.tell() >= chunk_size:
            data = buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)
            return data
        return None

    header = next(iter(writer([])))
    if (chunk := write_row(header)) is not None:
        yield chunk
    if states:
        async with engine.connect() as conn:
            for aid in sorted(states):
                if kind == "sales":
                    async with sales_archive._one_read_snapshot(conn):
                        name = (await conn.execute(select(Account.nickname).where(Account.id == aid))).scalar()
                        prefix = [aid, name, account_registry.get_platform(aid), states[aid], ""]
                        async for row in sales_archive.stream_live_sales_rows(conn, aid, cutoff, prefix):
                            if (chunk := write_row(row)) is not None:
                                yield chunk
                else:
                    archive = await sales_archive.build(conn, aid, now=cutoff, include_csv=False)
                    archive["platform"] = account_registry.get_platform(aid)
                    archive["state"] = states[aid]
                    archive["left_at"] = None
                    rows = iter(writer([archive]))
                    next(rows, None)
                    for row in rows:
                        if (chunk := write_row(row)) is not None:
                            yield chunk
    if buf.tell():
        yield buf.getvalue().encode("utf-8")


def _iter_sanitized_sales_chunks(
    csv_gz: bytes, prefix: list[Any] | None, header: list[str] | None, chunk_size: int = 65536,
) -> Iterator[bytes]:
    buf = io.StringIO()
    out = csv.writer(buf)
    with gzip.open(io.BytesIO(csv_gz), "rt", encoding="utf-8", newline="") as f:
        if prefix is None or header is None:
            for row in csv.reader(f):
                out.writerow([safe_cell(v) for v in row])
                if buf.tell() >= chunk_size:
                    yield buf.getvalue().encode("utf-8")
                    buf.seek(0)
                    buf.truncate(0)
        else:
            for r in csv.DictReader(f):
                row = prefix + [r.get(k, "") for k in header]
                out.writerow([safe_cell(v) for v in row])
                if buf.tell() >= chunk_size:
                    yield buf.getvalue().encode("utf-8")
                    buf.seek(0)
                    buf.truncate(0)
    if buf.tell():
        yield buf.getvalue().encode("utf-8")


async def _stream_sync_chunks(gen: Iterator[bytes]) -> AsyncIterator[bytes]:
    sentinel = object()
    try:
        while True:
            piece = await asyncio.to_thread(next, gen, sentinel)
            if piece is sentinel:
                return
            yield piece
    finally:
        gen.close()


async def _left_csv_chunks(
    kind: str, agency_user_id: str, as_of: datetime | None = None, chunk_size: int = 65536,
) -> AsyncIterator[bytes]:
    writer = _BACKUP_WRITERS[kind]
    buf = io.StringIO()
    out = csv.writer(buf)

    def write_row(row: list[Any]) -> bytes | None:
        out.writerow([safe_cell(v) for v in row])
        if buf.tell() >= chunk_size:
            data = buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)
            return data
        return None

    header = next(iter(writer([])))
    if (chunk := write_row(header)) is not None:
        yield chunk

    conds = [CreatorSalesArchive.agency_user_id == agency_user_id]
    if as_of is not None:
        conds.append(CreatorSalesArchive.left_at <= as_of)

    if kind == "sales":
        sale_header = [c.name for c in sales_archive._sale_columns() if c.name != "account_id"]
        async with get_session() as s:
            keys = (await s.execute(
                select(
                    CreatorSalesArchive.account_id,
                    CreatorSalesArchive.left_at,
                    CreatorSalesArchive.platform,
                    CreatorSalesArchive.name,
                )
                .where(*conds)
                .order_by(CreatorSalesArchive.left_at.desc(), CreatorSalesArchive.account_id.asc())
            )).all()
        if buf.tell():
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)
        for aid, left_at, platform, name in keys:
            async with get_session() as s:
                csv_gz = (await s.execute(
                    select(CreatorSalesArchive.csv_gz)
                    .where(
                        CreatorSalesArchive.account_id == aid,
                        CreatorSalesArchive.left_at == left_at,
                        CreatorSalesArchive.agency_user_id == agency_user_id,
                    )
                )).scalar_one_or_none()
            if not csv_gz:
                continue
            prefix = [aid, name, platform, "left", left_at.isoformat()]
            async for piece in _stream_sync_chunks(_iter_sanitized_sales_chunks(csv_gz, prefix, sale_header, chunk_size)):
                yield piece
        return

    async with get_session() as s:
        stream = await s.stream(
            select(
                CreatorSalesArchive.account_id,
                CreatorSalesArchive.left_at,
                CreatorSalesArchive.platform,
                CreatorSalesArchive.name,
                CreatorSalesArchive.summary_json,
            )
            .where(*conds)
            .order_by(CreatorSalesArchive.left_at.desc(), CreatorSalesArchive.account_id.asc())
        )
        async for aid, left_at, platform, name, summary_json in stream:
            summary = json.loads(summary_json) if summary_json else {}
            archive = {
                "account_id": aid,
                "name": name if name is not None else summary.get("name"),
                "platform": platform,
                "state": "left",
                "left_at": left_at,
                "months": summary.get("months") or [],
                "chatters": summary.get("chatters") or [],
            }
            rows = iter(writer([archive]))
            next(rows, None)
            for row in rows:
                if (chunk := write_row(row)) is not None:
                    yield chunk
    if buf.tell():
        yield buf.getvalue().encode("utf-8")


@router.get("/admin/backup/sales/{kind}.csv")
async def download_live_sales_backup_csv(
    kind: str,
    account_id: str | None = Query(None),
    as_of: str | None = Query(None),
) -> StreamingResponse:
    _require_enabled()
    user = _require_owner()
    _backup_writer(kind)
    cutoff = _parse_utc(as_of, "as_of") if as_of is not None else None
    states = await _creator_states(await _owner_ids(user, account_id))
    return _csv_stream_response(
        _live_csv_chunks(kind, states, cutoff),
        f"sales-backup-{kind}.csv",
        owner_tag=_backup_owner_tag(user.id),
    )


@router.get("/admin/backup/sales/disconnected")
async def list_disconnected_creator_sales() -> dict[str, Any]:
    _require_enabled()
    user = _require_owner()
    states = await _creator_states(await _owner_ids(user, None))
    gone = [a for a, st in states.items() if st != "live"]
    now = datetime.utcnow()
    creators: list[dict[str, Any]] = []
    if gone:
        async with engine.connect() as conn:
            for aid in gone:
                a = await sales_archive.build(conn, aid, now=now, include_csv=False)
                if not a["totals"].get("sales"):
                    continue
                a.pop("days", None)
                creators.append({
                    **a,
                    "platform": account_registry.get_platform(aid),
                    "state": states[aid],
                    "left_at": None,
                    "tx_count": a["totals"]["sales"],
                    "gross_cents": a["totals"]["gross_cents"],
                    "net_cents": a["totals"]["net_cents"],
                })
    return {"creators": creators}


@router.get("/admin/left-creators/backup/{kind}.csv")
async def download_left_creators_backup_csv(
    kind: str,
    as_of: str | None = Query(None),
) -> StreamingResponse:
    _require_enabled()
    user = _require_owner()
    _backup_writer(kind)
    cutoff = _parse_utc(as_of, "as_of") if as_of is not None else None
    return _csv_stream_response(
        _left_csv_chunks(kind, user.id, cutoff),
        f"left-creators-backup-{kind}.csv",
        owner_tag=_backup_owner_tag(user.id),
    )


@router.get("/admin/left-creators/sales")
async def list_left_creator_sales() -> dict[str, Any]:
    _require_enabled()
    user = _require_owner()
    async with get_session() as s:
        rows = (await s.execute(
            select(
                CreatorSalesArchive.account_id,
                CreatorSalesArchive.left_at,
                CreatorSalesArchive.platform,
                CreatorSalesArchive.name,
                CreatorSalesArchive.tx_count,
                CreatorSalesArchive.gross_cents,
                CreatorSalesArchive.net_cents,
                CreatorSalesArchive.summary_json,
            )
            .where(CreatorSalesArchive.agency_user_id == user.id)
            .order_by(CreatorSalesArchive.left_at.desc(), CreatorSalesArchive.account_id.asc())
        )).all()
    creators: list[dict[str, Any]] = []
    for account_id, left_at, platform, name, tx_count, gross_cents, net_cents, summary_json in rows:
        summary = json.loads(summary_json) if summary_json else {}
        creators.append({
            "account_id": account_id,
            "name": name if name is not None else summary.get("name"),
            "platform": platform,
            "currency": summary.get("currency"),
            "by_currency": summary.get("by_currency") or [],
            "left_at": left_at.isoformat(),
            "built_at": summary.get("built_at"),
            "tx_count": tx_count,
            "gross_cents": gross_cents,
            "net_cents": net_cents,
            "totals": summary.get("totals") or {},
            "months": summary.get("months") or [],
            "chatters": summary.get("chatters") or [],
        })
    return {"creators": creators}


@router.get("/admin/left-creators/{account_id}/sales.csv")
async def download_left_creator_sales_csv(account_id: str, left_at: str = Query(...)) -> StreamingResponse:
    _require_enabled()
    user = _require_owner()
    left_at_dt = _parse_utc(left_at, "left_at")
    async with get_session() as s:
        csv_gz = (await s.execute(
            select(CreatorSalesArchive.csv_gz)
            .where(
                CreatorSalesArchive.account_id == account_id,
                CreatorSalesArchive.left_at == left_at_dt,
                CreatorSalesArchive.agency_user_id == user.id,
            )
        )).scalar_one_or_none()
    if csv_gz is None:
        raise HTTPException(status_code=404, detail="left creator sales archive not found")
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "-", account_id).strip("-") or "creator"
    stamp = left_at_dt.strftime("%Y%m%dT%H%M%S")
    filename = f"left-creator-{safe_id}-{stamp}-sales.csv"
    return _csv_stream_response(
        _stream_sync_chunks(_iter_sanitized_sales_chunks(csv_gz, None, None)),
        filename,
        owner_tag=_backup_owner_tag(user.id),
    )
