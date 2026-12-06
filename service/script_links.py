from __future__ import annotations

import html
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Integer, and_, case, cast, delete, func, select, update

import platforms
from attribution_backfill import TRACKED_STATUSES
from db.engine import get_session
from db.models import Message, SavedReply, Transaction as T
from isotime import iso_z
from of_rich_text import has_html, of_plain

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


Variant = tuple[int, int | None, str | None, str]


def step_moves(old: list[Variant], new: list[Variant]) -> dict[int, int]:
    moves: dict[int, int] = {}
    for step in {o[1] for o in old}:
        olds = [o for o in old if o[1] == step]
        news = [n for n in new if n[1] == step]
        for field in (3, 2):
            for o in list(olds):
                hits = [n for n in news if o[field] is not None and n[field] == o[field]]
                if len(hits) == 1 and sum(x[field] == o[field] for x in olds) == 1:
                    moves[o[0]] = hits[0][0]
                    olds.remove(o)
                    news.remove(hits[0])
        if len(olds) == 1 and len(news) == 1:
            moves[olds[0][0]] = news[0][0]
    return moves


async def remap_script_links(s: Any, account_id: str, moves: dict[int, int]) -> None:
    olds = sorted(moves)
    for at in range(0, len(olds), IN_CHUNK):
        chunk = olds[at:at + IN_CHUNK]
        await s.execute(update(Message).where(Message.account_id == account_id, Message.saved_reply_id.in_(chunk))
                        .values(saved_reply_id=case({o: moves[o] for o in chunk}, value=Message.saved_reply_id)))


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
    linked = _linked()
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


TEXT_SCAN = 2000
_REV_MOD = 1_000_000_007
TEXT_KEY_MIN = 15
_text_indexes: dict[str, tuple[tuple, dict[str, list[int]]]] = {}


def text_key(text: str | None) -> str:
    plain = of_plain(text) if has_html(text) else html.unescape(text or "")
    return " ".join(plain.split()).lower()


async def _text_index(s: Any, account_id: str) -> dict[str, list[int]]:
    scope = SavedReply.account_id == account_id
    secs = cast(func.strftime("%s", SavedReply.updated_at), Integer)
    size = func.length(SavedReply.text)
    stamp = tuple((await s.execute(select(
        func.count(), func.max(SavedReply.id), func.sum(size), func.sum(SavedReply.id * secs % _REV_MOD),
        func.sum(SavedReply.id * size % _REV_MOD)).where(scope))).one())
    held = _text_indexes.get(account_id)
    if held is not None and held[0] == stamp:
        return held[1]
    index: dict[str, list[int]] = {}
    for rid, text in (await s.execute(select(SavedReply.id, SavedReply.text).where(scope)
                                      .order_by(SavedReply.id))).all():
        key = text_key(text)
        if len(key) >= TEXT_KEY_MIN:
            index.setdefault(key, []).append(rid)
    _text_indexes[account_id] = (stamp, index)
    return index


async def _text_sends(s: Any, account_id: str, fan_id: int, seq_last: dict[str, Any]) -> list[tuple]:
    from automations import _reserved_scripts as reserved
    loose = (await s.execute(select(
        Message.body, Message.created_at, Message.message_id, Message.price_cents, Message.is_paid,
        Message.purchased_at, T.id, T.kind, T.amount_cents, T.status,
    ).select_from(_linked()).where(
        Message.account_id == account_id, Message.fan_id == fan_id, Message.saved_reply_id.is_(None),
        Message.direction == "out", Message.is_unsent.is_(False),
    ).order_by(Message.created_at.desc(), Message.message_id.desc()).limit(TEXT_SCAN))).all()
    if not loose:
        return []
    index = await _text_index(s, account_id)
    keyed = [(index[k], r) for r in loose if len(k := text_key(r.body)) >= TEXT_KEY_MIN and k in index]
    wanted = sorted({rid for ids, _ in keyed for rid in ids})
    meta: dict[int, tuple] = {}
    for at in range(0, len(wanted), IN_CHUNK):
        meta.update((r[0], tuple(r[1:])) for r in (await s.execute(select(
            SavedReply.id, SavedReply.script_id, SavedReply.script_step, SavedReply.title,
        ).where(SavedReply.account_id == account_id, SavedReply.id.in_(wanted[at:at + IN_CHUNK]),
                SavedReply.script_id.is_not(None), ~reserved.is_reserved(SavedReply.script_id)))).all())
    found = [([i for i in ids if i in meta], r) for ids, r in keyed]
    found = [(ids, r) for ids, r in found if ids]
    for ids, r in found:
        if len({meta[i][0] for i in ids}) == 1:
            seq_last[meta[ids[0]][0]] = max(seq_last.get(meta[ids[0]][0], r.created_at), r.created_at)

    def pick(ids: list[int]) -> int:
        return min(ids, key=lambda i: (meta[i][0] not in seq_last,
                                       -(seq_last[meta[i][0]].timestamp() if meta[i][0] in seq_last else 0), i))
    out = []
    for ids, r in found:
        rid = pick(ids)
        out.append((rid, r.created_at, r.message_id, r.price_cents, r.is_paid, r.purchased_at, r[6], r.kind,
                    r.amount_cents, r.status, *meta[rid], "text"))
    return out


async def fan_sent(account_id: str, fan_id: int) -> list[dict[str, Any]]:
    linked = _linked().join(SavedReply.__table__, and_(
        SavedReply.id == Message.saved_reply_id, SavedReply.account_id == Message.account_id))
    async with get_session() as s:
        stamped = [(*r, "link") for r in (await s.execute(select(
            Message.saved_reply_id, Message.created_at, Message.message_id, Message.price_cents, Message.is_paid,
            Message.purchased_at, T.id, T.kind, T.amount_cents, T.status,
            SavedReply.script_id, SavedReply.script_step, SavedReply.title,
        ).select_from(linked).where(
            Message.account_id == account_id, Message.fan_id == fan_id, Message.saved_reply_id.is_not(None),
            Message.direction == "out", Message.is_unsent.is_(False),
        ))).all()]
        seq_last: dict[str, Any] = {}
        for r in stamped:
            if r[10] is not None:
                seq_last[r[10]] = max(seq_last.get(r[10], r[1]), r[1])
        sends = sorted(stamped + await _text_sends(s, account_id, fan_id, seq_last),
                       key=lambda r: (r[1], r[2]), reverse=True)
        linkage = not platforms.lacks_for_account(account_id, platforms.Lack.PURCHASE_LINKAGE)
        priced = linkage and any(r[3] > 0 for r in sends)
        ledger_status, paired = await _receipt_pairs(s, account_id, fan_id) if priced else ({}, set())
    out: dict[int, dict[str, Any]] = {}
    for rid, at, _mid, price, is_paid, purchased_at, tx_id, kind, amount, status, script_id, step, title, how in sends:
        row = out.get(rid)
        if row is None:
            row = out[rid] = {"id": int(rid), "script_id": script_id, "script_step": step, "title": title,
                              "last_sent_at": iso_z(at), "sends": 0, "price_cents": int(price), "bought": None,
                              "bought_cents": None, "match": how}
        row["sends"] += 1
        if how == "link":
            row["match"] = "link"
        if linkage and price > 0 and row["bought"] is not True:
            row["bought"] = _bought(price, bool(is_paid) or purchased_at is not None, tx_id, kind, amount, status,
                                    ledger_status, paired)
            if row["bought"]:
                row["bought_cents"] = int(price)
    return list(out.values())
