from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from db.engine import get_session
from db.models import TransactionScanHistory


class TickResult(NamedTuple):
    rows_inserted: int
    error: str | None = None
    rows_patched: int = 0


async def mark_scanned(account_id: str, *, inserted: int, full_at: datetime | None = None) -> None:
    # Don't clear paused_until here: that disabled the failure backoff; an expiring backoff clears it, as on OF.
    async with get_session() as s:
        row = await s.get(TransactionScanHistory, account_id)
        if row is None:
            row = TransactionScanHistory(account_id=account_id)
            s.add(row)
        row.last_scan_at = datetime.utcnow()
        if full_at is not None:
            row.last_full_at = full_at
        row.fully_backfilled = False
        row.current_status = "ok"
        row.consecutive_failures = 0
        row.last_error = None
        row.rows_inserted_total = (row.rows_inserted_total or 0) + inserted
        row.updated_at = datetime.utcnow()
