from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Callable, NamedTuple, Sequence

from db.engine import get_session
from db.models import TransactionScanHistory
from isotime import iso_z


class UnbookedReceipt(NamedTuple):
    at: datetime | None
    reason: str
    type: str | None = None
    cents: int | None = None

    @property
    def dates(self) -> tuple[datetime | None, ...]:
        return (self.at,)


class BookedOff(NamedTuple):
    at: datetime
    reason: str
    booked: tuple[int, int]
    listed_at: datetime | None = None
    listed: tuple[int, int] = (0, 0)

    @property
    def dates(self) -> tuple[datetime | None, ...]:
        return (self.at, self.listed_at or self.at)

    def off_by(self, inside: Callable[[datetime | None], bool]) -> tuple[int, int]:
        counted = self.booked if inside(self.at) else (0, 0)
        real = self.listed if self.listed_at and inside(self.listed_at) else (0, 0)
        gaps = [c - r for c, r in zip(counted, real)]
        return max(0, *gaps), -min(0, *gaps)


Uncounted = Sequence[UnbookedReceipt | BookedOff]
_uncounted: dict[str, tuple[datetime, Uncounted]] = {}
_whole: set[str] = set()


class TickResult(NamedTuple):
    rows_inserted: int
    error: str | None = None
    rows_patched: int = 0


def uncounted_sales(account_id: str, start: datetime | None = None,
                    end: datetime | None = None) -> dict[str, Any] | None:
    import platforms

    platform = platforms.for_account(account_id)
    if not platform.reports_uncounted_sales:
        return None
    unchecked = {"unchecked": True} if platform.reads_history_in_parts and account_id not in _whole else {}
    if (last := _uncounted.get(account_id)) is None:
        return {"state": "not_read_yet", "as_of": None, "events": None, "reasons": {}, **unchecked}
    at, rows = last

    def inside(day: datetime | None) -> bool:
        return (end is None or end >= at) if day is None else (start is None or day >= start) and (end is None or day <= end)

    rows = [r for r in rows if any(map(inside, r.dates))]
    off = [r.off_by(inside) for r in rows if isinstance(r, BookedOff)]
    reasons = Counter(r.reason for r in rows if not isinstance(r, BookedOff))
    out = {"state": "read", "as_of": iso_z(at), "events": sum(reasons.values()), "reasons": dict(reasons),
           **unchecked}
    if receipts := _by_type([r for r in rows if isinstance(r, UnbookedReceipt) and r.type is not None]):
        out["receipts"] = receipts
    if off:
        out["booked_off"] = {"events": len(off), "high_cents": sum(high for high, _ in off),
                             "low_cents": sum(low for _, low in off)}
    return out


def _by_type(rows: list[UnbookedReceipt]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, bool, bool], list[int | None]] = {}
    for r in rows:
        groups.setdefault((r.type, r.cents is None, (r.cents or 0) < 0), []).append(r.cents)
    return [{"type": kind, "events": len(cents), "cents": None if unknown else sum(cents)}
            for (kind, unknown, _), cents in sorted(groups.items())]


def carry_uncounted(before: Sequence[UnbookedReceipt], fresh: Sequence[UnbookedReceipt],
                    since: datetime) -> list[UnbookedReceipt]:
    undated = max(([x for x in rows if x.at is None] for rows in (before, fresh)), key=len)
    return [x for x in before if x.at is not None and x.at < since] + [x for x in fresh if x.at is not None] + undated


async def mark_scanned(account_id: str, *, inserted: int, full_at: datetime | None = None,
                       full_failed: bool = False, whole: bool = False, uncounted: Uncounted | None = None) -> None:
    # Don't clear paused_until here: that disabled the failure backoff; an expiring backoff clears it, as on OF.
    async with get_session() as s:
        row = await s.get(TransactionScanHistory, account_id)
        if row is None:
            row = TransactionScanHistory(account_id=account_id)
            s.add(row)
        row.last_scan_at = datetime.utcnow()
        if full_at is not None:
            row.last_full_at, row.full_walk_failures = full_at, 0
        elif full_failed:
            row.full_walk_failures = (row.full_walk_failures or 0) + 1
        row.fully_backfilled = False
        row.current_status = "ok"
        row.consecutive_failures = 0
        row.last_error = None
        row.rows_inserted_total = (row.rows_inserted_total or 0) + inserted
        row.updated_at = datetime.utcnow()
    if whole:
        _whole.add(account_id)
    elif full_failed:
        _whole.discard(account_id)
    if uncounted is not None:
        _uncounted[account_id] = (datetime.utcnow(), list(uncounted))
