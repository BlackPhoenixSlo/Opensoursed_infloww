from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import fanvue_ids
from fanvue_client import FanvueUnsupported
from of_client import PRE_DISPATCH, OFDispatchRefused

PROMOS = "/v1/creators/{creator}/promotions"
GROUPS = {frozenset({"all"}): "new_subscribers", frozenset({"expired"}): "expired_subscribers",
          frozenset({"all", "expired"}): "all"}
TRIAL_DAYS_MAX = 30
DISCOUNT_DAYS = 30
USAGES_MAX = 1000


def _refuse(why: str) -> FanvueUnsupported:
    return FanvueUnsupported("promotion_type", why)


def promo_body(*, subscribe_counts: int, subscribe_days: int = DISCOUNT_DAYS, discount: int | None = None,
               message: str = "", type: str | list[str] = "all", finish_days: int | None = None,
               now: datetime | None = None, **_ignored: Any) -> dict[str, Any]:
    group = GROUPS.get(frozenset([type] if isinstance(type, str) else type or ()))
    if group is None:
        raise _refuse(f"Fanvue has no promotion for audience {type!r}")
    if discount is None:
        raise ValueError("create_promo requires discount (integer percent 1-100)")
    pct, days, cap = max(1, min(int(discount), 100)), int(subscribe_days), int(subscribe_counts)
    body: dict[str, Any] = {"availableToGroup": group, "notifyFans": False}
    if pct == 100:
        if not 1 <= days <= TRIAL_DAYS_MAX:
            raise _refuse(f"a Fanvue free trial runs 1-{TRIAL_DAYS_MAX} days, not {days}")
        body |= {"freeTrial": True, "freeTrialDays": days}
    elif days != DISCOUNT_DAYS:
        raise _refuse(f"a Fanvue discount covers the first month only, not {days} days")
    else:
        body["discountPercent"] = pct
    if cap > USAGES_MAX:
        raise _refuse(f"a Fanvue promotion caps at {USAGES_MAX} claims, not {cap}")
    if cap > 0:
        body["maxUsages"] = cap
    if finish_days and int(finish_days) > 0:
        ends = (now or datetime.now(timezone.utc)) + timedelta(days=int(finish_days))
        body["endsAt"] = ends.isoformat().replace("+00:00", "Z")
    if message:
        body["message"] = message
    return body


class PromosMixin:

    def create_promo(self, *, type: str | list[str] = "all", **terms: Any) -> dict:
        self._refuse_if_lacking("create_promo")
        body = promo_body(type=type, **terms)
        check = PRE_DISPATCH.get()

        def last_check() -> None:
            if check is not None and (why := check()):
                raise OFDispatchRefused(why)
        made = self._own(PROMOS, "POST", json=body, before_attempt=last_check)
        return self._promo(made, type)

    def _promo(self, p: dict, type: str | list[str]) -> dict:
        return {"id": fanvue_ids.to_alias(self._account_id, "promotion", p["uuid"]),
                "subscribeCounts": p.get("maxUsages") or 0, "subscribeDays": p.get("freeTrialDays") or DISCOUNT_DAYS,
                "message": p.get("message") or "", "type": type, "createdAt": p.get("createdAt"),
                "finishedAt": None, "isFinished": False, "canClaim": True, "claimsCount": p.get("usedCount") or 0}
