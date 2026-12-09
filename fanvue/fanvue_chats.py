from __future__ import annotations

import itertools
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import fanvue_ids
from fanvue_client import FanvueBlocked, FanvueCursorLost, FanvueNotFound, FanvueUnsupported
from fanvue_lists import list_kind

PAGE_MAX = 50
_MEDIA_KIND = {"photos": "image", "videos": "video", "audios": "audio"}
_OF_MEDIA_TYPE = {"image": "photo", "video": "video", "audio": "audio"}
_NOT_BUILT_WHY = "Fanvue method not built yet (a later ticket builds it with evidence)"
CHATS_PATH = "/v1/chats"
CHAT_PATH = "/v1/chats/{user_uuid}"
MEDIA_PATH = "/v1/chats/{user_uuid}/media"
# ASSUMPTION: 5 upstream pages past the nearest mark cover every jump the app makes; overturned if normal app paging answers 409.
WALK_PAGES = 5
BOOK_VIEWS = 64
BOOK_MARKS = 256
_FILTER_WHY = "Fanvue chat filters are unread, online and list membership; it has no pinned or priority chats"
_DYNAMIC_WHY = "Fanvue filters the chat list by custom or smart lists only, not by dynamic lists"
_LIST_RELOAD = "Reload the chat list from the top"
_MEDIA_RELOAD = "Reload the chat media from the top"
_UNSEEN = object()


_MASS_TYPES = frozenset({"BROADCAST", "GHOST_PROMOTION"})
_DM_TYPES = frozenset({"SINGLE_RECIPIENT", "CHAT_TEXT_REPLY", "CHAT_TEXT_GENERATION", "CHAT_TEXT_REWRITE", "TIP", "VOICE_CALL"})


def from_queue(kind: Any) -> bool | None:
    if not isinstance(kind, str):
        return None
    if kind in _MASS_TYPES:
        return True
    if kind in _DM_TYPES or kind.startswith("AUTOMATED_"):
        return False
    return None


class CursorBook:
    def __init__(self, views: int = BOOK_VIEWS, marks: int = BOOK_MARKS) -> None:
        self._views: OrderedDict[Any, list] = OrderedDict()
        self._max_views, self._max_marks = views, marks
        self._gens = itertools.count(1)
        self._lock = threading.Lock()

    def marks(self, view: Any) -> tuple[int, dict[Any, str]]:
        with self._lock:
            entry = self._entry(view)
            return entry[0], dict(entry[2])

    def put(self, view: Any, mark: Any, cursor: str | None, gen: int) -> None:
        if cursor is None:
            return
        with self._lock:
            entry = self._views.get(view)
            if entry is None or entry[0] != gen:
                return
            self._views.move_to_end(view)
            entry[2][mark] = cursor
            entry[2].move_to_end(mark)
            while len(entry[2]) > self._max_marks:
                entry[2].popitem(last=False)

    def head(self, view: Any, head: Any, gen: int) -> int:
        with self._lock:
            entry = self._views.get(view)
            if entry is None or entry[0] != gen:
                return gen
            if entry[1] is not _UNSEEN and entry[1] != head:
                entry[0] = next(self._gens)
                entry[2].clear()
            entry[1] = head
            return entry[0]

    def _entry(self, view: Any) -> list:
        entry = self._views.get(view)
        if entry is None:
            entry = self._views[view] = [next(self._gens), _UNSEEN, OrderedDict()]
            while len(self._views) > self._max_views:
                self._views.popitem(last=False)
        self._views.move_to_end(view)
        return entry


class ChatsMixin:

    def list_chats(self, *, limit: int = 10, order: str = "recent", offset: int = 0, filter: str | None = None,
                   list_id: Any = None, query: str | None = None, **_kw: Any) -> dict:
        view = self._chat_view(filter, list_id, query)
        try:
            return self._chat_list(view, int(limit), int(offset))
        except FanvueNotFound:
            if "customListId" not in view:
                raise
            raise self._gone(list_id) from None

    def _chat_list(self, view: dict[str, str], limit: int, offset: int) -> dict:
        page = self._booked_page(CHATS_PATH, view, limit, offset, lambda c: (c.get("user") or {}).get("uuid"),
                                 _LIST_RELOAD)
        return {"list": [self._chat_row(c) for c in page.get("data") or []],
                "hasMore": page.get("nextCursor") is not None}

    def _booked_page(self, path: str, view: dict[str, str], limit: int, offset: int,
                     head_of: Callable[[dict], Any], reload: str,
                     check: Callable[[dict], None] | None = None) -> dict:
        book_view = (path, tuple(sorted(view.items())))
        gen, marks = self._cursors.marks(book_view)
        at = max((k for k in marks if k <= offset), default=0)
        cursor = marks.get(at)
        if -(-(offset - at) // PAGE_MAX) > WALK_PAGES:
            raise FanvueCursorLost(path, reload)
        for _ in range(WALK_PAGES):
            if at >= offset:
                break
            page, gen = self._book_page(book_view, path, view, (offset - at) % PAGE_MAX or PAGE_MAX, cursor, gen,
                                        head_of, check)
            at += len(page.get("data") or [])
            cursor = page.get("nextCursor")
            if cursor is None:
                return {"data": [], "nextCursor": None}
            self._cursors.put(book_view, at, cursor, gen)
        if at != offset:
            raise FanvueCursorLost(path, reload)
        page, gen = self._book_page(book_view, path, view, min(limit, PAGE_MAX), cursor, gen, head_of, check)
        self._cursors.put(book_view, offset + len(page.get("data") or []), page.get("nextCursor"), gen)
        return page

    def _chat_view(self, filter: str | None, list_id: Any, query: str | None) -> dict[str, str]:
        view: dict[str, str] = {}
        if filter == "pinned":
            raise FanvueUnsupported("chat_filter_pinned", _FILTER_WHY)
        if filter == "priority":
            raise FanvueUnsupported("chat_filter_priority", _FILTER_WHY)
        if filter == "unread":
            view["filter"] = "unread"
        elif filter:
            raise FanvueUnsupported("chat_filter", _FILTER_WHY)
        if list_id is not None and str(list_id) != "":
            kind, key = list_kind(self._account_id, list_id)
            if kind == "dynamic":
                raise FanvueUnsupported("chat_filter_dynamic_list", _DYNAMIC_WHY)
            view["customListId" if kind == "custom" else "smartListIds"] = key
        if query:
            view["search"] = str(query)[:100]
        return view

    def _book_page(self, book_view: Any, path: str, view: dict[str, str], size: int, cursor: str | None, gen: int,
                   head_of: Callable[[dict], Any], check: Callable[[dict], None] | None = None) -> tuple[dict, int]:
        page = self._get(path, {**view, "size": size, **({"cursor": cursor} if cursor else {})})
        if check:
            check(page)
        if cursor is None:
            gen = self._cursors.head(book_view, head_of((page.get("data") or [{}])[0]), gen)
        return page, gen

    def get_chat(self, chat_id: str | int) -> dict:
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        return self._chat_row(self._get(CHAT_PATH, user_uuid=fan))

    def chat_folders(self, *, limit: int = 10, offset: int = 0, **_kw: Any) -> dict:
        rows = self._custom_rows(want=offset + limit + 1)
        return {"list": [{**r, "isPinnedToChat": False, "canPinnedToChat": False} for r in rows[offset:offset + limit]],
                "hasMore": len(rows) > offset + limit}

    def _chat_row(self, chat: dict) -> dict:
        user, last = chat.get("user") or {}, chat.get("lastMessage")
        row = {"withUser": {"id": self._person(user.get("uuid")), "name": user.get("nickname") or user.get("displayName"),
                            "username": user.get("handle"), "avatar": user.get("avatarUrl"),
                            "isOnline": bool(chat.get("online"))},
               "unreadMessagesCount": _unread(chat), "hasUnreadMessages": not chat.get("isRead", True),
               "isMutedNotifications": chat.get("isMuted") is True,
               "lastMessage": None}
        if last and last.get("uuid") and last.get("sentAt"):
            row["lastMessage"] = {
                "id": fanvue_ids.to_alias(self._account_id, "message", last["uuid"], sent_at_ms=fanvue_ids.iso_ms(last["sentAt"])),
                "text": last.get("text") or "", "fromUser": {"id": self._person(last.get("senderUuid"))},
                "createdAt": last["sentAt"], "mediaCount": 1 if last.get("hasMedia") else 0, "isFree": True,
                "price": 0}
            if (queued := from_queue(last.get("type"))) is not None:
                row["lastMessage"]["isFromQueue"] = queued
        return row

    def chat_media(self, chat_id: str | int, *, limit: int = 20, offset: int = 0, last_id: str | int | None = None,
                   skip_users: str | None = None, opened: int | None = None, purchased: int | None = None,
                   from_user: str | int | None = None, kind: str | None = None) -> dict:
        if offset:
            raise FanvueBlocked("chat_media", _NOT_BUILT_WHY)
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        limit = int(limit)
        query: dict[str, Any] = {"limit": min(limit, PAGE_MAX)}
        if kind is not None:
            query["mediaType"] = _MEDIA_KIND[kind]
        book_view = (MEDIA_PATH, fan, kind, from_user, bool(purchased), bool(opened))
        gen, marks = self._cursors.marks(book_view)
        bound = None
        if last_id is not None:
            before = int(last_id)
            bound = (fanvue_ids.sent_ms(before), fanvue_ids.to_uuid(self._account_id, "message", before).lower())
            if before in marks:
                query["cursor"] = marks[before]

        def keep(i: dict) -> bool:
            return bool(i.get("messageUuid") and i.get("sentAt")
                        and (bound is None or _media_key(i) < bound)
                        and (from_user is None or i.get("ownerUuid") == str(from_user))
                        # ASSUMPTION: purchased=1 keeps items with purchasedAt set; overturned by a sandbox read (ticket 33).
                        and (not purchased or i.get("purchasedAt")))

        pages: list[tuple[str | None, tuple[int, str]]] = []
        firsts: list[int] = []
        seen: set[str] = set()
        walk = {"reached": bound is None, "skipped": 0, "done": 0}

        def get(path: str, q: dict[str, Any], **path_params: str) -> dict:
            page = self._get(path, q, **path_params)
            keys = [_media_key(i) for i in page.get("data") or [] if i.get("messageUuid") and i.get("sentAt")]
            if keys:
                pages.append((q.get("cursor"), min(keys)))
            if not walk["reached"]:
                walk["reached"] = any(k < bound for k in keys)
                walk["skipped"] += not walk["reached"]
                if walk["skipped"] > WALK_PAGES:
                    raise FanvueCursorLost(MEDIA_PATH, _MEDIA_RELOAD)
            return page

        def stop(data: list[dict]) -> bool:
            for i in data:
                if keep(i) and (m := i["messageUuid"].lower()) not in seen:
                    seen.add(m)
                    if not opened or _opened(i):
                        firsts.append(fanvue_ids.iso_ms(i["sentAt"]))
            if not pages:
                return False
            # ASSUMPTION: Fanvue lists chat media newest sentAt first, so a message is whole once an older item shows; overturned by a sandbox read (ticket 33).
            while walk["done"] < len(firsts) and firsts[walk["done"]] > pages[-1][1][0]:
                walk["done"] += 1
            return walk["done"] > limit

        items = self._walk(MEDIA_PATH, query, keep, get=get, stop=stop, user_uuid=fan)
        groups: dict[str, list[dict]] = {}
        for i in items:
            groups.setdefault(i["messageUuid"].lower(), []).append(i)
        ordered = sorted(groups.values(), key=lambda g: _media_key(g[0]), reverse=True)
        ordered = [g for g in ordered if not opened or _opened(g[0])]
        rows = [self._media_row(g) for g in ordered[:limit]]
        if len(ordered) <= limit:
            return {"list": rows, "hasMore": False, "nextLastId": None}
        last = _media_key(ordered[limit - 1][0])
        resume = next((c for c, low in pages if low < last), None)
        self._cursors.put(book_view, rows[-1]["id"], resume, gen)
        return {"list": rows, "hasMore": True, "nextLastId": rows[-1]["id"]}

    def _media_row(self, group: list[dict]) -> dict:
        head = group[0]
        cents = _cents(head)
        return {"id": fanvue_ids.to_alias(self._account_id, "message", head["messageUuid"],
                                          sent_at_ms=fanvue_ids.iso_ms(head["sentAt"])),
                "text": "", "price": cents / 100, "isFree": not cents, "isOpened": _opened(head),
                "mediaCount": len(group), "createdAt": head["sentAt"],
                "fromUser": {"id": self._person(head.get("ownerUuid"))},
                "media": [self._media_item(i) for i in group]}

    def _media_item(self, item: dict) -> dict:
        urls = {v.get("variantType"): v.get("url") for v in item.get("variants") or [] if isinstance(v, dict)}
        full = urls.get("main")
        thumb = urls.get("thumbnail") or full
        return {"id": fanvue_ids.to_alias(self._account_id, "media", item["uuid"]),
                "type": _OF_MEDIA_TYPE.get(item.get("mediaType"), "photo"),
                "files": {"full": {"url": full}, "thumb": {"url": thumb},
                          "preview": {"url": urls.get("thumbnail_gallery") or thumb},
                          "squarePreview": {"url": urls.get("thumbnail_gallery") or thumb}}}


def _media_key(item: dict) -> tuple[int, str]:
    return fanvue_ids.iso_ms(item["sentAt"]), item["messageUuid"].lower()


def _cents(item: dict) -> int:
    return ((item.get("pricing") or {}).get("USD") or {}).get("price") or 0


def _opened(item: dict) -> bool:
    return not _cents(item) or bool(item.get("purchasedAt"))


def _unread(chat: dict) -> int:
    # Fanvue doc: a chat marked unread by hand reads isRead false with unreadMessagesCount 0; isRead is the badge truth.
    return int(chat.get("unreadMessagesCount") or 0) or int(not chat.get("isRead", True))
