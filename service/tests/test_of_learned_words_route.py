#!/usr/bin/env python3
import sqlite3

import _harness

with sqlite3.connect(_harness.DB_PATH) as conn:
    conn.executescript("""
        CREATE TABLE of_learned_words (
            word VARCHAR(32) PRIMARY KEY,
            account_id VARCHAR NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO of_learned_words(word, account_id) VALUES ('legacy', '1000001');
        CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);
        INSERT INTO alembic_version VALUES ('0154_of_learned_words');
    """)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from sqlalchemy import select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts  # noqa: E402
import of_client  # noqa: E402
import of_learned_words  # noqa: E402
import server  # noqa: E402
from automations._outbound_guard import apply_word_restriction  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import OFLearnedWordAgency  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
accounts.upsert_account(A, nickname=f"creator {A}")
OWNER_A = fx.login_owner("agency_a_owner")
B = IDS["creator_b"]
accounts.upsert_account(B, nickname=f"creator {B}")
OWNER_B = fx.login_owner("agency_b_owner")
TEXT = "Komm, Baby, ich zeige dir mein Geheimnis"


class _Resp:
    def __init__(self, url: str, status: int, body) -> None:
        self.url, self.status_code = url, status
        self.ok = 200 <= status < 300
        self.text = json.dumps(body)
        self.headers: dict = {}

    def json(self):
        return json.loads(self.text)


class _RefusingOF:

    def __init__(self) -> None:
        self.client = of_client.OFClient.__new__(of_client.OFClient)
        self.client.account_id = A
        self.client._signed_slots = of_client._SignedSlotPool(8, 0)
        self.client._http_call = self._http_call
        self.posted: list[dict] = []

    def _http_call(self, method: str, url: str, *, json_body=None):
        if method == "POST" and of_client._short_path(url).endswith("/messages"):
            self.posted.append(json_body)
            hl = json_body["text"].replace("Geheimnis", '<span class="m-restricted-word">Geheimnis</span>')
            return _Resp(url, 400, {"error": {"code": 0, "message": "Input contains restricted words"},
                                    "errors": {"text": ["Input contains restricted words"], "textHighLight": [hl]}})
        return _Resp(url, 200, {})


FAKE = _RefusingOF()
server._get_client = lambda *_a, **_k: FAKE.client


async def _rows() -> list[tuple]:
    async with get_session() as s:
        return [tuple(r) for r in (await s.execute(
            select(OFLearnedWordAgency.word, OFLearnedWordAgency.agency_user_id)
        )).all()]


def case_a_refused_chatter_send_teaches_the_word_to_its_agency():
    asyncio.run(of_learned_words.load())
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    of_learned_words._loop = loop

    r = OWNER_A.post("/api/of/v2/chats/77/messages", json={"text": TEXT}, headers={"X-Account-Id": A})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["message"] == "OF blocked a word: geheimnis" and detail["of_blocked_words"] == ["geheimnis"], detail
    assert len(FAKE.posted) == 1, "a refusal is not retried"

    for _ in range(100):
        if rows := asyncio.run_coroutine_threadsafe(_rows(), loop).result():
            break
        time.sleep(0.02)
    assert rows == [("geheimnis", IDS["agency_a_owner"])], rows

    words = OWNER_A.get("/admin/sensitive-words", params={"account_id": A}).json()["words"]
    assert "geheimnis" in words and "legacy" not in words, words
    other = OWNER_B.get("/admin/sensitive-words", params={"account_id": B})
    assert other.status_code == 200, other.text
    assert "geheimnis" not in other.json()["words"]
    FAKE.client.account_id = B
    r = OWNER_B.post("/api/of/v2/chats/77/messages", json={"text": TEXT}, headers={"X-Account-Id": B})
    assert r.status_code == 422, r.text
    for _ in range(100):
        rows = asyncio.run_coroutine_threadsafe(_rows(), loop).result()
        if ("geheimnis", IDS["agency_b_owner"]) in rows:
            break
        time.sleep(0.02)

    other = OWNER_B.get("/admin/sensitive-words", params={"account_id": B})
    assert other.status_code == 200 and "geheimnis" in other.json()["words"], (other.text, rows)
    assert "geheimnis" in OWNER_A.get("/admin/sensitive-words", params={"account_id": A}).json()["words"]
    with sqlite3.connect(_harness.DB_PATH) as conn:
        assert conn.execute("SELECT * FROM alembic_version").fetchall() == [("0154_of_learned_words",)]
        assert conn.execute(
            "SELECT account_id FROM of_learned_words WHERE word = 'geheimnis'"
        ).fetchall() == [(A,)]
    loop.call_soon_threadsafe(loop.stop)
    assert len(FAKE.posted) == 2

    assert apply_word_restriction(TEXT) == "Komm, Baby, ich zeige dir mein Geeheimnis"


if __name__ == "__main__":
    _harness.run()
