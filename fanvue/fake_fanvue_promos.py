from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fake_fanvue_base import _Response

GROUPS = frozenset({"new_subscribers", "expired_subscribers", "all", "followers"})
_KEYS = frozenset({"discountPercent", "freeTrial", "freeTrialDays", "availableToGroup", "maxUsages", "endsAt",
                   "message", "notifyFans"})


def _int_in(v: Any, lo: int, hi: int) -> bool:
    return type(v) is int and lo <= v <= hi


def _valid(b: dict) -> bool:
    trial = b.get("freeTrial") is True
    terms = (_int_in(b.get("freeTrialDays"), 1, 30) and "discountPercent" not in b) if trial else \
        (_int_in(b.get("discountPercent"), 1, 100) and "freeTrialDays" not in b)
    ends = b.get("endsAt")
    return (set(b) <= _KEYS and b.get("availableToGroup") in GROUPS and terms
            and ("maxUsages" not in b or _int_in(b["maxUsages"], 1, 1000))
            and (ends is None or isinstance(ends, str) and datetime.fromisoformat(ends.replace("Z", "+00:00"))
                 > datetime.now(timezone.utc))
            and isinstance(b.get("message", ""), str) and isinstance(b.get("notifyFans", False), bool))


class PromosFakeMixin:

    def _promos_route(self, c: Any, method: str, path: str, body: dict) -> _Response:
        if method == "GET":
            return _Response(200, {"data": list(c.promotions)})
        if not _valid(body):
            return _Response(400, {"error": "validation_failed"})
        trial = body.get("freeTrial") is True
        made = {"uuid": str(uuid4()), "type": "free_trial" if trial else "discount",
                "discountPercent": None if trial else body["discountPercent"],
                "freeTrialDays": body["freeTrialDays"] if trial else None,
                "availableToGroup": body["availableToGroup"], "endsAt": body.get("endsAt"),
                "maxUsages": body.get("maxUsages"), "usedCount": 0, "message": body.get("message"),
                "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
        c.promotions[:] = [p for p in c.promotions if p["availableToGroup"] != made["availableToGroup"]]
        c.promotions.append(made)
        return self.take_fail(path, any_path=False, after=True) or _Response(201, made)
