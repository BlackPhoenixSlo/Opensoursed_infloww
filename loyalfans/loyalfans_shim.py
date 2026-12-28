from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, NoReturn

import loyalfans_ids as ids
import relay_shim
import send_tripwire
import sends_inflight
from loyalfans_client import LoyalFansClient, LoyalFansNotSent, nothing_sent
from loyalfans_refused import REFUSED
from loyalfans_session import BAD_GATEWAY, LoyalFansAPIError, LoyalFansSession
from loyalfans_thread import Walk, sent_ms, walk

log = logging.getLogger("of-relay.loyalfans.shim")

CONFIRM_AFTER_S = (1, 3, 8)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class LoyalFansBlocked(LoyalFansAPIError):
    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message, status_code=501)
        self.reason = reason


platform_blocked = relay_shim.refusing_marker(
    "platform_blocked", lambda name, reason: LoyalFansBlocked(f"{name}: {reason}", reason=f"not_built:{name}"),
    log.info, "loyalfans", "refused")


def _iso(ms: int) -> str:
    return (_EPOCH + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds")


def _dict(raw: Any) -> dict[str, Any]:
    return raw if isinstance(raw, dict) else {}


def _user(alias: str, u: dict[str, Any]) -> dict[str, Any]:
    images = _dict(_dict(u.get("profile_photo")).get("images"))
    return {"id": alias, "name": u.get("display_name") or u.get("name") or "", "username": u.get("slug") or "",
            "avatar": images.get("medium") or images.get("original"), "isOnline": u.get("is_online") is True or None}


def _media(m: dict[str, Any]) -> list[dict[str, Any]]:
    items = m.get("media")
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def _price(raw: Any) -> float | None:
    return raw if type(raw) in (int, float) and 0 < raw < float("inf") else None


def _money(m: dict[str, Any]) -> dict[str, Any]:
    if m.get("own") is True:
        if m.get("is_lcm") is not True or (price := _price(m.get("price"))) is None:
            return {}
        return {"price": price, "isFree": False, "isOpened": m.get("is_locked") is False}
    if m.get("has_tips") is not True:
        return {}
    gross = _price(m.get("tips_gross_value"))
    return {"isTip": True, **({} if gross is None else {"tipAmount": gross})}


def _photo(x: dict[str, Any]) -> dict[str, Any]:
    info, locked = _dict(x.get("media_info")), x.get("is_locked") is not False
    photo = {"type": "photo", "canView": not locked, "width": info.get("width"), "height": info.get("height")}
    if not locked and (full := x.get("asset")):
        file = {"url": full}
        photo["files"] = {"full": file, "source": file, "preview": file, "thumb": {"url": x.get("image_cover") or full}}
    return photo


def _fan_of(row: dict[str, Any]) -> str:
    return ids.fan_key(_dict(row.get("partner")).get("uid"))


def _flag(row: dict[str, Any], key: str) -> bool:
    if type(row.get(key)) is not bool:
        raise LoyalFansAPIError(f"LoyalFans row: no usable {key}")
    return row[key]


def _usable(row: dict[str, Any]) -> bool:
    try:
        return bool(_fan_of(row)) and type(row.get("read")) is bool
    except ids.BadId:
        return False


def _last_uid(row: dict[str, Any]) -> str | None:
    try:
        return ids.message_key(_dict(row.get("last_message")).get("uid"))
    except ids.BadId:
        return None


def _last_second_ms(row: dict[str, Any]) -> int:
    sent = _dict(_dict(row.get("last_message")).get("sent_at"))
    if not isinstance(sent.get("date"), str) or sent.get("timezone") != "UTC":
        raise ids.BadId("LoyalFans inbox row: no usable sent_at")
    try:
        at = datetime.fromisoformat(sent["date"]).replace(tzinfo=timezone.utc)
    except ValueError:
        raise ids.BadId("LoyalFans inbox row: no usable sent_at") from None
    return (at - _EPOCH) // timedelta(seconds=1) * 1000


def _warn_left_out(what: str, count: int) -> None:
    if count:
        log.warning("loyalfans %s: %d unusable rows left out", what, count)


class LoyalFansShimClient:
    proxy_label: str | None = None
    proxy_url: str | None = None
    SEND_REFUSALS = {
        **{f: f"platform_lacks:{f}" for f in (
            "price", "locked_text", "media_files", "previews", "tagged_users", "reply_to_message_id", "rf_guest",
            "rf_partner", "auto_tag", "accept_consent")},
        "is_forward": "platform_lacks:forward_message", "giphy_id": "platform_lacks:gif_lookup",
        "text": "platform_lacks:text_length"}

    def __init__(self, session: LoyalFansSession, *, proxy_url: str | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 **kw: Any) -> None:
        self.proxy_url, self.session = proxy_url, session
        self._sleep, self._clock = sleep, clock
        self._client = LoyalFansClient(session, proxy_url=proxy_url, **kw)

    @property
    def account_id(self) -> str:
        return self._client.session.read()["uid"]

    @property
    def user_id(self) -> str:
        return self.account_id

    @property
    def timeout_s(self) -> float:
        return self._client.timeout

    def picture(self, url: str, *, timeout: float, headers: dict[str, str] | None = None) -> Any:
        return self._client.picture(url, timeout=timeout, headers=headers)

    def egress_ip(self) -> None:
        return None

    def fan_alias(self, uid: str) -> str:
        return ids.fan_alias(self.account_id, uid)

    def fan_uid(self, alias: str | int) -> str:
        return ids.fan_uid(self.account_id, alias)

    def me(self) -> dict[str, Any]:
        user = self._client.identity()
        return _user(user["uid"], user)

    def _chats(self) -> Iterator[dict[str, Any] | None]:
        met: set[str] = set()
        tokens: set[str] = set()
        token = None
        while True:
            rows, token = self._client.inbox(page_token=token)
            for row in reversed(rows):
                if not _usable(row):
                    yield None
                elif (fan := _fan_of(row)) not in met:
                    met.add(fan)
                    yield row
            if token is None:
                return
            if token in tokens:
                raise LoyalFansAPIError("LoyalFans inbox: the same page_token came twice")
            tokens.add(token)

    def _last_ms(self, rows: list[dict[str, Any]]) -> dict[str, int]:
        account = self.account_id
        found: dict[str, int] = {}
        unread: dict[str, int] | None = None
        for row in rows:
            if (last := row.get("last_message")) is None:
                continue
            uid = ids.message_key(_dict(last).get("uid"))
            if (alias := ids.known_message(account, uid)) is not None:
                found[uid] = ids.sent_ms(alias)
                continue
            if unread is None:
                unread = {r["message_uid"]: r["born_ms"] for r in self.unread_rows()}
            if uid in unread:
                found[uid] = unread[uid]
                continue
            try:
                found[uid] = sent_ms(self._client.message(_fan_of(row), uid))
            except LoyalFansAPIError as e:
                if e.status_code not in (404, BAD_GATEWAY):
                    raise
        return found

    def _chat_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        account, times = self.account_id, self._last_ms(rows)
        aliases = dict(zip(times, ids.message_aliases(account, times.items())))
        out = []
        for row in rows:
            fan, unread = self.fan_alias(_fan_of(row)), not _flag(row, "read")
            last = _dict(row.get("last_message"))
            uid = last.get("uid")
            message = None
            if uid in times:
                message = {**self._message(last, fan, aliases[uid], times[uid]),
                           "mediaCount": int(last.get("has_media") is True)}
            out.append({
                "id": fan,
                "withUser": _user(fan, row["partner"]),
                "lastMessage": message,
                "unreadMessagesCount": int(unread),
                "hasUnreadMessages": unread,
                "canSendMessage": not (row.get("block") or row.get("blocked")),
                "isMutedNotifications": row.get("mute") is True,
                "isPinned": False,
            })
        return out

    def _message(self, m: dict[str, Any], fan: str, alias: str, ms: int) -> dict[str, Any]:
        media = _media(m)
        return {
            "id": alias,
            "text": m.get("message") or "",
            "fromUser": {"id": self.account_id if _flag(m, "own") else fan},
            "createdAt": _iso(ms),
            "media": [_photo(x) for x in media if x.get("media_type") == "image"],
            "mediaCount": len(media),
            **_money(m),
        }

    def _messages(self, fan: str, rows: list[dict[str, Any]], *, older: bool = False) -> list[dict[str, Any]]:
        times = [sent_ms(r) for r in rows]
        aliases = ids.message_aliases(self.account_id, zip((r["uid"] for r in rows), times), older=older)
        return [self._message(r, fan, a, ms) for r, a, ms in zip(rows, aliases, times)]

    def list_chats(self, *, limit: int = 10, offset: int = 0, order: str = "recent", filter: str | None = None,
                   list_id: int | str | None = None, query: str | None = None,
                   skip_users: str | None = "all") -> dict[str, Any]:
        asked = {"filter": filter not in (None, "all"), "order": order != "recent", "list_id": list_id is not None,
                 "query": bool(query)}
        if unproven := next((k for k, v in asked.items() if v), None):
            raise LoyalFansBlocked(f"list_chats: LoyalFans {unproven} not proven",
                                   reason=f"platform_lacks:list_chats:{unproven}")
        rows, left_out = [], 0
        for row in self._chats():
            if row is None:
                left_out += 1
                continue
            usable = _last_uid(row) is not None and type(row["last_message"].get("own")) is bool
            rows.append(row if usable else {**row, "last_message": None})
            if len(rows) > offset + limit:
                break
        _warn_left_out("inbox", left_out)
        return {"list": self._chat_rows(rows[offset:offset + limit]), "hasMore": len(rows) > offset + limit}

    def _chat(self, chat_id: str | int) -> dict[str, Any]:
        if (row := self._client.chat_row(self.fan_uid(chat_id))) is None:
            raise LoyalFansAPIError("no LoyalFans chat with this fan", status_code=404)
        return row

    def get_chat(self, chat_id: str | int) -> dict[str, Any]:
        return self._chat_rows([self._chat(chat_id)])[0]

    def get_user(self, user_id_or_username: str | int) -> dict[str, Any]:
        return _user(str(user_id_or_username), self._chat(user_id_or_username)["partner"])

    def _walk(self, fan: str, **how: Any) -> Walk:
        return walk(lambda mid: self._client.thread_page(fan, mid=mid), **how)

    def get_messages(self, chat_id: str | int, *, limit: int = 25, order: str = "desc",
                     before_id: str | int | None = None, offset: int | None = None,
                     peek: bool = False) -> dict[str, Any]:
        asked = {"order": order != "desc", "offset": bool(offset)}
        if unproven := next((k for k, v in asked.items() if v), None):
            raise LoyalFansBlocked(f"get_messages: LoyalFans {unproven} not proven",
                                   reason=f"platform_lacks:get_messages:{unproven}")
        fan = self.fan_uid(chat_id)
        start = None if before_id is None else (ids.message_uid(self.account_id, before_id), ids.sent_ms(before_id))
        got = self._walk(fan, rows=max(limit, 1), start=start, known=peek)
        cut = max(limit, 0)
        while 0 < cut < len(got.rows) and sent_ms(got.rows[cut]) // 1000 == sent_ms(got.rows[cut - 1]) // 1000:
            cut += 1
        return {"list": self._messages(str(chat_id), got.rows[:cut], older=start is not None),
                "hasMore": not got.ended or cut < len(got.rows)}

    def inbox_page(self, page_token: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
        rows, token = self._client.inbox(page_token=page_token)
        account, out = self.account_id, []
        for r in reversed(rows):
            if not _usable(r):
                continue
            uid = ms = None
            if r.get("last_message") is not None:
                try:
                    uid, ms = ids.message_key(_dict(r["last_message"]).get("uid")), _last_second_ms(r)
                except ids.BadId:
                    continue
            fan = _fan_of(r)
            out.append({"fan_uid": fan, "message_uid": uid, "ms": ms,
                        "born_ms": None if uid is None else ids.born_ms(uid, ms), "read": r["read"],
                        "user": _user(ids.fan_alias(account, fan), r["partner"])})
        _warn_left_out("inbox", len(rows) - len(out))
        return out, token

    def unread_rows(self) -> list[dict[str, Any]]:
        out, left_out = [], 0
        for row in self._client.unread():
            last = _dict(row.get("last_message"))
            try:
                uid = ids.message_key(last.get("message_uid"))
                out.append({"fan_uid": _fan_of(row), "message_uid": uid,
                            "born_ms": ids.born_ms(uid, ids.millis(_dict(last.get("sent_at")).get("timestamp")))})
            except ids.BadId:
                left_out += 1
        _warn_left_out("unread list", left_out)
        return out

    def unread_total(self) -> int:
        return self._client.unread_count()

    def thread_since(self, fan: str, since_ms: int | None) -> list[dict[str, Any]]:
        fan = ids.fan_key(fan)
        rows = self._walk(fan, since_ms=since_ms, known=True).rows
        messages = self._messages(self.fan_alias(fan), rows)
        return [{"uid": r["uid"], "ms": sent_ms(r), "request_id": r.get("request_id"), "message": m}
                for r, m in zip(rows, messages)]

    @classmethod
    def send_refusal(cls, asked: Mapping[str, Any]) -> str | None:
        extra = next((f for f, v in asked.items() if v and f not in ("text", "saved_reply_id")), None)
        if extra is None and "text" in asked and not relay_shim.plain_text(asked["text"] or "").strip():
            extra = "text"
        return None if extra is None else cls.SEND_REFUSALS.get(extra, f"platform_lacks:{extra}")

    def send_message(self, chat_id: str | int, text: str, **fields: Any) -> dict[str, Any]:
        import send_ops

        check_sendable(text=text, **fields)
        text = relay_shim.outbound_text(text)
        check_sendable(text=text)
        if (claim := send_tripwire.budget()) is None:
            raise send_tripwire.UnclaimedSend("send_message")
        request_id = str(uuid.uuid4())
        with nothing_sent():
            account = self.account_id
            fan = ids.fan_uid(account, chat_id)
            row = self._client.chat_row(fan)
            if row is None or row.get("block") or row.get("blocked"):
                raise LoyalFansNotSent("no open LoyalFans chat with this fan", status_code=404)
            since_ms = None if row.get("last_message") is None else _last_second_ms(row)
            if not send_ops.pin_request_id(account, claim.op_id, str(chat_id), request_id):
                raise LoyalFansNotSent("the LoyalFans request_id is not on this claim", status_code=409)
        pending, sent_id = sends_inflight.begin(account, chat_id), None
        try:
            self._client.send_text(account, fan, text, request_id)
            message = self._confirmed(fan, since_ms, request_id)
            sent_id = int(message["id"])
        finally:
            sends_inflight.post_finished(account, chat_id, pending, sent_id)
        return {**message, "id": sent_id, "isFree": True, "price": 0}

    def _confirmed(self, fan: str, since_ms: int | None, request_id: str) -> dict[str, Any]:
        account, posted, seen = self.account_id, self._clock(), ""
        for after in CONFIRM_AFTER_S:
            self._sleep(max(0.0, posted + after - self._clock()))
            try:
                rows = self.thread_since(fan, since_ms)
            except Exception as e:
                seen = type(e).__name__
                continue
            ours = {r["uid"]: r["message"] for r in rows
                    if r["request_id"] == request_id and r["message"]["fromUser"]["id"] == account}
            if len(ours) == 1:
                return ours.popitem()[1]
            seen = f"{len(ours)} rows"
            if ours:
                break
        raise LoyalFansAPIError(f"LoyalFans text not confirmed, last look: {seen}")

    def sales_page(self, page: int, limit: int, date_from: str, date_to: str) -> tuple[list[dict[str, Any]], int]:
        return self._client.sales_page(page, limit, date_from, date_to)

    def calls_last_minute(self) -> int:
        return self._client.calls_last_minute()


def check_sendable(**asked: Any) -> None:
    if reason := LoyalFansShimClient.send_refusal(asked):
        raise LoyalFansBlocked(f"LoyalFans cannot send this yet ({reason})", reason=reason)


def _refused(name: str, reason: str) -> Callable[..., NoReturn]:
    def stub(self: LoyalFansShimClient, *_a: Any, **_k: Any) -> Any: ...
    stub.__name__ = stub.__qualname__ = name
    return platform_blocked(reason)(stub)


for _name, _reason in REFUSED.items():
    if hasattr(LoyalFansShimClient, _name):
        raise RuntimeError(f"{_name} is refused and defined on LoyalFansShimClient")
    setattr(LoyalFansShimClient, _name, _refused(_name, _reason))
