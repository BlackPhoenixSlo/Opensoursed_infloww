from __future__ import annotations

from typing import Any

import fanvue_ids
from fanvue_chats import _NOT_BUILT_WHY
from fanvue_client import FanvueBlocked, FanvueUnavailable

SUBSCRIBERS_PATH = "/v1/subscribers"
_ROSTER_RELOAD = "Reload the subscriber roster from the top"
_RENEW_STATUS = {True: "active", False: "Set to Expire"}


def _whole_page(page: Any) -> None:
    if not (isinstance(page, dict) and isinstance(page.get("data"), list) and "nextCursor" in page
            and isinstance(page["nextCursor"], (str, type(None)))):
        raise FanvueUnavailable("GET", SUBSCRIBERS_PATH, 200, "subscriber_page_incomplete")


def renewal_withheld(account_id: str) -> bool:
    import platforms

    return platforms.lack_refusal(account_id, platforms.Lack.RENEWAL_STATE) is not None


# The roster crawl keeps expiredAt: lapse detection keys an expired fan on the last period end it saw.
def shown_subscribers(account_id: str, page: dict) -> dict:
    if not renewal_withheld(account_id):
        return page
    return {**page, "list": [{**r, "subscribedOnData": {**r["subscribedOnData"], "expiredAt": None, "renewedAt": None}}
                             for r in page["list"]]}


class SubscribersMixin:

    def subscribers(self, *, type: str = "active", limit: int = 10, offset: int = 0, online: Any = None,
                    **_ignored: Any) -> dict:
        if online is not None:
            raise FanvueBlocked("subscribers_online", _NOT_BUILT_WHY)
        if str(type or "active").lower() != "active":
            raise FanvueBlocked("subscribers_type", _NOT_BUILT_WHY)
        page = self._booked_page(SUBSCRIBERS_PATH, {}, int(limit), int(offset), lambda u: u.get("uuid"),
                                 _ROSTER_RELOAD, _whole_page)
        withheld = renewal_withheld(self._account_id)
        return {"list": [self._subscriber_row(u, withheld) for u in page["data"]],
                "hasMore": page.get("nextCursor") is not None}

    def _subscriber_row(self, u: dict, withheld: bool) -> dict:
        if not u.get("uuid"):
            raise FanvueUnavailable("GET", SUBSCRIBERS_PATH, 200, "subscriber_without_uuid")
        sub = u.get("subscription") if isinstance(u.get("subscription"), dict) else {}
        start, first = sub.get("currentPeriodStart"), u.get("firstSubscribedAt")
        renewed = bool(start) and (not first or fanvue_ids.iso_ms(start) > fanvue_ids.iso_ms(first))
        data: dict[str, Any] = {"subscribeAt": start, "expiredAt": sub.get("currentPeriodEnd"),
                                "renewedAt": start if renewed else None}
        if isinstance(renew := sub.get("autoRenewalEnabled"), bool) and not withheld:
            data["status"] = _RENEW_STATUS[renew]
        return {"id": self._person(u["uuid"]), "name": u.get("displayName"), "username": u.get("handle"),
                "avatar": u.get("avatarUrl"), "subscribedOnData": data}
