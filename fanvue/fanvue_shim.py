from __future__ import annotations

import base64
import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, overload
from zoneinfo import ZoneInfo

import requests

import fanvue_ids
from fanvue_client import (MASS_HISTORY_ROWS_PER_POINT, P1, P3, FanvueAPIError, FanvueAuthDead, FanvueBlocked,
                           FanvueClient, FanvueCursorLost, FanvueNotFound, FanvueRateLimited, FanvueUnavailable, FanvueUnsupported,
                           FanvueUnwanted, GrantSource)
from fanvue_chats import _MEDIA_KIND, _NOT_BUILT_WHY, _OF_MEDIA_TYPE, PAGE_MAX, ChatsMixin, CursorBook, from_queue
from fanvue_lists import DYNAMIC_PATH, LIST_FIELDS, ListsMixin, list_kind, list_ref
from fanvue_mass import MassMixin
from fanvue_notes import NotesMixin
from fanvue_promos import PromosMixin
from fanvue_subscribers import SubscribersMixin
from fanvue_vault import POSTS_WHY, VaultMixin, folder_lock
import relay_shim
from fanvue_dm import LIVE_CHECK_WHY as _LIVE_CHECK_WHY, DmMixin, refusal as _refusal
from fanvue_earnings import EARNINGS_PATH, EarningsMixin

log = logging.getLogger("of-relay.fanvue.shim")

_BLOCKED_WHY = "Fanvue write not built yet (Phase 02 builds it with evidence)"


platform_unsupported = relay_shim.refusing_marker("platform_unsupported", FanvueUnsupported, log.info, "fanvue",
                                                  "refused", reason_prefix=FanvueUnsupported.prefix)
platform_blocked = relay_shim.refusing_marker("platform_blocked", FanvueBlocked, log.info, "fanvue", "refused",
                                              reason_prefix=FanvueBlocked.prefix)
platform_refused = relay_shim.refusing_marker("platform_blocked", FanvueUnsupported, log.info, "fanvue", "refused",
                                              reason_prefix=FanvueUnsupported.prefix)


class FanvueShimClient(ChatsMixin, DmMixin, EarningsMixin, MassMixin, ListsMixin, NotesMixin, PromosMixin,
                       SubscribersMixin, VaultMixin):
    LIST_PAGE = None
    LIST_ADD_BATCH = 100
    LACK_GATED = {**EarningsMixin.LACK_GATED, "user_posts": "WALL_MEDIA", "create_promo": "PROMOTION_TYPE"}
    timeout_s = 30

    def __init__(self, account_id: str, transport: Any = None, *, grant_store: GrantSource, http: Any = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 priority: Callable[[], int] = lambda: P1) -> None:
        self._account_id = str(account_id)
        self.transport = transport if transport is not None else requests.Session()
        self.api = FanvueClient(grant_store, self.transport, creator=self._account_id, clock=clock, sleep=sleep,
                                priority=priority)
        self.http = http if http is not None else requests.Session()
        self._cursors = CursorBook()

    @property
    def user_id(self) -> str:
        return self._account_id

    @property
    def account_id(self) -> str:
        return self._account_id

    def _get(self, path: str, query: Mapping[str, Any] | None = None, **path_params: str) -> dict:
        return self._request("GET", path, path_params=path_params, query=query)

    def _tag(self, e: FanvueAPIError) -> FanvueAPIError:
        e.of_client = self
        return e

    @overload
    def _request(self, method: str, path: str, *, plain: Literal[True], **kw: Any) -> str: ...

    @overload
    def _request(self, method: str, path: str, *, plain: Literal[False] = False, **kw: Any) -> dict: ...

    def _request(self, method: str, path: str, **kw: Any) -> Any:
        try:
            return self.api.request(method, path, **kw)
        except FanvueAPIError as e:
            raise self._tag(e)

    def _person(self, uuid: str | None) -> str | int | None:
        if not uuid:
            return None
        return uuid if uuid == self._account_id else fanvue_ids.to_alias(self._account_id, "fan", uuid)

    def identity(self) -> dict:
        me = self._get("/v1/users/me")
        counts = me.get("fanCounts") or {}
        return {"id": me.get("uuid"), "username": me.get("handle"), "name": me.get("displayName"),
                "avatar": me.get("avatarUrl"), "header": me.get("bannerUrl"), "about": me.get("bio"),
                "isPerformer": bool(me.get("isCreator")), "subscribersCount": counts.get("subscribersCount")}

    def me(self) -> dict:
        return {**self.identity(), "subscribePrice": self._subscribe_price()}

    def _subscribe_price(self) -> float | None:
        try:
            body = self._request("GET", "/v1/creators/{creator}/account", path_params={"creator": self._account_id},
                                 optional_scope=True)
        except FanvueAuthDead:
            raise
        except FanvueAPIError:
            log.warning("fanvue account read failed account=%s; subscribePrice null", self._account_id, exc_info=True)
            return None
        account = body.get("account") if isinstance(body, dict) else None
        cents = account.get("subscriptionPrice") if isinstance(account, dict) else None
        return cents / 100 if type(cents) is int else None

    def native_triggers(self) -> frozenset[str]:
        body = self._request("GET", "/v1/creators/{creator}/chats/automated-messages",
                             path_params={"creator": self._account_id}, prio=P1, optional_scope=True)
        rows = body.get("data") if isinstance(body, dict) else None
        if not isinstance(rows, list) or not all(
                isinstance(r, dict) and isinstance(r.get("trigger"), str) and type(r.get("enabled")) is bool
                for r in rows):
            raise ValueError("fanvue automated-messages: unexpected shape")
        return frozenset(r["trigger"] for r in rows if r["enabled"])

    def get_messages(self, chat_id: str | int, *, limit: int = 10, order: str = "desc",
                     before_id: str | int | None = None, offset: int | None = None, peek: bool = False) -> dict:
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        cut = int(before_id) if before_id is not None else None
        bound = fanvue_ids.sent_ms(cut) + 1 if cut is not None else None
        rows: dict[int, dict] = {}
        sources: dict[int, dict] = {}
        more = True
        size = min(PAGE_MAX, max(int(limit), 1) + (cut is not None))
        requested: set[tuple[int | None, int]] = set()
        path = "/v1/chats/{user_uuid}/messages"
        while len(rows) < limit and more:
            if (bound, size) in requested:
                raise FanvueCursorLost(path, "Fanvue repeated a message page. Reload the conversation from the top.")
            requested.add((bound, size))
            query: dict[str, Any] = {"limit": size, "markAsRead": "false"}
            if bound is not None:
                query["sentBefore"] = query["receivedBefore"] = _iso(bound)
            page = self._get(path, query, user_uuid=fan)
            data = [m for m in page.get("data") or [] if m.get("uuid") and m.get("sentAt")]
            more = page.get("dateFilter") is not None
            aliases = fanvue_ids.message_aliases(self._account_id, [(m["uuid"], fanvue_ids.iso_ms(m["sentAt"])) for m in data],
                                                 older=bound is not None)
            for m, alias in zip(data, aliases):
                if (cut is None or alias < cut) and alias not in rows:
                    rows[alias] = self._message_row(alias, m)
                    sources[alias] = m
            if not data:
                break
            low = min(fanvue_ids.iso_ms(m["sentAt"]) for m in data)
            if bound is None or low + 1 < bound:
                bound = low + 1
            elif size < PAGE_MAX:
                size = PAGE_MAX
            else:
                # ASSUMPTION: more than 50 messages at one millisecond; the rest of that millisecond is skipped.
                bound = low
        newest = sorted(rows, key=lambda a: (fanvue_ids.iso_ms(sources[a]["sentAt"]), a), reverse=True)
        kept = [rows[a] for a in newest[:limit]]
        self._thread_media(fan, [(rows[a], sources[a]) for a in newest[:limit]])
        return {"list": kept if order == "desc" else kept[::-1], "hasMore": more or len(newest) > limit}

    def messages_batch(self, chat_ids: list[int], *, since_id: int | None = None,
                       media_for: Callable[[int, dict], bool] | None = None) -> BatchPage:
        fans = {fanvue_ids.to_uuid(self._account_id, "fan", int(c)): int(c) for c in chat_ids}
        body: dict[str, Any] = {"chatUuids": list(fans), "limit": PAGE_MAX}
        if since_id is not None:
            # ASSUMPTION: the real route accepts a cursor message that was since unsent; overturned by the W read.
            body["sinceMessageUuid"] = fanvue_ids.to_uuid(self._account_id, "message", int(since_id))
        by_chat = self._request("POST", "/v1/chats/messages/batch", json=body).get("byChat") or {}
        out = BatchPage()
        for fan, chat_id in fans.items():
            got = by_chat.get(fan)
            if not isinstance(got, dict) or "error" in got:
                out.failed.add(chat_id)
                continue
            if got.get("hasMore"):
                out.more.add(chat_id)
            data = [m for m in got.get("messages") or [] if m.get("uuid") and m.get("sentAt")]
            ids = fanvue_ids.message_aliases(self._account_id, [(m["uuid"], fanvue_ids.iso_ms(m["sentAt"])) for m in data])
            pairs = [(self._message_row(a, m), m) for a, m in zip(ids, data)]
            for row, m in pairs:
                if row["mediaCount"] and media_for is not None and media_for(chat_id, row):
                    self._message_media(fan, row, m)
            out[chat_id] = sorted((row for row, _m in pairs), key=lambda r: r["id"])
        return out

    def thread_page(self, chat_id: int, *, before_ms: int | None = None,
                    media_for: Callable[[int, dict], bool] | None = None) -> tuple[list[dict], bool]:
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        query: dict[str, Any] = {"limit": PAGE_MAX, "markAsRead": "false"}
        if before_ms is not None:
            query["sentBefore"] = query["receivedBefore"] = _iso(before_ms)
        page = self._get("/v1/chats/{user_uuid}/messages", query, user_uuid=fan)
        data = [m for m in page.get("data") or [] if m.get("uuid") and m.get("sentAt")]
        ids = fanvue_ids.message_aliases(self._account_id, [(m["uuid"], fanvue_ids.iso_ms(m["sentAt"])) for m in data],
                                         older=before_ms is not None)
        pairs = [(self._message_row(a, m), m) for a, m in zip(ids, data)]
        self._thread_media(fan, [(r, m) for r, m in pairs
                                 if r["mediaCount"] and (media_for is None or media_for(int(chat_id), r))])
        return sorted((r for r, _m in pairs), key=lambda r: r["id"]), page.get("dateFilter") is not None

    def recent_masses(self) -> list[dict]:
        return list(self._get("/v1/chats/mass-messages", {"size": MASS_HISTORY_ROWS_PER_POINT}).get("data") or [])

    def unread_chats(self) -> int:
        return int(self._get("/v1/chats/unread").get("unreadChatsCount") or 0)

    def send_message(self, chat_id: str | int, text: str | None = None, *, locked_text: Any = False, price: Any = 0,
                     media_files: Any = None, previews: Any = None, is_forward: bool = False,
                     reply_to_message_id: Any = None, tagged_users: Any = None, giphy_id: str | None = None,
                     rf_guest: Any = None, rf_partner: Any = None, auto_tag: bool = True) -> dict:
        text = relay_shim.outbound_text(text)
        asked = {"tagged_users": tagged_users, "locked_text": locked_text, "price": price, "media_files": media_files,
                 "previews": previews, "giphy_id": giphy_id, "is_forward": is_forward,
                 "reply_to_message_id": reply_to_message_id, "text": text}
        if refused := self.send_refusal(asked):
            raise _refusal(refused)
        if self.dm_method(asked) != "send_message":
            return self.send_media_message(chat_id, text, price=price, media_files=media_files, previews=previews)
        return self._post_message(chat_id, {"text": text}, text)

    @relay_shim.platform_live_check(_LIVE_CHECK_WHY)
    def unsend_message(self, message_id: str | int, with_user_id: str | int | None = None) -> dict:
        path = "/v1/chats/{user_uuid}/messages/{message_uuid}"
        if with_user_id is None:
            raise FanvueUnsupported("unsend_message")
        if not fanvue_ids.chat_holds(self._account_id, int(with_user_id), int(message_id)):
            raise FanvueNotFound("DELETE", path, 404, "message_not_in_chat")
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(with_user_id))
        message = fanvue_ids.to_uuid(self._account_id, "message", int(message_id))
        self._request("DELETE", path, path_params={"user_uuid": fan, "message_uuid": message})
        fanvue_ids.tombstone(self._account_id, "message", message)
        return {"success": True}

    def typing(self, chat_id: str | int) -> None:
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        self._request("POST", "/v1/chats/{user_uuid}/typing", path_params={"user_uuid": fan}, json={}, shed=True)

    def mark_chat_read(self, chat_id: str | int) -> dict:
        self._mark(fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id)), True)
        return {"success": True}

    def mark_chat_unread(self, chat_id: str | int) -> dict:
        self._mark(fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id)), False)
        return {"success": True}

    def mute_chat(self, chat_id: str | int) -> dict:
        return self._mute(chat_id, True)

    def unmute_chat(self, chat_id: str | int) -> dict:
        return self._mute(chat_id, False)

    def _mute(self, chat_id: str | int, muted: bool) -> dict:
        fan = fanvue_ids.to_uuid(self._account_id, "fan", int(chat_id))
        self._request("PATCH", "/v1/chats/{user_uuid}", path_params={"user_uuid": fan}, json={"isMuted": muted})
        return {"success": True}

    def _mark(self, fan: str, read: bool, prio: int | None = None, go: Callable[[], bool] | None = None) -> bool:
        try:
            self._request("PATCH", "/v1/chats/{user_uuid}", path_params={"user_uuid": fan}, json={"isRead": read},
                          prio=prio, go=go)
        except FanvueUnwanted:
            return False
        return True

    def mark_all_chats_read(self, *, on_batch: Callable[[list[int | str | None]], None],
                            wanted: Callable[[int | str | None], bool]) -> dict:
        seen: set[str] = set()
        cursors: set[str] = set()
        batches: list[list[str]] = []
        cursor = None
        complete = True
        while True:
            query = {"filter": "unread", "size": PAGE_MAX, **({"cursor": cursor} if cursor else {})}
            page = self._request("GET", "/v1/chats", query=query, prio=P3)
            batch = []
            for chat in page.get("data") or []:
                if (fan := (chat.get("user") or {}).get("uuid")) and fan not in seen:
                    seen.add(fan)
                    batch.append(fan)
            if batch:
                batches.append(batch)
            if not (cursor := page.get("nextCursor")):
                break
            if cursor in cursors:
                complete = False
                log.warning("fanvue mark-all cursor repeated account=%s", self._account_id)
                break
            cursors.add(cursor)

        failed = 0
        for batch in batches:
            landed: list[str] = []
            try:
                for fan in batch:
                    try:
                        if self._mark(fan, True, P3, go=lambda f=fan: wanted(self._person(f))):
                            landed.append(fan)
                    except FanvueAuthDead:
                        raise
                    except FanvueAPIError:
                        failed += 1
                        log.warning("fanvue mark-all PATCH failed account=%s", self._account_id, exc_info=True)
            finally:
                on_batch([self._person(u) for u in landed])
        return {"success": complete and failed == 0, "failed": failed}

    def _message_row(self, alias: int, m: dict) -> dict:
        kind = m.get("type")
        cents = ((m.get("pricing") or {}).get("USD") or {}).get("price") or 0
        row = {"id": alias, "text": m.get("text") or "", "fromUser": {"id": self._person((sender := m.get("sender") or {}).get("uuid")), "username": sender.get("handle")},
                "createdAt": m["sentAt"], "isFree": not cents, "price": cents / 100 if cents else 0, "isOpened": not cents or bool(m.get("purchasedAt")),
                "isTip": kind == "TIP", "isFromQueue": from_queue(kind), "media": [], "mediaCount": _media_count(m),
                "previews": [fanvue_ids.to_alias(self._account_id, "media", u)]
                if isinstance(u := m.get("mediaPreviewUuid"), str) and u else []}
        if row["isFromQueue"] is None:
            del row["isFromQueue"]
        return row

    def _message_media(self, fan: str, row: dict, m: dict) -> None:
        declared = list(dict.fromkeys(u for u in m.get("mediaUuids") or [] if isinstance(u, str)))
        got: dict[str, dict] = {}
        try:
            for n in range(0, len(declared), MESSAGE_MEDIA_MAX):
                chunk = declared[n:n + MESSAGE_MEDIA_MAX]
                body = self._get("/v1/chats/{user_uuid}/messages/{message_uuid}/media",
                                 {"mediaUuids": ",".join(chunk), "variants": _VAULT_VARIANTS},
                                 user_uuid=fan, message_uuid=m["uuid"])
                results = body.get("results") if isinstance(body, dict) else None
                if not isinstance(results, dict):
                    raise ValueError("malformed message media body")
                got |= {u: i for u in chunk if isinstance(i := results.get(u), dict) and i.get("uuid") == u}
            media = [self._media_item(got[u]) for u in declared if u in got]
            if declared and not media:
                raise ValueError("no declared media resolved")
        except FanvueAuthDead:
            raise
        except FanvueRateLimited as e:
            if e.code == "admission_shed":
                raise
            log.warning("fanvue_message_media_failed account=%s", self._account_id, exc_info=True)
            return
        except Exception:
            log.warning("fanvue_message_media_failed account=%s", self._account_id, exc_info=True)
            return
        self._put_media(row, media)

    def _thread_media(self, fan: str, pairs: list[tuple[dict, dict]]) -> None:
        if not pairs:
            return
        senders = {m["uuid"]: (m.get("sender") or {}).get("uuid") for _row, m in pairs}
        oldest = min(fanvue_ids.iso_ms(m["sentAt"]) for _row, m in pairs)
        try:
            items = self._walk(
                "/v1/chats/{user_uuid}/media", {"limit": PAGE_MAX},
                lambda i: isinstance(i, dict) and isinstance(i.get("uuid"), str) and isinstance(i.get("messageUuid"), str)
                and i["messageUuid"] in senders and i.get("ownerUuid") == senders[i["messageUuid"]],
                stop=lambda data: any(isinstance(i, dict) and i.get("sentAt") and fanvue_ids.iso_ms(i["sentAt"]) < oldest
                                      for i in data),
                user_uuid=fan)
            found: dict[str, dict[str, dict]] = {}
            for i in items:
                found.setdefault(i["messageUuid"], {}).setdefault(i["uuid"], i)
            media = [[self._media_item(i) for i in found.get(m["uuid"], {}).values()] for _row, m in pairs]
        except FanvueAuthDead:
            raise
        except FanvueRateLimited as e:
            if e.code == "admission_shed":
                raise
            log.warning("fanvue_message_media_failed account=%s", self._account_id, exc_info=True)
            return
        except Exception:
            log.warning("fanvue_message_media_failed account=%s", self._account_id, exc_info=True)
            return
        for (row, _m), items in zip(pairs, media):
            self._put_media(row, items)

    @staticmethod
    def _put_media(row: dict, media: list[dict]) -> None:
        row["media"] = media
        row["mediaCount"] = len(media)

    def _walk(self, path: str, query: dict[str, Any], keep, want: int | None = None, get=None, stop=None,
              gone: str | None = None, **path_params: str) -> list[dict]:
        rows: list[dict] = []
        q = {**query}
        seen: set[str] = set()
        for _ in range(WALK_PAGE_CAP):
            try:
                page = (get or self._get)(path, q, **path_params)
            except FanvueNotFound:
                if gone is None or "cursor" not in q:
                    raise
                raise relay_shim.ListGone(gone) from None
            data = page.get("data") or []
            rows += [r for r in data if keep(r)]
            cursor = page.get("nextCursor")
            if cursor is None or (want is not None and len(rows) >= want) or (stop is not None and stop(data)):
                break
            if cursor in seen:
                # ASSUMPTION: a cycle over empty pages stays an empty answer (ticket 19's stuck-cursor case); a cycle after rows would repeat them, so it fails. Overturned by the coordinator wanting every cycle to fail.
                if rows:
                    raise FanvueUnavailable("GET", path, 200, "walk_cursor_cycle")
                break
            seen.add(cursor)
            q["cursor"] = cursor
        else:
            raise FanvueUnavailable("GET", path, 200, "walk_page_cap")
        return rows

    def _masses(self) -> list[dict]:
        # ASSUMPTION: send order needs every SCHEDULED mass (Fanvue lists newest-created first, no status filter), so this walks to the last cursor; ticket 23's Admission prices it.
        return self._walk("/v1/chats/mass-messages", {"size": PAGE_MAX}, lambda m: m.get("uuid"))

    def _scheduled_masses(self, masses: list[dict] | None = None) -> list[dict]:
        rows = [m for m in (self._masses() if masses is None else masses)
                if m.get("status") == "SCHEDULED" and m.get("scheduledAt")]
        return sorted(rows, key=lambda m: fanvue_ids.iso_ms(m["scheduledAt"]))

    def _unpublished_posts(self, keep=lambda p: True, want: int | None = None) -> list[dict]:
        return self._walk("/v1/posts", {"size": PAGE_MAX, "includeUnpublished": "true"},
                          lambda p: p.get("uuid") and not p.get("publishedAt") and keep(p), want)

    def _mass_item(self, m: dict) -> dict:
        alias = fanvue_ids.to_alias(self._account_id, "mass", m["uuid"])
        cents = m.get("price") or 0
        return {"id": alias, "type": "chat", "publishDateTime": m["scheduledAt"], "createdDateTime": m.get("createdAt"),
                "entity": {"responseType": "message", "id": alias, "text": m.get("text") or "",
                           "rawText": m.get("text") or "", "price": cents / 100, "isFree": not cents,
                           "mediaCount": len(m.get("mediaUuids") or []), "scheduledAt": m["scheduledAt"],
                           "isFromQueue": True, "queueId": alias, "isMediaReady": True}}

    def _post_item(self, p: dict) -> dict:
        alias = fanvue_ids.to_alias(self._account_id, "post", p["uuid"])
        when = p.get("publishAt")
        return {"id": alias, "type": "post", "publishDateTime": when, "createdDateTime": p.get("createdAt"),
                "entity": {"responseType": "post", "id": alias, "text": p.get("text") or "",
                           "rawText": p.get("text") or "", "price": (p.get("price") or 0) / 100,
                           "mediaCount": len(p.get("mediaUuids") or []), "scheduledAt": when,
                           # ASSUMPTION: OnlyFans postedAt on an unpublished post equals its createdDateTime (queue-saved-post-item.json), so Fanvue createdAt fills it; overturned by a Manager read of postedAt.
                           "postedAt": p.get("createdAt"),
                           "isPinned": bool(p.get("isPinned")), "isPublishedWithPeriod": when is None,
                           "isMediaReady": True}}

    def schedules(self, *, publish_date: str | None = None, publish_date_end: str | None = None,
                  time_zone: str = "UTC", limit: int = 50, mass_limit: int = 0, **_ignored: Any) -> dict:
        now = (datetime.now(timezone.utc) - _EPOCH) // timedelta(milliseconds=1)
        posts = self._unpublished_posts(lambda p: p.get("publishAt") and fanvue_ids.iso_ms(p["publishAt"]) > now)
        scheduled = self._scheduled_masses()
        items = [self._mass_item(m) for m in scheduled] + [self._post_item(p) for p in posts]
        zone = ZoneInfo(time_zone)

        def day(item: dict) -> str:
            return datetime.fromisoformat(item["publishDateTime"].replace("Z", "+00:00")).astimezone(zone).date().isoformat()

        items = [i for i in items if (publish_date is None or day(i) >= publish_date)
                 and (publish_date_end is None or day(i) <= publish_date_end)]
        items.sort(key=lambda i: fanvue_ids.iso_ms(i["publishDateTime"]))
        page = {"list": items[:limit], "hasMore": len(items) > limit}
        if mass_limit:
            page["massQueue"] = {
                "list": [self._queue_row(m) for m in scheduled[:mass_limit]],
                "partial": len(scheduled) > mass_limit or (
                    len(scheduled) == mass_limit and bool(self._sent_runs(0, 1))),
            }
        return page

    def schedules_later_post(self, *, limit: int = 50, **_ignored: Any) -> dict:
        posts = self._unpublished_posts(lambda p: not p.get("publishAt"), limit + 1)
        return {"list": [self._post_item(p) for p in posts[:limit]], "hasMore": len(posts) > limit,
                "syncInProcess": False}

    def scheduled_messages(self, *, limit: int = 10, offset: int = 0) -> dict:
        masses = self._masses()
        scheduled = self._scheduled_masses(masses)
        rows = [self._queue_row(m) for m in scheduled[offset:offset + limit]]
        room = limit - len(rows)
        runs = self._sent_runs(max(0, offset - len(scheduled)), room + 1)
        upstream = {m["uuid"]: m for m in masses}
        rows += self._sent_rows(runs[:room], upstream)
        return {"list": rows, "hasMore": len(scheduled) > offset + limit or len(runs) > room}

    def _list_aliases(self, lists: dict | None) -> list[str]:
        return [str(fanvue_ids.to_alias(self._account_id, "list", list_ref(kind, k)))
                for kind, part in LIST_FIELDS.items() for k in (lists or {}).get(part) or []]

    def _queue_row(self, m: dict) -> dict:
        return {"id": str(fanvue_ids.to_alias(self._account_id, "mass", m["uuid"])), "text": m.get("text") or "",
                "scheduledDate": m["scheduledAt"], **self._mass_fields(m)}

    def _mass_fields(self, m: dict) -> dict:
        cents = m.get("price") or 0
        media = m.get("mediaUuids") or []
        return {"price": cents / 100, "isFree": not cents, "mediaCount": len(media),
                "media": [{"id": fanvue_ids.to_alias(self._account_id, "media", u)} for u in media],
                "userLists": self._list_aliases(m.get("includedLists")),
                "excludedLists": self._list_aliases(m.get("excludedLists"))}

    def notifications(self, *, limit: int = 10, offset: int = 0, type: str | None = None,
                      related_user: int | None = None, include_counts: bool = False, **_ignored: Any) -> dict:
        codes = None
        if type:
            if type == "payout":
                raise FanvueUnsupported("notifications_payout", "Fanvue has no payout notification type")
            codes = _NOTIFICATION_TABS.get(type)
            if codes is None:
                raise FanvueUnsupported("notifications_type", f"no Fanvue event type for tab {type!r}")
        want = offset + limit + 1
        server_filtered = not include_counts and (codes is None or len(codes) == 1) and related_user is None
        query: dict[str, Any] = {"limit": min(NOTIFICATION_PAGE_MAX, want) if server_filtered else NOTIFICATION_PAGE_MAX}
        if not include_counts and codes is not None and len(codes) == 1:
            query["eventType"] = codes[0]

        def keep(n: dict) -> bool:
            return bool(n.get("uuid")) and (codes is None or n.get("eventType") in codes) and (
                related_user is None or self._person((n.get("originator") or {}).get("uuid")) == related_user)

        latest: list[dict] = []
        matched = 0

        def keep_and_collect(n: dict) -> bool:
            nonlocal matched
            if len(latest) < NOTIFICATION_PAGE_MAX:
                latest.append(n)
            yes = keep(n)
            matched += yes
            return yes

        if include_counts:
            kept = self._walk("/v1/notifications", query, keep_and_collect,
                              stop=lambda _: len(latest) >= NOTIFICATION_PAGE_MAX and matched >= want)
        else:
            kept = self._walk("/v1/notifications", query, keep, want)
        page = {"list": [self._notification_row(n) for n in kept[offset:offset + limit]],
                "hasMore": len(kept) > offset + limit}
        if include_counts:
            page["counts"] = self._notification_counts(latest)
        return page

    def notifications_count(self, **_ignored: Any) -> dict:
        # ASSUMPTION: unread counts cover the newest 100 notifications only (Fanvue has no count endpoint); overturned if the Manager needs exact counts beyond 100.
        rows = self._walk("/v1/notifications", {"limit": NOTIFICATION_PAGE_MAX}, lambda n: True,
                          NOTIFICATION_PAGE_MAX)[:NOTIFICATION_PAGE_MAX]
        return self._notification_counts(rows)

    @staticmethod
    def _notification_counts(rows: list[dict]) -> dict:
        counts = {"all": 0, **dict.fromkeys(_NOTIFICATION_TABS, 0)}
        for n in rows:
            if n.get("isRead") is False:
                counts["all"] += 1
                if tab := _NOTIFICATION_TYPE.get(n.get("eventType")):
                    counts[tab] += 1
        return counts

    def _notification_row(self, n: dict) -> dict:
        code = n.get("eventType")
        who = n.get("originator") or {}
        name = who.get("displayName") or who.get("handle") or ""
        label = _NOTIFICATION_LABELS.get(code, "notification")
        data = n.get("data") or {}
        said = data.get("text")
        if code in _PRICED_LABELS:
            name, said = name.replace("$", ""), said.replace("$", "") if isinstance(said, str) else None
            if (cents := self._shown_cents(code, data)) is not None:
                label = _PRICED_LABELS[code].format(f"${cents // 100}.{cents % 100:02d}")
        text = f"{name} {label}".strip() if name else label[0].upper() + label[1:]
        user = None
        if who.get("uuid"):
            user = {"id": self._person(who["uuid"]), "name": who.get("displayName"), "username": who.get("handle"),
                    "avatar": who.get("avatarUrl")}
        return {"id": int.from_bytes(hashlib.sha256(n["uuid"].encode()).digest()[:8], "big") >> 12,
                "type": _NOTIFICATION_TYPE.get(code, f"fanvue:{code}"), "text": f"{text}: {said}" if said else text,
                "createdAt": n.get("createdAt"), "isRead": bool(n.get("isRead")), "user": user}

    def _shown_cents(self, code: int, data: dict) -> int | None:
        import fanvue_revenue
        import platforms

        cents = data.get("price")
        kind = "tip" if code == 11 else _PURCHASE_KIND.get(data.get("purchase_type"))
        if (type(cents) is not int or cents <= 0 or kind not in _PRICE_PROVEN
                or kind not in fanvue_revenue.BANKING_SOURCES):
            return None
        held = _PRICE_PROVEN[kind]
        return None if held and platforms.lack_refusal(self._account_id, platforms.Lack[held]) else cents

    def vault_media(self, *, limit: int = 24, offset: int = 0, type: str = "all", list_id: int | None = None,
                    sort: str = "desc", field: str = "recent", query: str | None = None,
                    before_publish_date: str | None = None) -> dict:
        if sort != "desc" or field != "recent" or query or before_publish_date:
            raise FanvueBlocked("vault_media", _NOT_BUILT_WHY)
        if type == "gif":
            raise FanvueUnsupported("vault_media_gif", "Fanvue media has no gif type")
        want = offset + limit + 1
        q: dict[str, Any] = {"size": min(PAGE_MAX, want), "status": "ready", "variants": _VAULT_VARIANTS}
        if type != "all":
            q["mediaType"] = _MEDIA_KIND[f"{type}s"]
        if list_id is not None:
            q["folderName"] = self._folder(list_id)
        rows = self._walk("/v1/media", q, lambda m: m.get("uuid") and m.get("mediaType") in _OF_MEDIA_TYPE, want)
        if list_id is not None and self._folder(list_id) != q["folderName"]:
            raise fanvue_ids.UnknownAlias(f"Fanvue folder {list_id} moved during the read")
        return {"list": [self._vault_item(m) for m in rows[offset:offset + limit]], "hasMore": len(rows) > offset + limit}

    def vault_media_by_id(self, media_id: int) -> dict:
        uuid = fanvue_ids.to_uuid(self._account_id, "media", media_id)
        m = self._get("/v1/media/{uuid}", {"variants": _VAULT_VARIANTS}, uuid=uuid)
        if m.get("mediaType") not in _OF_MEDIA_TYPE:
            raise FanvueNotFound("GET", "/v1/media/{uuid}", 404, "not_found")
        return self._vault_item(m)

    def _vault_item(self, m: dict) -> dict:
        by_kind = {v.get("variantType"): v for v in m.get("variants") or []}
        main = by_kind.get("main") or {}

        def file(v: dict) -> dict:
            return {"url": v.get("url"), "width": v.get("width"), "height": v.get("height")}

        item = {"id": fanvue_ids.to_alias(self._account_id, "media", m["uuid"]),
                "type": _OF_MEDIA_TYPE[m["mediaType"]], "isReady": m.get("status") == "ready",
                "canView": True, "hasError": m.get("status") == "error", "createdAt": m.get("createdAt"),
                "files": {"thumb": file(by_kind.get("thumbnail") or main),
                          "squarePreview": file(by_kind.get("thumbnail_gallery") or by_kind.get("thumbnail") or main),
                          "preview": file(main), "full": file(main)}}
        if main.get("lengthMs"):
            item["duration"] = round(main["lengthMs"] / 1000)
        return item

    def vault_lists(self, *, view: str = "main", limit: int = 10, offset: int = 0, query: str | None = None) -> dict:
        if query:
            raise FanvueBlocked("vault_lists", _NOT_BUILT_WHY)
        want = offset + limit + 1
        names_only = view == "names"
        rows = self._walk("/v1/vault/folders", {"size": min(PAGE_MAX, want)}, lambda f: f.get("name"), want,
                          get=self._folder_index_page if names_only else None)
        page = rows[offset:offset + limit]
        return {"list": page if names_only else [self._folder_row(f["name"]) for f in page],
                "hasMore": len(rows) > offset + limit}

    def _folder_index_page(self, path: str, query: dict) -> dict:
        return self._folder_read(path, lambda page: {
            **page, "data": [self._folder_identity(f["name"]) for f in page.get("data") or [] if f.get("name")],
        }, query=query)

    def _folder_identity(self, name: str) -> dict:
        return {"id": fanvue_ids.to_alias(self._account_id, "vault_folder", name), "type": "custom", "name": name}

    def _folder_row(self, name: str) -> dict:
        return self._folder_read("/v1/vault/folders/{name}", lambda detail: {
            **self._folder_identity(name), "hasMedia": bool(detail.get("mediaCount")),
            "mediaCount": detail.get("mediaCount") or 0,
        }, path_params={"name": name})

    def _folder_read(self, path: str, shape: Callable[[dict], dict], **kwargs: Any) -> dict:
        lock, held = folder_lock(self._account_id), []

        def lock_after_admission() -> bool:
            if not held:
                lock.acquire()
                held.append(True)
            return True
        try:
            return shape(self._request("GET", path, go=lock_after_admission, **kwargs))
        finally:
            if held:
                lock.release()

    def _list_row(self, key: str, kind: str, name: str | None, count: int | None) -> dict:
        own = kind == "custom"
        return {"id": fanvue_ids.to_alias(self._account_id, "list", key), "type": kind, "name": name,
                "usersCount": count or 0, "canUpdate": own, "canDelete": own, "canAddUsers": own, "canManageUsers": own}

    def _custom_rows(self, keep=lambda cl: True, want: int | None = None) -> list[dict]:
        rows = self._walk("/v1/chats/lists/custom", {"size": min(PAGE_MAX, want or PAGE_MAX)},
                          lambda cl: cl.get("uuid") and keep(cl), want)
        return [self._list_row(cl["uuid"], "custom", cl.get("name"), cl.get("membersCount")) for cl in rows]

    def _smart_rows(self) -> list[dict]:
        return [self._list_row(sl["uuid"], "smart", sl.get("name"), sl.get("count"))
                for sl in self._get("/v1/chats/lists/smart") if sl.get("uuid")]

    def _dynamic_rows(self) -> list[dict]:
        body = self._dynamic_get("/v1/chats/lists/dynamic")
        rows = body if isinstance(body, list) else body.get("data") or []
        return [self._list_row(list_ref("dynamic", dl["uuid"]), "smart", dl.get("name"), dl.get("membersCount"))
                for dl in rows if dl.get("uuid")]

    def get_lists(self, *, limit: int = 20, offset: int = 0) -> dict:
        want = offset + limit + 1
        rows = self._custom_rows(want=want)
        gaps: list[str] = []
        if len(rows) < want:
            rows += self._smart_rows()
        if len(rows) < want:
            try:
                rows += self._dynamic_rows()
            except FanvueUnsupported:
                gaps.append("platform_lacks:dynamic_lists")
        page = {"list": rows[offset:offset + limit], "hasMore": len(rows) > offset + limit}
        return {**page, "gaps": gaps} if gaps else page

    def _dynamic_get(self, path: str, query: dict[str, Any] | None = None, **path_params: str) -> dict | list:
        try:
            page = self._get(path, query, **path_params)
        except FanvueAPIError as e:
            if e.status == 403 and e.code == "FORBIDDEN":
                raise FanvueUnsupported("dynamic_lists", "Fanvue answers 403 FORBIDDEN to dynamic list reads") from e
            raise
        if isinstance(page, dict) and page.get("unavailable"):
            raise FanvueUnavailable("GET", path, 200, "dynamic_list_unavailable")
        return page

    def get_list(self, list_id: str | int) -> dict:
        kind, key = list_kind(self._account_id, list_id)
        if kind == "dynamic":
            dl = self._dynamic_get(DYNAMIC_PATH, list_uuid=key)
            return self._list_row(list_ref(kind, key), "smart", dl.get("name"), dl.get("membersCount"))
        rows = (self._smart_rows() if kind == "smart"
                else self._custom_rows(lambda cl: cl["uuid"].lower() == key, 1))
        if hit := next((r for r in rows if r["id"] == int(list_id)), None):
            return hit
        raise FanvueNotFound("GET", f"/v1/chats/lists/{kind}", 404, "not_found")

    def list_users_in(self, list_id: str | int, *, limit: int = 20, offset: int = 0, query: str | None = None) -> list:
        if query:
            raise FanvueBlocked("list_users_in", _NOT_BUILT_WHY)
        kind, key = list_kind(self._account_id, list_id)
        want = offset + limit
        size = {"size": min(PAGE_MAX, want)}
        keep = lambda u: u.get("uuid")  # noqa: E731
        gone = f"list {list_id} is not on Fanvue"
        if kind == "smart":
            rows = self._walk("/v1/chats/lists/smart/{slug}", size, keep, want, gone=gone, slug=key)
        elif kind == "custom":
            rows = self._walk("/v1/chats/lists/custom/{list_uuid}", size, keep, want, gone=gone, list_uuid=key)
        else:
            rows = self._walk("/v1/chats/lists/dynamic/{list_uuid}/members", {}, keep, want, self._dynamic_get,
                              gone=gone, list_uuid=key)
        return [{"id": self._person(u["uuid"]), "name": u.get("displayName"), "username": u.get("handle")}
                for u in rows[offset:offset + limit]]

    def subscribers_top(self, *, by: str = "total", start: str | None = None, end: str | None = None,
                        offset: int = 0, **_ignored: Any) -> dict:
        if by == "streams":
            raise FanvueUnsupported("subscribers_top_streams", "Fanvue has no streams")
        if by == "subscribes":
            raise FanvueBlocked("subscribers_top_subscribes", _NOT_BUILT_WHY)
        if by == "tips":
            raise FanvueBlocked("subscribers_top_tips", _NOT_BUILT_WHY)
        if by == "messages":
            raise FanvueBlocked("subscribers_top_messages", _NOT_BUILT_WHY)
        if by == "post":
            raise FanvueBlocked("subscribers_top_post", _NOT_BUILT_WHY)
        want = offset + TOP_PAGE + 1
        fans: set[str] = set()

        def first_seen(r: dict) -> bool:
            fan = (r.get("user") or {}).get("uuid")
            if not fan or fan in fans:
                return False
            fans.add(fan)
            return True

        rows = self._walk("/v1/insights/top-spenders", {"size": min(PAGE_MAX, want), **_window(start, end)},
                          first_seen, want)
        return {"users": [self._spender(r) for r in rows[offset:offset + TOP_PAGE]],
                "hasMore": len(rows) > offset + TOP_PAGE}

    def _spender(self, r: dict) -> dict:
        u = r["user"]
        # ASSUMPTION: totalSumm is Fanvue's gross (OnlyFans top-fan sums are gross); the per-source Summs are left out, Fanvue's row has none; overturned by the Manager reading net.
        return {"id": self._person(u["uuid"]), "name": u.get("nickname") or u.get("displayName"),
                "username": u.get("handle"), "avatar": u.get("avatarUrl"),
                "subscribedOnData": {"totalSumm": (r.get("gross") or 0) / 100}}

    def earnings(self, *, start: datetime | None = None, end: datetime | None = None, cursor: str | None = None,
                 order_ids: Sequence[str] = ()) -> dict:
        query: dict[str, Any] = {"size": PAGE_MAX}
        for key, at in (("startDate", start), ("endDate", end)):
            if at is not None:
                query[key] = _iso((at - _EPOCH) // timedelta(milliseconds=1))
        if order_ids:
            query["transactionOrderIds"] = ",".join(order_ids)
        if cursor:
            query["cursor"] = cursor
        path = EARNINGS_PATH
        try:
            body = self._get(path, query)
        except ValueError:
            raise self._tag(FanvueAPIError("GET", path, 200, "invalid_json")) from None
        rows = body.get("data") if isinstance(body, dict) else None
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise self._tag(FanvueAPIError("GET", path, 200, "malformed"))
        return {"rows": rows, "next_cursor": body.get("nextCursor")}

    def subscribers_chart(self, *, start: str | None = None, end: str | None = None, by: str | None = None,
                          **_ignored: Any) -> dict:
        if by == "renew":
            raise FanvueBlocked("subscribers_chart_renew", _NOT_BUILT_WHY)
        rows = sorted(self._walk("/v1/insights/subscribers", {"size": PAGE_MAX, **_window(start, end)},
                                 lambda r: r.get("date")), key=lambda r: _instant(r["date"]))
        # ASSUMPTION: total (subscription earnings) and delta stay null, the subscribers insight carries no money or prior period; overturned by the Manager needing them.
        return {"subscribes": [{"date": r["date"], "count": r.get("newSubscribersCount") or 0} for r in rows],
                "subscribers": sum(r.get("newSubscribersCount") or 0 for r in rows), "total": None, "delta": None}

    def fan_retention_summary(self, *, periods: int = 6) -> dict:
        body = self._get("/v1/insights/fan-retention-summary", {"periods": periods})
        return {"snapshots": [{k: v / 100 if k in _RETENTION_CENTS and v is not None else v for k, v in s.items()}
                              for s in body.get("snapshots") or []]}

    def spending(self, *, start: str | None = None, end: str | None = None, cursor: str | None = None) -> dict:
        query = {"size": PAGE_MAX, **_window(start, end), **({"cursor": cursor} if cursor else {})}
        body = self._get("/v1/insights/spending", query)
        upstream = body.get("nextCursor")
        relay = None if upstream is None else base64.urlsafe_b64encode(upstream.encode()).decode().rstrip("=")
        return {"list": [self._spend(r) for r in body.get("data") or []], "nextCursor": relay,
                "hasMore": upstream is not None}

    def _spend(self, r: dict) -> dict:
        u = r.get("user")
        return {"date": r.get("date"), "gross": (r.get("gross") or 0) / 100, "net": (r.get("net") or 0) / 100,
                "total": (r.get("total") or 0) / 100, "currency": r.get("currency"), "source": r.get("source"),
                "postId": fanvue_ids.to_alias(self._account_id, "post", r["postUuid"]) if r.get("postUuid") else None,
                "user": {"id": self._person(u["uuid"]), "name": u.get("nickname") or u.get("displayName"),
                         "username": u.get("handle")} if u else None}

    def tracking_links(self, *, offset: int = 0, **_ignored: Any) -> dict:
        rows = self._walk("/v1/tracking-links", {"limit": PAGE_MAX}, lambda r: r.get("uuid"))
        return {"list": [self._link(r) for r in rows[offset:]], "hasMore": False}

    def _link(self, r: dict) -> dict:
        return {"id": fanvue_ids.to_alias(self._account_id, "tracking_link", r["uuid"]), "campaignCode": None,
                "campaignName": r.get("name"), "url": r.get("linkUrl"), "countTransitions": r.get("clicks"),
                "countSubscribers": (r.get("engagement") or {}).get("acquiredSubscribers"),
                "createdAt": r.get("createdAt"), "endDate": None, "isDeleted": False, "source": "fanvue"}

    def campaign_claimers(self, campaign_id: int, *, offset: int = 0, **_ignored: Any) -> dict:
        link = fanvue_ids.to_uuid(self._account_id, "tracking_link", campaign_id)
        rows = self._walk("/v1/tracking-links/{link}/users", {"limit": PAGE_MAX}, lambda r: r.get("uuid"), link=link)
        return {"list": [{"id": self._person(u["uuid"]), "name": u.get("nickname") or u.get("displayName"),
                          "username": u.get("handle")} for u in rows[offset:]], "hasMore": False}

    proxy_label = None
    proxy_url = None

    def egress_ip(self) -> None:
        return None


TOP_PAGE = 10
_DAY_MS = 86_400_000
_RETENTION_CENTS = frozenset({"revenueCurrent", "revenuePrevious", "revenueRetained", "revenueLost", "revenueNewFans",
                              "revenueReactivatedFans", "ltvSimple", "ltvWeighted"})
NOTIFICATION_PAGE_MAX = 100
# ASSUMPTION: 200 upstream pages cover any one walk; overturned if a Creator has more than 10k items in one walk.
WALK_PAGE_CAP = 200
MESSAGE_MEDIA_MAX = 20
_NOTIFICATION_TABS = {"commented": (6,), "favorited": (7,), "purchases": (9,), "subscribed": (10,), "tip": (11,),
                      "followed": (12,), "promotion": (14, 19), "account_health": (26,), "poll": (27,),
                      "at_risk": (28,)}
_NOTIFICATION_TYPE = {code: tab for tab, codes in _NOTIFICATION_TABS.items() for code in codes}
# ASSUMPTION: label wording is ours (the OpenAPI names no labels; Fansly label precedent, rung 3); overturned by the Manager's copy.
_NOTIFICATION_LABELS = {6: "commented on your post", 7: "liked your post", 9: "purchased your content",
                        10: "subscribed", 11: "sent a tip", 12: "followed you", 14: "promotion",
                        19: "promotion payment", 26: "account health update", 27: "poll update",
                        28: "fan at risk"}
_PRICED_LABELS = {9: "purchased your content for {}", 11: "sent you a {} tip"}
# The strip reads a money row's first "$n" as its amount: only a banked kind whose price matched its gross live (113).
_PRICE_PROVEN = {"ppv_message": None, "ppv_post": None, "tip": "TIP_LEDGER"}
_PURCHASE_KIND = {"message": "ppv_message", "post": "ppv_post"}
_VAULT_VARIANTS = "main,thumbnail,thumbnail_gallery"


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class BatchPage(dict):
    def __init__(self) -> None:
        super().__init__()
        self.more: set[int] = set()
        self.failed: set[int] = set()


def _media_count(m: dict) -> int:
    return len(m.get("mediaUuids") or []) or int(bool(m.get("hasMedia")))


def _iso(ms: int) -> str:
    return (_EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def _instant(text: str) -> int:
    d = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return ((d if d.tzinfo else d.replace(tzinfo=timezone.utc)) - _EPOCH) // timedelta(milliseconds=1)


def _window(start: str | None, end: str | None) -> dict[str, str]:
    q = {}
    if start:
        q["startDate"] = _iso(_instant(start))
    if end:
        # OnlyFans sends an inclusive last second or last day; Fanvue's endDate is exclusive.
        q["endDate"] = _iso(_instant(end) + (_DAY_MS if len(end.strip()) == 10 else 1000))
    return q


BLOCKED_WRITES = (
    "block_user", "cancel_scheduled", "cancel_scheduled_mass_message", "delete_promo",
)

NOT_BUILT = (
    "add_link_claimers_to_list", "campaigns_chart", "campaigns_stats", "chargebacks",
    "chargebacks_chart", "chargebacks_ratio", "clear_list", "comment_on_post", "create_story",
    "create_tracking_link", "create_trial_link", "delete_story", "delete_tracking_link", "delete_trial_link",
    "edit_post", "edit_queued_message", "engagement_messages", "finish_promo",
    "get_post", "get_user", "hide_vault_media", "iter_online_subscribers",
    "list_posts", "list_users", "mass_message_buyers", "mass_message_history",
    "message_templates", "my_start_date", "my_stories_archive", "pin_post", "post_comments",
    "post_message", "post_stats", "post_story", "post_story_from_url", "post_users", "promotions",
    "publish_schedule", "queued_message", "recent_expired_subscribers", "save_queued_post", "set_reply_on_subscribe",
    "set_subscription_discount", "stories_feed", "subscribers_latest",
    "subscription_counts_all", "tracking_links_sorted",
    "trial_links", "trial_links_sorted", "unblock_user", "unpin_post", "update_subscription",
)

_POLICY_BAR = "no Fanvue API endpoint; web route barred by API policy §5.1.10"

UNSUPPORTED = (
    "pin_message", "unpin_message", "unpin_all_messages", "get_pinned_messages", "like_message", "unlike_message",
    "search_chat", "gif_search", "gif_trending", "follow_user", "unfollow_user", "resubscribe_user",
    "payout_balances", "payout_check_receive", "payout_invoice", "payout_requests", "payouts_chart",
    "notifications_read", "vault_media_lookup_hash", "like_post", "schedules_later_chat",
    "set_vault_lists_custom_order", "sort_vault_lists",
    "add_social_button", "add_users_link", "archive_post", "block_stream_viewer", "bookmark_message", "bookmarks_all",
    "close_all_sessions", "countries", "create_bundle", "create_guest", "create_label", "delete_bundle", "delete_chat",
    "delete_social_button", "delete_users_link", "edit_bundle", "fans_activity", "following", "hide_chat",
    "hide_message", "highlight", "labels", "list_posts_in", "materialize_to_vault", "materialize_via_message",
    "messages_chart", "my_profile_stats", "my_settings", "my_stats_overview", "my_stats_top_posts",
    "notification_settings", "offer_claims", "patch_notification_settings", "patch_security_settings",
    "patch_story_settings", "performers_search", "posts_chart", "posts_top", "prepare_message", "promotions_chart",
    "promotions_stats", "put_security_settings", "qr_views", "referral_payouts", "referrals", "referrals_balance",
    "release_form_mentions", "release_forms", "request_payout", "reset_stream_key",
    "restrict_user", "schedule_message", "schedule_stream", "search_posts", "search_users", "sessions",
    "set_list_pinned_to_chat", "settings_story", "share_campaign_stats", "share_trial_stats", "social_buttons",
    "social_media_providers", "sort_labels", "stats_top", "stories_chart", "stories_top", "story_viewers", "streaks",
    "streaks_top", "stream_blocked_users", "stream_viewers", "streams_chart", "streams_feed", "streams_top",
    "subscription_bundles", "tagged_friend_users", "today_activity", "toggle_release_form",
    "tracking_links_shared_with_me", "trials_chart", "trials_shared_with_me", "trials_stats",
    "unblock_stream_viewer", "unhide_chat", "unlike_post", "unrestrict_user", "unshare_campaign_stats",
    "update_profile", "update_withdrawal_period", "upload_claim", "user_highlights", "user_photos", "user_stories",
    "user_streams", "user_videos", "users_links",
)


def _marked(name: str, marker, why: str):
    def stub(self, *_a: Any, **_k: Any) -> Any: ...
    stub.__name__ = stub.__qualname__ = name
    return marker(why)(stub)


for _name in BLOCKED_WRITES:
    setattr(FanvueShimClient, _name, _marked(_name, platform_blocked, _BLOCKED_WHY))
for _name in NOT_BUILT:
    setattr(FanvueShimClient, _name, _marked(_name, platform_blocked, _NOT_BUILT_WHY))
for _name in UNSUPPORTED:
    setattr(FanvueShimClient, _name, _marked(_name, platform_unsupported, _POLICY_BAR))
for _name in ("create_post", "delete_post"):
    setattr(FanvueShimClient, _name, platform_refused(POSTS_WHY)(getattr(VaultMixin, _name)))
FanvueShimClient.schedule_mass_message = _marked(
    "schedule_mass_message", platform_unsupported,
    "Fanvue picks a scheduled mass's recipients again at send time, after our audience check")
