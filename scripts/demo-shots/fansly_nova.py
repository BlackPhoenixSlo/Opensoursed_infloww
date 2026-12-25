from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

for _dir in ("fansly", "service"):
    if (_path := str(Path(__file__).resolve().parents[2] / _dir)) not in sys.path:
        sys.path.append(_path)

from dataset import Dataset, asset, ts  # noqa: E402
from fansly_client import FanslyAPIError, FanslySession  # noqa: E402
from fansly_shim import FanslyShimClient  # noqa: E402
from fixtures import Fixtures  # noqa: E402
from seed import write_chats, write_chatter_grants, write_fans, write_messages  # noqa: E402

ACCOUNT = "900539700124344320"
FAN = "900539700124344321"
GROUP = "900539700124344322"
FIRST_MESSAGE = 900539700124344400
FIRST_GRANT = 900539700124344500
FIRST_MEDIA = 900539700124344550
ALBUM = "900539700124344600"
SCHEDULED_POST = "900539700124344700"
LIST = "900539700124344710"
FIRST_NOTIFICATION = 900539700124344720
FIRST_BROADCAST = 900539700124344800
BROADCAST_GROUP = "900539700124344790"
SCHEDULED_BROADCAST = "900539700124344902"
FIRST_SENT = 900539700124345000
NAME = "Nova Reyes"
THREAD = {"route": f"/messages-pro/{ACCOUNT}/{FAN}", "creator": NAME}
SESSION = {"token": "demo-shots-throwaway", "user_agent": "demo-shots", "device_id": "demo-shots",
           "accountId": ACCOUNT}

LINES = [
    (52, True, "hey Nova, just found your page", None),
    (47, False, "hi! welcome, so glad you're here", None),
    (31, True, "what's new this week?", None),
    (29, False, "a beach set, here's a little peek", 0),
    (12, True, "wow, love it", None),
    (4, False, "more coming tonight", None),
]
BROADCASTS = [(2, "new beach set just dropped, check your DMs"), (6, "thank you for 1k fans, you're the best")]
QUEUED_BROADCAST = (3, "flash sale this weekend, watch your DMs")
VAULT_FILES = ["media/media-05.jpg", "media/media-09.jpg", "media/media-17.jpg", "media/media-22.jpg"]


def add(d: Dataset) -> None:
    d.creators.append({
        "id": ACCOUNT, "name": NAME, "username": "novareyes", "nickname": NAME, "color": "#0ea5e9",
        "avatar": asset("avatars/partner-03.jpg"), "target_cents": 0, "sub_price_cents": 999, "fan_count": 1,
        "created_at": d.now - timedelta(days=90), "online": True, "posts": 12, "media": len(VAULT_FILES),
        "likes": 900, "platform": "fansly", "fansly_session": SESSION,
    })


def seed_db(db: Path, d: Dataset, user_id: str, chatter_username: str) -> None:
    rows = [(FIRST_MESSAGE + i, "in" if from_fan else "out", "Miles B." if from_fan else NAME, text,
             0 if m is None else 1, d.now - timedelta(minutes=minutes))
            for i, (minutes, from_fan, text, m) in enumerate(LINES)]
    last = rows[-1]
    fan = int(FAN)
    con = sqlite3.connect(db, timeout=30)
    con.execute("PRAGMA foreign_keys=ON")
    with con:
        write_fans(con, [(ACCOUNT, fan, "milesb", "Miles B.", asset("avatars/fan-12.jpg"), 0, "[]", 0, 0, "[]", "[]",
                          "[]", "{}", 0, 0, 0, ts(max(r[5] for r in rows if r[1] == "in")),
                          ts(max(r[5] for r in rows if r[1] == "out")), ts(d.now), ts(d.now - timedelta(days=30)),
                          None, "active", 0, "idle", 0, 0, "demo-shots", ts(d.now - timedelta(days=30)), ts(d.now))])
        write_messages(con, [(ACCOUNT, fan, mid, direction, sender, body, "[]", media, 0, 0, None, None, ts(at), ts(at))
                             for mid, direction, sender, body, media, at in rows])
        write_chats(con, [(ACCOUNT, fan, last[0], ts(last[5]), last[3][:120], 1 if last[1] == "in" else 0)])
        (chatter_id,) = con.execute("SELECT id FROM chatters WHERE username=?", (chatter_username,)).fetchone()
        write_chatter_grants(con, [(chatter_id, user_id, ACCOUNT, ts(d.now))])
    con.close()


def raw_payloads(now: datetime) -> dict[str, Any]:
    me = {"id": ACCOUNT, "username": "novareyes", "displayName": NAME, "avatar": asset("avatars/partner-03.jpg")}
    fan = {"id": FAN, "username": "milesb", "displayName": "Miles B.", "avatar": asset("avatars/fan-12.jpg")}
    media = [{"id": str(FIRST_MEDIA + k), "accountId": ACCOUNT, "type": 1, "width": 360, "height": 450,
              "locations": [{"location": asset(f)}]} for k, f in enumerate(VAULT_FILES)]
    grants = [{"id": str(FIRST_GRANT + k), "accountId": ACCOUNT, "mediaId": m["id"], "access": True, "media": m}
              for k, m in enumerate(media)]
    messages = [{"id": str(FIRST_MESSAGE + i), "groupId": GROUP, "senderId": FAN if from_fan else ACCOUNT,
                 "content": text, "createdAt": int((now - timedelta(minutes=minutes)).timestamp()),
                 "totalTipAmount": 0,
                 "attachments": [] if m is None else [{"contentType": 1, "contentId": grants[m]["id"]}]}
                for i, (minutes, from_fan, text, m) in enumerate(LINES)][::-1]
    queued_at = int((now + timedelta(days=QUEUED_BROADCAST[0])).timestamp() * 1000)
    return {
        "me": me, "accounts": [me, fan], "media": media,
        "groups": {"data": [{"groupId": GROUP, "partnerAccountId": FAN, "partnerUsername": fan["username"],
                             "unreadCount": 0, "lastMessageId": messages[0]["id"], "flags": 0}],
                   "aggregationData": {"accounts": [fan], "messages": [messages[0]]}},
        "messages": {"messages": messages, "accountMedia": grants},
        "group": {"users": [{"userId": ACCOUNT}, {"userId": FAN}], "lastMessage": messages[0], "groupFlags": 0},
        "albums": [{"id": ALBUM, "accountId": ACCOUNT, "public": False, "pos": 0, "title": "Beach", "type": 0}],
        "scheduled": {"scheduledPosts": [{"postId": SCHEDULED_POST, "status": 1,
                                          "scheduledFor": int((now + timedelta(days=2)).timestamp() * 1000),
                                          "postTemplate": {"content": "beach set drops Friday"}}]},
        "lists": [{"id": LIST, "label": "Top fans"}],
        "broadcasts": {"messages": [
            {"id": str(FIRST_BROADCAST + len(BROADCASTS) - 1 - i), "type": 3, "content": text,
             "groupId": BROADCAST_GROUP, "senderId": ACCOUNT, "correlationId": BROADCAST_GROUP,
             "createdAt": int((now - timedelta(days=days)).timestamp()), "attachments": [],
             "stats": {"total": 1, "delivered": 1, "read": 1}, "totalTipAmount": 0}
            for i, (days, text) in enumerate(BROADCASTS)], "accountMedia": [], "accountMediaBundles": [],
            "tips": [], "tipGoals": []},
        "scheduled_broadcasts": {"scheduledBroadcastMessages": [
            {"id": SCHEDULED_BROADCAST, "groupId": BROADCAST_GROUP, "accountId": ACCOUNT, "status": 1, "version": 1,
             "messageTemplate": json.dumps({"type": 1, "attachments": [], "likes": [], "content": QUEUED_BROADCAST[1],
                                            "groupId": BROADCAST_GROUP, "scheduledFor": queued_at, "inReplyTo": None}),
             "scheduledFor": queued_at}], "groups": []},
        "notifications": [
            {"id": str(FIRST_NOTIFICATION), "type": 3003, "correlationGroupId": FAN,
             "createdAt": int((now - timedelta(hours=3)).timestamp())},
            {"id": str(FIRST_NOTIFICATION + 1), "type": 1002, "correlationId": FAN,
             "createdAt": int((now - timedelta(hours=1)).timestamp())},
        ],
    }


class FixtureShim(FanslyShimClient):
    def __init__(self, raw: dict[str, Any], process: str):
        super().__init__(FanslySession(dict(SESSION)))
        self.raw, self.process = raw, process

    def _refuse(self, method: str, path: str) -> None:
        with open(Path(os.environ["DEMO_SHOTS_TMP"]) / "server-offhost.jsonl", "a") as f:
            f.write(json.dumps({"process": self.process, "via": "fansly_stub", "target": f"{method} {path}",
                                "refused": True}) + "\n")
        raise FanslyAPIError(f"demo-shots: Fansly stub refused {method} {path}")

    def _deliver(self, body: dict[str, Any]) -> dict[str, Any]:
        raw = self.raw
        thread = raw["messages"]["messages"]
        sent = {"id": str(FIRST_SENT + len(thread)), "type": 1, "groupId": GROUP, "senderId": ACCOUNT,
                "content": body["content"], "attachments": [], "createdAt": int(body["createdAt"])}
        thread.insert(0, sent)
        raw["groups"]["data"][0]["lastMessageId"] = sent["id"]
        raw["groups"]["aggregationData"]["messages"] = [sent]
        raw["group"]["lastMessage"] = sent
        return sent

    def _request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                 json_body: Any = None, **_: Any) -> Any:
        p, raw = params or {}, self.raw
        if (method, path) == ("POST", "/message") and json_body["groupId"] == GROUP and not json_body["attachments"]:
            return self._deliver(json_body)
        if method != "GET":
            return self._refuse(method, path)
        if path == "/account/me":
            return {"account": raw["me"]}
        if path == "/account":
            ids = set((p.get("ids") or "").split(","))
            return [a for a in raw["accounts"] if a["id"] in ids]
        if path == "/messaging/groups":
            first = p.get("offset", "0") == "0" and not p.get("search") and p.get("flags", "0") == "0"
            return raw["groups"] if first else {"data": [], "aggregationData": {}}
        if path == "/message":
            return raw["messages"] if p.get("groupId") == GROUP and "before" not in p else {"messages": []}
        if path == f"/group/{GROUP}/":
            return raw["group"]
        if path == "/notifications":
            return {"notifications": raw["notifications"]}
        if path == "/post/scheduled":
            return raw["scheduled"]
        if path == "/lists/account":
            return raw["lists"]
        if path == "/message/broadcast/stats":
            return raw["broadcasts"] if p.get("before") == "0" else {"messages": []}
        if path == "/message/broadcast/scheduled":
            return raw["scheduled_broadcasts"]
        if path == "/subscribers":
            return {"stats": {"totalActive": 1, "totalExpired": 0, "total": 1}, "subscriptions": []}
        if path == "/vault/albums":
            return raw["albums"]
        if path == "/media/vault":
            return raw["media"] if p.get("albumId") in (None, ALBUM) else []
        return self._refuse(method, path)


class FanslyFixtures(Fixtures):
    def __init__(self, d: Dataset):
        super().__init__(d)
        self.shim = FixtureShim(raw_payloads(d.now), "fixtures")
        self._chats[ACCOUNT] = self.shim.list_chats(limit=60)["list"]
        self.me = self.shim.me()

    def creator_user(self, c: dict[str, Any]) -> dict[str, Any]:
        return self.me if c["id"] == ACCOUNT else super().creator_user(c)

    def answer(self, method: str, path: str, q: dict[str, list[str]], account: str | None) -> Any:
        try:
            body = self._nova(path, q) if account == ACCOUNT and method == "GET" else None
        except FanslyAPIError:
            body = None
        return super().answer(method, path, q, account) if body is None else body

    def _nova(self, path: str, q: dict[str, list[str]]) -> Any:
        one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
        num = lambda k, default: int(one(k) or default)  # noqa: E731
        if path == "/api/of/v2/users/me":
            return self.me
        if path == f"/api/of/v2/chats/{FAN}/messages":
            return self.shim.get_messages(FAN, limit=num("limit", 25), before_id=one("before_id"))
        if path == f"/api/of/v2/chats/{FAN}":
            return self.shim.get_chat(FAN)
        if path == f"/api/of/v2/users/{FAN}":
            return self.shim.get_user(FAN)
        if path == "/api/of/v2/users/list":
            return self.shim.list_users(q.get("ids", []) + q.get("ids[]", []))
        if path == "/api/of/v2/schedules":
            return self.shim.schedules()
        if path == "/api/of/v2/lists":
            return self.shim.get_lists()
        if path == "/api/of/v2/users/notifications":
            return self.shim.notifications(limit=num("limit", 10), offset=num("offset", 0), type=one("type"))
        if path == "/api/of/v2/users/notifications/count":
            return self.shim.notifications_count()
        if path == "/api/of/v2/vault/lists":
            return self.shim.vault_lists(limit=num("limit", 10), offset=num("offset", 0))
        if path == "/api/of/v2/vault/media":
            return self.shim.vault_media(limit=num("limit", 24), offset=num("offset", 0), type=one("type") or "all",
                                         list_id=one("list_id"))
        return None
