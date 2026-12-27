from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from datetime import datetime
from hashlib import blake2b
from json import dumps
from typing import Any, NamedTuple

from sqlalchemy import and_, delete, func, literal_column, or_, select, update

import platforms
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from db.models import Message, SavedReply, Transaction as T
from isotime import iso_z
from of_rich_text import of_plain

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


async def _receipt_pairs(s: Any, account_id: str, fan_id: int | None = None) -> tuple[dict[int, str], set[int]]:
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
        *(() if fan_id is None else (ws.c.fan_id == fan_id,)),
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


def _linked() -> Any:
    # uq_tx_msg keeps one Transaction per send, so the join cannot fan a send out
    return Message.__table__.outerjoin(T.__table__, and_(
        T.account_id == Message.account_id, T.fan_id == Message.fan_id, T.message_id == Message.message_id))


async def script_stats(account_id: str) -> list[dict[str, int]]:
    import read_cache

    lacks_linkage = platforms.lacks_for_account(account_id, platforms.Lack.PURCHASE_LINKAGE)
    tables = ("saved_replies",) if lacks_linkage else ("saved_replies", "messages", "transactions.core")
    ckey = ("script_stats", account_id, lacks_linkage)
    hit, cached = read_cache.get(tables, ckey, account_id=account_id)
    if hit:
        return [dict(r) for r in cached]
    st = read_cache.stamp(tables, account_id=account_id)

    sends_tables = ("saved_replies",)
    sends_key = ("script_stats_sends", account_id)
    sends_hit, sends_cached = read_cache.get(sends_tables, sends_key, account_id=account_id)
    sends_st = None if sends_hit else read_cache.stamp(sends_tables, account_id=account_id)

    pairs_tables = ("transactions.core",)
    pairs_key = ("script_stats_pairs", account_id)
    pairs_hit, pairs_cached = (True, ({}, frozenset())) if lacks_linkage else read_cache.get(
        pairs_tables, pairs_key, account_id=account_id,
    )
    pairs_st = None if pairs_hit else read_cache.stamp(pairs_tables, account_id=account_id)

    linked = _linked()
    async with get_session() as s:
        if sends_hit:
            sends = dict(sends_cached)
        else:
            sends = dict((await s.execute(select(SavedReply.id, SavedReply.sent_count)
                                          .where(SavedReply.account_id == account_id))).all())
            read_cache.store(sends_tables, sends_key, dict(sends), sends_st, account_id=account_id)
        sales: dict[int, list[int]] = {}
        if not lacks_linkage:
            if pairs_hit:
                ledger_status, paired = pairs_cached
            else:
                ledger_status, paired = await _receipt_pairs(s, account_id)
                read_cache.store(
                    pairs_tables, pairs_key, (dict(ledger_status), frozenset(paired)),
                    pairs_st, account_id=account_id,
                )
            rows = await s.execute(select(
                Message.saved_reply_id, Message.price_cents, Message.is_paid, Message.purchased_at,
                T.id, T.kind, T.amount_cents, T.status,
            ).select_from(linked).where(Message.account_id == account_id, Message.saved_reply_id.is_not(None),
                    literal_column("+messages.direction") == "out", Message.price_cents > 0,
                    Message.is_unsent.is_(False)))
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
    read_cache.store(tables, ckey, [dict(r) for r in out], st, account_id=account_id)
    return out


TEXT_KEY_MIN = 15
SEND_COLUMNS = (
    Message.created_at, Message.message_id, Message.price_cents, Message.is_paid, Message.purchased_at,
    T.id, T.kind, T.amount_cents, T.status,
)
STEP_COLUMNS = (SavedReply.id, SavedReply.script_id, SavedReply.script_step, SavedReply.title)


class _Send(NamedTuple):
    at: datetime
    message_id: int
    price: int
    is_paid: bool
    purchased_at: datetime | None
    tx_id: int | None
    kind: str | None
    amount: int | None
    status: str | None


class _Step(NamedTuple):
    id: int
    script_id: str | None
    number: int | None
    title: str | None


class _Match(NamedTuple):
    send: _Send
    step: _Step
    how: str


def text_key(text: str | None) -> str:
    return " ".join(of_plain(text).split()).lower()


_TEXT_INDEX_CACHE: OrderedDict[bytes, dict[tuple[str, int], _Step | None]] = OrderedDict()


async def _text_index(s: Any, account_id: str) -> dict[tuple[str, int], _Step | None]:
    import read_cache
    tables = ("saved_replies",)
    ckey = ("script_text_index", account_id)
    hit, cached = read_cache.get(tables, ckey, s=s)
    if hit:
        return cached
    st = read_cache.stamp(tables)
    result = await s.execute(select(SavedReply.text, SavedReply.price_cents, *STEP_COLUMNS)
                             .where(SavedReply.account_id == account_id).order_by(SavedReply.id))
    rows = tuple(tuple(row) for row in result)
    key = blake2b(dumps(rows).encode(), digest_size=32).digest()
    index = _TEXT_INDEX_CACHE.get(key)
    if index is None:
        index = _build_text_index(rows)
        _TEXT_INDEX_CACHE[key] = index
        if len(_TEXT_INDEX_CACHE) > 8:
            _TEXT_INDEX_CACHE.popitem(last=False)
    else:
        _TEXT_INDEX_CACHE.move_to_end(key)
    read_cache.store(tables, ckey, index, st, s=s)
    return index


def _build_text_index(rows: tuple) -> dict[tuple[str, int], _Step | None]:
    index: dict[tuple[str, int], _Step | None] = {}
    for text, price, *step in rows:
        normalized = text_key(text)
        if len(normalized) >= TEXT_KEY_MIN:
            key = (normalized, price)
            index[key] = None if key in index else _Step(*step)
    return index


async def fan_sent(account_id: str, fan_id: int) -> list[dict[str, Any]]:
    from automations._reserved_scripts import is_reserved_name

    scope = (Message.account_id == account_id, Message.fan_id == fan_id,
             Message.direction == "out", Message.is_unsent.is_(False))
    linkage = not platforms.lacks_for_account(account_id, platforms.Lack.PURCHASE_LINKAGE)
    joined = _linked().outerjoin(SavedReply.__table__, and_(
        SavedReply.id == Message.saved_reply_id, SavedReply.account_id == Message.account_id))
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.saved_reply_id, Message.body, *SEND_COLUMNS, *STEP_COLUMNS)
            .select_from(joined)
            .where(*scope, or_(
                SavedReply.script_id.is_not(None),
                and_(Message.saved_reply_id.is_(None), Message.body != ""),
            ))
        )).all()
        n_send = len(SEND_COLUMNS)
        sends: list[_Match] = []
        loose: list[tuple[str, _Send]] = []
        for r in rows:
            saved_reply_id, body = r[0], r[1]
            send = _Send(*r[2:2 + n_send])
            if saved_reply_id is not None:
                step = _Step(*r[2 + n_send:])
                if step.id is not None and step.script_id is not None:
                    sends.append(_Match(send, step, "link"))
            elif body:
                loose.append((body, send))
        if loose:
            index = await _text_index(s, account_id)
            for body, send in loose:
                step = index.get((text_key(body), send.price))
                if step is not None and step.script_id is not None and not is_reserved_name(step.script_id):
                    sends.append(_Match(send, step, "text"))
        sends.sort(key=lambda match: (match.send.at, match.send.message_id), reverse=True)
        priced = linkage and any(match.send.price > 0 for match in sends)
        ledger_status, paired = await _receipt_pairs(s, account_id, fan_id) if priced else ({}, set())
    out: dict[int, dict[str, Any]] = {}
    for send, script, how in sends:
        row = out.get(script.id)
        if row is None:
            row = out[script.id] = {
                "id": script.id, "script_id": script.script_id, "script_step": script.number, "title": script.title,
                "last_sent_at": iso_z(send.at), "sends": 0, "price_cents": send.price, "bought": None,
                "bought_cents": None, "match": how,
            }
        row["sends"] += 1
        if how == "link":
            row["match"] = "link"
        if linkage and send.price > 0 and row["bought"] is not True:
            row["bought"] = _bought(send.price, bool(send.is_paid) or send.purchased_at is not None, send.tx_id,
                                    send.kind, send.amount, send.status, ledger_status, paired)
            if row["bought"]:
                row["bought_cents"] = send.price
    return list(out.values())
