#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fansly"))

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import event_transcoder as et  # noqa: E402
import messages  # noqa: E402
import relay_cache  # noqa: E402
from attribution import mass_placeholder_message_id, write_mass_optimistic_rows  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Chat, Employee, MassRun, Message, Transaction  # noqa: E402
from fansly_ws import FanslyWebSocket  # noqa: E402
from stateful_fake import StatefulFansly  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fansly_mass_adopt_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

RUN, EMP = 7101, 71
CAPTION = "new set just for u"
_WINDOW = (10, 0, "recent", None, None, None)


async def _seed(aid: str) -> None:
    account_registry.save_meta(aid, {"id": aid, "nickname": aid, "platform": "fansly"})
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        if await s.get(Employee, EMP) is None:
            s.add(Employee(id=EMP, display_name="Mass Sender"))
        if await s.get(MassRun, RUN) is None:
            s.add(MassRun(id=RUN, account_id=aid, recipient_count=1))


async def _drain_tasks() -> None:
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def case_fansly_mass_placeholder_adopted_by_snowflake_copy():
    fake = StatefulFansly()
    client = fake.client()
    aid = fake.account_id
    await _seed(aid)
    fan = client.list_chats(limit=10)["list"][0]["withUser"]["id"]
    placeholder = mass_placeholder_message_id(RUN)

    await write_mass_optimistic_rows(
        account_id=aid, fan_ids=[int(fan)], mass_run_id=RUN, sent_by_employee_id=EMP,
        body=CAPTION, price_cents=1499, created_at=datetime.utcnow(), automation_kind="ppv_send")
    async with get_session() as s:
        tx = Transaction(account_id=aid, fan_id=int(fan), kind="ppv_message", message_id=placeholder,
                         amount_cents=1499, currency="USD", occurred_at=datetime.utcnow())
        s.add(tx)
        (await s.get(Message, (aid, int(fan), placeholder))).is_paid = True
        await s.flush()
        tx_id = int(tx.id)

    real_id = int(client.send_message(fan, CAPTION)["id"])
    assert real_id > 9 * 10**17, ("the fake mints Fansly snowflakes", real_id)
    await messages.reconcile_chats_from_of(aid, client.list_chats(limit=10)["list"], None)

    async with get_session() as s:
        outs = (await s.execute(select(Message).where(
            Message.account_id == aid, Message.fan_id == int(fan), Message.direction == "out",
        ))).scalars().all()
        moved = await s.get(Transaction, tx_id)
        chat = await s.get(Chat, (aid, int(fan)))
    assert [m.message_id for m in outs] == [real_id], ("one bubble, the real one", [m.message_id for m in outs])
    real = outs[0]
    assert (real.mass_run_id, real.automation_kind, real.sent_by_employee_id) == (RUN, "ppv_send", EMP), (
        real.mass_run_id, real.automation_kind, real.sent_by_employee_id)
    assert (real.price_cents, real.is_paid) == (1499, True), (real.price_cents, real.is_paid)
    assert moved.message_id == real_id, ("the ledger follows the real message", moved.message_id)
    assert chat.last_message_id == real_id, chat.last_message_id


async def case_fansly_ws_replay_of_the_inbox_last_message_is_not_counted_twice():
    fake = StatefulFansly()
    client = fake.client()
    aid = fake.account_id
    await _seed(aid)
    relay_cache.invalidate("list_chats", aid)

    async def _fetch():
        return client.list_chats(limit=10)
    page = await relay_cache.get_or_fetch("list_chats", aid, _WINDOW, ttl_seconds=600.0, fetcher=_fetch)
    row = next(r for r in page["list"] if r["lastMessage"]["fromUser"]["id"] == r["withUser"]["id"])
    fan, last, unread = row["withUser"]["id"], row["lastMessage"]["id"], row["unreadMessagesCount"]

    frame = {"t": 10000, "d": json.dumps({"serviceId": 5, "event": json.dumps(
        {"type": 1, "message": fake.messages[last]})})}
    event = FanslyWebSocket(client)._translate(frame)
    assert event is not None, "a fresh socket after a reconnect has no dedupe memory"
    await et.transcode({"__account_id": aid, **event})
    await _drain_tasks()

    after = relay_cache.peek("list_chats", aid, _WINDOW)
    got = next(r for r in after["list"] if r["withUser"]["id"] == fan)
    assert got["unreadMessagesCount"] == unread, ("a replayed frame bumped unread", unread, got["unreadMessagesCount"])
    relay_cache.invalidate("list_chats", aid)


async def case_fansly_ws_frame_with_a_lower_snowflake_at_the_same_time_keeps_the_preview():
    fake = StatefulFansly()
    client = fake.client()
    aid = fake.account_id
    await _seed(aid)
    group = next(g for g in fake.groups.values() if g["lastMessageId"])
    fan = int(group["partnerAccountId"])
    lo, hi = fake.mint(), fake.mint()
    ws = FanslyWebSocket(client)

    async def _deliver(mid: str, text: str) -> None:
        msg = {"type": 1, "id": mid, "groupId": group["groupId"], "senderId": str(fan), "content": text,
               "attachments": [], "embeds": [], "interactions": [], "createdAt": 1788288661.818}
        event = ws._translate({"t": 10000, "d": json.dumps({"serviceId": 5, "event": json.dumps(
            {"type": 1, "message": msg})})})
        assert event is not None, mid
        await et.transcode({"__account_id": aid, **event})
        await _drain_tasks()

    await _deliver(hi, "the newer one")
    await _deliver(lo, "the older one")

    async with get_session() as s:
        chat = await s.get(Chat, (aid, fan))
    assert (chat.last_message_id, chat.last_message_preview) == (int(hi), "the newer one"), (
        "a lower snowflake at the same time took the preview", chat.last_message_id, chat.last_message_preview)
    relay_cache.invalidate("list_chats", aid)

if __name__ == "__main__":
    _harness.run()
