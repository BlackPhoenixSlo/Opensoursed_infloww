from __future__ import annotations

from typing import TYPE_CHECKING

from fake_fanvue_base import _Response

if TYPE_CHECKING:
    from fake_fanvue import _Creator

TRIGGERS = ("new_subscriber", "new_follower", "subscription_canceled", "re_subscribed", "renewed", "new_purchase",
            "new_free_trial", "free_trial_ending", "first_message_reply")


class AutomatedFakeMixin:
    native_on: dict[str, frozenset[str]] = {}

    def set_native(self, creator: str, *triggers: str) -> None:
        assert set(triggers) <= set(TRIGGERS), triggers
        self.native_on = {**self.native_on, creator: frozenset(triggers)}

    def _automated(self, c: _Creator) -> _Response:
        on = self.native_on.get(c.uuid, frozenset())
        return _Response(200, {"data": [
            {"trigger": t, "enabled": t in on, "text": "Thanks!" if t in on else None, "price": None,
             "mediaUuids": [], "mediaPreviewUuid": None, "updatedAt": "2026-07-01T12:00:00.000Z" if t in on else None}
            for t in TRIGGERS]})
