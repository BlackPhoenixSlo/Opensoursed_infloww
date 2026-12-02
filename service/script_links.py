from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import and_, delete, func, select, update

import platforms
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from db.models import Message, SavedReply, Transaction as T

IN_CHUNK = 500
MATCH_WINDOW_S = 300


def positive_reply_id(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


async def linkable_reply_id(conn: Any, account_id: str, reply_id: int | None) -> int | None:
    if positive_reply_id(reply_id) is None:
        return None
    from automations._reserved_scripts import is_reserved_name
    row = (await conn.execute(select(SavedReply.account_id, SavedReply.script_id)
                              .where(SavedReply.id == reply_id))).first()
    if row is None or row.account_id != account_id:
        return None
    if row.script_id is not None and is_reserved_name(row.script_id):
        return None
    return reply_id


async def unlink_script_links(s: Any, account_id: str, ids: Iterable[int]) -> None:
    ids = sorted(set(ids))
    for at in range(0, len(ids), IN_CHUNK):
        await s.execute(update(Message).where(Message.account_id == account_id,
                                              Message.saved_reply_id.in_(ids[at:at + IN_CHUNK]))
                        .values(saved_reply_id=None))


async def delete_replies(s: Any, account_id: str, *where, ids: list[int] | None = None) -> int:
    scope = (SavedReply.account_id == account_id, *where)
    if ids is None:
        ids = list((await s.execute(select(SavedReply.id).where(*scope))).scalars())
    await unlink_script_links(s, account_id, ids)
    deleted = 0
    for at in range(0, len(ids), IN_CHUNK):
        result = await s.execute(delete(SavedReply).where(*scope, SavedReply.id.in_(ids[at:at + IN_CHUNK])))
        deleted += result.rowcount or 0
    return deleted


async def _receipt_pairs(s: Any, account_id: str) -> tuple[dict[int, str], set[int]]:
    ledger = T.__table__.alias("ledger")
    ws = T.__table__.alias("ws")
    bound = MATCH_WINDOW_S + 1
    edges = await s.execute(select(
        ws.c.id, ws.c.fan_id, ws.c.amount_cents, ws.c.occurred_at, ledger.c.id, ledger.c.occurred_at, ledger.c.status,
    ).select_from(ws.join(ledger, and_(
        ledger.c.account_id == ws.c.account_id, ledger.c.fan_id == ws.c.fan_id,
        ledger.c.amount_cents == ws.c.amount_cents,
        ledger.c.occurred_at.between(func.datetime(ws.c.occurred_at, f"-{bound} seconds"),
                                     func.datetime(ws.c.occurred_at, f"+{bound} seconds")),
    ))).where(
        ws.c.account_id == account_id, ws.c.kind == "ppv", ws.c.source == "ws", ws.c.message_id.is_not(None),
        ledger.c.source == "ledger", ledger.c.kind == "ppv_message",
    ))
    groups: dict[tuple, tuple[dict, dict]] = {}
    for ws_id, fan, amount, ws_at, ledger_id, ledger_at, status in edges.all():
        receipts = groups.setdefault((fan, amount), ({}, {}))
        receipts[0][ws_id] = ws_at
        receipts[1][ledger_id] = (ledger_at, status)
    ledger_status: dict[int, str] = {}
    paired: set[int] = set()
    for ws_rows, ledger_rows in groups.values():
        wq = sorted((at, i) for i, at in ws_rows.items())
        lq = sorted((at, i, st) for i, (at, st) in ledger_rows.items())
        i = j = 0
        while i < len(wq) and j < len(lq):
            (w_at, w_id), (l_at, l_id, status) = wq[i], lq[j]
            if abs((l_at - w_at).total_seconds()) <= MATCH_WINDOW_S:
                ledger_status[w_id] = status
                paired.add(l_id)
                i, j = i + 1, j + 1
            elif w_at < l_at:
                i += 1
            else:
                j += 1
    return ledger_status, paired


def _bought(price: int, flagged: bool, tx_id: int | None, kind: str | None, amount: int | None, status: str | None,
            ledger_status: dict[int, str], paired: set[int]) -> bool:
    if tx_id is None:
        return flagged
    if tx_id in paired:
        return False
    # ppv_fields banks a paid-post unlock as kind="ppv" under the post id: a WS ppv counts only at this price
    same_price = amount == price
    if same_price:
        status = ledger_status.get(tx_id, status)
    return status in TRACKED_STATUSES and (flagged or kind == "ppv_message" or (kind == "ppv" and same_price))


async def script_stats(account_id: str) -> list[dict[str, int]]:
    # uq_tx_msg keeps one Transaction per send, so the join cannot fan a send out
    linked = Message.__table__.outerjoin(T.__table__, and_(
        T.account_id == Message.account_id, T.fan_id == Message.fan_id, T.message_id == Message.message_id))
    async with get_session() as s:
        sends = dict((await s.execute(select(SavedReply.id, SavedReply.sent_count)
                                      .where(SavedReply.account_id == account_id))).all())
        sales: dict[int, list[int]] = {}
        if not platforms.lacks_for_account(account_id, platforms.Lack.PURCHASE_LINKAGE):
            ledger_status, paired = await _receipt_pairs(s, account_id)
            rows = await s.execute(select(
                Message.saved_reply_id, Message.price_cents, Message.is_paid, Message.purchased_at,
                T.id, T.kind, T.amount_cents, T.status,
            ).select_from(linked).where(Message.account_id == account_id, Message.saved_reply_id.is_not(None),
                    Message.direction == "out", Message.price_cents > 0, Message.is_unsent.is_(False)))
            for rid, price, is_paid, purchased_at, tx_id, kind, amount, status in rows.all():
                row = sales.setdefault(int(rid), [0, 0, 0])
                row[0] += 1
                if _bought(price, bool(is_paid) or purchased_at is not None, tx_id, kind, amount, status,
                           ledger_status, paired):
                    row[1] += 1
                    row[2] += int(price)
    out = []
    for rid in sorted(sends):
        paid, buys, cents = sales.get(rid, (0, 0, 0))
        n = int(sends[rid] or 0)
        if n or paid:
            out.append({"id": rid, "sends": n, "paid_sends": paid, "buys": buys, "revenue_cents": cents})
    return out
