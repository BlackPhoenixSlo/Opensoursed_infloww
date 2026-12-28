from __future__ import annotations

import base64
import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
for _dir in ("loyalfans", "service", "fanvue"):
    if (_path := str(_ROOT / _dir)) not in sys.path:
        sys.path.append(_path)

from dataset import Dataset, asset, ts  # noqa: E402
from fixtures import Fixtures  # noqa: E402
from loyalfans_session import SCHEMA, LoyalFansSession  # noqa: E402
from loyalfans_shim import LoyalFansShimClient  # noqa: E402
from seed import write_chatter_grants  # noqa: E402

RAW = json.loads((_ROOT / "loyalfans/fixtures/me_synthetic.json").read_text())["response"]["user"]
ACCOUNT = RAW["uid"]
NAME, HANDLE = "Luna Vale", "lunavale"
AVATAR = asset("avatars/partner-05.jpg")
USER = {**RAW, "slug": HANDLE, "display_name": NAME, "profile_photo": {"images": {"medium": AVATAR}}}


def _part(claims: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()


def session(now: float) -> dict[str, Any]:
    token = ".".join([_part({"alg": "none"}), _part({"sub": ACCOUNT, "exp": int(now) + 30 * 86400}), "synthetic"])
    return {"schema": SCHEMA, "generation": 1, "token": token, "user_agent": "demo-shots", "uid": ACCOUNT,
            "slug": HANDLE, "captured_at": now, "refreshed_at": None}


def add(d: Dataset) -> None:
    d.creators.append({
        "id": ACCOUNT, "name": NAME, "username": HANDLE, "nickname": NAME, "color": "#e0447c", "avatar": AVATAR,
        "target_cents": 0, "sub_price_cents": 0, "fan_count": 0, "created_at": d.now - timedelta(days=30),
        "online": True, "posts": 0, "media": 0, "likes": 0, "platform": "loyalfans",
        "loyalfans_session": session(d.now.timestamp()),
    })


def seed_db(db: Path, d: Dataset, user_id: str, chatter_username: str) -> None:
    con = sqlite3.connect(db, timeout=30)
    with con:
        (chatter_id,) = con.execute("SELECT id FROM chatters WHERE username=?", (chatter_username,)).fetchone()
        write_chatter_grants(con, [(chatter_id, user_id, ACCOUNT, ts(d.now))])
    con.close()


class LoyalfansFixtures(Fixtures):
    def __init__(self, d: Dataset):
        super().__init__(d)
        shim = LoyalFansShimClient(LoyalFansSession(Path("unused")))
        shim._client.identity = lambda: USER
        self.me = shim.me()

    def creator_user(self, c: dict[str, Any]) -> dict[str, Any]:
        return self.me if c["id"] == ACCOUNT else super().creator_user(c)

    def answer(self, method: str, path: str, q: dict[str, list[str]], account: str | None) -> Any:
        if method == "GET" and account == ACCOUNT and path == "/api/of/v2/users/me":
            return self.me
        return super().answer(method, path, q, account)
