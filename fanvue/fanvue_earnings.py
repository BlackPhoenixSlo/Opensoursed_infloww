from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import sqlalchemy as sa

from attribution_backfill import TRACKED_STATUSES
from db.models import Transaction
from fanvue_chats import _NOT_BUILT_WHY, PAGE_MAX
import fanvue_ids
from fanvue_client import FanvueAPIError, FanvueBadRequest, FanvueBlocked, FanvueUnsupported
from transaction_ingest_decide import KIND_CATALOG

SERIES = ("subscribes", "tips", "chat_messages", "post")
_KIND_SERIES = {"subscription": "subscribes", "rebill": "subscribes", "tip": "tips", "ppv_message": "chat_messages",
                "ppv_post": "post"}
_DAY = timedelta(days=1)
_T = Transaction.__table__
_engine: sa.Engine | None = None
EARNINGS_PATH = "/v1/insights/earnings"
_DESCRIBED = {kind: prefix for prefix, kind in KIND_CATALOG}
_LACK_WHY = "lifts with its own ticket once proven on the sandbox Creator"


def _db() -> sa.Engine:
    global _engine
    if _engine is None:
        from db.engine import null_pool_sync_engine

        _engine = null_pool_sync_engine()
    return _engine


def series(kind: str) -> str | None:
    return "tips" if kind.startswith("tip_") else _KIND_SERIES.get(kind)


def _at(text: str) -> datetime:
    d = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def window(start: str | None, inclusive_end: str | None) -> tuple[datetime | None, datetime | None]:
    hi = None
    if inclusive_end:
        hi = _at(inclusive_end) + (_DAY if len(inclusive_end.strip()) == 10 else timedelta(seconds=1))
    return (_at(start) if start else None), hi


def day_sums(account_id: str, lo: datetime | None, hi: datetime | None) -> list[tuple[str, str, int, int, int]]:
    day = sa.func.date(_T.c.occurred_at)
    q = (sa.select(day, _T.c.kind, sa.func.sum(_T.c.amount_cents), sa.func.sum(sa.func.coalesce(_T.c.net_cents, 0)),
                   sa.func.count())
         .where(_T.c.account_id == account_id, _T.c.status.in_(TRACKED_STATUSES))
         .group_by(day, _T.c.kind))
    if lo is not None:
        q = q.where(_T.c.occurred_at >= lo)
    if hi is not None:
        q = q.where(_T.c.occurred_at < hi)
    with _db().connect() as con:
        return [(str(d)[:10], k, int(g or 0), int(n or 0), int(c)) for d, k, g, n, c in con.execute(q)]


def _days(cells: list[tuple], lo: datetime | None, hi: datetime | None) -> list[str]:
    if lo is None or hi is None:
        return sorted({c[0] for c in cells})
    d, out = lo.replace(hour=0, minute=0, second=0, microsecond=0), []
    while d < hi:
        out.append(d.strftime("%Y-%m-%d"))
        d += _DAY
    return out


def chart(cells: list[tuple], lo: datetime | None, hi: datetime | None) -> dict:
    days = _days(cells, lo, hi)

    def one(mine: list[tuple]) -> dict:
        net, n = dict.fromkeys(days, 0), dict.fromkeys(days, 0)
        for d, _k, _g, cents, count in mine:
            net[d] = net.get(d, 0) + cents
            n[d] = n.get(d, 0) + count
        return {"chartAmount": [{"date": f"{d}T00:00:00.000Z", "count": net[d] / 100} for d in days],
                "chartCount": [{"date": f"{d}T00:00:00.000Z", "count": n[d]} for d in days],
                "total": sum(c[3] for c in mine) / 100, "gross": sum(c[2] for c in mine) / 100, "delta": None}

    return {"total": one(cells), **{key: one([c for c in cells if series(c[1]) == key]) for key in SERIES}}


def _epoch(day: str) -> int:
    return int(datetime(int(day[:4]), int(day[5:7]), int(day[8:10]), tzinfo=timezone.utc).timestamp())


def _money(mine: list[tuple]) -> dict:
    return {"total_gross": sum(c[2] for c in mine) / 100, "total_net": sum(c[3] for c in mine) / 100}


def _by_month(cells: list[tuple]) -> dict[str, list[tuple]]:
    months: dict[str, list[tuple]] = {}
    for c in cells:
        months.setdefault(c[0][:7], []).append(c)
    return dict(sorted(months.items()))


def _month_items(mine: list[tuple]) -> list[dict]:
    days: dict[str, list[int]] = {}
    for d, _k, gross, net, _n in mine:
        g = days.setdefault(d, [0, 0])
        g[0] += gross
        g[1] += net
    return [{"time": _epoch(d), "gross": g / 100, "net": n / 100} for d, (g, n) in sorted(days.items())]


def payout_stats(cells: list[tuple]) -> dict:
    def month(mine: list[tuple]) -> dict:
        out = _money(mine)
        for key in SERIES:
            if items := _month_items([c for c in mine if series(c[1]) == key]):
                out[key] = items
        return out

    return {"list": {"total": {"all": _money(cells), **{k: _money([c for c in cells if series(c[1]) == k])
                                                        for k in SERIES}},
                     "months": {str(_epoch(f"{m}-01")): month(v) for m, v in _by_month(cells).items()}}}


def monthly_totals(cells: list[tuple]) -> dict:
    return {"monthlyTotal": [{"date": f"{m}-01T00:00:00.000Z", "net": sum(c[3] for c in v) / 100,
                              "gross": sum(c[2] for c in v) / 100} for m, v in _by_month(cells).items()]}


def _checked(path: str, start: str | None, end: str | None) -> tuple[datetime | None, datetime | None]:
    try:
        return window(start, end)
    except ValueError:
        raise FanvueBadRequest(path, "start and end must be ISO dates") from None


def _aware(d: datetime | None) -> datetime | None:
    return None if d is None else d.replace(tzinfo=timezone.utc)


def _span(lo: datetime | None, hi: datetime | None) -> dict[str, str]:
    return {k: d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"
            for k, d in (("startDate", lo), ("endDate", hi)) if d is not None}


class EarningsMixin:
    _account_id: str
    LACK_GATED = {"transactions": "PURCHASE_LINKAGE", "referrals_chart": "REFERRALS"}

    def _refuse_if_lacking(self, method: str) -> None:
        import platforms

        lack = platforms.Lack[self.LACK_GATED[method]]
        if platforms.lack_refusal(self._account_id, lack):
            raise FanvueUnsupported(lack.value.lower(), _LACK_WHY)

    def transactions(self, *, limit: int = 20, offset: int = 0, type: str | None = None, start: str | None = None,
                     end: str | None = None, start_date: str | None = None, marker: str | None = None,
                     tips_source: str | None = None, **_ignored: Any) -> dict:
        self._refuse_if_lacking("transactions")
        if offset or type is not None or start_date is not None or marker is not None or tips_source is not None:
            raise FanvueBlocked("transactions", _NOT_BUILT_WHY)
        import fanvue_revenue

        lo, hi = _checked(EARNINGS_PATH, start, end)
        feed = self.earnings(start=_aware(lo), end=_aware(hi))
        sales = fanvue_revenue.banked(feed["rows"])
        return {"list": [self._purchase(sale, row) for sale, row in sales[:limit]],
                "hasMore": len(sales) > limit or feed["next_cursor"] is not None}

    def _purchase(self, sale: Any, row: dict) -> dict:
        u = row["user"]
        name = u.get("nickname") or u.get("displayName") or u.get("handle")
        return {"id": sale.order_id, "amount": sale.gross / 100, "net": sale.net / 100,
                "fee": (sale.gross - sale.net) / 100, "createdAt": sale.occurred_at.isoformat(timespec="seconds")
                + "+00:00", "currency": row.get("currency"), "description": _DESCRIBED[sale.kind] + (name or ""),
                "status": "done" if sale.status == "cleared" else "loading",
                "user": {"id": fanvue_ids.to_alias(self._account_id, "fan", sale.buyer), "name": name, "username": u.get("handle")}}

    def referrals_chart(self, *, start: str | None = None, end: str | None = None, **_ignored: Any) -> dict:
        self._refuse_if_lacking("referrals_chart")
        lo, hi = _checked(EARNINGS_PATH, start, end)
        rows = self._walk(EARNINGS_PATH, {"size": PAGE_MAX, "source": "referral", **_span(lo, hi)},
                          lambda r: not isinstance(r, dict) or r.get("source") == "referral")
        cells, seen = [], set()
        for r in rows:
            try:
                if not isinstance(r, dict) or type(r.get("gross")) is not int:
                    raise ValueError
                if (oid := r.get("transactionOrderId")) is not None and oid in seen:
                    continue
                seen.add(oid)
                cells.append((_at(r["date"]).strftime("%Y-%m-%d"), "referral", r["gross"], r["gross"], 1))
            except (ValueError, TypeError, AttributeError, KeyError):
                raise self._tag(FanvueAPIError("GET", EARNINGS_PATH, 200, "malformed")) from None
        got = chart(cells, lo, hi)["total"]
        return {"total": got["total"], "delta": None, "chartAmount": got["chartAmount"],
                "chartCount": got["chartCount"]}

    def earnings_chart(self, *, start: str | None = None, end: str | None = None, filter: list[str] | None = None,
                       monthly_total: bool = False, **_ignored: Any) -> dict:
        if monthly_total:
            return monthly_totals(day_sums(self._account_id, None, None))
        lo, hi = window(start, end)
        return chart(day_sums(self._account_id, lo, hi), lo, hi)

    def earning_stats(self, *, by: str = "day", start_date: str | None = None, end_date: str | None = None,
                      **_ignored: Any) -> dict:
        lo, hi = window(start_date, end_date)
        return payout_stats(day_sums(self._account_id, lo, hi))
