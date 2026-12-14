from __future__ import annotations

import base64
import copy
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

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

    def request(self, method: str, url: str, **_: Any) -> _Resp:
        key = f"{method} {url[len(API_BASE):]}" if url.startswith(API_BASE + "/") else f"{method} {url}"
        if method == "GET" and RESPONSES.get(key):
            return _Resp(200, copy.deepcopy(RESPONSES[key][0]))
        with open(Path(os.environ["DEMO_SHOTS_TMP"]) / "server-offhost.jsonl", "a") as f:
            f.write(json.dumps({"process": self.process, "via": "privacy_stub", "target": key, "refused": True}) + "\n")
        return _Resp(404, {"detail": "demo-shots: privacy.com.br stub refused"})


def shim(process: str) -> PrivacyShimClient:
    def refuse_send() -> None:
        raise PrivacyAPIError("demo-shots: privacy.com.br stub refused", status_code=503)

    return PrivacyShimClient(PrivacySession(dict(SESSION)), http=ReplayHttp(process), check_send_route=refuse_send)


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

    client = shim("relay")
    real = privacy_backend.get_client
    privacy_backend.get_client = lambda aid: client if aid == ACCOUNT else real(aid)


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
