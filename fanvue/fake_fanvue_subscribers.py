from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from fake_fanvue_base import _Response, iso, q_size

if TYPE_CHECKING:
    from fake_fanvue import _Creator

_ROW_KEYS = ("uuid", "handle", "displayName", "nickname", "isTopSpender", "avatarUrl", "registeredAt")
_QUERY = {"sortField", "sortDirection", "startDate", "endDate", "cursor", "size"}


class SubscribersFakeMixin:

    def subscribe(self, creator: str, fan: str, start: datetime, end: datetime | None, *, auto_renew: bool = True,
                  status: str = "active", price_cents: int = 999) -> None:
        c = self.creators[creator]
        first = (c.subscriptions.get(fan) or {}).get("firstSubscribedAt") or iso(start)
        c.subscriptions[fan] = {"lapsed": False, "firstSubscribedAt": first, "subscription": {
            "status": status, "price": price_cents, "amountPaid": price_cents, "intervalMonths": 1,
            "currentPeriodStart": iso(start), "currentPeriodEnd": iso(end) if end else None,
            "autoRenewalEnabled": auto_renew}}

    def renew(self, creator: str, fan: str, start: datetime, end: datetime) -> None:
        sub = self.creators[creator].subscriptions[fan]["subscription"]
        sub["currentPeriodStart"], sub["currentPeriodEnd"] = iso(start), iso(end)

    def set_auto_renew(self, creator: str, fan: str, on: bool) -> None:
        sub = self.creators[creator].subscriptions[fan]["subscription"]
        sub["autoRenewalEnabled"], sub["status"] = on, "active" if on else "cancelled"

    def lapse(self, creator: str, fan: str) -> None:
        self.creators[creator].subscriptions[fan]["lapsed"] = True

    def _subscribers(self, c: _Creator, q: dict[str, Any]) -> _Response:
        if set(q) - _QUERY or q.get("sortField", "subscribedAt") != "subscribedAt":
            return self._unmodelled("GET", "/v1/subscribers?" + ",".join(sorted(q)))
        rows = [{**{k: c.fans[f].get(k) for k in _ROW_KEYS}, "subscription": s["subscription"] and dict(s["subscription"]),
                 "firstSubscribedAt": s["firstSubscribedAt"]}
                for f, s in c.subscriptions.items() if not s["lapsed"]]
        return self._cursor_page(rows, q_size(q), q, key=lambda r: (r["subscription"] or {}).get("currentPeriodStart") or "")
