from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

import accounts as account_registry
import loyalfans_backend
import loyalfans_ids
import loyalfans_poll
from db.engine import get_session
from db.models import Transaction, TransactionScanHistory
from revenue_tick import BookedOff, TickResult, UnbookedReceipt, mark_scanned

log = logging.getLogger("of-relay.loyalfans_revenue")

# Receipts name no currency; the site's terms do: "All Fan Payments and Creator Earnings are transacted in US dollars."
CURRENCY = "USD"
# `message` is not ppv_message: that kind would take a paid text for an unlocked message.
KINDS = {"subscription": ("subscription", "Subscription"), "message": ("custom", "Paid message"),
         "offline_tip": ("tip", "Tip"), "lcm": ("ppv_message", "Locked message"),
         "clip_store": ("ppv_post", "Store video"), "bundle": ("ppv_post", "Picture set"),
         "audio_store": ("ppv_post", "Store audio"), "post_photo": ("ppv_post", "Photo post"),
         "post_video": ("ppv_post", "Video post"), "post_audio": ("ppv_post", "Audio post")}
PREFIX = "lf:"
PAGE = 100
MAX_PAGES = 500
TRIES = 3
OVERLAP = timedelta(days=3)
PART = timedelta(days=90)
FULL_EVERY_S = 86400.0
FULL_RETRY_S = 21600.0
MIN_SCAN_S = 300
SOON_S = 5.0
SOON_GAP_S = 60.0
MAX_CENTS = 2**31 - 1
# What the real receipts carry: any other field, or a flag that is not False, may mark a hold or a refund.
_FLAGS = frozenset(("anonymous", "is_affiliate", "is_referral", "is_referred"))
_FIELDS = frozenset(("attached_to", "charge", "created_at", "custom_name", "fee", "id", "member", "nice_time", "payout",
                     "payout_base", "rate", "type", "version"))
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z")
_ID = re.compile(r"[A-Za-z0-9_-]{1,60}")
_WORD = re.compile(r"[a-z_]{1,40}")


class Odd(NamedTuple):
    signs: list[UnbookedReceipt | BookedOff]
    dates: set[datetime | None]


_last_seen: dict[str, dict[str, int]] = {}
_uncounted: dict[str, dict[str, Odd]] = {}
_full_due: dict[str, float] = {}
_empty: dict[str, set[datetime]] = {}
_read_at: dict[str, float] = {}
_woken: set[str] = set()
_soon: dict[str, asyncio.Task] = {}


class Receipt(NamedTuple):
    provider_id: str
    fan_uid: str
    kind: str
    description: str
    gross: int
    net: int
    occurred_at: datetime
    raw_json: str


class Booked(NamedTuple):
    gross: int
    net: int
    kind: str
    fan_id: int
    at: datetime


Span = tuple[datetime, datetime]


def _utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not _STAMP.fullmatch(raw):
        return None
    try:
        return datetime.fromisoformat(raw[:-1])
    except ValueError:
        return None


def _signed_cents(raw: Any) -> int | None:
    if type(raw) not in (int, float):
        return None
    cents = Decimal(str(raw)) * 100
    return int(cents) if cents.is_finite() and abs(cents) <= MAX_CENTS and cents == cents.to_integral_value() else None


def _cents(raw: Any) -> int | None:
    cents = _signed_cents(raw)
    return cents if cents is not None and cents >= 0 else None


def _word(raw: Any) -> str:
    return raw if isinstance(raw, str) and _WORD.fullmatch(raw) else "other"


def _unproved(row: dict[str, Any]) -> str | None:
    return next((k for k, v in row.items() if k not in _FIELDS and v not in (None, "", [], {})
                 and not (k in _FLAGS and v is False)), None)


def parse(row: dict[str, Any]) -> Receipt | str:
    raw_type = row.get("type")
    if not isinstance(raw_type, str):
        return "unreadable"
    if raw_type not in KINDS:
        return f"type_{_word(raw_type)}"
    if (field := _unproved(row)) is not None:
        return f"field_{_word(field)}"
    kind, description = KINDS[raw_type]
    member, receipt_id, occurred_at = row.get("member"), row.get("id"), _utc(row.get("created_at"))
    gross, fee, net = (_cents(row.get(k)) for k in ("charge", "fee", "payout"))
    if (not isinstance(receipt_id, str) or not _ID.fullmatch(receipt_id) or occurred_at is None
            or not isinstance(member, dict) or None in (gross, fee, net) or not net or gross - fee != net):
        return "unreadable"
    try:
        fan_uid = loyalfans_ids.fan_key(member.get("uid"))
    except loyalfans_ids.BadId:
        return "unreadable"
    # The sold item comes with signed media links, and the site drops all but its title once it is taken down.
    if "attached_to" in row:
        item = row["attached_to"] if isinstance(row["attached_to"], dict) else {}
        if raw_type == "offline_tip" and item:
            kind, description = "tip_post", "Tip on post"
        row = {**row, "attached_to": {k: item[k] for k in ("uid", "title") if isinstance(item.get(k), str)}}
    return Receipt(PREFIX + receipt_id, fan_uid, kind, description, gross, net, occurred_at,
                   json.dumps(row, default=str)[:32 * 1024])


def _list_once(client: Any, start: str, end: str) -> tuple[list[dict[str, Any]], bool]:
    rows: list[dict[str, Any]] = []
    total, page = 1, 0
    while page * PAGE < total:
        page += 1
        loyalfans_poll.wait_for_room(client)
        got, count = client.sales_page(page, PAGE, start, end)
        if page == 1:
            total = count
            if total > MAX_PAGES * PAGE:
                raise loyalfans_backend.APIError(f"receipts: {total} rows, over {MAX_PAGES} pages")
        elif count != total:
            return rows, False
        rows += got
    return rows, len(rows) == total


def _statement(client: Any, begin: datetime, end: datetime) -> dict[str, list[dict[str, Any]]]:
    days = begin.date().isoformat(), (end - timedelta(days=1)).date().isoformat()
    for left in reversed(range(TRIES)):
        rows, adds_up = _list_once(client, *days)
        named = _named(rows)
        if adds_up and (len(named) == len(rows) or len(rows) <= PAGE or not left):
            return named
    raise loyalfans_backend.APIError("receipts: the list does not add up to its total")


def _named(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    nameless: Counter[str] = Counter()
    for row in rows:
        key = row.get("id")
        if not isinstance(key, str):
            when = str(row.get("created_at"))
            nameless[when] += 1
            key = f"?{when}#{nameless[when]}"
        out.setdefault(PREFIX + key, []).append(row)
    return out


# The day this Creator was first linked here: saved once in meta.json and kept over relinks.
def linked_at(account_id: str) -> datetime:
    raw = (account_registry.load_meta(account_id, strict=True) or {}).get("created_at")
    try:
        at = datetime.fromisoformat(raw)
        if at.tzinfo is None:
            raise ValueError
    except (TypeError, ValueError):
        raise loyalfans_backend.APIError("no usable link time for this creator") from None
    return at.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)


def _judge(account_id: str, was: Booked | None, rows: list[dict[str, Any]],
           cutoff: datetime) -> Receipt | list[UnbookedReceipt | BookedOff]:
    got = parse(rows[0]) if len(rows) == 1 else "repeated" if rows else "vanished"
    if was is not None:
        if not isinstance(got, Receipt):
            return [BookedOff(was.at, "changed" if rows else "vanished", was[:2])]
        now = Booked(got.gross, got.net, got.kind, int(loyalfans_ids.fan_alias(account_id, got.fan_uid)), got.occurred_at)
        return [] if now == was else [BookedOff(was.at, "changed", was[:2], now.at, now[:2])]
    if isinstance(got, Receipt):
        return got if got.occurred_at >= cutoff else []
    dated = [(_utc(row.get("created_at")), row) for row in rows]
    return [UnbookedReceipt(at, got, _word(row.get("type")), _signed_cents(row.get("charge")))
            for at, row in dated if at is None or at >= cutoff]


def _spans(first: datetime, now: datetime) -> list[Span]:
    first_day, today = (at.replace(hour=0, minute=0, second=0, microsecond=0) for at in (first, now))
    recent = max(first_day, today - OVERLAP)
    spans, begin = [(recent, today + timedelta(days=2))], first_day
    while begin < recent:
        spans.insert(1, (begin, min(begin + PART, recent)))
        begin += PART
    return spans


def _within(spans: list[Span], at: datetime | None) -> bool:
    return at is not None and any(begin <= at < end for begin, end in spans)


async def _banked(account_id: str) -> dict[str, Booked]:
    async with get_session() as s:
        return {row[0]: Booked(*row[1:]) for row in (await s.execute(
            select(Transaction.provider_transaction_id, Transaction.amount_cents, Transaction.net_cents,
                   Transaction.kind, Transaction.fan_id, Transaction.occurred_at).where(
                Transaction.account_id == account_id,
                Transaction.provider_transaction_id.startswith(PREFIX, autoescape=True)))).all()}


def _log_seen(account_id: str, seen: dict[str, int]) -> None:
    if _last_seen.get(account_id, {}) != seen:
        _last_seen[account_id] = seen
        log.warning("loyalfans_revenue_unbooked_seen account=%s counts=%s", account_id, json.dumps(seen, sort_keys=True))


async def run_one_tick(account_id: str) -> TickResult:
    try:
        client = await asyncio.to_thread(loyalfans_backend.get_client, account_id)
    except FileNotFoundError:
        return TickResult(rows_inserted=0, error="no_session")
    now = datetime.utcnow()
    async with get_session() as s:
        marks = await s.get(TransactionScanHistory, account_id)
        last = marks.last_scan_at if marks is not None else None
    if last is not None and 0 <= (now - last).total_seconds() < MIN_SCAN_S and account_id not in _woken:
        return TickResult(rows_inserted=0)
    _woken.discard(account_id)
    _read_at[account_id] = time.monotonic()
    cutoff = await asyncio.to_thread(linked_at, account_id)
    full = last is None or time.monotonic() >= _full_due.get(account_id, float("-inf"))
    spans = _spans(cutoff, now)[:None if full else 1]
    held, before = await _banked(account_id), _uncounted.get(account_id, {})
    listed: dict[str, list[dict[str, Any]]] = {}
    answered: list[Span] = []
    for span in spans:
        try:
            part = await asyncio.to_thread(_statement, client, *span)
        except Exception as e:
            if span is spans[0]:
                raise
            log.warning("loyalfans_revenue_old_receipts_not_read account=%s from=%s error=%s",
                        account_id, span[0].date(), type(e).__name__)
            continue
        answered.append(span)
        for pid, rows in part.items():
            copies = listed.setdefault(pid, [])
            copies += [row for row in rows if row not in copies]
    there = {pid: {_utc(row.get("created_at")) for row in rows} for pid, rows in listed.items()}
    found = set().union(*there.values())
    known = {was.at for was in held.values()}.union(*(was.dates for was in before.values()))
    empty = {span[0] for span in answered
             if any(_within([span], at) for at in known) and not any(_within([span], at) for at in found)}
    ok = [span for span in answered if span[0] not in empty - _empty.get(account_id, set())]
    whole = full and ok == spans

    odd: dict[str, Odd] = {}
    fresh: list[Receipt] = []
    for pid in {**held, **before, **listed}:
        sale, was = held.get(pid), before.get(pid)
        dates = there.get(pid, set()) | (was.dates if was else set())
        if was and not whole and not all(_within(ok, at) for at in dates):
            odd[pid] = Odd(was.signs, dates)
            continue
        if pid not in listed and (sale is None or not _within(answered, sale.at)):
            continue
        got = _judge(account_id, sale, listed.get(pid, []), cutoff)
        if isinstance(got, Receipt):
            fresh.append(got)
        elif got:
            odd[pid] = Odd(got, there.get(pid, set()) | ({sale.at} if sale else set()))

    booked = await _book(account_id, fresh) if fresh else []
    signs = [sign for it in odd.values() for sign in it.signs]
    seen = Counter(sign.reason for sign in signs)
    if any(was.at < cutoff for was in held.values()):
        seen["link_time_moved"] = 1
    _log_seen(account_id, dict(seen))
    await mark_scanned(account_id, inserted=len(booked), full_at=now if whole else None,
                       full_failed=full and not whole, whole=whole, uncounted=signs)
    _uncounted[account_id] = odd
    _empty[account_id] = _empty.get(account_id, set()) - {span[0] for span in answered} | empty
    if full:
        _full_due[account_id] = time.monotonic() + (FULL_EVERY_S if whole else FULL_RETRY_S)
    from events import announce_transaction
    for sale, fan_id in booked:
        await announce_transaction(account_id, fan_id, occurred_at=sale.occurred_at, capped=True,
                                   kind=sale.kind, status="cleared", reason="insert")
    return TickResult(rows_inserted=len(booked))


async def _book(account_id: str, fresh: list[Receipt]) -> list[tuple[Receipt, int]]:
    from transaction_ingest import _bump_lifetime, ledger_txn

    aliased = [(sale, int(loyalfans_ids.fan_alias(account_id, sale.fan_uid))) for sale in fresh]
    booked = []
    async with ledger_txn("ledger-loyalfans") as s:
        for sale, fan_id in aliased:
            # Another process may have booked it since the read: only a row really inserted counts.
            added = await s.execute(insert(Transaction).values(
                account_id=account_id, fan_id=fan_id, kind=sale.kind, message_id=None, amount_cents=sale.gross,
                net_cents=sale.net, fee_cents=sale.gross - sale.net, currency=CURRENCY,
                occurred_at=sale.occurred_at, raw_json=sale.raw_json, provider_transaction_id=sale.provider_id,
                status="cleared", source="ledger", description=sale.description,
            ).on_conflict_do_nothing().returning(Transaction.id))
            if added.scalar() is None:
                continue
            await _bump_lifetime(s, account_id, fan_id, sale.gross)
            await s.flush()
            booked.append((sale, fan_id))
    for sale, fan_id in booked:
        log.info("loyalfans_revenue_booked account=%s fan=%s kind=%s cents=%d", account_id, fan_id, sale.kind, sale.gross)
    return booked


def read_soon(account_id: str) -> None:
    if account_id not in _soon:
        _soon[account_id] = asyncio.create_task(_read_soon(account_id))


async def _read_soon(account_id: str) -> None:
    import transaction_ingest

    try:
        ready = _read_at.get(account_id, float("-inf")) + SOON_GAP_S - time.monotonic()
        await asyncio.sleep(max(SOON_S, ready))
    finally:
        _soon.pop(account_id, None)
    try:
        if await transaction_ingest._is_paused(account_id):
            return
        _woken.add(account_id)
        await transaction_ingest.run_one_tick(account_id)
    except Exception as e:
        log.warning("loyalfans_revenue_early_read_failed account=%s error=%s", account_id, type(e).__name__)
