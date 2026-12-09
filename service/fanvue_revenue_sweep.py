from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select

import fanvue_ids
import fanvue_revenue as rev
import fanvue_revenue_decide as decide
import ownership
import purchase_notifications as pn
import relay_cache
import transaction_ingest as ti
from accounts import UUID_SHAPE
from db.engine import get_session
from db.models import Message, Transaction, VaultSend

log = logging.getLogger("of-relay.fanvue_revenue")

SWEEP_MAX = 200
HEAD = SWEEP_MAX // 2
_REVERSED = tuple(decide.REVERSED.values())
_after: dict[tuple[str, str], tuple[datetime, int] | None] = {}


async def sweep(account_id: str, client: Any, now: datetime, reads: int) -> None:
    for lane in (_link, _restamp):
        try:
            await lane(account_id, client, now, reads)
        except Exception:
            log.warning("fanvue_revenue_sweep_failed account=%s lane=%s", account_id, lane.__name__, exc_info=True)


async def _page(account_id: str, now: datetime, after: tuple[datetime, int] | None, limit: int,
                where: tuple) -> list[Transaction]:
    q = select(Transaction).where(Transaction.account_id == account_id,
                                  Transaction.occurred_at >= now - decide.REACH_MAX, *where)
    if after is not None:
        q = q.where(or_(Transaction.occurred_at < after[0],
                        and_(Transaction.occurred_at == after[0], Transaction.id < after[1])))
    async with get_session() as s:
        return list((await s.execute(q.order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
                                     .limit(limit))).scalars())


async def _rows(account_id: str, lane: str, now: datetime, *where: Any) -> tuple[list[Transaction], list[Transaction]]:
    head = await _page(account_id, now, None, HEAD, where)
    if len(head) < HEAD:
        _after[(account_id, lane)] = None
        return head, []
    after = _after.get((account_id, lane)) or (head[-1].occurred_at, head[-1].id)
    tail = await _page(account_id, now, after, SWEEP_MAX - HEAD, where)
    ids = {tx.id for tx in head}
    return head + [tx for tx in tail if tx.id not in ids], tail


def _advance(account_id: str, lane: str, tail: list[Transaction], done: set[int]) -> None:
    n = next((i for i, tx in enumerate(tail) if tx.id not in done), len(tail))
    if n < len(tail):
        if n:
            _after[(account_id, lane)] = (tail[n - 1].occurred_at, tail[n - 1].id)
    elif len(tail) < SWEEP_MAX - HEAD:
        _after[(account_id, lane)] = None
    elif tail:
        _after[(account_id, lane)] = (tail[-1].occurred_at, tail[-1].id)


def _earning(raw_json: str | None) -> Any:
    try:
        return json.loads(raw_json or "").get("earning")
    except (TypeError, ValueError, AttributeError):
        return None


async def _link(account_id: str, _client: Any, now: datetime, _reads: int) -> None:
    rows, tail = await _rows(account_id, "link", now, Transaction.message_id.is_(None),
                             Transaction.kind.in_(rev.MESSAGE_LINK_KINDS), Transaction.raw_json.contains('"messageUuid": "'))
    _advance(account_id, "link", tail, {tx.id for tx in rows})
    sales = {tx.id: sale for tx in rows if isinstance(sale := rev.parse_earning(_earning(tx.raw_json)), rev.Sale)
             and sale.message and sale.kind == tx.kind}
    if not sales:
        return
    _, aliases = await asyncio.to_thread(rev.purchase_aliases, account_id, list(sales.values()))
    linked: list[tuple[rev.Sale, Transaction, bool]] = []
    async with ti.ledger_txn("ledger-fanvue") as s:
        for tx_id, sale in sales.items():
            if not (candidates := aliases.get(sale.order_id)):
                continue
            tx = await s.get(Transaction, tx_id)
            if tx is None or tx.message_id is not None:
                continue
            paid = rev.MESSAGE_LINK_KINDS[tx.kind] and tx.status not in _REVERSED
            got = await rev.linkable_purchase_message(s, account_id, tx.fan_id, sale, candidates, paid)
            if isinstance(got, Message):
                ti.apply_purchase_link(tx, got, tx.occurred_at, stamp_paid=paid)
                await s.flush()
                linked.append((sale, tx, paid))
    if not linked:
        return
    log.info("fanvue_revenue_late_link account=%s n=%d", account_id, len(linked))
    relay_cache.invalidate_money_feeds(account_id)
    for sale, tx, paid in linked:
        if paid:
            await rev.announce_unlock(account_id, rev.Written(decide.Op("insert", sale), tx.fan_id, tx.occurred_at,
                                                               tx.kind, tx.message_id, paid))


class _Posts:
    def __init__(self, client: Any, reads: int) -> None:
        self.client, self.calls, self.reads = client, 0, reads

    def get_post(self, post_id: int) -> dict:
        self.calls += 1
        return self.client.post_media(post_id)


async def _restamp(account_id: str, client: Any, now: datetime, reads: int) -> None:
    rows, tail = await _rows(account_id, "stamp", now, Transaction.status.not_in(_REVERSED), or_(
        and_(Transaction.kind == "ppv_message", Transaction.message_id.is_not(None)),
        and_(Transaction.kind == "ppv_post", Transaction.raw_json.contains('"postUuid": "'))))
    if not rows:
        return
    fans = {tx.fan_id for tx in rows}
    msg_ids = {tx.message_id for tx in rows if tx.kind == "ppv_message"}
    async with get_session() as s:
        media = {(m.fan_id, m.message_id): _ints(m.media_ids) for m in (await s.execute(select(Message).where(
            Message.account_id == account_id, Message.message_id.in_(msg_ids)))).scalars()} if msg_ids else {}
        sends = (await s.execute(select(VaultSend.fan_id, VaultSend.media_id, VaultSend.message_id,
                                        VaultSend.was_purchased).where(
            VaultSend.account_id == account_id, VaultSend.fan_id.in_(fans)))).all()
    owned = {(f, m) for f, m, _, p in sends if p is True}
    unflipped = {(f, msg) for f, _, msg, p in sends if p is not True and msg is not None}
    posts, changed, done = _Posts(client, reads), set(), set()
    for tx in rows:
        if tx.kind == "ppv_message":
            want = media.get((tx.fan_id, tx.message_id), [])
            if ((any((tx.fan_id, m) not in owned for m in want) or (tx.fan_id, tx.message_id) in unflipped)
                    and await ownership.try_stamp_message(account_id, tx.fan_id, tx.message_id,
                                                          price_cents=tx.amount_cents, context="fanvue_revenue_sweep")):
                changed.add(tx.fan_id)
        elif (post := _post_uuid(tx.raw_json)) is not None:
            alias = await asyncio.to_thread(fanvue_ids.to_alias, account_id, "post", post)
            if posts.calls >= posts.reads and not ownership.post_media_cached(account_id, alias):
                break
            want = await ownership.media_for_post(account_id, alias, posts)
            if any((tx.fan_id, m) not in owned for m in want) and (await ownership.try_stamp_post(
                    account_id, tx.fan_id, alias, price_cents=tx.amount_cents, client=posts,
                    context="fanvue_revenue_sweep"))["stamped"]:
                owned.update((tx.fan_id, m) for m in want)
                changed.add(tx.fan_id)
        done.add(tx.id)
    _advance(account_id, "stamp", tail, done)
    for fan in sorted(changed):
        await pn.announce_vault_history(account_id, fan)


def _ints(raw: str | None) -> list[int]:
    try:
        return [int(x) for x in json.loads(raw or "[]")]
    except (TypeError, ValueError):
        return []


def _post_uuid(raw_json: str | None) -> str | None:
    post = earning.get("postUuid") if isinstance(earning := _earning(raw_json), dict) else None
    return post if isinstance(post, str) and UUID_SHAPE.fullmatch(post) else None
