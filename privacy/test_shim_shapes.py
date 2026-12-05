from __future__ import annotations

import copy
import inspect
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service"))

import privacy_shim as shim  # noqa: E402
from privacy_client import API_BASE, PrivacyAPIError, PrivacySession  # noqa: E402
from test_client import FakeHttp, Resp, TOKEN  # noqa: E402

FIXTURE = json.loads((HERE / "fixtures" / "creator_chats.json").read_text())["responses"]
CREATOR, FAN = "10000001", "10000002"
ROOMS_1 = "GET /chat/rooms?page=1&filter=all&sort=newest&online=false"
ROOMS_2 = "GET /chat/rooms?page=2&filter=all&sort=newest&online=false"
MSGS = "GET /chat/messages?roomId=6b0de05800000000a0000001&usersId%5B%5D=10000001&usersId%5B%5D=10000002"
OLDER = MSGS + "&minorSentAt=2026-11-30T20%3A45%3A12.601Z"
INT64_MAX = 2**63 - 1

ID_TIP_ROW = str(0x6B0FE535_A0_000002)
ID_OLDEST = str(0x6B0DE062_A0_000003)
HASHED_NOT_OID = "8983406783569164155"
OVER_INT64 = 2**64 + 1
HASHED_OVER_INT64 = "2902608652783562054"
GROUP_LIMIT = ("ASSUMPTION: privacy.com.br pages by an exclusive minorSentAt with no tie-break, so more than "
               "MESSAGE_PAGE rows sharing one sentAt cannot all be read; overturn if a tie-break cursor is captured")
COLLISION_BOUND = ("ASSUMPTION: the ObjectId map keeps ts32 + byte8 + counter24 and drops 4 random bytes; two ids "
                   "collide only with the same second, counter and byte8 (~2^-32 per same-second cross-process "
                   "pair, inferred); overturn if a collision shows")

MONEY = {"price", "isTip", "tipAmount", "tipValue", "tipCurrencyCode", "tipOrigin", "sellerBaseAmount",
         "currencyCode", "isLocked", "unlockedDate", "isOpened", "isFree", "canPurchase", "canPurchaseReason",
         "lockedText", "amountSpent", "amountSpentFormatted", "previews"}
PII = {"guid", "country", "locale", "spreadFee", "document", "phoneNumber", "birthday", "email", "cpf",
       "createDate", "ignorePhoneNumber"}


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def server(**overrides) -> FakeHttp:
    responses = copy.deepcopy(FIXTURE)
    responses.update(overrides)
    return FakeHttp(responses)


class HistoryHttp(FakeHttp):
    def __init__(self, rows: list[dict], cap: int = 10):
        super().__init__(copy.deepcopy(FIXTURE))
        self.rows = rows
        self.cap = cap

    def request(self, method, url, headers=None, timeout=None, **kw):
        path = url[len(API_BASE):]
        if not f"{method} {path}".startswith(MSGS):
            return super().request(method, url, headers=headers, timeout=timeout, **kw)
        self.calls.append((f"{method} {path}", dict(headers or {})))
        cursor = parse_qs(urlsplit(url).query).get("minorSentAt")
        at = lambda raw: datetime.fromisoformat(raw.replace("Z", "+00:00"))  # noqa: E731
        older = [r for r in self.rows if not cursor or at(r["sentAt"]) < at(cursor[0])]
        return Resp(200, copy.deepcopy(older[-self.cap:]))


def client(http: FakeHttp) -> shim.PrivacyShimClient:
    return shim.PrivacyShimClient(PrivacySession({"token": TOKEN}), http=http)


def keys(obj) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in keys(v)}
    return set()


def ids(obj, path="") -> list[tuple[str, object]]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}"
            if k in ("id", "replyToMessageId") and not path.endswith(".media[]"):
                out.append((here, v))
            out += ids(v, here)
    elif isinstance(obj, list):
        for v in obj:
            out += ids(v, f"{path}[]")
    return out


def me_is_string_id_without_pii(fails):
    body = {**FIXTURE["GET /profile/Users"][0], "document": "000.000.000-00", "phoneNumber": "+55 11 90000-0000",
            "birthday": "2000-01-01", "email": "synthetic@example.test"}
    http = server(**{"GET /profile/Users": [body]})
    got = client(http).me()
    check(got.get("id") == CREATOR, f"me: id must be the string {CREATOR!r}, got {got.get('id')!r}", fails)
    check({"id", "name", "username"} <= set(got), f"me: OnlyFans user keys, got {sorted(got)}", fails)
    check(not keys(got) & PII, f"me: PII keys {sorted(keys(got) & PII)}", fails)
    leaked = [v for v in ("000.000.000-00", "+55 11 90000-0000", "2000-01-01", "synthetic@example.test")
              if v in json.dumps(got)]
    check(not leaked, f"me: PII values leaked {leaked}", fails)


def account_id_needs_no_request(fails):
    http = server()
    c = client(http)
    check(c.account_id == CREATOR and c.user_id == CREATOR, "account_id/user_id = creator uid string", fails)
    check(http.calls == [], f"account_id: zero requests, got {http.calls}", fails)


def list_chats_is_onlyfans_shape(fails):
    http = server()
    page = client(http).list_chats(limit=10)
    check([k for k, _ in http.calls] == [ROOMS_1, ROOMS_2], f"list_chats: pages 1 then 2, got {http.calls}", fails)
    check(page.get("hasMore") is False and len(page.get("list") or []) == 1, f"list_chats: one row, {page}", fails)
    row = page["list"][0]
    check(row.get("id") == FAN, f"chat id = fan uid string, got {row.get('id')!r}", fails)
    check(row["withUser"].get("id") == FAN and row["withUser"].get("name") == "Synthetic User",
          f"withUser: {row['withUser']}", fails)
    check(row.get("unreadMessagesCount") == 2 and row.get("hasUnreadMessages") is True, "unread counts", fails)
    last = row.get("lastMessage") or {}
    check(last.get("id") == ID_TIP_ROW, f"lastMessage id = int64 of its ObjectId, got {last.get('id')!r}", fails)
    check(last.get("fromUser") == {"id": FAN}, f"lastMessage fromUser, got {last.get('fromUser')}", fails)
    check(last.get("createdAt") == "2026-12-02T09:30:29.021+00:00", f"createdAt, got {last.get('createdAt')!r}", fails)
    check(last.get("text") == "Mensagem sintetica 3", "tip row still arrives as its text", fails)
    check(not keys(page) & MONEY, f"list_chats: money keys {sorted(keys(page) & MONEY)}", fails)
    check(not keys(page) & PII, f"list_chats: PII keys {sorted(keys(page) & PII)}", fails)


def get_messages_newest_first_then_older_page(fails):
    http = server(**{MSGS: FIXTURE[MSGS] * 2})
    c = client(http)
    c.list_chats(limit=10)
    page = c.get_messages(FAN)
    check([k for k, _ in http.calls][2:] == [MSGS], f"get_messages: room from cache, got {http.calls[2:]}", fails)
    got = [m["id"] for m in page["list"]]
    check(got == [ID_TIP_ROW, ID_OLDEST], f"newest first: want {[ID_TIP_ROW, ID_OLDEST]}, got {got}", fails)
    check(page.get("hasMore") is False, "short upstream page (2 < 10): no more", fails)
    check([m["createdAt"] for m in page["list"]] == ["2026-12-02T09:30:29.021+00:00",
                                                       "2026-11-30T20:45:12.601+00:00"], "createdAt converted", fails)
    check([m["text"] for m in page["list"]] == ["Mensagem sintetica 3", "Mensagem sintetica 2"], "texts", fails)
    check(not keys(page) & MONEY, f"get_messages: money keys {sorted(keys(page) & MONEY)}", fails)
    older = c.get_messages(FAN, before_id=ID_OLDEST)
    check(http.calls[-1][0] == OLDER, f"older page cursor minorSentAt, got {http.calls[-1][0]}", fails)
    check(older == {"list": [], "hasMore": False}, f"empty older page, got {older}", fails)


def get_messages_resolves_room_without_list(fails):
    http = server()
    page = client(http).get_messages(FAN)
    check([k for k, _ in http.calls] == [ROOMS_1, MSGS], f"cold get_messages: rooms page 1 then messages, "
          f"got {[k for k, _ in http.calls]}", fails)
    check(len(page["list"]) == 2, "cold get_messages: two messages", fails)


def peek_is_refused_before_any_request(fails):
    http = server()
    try:
        client(http).get_messages(FAN, peek=True)
        check(False, "peek=True must raise: thread reads mark read", fails)
    except shim.PrivacyUnsupported as e:
        check(e.status_code == 501 and e.reason == "peek_marks_read", f"peek refusal 501, got {e.status_code}", fails)
    check(http.calls == [], f"peek: zero requests, got {http.calls}", fails)


def unknown_chat_is_404(fails):
    http = server()
    try:
        client(http).get_messages("10000099")
    except PrivacyAPIError as e:
        check(e.status_code == 404, f"unknown chat: 404, got {e.status_code}", fails)
    else:
        fails.append("unknown chat: must raise PrivacyAPIError")
    check([k for k, _ in http.calls] == [ROOMS_1, ROOMS_2], f"unknown chat: walks rooms, got {http.calls}", fails)


def ids_are_strings_and_mapping_is_stable(fails):
    rows = copy.deepcopy(FIXTURE[MSGS][0])
    rows[0]["files"] = [{"mediaId": "6b0de06200000000a0000009", "type": "image", "blurHash": "x", "status": "ok",
                         "isLocked": True}]
    over = str(OVER_INT64)
    rows.append({**rows[1], "_id": over, "senderId": over, "sentAt": "2026-12-02T09:31:00.000Z"})
    rows.append({**rows[1], "_id": "not-an-object-id", "senderId": "not-an-object-id",
                 "sentAt": "2026-12-02T09:32:00.000Z"})
    a = client(server(**{MSGS: [copy.deepcopy(rows)]})).get_messages(FAN)
    b = client(server(**{MSGS: [copy.deepcopy(rows)]})).get_messages(FAN)
    bad = [(p, v) for p, v in ids(a) if not (isinstance(v, str) and v.isdigit() and int(v) <= INT64_MAX)]
    check(not bad, f"every id a decimal string within int64, bad {bad}", fails)
    check(a == b, "mapping stable across clients", fails)
    got = [m["id"] for m in a["list"]]
    check(len(set(got)) == 4, f"distinct ids, got {got}", fails)
    check(got[0] == HASHED_NOT_OID and a["list"][0]["fromUser"]["id"] == HASHED_NOT_OID,
          f"non-ObjectId id maps to a fixed id, got {got[0]} / {a['list'][0]['fromUser']}", fails)
    check(got[1] == HASHED_OVER_INT64 and a["list"][1]["fromUser"]["id"] == HASHED_OVER_INT64,
          f"over-int64 decimal maps to a fixed id, got {got[1]} / {a['list'][1]['fromUser']}", fails)
    media = a["list"][-1]["media"]
    check(media == [{"id": 0x6B0DE062_A0_000009, "type": "photo"}], f"media: int id + photo, got {media}", fails)
    check(a["list"][-1]["mediaCount"] == 1, "mediaCount", fails)
    check(not keys(a) & MONEY, f"money keys {sorted(keys(a) & MONEY)}", fails)


def oid(ts32: int, byte8: int, counter: int, rand: str = "00000000") -> str:
    return f"{ts32:08x}{rand}{byte8:02x}{counter:06x}"


def msg(_id: str, sent: str, sender: int = int(FAN), text: str = "") -> dict:
    return {"_id": _id, "type": "default", "content": text or _id, "roomId": "6b0de05800000000a0000001",
            "senderId": sender, "sentAt": sent, "files": [], "isLocked": False, "seen": True}


def mid_of(hex24: str) -> str:
    return str(int(hex24[0:8] + hex24[16:24], 16))


def object_id_neighbours_stay_distinct(fails):
    base = oid(0x6B0DE062, 0xA0, 3)
    for other in (oid(0x6B0DE062, 0xA0, 4), oid(0x6B0DE062, 0xA1, 3)):
        check(shim.wide_id(base) != shim.wide_id(other), f"{COLLISION_BOUND}: {base} vs {other} collide", fails)
    check(shim.wide_id(base) == shim.wide_id(oid(0x6B0DE062, 0xA0, 3, rand="ffffffff")),
          f"{COLLISION_BOUND}: the dropped random bytes do not change the id", fails)


def creator_sent_row_is_from_account(fails):
    rows = [msg(oid(0x6B0FE600, 0xA0, 7), "2026-12-02T09:33:00.000Z", sender=int(CREATOR))]
    c = client(server(**{MSGS: [rows]}))
    page = c.get_messages(FAN)
    got = page["list"][0]["fromUser"]["id"]
    check(got == c.account_id == CREATOR, f"creator-sent row: fromUser.id == account_id, got {got!r}", fails)


def chat_rows_keep_is_pinned(fails):
    rooms = copy.deepcopy(FIXTURE[ROOMS_1][0])
    rooms["rooms"][0]["isPinned"] = True
    page = client(server(**{ROOMS_1: [rooms]})).list_chats(limit=10)
    check(page["list"][0].get("isPinned") is True, f"pinned room: isPinned True, got {page['list'][0]}", fails)
    plain = client(server()).list_chats(limit=10)["list"][0]
    check(plain.get("isPinned") is False, f"unpinned room: isPinned False, got {plain.get('isPinned')!r}", fails)


def room(fan_raw, room_id: str) -> dict:
    return {"roomId": room_id, "lastMessage": None, "recipient": {"id": fan_raw, "name": "Synthetic User"},
            "unreadCount": 0, "isPinned": False, "isSilenced": False, "canSendMsg": True}


def room_walk_cap_never_answers_silently(fails):
    pages = {f"GET /chat/rooms?page={n}&filter=all&sort=newest&online=false":
             [{"rooms": [room(10000010 + n, f"6b0de05800000000a00000{n:02x}")]}] for n in (1, 2)}
    c = client(server(**pages))
    c.MAX_ROOM_PAGES = 2
    try:
        page = c.list_chats(limit=10)
    except PrivacyAPIError:
        pass
    else:
        fails.append(f"room cap: list_chats must raise, not answer {page.get('hasMore')=} with {len(page['list'])}")
    c = client(server(**pages))
    c.MAX_ROOM_PAGES = 2
    try:
        c.get_messages("10000099")
    except PrivacyAPIError as e:
        check(e.status_code != 404, "room cap: unknown fan past the cap is not a 404", fails)
    else:
        fails.append("room cap: get_messages must raise")


def mapped_fan_sends_raw_recipient_id(fails):
    raw = OVER_INT64
    rooms = {"rooms": [room(raw, "6b0de05800000000a0000005")]}
    want = ("GET /chat/messages?roomId=6b0de05800000000a0000005&usersId%5B%5D=10000001"
            f"&usersId%5B%5D={raw}")
    http = server(**{ROOMS_1: [rooms], want: [[]]})
    c = client(http)
    chat = c.list_chats(limit=10)["list"][0]["id"]
    check(chat == HASHED_OVER_INT64, f"mapped fan: chat id {chat!r}", fails)
    c.get_messages(chat)
    check(http.calls[-1][0] == want, f"mapped fan: usersId[] carries the raw id, got {http.calls[-1][0]}", fails)


def sent(ts32: int, ms: int) -> str:
    return datetime.fromtimestamp(ts32, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms:03d}Z"


DERIVED = OLDER.replace(quote("2026-11-30T20:45:12.601Z", safe=""), quote("2026-11-30T20:45:23.000Z", safe=""))
OLDER_ROW = msg(oid(0x6B0DE000, 0xA0, 1), "2026-11-30T20:43:44.000Z")
SAME_WINDOW_ROW = msg(oid(0x6B0DE062, 0xA0, 4), "2026-11-30T20:45:20.000Z")


def history() -> list[dict]:
    fixture_old, fixture_tip = copy.deepcopy(FIXTURE[MSGS][0])
    return [OLDER_ROW, fixture_old, SAME_WINDOW_ROW, fixture_tip]


def before_id_survives_a_fresh_client(fails):
    for before in (ID_OLDEST, int(ID_OLDEST)):
        http = HistoryHttp(history())
        got = client(http).get_messages(FAN, before_id=before)
        check([k for k, _ in http.calls][-2:] == [DERIVED, OLDER],
              f"fresh client before_id={before}: ObjectId-seconds page, then the exact sentAt cursor, "
              f"got {[k for k, _ in http.calls][-2:]}", fails)
        check([m["id"] for m in got["list"]] == [mid_of(OLDER_ROW["_id"])],
              f"fresh client before_id={before}: before_id and the newer same-window row excluded, got {got}", fails)
    skewed = msg(oid(0x6B0DE062, 0xA0, 9), "2026-11-30T20:45:30.000Z")
    for before in (mid_of(skewed["_id"]), mid_of(oid(0x6B0DE062, 0xA0, 8)), "12345", HASHED_NOT_OID,
                   HASHED_OVER_INT64):
        try:
            client(HistoryHttp(history() + [skewed])).get_messages(FAN, before_id=before)
        except PrivacyAPIError as e:
            check(e.status_code == 404, f"before_id={before} absent from its page: 404, got {e.status_code}", fails)
        else:
            fails.append(f"before_id={before} absent from its page: must 404")


def limit_one_walk_across_fresh_clients_reaches_the_oldest(fails):
    t = 0x6B0DE062
    a, b, cc, d = (msg(oid(ts, 0xA0, n), sent(ts, ms)) for n, (ts, ms) in
                   enumerate(((t - 100, 250), (t, 100), (t, 600), (t + 50, 0)), 1))
    rows = [a, b, cc, d]
    seen: list[str] = []
    page = client(HistoryHttp(rows)).get_messages(FAN, limit=1)
    for _ in range(8):
        seen += [m["id"] for m in page["list"]]
        if not page["hasMore"]:
            break
        page = client(HistoryHttp(rows)).get_messages(FAN, limit=1, before_id=seen[-1])
    want = [mid_of(r["_id"]) for r in (d, cc, b, a)]
    check(seen == want and not page["hasMore"], f"limit=1 walk: want {want}, got {seen} last {page}", fails)


def sent_at_memory_is_capped(fails):
    tip_cursor = MSGS + "&minorSentAt=" + quote("2026-12-02T09:30:29.021Z", safe="")
    http = HistoryHttp(history())
    c = client(http)
    c.SENT_AT_MAX = 1
    c.get_messages(FAN)
    c.get_messages(FAN, before_id=ID_TIP_ROW)
    check(http.calls[-1][0] == tip_cursor, f"capped memory keeps the newest exact cursor, got {http.calls[-1][0]}",
          fails)
    got = c.get_messages(FAN, before_id=ID_OLDEST)
    check([k for k, _ in http.calls][-2:] == [DERIVED, OLDER],
          f"evicted id: derived page, then exact cursor, got {[k for k, _ in http.calls][-2:]}", fails)
    check([m["id"] for m in got["list"]] == [mid_of(OLDER_ROW["_id"])],
          f"derived page drops before_id and the newer same-window row, got {got}", fails)


def page_cut_keeps_the_boundary_group(fails):
    a, b, cc, d = (oid(0x6B0FE600, 0xA0, n) for n in (1, 2, 3, 4))
    t2 = "2026-12-02T09:34:00.500Z"
    rows = [msg(a, "2026-12-02T09:33:00.000Z"), msg(b, t2), msg(cc, t2), msg(d, "2026-12-02T09:35:00.000Z")]
    nxt = MSGS + "&minorSentAt=" + quote(t2, safe="")
    http = server(**{MSGS: [rows], nxt: [[rows[0]]]})
    c = client(http)
    page = c.get_messages(FAN, limit=2)
    got = [m["id"] for m in page["list"]]
    check(got == [mid_of(d), mid_of(cc), mid_of(b)], f"cut extends over the same-sentAt group, got {got}", fails)
    older = c.get_messages(FAN, limit=2, before_id=got[-1])
    check(http.calls[-1][0] == nxt, f"next cursor = the group's sentAt, got {http.calls[-1][0]}", fails)
    check([m["id"] for m in older["list"]] == [mid_of(a)], f"older page holds the rest, got {older}", fails)
    one = client(server(**{MSGS: [rows]})).get_messages(FAN, limit=1)
    check([m["id"] for m in one["list"]] == [mid_of(d)], f"unique boundary: plain cut, got {one}", fails)


def refusal_reasons_follow_recipes(fails):
    from side_effect_gate import classify
    for name in ("create_list", "rename_list", "delete_list", "follow_user"):
        verdict, reason = classify(shim.PrivacyShimClient, name)
        check(verdict == "unsupported" and "RECIPES" in (reason or ""),
              f"{name}: RECIPES refuses it (no such feature / no free follow): Unsupported citing RECIPES, "
              f"got {verdict} {reason!r}", fails)
        http = server()
        try:
            getattr(client(http), name)(FAN)
        except shim.PrivacyUnsupported as e:
            check(e.status_code == 501, f"{name}: 501", fails)
        else:
            fails.append(f"{name}: must raise PrivacyUnsupported")
        check(http.calls == [], f"{name}: zero requests", fails)
    for name in ("block_user", "unblock_user", "search_users", "send_message", "send_mass_message"):
        verdict, reason = classify(shim.PrivacyShimClient, name)
        check(verdict == "blocked" and "proven, not wired" in (reason or ""),
              f"{name}: RECIPES proves it: Blocked 'proven, not wired', got {verdict} {reason!r}", fails)
    stale = sorted(n for n in {**shim.UNBUILT, **shim.UNSUPPORTED}
                   if n in ("create_list", "rename_list", "delete_list", "follow_user", "block_user",
                            "unblock_user", "search_users", "send_message", "send_mass_message")
                   and "not recorded" in classify(shim.PrivacyShimClient, n)[1])
    check(not stale, f"RECIPES-recorded methods still say 'not recorded': {stale}", fails)


def ascending_and_offset_reads_refuse(fails):
    for kw, why in (({"order": "asc"}, "platform_lacks:get_messages:order"),
                    ({"offset": 5}, "platform_lacks:get_messages:offset")):
        http = server()
        try:
            client(http).get_messages(FAN, **kw)
        except shim.PrivacyBlocked as e:
            check(e.status_code == 501 and e.reason == why, f"get_messages {kw}: {why}, got {e.reason}", fails)
        else:
            fails.append(f"get_messages {kw}: must refuse (thread GETs mark read)")
        check(http.calls == [], f"get_messages {kw}: zero requests, got {http.calls}", fails)
    http = server()
    client(http).get_messages(FAN, order="desc", offset=0)
    check([k for k, _ in http.calls] == [ROOMS_1, MSGS], "order=desc, offset=0 still read", fails)


def burst(ts32: int, n: int, start: int = 1, ms0: int = 0) -> list[dict]:
    return [msg(oid(ts32, 0xA0, start + i), sent(ts32, ms0 + i)) for i in range(n)]


def cold_before_id_at_a_capped_page_edge(fails):
    t = 0x6B0DE062
    old = msg(oid(t - 100, 0xA0, 0x50), sent(t - 100, 0))
    rows = [old] + burst(t, 11)
    before = rows[2]
    want_cursor = MSGS + "&minorSentAt=" + quote(before["sentAt"], safe="")
    http = HistoryHttp(rows)
    got = client(http).get_messages(FAN, before_id=mid_of(before["_id"]))
    check(http.calls[-1][0] == want_cursor, f"cold cursor re-reads on before_id's exact sentAt, got {http.calls[-1][0]}",
          fails)
    check([m["id"] for m in got["list"]] == [mid_of(rows[1]["_id"]), mid_of(old["_id"])],
          f"oldest row of a full burst page: older rows still come, got {got}", fails)
    check(got["hasMore"] is False, "2-row upstream page: end of history", fails)


def has_more_follows_the_upstream_page_size(fails):
    t = 0x6B0DE062
    check(shim.PrivacyShimClient.MESSAGE_PAGE == 10, "MESSAGE_PAGE = 10 (RECIPES Time units)", fails)
    full = client(HistoryHttp(burst(t, 10))).get_messages(FAN)
    check(full["hasMore"] is True, f"saturated 10-row page: hasMore, got {full['hasMore']}", fails)
    short = client(HistoryHttp(burst(t, 9))).get_messages(FAN)
    check(short["hasMore"] is False and len(short["list"]) == 9, f"9-row page: end, got {short['hasMore']}", fails)
    cut = client(HistoryHttp(burst(t, 3))).get_messages(FAN, limit=2)
    check(cut["hasMore"] is True and len(cut["list"]) == 2, "short page cut by limit: rows left, hasMore", fails)


def saturated_page_never_splits_its_oldest_group(fails):
    t = 0x6B0DE062
    s = sent(t, 500)
    older = msg(oid(t - 100, 0xA0, 0x50), sent(t - 100, 0))
    group = [msg(oid(t, 0xA0, 0x40 + i), s) for i in range(3)]
    newer = burst(t + 10, 8)
    rows = [older] + group + newer
    seen: list[str] = []
    c = client(HistoryHttp(rows))
    page = c.get_messages(FAN)
    for _ in range(6):
        seen += [m["id"] for m in page["list"]]
        if not page["hasMore"]:
            break
        page = c.get_messages(FAN, before_id=seen[-1])
    want = [mid_of(r["_id"]) for r in reversed(newer)] + [mid_of(r["_id"]) for r in reversed(group)] + \
        [mid_of(older["_id"])]
    check(sorted(seen) == sorted(want) and len(seen) == len(want),
          f"walk over a 10-row cap splitting an equal-sentAt group: every row once, want {want}, got {seen}", fails)


def one_group_filling_a_page_is_a_known_limit(fails):
    t = 0x6B0DE062
    s = sent(t, 500)
    older = msg(oid(t - 100, 0xA0, 0x50), sent(t - 100, 0))
    group = [msg(oid(t, 0xA0, 0x40 + i), s) for i in range(11)]
    c = client(HistoryHttp([older] + group))
    page = c.get_messages(FAN)
    check(len(page["list"]) == 10 and page["hasMore"] is True, f"one-sentAt page kept whole, got {page}", fails)
    nxt = c.get_messages(FAN, before_id=page["list"][-1]["id"])
    check([m["id"] for m in nxt["list"]] == [mid_of(older["_id"])],
          f"{GROUP_LIMIT}: the 11th same-sentAt row is unreachable, got {nxt}", fails)


def rows_without_ids_are_dropped(fails):
    rooms = copy.deepcopy(FIXTURE[ROOMS_1][0])
    good = rooms["rooms"][0]
    nameless = copy.deepcopy(good)
    nameless["recipient"].pop("id")
    nameless["roomId"] = "6b0de05800000000a00000ff"
    rooms["rooms"].append(nameless)
    page = client(server(**{ROOMS_1: [rooms]})).list_chats(limit=10)
    check([r["id"] for r in page["list"]] == [FAN], f"room without recipient id dropped, got {page['list']}", fails)
    rooms = copy.deepcopy(FIXTURE[ROOMS_1][0])
    rooms["rooms"][0]["lastMessage"].pop("_id")
    row = client(server(**{ROOMS_1: [rooms]})).list_chats(limit=10)["list"][0]
    check(row["lastMessage"] is None, f"lastMessage without _id: None, got {row['lastMessage']}", fails)
    rows = copy.deepcopy(FIXTURE[MSGS][0])
    rows[0].pop("_id")
    got = client(server(**{MSGS: [rows]})).get_messages(FAN)
    check([m["id"] for m in got["list"]] == [ID_TIP_ROW], f"message without _id dropped, got {got['list']}", fails)
    check(all(m["id"] for m in got["list"]), "no empty id", fails)


def platform_notices_are_not_chat_messages(fails):
    rooms = copy.deepcopy(FIXTURE[ROOMS_1][0])
    rooms["rooms"][0]["lastMessage"]["type"] = "saleNotice"
    row = client(server(**{ROOMS_1: [rooms]})).list_chats(limit=10)["list"][0]
    check(row["lastMessage"] is None, f"saleNotice lastMessage: None, got {row['lastMessage']}", fails)
    rows = copy.deepcopy(FIXTURE[MSGS][0])
    rows.append({**rows[1], "_id": oid(0x6B0FE600, 0xA0, 8), "type": "saleNotice",
                 "sentAt": "2026-12-02T09:34:00.000Z"})
    untyped = {**rows[1], "_id": oid(0x6B0FE600, 0xA0, 9), "sentAt": "2026-12-02T09:35:00.000Z"}
    untyped.pop("type")
    rows.append(untyped)
    got = client(server(**{MSGS: [rows]})).get_messages(FAN)
    check([m["id"] for m in got["list"]] == [ID_TIP_ROW, ID_OLDEST],
          f"non-default rows dropped from get_messages, got {[m['id'] for m in got['list']]}", fails)

def check_sendable_takes_only_send_kwargs(fails):
    params = list(inspect.signature(shim.check_sendable).parameters.values())
    check([p.kind for p in params] == [inspect.Parameter.VAR_KEYWORD],
          f"check_sendable(**asked) only, got {[p.name for p in params]}", fails)
    for field, reason in shim.PrivacyShimClient.SEND_REFUSALS.items():
        try:
            shim.check_sendable(**{field: 1})
        except shim.PrivacyBlocked as e:
            check(e.reason == reason, f"check_sendable({field}=1): {e.reason}", fails)
        else:
            fails.append(f"check_sendable({field}=1) must refuse")


def unproven_list_filters_refuse(fails):
    for kw in ({"filter": "unread"}, {"query": "x"}, {"list_id": 1}, {"order": "unread_first"}):
        http = server()
        try:
            client(http).list_chats(**kw)
        except shim.PrivacyBlocked as e:
            check(e.status_code == 501, f"list_chats {kw}: 501", fails)
        else:
            fails.append(f"list_chats {kw}: must refuse")
        check(http.calls == [], f"list_chats {kw}: zero requests", fails)


def every_marked_method_refuses_without_requests(fails):
    from side_effect_gate import classify
    check(len(shim.UNBUILT) > 200, f"UNBUILT covers the OnlyFans surface, has {len(shim.UNBUILT)}", fails)
    for name in ("send_message", "unblock_user", "block_user", "mark_chat_read", "transactions"):
        check(classify(shim.PrivacyShimClient, name)[0] == "blocked", f"{name}: Blocked", fails)
    for name in sorted({**shim.UNBUILT, **shim.UNSUPPORTED}):
        verdict, reason = classify(shim.PrivacyShimClient, name)
        check(verdict in ("blocked", "unsupported") and "privacy.com.br" in (reason or ""),
              f"{name}: verdict {verdict} reason {reason!r}", fails)
        http = server()
        try:
            getattr(client(http), name)(FAN, text="hi", price=5)
        except (shim.PrivacyBlocked, shim.PrivacyUnsupported) as e:
            check(e.status_code == 501 and str(e) == f"{name}: {reason}", f"{name}: error {e!r}", fails)
        else:
            fails.append(f"{name}: answered instead of refusing")
        check(http.calls == [], f"{name}: made requests {http.calls}", fails)
    live = [n for n in dir(shim.PrivacyShimClient) if classify(shim.PrivacyShimClient, n)[0] == "live_check"]
    check(live == [], f"no Live-check method without gated callers, got {live}", fails)


def send_refusals_follow_fansly_shape(fails):
    S = shim.PrivacyShimClient
    check(S.SEND_REFUSALS.get("price") == "platform_lacks:price", "price always in SEND_REFUSALS", fails)
    check(all(v == f"platform_lacks:{k}" for k, v in S.SEND_REFUSALS.items()), "field -> platform_lacks:<field>", fails)
    cases = [({"price": 5}, "platform_lacks:price"),
             ({"media_files": [1], "price": 5}, "platform_lacks:price"),
             ({"media_files": [1]}, "platform_lacks:media_files"),
             ({"tagged_users": [1]}, "platform_lacks:tagged_users"),
             ({"text": "hi", "price": 0, "media_files": []}, None)]
    for asked, want in cases:
        check(S.send_refusal(asked) == want, f"send_refusal({asked}) want {want}, got {S.send_refusal(asked)}", fails)
    for kw, want in (({"price": 5}, "platform_lacks:price"), ({"media_files": [1]}, "platform_lacks:media_files"),
                     ({"previews": [1]}, "platform_lacks:previews")):
        try:
            shim.check_sendable(**kw)
        except shim.PrivacyBlocked as e:
            check(e.reason == want and e.status_code == 501, f"check_sendable({kw}): {e.reason}", fails)
        else:
            fails.append(f"check_sendable({kw}) must refuse")
    check(shim.check_sendable(media_files=[], price=0, previews=None) is None, "check_sendable: free text passes", fails)



def a_full_page_of_notices_reads_on(fails):
    t = 0x6B0DE062
    chats = [msg(oid(t - 100, 0xA0, 1), sent(t - 100, 0)), msg(oid(t - 50, 0xA0, 2), sent(t - 50, 0))]
    notices = [{**r, "type": "saleNotice"} for r in burst(t, 10, start=0x10)]
    http = HistoryHttp(chats + notices)
    page = client(http).get_messages(FAN)
    on = MSGS + "&minorSentAt=" + quote(notices[0]["sentAt"], safe="")
    check([k for k, _ in http.calls][-2:] == [MSGS, on],
          f"10 notice rows: next page from the oldest raw sentAt, got {[k for k, _ in http.calls][-2:]}", fails)
    check([m["id"] for m in page["list"]] == [mid_of(chats[1]["_id"]), mid_of(chats[0]["_id"])]
          and page["hasMore"] is False, f"chat rows behind a notice page are returned, got {page}", fails)
    only = client(HistoryHttp([{**r, "type": "saleNotice"} for r in burst(t, 13)])).get_messages(FAN)
    check(only == {"list": [], "hasMore": False}, f"notices to the end: empty, no more, got {only}", fails)
    c = client(HistoryHttp([{**r, "type": "saleNotice"} for r in burst(t, 40)]))
    c.MAX_ROOM_PAGES = 2
    try:
        got = c.get_messages(FAN)
    except PrivacyAPIError:
        pass
    else:
        fails.append(f"notice walk past the page cap must raise, not answer {got}")


def main() -> int:
    logging.disable(logging.WARNING)
    fails: list[str] = []
    for case in (me_is_string_id_without_pii, account_id_needs_no_request, list_chats_is_onlyfans_shape,
                 get_messages_newest_first_then_older_page, get_messages_resolves_room_without_list,
                 peek_is_refused_before_any_request, unknown_chat_is_404, ids_are_strings_and_mapping_is_stable, unproven_list_filters_refuse,
                 every_marked_method_refuses_without_requests, send_refusals_follow_fansly_shape,
                 object_id_neighbours_stay_distinct, creator_sent_row_is_from_account, chat_rows_keep_is_pinned,
                 room_walk_cap_never_answers_silently, mapped_fan_sends_raw_recipient_id,
                 before_id_survives_a_fresh_client, limit_one_walk_across_fresh_clients_reaches_the_oldest,
                 sent_at_memory_is_capped, page_cut_keeps_the_boundary_group,
                 check_sendable_takes_only_send_kwargs, refusal_reasons_follow_recipes,
                 ascending_and_offset_reads_refuse, cold_before_id_at_a_capped_page_edge,
                 has_more_follows_the_upstream_page_size, saturated_page_never_splits_its_oldest_group,
                 one_group_filling_a_page_is_a_known_limit, rows_without_ids_are_dropped,
                 platform_notices_are_not_chat_messages, a_full_page_of_notices_reads_on):
        try:
            case(fails)
        except Exception as e:
            fails.append(f"{case.__name__}: raised {type(e).__name__}: {e}")
    for f in fails:
        print(f"FAIL {f}")
    print(f"test_shim_shapes: {len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
