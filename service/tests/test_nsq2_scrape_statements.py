#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import event as sa_event, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import automation_executor as ax  # noqa: E402
from automations import scrape_chats  # noqa: E402
from automations._common import MUTED_CREATOR_REASON  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chat, Fan, Message, ScrapeHistory, SkipList, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()
AID = IDS["creator_a"]
account_registry.upsert_account(AID, nickname=f"n{AID}")
OWN = 999
NOW = datetime.utcnow().replace(microsecond=0)

_sql: list[tuple[str, object]] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, params, *_a):
    _sql.append((statement, params))


def _msg(mid: int, sender: int, minutes: int, text: str = "hi", **kw) -> dict:
    return {"id": mid, "text": text, "fromUser": {"id": sender},
            "createdAt": (NOW - timedelta(minutes=minutes)).isoformat() + "Z", **kw}


class _Client:
    user_id = OWN

    def __init__(self, threads: dict[int, list[dict]], chats: dict[int, dict]) -> None:
        self.threads, self.chats, self.asked = threads, chats, []

    def list_chats(self, **_kw):
        return {"list": [{"withUser": {"id": f, "username": f"u{f}", **c.get("user", {})},
                          "isMutedNotifications": c.get("muted", False), "hasUnread": c.get("unread", False)}
                         for f, c in self.chats.items()], "hasMore": False}

    def get_messages(self, chat_id, **kw):
        self.asked.append((chat_id, kw.get("order")))
        rows = self.threads.get(chat_id, [])
        return {"list": rows, "hasMore": bool(self.chats[chat_id].get("more")) and kw.get("order") != "asc"}


async def _sweep(threads: dict[int, list[dict]], chats: dict[int, dict]) -> tuple[dict, list[str], _Client]:
    client = _Client(threads, chats)
    real = ax._make_client, scrape_chats._PAGE_SLEEP_S
    ax._make_client, scrape_chats._PAGE_SLEEP_S = lambda _aid: client, 0.0
    try:
        _sql.clear()
        out = await scrape_chats._automation_scrape_chats(AID, {}, run_id=0)
        return out, list(_sql), client
    finally:
        ax._make_client, scrape_chats._PAGE_SLEEP_S = real


async def _get(model, fan: int, *more):
    async with get_session() as s:
        return await s.get(model, (AID, fan, *more))


async def case_first_time_thread_scrape_takes_six_statements():
    fans = list(range(97001, 97011))
    threads = {f: [_msg(f * 10 + 2, f, 1, "yo"), _msg(f * 10 + 1, OWN, 2, "hey")] for f in fans}
    out, sql, _ = await _sweep(threads, {f: {} for f in fans})
    assert (out["chats_scanned"], out["messages_inserted"], out["messages_seen"]) == (10, 20, 20), out
    assert len(sql) <= 6 * len(fans) + 1, f"{len(sql)} statements for {len(fans)} fans"
    async with get_session() as s:
        for f in fans:
            rows = (await s.execute(select(Message.message_id, Message.direction, Message.body).where(
                Message.account_id == AID, Message.fan_id == f).order_by(Message.message_id))).all()
            assert [tuple(r) for r in rows] == [(f * 10 + 1, "out", "hey"), (f * 10 + 2, "in", "yo")], rows
    for f in fans:
        chat, hist, fan = await _get(Chat, f), await _get(ScrapeHistory, f), await _get(Fan, f)
        assert (chat.last_message_id, chat.last_message_preview) == (f * 10 + 2, "yo"), f
        assert (hist.last_message_id, hist.history_deferred_at) == (f * 10 + 2, None), f
        assert (fan.of_username, fan.is_muted) == (f"u{f}", False), f

    async with engine.connect() as conn:
        for q, params in {q: p for q, p in sql if q.lstrip().upper().startswith("SELECT")}.items():
            plan = [r[3] for r in (await conn.exec_driver_sql("EXPLAIN QUERY PLAN " + q, params)).all()]
            assert not any(p.startswith("SCAN") and "messages" in p or p.startswith(("SCAN chats", "SCAN fans",
                           "SCAN scrape_history", "SCAN transactions")) for p in plan), (q, plan)
            for p in plan:
                if "SEARCH messages" in p:
                    assert "account_id=? AND fan_id=?" in p, (q, plan)


async def case_rescrape_counts_only_new_rows_and_adopts_the_mass_stub():
    fan, stub = 97101, attribution.mass_placeholder_message_id(4242)
    async with get_session() as s:
        s.add(Fan(account_id=AID, fan_id=fan, source="fan"))
        s.add(Message(account_id=AID, fan_id=fan, message_id=971010, direction="in", body="old",
                      created_at=NOW - timedelta(hours=1)))
        s.add(Message(account_id=AID, fan_id=fan, message_id=stub, direction="out", body="mass caption",
                      created_at=NOW - timedelta(minutes=5), automation_kind="ppv_send", price_cents=900))
        s.add(Chat(account_id=AID, fan_id=fan, last_message_id=stub, last_message_at=NOW - timedelta(minutes=5)))
    out, _, _ = await _sweep({fan: [_msg(971011, OWN, 5, "mass caption"), _msg(971010, fan, 60, "old")]}, {fan: {}})
    assert (out["messages_inserted"], out["messages_seen"]) == (1, 2), out
    assert await _get(Message, fan, stub) is None
    real = await _get(Message, fan, 971011)
    assert (real.automation_kind, real.price_cents) == ("ppv_send", 900), real
    assert (await _get(Chat, fan)).last_message_id == 971011


async def case_mute_skip_follows_the_source_the_upsert_left():
    muted, unmuted, healed = 97201, 97202, 97203
    async with get_session() as s:
        for f, src in ((muted, "creator_we_follow"), (unmuted, "creator_we_follow"), (healed, "creator_we_follow")):
            s.add(Fan(account_id=AID, fan_id=f, source=src))
        s.add(SkipList(account_id=AID, fan_id=unmuted, reason=MUTED_CREATOR_REASON, added_at=NOW))
    chats = {muted: {"muted": True}, unmuted: {}, healed: {"muted": True, "user": {"subscribedOn": True}}}
    await _sweep({f: [_msg(f * 10, f, 1)] for f in chats}, chats)
    assert (await _get(SkipList, muted)).reason == MUTED_CREATOR_REASON
    assert await _get(SkipList, unmuted) is None
    assert (await _get(Fan, healed)).source == "fan" and await _get(SkipList, healed) is None
    assert (await _get(Fan, muted)).is_muted is True


async def case_silent_mass_thread_defers_unless_the_fan_wrote_or_paid():
    silent, wrote, paid = 97301, 97302, 97303
    async with get_session() as s:
        for f in (silent, wrote, paid):
            s.add(Fan(account_id=AID, fan_id=f, source="fan"))
            s.add(Chat(account_id=AID, fan_id=f, unread_count=0))
        s.add(Message(account_id=AID, fan_id=wrote, message_id=5, direction="in", body="hi", created_at=NOW))
        s.add(Transaction(account_id=AID, fan_id=paid, kind="tip", amount_cents=500, occurred_at=NOW))
    threads = {f: [_msg(f * 10, OWN, 1, "blast", isFromQueue=True)] for f in (silent, wrote, paid)}
    _, _, client = await _sweep(threads, {f: {"more": True} for f in threads})
    assert (await _get(ScrapeHistory, silent)).history_deferred_at is not None
    assert (silent, "asc") not in client.asked
    for f in (wrote, paid):
        assert (await _get(ScrapeHistory, f)).history_deferred_at is None, f
        assert (f, "asc") in client.asked, f


if __name__ == "__main__":
    _harness.run()
