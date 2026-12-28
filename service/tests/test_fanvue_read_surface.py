#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_read_surface_")
os.environ["IMG_CACHE_DIR"] = str(Path(_TMP.name) / "img-cache")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MASS_RUN_OK, Account, Fan, MassRun, Transaction, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[2] / "app" / "lib" / "__fixtures__" / "fanvue-read-surface.json"
WRITE = "--write-golden" in sys.argv

FAKE = FakeFanvue.seeded()
A, B = sorted(FAKE.creators)
_OF, _FANSLY = "8803301", "8803302"
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LO, _HI = 1_500_000_000_000_000, 5_000_000_000_000_000


class _Logs(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage() + (self.format(record) if record.exc_info else ""))


LOGS = _Logs()
logging.getLogger().addHandler(LOGS)
logging.getLogger().setLevel(logging.INFO)

for _aid, _key in ((A, "fanvue"), (B, "fanvue"), (_OF, "onlyfans"), (_FANSLY, "fansly")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _key, "nickname": _aid})

_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()


_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"


def _exchange(creator: str, headers: dict | None = None, **extra: str):
    verifier = f"verifier-{creator}-{'x' * 20}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    form = {"grant_type": "authorization_code", "code": FAKE.consent(creator, challenge, _REDIRECT),
            "code_verifier": verifier, "redirect_uri": _REDIRECT, **extra}
    return FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers=headers,
                                    data={k: v for k, v in form.items() if v is not None})


TOKENS: dict[str, dict] = {}
for _c in (A, B):
    TOKENS[_c] = _exchange(_c, {"Authorization": _BASIC}).json()
    GrantStore(fanvue_backend.session_path(_c)).write_new(TOKENS[_c], FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn


CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
fanvue_ids._clock = lambda: 0


async def _seed() -> None:
    async with get_session() as s:
        owner_a = User(id=uuid.uuid4().hex, username="fanvue_agency_a", password="pw")
        owner_b = User(id=uuid.uuid4().hex, username="fanvue_agency_b", password="pw")
        s.add_all([owner_a, owner_b, *(Account(id=a, nickname=a) for a in (A, B, _OF, _FANSLY))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner_a.id, account_id=a) for a in (A, _OF, _FANSLY)]
                  + [UserAccount(user_id=owner_b.id, account_id=B)])

asyncio.run(_seed())


def _login(name: str):
    http = _harness.make_client().__enter__()
    assert http.post("/auth/login", json={"username": name, "password": "pw"}).status_code == 200
    return http


HTTP_A, HTTP_B = _login("fanvue_agency_a"), _login("fanvue_agency_b")
BODIES: list[tuple[str, str]] = []


def _get(path: str, aid: str = A, http=HTTP_A, **params):
    r = http.get(path, headers={"X-Account-Id": aid}, params=params)
    BODIES.append((aid, r.text))
    return r


def _ok(r) -> dict:
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()


ME = _ok(_get("/api/of/v2/users/me"))
CHATS = _ok(_get("/api/of/v2/chats", limit=10))
FAN = next(c["withUser"]["id"] for c in CHATS["list"] if c["withUser"]["username"] == "orchid_fan")
HEAD = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, peek="true"))
BACK = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, before_id=min(m["id"] for m in HEAD["list"])))
MEDIA = _ok(_get(f"/api/of/v2/chats/{FAN}/media", from_user=A))
IMG_URL = MEDIA["list"][0]["media"][0]["files"]["full"]["url"]
IMG = _get("/img", u=IMG_URL)
_MARCH = {"publish_date": "2099-03-01", "publish_date_end": "2099-03-31", "time_zone": "Europe/Ljubljana", "limit": 50}
SCHEDULES = _ok(_get("/api/of/v2/schedules", **_MARCH))
LATER_POST = _ok(_get("/api/of/v2/schedules/later/post", limit=50))
LATER_CHAT = _get("/api/of/v2/schedules/later/chat", limit=50)
QUEUE = _ok(_get("/api/of/v2/messages/queue", limit=10))
NOTES = _ok(_get("/api/of/v2/users/notifications", limit=20))
COUNT = _ok(_get("/api/of/v2/users/notifications/count"))
VAULT = _ok(_get("/api/of/v2/vault/media", limit=24))
VAULT_ITEM = _ok(_get(f"/api/of/v2/vault/media/{VAULT['list'][0]['id']}"))
FOLDERS = _ok(_get("/api/of/v2/vault/lists", limit=10))
LISTS = _ok(_get("/api/of/v2/lists", limit=20))
VIP = next(row for row in LISTS["list"] if row["name"] == "VIP whales")
ONE_LIST = _ok(_get(f"/api/of/v2/lists/{VIP['id']}"))
VIP_USERS = _ok(_get(f"/api/of/v2/lists/{VIP['id']}/users", limit=20))
CHAT_FOLDERS = _ok(_get("/api/of/v2/chats/folders", limit=50))
ONE_CHAT = _ok(_get(f"/api/of/v2/chats/{FAN}"))
SUBSCRIBERS = _ok(_get("/api/of/v2/subscribers", type="active", limit=10))
MONEY = _ok(_get("/api/of/v2/users/notifications/money", types="purchases,tip", limit=10))


async def _sent_run() -> None:
    sent = next(m for m in FAKE.creators[A].masses if m["text"] == "sent mass")
    async with get_session() as s:
        s.add(MassRun(account_id=A, audience_filter="{}", status=MASS_RUN_OK, body="sent mass",
                      queue_id=fanvue_ids.to_alias(A, "mass", sent["uuid"]),
                      sent_at=datetime.fromisoformat(sent["publishedAt"].replace("Z", "+00:00")).replace(tzinfo=None)))

asyncio.run(_sent_run())
QUEUE_SENT = _ok(_get("/api/of/v2/messages/queue", limit=10))


async def _fan_and_banked_sale(cents: int | None) -> None:
    async with get_session() as s:
        if await s.get(Fan, (A, FAN)) is None:
            s.add(Fan(account_id=A, fan_id=FAN))
        if cents is not None:
            s.add(Transaction(account_id=A, fan_id=FAN, kind="ppv_message", amount_cents=cents, net_cents=cents * 8 // 10,
                              occurred_at=datetime.utcnow() - timedelta(hours=1), status="pending",
                              provider_transaction_id="read-surface-spend", source="ledger"))


def _spend_reads() -> dict:
    entry = _ok(_get(f"/admin/fans/{A}/spend-batch", ids=str(FAN)))["spend"][str(FAN)]
    insights = _ok(_get(f"/admin/fans/{A}/{FAN}/insights"))
    return {"spend-batch spend_cents": entry["spend_cents"],
            "insights total_spend_cents": insights["total_spend_cents"],
            "insights spend_30d_cents": insights["spending_power"]["spend_30d_cents"]}


asyncio.run(_fan_and_banked_sale(None))
SPEND_UNKNOWN = _spend_reads()
asyncio.run(_fan_and_banked_sale(2000))
SPEND_BANKED = _spend_reads()
SURFACE = {
    "GET /api/of/v2/users/me": ME,
    "GET /api/of/v2/chats?limit=10": CHATS,
    "GET /api/of/v2/chats/{chat_id}/messages?limit=10&peek=true": HEAD,
    "GET /api/of/v2/chats/{chat_id}/messages?limit=10&before_id": BACK,
    "GET /api/of/v2/chats/{chat_id}/media?from_user={creator}": MEDIA,
    "GET /img?u={media url}": {"status": IMG.status_code, "content-type": IMG.headers.get("content-type"),
                               "bytes": len(IMG.content), "sha256": hashlib.sha256(IMG.content).hexdigest()[:16]},
    "GET /api/of/v2/schedules?publish_date=2099-03-01&publish_date_end=2099-03-31&time_zone=Europe/Ljubljana":
        SCHEDULES,
    "GET /api/of/v2/schedules/later/post?limit=50": LATER_POST,
    "GET /api/of/v2/schedules/later/chat?limit=50": {"status": LATER_CHAT.status_code,
                                                     "detail": LATER_CHAT.json()["detail"]},
    "GET /api/of/v2/messages/queue?limit=10": QUEUE,
    "GET /api/of/v2/messages/queue?limit=10 (after our own sent mass)": QUEUE_SENT,
    "GET /api/of/v2/users/notifications?limit=20": NOTES,
    "GET /api/of/v2/users/notifications/count": COUNT,
    "GET /api/of/v2/vault/media?limit=24": VAULT,
    "GET /api/of/v2/vault/media/{media_id}": VAULT_ITEM,
    "GET /api/of/v2/vault/lists?limit=10": FOLDERS,
    "GET /api/of/v2/lists?limit=20": LISTS,
    "GET /api/of/v2/lists/{list_id}": ONE_LIST,
    "GET /api/of/v2/lists/{list_id}/users?limit=20": VIP_USERS,
    "GET /api/of/v2/chats/folders?limit=50": CHAT_FOLDERS,
    "GET /api/of/v2/chats/{chat_id}": ONE_CHAT,
    "GET /api/of/v2/subscribers?type=active&limit=10": SUBSCRIBERS,
    "GET /api/of/v2/users/notifications/money?types=purchases,tip&limit=10": MONEY,
    "GET /admin/fans/{creator}/spend-batch + /admin/fans/{creator}/{fan}/insights (nothing banked)": SPEND_UNKNOWN,
    "GET /admin/fans/{creator}/spend-batch + /admin/fans/{creator}/{fan}/insights ($20 banked pending)": SPEND_BANKED,
}


def _texts(page: dict) -> list[str]:
    return [m["text"] for m in page["list"]]


def case_every_read_answers_200_and_matches_the_golden_fixture():
    assert IMG.status_code == 200, (IMG.status_code, IMG.text)
    stable = {route: body if isinstance(body, list) else {k: v for k, v in body.items()
                                                          if k not in ("asked_at", "fetched_at")}
              for route, body in SURFACE.items()}
    if WRITE:
        GOLDEN.write_text(json.dumps(stable, indent=2, sort_keys=True) + "\n")
    golden, live = json.loads(GOLDEN.read_text()), json.loads(json.dumps(stable))
    changed = {route: (golden.get(route), live.get(route)) for route in golden | live
               if golden.get(route) != live.get(route)}
    assert not changed, f"regen: --write-golden; changed: {changed}"


def case_me_reads_the_price_from_the_creator_account_and_the_route_cache_holds_both_reads():
    n = len(FAKE.calls)
    assert FAKE.client(A).me()["subscribePrice"] == 9.99
    assert [(m, p) for m, p, *_ in FAKE.calls[n:]] == [("GET", "/v1/users/me"), ("GET", f"/v1/creators/{A}/account")]
    n = len(FAKE.calls)
    assert _ok(_get("/api/of/v2/users/me")) == ME
    assert FAKE.calls[n:] == [], FAKE.calls[n:]


def case_a_creator_with_no_price_reads_null_and_a_zero_price_reads_free():
    assert _ok(_get("/api/of/v2/users/me", B, HTTP_B))["subscribePrice"] is None
    was, FAKE.creators[A].subscription_price = FAKE.creators[A].subscription_price, 0
    try:
        assert FAKE.client(A).me()["subscribePrice"] == 0
    finally:
        FAKE.creators[A].subscription_price = was


def case_a_failed_account_read_keeps_the_profile_with_a_null_price_and_a_dead_grant_still_raises():
    path = f"/v1/creators/{A}/account"
    FAKE.fail(404, {"error": "not_found"}, path=path, times=5)
    try:
        me = FAKE.client(A).me()
    finally:
        FAKE._fails.clear()
    assert (me["username"], me["subscribePrice"]) == ("nova_rae", None), me
    FAKE.fail(401, {"error": "unauthorized"}, path=path, times=5)
    try:
        FAKE.client(A).me()
    except fanvue_client.FanvueAuthDead:
        pass
    else:
        raise AssertionError("a dead grant on the account read was swallowed")
    finally:
        FAKE._fails.clear()


def case_a_malformed_account_answer_reads_null_and_never_fails_the_profile():
    path = f"/v1/creators/{A}/account"
    for body in ({"account": [1]}, [1], {"account": "x"}, {"account": {"subscriptionPrice": "999"}}):
        FAKE.fail(200, body, path=path, times=5)
        try:
            me = fanvue_backend.get_client(A).me()
        finally:
            FAKE._fails.clear()
        assert (me["username"], me["subscribePrice"]) == ("nova_rae", None), (body, me)


def case_an_account_only_scope_refusal_reads_null_and_keeps_the_grant():
    FAKE.fail(403, {"error": "Insufficient scopes"}, path=f"/v1/creators/{A}/account", times=5)
    try:
        me = fanvue_backend.get_client(A).me()
    finally:
        FAKE._fails.clear()
    assert (me["username"], me["subscribePrice"]) == ("nova_rae", None), me
    assert fanvue_backend.get_client(A).me()["subscribePrice"] == 9.99


def case_a_scope_refusal_elsewhere_still_needs_a_reconnect():
    client = FAKE.client(A).api
    FAKE.fail(403, {"error": "Insufficient scopes"}, path="/v1/users/me", times=1)
    try:
        client.request("GET", "/v1/users/me")
    except fanvue_client.FanvueAuthDead as e:
        assert e.code == "missing_scope", e
    else:
        raise AssertionError("a scope refusal on users/me was not auth-dead")
    finally:
        FAKE._fails.clear()


def case_health_probes_read_identity_only():
    n = len(FAKE.calls)
    r = HTTP_A.get("/health", headers={"X-Account-Id": A})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    HTTP_A.get("/health", params={"all_accounts": "true"})
    account = [p for _m, p, *_ in FAKE.calls[n:] if p.endswith("/account")]
    assert account == [], FAKE.calls[n:]
    assert ("GET", "/v1/users/me") in [(m, p) for m, p, *_ in FAKE.calls[n:]], FAKE.calls[n:]


def case_every_message_names_its_sender_by_handle_with_no_extra_fanvue_call():
    for m in HEAD["list"] + BACK["list"]:
        assert m["fromUser"] == {"id": m["fromUser"]["id"],
                                 "username": "nova_rae" if m["fromUser"]["id"] == A else "orchid_fan"}, m
    assert {m["fromUser"]["username"] for m in HEAD["list"] + BACK["list"]} == {"nova_rae", "orchid_fan"}
    n = len(FAKE.calls)
    _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10))
    thread = f"/v1/chats/{_FANS['orchid_fan']}"
    assert {p for _, p, *_ in FAKE.calls[n:]} <= {f"{thread}/messages", f"{thread}/media"}, FAKE.calls[n:]


def case_the_poll_batch_names_each_sender_by_handle_too():
    fake, creator, fan = FakeFanvue(), _uuid(0xC, 105), _uuid(0xF, 105)
    fake.add_creator(creator, "batch_rae", "Batch Rae", "batch.rae@example.invalid")
    fake.add_fan(creator, fan, "batch_fan", "Batch Fan")
    fake.add_message(creator, fan, _uuid(0x6, 105), datetime(2026, 11, 20, tzinfo=timezone.utc), from_creator=False,
                     text="in")
    fake.add_message(creator, fan, _uuid(0x6, 106), datetime(2026, 11, 21, tzinfo=timezone.utc), from_creator=True,
                     text="out")
    chat = fanvue_ids.to_alias(creator, "fan", fan)
    rows = fake.client(creator).messages_batch([chat])[chat]
    assert [r["fromUser"] for r in rows] == [{"id": chat, "username": "batch_fan"},
                                             {"id": creator, "username": "batch_rae"}], rows


def case_the_chat_list_names_fans_by_alias_newest_first():
    fans = [(c["withUser"]["username"], c["withUser"]["name"]) for c in CHATS["list"]]
    assert fans == [("quartz_fan", "QP"), ("orchid_fan", "Orchid Wanderer")], fans
    assert CHATS["hasMore"] is False, CHATS
    assert all(isinstance(c["withUser"]["id"], int) for c in CHATS["list"]), CHATS
    last = CHATS["list"][0]["lastMessage"]
    assert last["fromUser"]["id"] == A and last["text"] == "hi QP" and _LO <= last["id"] < _HI, last


def case_a_chat_muted_on_fanvue_reads_muted_and_every_other_reads_not_muted():
    assert [c["isMutedNotifications"] for c in CHATS["list"]] == [False, False], CHATS
    fan = fanvue_ids.to_uuid(A, "fan", FAN)
    FAKE.creators[A].muted.add(fan)
    try:
        rows = FAKE.client(A).list_chats(limit=10)["list"]
        one = FAKE.client(A).get_chat(FAN)
    finally:
        FAKE.creators[A].muted.discard(fan)
    assert {c["withUser"]["username"]: c["isMutedNotifications"] for c in rows} == {
        "quartz_fan": False, "orchid_fan": True}, rows
    assert one["isMutedNotifications"] is True, one
    assert FAKE.client(A)._chat_row({"user": {}})["isMutedNotifications"] is False


def case_folders_are_the_custom_lists_and_one_chat_is_its_list_row():
    assert [(f["id"], f["name"], f["isPinnedToChat"]) for f in CHAT_FOLDERS["list"]] == [
        (r["id"], r["name"], False) for r in LISTS["list"] if r["type"] == "custom"], CHAT_FOLDERS
    assert ONE_CHAT == next(c for c in CHATS["list"] if c["withUser"]["id"] == FAN), ONE_CHAT


def case_message_ids_sit_in_range_and_fall_as_pages_go_back():
    head, back = [m["id"] for m in HEAD["list"]], [m["id"] for m in BACK["list"]]
    assert len(head) == len(back) == 10, (head, back)
    assert all(_LO <= i < _HI for i in head + back), head + back
    assert head == sorted(head, reverse=True) and back == sorted(back, reverse=True), (head, back)
    assert max(back) < min(head), (head, back)


def case_a_tie_across_the_head_page_edge_lands_on_the_before_id_page():
    assert _texts(HEAD)[-1] == "message 54" and _texts(BACK)[0] == "message 53", (_texts(HEAD), _texts(BACK))


def case_paging_back_by_before_id_returns_every_message_exactly_once():
    seen, page = list(HEAD["list"]), HEAD
    while page["list"]:
        page = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, before_id=page["list"][-1]["id"]))
        seen += page["list"]
    texts = [m["text"] for m in seen]
    want = {f"broadcast {i}" if i % 7 == 0 else f"message {i}" for i in range(64)}
    assert len(texts) == 64 and set(texts) == want, sorted(set(want) - set(texts))
    assert [m["id"] for m in seen] == sorted((m["id"] for m in seen), reverse=True)


def case_before_id_never_answers_an_empty_page_while_older_messages_remain():
    fan = _ok(_get("/api/of/v2/chats", B, HTTP_B, limit=10))["list"][0]["withUser"]["id"]
    want = {"other agency fan", *(f"tie {i}" for i in range(13)), *(f"before tie {i}" for i in (1, 2, 3))}
    for limit in (10, 1):
        page = _ok(_get(f"/api/of/v2/chats/{fan}/messages", B, HTTP_B, limit=limit))
        seen = list(page["list"])
        while page["hasMore"]:
            page = _ok(_get(f"/api/of/v2/chats/{fan}/messages", B, HTTP_B, limit=limit, before_id=seen[-1]["id"]))
            assert page["list"], (limit, [m["text"] for m in seen])
            seen += page["list"]
        texts = [m["text"] for m in seen]
        assert len(texts) == len(want) and set(texts) == want, (limit, texts)


def case_a_limit_above_50_walks_pages_and_keeps_fans_and_broadcasts():
    n = len(FAKE.calls)
    page = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=100))
    rows = page["list"]
    assert len(rows) == 64 and len({m["id"] for m in rows}) == 64, len(rows)
    assert page["hasMore"] is False, page["hasMore"]
    assert sum(m["fromUser"]["id"] == FAN for m in rows) == 36, [m["fromUser"] for m in rows]
    assert sum(m["isFromQueue"] for m in rows) == 10, rows
    walk = [q for q in FAKE.calls[n:] if q[1].endswith("/messages") and q[3].get("limit") == 50]
    assert len(walk) == 2, walk


def case_a_thread_page_shows_each_messages_media_in_onlyfans_shape_with_one_media_read():
    by_text = {m["text"]: m for m in HEAD["list"]}
    ppv, photo = by_text["message 60"], by_text["message 61"]
    assert sorted(m["id"] for m in ppv["media"]) == sorted(fanvue_ids.to_alias(A, "media", _uuid(0xC, i))
                                                           for i in (1, 2)), ppv
    assert ppv["mediaCount"] == 2 and photo["mediaCount"] == 1, (ppv, photo)
    item = photo["media"][0]
    assert item["id"] == fanvue_ids.to_alias(A, "media", _uuid(0xC, 3)) and item["type"] == "photo", item
    assert set(item["files"]) == {"full", "thumb", "preview", "squarePreview"}, item
    assert item["files"]["full"]["url"] in FAKE.cdn_files, item
    assert all(m["media"] == [] and m["mediaCount"] == 0 for m in HEAD["list"] if m not in (ppv, photo)), HEAD
    for params in ({}, {"before_id": min(m["id"] for m in HEAD["list"]), "refresh": "true"}):
        n = len(FAKE.calls)
        _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, peek="true", **params))
        assert [c[1].rsplit("/", 1)[1] for c in FAKE.calls[n:]] == ["messages", "media"], FAKE.calls[n:]


def case_thread_media_joins_a_null_sent_at_item_and_drops_a_creator_item_on_a_fan_message():
    media = FAKE.creators[A].media[_uuid(0xF, 1)]
    item = next(i for i in media if i["uuid"] == _uuid(0xC, 3))
    stray = {**item, "uuid": _uuid(0xC, 9), "ownerUuid": A}
    item["sentAt"] = None
    media.append(stray)
    try:
        page = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, peek="true"))
    finally:
        item["sentAt"] = item["created_at"]
        media.remove(stray)
    photo = next(m for m in page["list"] if m["text"] == "message 61")
    assert [m["id"] for m in photo["media"]] == [fanvue_ids.to_alias(A, "media", _uuid(0xC, 3))], photo
    assert photo["mediaCount"] == 1, photo
    assert fanvue_ids.lookup(A, "media", _uuid(0xC, 9)) is None


def case_a_stuck_media_cursor_stops_the_thread_join_and_keeps_the_page():
    path = f"/v1/chats/{_uuid(0xF, 1)}/media"
    FAKE.fail(200, {"data": [], "nextCursor": "stuck"}, path=path, times=3)
    n = len(FAKE.calls)
    try:
        page = _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, peek="true"))
    finally:
        FAKE._fails = [f for f in FAKE._fails if f[0] != path]
    assert len([c for c in FAKE.calls[n:] if c[1] == path]) == 2, FAKE.calls[n:]
    assert [m["text"] for m in page["list"]] == [m["text"] for m in HEAD["list"]], page
    assert all(m["media"] == [] and m["mediaCount"] == 0 for m in page["list"]), page


def case_creator_only_chat_media_keeps_only_the_creators_items():
    rows = MEDIA["list"]
    assert [(r["fromUser"]["id"], r["mediaCount"], r["price"], r["isFree"]) for r in rows] == [(A, 2, 15.0, False)]
    assert all(m["type"] == "photo" for m in rows[0]["media"]), rows
    every = _ok(_get(f"/api/of/v2/chats/{FAN}/media"))
    assert {r["fromUser"]["id"] for r in every["list"]} == {A, FAN}, every


def case_a_foreign_from_user_answers_422_on_fanvue():
    for who in (str(FAN), B, A.upper(), "nope"):
        r = _get(f"/api/of/v2/chats/{FAN}/media", from_user=who)
        assert r.status_code == 422, (who, r.status_code, r.text)
        r = _get(f"/api/of/v2/chats/{FAN}/media/photos", from_user=who)
        assert r.status_code == 422, (who, r.status_code, r.text)


def case_a_first_media_page_walks_past_an_upstream_page_of_fan_items():
    page = _ok(_get(f"/api/of/v2/chats/{FAN}/media", from_user=A, limit=1))
    assert [(r["fromUser"]["id"], r["createdAt"]) for r in page["list"]] == [(A, "2026-11-20T10:00:00.000Z")], page
    assert page["hasMore"] is False and page["nextLastId"] is None, page
    assert [(r["mediaCount"], len(r["media"])) for r in page["list"]] == [(2, 2)], page
    newest = _ok(_get(f"/api/of/v2/chats/{FAN}/media", limit=1))
    assert len(newest["list"]) == 1 and newest["hasMore"] is True, newest


def case_a_media_offset_answers_501_and_last_id_pages_on():
    r = _get(f"/api/of/v2/chats/{FAN}/media", offset=20)
    assert r.status_code == 501 and r.json()["detail"] == "not_built:chat_media", r.text
    for route in (f"/api/of/v2/chats/{FAN}/media", f"/api/of/v2/chats/{FAN}/media/photos"):
        assert _ok(_get(route, last_id=MEDIA["list"][0]["id"]))["list"] == [], route


def case_purchased_opened_and_kind_each_filter_chat_media():
    cedar = next(f for f, v in FAKE.creators[B].fans.items() if v["handle"] == "cedar_fan")
    at = "2026-11-20T11:{:02d}:00.000Z".format
    for n, (owner, kind, cents, bought) in enumerate(((B, "image", 900, False), (B, "video", 500, True),
                                                       (cedar, "image", None, False)), start=10):
        FAKE.add_chat_media(B, cedar, f"00000000-0000-4000-8000-00090000{n:04x}",
                            f"00000000-0000-4000-8000-00091000{n:04x}", owner,
                            datetime(2026, 11, 20, 11, n, tzinfo=timezone.utc), media_type=kind,
                            price_cents=cents, purchased=bought)
    fan = _ok(_get("/api/of/v2/chats", B, HTTP_B, limit=10))["list"][0]["withUser"]["id"]
    for route, params, want in ((f"/api/of/v2/chats/{fan}/media", {}, [at(12), at(11), at(10)]),
                                (f"/api/of/v2/chats/{fan}/media", {"purchased": 1}, [at(11)]),
                                (f"/api/of/v2/chats/{fan}/media", {"opened": 1}, [at(12), at(11)]),
                                (f"/api/of/v2/chats/{fan}/media/videos", {}, [at(11)])):
        page = _ok(_get(route, B, HTTP_B, **params))
        assert [r["createdAt"] for r in page["list"]] == want, (route, params, page)


def case_onlyfans_and_fansly_keep_their_integer_from_user_check():
    for aid in (_OF, _FANSLY):
        for route in ("/api/of/v2/chats/77/media", "/api/of/v2/chats/77/media/photos"):
            for bad in ("abc", "１２"):
                r = _get(route, aid, from_user=bad)
                assert r.status_code == 422, (aid, route, bad, r.status_code, r.text)
                assert [e["loc"] for e in r.json()["detail"]] == [["query", "from_user"]], r.json()
            r = _get(route, aid, from_user="1.0")
            assert r.status_code != 422, (aid, route, r.status_code, r.text)


def case_every_message_read_sent_mark_as_read_false_with_the_pinned_version():
    cut, peek_cut = BACK["list"][0]["id"], BACK["list"][4]["id"]
    for params in ({}, {"peek": "true"}, {"before_id": cut}, {"before_id": peek_cut, "peek": "true"}):
        n = len(FAKE.requests)
        _ok(_get(f"/api/of/v2/chats/{FAN}/messages", limit=10, **params))
        sent = [r["query"] for r in FAKE.requests[n:] if r["path"].endswith("/messages")]
        assert sent and all(q.get("markAsRead") == "false" for q in sent), (params, sent)
        assert all(("before_id" in params) == bool(q.get("sentBefore")) for q in sent), (params, sent)
    reads = [r for r in FAKE.requests if r["path"].endswith("/messages")]
    assert all(r["query"].get("markAsRead") == "false" for r in reads), reads
    api = [r for r in FAKE.requests if r["host"] == "api.fanvue.com"]
    assert api and all(r["headers"].get("X-Fanvue-API-Version") == "2025-06-26" for r in api), api
    assert [c for c in FAKE.calls if FAKE.effect(c) == "write"] == [], FAKE.calls
    assert FAKE.unmodelled == [], FAKE.unmodelled


def case_a_before_id_page_sends_both_dates_at_its_send_time_plus_one_ms():
    paged = [r["query"] for r in FAKE.requests if r["path"].endswith("/messages") and r["query"].get("sentBefore")]
    assert paged[0]["sentBefore"] == paged[0]["receivedBefore"] == "2026-11-20T09:54:00.001Z", paged[0]


def case_img_reaches_the_fake_cdn_without_a_bearer():
    assert IMG.content == FAKE.cdn_files[IMG_URL], IMG.content
    hits = [r for r in FAKE.cdn_requests if r["url"] == IMG_URL]
    assert hits and all("authorization" not in {k.lower() for k in r["headers"]} for r in hits), hits


def _texts_of(page: dict) -> list[tuple[str, str]]:
    return [(i["type"], i["entity"]["text"]) for i in page["list"]]


def case_schedules_hold_the_scheduled_post_and_mass_but_no_past_published_or_draft_post():
    every = _ok(_get("/api/of/v2/schedules"))
    assert _texts_of(every) == [("post", "scheduled post"), ("chat", "scheduled mass"), ("chat", "month edge mass")], every
    assert every["hasMore"] is False, every
    post, mass = every["list"][0], every["list"][1]
    assert post["publishDateTime"] == post["entity"]["scheduledAt"] == "2099-03-10T17:00:00.000Z", post
    assert (post["entity"]["price"], post["entity"]["mediaCount"]) == (10.0, 2), post
    assert mass["publishDateTime"] == mass["entity"]["scheduledAt"] == "2099-03-12T09:00:00.000Z", mass
    assert (mass["entity"]["price"], mass["entity"]["mediaCount"]) == (5.0, 1), mass
    assert all(isinstance(i["id"], int) and i["id"] == i["entity"]["id"] for i in every["list"]), every
    assert post["id"] != mass["id"], every


def case_schedules_answer_by_month_in_the_asked_time_zone():
    assert _texts_of(SCHEDULES) == [("post", "scheduled post"), ("chat", "scheduled mass")], SCHEDULES
    april = _ok(_get("/api/of/v2/schedules", **{**_MARCH, "publish_date": "2099-04-01", "publish_date_end": "2099-04-30"}))
    assert _texts_of(april) == [("chat", "month edge mass")], april
    utc = _ok(_get("/api/of/v2/schedules", **{**_MARCH, "time_zone": "UTC"}))
    assert [t for _, t in _texts_of(utc)] == ["scheduled post", "scheduled mass", "month edge mass"], utc
    capped = _ok(_get("/api/of/v2/schedules", **{**_MARCH, "time_zone": "UTC", "limit": 2}))
    assert len(capped["list"]) == 2 and capped["hasMore"] is True, capped


def case_later_post_lists_drafts_and_later_chat_answers_501():
    assert [(i["type"], i["publishDateTime"], i["entity"]["text"], i["entity"]["isPublishedWithPeriod"])
            for i in LATER_POST["list"]] == [("post", None, "draft post", True)], LATER_POST
    assert (LATER_POST["hasMore"], LATER_POST["syncInProcess"]) == (False, False), LATER_POST
    assert LATER_POST["list"][0]["entity"]["postedAt"] == "2026-11-20T11:00:00.000Z", LATER_POST
    assert (LATER_CHAT.status_code, LATER_CHAT.json()["detail"]) == (501, "platform_lacks:schedules_later_chat"), \
        LATER_CHAT.text


def case_the_mass_queue_holds_scheduled_masses_in_send_order_with_list_aliases():
    rows = QUEUE["list"]
    assert [(r["text"], r["scheduledDate"], r["price"], r["mediaCount"]) for r in rows] == [
        ("scheduled mass", "2099-03-12T09:00:00.000Z", 5.0, 1),
        ("month edge mass", "2099-03-31T23:30:00.000Z", 0.0, 0)], rows
    assert QUEUE["hasMore"] is False, QUEUE
    assert all(isinstance(r["id"], str) and r["id"].isdigit() for r in rows), rows
    assert [len(r["userLists"]) for r in rows] == [1, 2] and all(i.isdigit() for r in rows for i in r["userLists"]), rows
    assert len({i for r in rows for i in r["userLists"]}) == 3, rows
    assert [len(r["excludedLists"]) for r in rows] == [0, 1] and rows[1]["excludedLists"][0].isdigit(), rows
    assert rows[1]["excludedLists"][0] not in {i for r in rows for i in r["userLists"]}, rows
    assert [len(r["media"]) for r in rows] == [1, 0] and isinstance(rows[0]["media"][0]["id"], int), rows
    by_id = {str(i["id"]): i["entity"]["text"] for i in _ok(_get("/api/of/v2/schedules"))["list"]}
    assert [by_id[r["id"]] for r in rows] == ["scheduled mass", "month edge mass"], (by_id, rows)


def case_the_mass_queue_pages_by_limit_and_offset():
    first = _ok(_get("/api/of/v2/messages/queue", limit=1, offset=0))
    second = _ok(_get("/api/of/v2/messages/queue", limit=1, offset=1))
    third = _ok(_get("/api/of/v2/messages/queue", limit=1, offset=2))
    past = _ok(_get("/api/of/v2/messages/queue", limit=1, offset=3))
    assert [r["text"] for r in first["list"]] == ["scheduled mass"] and first["hasMore"] is True, first
    assert [r["text"] for r in second["list"]] == ["month edge mass"] and second["hasMore"] is True, second
    assert [r["text"] for r in third["list"]] == ["sent mass"] and third["hasMore"] is False, third
    assert third["list"][0]["isCanceled"] is False and "scheduledDate" not in third["list"][0], third
    assert past == {"list": [], "hasMore": False}, past


def case_the_mass_queue_walks_past_five_pages_of_sent_masses_and_never_answers_empty_with_more():
    for i in range(55):
        FAKE.add_mass(B, f"00000000-0000-4000-8000-00080000{i:04x}", datetime(2026, 11, 1, tzinfo=timezone.utc)
                      + timedelta(minutes=i), text=f"bulk {i}", status="SCHEDULED",
                      scheduled_at=datetime(2099, 5, 1, tzinfo=timezone.utc) + timedelta(minutes=i))
    for i in range(260):
        FAKE.add_mass(B, f"00000000-0000-4000-8000-00081000{i:04x}", datetime(2026, 11, 2, tzinfo=timezone.utc)
                      + timedelta(minutes=i), text=f"sent {i}")
    n = len(FAKE.calls)
    page = _ok(_get("/api/of/v2/messages/queue", B, HTTP_B, limit=50, offset=50))
    assert [r["text"] for r in page["list"]] == [f"bulk {i}" for i in range(50, 55)], page
    assert page["hasMore"] is False, page
    walk = [q for q in FAKE.calls[n:] if q[1] == "/v1/chats/mass-messages"]
    assert [q[3].get("cursor") for q in walk] == [None, *(str(c) for c in range(50, 301, 50))], walk
    assert all(q[3]["size"] == 50 for q in walk), walk
    first = _ok(_get("/api/of/v2/messages/queue", B, HTTP_B, limit=10))
    assert [r["text"] for r in first["list"]] == [f"bulk {i}" for i in range(10)] and first["hasMore"] is True, first
    deep = _ok(_get("/api/of/v2/messages/queue", B, HTTP_B, limit=1, offset=54))
    assert [r["text"] for r in deep["list"]] == ["bulk 54"] and deep["hasMore"] is False, deep
    assert _ok(_get("/api/of/v2/messages/queue", B, HTTP_B, limit=10, offset=55)) == {"list": [], "hasMore": False}


_TABS = {"commented": [6], "favorited": [7], "purchases": [9], "subscribed": [10], "tip": [11, 11], "followed": [12],
         "promotion": [14, 19], "account_health": [26], "poll": [27], "at_risk": [28]}


def case_notifications_are_of_shaped_newest_first_with_fans_as_aliases():
    rows = NOTES["list"]
    fans = {c["withUser"]["username"]: c["withUser"]["id"] for c in CHATS["list"]}
    assert [r["type"] for r in rows] == ["commented", "favorited", "subscribed", "followed", "promotion", "promotion",
                                         "account_health", "poll", "at_risk", "purchases", "tip", "tip"], rows
    assert NOTES["hasMore"] is False, NOTES
    assert [r["isRead"] for r in rows] == [False, True, True, True, False, True, True, True, True, True, False,
                                           False], rows
    assert rows[0]["text"] == "Orchid Wanderer commented on your post: love it", rows[0]
    assert rows[0]["user"]["name"] == "Orchid Wanderer" and rows[0]["user"]["username"] == "orchid_fan", rows[0]
    assert rows[0]["user"]["id"] == rows[1]["user"]["id"] == fans["orchid_fan"] == FAN, rows
    assert rows[9]["user"]["id"] == rows[10]["user"]["id"] == fans["quartz_fan"], rows
    assert [r["text"] for r in rows[9:]] == ["Quartz Pilot purchased your content for $20.00",
                                             "Quartz Pilot sent you a $5.00 tip",
                                             "Orchid Wanderer sent you a $3.00 tip"], rows
    assert all(r["user"] is None for r in rows[4:9]), rows
    assert all(isinstance(r["id"], int) and 0 < r["id"] < 2 ** 53 for r in rows), rows
    assert len({r["id"] for r in rows}) == 12, rows
    assert rows[0]["createdAt"] == "2026-11-20T14:00:00.000Z", rows[0]


def case_notification_tabs_map_fanvue_event_types():
    for tab, want in _TABS.items():
        n = len(FAKE.requests)
        page = _ok(_get("/api/of/v2/users/notifications", type=tab, limit=20))
        assert [i["type"] for i in page["list"]] == [tab] * len(want), (tab, page)
        sent = [r["query"].get("eventType") for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"]
        sent = [None if s is None else str(s) for s in sent]
        assert sent == ([str(want[0])] if len(set(want)) == 1 else [None]), (tab, sent)


def case_notifications_page_by_offset_walking_next_cursor():
    seen, n = [], len(FAKE.requests)
    for offset in range(0, 14, 5):
        page = _ok(_get("/api/of/v2/users/notifications", limit=5, offset=offset))
        seen += page["list"]
        assert page["hasMore"] is (offset + 5 < 12), (offset, page["hasMore"])
    assert [r["id"] for r in seen] == [r["id"] for r in NOTES["list"]], seen
    cursors = [r["query"].get("cursor") for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"]
    assert cursors == [None, None, None], cursors
    n = len(FAKE.requests)
    page = _ok(_get("/api/of/v2/users/notifications", type="promotion", limit=1, offset=1))
    assert [i["type"] for i in page["list"]] == ["promotion"] and page["hasMore"] is False, page
    walk = [r["query"] for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"]
    assert [(q.get("cursor"), str(q["limit"])) for q in walk] == [(None, "100")], walk


def case_related_user_keeps_that_chat_fans_notifications():
    fans = {c["withUser"]["username"]: c["withUser"]["id"] for c in CHATS["list"]}
    mine = _ok(_get("/api/of/v2/users/notifications", related_user=FAN, limit=20))
    assert [r["type"] for r in mine["list"]] == ["commented", "favorited", "tip"], mine
    assert {r["user"]["id"] for r in mine["list"]} == {FAN} and mine["hasMore"] is False, mine
    comments = _ok(_get("/api/of/v2/users/notifications", related_user=FAN, type="commented", limit=20))
    assert [r["text"] for r in comments["list"]] == ["Orchid Wanderer commented on your post: love it"], comments
    theirs = _ok(_get("/api/of/v2/users/notifications", related_user=fans["quartz_fan"], limit=2))
    assert [r["type"] for r in theirs["list"]] == ["subscribed", "followed"] and theirs["hasMore"] is True, theirs


def case_a_sparse_tab_walks_past_five_pages_and_a_deep_offset_never_answers_empty_with_more():
    for i in range(600):
        FAKE.add_notification(B, f"00000000-0000-4000-8000-00042000{i:04x}",
                              datetime(2026, 11, 25, tzinfo=timezone.utc) + timedelta(minutes=i), 12)
    for i, code in enumerate((14, 19)):
        FAKE.add_notification(B, f"00000000-0000-4000-8000-00043000{i:04x}",
                              datetime(2026, 11, 24, tzinfo=timezone.utc) - timedelta(minutes=i), code)
    n = len(FAKE.requests)
    promo = _ok(_get("/api/of/v2/users/notifications", B, HTTP_B, type="promotion", limit=5))
    assert [r["type"] for r in promo["list"]] == ["promotion", "promotion"] and promo["hasMore"] is False, promo
    walk = [r["query"].get("cursor") for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"]
    assert walk == [None, *(str(c) for c in range(100, 601, 100))], walk
    n = len(FAKE.requests)
    combined = _ok(_get("/api/of/v2/users/notifications", B, HTTP_B, type="promotion", limit=5, include_counts="true"))
    counts = combined.pop("counts")
    assert combined == promo and counts["promotion"] == 0, (combined, counts)
    assert [r["query"].get("cursor") for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"] == walk
    deep = _ok(_get("/api/of/v2/users/notifications", B, HTTP_B, type="followed", limit=10, offset=590))
    assert len(deep["list"]) == 10 and deep["hasMore"] is False, deep
    assert _ok(_get("/api/of/v2/users/notifications", B, HTTP_B, type="followed", limit=10, offset=600)) == \
        {"list": [], "hasMore": False}
    tail = _ok(_get("/api/of/v2/users/notifications", B, HTTP_B, limit=5, offset=599))
    assert [r["type"] for r in tail["list"]] == ["followed", "promotion", "promotion"] and tail["hasMore"] is False


class _StuckCursor:
    def __init__(self) -> None:
        self.calls = 0

    def request(self, method, url, **_kw):
        self.calls += 1
        if self.calls > 500:
            raise AssertionError("walk never stopped")
        body = {"data": [], "nextCursor": "same"}
        return type("R", (), {"status_code": 200, "content": b"{}", "json": lambda _self: body})()


def case_a_constant_cursor_with_empty_pages_stops_the_walk_and_answers_empty_without_more():
    from fanvue_shim import FanvueShimClient
    from fanvue_client import StaticGrant
    token = StaticGrant("synthetic", "synthetic")
    for read, own in ((lambda c: c.scheduled_messages(limit=10), ["sent mass"]), (lambda c: c.schedules(), []),
                      (lambda c: c.notifications(type="promotion", limit=5), []),
                      (lambda c: c.schedules_later_post(), [])):
        stuck = _StuckCursor()
        page = read(FanvueShimClient(A, stuck, grant_store=token))
        assert [i["text"] for i in page["list"]] == own and page["hasMore"] is False, page
        assert stuck.calls <= 4, stuck.calls


def case_the_payout_tab_and_an_unmapped_tab_answer_501():
    for params, reason in (({"type": "payout"}, "platform_lacks:notifications_payout"),
                           ({"type": "mentioned"}, "platform_lacks:notifications_type")):
        r = _get("/api/of/v2/users/notifications", **params)
        assert (r.status_code, r.json()["detail"]) == (501, reason), (params, r.status_code, r.text)


def case_the_money_strip_shows_only_amounts_the_seeded_earnings_hold():
    import re
    sold = {(e["user"]["handle"], e["date"]): e for e in FAKE.creators[A].earnings if e["user"]}
    kinds = {"purchases": ("message", "post"), "tip": ("tip",)}
    assert [len(MONEY[t]["list"]) for t in kinds] == [1, 2], MONEY
    for t, sources in kinds.items():
        for row in MONEY[t]["list"]:
            e = sold[(row["user"]["username"], row["createdAt"])]
            assert e["source"] in sources, (row, e)
            got = re.search(r"\$\s?([\d,]+(?:\.\d{1,2})?)", row["text"])
            assert got and round(float(got[1]) * 100) == e["gross"], (row, e)


def case_the_count_reads_only_the_newest_100_notifications():
    import relay_cache

    for i in range(150):
        FAKE.add_notification(B, f"00000000-0000-4000-8000-00044000{i:04x}",
                              datetime(2030, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=i), 10, is_read=False)
    relay_cache.invalidate("notifications_count", B)
    n = len(FAKE.requests)
    got = _ok(_get("/api/of/v2/users/notifications/count", B, HTTP_B))
    assert got["all"] == got["subscribed"] == 100, got
    walk = [r["query"] for r in FAKE.requests[n:] if r["path"] == "/v1/notifications"]
    assert [(q.get("cursor"), str(q["limit"])) for q in walk] == [(None, "100")], walk


def case_deleting_a_queued_mass_refuses_by_name_before_any_upstream_read():
    queue_id = QUEUE["list"][0]["id"]
    n = len(FAKE.requests)
    r = HTTP_A.delete(f"/api/of/v2/messages/queue/{queue_id}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:unsend_mass_message"), (r.status_code, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]
    r = HTTP_A.delete(f"/api/of/v2/messages/queue/{queue_id}", params={"type": "chat"}, headers={"X-Account-Id": A})
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:cancel_scheduled_mass_message"), (r.status_code, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


_DAY = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
_FANS = {v["handle"]: k for k, v in FAKE.creators[A].fans.items()}


def _at(days: int) -> str:
    return (_DAY - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _vault_url(n: int, kind: str) -> str:
    return f"https://media.fanvue.com/fake/vault/{n:08x}/{kind}.jpg"


def case_vault_media_lists_ready_items_newest_first_with_variant_files():
    rows = VAULT["list"]
    assert [(r["type"], r["createdAt"], r["isReady"], r["hasError"], r["canView"]) for r in rows] == [
        ("photo", _at(1), True, False, True), ("photo", _at(2), True, False, True),
        ("video", _at(3), True, False, True)], rows
    assert VAULT["hasMore"] is False, VAULT
    assert rows[0]["files"] == {
        "thumb": {"url": _vault_url(1, "thumbnail"), "width": 300, "height": 300},
        "squarePreview": {"url": _vault_url(1, "thumbnail_gallery"), "width": 480, "height": 480},
        "preview": {"url": _vault_url(1, "main"), "width": 1080, "height": 1350},
        "full": {"url": _vault_url(1, "main"), "width": 1080, "height": 1350}}, rows[0]
    assert rows[2]["duration"] == 33 and "duration" not in rows[0], rows
    assert [fanvue_ids.to_uuid(A, "media", r["id"]) for r in rows] == [
        "00000000-0000-4000-8000-000300000001", "00000000-0000-4000-8000-000300000002",
        "00000000-0000-4000-8000-000300000003"], rows
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/media"][0]
    assert sent["status"] == "ready" and sent["variants"] == "main,thumbnail,thumbnail_gallery", sent


def case_vault_media_drops_fanvue_documents():
    assert any(v["mediaType"] == "document" and v["status"] == "ready" for v in FAKE.creators[A].vault)
    assert "document" not in {r["type"] for r in VAULT["list"]}, VAULT
    beach = _ok(_get("/api/of/v2/vault/media", list_id=FOLDERS["list"][0]["id"]))
    assert [r["createdAt"] for r in beach["list"]] == [_at(1), _at(2)], beach
    doc = next(v["uuid"] for v in FAKE.creators[A].vault if v["mediaType"] == "document")
    r = _get(f"/api/of/v2/vault/media/{fanvue_ids.to_alias(A, 'media', doc)}")
    assert r.status_code == 404, r.text


def case_fanvue_vault_reads_skip_the_response_cache():
    for path in ("/api/of/v2/vault/media", f"/api/of/v2/vault/media/{VAULT_ITEM['id']}"):
        upstream = "/v1/media" if path.endswith("media") else "/v1/media/00000000-0000-4000-8000-000300000001"
        n = len(FAKE.requests)
        assert _ok(_get(path, limit=7)) == _ok(_get(path, limit=7))
        assert [r["path"] for r in FAKE.requests[n:]].count(upstream) == 2, (path, FAKE.requests[n:])


def case_vault_media_filters_by_folder_alias_and_kind():
    folder = {f["name"]: f["id"] for f in FOLDERS["list"]}
    beach = _ok(_get("/api/of/v2/vault/media", list_id=folder["Beach day"]))
    assert [r["createdAt"] for r in beach["list"]] == [_at(1), _at(2)], beach
    sent = [r["query"] for r in FAKE.requests if r["path"] == "/v1/media"][-1]
    assert sent["folderName"] == "Beach day", sent
    videos = _ok(_get("/api/of/v2/vault/media", type="video"))
    assert [r["createdAt"] for r in videos["list"]] == [_at(3)], videos
    assert _ok(_get("/api/of/v2/vault/media", type="photo", list_id=folder["Outfits"]))["list"] == []
    r = _get("/api/of/v2/vault/media", type="gif")
    assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:vault_media_gif"), r.text
    for params in ({"sort": "asc"}, {"query": "beach"}, {"before_publish_date": "2026-11-01"}, {"field": "likes"}):
        r = _get("/api/of/v2/vault/media", **params)
        assert (r.status_code, r.json()["detail"]) == (501, "not_built:vault_media"), (params, r.text)
    r = _get("/api/of/v2/vault/media", list_id=FAN)
    assert r.status_code == 404, r.text


def case_vault_media_pages_by_offset_across_fanvue_cursors():
    for i in range(60):
        FAKE.add_vault_media(B, f"00000000-0000-4000-8000-0003{i + 0x100:08x}",
                             datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(hours=i))
    first = _ok(_get("/api/of/v2/vault/media", B, HTTP_B, limit=24, offset=24))
    assert len(first["list"]) == 24 and first["hasMore"] is True, first
    n = len(FAKE.requests)
    last = _ok(_get("/api/of/v2/vault/media", B, HTTP_B, limit=24, offset=48))
    assert len(last["list"]) == 12 and last["hasMore"] is False, last
    assert last["list"][-1]["createdAt"] == "2026-10-01T00:00:00.000Z", last["list"][-1]
    walk = [r["query"].get("cursor") for r in FAKE.requests[n:] if r["path"] == "/v1/media"]
    assert walk == [None, "50"], walk


def case_one_vault_item_by_alias_and_an_alias_of_another_kind_answers_404():
    assert VAULT_ITEM == VAULT["list"][0], (VAULT_ITEM, VAULT["list"][0])
    sent = [r["query"] for r in FAKE.requests if r["path"].startswith("/v1/media/")][0]
    assert sent["variants"] == "main,thumbnail,thumbnail_gallery", sent
    for other in (FAN, FOLDERS["list"][0]["id"], VIP["id"], 123456789012345):
        r = _get(f"/api/of/v2/vault/media/{other}")
        assert r.status_code == 404, (other, r.status_code, r.text)


def case_vault_folders_key_on_name_with_has_media_from_the_folder_detail():
    rows = FOLDERS["list"]
    assert [(r["type"], r["name"], r["hasMedia"], r["mediaCount"]) for r in rows] == [
        ("custom", "Beach day", True, 4), ("custom", "Outfits", True, 1), ("custom", "Empty shoot", False, 0)], rows
    assert FOLDERS["hasMore"] is False, FOLDERS
    assert [fanvue_ids.to_uuid(A, "vault_folder", r["id"]) for r in rows] == ["Beach day", "Outfits", "Empty shoot"]
    detail = [r["path"] for r in FAKE.requests if r["path"].startswith("/v1/vault/folders/")]
    assert detail[:3] == ["/v1/vault/folders/Beach%20day", "/v1/vault/folders/Outfits",
                          "/v1/vault/folders/Empty%20shoot"], detail
    page = _ok(_get("/api/of/v2/vault/lists", limit=1, offset=1))
    assert [r["name"] for r in page["list"]] == ["Outfits"] and page["hasMore"] is True, page
    r = _get("/api/of/v2/vault/lists", query="beach")
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:vault_lists"), r.text


def case_manager_queue_open_walks_masses_once():
    n = len(FAKE.requests)
    calendar = _ok(_get("/api/of/v2/schedules", **_MARCH, mass_limit=250))
    mass = calendar.pop("massQueue", None)
    if mass is None:
        mass = {"list": [m for m in _ok(_get("/api/of/v2/messages/queue"))["list"] if m.get("scheduledDate")],
                "partial": False}
    paths = [r["path"] for r in FAKE.requests[n:]]
    assert paths.count("/v1/chats/mass-messages") == 1, paths
    assert calendar == SCHEDULES
    assert mass == {"list": [m for m in QUEUE["list"] if m.get("scheduledDate")], "partial": False}


def case_manager_notifications_open_walks_feed_and_counts_once():
    import relay_cache

    relay_cache.invalidate("notifications", A)
    relay_cache.invalidate("notifications_count", A)
    n = len(FAKE.requests)
    feed = _ok(_get("/api/of/v2/users/notifications", limit=20, type="tip", include_counts="true"))
    counts = feed.pop("counts", None)
    if counts is None:
        counts = _ok(_get("/api/of/v2/users/notifications/count"))
    paths = [r["path"] for r in FAKE.requests[n:]]
    assert paths.count("/v1/notifications") == 1, paths
    assert feed == {"list": [row for row in NOTES["list"] if row["type"] == "tip"], "hasMore": False}
    assert counts == COUNT


def case_inline_notification_counts_seeds_the_count_cache():
    import relay_cache

    relay_cache.invalidate("notifications", A)
    relay_cache.invalidate("notifications_count", A)
    n = len(FAKE.requests)
    feed = _ok(_get("/api/of/v2/users/notifications", limit=5, include_counts="true"))
    counts = _ok(_get("/api/of/v2/users/notifications/count"))
    paths = [r["path"] for r in FAKE.requests[n:]]
    assert paths.count("/v1/notifications") == 1, paths
    assert feed["counts"] == COUNT
    assert counts == COUNT


def case_manager_vault_open_uses_the_folder_and_media_indexes():
    n = len(FAKE.requests)
    folders = _ok(_get("/api/of/v2/vault/lists", view="names"))
    media = _ok(_get("/api/of/v2/vault/media"))
    paths = [r["path"] for r in FAKE.requests[n:]]
    assert paths == ["/v1/vault/folders", "/v1/media"], paths
    assert media == VAULT
    assert folders == {"list": [{k: row[k] for k in ("id", "name", "type")} for row in FOLDERS["list"]],
                       "hasMore": FOLDERS["hasMore"]}


_SMART = [("Subscribers", 2), ("Auto-renewing", 0), ("Non-renewing", 1), ("Followers", 0),
          ("Free trial subscribers", 0), ("Expired subscribers", 0), ("Spent more than $50", 0), ("Muted", 0),
          ("Creators", 0), ("Big spenders", 1)]


def case_lists_hold_custom_then_smart_then_dynamic_lists_with_counts():
    rows = LISTS["list"]
    assert [(r["type"], r["name"], r["usersCount"]) for r in rows] == [
        ("custom", "VIP whales", 2), ("custom", "Do not message", 1), *(("smart", n, c) for n, c in _SMART)], rows
    assert LISTS["hasMore"] is False, LISTS
    flags = ("canUpdate", "canDelete", "canAddUsers", "canManageUsers")
    assert all(r[f] is (r["type"] == "custom") for r in rows for f in flags), rows
    assert all(isinstance(r["id"], int) for r in rows) and len({r["id"] for r in rows}) == 12, rows
    assert "gaps" not in LISTS, LISTS
    assert fanvue_ids.to_uuid(A, "list", rows[-1]["id"]) == "dynamic/00000000-0000-4000-8000-000500000002", rows[-1]
    assert fanvue_ids.to_uuid(A, "list", rows[2]["id"]) == "subscribers", rows[2]
    assert fanvue_ids.to_uuid(A, "list", VIP["id"]) == "00000000-0000-4000-8000-000500000001", VIP
    edge = QUEUE["list"][1]
    assert str(VIP["id"]) in edge["userLists"] and edge["excludedLists"] == [str(rows[1]["id"])], (edge, rows)


def case_lists_page_by_offset_across_custom_and_smart():
    page = _ok(_get("/api/of/v2/lists", limit=1, offset=1))
    assert [r["name"] for r in page["list"]] == ["Do not message"] and page["hasMore"] is True, page
    page = _ok(_get("/api/of/v2/lists", limit=5, offset=10))
    assert [r["name"] for r in page["list"]] == ["Creators", "Big spenders"] and page["hasMore"] is False, page


def case_a_forbidden_dynamic_list_index_leaves_dynamic_rows_out_and_marks_the_gap():
    FAKE.fail(403, {"error": "FORBIDDEN", "requestId": "f0000000-0000-4000-8000-000000000011"},
              path="/v1/chats/lists/dynamic")
    page = _ok(_get("/api/of/v2/lists", limit=20))
    assert [r["name"] for r in page["list"]] == ["VIP whales", "Do not message", *(n for n, _ in _SMART[:-1])], page
    assert page["gaps"] == ["platform_lacks:dynamic_lists"] and page["hasMore"] is False, page
    assert set(page["gaps"]) <= fanvue_backend.FANVUE_FIELD_GAPS, page


def _dynamic_alias() -> int:
    alias = next(r["id"] for r in LISTS["list"] if r["name"] == "Big spenders")
    assert str(alias) in QUEUE["list"][1]["userLists"], (alias, QUEUE["list"][1])
    return alias


def case_one_list_by_alias_for_custom_smart_and_dynamic_lists():
    assert ONE_LIST == VIP, (ONE_LIST, VIP)
    subscribers = LISTS["list"][2]
    assert _ok(_get(f"/api/of/v2/lists/{subscribers['id']}")) == subscribers
    dynamic = _ok(_get(f"/api/of/v2/lists/{_dynamic_alias()}"))
    assert dynamic == {"id": _dynamic_alias(), "type": "smart", "name": "Big spenders", "usersCount": 1,
                       "canUpdate": False, "canDelete": False, "canAddUsers": False, "canManageUsers": False}, dynamic
    for other in (FAN, "fans", 123456789012345):
        r = _get(f"/api/of/v2/lists/{other}")
        assert r.status_code == 404, (other, r.status_code, r.text)


def case_list_members_are_fan_aliases_for_custom_smart_and_dynamic_lists():
    orchid = {"id": FAN, "name": "Orchid Wanderer", "username": "orchid_fan"}
    quartz = {"id": fanvue_ids.to_alias(A, "fan", _FANS["quartz_fan"]), "name": "Quartz Pilot",
              "username": "quartz_fan"}
    assert VIP_USERS == [orchid, quartz], VIP_USERS
    assert [fanvue_ids.to_uuid(A, "fan", u["id"]) for u in VIP_USERS] == [_FANS["orchid_fan"], _FANS["quartz_fan"]]
    smart = _ok(_get(f"/api/of/v2/lists/{LISTS['list'][4]['id']}/users"))
    assert smart == [quartz], smart
    n = len(FAKE.requests)
    dynamic = _ok(_get(f"/api/of/v2/lists/{_dynamic_alias()}/users"))
    assert dynamic == [orchid], dynamic
    assert [r["path"] for r in FAKE.requests[n:]] == [
        "/v1/chats/lists/dynamic/00000000-0000-4000-8000-000500000002/members"]
    assert _ok(_get(f"/api/of/v2/lists/{LISTS['list'][9]['id']}/users")) == []
    r = _get(f"/api/of/v2/lists/{VIP['id']}/users", query="orchid")
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:list_users_in"), r.text
    for other in (FAN, "fans"):
        r = _get(f"/api/of/v2/lists/{other}/users")
        assert r.status_code == 404, (other, r.status_code, r.text)


def case_a_forbidden_dynamic_list_answers_501_platform_lacks_dynamic_lists():
    dyn = "00000000-0000-4000-8000-000500000002"
    for route, path in ((f"/api/of/v2/lists/{_dynamic_alias()}/users", f"/v1/chats/lists/dynamic/{dyn}/members"),
                        (f"/api/of/v2/lists/{_dynamic_alias()}", f"/v1/chats/lists/dynamic/{dyn}")):
        FAKE.fail(403, {"error": "FORBIDDEN", "requestId": dyn}, path=path)
        r = _get(route)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:dynamic_lists"), (route, r.text)
    FAKE.creators[A].dynamic_lists[dyn]["unavailable"] = True
    try:
        r = _get(f"/api/of/v2/lists/{_dynamic_alias()}/users")
    finally:
        FAKE.creators[A].dynamic_lists[dyn]["unavailable"] = False
    assert (r.status_code, r.json()) == (503, {"detail": {"upstream_status": 200,
                                                          "upstream_body": "dynamic_list_unavailable",
                                                          "message": "Couldn't read the whole list on Fanvue. "
                                                                     "Try again."}}), r.text
    assert r.headers["Retry-After"] == "1", r.headers


def case_list_members_page_by_offset_across_fanvue_cursors():
    fans = [f"00000000-0000-4000-8000-000f{i + 0x100:08x}" for i in range(60)]
    for i, fan in enumerate(fans):
        FAKE.add_fan(B, fan, f"bulk_fan_{i}", f"Bulk Fan {i}")
    FAKE.add_custom_list(B, "00000000-0000-4000-8000-000500000100", "Bulk", _DAY, tuple(fans))
    rows = _ok(_get("/api/of/v2/lists", B, HTTP_B))["list"]
    bulk = next(r for r in rows if r["name"] == "Bulk")
    assert bulk["usersCount"] == 60, bulk
    n = len(FAKE.requests)
    page = _ok(_get(f"/api/of/v2/lists/{bulk['id']}/users", B, HTTP_B, limit=20, offset=50))
    assert [u["username"] for u in page] == [f"bulk_fan_{i}" for i in range(50, 60)], page
    walk = [r["query"].get("cursor") for r in FAKE.requests[n:] if r["path"].startswith("/v1/chats/lists/custom/")]
    assert walk == [None, "50"], walk


def case_vault_and_list_reads_wrote_nothing_upstream():
    assert [c for c in FAKE.calls if FAKE.effect(c) == "write"] == [], FAKE.calls
    assert FAKE.unmodelled == [], FAKE.unmodelled


_URL_FIELDS = {"url"}


def _scanned(node, out: list[str]) -> list[str]:
    if isinstance(node, dict):
        for k, v in node.items():
            out.append(k)
            if k not in _URL_FIELDS:
                _scanned(v, out)
    elif isinstance(node, list):
        for v in node:
            _scanned(v, out)
    elif isinstance(node, str):
        out.append(node)
    return out


def case_no_raw_uuid_but_the_creators_and_no_email_anywhere():
    foreign = set()
    for aid, body in BODIES:
        try:
            texts = _scanned(json.loads(body), [])
        except ValueError:
            texts = [body]
        foreign |= {u.lower() for t in texts for u in _UUID.findall(t)} - {aid}
    assert not foreign, foreign
    for c in FAKE.creators.values():
        assert not any(c.email in b for _, b in BODIES), c.email
        assert not any(c.email in line for line in LOGS.lines), c.email


def case_the_second_agency_gets_403_on_every_read():
    uncached = next(u for u in FAKE.cdn_files if u != IMG_URL)
    for path, params in (("/api/of/v2/users/me", {}), ("/api/of/v2/chats", {"limit": 10}),
                         (f"/api/of/v2/chats/{FAN}/messages", {"limit": 10}),
                         (f"/api/of/v2/chats/{FAN}/messages", {"limit": 10, "before_id": BACK["list"][0]["id"]}),
                         (f"/api/of/v2/chats/{FAN}/media", {"from_user": A}), ("/img", {"u": uncached}),
                         ("/api/of/v2/schedules", {}), ("/api/of/v2/schedules/later/post", {}),
                         ("/api/of/v2/messages/queue", {}), ("/api/of/v2/users/notifications", {}),
                         ("/api/of/v2/vault/media", {}), (f"/api/of/v2/vault/media/{VAULT_ITEM['id']}", {}),
                         ("/api/of/v2/vault/lists", {}), ("/api/of/v2/lists", {}), (f"/api/of/v2/lists/{VIP['id']}", {}),
                         (f"/api/of/v2/lists/{VIP['id']}/users", {}), ("/img", {"u": IMG_URL})):
        r = _get(path, A, HTTP_B, **params)
        assert r.status_code == 403, (path, params, r.status_code, r.text)
        assert r.content != FAKE.cdn_files.get(params.get("u")), path
    assert all(r["url"] != uncached for r in FAKE.cdn_requests), FAKE.cdn_requests


def case_the_img_cache_is_per_account_so_naming_your_own_account_never_hits_anothers_path():
    resigned = IMG_URL + "?Signature=not-theirs"
    mine = _get("/img", u=resigned)
    assert (mine.status_code, mine.headers.get("x-img-cache"), mine.content) == (200, "HIT", FAKE.cdn_files[IMG_URL])
    theirs = _get("/img", B, HTTP_B, u=resigned)
    assert theirs.headers.get("x-img-cache") != "HIT" and theirs.content != FAKE.cdn_files[IMG_URL], theirs.headers


def case_without_a_valid_session_naming_an_account_gets_401_and_never_its_image():
    import server
    for cookies in ({}, {server._AUTH_COOKIE_NAME: "forged"}, {server._CHATTER_COOKIE_NAME: "forged"}):
        http = _harness.make_client()
        for name, value in cookies.items():
            http.cookies.set(name, value)
        n = len(FAKE.cdn_requests)
        r = http.get("/img", headers={"X-Account-Id": A}, params={"u": IMG_URL + "?Signature=resigned"})
        assert r.status_code == 401 and "x-img-cache" not in r.headers, (cookies, r.status_code, r.headers)
        assert len(FAKE.cdn_requests) == n, (cookies, r.status_code)


def case_the_grant_on_disk_is_an_encrypted_envelope_at_0600():
    for c in (A, B):
        path = fanvue_backend.session_path(c)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, oct(path.stat().st_mode)
        raw = path.read_text()
        env = json.loads(raw)
        assert set(env) == {"v", "kid", "client_id", "grant_id", "generation", "revision", "kind", "dead_at", "nonce",
                            "ct"}, env
        assert env["kind"] == "creator" and env["generation"] == 1 and env["dead_at"] is None, env
        assert TOKENS[c]["access_token"] not in raw and TOKENS[c]["refresh_token"] not in raw, raw


def _free_after(read, prio: int) -> tuple[int, int]:
    CLOCK.skipped += fanvue_client.WINDOW_S
    n = len(FAKE.requests)
    read()
    calls = len(FAKE.requests) - n
    token = fanvue_backend.PRIORITY.set(prio)
    try:
        api, skipped = fanvue_backend.get_client(A).api, CLOCK.skipped
        for free in range(300):
            api.request("GET", "/v1/users/me")
            if CLOCK.skipped != skipped:
                return calls, free
    finally:
        fanvue_backend.PRIORITY.reset(token)
    raise AssertionError("the share never ran out")


def case_an_interactive_read_is_admitted_at_p0():
    calls, free = _free_after(lambda: _ok(HTTP_A.get("/api/of/v2/vault/media", headers={"X-Account-Id": A})),
                              fanvue_client.P1)
    assert calls > 0 and free == 130, (calls, free)


def case_a_background_read_is_admitted_at_p3():
    calls, free = _free_after(lambda: _ok(HTTP_A.get("/api/of/v2/vault/media",
                                                     headers={"X-Account-Id": A, "X-Priority": "background"})),
                              fanvue_client.P3)
    assert 0 < calls < 30 and free == 30 - calls, (calls, free)



def _upstream(path: str, headers: dict | None = None, **params) -> tuple[int, dict]:
    n = len(FAKE.requests)
    body = _ok(HTTP_A.get(path, headers={"X-Account-Id": A, **(headers or {})}, params=params))
    return len(FAKE.requests) - n, body


def case_refresh_fetches_once_per_floor_on_a_ttl_route_and_the_message_tail():
    tail = {"limit": 10, "before_id": min(m["id"] for m in HEAD["list"])}
    for path, params in (("/api/of/v2/chats", {"limit": 11}), ("/api/of/v2/users/notifications/count", {}),
                         ("/api/of/v2/vault/lists", {"limit": 9}), (f"/api/of/v2/chats/{FAN}/messages", tail)):
        CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
        first, body = _upstream(path, refresh="true", **params)
        held, again = _upstream(path, refresh="true", **params)
        CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S - 2
        still, _ = _upstream(path, refresh="1", **params)
        CLOCK.skipped += 2
        after, _ = _upstream(path, refresh="true", **params)
        assert first > 0 and (held, still) == (0, 0) and after > 0, (path, first, held, still, after)
        assert again == body, path


def case_the_floor_is_per_account_and_path():
    _ok(_get("/api/of/v2/chats/folders", B, HTTP_B, limit=49))
    _upstream("/api/of/v2/users/notifications", limit=19)
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    assert _upstream("/api/of/v2/chats/folders", refresh="true", limit=49)[0] > 0
    assert _upstream("/api/of/v2/users/notifications", refresh="true", limit=19)[0] > 0
    n = len(FAKE.requests)
    _ok(_get("/api/of/v2/chats/folders", B, HTTP_B, refresh="true", limit=49))
    assert len(FAKE.requests) > n, FAKE.requests[n:]


def case_the_message_head_fetches_on_every_refresh():
    for _ in range(3):
        calls, _ = _upstream(f"/api/of/v2/chats/{FAN}/messages", refresh="true", limit=10)
        assert calls > 0, calls


def _chats_refresh(headers: dict) -> None:
    _ok(HTTP_A.get("/api/of/v2/chats", headers={"X-Account-Id": A, **headers},
                   params={"limit": 12, "refresh": "true"}))


def case_a_refresh_without_x_priority_is_admitted_at_p3():
    calls, free = _free_after(lambda: _chats_refresh({}), fanvue_client.P3)
    assert 0 < calls < 30 and free == 30 - calls, (calls, free)


def case_a_refresh_with_x_priority_user_is_admitted_at_p0():
    calls, free = _free_after(lambda: _chats_refresh({"X-Priority": "user"}), fanvue_client.P1)
    assert calls > 0 and free == 130, (calls, free)


class _GatedFirst:
    def __init__(self, inner, suffix: str) -> None:
        self.inner, self.suffix, self.armed, self.held, self.gate = inner, suffix, True, threading.Event(), threading.Event()

    def request(self, method: str, url: str, **kw):
        if self.armed and method == "GET" and url.endswith(self.suffix):
            self.armed = False
            self.held.set()
            self.gate.wait(10)
        return self.inner.request(method, url, **kw)


def case_a_plain_read_never_waits_on_a_mount_revalidate_of_the_same_chat():
    path = f"/api/of/v2/chats/{FAN}/messages"
    client = fanvue_backend.get_client(A).api
    real = client.transport
    gated = client.transport = _GatedFirst(real, "/messages")
    got: list[int] = []
    reads = [_bg(path, [], refresh="true", limit=10)]
    try:
        assert gated.held.wait(5)
        reads.append(_bg(path, got, limit=10))
        reads[1].join(5)
        assert got == [200], f"a plain read joined the P3 revalidate's flight: {got}"
    finally:
        gated.gate.set()
        client.transport = real
        for t in reads:
            t.join(10)


def _bg(path: str, got: list, headers: dict | None = None, **params) -> threading.Thread:
    def read() -> None:
        got.append(HTTP_A.get(path, headers={"X-Account-Id": A, **(headers or {})}, params=params).status_code)
    t = threading.Thread(target=read, daemon=True)
    t.start()
    return t


class _StallP3:
    def __init__(self, match: str = "") -> None:
        self.match, self.gate, self.lock, self.waiting = match, threading.Event(), threading.Lock(), 0

    def __enter__(self):
        self.adm = adm = fanvue_backend.get_client(A).api.admission()
        real = adm.admit

        def admit(prio, plan, *a, **kw):
            if prio == fanvue_client.P3 and self.match in plan.path_template:
                with self.lock:
                    self.waiting += 1
                self.gate.wait(10)
            return real(prio, plan, *a, **kw)
        adm.admit = admit
        return self

    def __exit__(self, *exc) -> None:
        del self.adm.admit
        self.gate.set()

    def wait_for(self, n: int) -> bool:
        end = time.monotonic() + 5
        while self.waiting < n and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.3)
        return self.waiting >= n


def case_header_less_refreshes_waiting_for_p3_leave_a_click_its_lane():
    fan, other = [c["withUser"]["id"] for c in CHATS["list"]][:2]
    got: list[int] = []
    with _StallP3() as stall:
        threads = [_bg(f"/api/of/v2/chats/{fan}/messages", [], refresh="true", limit=n) for n in range(20, 25)]
        assert stall.wait_for(2), stall.waiting
        threads.append(_bg(f"/api/of/v2/chats/{other}/messages", got, limit=10))
        threads[-1].join(5)
        assert got == [200], got
    for t in threads:
        t.join(10)


def case_a_folder_detail_waiting_for_p3_never_holds_the_folder_lock():
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    got: list[int] = []
    with _StallP3("/v1/vault/folders/{") as stall:
        threads = [_bg("/api/of/v2/vault/lists", [], refresh="true", limit=4)]
        assert stall.wait_for(1), stall.waiting
        threads.append(_bg("/api/of/v2/vault/lists", got, limit=13))
        threads[-1].join(5)
        assert got == [200], got
    for t in threads:
        t.join(10)


def case_a_cold_refresh_storm_on_the_vault_lists_makes_one_upstream_listing():
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    client = fanvue_backend.get_client(A).api
    real = client.transport
    gated = client.transport = _GatedFirst(real, "/v1/vault/folders")
    n = len(FAKE.requests)
    got: list[int] = []
    threads = [_bg("/api/of/v2/vault/lists", [], refresh="true", limit=17)]
    try:
        assert gated.held.wait(5)
        threads += [_bg("/api/of/v2/vault/lists", got, refresh="true", limit=17) for _ in range(9)]
        time.sleep(1)
    finally:
        gated.gate.set()
        client.transport = real
        for t in threads:
            t.join(10)
    assert got == [200] * 9, got
    listings = [r for r in FAKE.requests[n:] if r["path"] == "/v1/vault/folders"]
    assert len(listings) == 1, len(listings)


def case_a_folder_membership_edit_shows_on_the_next_refresh_of_that_filtered_inbox():
    ref = "00000000-0000-4000-8000-000500000124"
    FAKE.add_custom_list(A, ref, "T24", _DAY, (fanvue_ids.to_uuid(A, "fan", FAN),))
    folder = fanvue_ids.to_alias(A, "list", ref)
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    before = _ok(_get("/api/of/v2/chats", limit=10, list_id=folder, refresh="true"))
    assert [c["withUser"]["id"] for c in before["list"]] == [FAN], before
    _ok(HTTP_A.delete(f"/api/of/v2/lists/{folder}/users/{FAN}", headers={"X-Account-Id": A}))
    after = _ok(HTTP_A.get("/api/of/v2/chats", headers={"X-Account-Id": A, "X-Priority": "user"},
                           params={"limit": 10, "list_id": folder, "refresh": "true"}))
    assert after["list"] == [], after


def case_a_failed_refresh_leaves_the_floor_open_for_an_immediate_retry():
    path = "/api/of/v2/users/notifications/count"
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    _, was = _upstream(path, refresh="true")
    FAKE.add_notification(A, "00000000-0000-4000-8000-000600000124", datetime(2031, 1, 1, tzinfo=timezone.utc), 10,
                          is_read=False)
    CLOCK.skipped += fanvue_backend.REFRESH_FLOOR_S
    FAKE.fail(500, {"message": "boom"}, path="/v1/notifications", times=4)
    failed = HTTP_A.get(path, headers={"X-Account-Id": A}, params={"refresh": "true"})
    FAKE._fails.clear()
    assert failed.status_code != 200, failed.text
    _, now = _upstream(path, refresh="true")
    assert now["all"] == was["all"] + 1, (was, now)


def case_inline_counts_cancelled_leader_and_joiner_do_not_bypass_count_fence():
    import relay_cache
    import relay_coalesce
    import server
    from starlette.requests import Request

    req = Request({"type": "http", "method": "GET", "path": "/api/of/v2/users/notifications",
                   "headers": [(b"x-account-id", A.encode())], "query_string": b""})
    client = fanvue_backend.get_client(A).api
    real = client.transport

    async def run_once(reseed: dict | None) -> None:
        gated = _GatedFirst(real, "/v1/notifications")
        relay_cache.invalidate("notifications", A)
        relay_cache.invalidate("notifications_count", A)
        token = server._request_ctx.set(req)
        client.transport = gated
        try:
            leader = asyncio.create_task(
                server._notifications_read(A, 5, 0, None, None, False, include_counts=True)
            )
            assert await asyncio.to_thread(gated.held.wait, 5)
            leader.cancel()
            try:
                await leader
            except asyncio.CancelledError:
                pass
            relay_cache.invalidate("notifications_count", A)
            if reseed is not None:
                relay_cache.put("notifications_count", A, (), reseed, ttl_seconds=30.0)
            hits_before = relay_coalesce.stats()["coalesced_hits"].get("notifications", 0)
            joiner = asyncio.create_task(
                server._notifications_read(A, 5, 0, None, None, False, include_counts=True)
            )
            deadline = time.monotonic() + 5
            while relay_coalesce.stats()["coalesced_hits"].get("notifications", 0) == hits_before:
                assert time.monotonic() < deadline, "joiner did not coalesce onto leader flight"
                await asyncio.sleep(0.005)
            gated.gate.set()
            await joiner
            assert relay_cache.peek_fresh("notifications_count", A, ()) == reseed, \
                relay_cache.peek_fresh("notifications_count", A, ())
        finally:
            gated.gate.set()
            client.transport = real
            server._request_ctx.reset(token)
            relay_cache.invalidate("notifications", A)
            relay_cache.invalidate("notifications_count", A)

    asyncio.run(run_once(None))
    asyncio.run(run_once({**COUNT, "all": COUNT["all"] + 99}))


if __name__ == "__main__":
    _harness.run()
