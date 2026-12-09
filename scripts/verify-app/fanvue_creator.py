from __future__ import annotations

import copy
import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from dataset import Dataset
from fixtures import Fixtures, scoped_account

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DIR = ROOT / "app/lib/fanvue/fixtures"
V2 = "/api/of/v2"
SEG = r"[^/]+"


def load_samples(folder: Path = SAMPLE_DIR) -> dict[str, Any]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))}


SAMPLES = load_samples()
ME = SAMPLES["me"]
ACCOUNT: str = ME["id"]
NAME: str = ME["name"]
USERNAME: str = ME["username"]
FANS: list[dict[str, Any]] = [row["withUser"] for row in SAMPLES["chats"]["list"]]
SALES: list[tuple[str, int, int]] = [(k["kind"], k["total_cents"], k["count"])
                                     for r in SAMPLES["revenue"]["rows"] for k in r["by_kind"]]
SALES_TOTAL_CENTS = sum(total for _, total, _ in SALES)
LIST_IDS = "|".join(re.escape(str(r["id"])) for r in SAMPLES["lists"]["list"])

ROUTES: tuple[tuple[str, str], ...] = (
    (f"{V2}/users/me", "me"),
    (f"{V2}/chats", "chats"),
    (f"{V2}/chats/folders", "folders"),
    (f"{V2}/chats/{SEG}/messages", "messages"),
    (f"{V2}/chats/{SEG}/media", "chatMedia"),
    (f"{V2}/chats/{SEG}", "chat"),
    (f"{V2}/vault/lists", "vaultLists"),
    (f"{V2}/vault/media", "vaultMedia"),
    (f"{V2}/lists", "lists"),
    (f"{V2}/lists/({LIST_IDS})/users", "listUsers"),
    (f"{V2}/schedules", "schedules"),
    (f"{V2}/messages/queue", "massMessages"),
    (f"{V2}/users/notifications", "notifications"),
    (f"{V2}/users/notifications/count", "notificationCount"),
    (f"{V2}/payouts/stats", "payoutStats"),
    (f"{V2}/earnings/chart", "earningsChart"),
    (f"{V2}/subscriptions/subscribers/top", "topSpenders"),
    (f"{V2}/subscriptions/subscribers/chart", "subscribersChart"),
    (f"{V2}/insights/fan-retention", "fanRetention"),
    (f"{V2}/insights/spending", "spending"),
    ("/admin/of-tracking-links", "trackingLinks"),
    ("/admin/ingest/transactions/health", "ingestHealth"),
)
RELAY_ANSWERED = {"/admin/stats/revenue": "revenue"}


def _view(section: str, **q: Any) -> str:
    return f"/fanvue-manager/{section}?{urlencode({**q, 'creator': ACCOUNT})}"


VIEWS = {
    "home": {"route": _view("home"), "wait": NAME},
    "messages": {"route": _view("messages"), "wait": FANS[0]["name"]},
    "chat": {"route": _view("messages", chat=FANS[0]["id"]), "wait": SAMPLES["messages"]["list"][0]["text"]},
    "insights": {"route": _view("insights"), "wait": f"${SALES_TOTAL_CENTS / 100:,.2f}".removesuffix(".00")},
    "vault": {"route": _view("vault"), "wait": SAMPLES["vaultLists"]["list"][0]["name"]},
    "settings-account": {"route": _view("settings/account"), "wait": f"@{USERNAME}"},
}


def add(d: Dataset) -> None:
    now = d.now
    d.creators.append({
        "id": ACCOUNT, "name": NAME, "username": USERNAME, "nickname": NAME, "color": "#14b8a6",
        "avatar": ME.get("avatar"), "target_cents": 0, "sub_price_cents": round(ME.get("subscribePrice", 0) * 100),
        "fan_count": len(FANS), "created_at": now - timedelta(days=90), "online": True, "posts": 0,
        "media": len(SAMPLES["vaultMedia"]["list"]), "likes": 0, "platform": "fanvue",
    })
    d.creator_fans[ACCOUNT] = [f["id"] for f in FANS]
    for k, f in enumerate(FANS):
        d.fans[f["id"]] = {"id": f["id"], "name": f["name"], "username": f["username"], "avatar": f.get("avatar"),
                           "country": "US"}
        d.subs.append({"account_id": ACCOUNT, "fan_id": f["id"], "subscribed_at": now - timedelta(days=30 + k),
                       "expires_at": now + timedelta(days=10 + k), "status": "active"})
    first = max((t["id"] for t in d.transactions), default=0)
    n = 0
    for kind, total, count in SALES:
        for j in range(count):
            n += 1
            d.transactions.append({
                "id": first + n, "account_id": ACCOUNT, "fan_id": FANS[n % len(FANS)]["id"], "kind": kind,
                "amount_cents": total // count + (total % count if j == 0 else 0),
                "occurred_at": now - timedelta(hours=4 * n), "message_id": None, "employee": 0,
            })


def fanvue_answer(path: str, chats: list[dict[str, Any]]) -> Any:
    for pattern, name in ROUTES:
        if re.fullmatch(pattern, path):
            if name == "chats":
                return {**SAMPLES["chats"], "list": copy.deepcopy(chats)}
            return copy.deepcopy(SAMPLES[name])
    return None


class FanvueFixtures(Fixtures):
    def __init__(self, d: Dataset):
        super().__init__(d)
        self._chats[ACCOUNT] = copy.deepcopy(SAMPLES["chats"]["list"])

    def creator_user(self, c: dict[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(ME) if c["id"] == ACCOUNT else super().creator_user(c)

    def answer(self, method: str, path: str, q: dict[str, list[str]], account: str | None) -> Any:
        if scoped_account(path, q, account) != ACCOUNT:
            return super().answer(method, path, q, account)
        if method != "GET" or path in RELAY_ANSWERED:
            return None
        body = fanvue_answer(path, self._chats[ACCOUNT])
        if body is None and path.startswith("/admin/"):
            return super().answer(method, path, q, account)
        return body
