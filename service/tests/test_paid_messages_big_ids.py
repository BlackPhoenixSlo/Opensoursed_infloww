#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message, UserAccount  # noqa: E402

WINDOW = {"from": "2026-10-01", "to": "2026-10-31", "type": "all", "direction": "any", "status": "all"}

IDS = fx.seed_two_agencies()
OWNER = fx.login_owner("agency_a_owner")
OF, FANSLY = "7710001", "900539700124344320"
FANSLY_FAN = 900539700124344321
FANSLY_MSGS = (900539700124344401, 900539700124344402)


def _seed() -> None:
    for aid in (OF, FANSLY):
        account_registry.save_meta(aid, {"id": aid})
        (account_registry.ACCOUNTS_DIR / aid / platforms.SESSION_FILES[0]).write_text("{}")

    async def go():
        async with get_session() as s:
            for aid in (OF, FANSLY):
                s.add(Account(id=aid, nickname=f"n{aid}"))
        async with get_session() as s:
            for aid in (OF, FANSLY):
                s.add(UserAccount(user_id=IDS["agency_a_owner"], account_id=aid))
            s.add(Message(account_id=OF, fan_id=880001, message_id=9_100_000, direction="out", body="of",
                          created_at=datetime(2026, 10, 10, 12, 0), ingested_at=datetime(2026, 10, 10, 12, 0)))
            for i, mid in enumerate(FANSLY_MSGS):
                at = datetime(2026, 10, 10, 13, i)
                s.add(Message(account_id=FANSLY, fan_id=FANSLY_FAN, message_id=mid, direction="out", body="fansly",
                              created_at=at, ingested_at=at))
    asyncio.run(go())


_seed()


def case_fansly_ids_past_js_safe_range_come_back_as_exact_strings():
    r = OWNER.get("/admin/paid-messages", params=WINDOW)
    assert r.status_code == 200, r.text[:300]
    rows = r.json()["rows"]
    fansly = [m for m in rows if m["account_id"] == FANSLY]
    assert sorted(m["message_id"] for m in fansly) == [str(x) for x in FANSLY_MSGS], fansly
    assert {m["fan_id"] for m in fansly} == {str(FANSLY_FAN)}, fansly
    of = [m for m in rows if m["account_id"] == OF]
    assert [(m["fan_id"], m["message_id"]) for m in of] == [(880001, 9_100_000)], of


def case_a_full_page_cursor_on_a_fansly_row_is_an_exact_string():
    r = OWNER.get("/admin/paid-messages", params={**WINDOW, "limit": 1})
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["rows"][0]["message_id"] == str(FANSLY_MSGS[1]), body["rows"]
    assert body["next_before_id"] == str(FANSLY_MSGS[1]), body


_harness.run()
