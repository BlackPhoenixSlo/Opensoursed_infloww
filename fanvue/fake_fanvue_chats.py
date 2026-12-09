from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fake_fanvue_base import _Response, q_size

if TYPE_CHECKING:
    from fake_fanvue import _Creator


class FakeChatsMixin:

    def _chats(self, c: _Creator, q: dict[str, Any]) -> _Response:
        if (size := q_size(q)) is None:
            return _Response(400, {"error": "invalid_size"})
        if q.get("filter") not in (None, "unread"):
            return self._unmodelled("GET", "/v1/chats?filter=" + str(q.get("filter")))
        fans = [f for f in c.fans if c.messages[f] and (q.get("filter") is None or not self.chat_read(c.uuid, f))]
        if (listed := q.get("customListId")) is not None:
            if listed not in c.custom_lists:
                return _Response(404, {"error": "not_found"})
            fans = [f for f in fans if f in c.custom_lists[listed]["members"]]
        if (smart := q.get("smartListIds")) is not None:
            if smart not in c.smart_lists:
                return _Response(400, {"error": "invalid_smart_list"})
            fans = [f for f in fans if f in c.smart_lists[smart]]
        if (term := q.get("search")) is not None:
            if len(term) > 100:
                return _Response(400, {"error": "invalid_search"})
            fans = [f for f in fans if any(term.lower() in (c.fans[f].get(k) or "").lower()
                                           for k in ("handle", "displayName", "nickname"))]
        order = sorted(fans, key=lambda f: max(m["sentAt"] for m in c.messages[f]), reverse=True)
        start = int(q.get("cursor") or 0)
        rows = [self._chat_body(c, f) for f in order[start:start + size]]
        more = start + size < len(order)
        return _Response(200, {"data": rows, "nextCursor": str(start + size) if more else None, "total": len(order)})

    def _unread_counts(self, c: _Creator) -> _Response:
        fans = [f for f in c.fans if c.messages[f] and not self.chat_read(c.uuid, f)]
        return _Response(200, {"unreadChatsCount": len(fans),
                               "unreadMessagesCount": sum(self.unread_count(c.uuid, f) for f in fans),
                               "unreadNotifications": {k: 0 for k in ("newFollower", "newPostComment", "newPostLike",
                                                                      "newPurchase", "newSubscriber", "newTip",
                                                                      "newPromotion")}})

    def _chat(self, c: _Creator, fan: str) -> _Response:
        if fan not in c.fans:
            return _Response(404, {"error": "not_found"})
        return _Response(200, self._chat_body(c, fan))

    def _chat_body(self, c: _Creator, f: str) -> dict[str, Any]:
        last = max(c.messages[f], key=lambda m: (m["sentAt"], m["uuid"])) if c.messages[f] else None
        message = None
        if last is not None:
            media = self._attached(c, last)
            message = {"text": last["text"], "type": last["type"], "uuid": last["uuid"], "sentAt": last["sentAt"],
                       "hasMedia": media["hasMedia"], "hasGif": False, "mediaType": media["mediaType"],
                       "senderUuid": last["sender"], "senderRole": "CREATOR" if last["sender"] == c.uuid else "FAN",
                       "sentByUserId": None, "status": None}
        return {"createdAt": "2026-01-02T03:04:05.000Z", "lastMessageAt": last["sentAt"] if last else None,
                "isRead": self.chat_read(c.uuid, f), "isMuted": f in c.muted,
                "unreadMessagesCount": self.unread_count(c.uuid, f), "user": dict(c.fans[f]), "lastMessage": message,
                "isCreator": False, "online": False, "lastSeenAt": None, "customLists": []}
