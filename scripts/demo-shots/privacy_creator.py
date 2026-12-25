from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from websockets.protocol import State

_PRIVACY = Path(__file__).resolve().parents[2] / "privacy"
if str(_PRIVACY) not in sys.path:
    sys.path.append(str(_PRIVACY))

from dataset import Dataset, asset, ts  # noqa: E402
from fixtures import Fixtures  # noqa: E402
from privacy_client import API_BASE, PrivacyAPIError, PrivacySession  # noqa: E402
from privacy_shim import PrivacyShimClient  # noqa: E402
from seed import write_chats, write_chatter_grants, write_fans, write_messages  # noqa: E402

RESPONSES = json.loads((_PRIVACY / "fixtures/creator_chats.json").read_text())["responses"]
ACCOUNT = "10000001"
FAN = "10000002"
NAME = RESPONSES["GET /profile/Users"][0]["name"]
THREAD = {"route": f"/messages-pro/{ACCOUNT}/{FAN}", "creator": NAME}
ROOMS_READ = "GET /chat/rooms?page=1&filter=all&sort=newest&online=false"
THREAD_READ = next(k for k in RESPONSES if k.startswith("GET /chat/messages?") and "&minorSentAt=" not in k)
CURRENCY = RESPONSES["GET /profile/users/me/context"][0]["currencyCode"]
LLM_KEY_PROVIDERS = ("deepseek", "nanogpt", "openrouter", "typesafe", "deepinfra")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _token_without_iat_exp_so_never_refreshed(uid: str) -> str:
    return ".".join([_b64(b'{"alg":"none"}'), _b64(json.dumps({"uid": int(uid)}).encode()), _b64(b"demo-shots-throwaway")])


SESSION = {"token": _token_without_iat_exp_so_never_refreshed(ACCOUNT)}


class _Resp:
    def __init__(self, status: int, body: Any):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self) -> Any:
        return self._body


class ReplayHttp:
    def __init__(self, process: str):
        self.process = process
        self.replies = {k: copy.deepcopy(v[0]) for k, v in RESPONSES.items()}

    def deliver(self, body: dict[str, Any]) -> dict[str, Any]:
        message = body["message"]
        sent = {"saved": True, "type": "default", "_id": message["_id"], "content": message["content"],
                "roomId": body["roomId"], "senderId": message["senderId"],
                "sentAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "price": None, "currencyCode": None, "isLocked": False, "files": [], "sellerBaseAmount": None, "seen": False}
        self.replies[THREAD_READ].append(sent)
        self.replies[ROOMS_READ]["rooms"][0]["lastMessage"] = sent
        return {"usersId": body["usersId"], "roomId": body["roomId"], "unread": False, "message": sent}

    def request(self, method: str, url: str, **_: Any) -> _Resp:
        key = f"{method} {url[len(API_BASE):]}" if url.startswith(API_BASE + "/") else f"{method} {url}"
        read, _, before = key.partition("&minorSentAt=")
        if read == THREAD_READ:
            rows = [m for m in self.replies[read] if not before or m["sentAt"] < unquote(before)]
            return _Resp(200, copy.deepcopy(rows[-PrivacyShimClient.MESSAGE_PAGE:]))
        if key in self.replies:
            return _Resp(200, copy.deepcopy(self.replies[key]))
        with open(Path(os.environ["DEMO_SHOTS_TMP"]) / "server-offhost.jsonl", "a") as f:
            f.write(json.dumps({"process": self.process, "via": "privacy_stub", "target": key, "refused": True}) + "\n")
        return _Resp(404, {"detail": "demo-shots: privacy.com.br stub refused"})


class _Socket:
    state = State.OPEN

    def __init__(self, http: ReplayHttp):
        self.http, self.frames = http, asyncio.Queue()

    async def __aenter__(self) -> _Socket:
        self.frames.put_nowait('0{"sid":"demo-shots"}')
        return self

    async def __aexit__(self, *_: Any) -> None:
        pass

    async def recv(self) -> str:
        return await self.frames.get()

    def _event(self, name: str, data: dict[str, Any]) -> None:
        self.frames.put_nowait("42" + json.dumps([name, data]))

    async def send(self, raw: str) -> None:
        if raw.startswith("40"):
            self.frames.put_nowait('40{"sid":"demo-shots"}')
        elif raw == '42["join"]':
            self._event("joined", {"userId": int(ACCOUNT), "name": NAME, "currencyCode": CURRENCY})
        elif raw.startswith('42["message",'):
            self._event("message", self.http.deliver(json.loads(raw[2:])[1]))


def _refuse_send() -> None:
    raise PrivacyAPIError("demo-shots: privacy.com.br stub refused", status_code=503)


class _RelayShim(PrivacyShimClient):
    def send_mass_message(self, **_: Any) -> dict:
        return _refuse_send()


def shim(process: str) -> PrivacyShimClient:
    return PrivacyShimClient(PrivacySession(dict(SESSION)), http=ReplayHttp(process), check_send_route=_refuse_send)


def add(d: Dataset) -> None:
    d.creators.append({
        "id": ACCOUNT, "name": NAME, "username": RESPONSES["GET /profile/Users"][0]["profileName"], "nickname": NAME,
        "color": "#f2683c", "avatar": asset("avatars/partner-05.jpg"), "target_cents": 0, "sub_price_cents": 0,
        "fan_count": 1, "created_at": d.now - timedelta(days=30), "online": True, "posts": 0, "media": 0, "likes": 0,
        "platform": "privacy", "privacy_session": SESSION,
    })


def seed_db(db: Path, d: Dataset, user_id: str, chatter_username: str) -> None:
    client = shim("seed")
    room = client.list_chats(limit=10)["list"][0]
    msgs = client.get_messages(FAN, limit=25)["list"]
    at = lambda m: datetime.fromisoformat(m["createdAt"])  # noqa: E731
    rows = [(int(m["id"]), "in" if m["fromUser"]["id"] == FAN else "out", room["withUser"]["name"] if m["fromUser"]["id"] == FAN
             else NAME, m["text"], at(m)) for m in sorted(msgs, key=at)]
    last = rows[-1]
    inbound = [r[4] for r in rows if r[1] == "in"] or [last[4]]
    outbound = [r[4] for r in rows if r[1] == "out"] or [last[4]]
    fan = int(FAN)
    con = sqlite3.connect(db, timeout=30)
    con.execute("PRAGMA foreign_keys=ON")
    with con:
        write_fans(con, [(ACCOUNT, fan, room["withUser"]["username"], room["withUser"]["name"], None, 0, "[]", 0, 0,
                          "[]", "[]", "[]", "{}", 0, 0, 0, ts(max(inbound)), ts(max(outbound)), ts(d.now),
                          ts(d.now - timedelta(days=3)), None, "active", 0, "idle", 0, 0, "demo-shots",
                          ts(d.now - timedelta(days=3)), ts(d.now))])
        write_messages(con, [(ACCOUNT, fan, mid, direction, sender, body, "[]", 0, 0, 0, None, None, ts(when), ts(when))
                             for mid, direction, sender, body, when in rows])
        write_chats(con, [(ACCOUNT, fan, last[0], ts(last[4]), last[3][:120], room["unreadMessagesCount"])])
        sold = d.now - timedelta(hours=2)
        con.execute(
            "INSERT INTO transactions(account_id, fan_id, kind, message_id, amount_cents, currency, occurred_at, "
            "provider_transaction_id, status, cleared_at, payout_pending_days, net_cents, fee_cents, vat_cents, "
            "description, source, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ACCOUNT, fan, "ppv_message", None, 2400, "EUR", ts(sold), "pv:demo-shots-privacy-sale", "pending", None,
             14, 1920, 480, 0, "privacy.com.br ppv_message", "ledger", ts(sold)))
        con.executemany(
            "INSERT INTO user_llm_keys(user_id, provider, api_key, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(user_id, provider) DO UPDATE SET api_key=excluded.api_key, updated_at=excluded.updated_at",
            [(user_id, prov, f"sk-demo-shots-{prov}-0000", ts(d.now)) for prov in LLM_KEY_PROVIDERS])
        (chatter_id,) = con.execute("SELECT id FROM chatters WHERE username=?", (chatter_username,)).fetchone()
        write_chatter_grants(con, [(chatter_id, user_id, ACCOUNT, ts(d.now))])
    con.close()


def install_relay() -> None:
    import privacy_backend
    from privacy_ws import PrivacyWebSocket

    client = _RelayShim(PrivacySession(dict(SESSION)), http=ReplayHttp("relay"), check_send_route=lambda: None)
    real, real_open = privacy_backend.get_client, PrivacyWebSocket._open
    privacy_backend._loaded_at[client] = (ACCOUNT, 0)

    def get_client(aid: str) -> PrivacyShimClient:
        return privacy_backend._pool.setdefault(ACCOUNT, client) if aid == ACCOUNT else real(aid)

    privacy_backend.get_client = get_client
    PrivacyWebSocket._open = lambda self, proxy_url: (
        _Socket(client.http) if self.client is client else real_open(self, proxy_url))


class PrivacyFixtures(Fixtures):
    def __init__(self, d: Dataset):
        super().__init__(d)
        self.shim = shim("fixtures")
        self._chats[ACCOUNT] = self.shim.list_chats(limit=60)["list"]
        self.me = self.shim.me()

    def creator_user(self, c: dict[str, Any]) -> dict[str, Any]:
        return self.me if c["id"] == ACCOUNT else super().creator_user(c)

    def answer(self, method: str, path: str, q: dict[str, list[str]], account: str | None) -> Any:
        try:
            body = self._privacy(path, q) if account == ACCOUNT and method == "GET" else None
        except PrivacyAPIError:
            body = None
        return super().answer(method, path, q, account) if body is None else body

    def _privacy(self, path: str, q: dict[str, list[str]]) -> Any:
        one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
        if path == "/api/of/v2/users/me":
            return self.me
        if path == f"/api/of/v2/chats/{FAN}/messages":
            return self.shim.get_messages(FAN, limit=int(one("limit") or 25), before_id=one("before_id"))
        return None
