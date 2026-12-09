from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fake_fanvue import _Creator

_ACCOUNT_KEYS = ("uuid", "email", "handle", "displayName", "isCreator", "isAiCreator", "createdAt", "updatedAt",
                 "avatarUrl", "bannerUrl", "bio", "likesCount", "contentCounts")


class AccountFakeMixin:

    def _account(self, c: _Creator) -> dict[str, Any]:
        me = self._me(c)
        counts = me["fanCounts"]
        return {**{k: me[k] for k in _ACCOUNT_KEYS}, "account": {
            "status": "active", "subscriptionPrice": c.subscription_price,
            "earnings": {"total": 0, "availableBalance": 0, "lastPayoutAt": None},
            "fans": {"followers": counts["followersCount"], "subscribers": counts["subscribersCount"]}}}
