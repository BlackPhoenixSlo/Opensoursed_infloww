from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, NamedTuple

from sqlalchemy import func, select, update

import privacy_backend
from attribution_backfill import REVERSED_STATUSES
from db.engine import get_session
from db.models import Transaction, TransactionScanHistory
from revenue_tick import TickResult, mark_scanned

log = logging.getLogger("of-relay.privacy_revenue")

KINDS = {"Chat": "ppv_message", "Mimo": "tip", "Assinatura": "subscription"}
PROVEN_SYMBOLS = {"EUR": "€"}
BANKABLE_CURRENCIES = frozenset({"USD", "EUR"})
BRT_BEHIND_UTC = timedelta(hours=3)
HOLD_DAYS = 14
LOOKBACK = timedelta(days=30)
PENDING_ANCHOR = LOOKBACK + timedelta(days=HOLD_DAYS + 7)
MAX_LOOKBACK = timedelta(days=90)
OUTAGE_OVERLAP = timedelta(days=1)
FULL_EVERY = timedelta(days=1)
PAGE_SIZE = 20
MAX_PAGES = 500
MAX_CENTS = 2**31 - 1
MIN_SCAN_S = 300
WALK_GAP_S = 3600
REVERSALS = {"REVERSED": "refunded", "TO_REFUND": "refund_pending"}
CHARGEBACK = "chargedback"
_STATUS_RANK = {"pending": 0, "cleared": 1, "refund_pending": 2, "refunded": 3, CHARGEBACK: 3}
_QUIET = ("_unbanked", "_not_banked")
_ISO = re.compile(r"[A-Z]{3}")
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,7})?")

_last_seen: dict[str, dict[str, int]] = {}
_last_walk: dict[str, float] = {}
_held: dict[str, list[tuple[datetime | None, str]]] = {}


class Sale(NamedTuple):
    provider_id: str
    buyer: str
    kind: str
    amount_cents: int
    net_cents: int
    currency: str
    occurred_at: datetime
    status: str
    cleared_at: datetime | None
    raw_json: str


def _utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not _STAMP.fullmatch(raw):
        return None
    try:
        return datetime.fromisoformat(raw) + BRT_BEHIND_UTC
    except (ValueError, OverflowError):
        return None


def _minor(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    try:
        d = Decimal(str(raw))
    except (ArithmeticError, TypeError, ValueError):
        return None
    if not d.is_finite() or d <= 0:
        return None
    _, digits, exp = d.as_tuple()
    if exp + len(digits) - len("".join(map(str, digits)).rstrip("0")) < -2:
        return None
    cents = d * 100
    return int(cents) if cents <= MAX_CENTS else None


def window(now: datetime, last_scan_at: datetime | None,
           oldest_pending: datetime | None, *, newest: datetime | None = None) -> tuple[str, str, bool]:
    start = now - LOOKBACK
    if newest is None:
        start = min([start, *(t - OUTAGE_OVERLAP for t in (last_scan_at, oldest_pending) if t is not None)])
    else:
        start = max(start, min(now, last_scan_at or now, newest) - OUTAGE_OVERLAP)
    clamped = start < now - MAX_LOOKBACK
    start = max(start, now - MAX_LOOKBACK)
    first_day = (start - BRT_BEHIND_UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    last_day = (now - BRT_BEHIND_UTC).replace(hour=23, minute=59, second=59, microsecond=0)
    return first_day.isoformat(), last_day.isoformat(), clamped


def _proven_code(currency: tuple[str | None, str | None], row: dict) -> str | None:
    code, symbol = currency
    proven = PROVEN_SYMBOLS.get(code) if isinstance(code, str) and _ISO.fullmatch(code) else None
    if proven is None or symbol != proven or row.get("currencySymbol") != proven:
        return None
    return code


def parse_sale(row: Any, currency: tuple[str | None, str | None]) -> Sale | str:
    if not isinstance(row, dict):
        return "malformed"
    situation = row.get("situation")
    if row.get("isChargeBack") is True:
        reversal, label = CHARGEBACK, "chargeback"
    elif situation in REVERSALS:
        reversal, label = REVERSALS[situation], situation
    elif situation != "CONFIRMED":
        return "unknown_situation"
    else:
        reversal = label = None
    if not isinstance(row.get("type"), str):
        return label or "malformed"
    kind = KINDS.get(row["type"])
    if kind is None:
        return label or "unknown_type_unbanked"
    if reversal is None and row.get("isChargeBack") is not False:
        return "malformed"
    code = _proven_code(currency, row)
    if code is None:
        return "unproven_currency"
    if code not in BANKABLE_CURRENCIES:
        return f"{code}_not_banked"
    released = row.get("released")
    amount, net = _minor(row.get("saleValue")), _minor(row.get("commissionValue"))
    occurred_at = _utc(row.get("chargeDate"))
    cleared_at = _utc(row.get("releasedDate")) if released is True else None
    if (type(released) is not bool or amount is None or net is None or net > amount or occurred_at is None
            or (released and cleared_at is None)):
        return "malformed"
    key = f"{occurred_at.isoformat(timespec='milliseconds')}|{row['type']}|{amount}"
    return Sale(
        provider_id="pv:" + hashlib.sha256(key.encode()).hexdigest()[:40],
        buyer=row["buyerName"] if isinstance(row.get("buyerName"), str) else "",
        kind=kind,
        amount_cents=amount,
        net_cents=net,
        currency=code,
        occurred_at=occurred_at,
        status=reversal or ("cleared" if released else "pending"),
        cleared_at=cleared_at,
        raw_json=json.dumps(row, default=str)[:32 * 1024],
    )


def _reversed(row: Any) -> bool:
    return isinstance(row, dict) and (row.get("isChargeBack") is True or row.get("situation") in tuple(REVERSALS))


def _moves(held: str, seen: str) -> bool:
    return _STATUS_RANK[seen] > _STATUS_RANK.get(held, -1)


def _statement(client: Any, start: str, end: str) -> tuple[list, Any, int]:
    body = client.sales_statement(0, PAGE_SIZE, start, end)
    total = body.get("total")
    if type(total) is not int or total < 0:
        return body["items"], total, 0
    pages = -(-total // PAGE_SIZE)
    if pages > MAX_PAGES:
        return [], total, pages
    items = list(body["items"])
    for page in range(1, pages):
        if len(items) != page * PAGE_SIZE:
            break
        nxt = client.sales_statement(page, PAGE_SIZE, start, end)
        if nxt.get("total") != total:
            return items, None, pages
        items.extend(nxt["items"])
    return items, total, pages


async def _read(account_id: str, fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        log.warning("privacy_revenue_feed_failed account=%s error=%s status=%s",
                    account_id, type(exc).__name__, status)
        if isinstance(exc, privacy_backend.APIError):
            bare = privacy_backend.APIError(f"status={status}", status_code=status)
            bare.of_client = exc.of_client
            raise bare from None
        raise privacy_backend.APIError(f"error={type(exc).__name__}") from None


async def _scan_marks(account_id: str) -> tuple[datetime | None, datetime | None]:
    async with get_session() as s:
        row = await s.get(TransactionScanHistory, account_id)
        return (row.last_scan_at, row.last_full_at) if row is not None else (None, None)


async def _newest_sale(account_id: str) -> datetime | None:
    async with get_session() as s:
        return await s.scalar(select(func.max(Transaction.occurred_at)).where(
            Transaction.account_id == account_id, Transaction.provider_transaction_id.like("pv:%")))


async def _pending_marks(account_id: str, now: datetime) -> tuple[datetime | None, int]:
    pending = (Transaction.account_id == account_id, Transaction.status.in_(("pending", "refund_pending")),
               Transaction.provider_transaction_id.like("pv:%"))
    bound = now - PENDING_ANCHOR
    async with get_session() as s:
        oldest = (await s.execute(
            select(func.min(Transaction.occurred_at)).where(*pending, Transaction.occurred_at >= bound))).scalar()
        stranded = (await s.execute(
            select(func.count()).where(*pending, Transaction.occurred_at < bound))).scalar() or 0
        return oldest, stranded


async def _banked_codes(account_id: str) -> set[str]:
    async with get_session() as s:
        return set((await s.execute(
            select(Transaction.currency).where(Transaction.account_id == account_id).distinct())).scalars())


async def _known(account_id: str, sales: list[Sale]) -> dict[str, tuple[str, int | None]]:
    async with get_session() as s:
        return {pid: (status, fan_id) for pid, status, fan_id in (await s.execute(
            select(Transaction.provider_transaction_id, Transaction.status, Transaction.fan_id).where(
                Transaction.account_id == account_id,
                Transaction.provider_transaction_id.in_([x.provider_id for x in sales]),
            )
        )).all()}


def _log_seen(account_id: str, seen: dict[str, int]) -> None:
    if _last_seen.get(account_id, {}) == seen:
        return
    _last_seen[account_id] = seen
    level = logging.WARNING if any(not k.endswith(_QUIET) for k in seen) else logging.INFO
    log.log(level, "privacy_revenue_unbanked_seen account=%s counts=%s",
            account_id, json.dumps(seen, sort_keys=True))


async def _mark(account_id: str, full_at: datetime | None, uncounted: list[tuple[datetime | None, str]],
                inserted: int = 0) -> None:
    await mark_scanned(account_id, inserted=inserted, full_at=full_at,
                       uncounted=Counter(reason for _, reason in uncounted))
    _held[account_id] = uncounted


async def run_one_tick(account_id: str) -> TickResult:
    try:
        client = await asyncio.to_thread(privacy_backend.get_client, account_id)
    except FileNotFoundError:
        return TickResult(rows_inserted=0, error="no_session")
    now = datetime.utcnow()
    last, last_full = await _scan_marks(account_id)
    if last is not None and 0 <= (now - last).total_seconds() < MIN_SCAN_S:
        return TickResult(rows_inserted=0)
    full = (account_id not in _held or last is None or last_full is None
            or not timedelta(0) <= now - last_full < FULL_EVERY)
    newest = None if full else (await _newest_sale(account_id) or last)
    oldest_pending, stranded = await _pending_marks(account_id, now)
    start, end, clamped = window(now, last, oldest_pending, newest=newest)
    items, total, pages = await _read(account_id, _statement, client, start, end)
    if pages > MAX_PAGES:
        log.warning("privacy_revenue_page_cap account=%s total=%d pages=%d cap=%d",
                    account_id, total, pages, MAX_PAGES)
        raise privacy_backend.APIError(f"sales statement: {pages} pages over the {MAX_PAGES} page cap")
    if type(total) is not int or len(items) != total:
        log.warning("privacy_revenue_statement_incomplete account=%s got=%d total_ok=%s",
                    account_id, len(items), type(total) is int)
        raise privacy_backend.APIError("statement incomplete")
    currency = await _read(account_id, client.sales_currency, start, end) if items else (None, None)

    seen: dict[str, int] = {}
    if stranded:
        seen["stranded_pending"] = stranded
    if clamped:
        seen["window_clamped"] = 1
    uncounted: list[tuple[datetime | None, str]] = []
    sales: list[Sale] = []
    for row in items:
        try:
            parsed = parse_sale(row, currency)
        except Exception:
            parsed = "malformed"
        if isinstance(parsed, Sale):
            sales.append(parsed)
        else:
            seen[parsed] = seen.get(parsed, 0) + 1
            if not _reversed(row):
                unproven = parsed == "unproven_currency" or parsed.endswith("_not_banked")
                charged = _utc(row.get("chargeDate")) if isinstance(row, dict) else None
                uncounted.append((charged, "unproven_currency" if unproven else "unreadable"))
    # A second currency on one Creator would leave it out of every money sum (tx_rollup.ledger), so hold it unbanked.
    codes = await _banked_codes(account_id) if sales else set()
    kept: list[Sale] = []
    for sale in sales:
        if codes and sale.currency not in codes:
            seen["currency_conflict"] = seen.get("currency_conflict", 0) + 1
            if sale.status not in REVERSED_STATUSES:
                uncounted.append((sale.occurred_at, "unproven_currency"))
            continue
        codes.add(sale.currency)
        kept.append(sale)
    sales = kept
    if not full:
        since = _utc(start)
        held_rows = _held[account_id]
        undated = max(([x for x in rows if x[0] is None] for rows in (held_rows, uncounted)), key=len)
        uncounted = [x for x in held_rows if x[0] is not None and x[0] < since] + [
            x for x in uncounted if x[0] is not None] + undated
    if not sales:
        _log_seen(account_id, seen)
        await _mark(account_id, now if full else None, uncounted)
        return TickResult(rows_inserted=0)

    known = await _known(account_id, sales)
    buyers: dict[str, int] = {}
    fresh = any(x.provider_id not in known for x in sales)
    repair = any(x.provider_id in known and known[x.provider_id][1] is None and x.buyer for x in sales)
    if fresh or (repair and time.monotonic() - _last_walk.get(account_id, float("-inf")) >= WALK_GAP_S):
        _last_walk[account_id] = time.monotonic()
        try:
            buyers = await asyncio.to_thread(client.room_buyers)
        except Exception as exc:
            log.warning("privacy_revenue_room_walk_failed account=%s error=%s", account_id, type(exc).__name__)

    inserted = 0
    banked: list[tuple[Sale, int | None]] = []
    flipped: list[tuple[Sale, int | None]] = []
    async with get_session() as s:
        for sale in sales:
            held = known.get(sale.provider_id)
            if held is not None:
                status, fan_id = held
                values: dict[str, Any] = {}
                if _moves(status, sale.status):
                    values["status"] = sale.status
                    if sale.status == "cleared":
                        values["cleared_at"] = sale.cleared_at
                elif status in REVERSED_STATUSES and sale.status not in REVERSED_STATUSES:
                    seen["reversal_reverted"] = seen.get("reversal_reverted", 0) + 1
                if fan_id is None and sale.buyer in buyers:
                    fan_id = values["fan_id"] = buyers[sale.buyer]
                if values:
                    await s.execute(update(Transaction).where(
                        Transaction.account_id == account_id,
                        Transaction.provider_transaction_id == sale.provider_id,
                    ).values(**values))
                    known[sale.provider_id] = (values.get("status", status), fan_id)
                if "status" in values:
                    flipped.append((sale, fan_id))
                    log.info("privacy_revenue_status account=%s id=%s from=%s to=%s",
                             account_id, sale.provider_id, status, sale.status)
                continue
            fan_id = buyers.get(sale.buyer)
            s.add(Transaction(
                account_id=account_id,
                fan_id=fan_id,
                kind=sale.kind,
                message_id=None,
                amount_cents=sale.amount_cents,
                currency=sale.currency,
                occurred_at=sale.occurred_at,
                raw_json=sale.raw_json,
                provider_transaction_id=sale.provider_id,
                status=sale.status,
                cleared_at=sale.cleared_at,
                payout_pending_days=HOLD_DAYS,
                net_cents=sale.net_cents,
                fee_cents=sale.amount_cents - sale.net_cents,
                source="ledger",
                description=f"privacy.com.br {sale.kind}",
            ))
            known[sale.provider_id] = (sale.status, fan_id)
            inserted += 1
            banked.append((sale, fan_id))
            log.info("privacy_revenue_banked account=%s fan=%s kind=%s cents=%d currency=%s status=%s id=%s",
                     account_id, fan_id, sale.kind, sale.amount_cents, sale.currency, sale.status, sale.provider_id)

    _log_seen(account_id, seen)
    await _mark(account_id, now if full else None, uncounted, inserted=inserted)
    await _announce(account_id, banked, reason="insert", capped=True)
    await _announce(account_id, flipped, reason="status_flip", capped=False)
    return TickResult(rows_inserted=inserted)


async def _announce(account_id: str, sales: list[tuple[Sale, int | None]], *, reason: str, capped: bool) -> None:
    from events import announce_transaction
    for sale, fan_id in sales:
        if fan_id is not None:
            await announce_transaction(
                account_id, fan_id, occurred_at=sale.occurred_at, capped=capped,
                kind=sale.kind, status=sale.status, reason=reason)
