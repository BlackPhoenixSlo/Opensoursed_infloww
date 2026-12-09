from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fake_fanvue_base import _Response, iso, q_size

if TYPE_CHECKING:
    from fake_fanvue import _Creator

SMART_LISTS = {"subscribers": "Subscribers", "auto_renewing": "Auto-renewing", "non_renewing": "Non-renewing",
               "followers": "Followers", "free_trial_subscribers": "Free trial subscribers",
               "expired_subscribers": "Expired subscribers", "spent_more_than_50": "Spent more than $50",
               "muted": "Muted", "creators": "Creators"}
_DYNAMIC_MEMBERS_PAGE = 20
_BODY_KEYS = {"text", "includedLists", "excludedLists", "mediaUuids", "mediaPreviewUuid", "price"}
_LIST_KEYS = ("smartListIds", "customListUuids", "dynamicSmartListUuids")


def mass_lists(lists: dict[str, list[str]]) -> dict[str, list[str]]:
    out = {part: list(lists.get(part) or ()) for part in _LIST_KEYS}
    return {**out, "smartListUuids": out["smartListIds"]}


def _list_members(c: _Creator, part: str, ref: str) -> list[str] | None:
    if part == "smartListIds":
        return c.smart_lists.get(ref)
    hit = (c.custom_lists if part == "customListUuids" else c.dynamic_lists).get(ref)
    return None if hit is None else hit["members"]


def _fans(c: _Creator, lists: dict[str, list[str]]) -> set[str] | None:
    fans: set[str] = set()
    for part in _LIST_KEYS:
        for ref in lists.get(part) or []:
            if (members := _list_members(c, part, ref)) is None:
                return None
            fans |= set(members)
    return fans


class ListsMixin:
    def _list_read(self, creator: _Creator, path: str, query: dict[str, Any]) -> _Response | None:
        if path == "/v1/chats/lists/custom":
            rows = [{k: v for k, v in cl.items() if k != "members"} | {"membersCount": len(cl["members"])}
                    for cl in creator.custom_lists.values()]
            return self._offset_page(rows, q_size(query), query, total=None)
        if m := re.fullmatch(r"/v1/chats/lists/custom/([0-9a-f-]{36})", path):
            cl = creator.custom_lists.get(m[1])
            if cl is None:
                return _Response(404, {"error": "not_found"})
            return self._offset_page(self._members(creator, cl["members"]), q_size(query), query, total=None)
        if path == "/v1/chats/lists/smart":
            return _Response(200, [{"uuid": slug, "name": SMART_LISTS[slug], "count": len(members)}
                                   for slug, members in creator.smart_lists.items()])
        if m := re.fullmatch(r"/v1/chats/lists/smart/([^/]+)", path):
            if m[1] not in creator.smart_lists:
                return _Response(400, {"error": "invalid_uuid"})
            return self._offset_page(self._members(creator, creator.smart_lists[m[1]]), q_size(query), query,
                                     total=None)
        if path == "/v1/chats/lists/dynamic":
            return _Response(200, [self._dynamic_row(dl) for dl in creator.dynamic_lists.values()])
        if m := re.fullmatch(r"/v1/chats/lists/dynamic/([0-9a-f-]{36})(/members)?", path):
            dl = creator.dynamic_lists.get(m[1])
            if dl is None:
                return _Response(404, {"error": "not_found"})
            if m[2] is None:
                return _Response(200, {**self._dynamic_row(dl), "definition": {}})
            members = [{k: v for k, v in r.items() if k != "isCreator"} for r in self._members(creator, dl["members"])]
            body = self._offset_page(members, _DYNAMIC_MEMBERS_PAGE, query).json()
            return _Response(200, {**body, "unavailable": dl["unavailable"]})
        return None

    def _list_write(self, c: _Creator, method: str, path: str, body: dict) -> _Response:
        m = re.fullmatch(r"/v1/chats/lists/custom(?:/([0-9a-f-]{36})(/members(?:/([0-9a-f-]{36}))?)?)?", path)
        if m is None:
            return self._unmodelled(method, path)
        name = body.get("name")
        bad_name = not isinstance(name, str) or not 1 <= len(name) <= 100
        taken = any(cl["name"] == name and cl["uuid"] != m[1] for cl in c.custom_lists.values())
        if m[1] is None and method == "POST":
            if bad_name or taken:
                return _Response(400 if bad_name else 409, {"error": "validation_failed" if bad_name else "conflict"})
            self.add_custom_list(c.uuid, uuid := str(uuid4()), name, datetime.now(timezone.utc))
            return _Response(201, {k: c.custom_lists[uuid][k] for k in ("uuid", "name", "createdAt")})
        cl = c.custom_lists.get(m[1] or "")
        if cl is None or (m[3] and m[3] not in cl["members"]):
            return _Response(404, {"error": "not_found"})
        if (method, m[2]) == ("PATCH", None):
            if bad_name or taken:
                return _Response(400 if bad_name else 409, {"error": "validation_failed" if bad_name else "conflict"})
            cl.update(name=name, updatedAt=iso(datetime.now(timezone.utc)))
            return _Response(204)
        if (method, m[2]) == ("DELETE", None):
            del c.custom_lists[m[1]]
            return _Response(204)
        if method == "POST" and m[2] == "/members":
            users = body.get("userUuids")
            if not isinstance(users, list) or not 1 <= len(users) <= 100:
                return _Response(400, {"error": "validation_failed"})
            added = [u for u in dict.fromkeys(users) if u in c.fans and u not in cl["members"]]
            cl["members"] += added
            return _Response(201, {"added": len(added), "skipped": len(users) - len(added)})
        if method == "DELETE" and m[3]:
            cl["members"].remove(m[3])
            return _Response(204)
        return self._unmodelled(method, path)

    def _delete_mass(self, c: _Creator, uuid: str) -> _Response:
        hit = next((m for m in c.masses if m["uuid"] == uuid), None)
        if hit is None:
            return _Response(404, {"error": "not_found"})
        c.masses.remove(hit)
        self.mass_recipients.pop(uuid, None)
        return _Response(204, None)

    def _mass(self, c: _Creator, body: dict[str, Any], key: str | None, path: str) -> _Response:
        lists, dropped = body.get("includedLists"), body.get("excludedLists", {})
        if set(body) - _BODY_KEYS or not all(
                isinstance(x, dict) and not set(x) - set(_LIST_KEYS) and all(isinstance(v, list) for v in x.values())
                for x in (lists, dropped)):
            return self._unmodelled("POST", path)
        text = body.get("text")
        media, preview, price = (body.get(k) for k in ("mediaUuids", "mediaPreviewUuid", "price"))
        if not isinstance(text, str) or not (0 if media else 1) <= len(text) <= 5000:
            return _Response(400, {"message": "invalid_text"})
        targeted, left_out = _fans(c, lists), _fans(c, dropped)
        if not any(lists.values()) or targeted is None or left_out is None:
            return _Response(400, {"message": "invalid_lists"})
        vault = {v["uuid"]: v for v in c.vault}
        if media is not None and (not isinstance(media, list) or not media
                                  or any(vault.get(u, {}).get("status") != "ready" for u in media)):
            return _Response(400, {"message": "invalid_media"})
        if price is not None and (not isinstance(price, int) or price < 300 or not media):
            return _Response(400, {"message": "invalid_price"})
        if preview is not None and (price is None or preview not in media):
            return _Response(400, {"message": "invalid_preview"})
        if key is not None and key in c.mass_keys:
            first, answer = c.mass_keys[key]
            if first != body:
                return _Response(409, {"message": "Idempotency-Key already used for a different message"})
            return _Response(201, answer)
        uuid = str(uuid4())
        self.add_mass(c.uuid, uuid, datetime.now(timezone.utc), text=text, price_cents=price, included=lists,
                      excluded=dropped)
        self.mass_recipients[uuid] = sorted(targeted - left_out)
        row = c.masses[-1]
        row.update(mediaUuids=list(media or ()), mediaPreviewUuid=preview,
                   recipientCount=len(self.mass_recipients[uuid]))
        answer = {k: row[k] for k in ("uuid", "status", "publishedAt", "recipientCount")}
        if key is not None:
            c.mass_keys[key] = (body, answer)
        if (failed := self.take_fail(path, any_path=False, after=True)) is not None:
            return failed
        return _Response(201, answer)

    @staticmethod
    def _dynamic_row(dl: dict) -> dict:
        return {"uuid": dl["uuid"], "name": dl["name"], "icon": None, "createdAt": None, "updatedAt": None,
                "membersCount": len(dl["members"]), "membersCountExact": True, "valid": True}

    @staticmethod
    def _members(c: _Creator, uuids: list[str]) -> list[dict]:
        return [{"uuid": u, "displayName": c.fans[u]["displayName"], "handle": c.fans[u]["handle"], "isCreator": False}
                for u in uuids]
