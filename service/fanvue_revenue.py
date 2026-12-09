from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Collection, NamedTuple

from sqlalchemy import select

import fanvue_backend
import fanvue_revenue_decide as decide
from accounts import UUID_SHAPE
from fanvue_chats import from_queue
from fanvue_earnings import EARNINGS_PATH
import fanvue_ids
import ownership
import purchase_notifications as pn
import relay_cache
import transaction_ingest as ti
from db.engine import get_session
from db.models import MassRun, Message, Transaction
from messages_unsent import queue_proof, unsent_targets
from events import announce_transaction
from revenue_tick import TickResult, mark_scanned

log = logging.getLogger("of-relay.fanvue_revenue")

BANKING_SOURCES: frozenset[str] = frozenset({"ppv_message", "ppv_post", "tip"})
RENEWAL_JOIN: str | None = None
READ_RESERVE = 15
_RAW_CAP = 32 * 1024
_ORDER_ID_MAX, _FIELD_MAX = 64, 80
_RAW_KEYS = ("date", "gross", "net", "total", "currency", "source", "tipContext", "transactionOrderId",
             "transactionOrderStatus")
_STATUS = {"pendingBalance": "pending", "availableForPayout": "cleared"}
_SOURCE = re.compile(r"[A-Za-z]{1,32}")
_LOG_KEYS = (*_RAW_KEYS, "messageUuid", "messageType", "postUuid", "experienceUuid", "reversedTransactionOrderId")
_KEY_NAME = re.compile(r"[A-Za-z0-9_]{1,40}")
_SHAPE_REASONS = frozenset({"malformed", "invalid_json"})
_EARNING_READS = ("payouts", "earnings_chart")
MESSAGE_LINK_KINDS = {"ppv_message": True, "tip": False, "tip_post": False}

_last_seen: dict[str, dict[str, int]] = {}
_logged_unproven: set[tuple[str, str]] = set()
_windows: dict[str, decide.Windows] = {}
_yielded_at: dict[str, str] = {}


class Sale(NamedTuple):
    order_id: str
    kind: str
    buyer: str
    gross: int
    net: int | None
    status: str
    occurred_at: datetime
    raw_json: str
    message: str | None = None
    mass: bool = False


class Rev(NamedTuple):
    order_id: str
    parent: str
    status: str
    gross: int
    occurred_at: datetime
    row: dict


def seen(account_id: str) -> dict[str, int]:
    return dict(_last_seen.get(account_id, {}))


def note_order_ids(account_id: str, ids: tuple[str, ...]) -> None:
    w = _windows.setdefault(account_id, decide.Windows.first(_utcnow()))
    decide.note(w, ids)
    if any(oid not in w.woken for oid in ids):
        log.info("fanvue_revenue_wake_full account=%s queued=%d", account_id, len(w.woken))


def _cents(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and -(2**53) < v < 2**53 else None


def _when(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None


def _trim(row: dict) -> dict:
    kept = {k: v for k in (*_RAW_KEYS, "reversedTransactionOrderId")
            if k in row and len(json.dumps(v := row.get(k), default=str)) <= _FIELD_MAX}
    user = row.get("user")
    return {**kept, "user": {"uuid": user.get("uuid")}} if isinstance(user, dict) else kept


def _raw(row: dict) -> str:
    raw = json.dumps({"earning": row}, default=str)
    if len(raw) <= _RAW_CAP:
        return raw
    return json.dumps({"earning": _trim(row), "truncated": True})


def _with_reversal(raw_json: str, reversal: dict, partials: tuple[tuple[str, int, str], ...] = ()) -> str:
    try:
        held = json.loads(raw_json)
    except (TypeError, ValueError):
        held = None
    held = held if isinstance(held, dict) else {}
    earning = held.get("earning")
    out = {"earning": earning, "reversal": reversal, **({"truncated": True} if held.get("truncated") is True else {})}
    if partials:
        _put_partials(out, partials)
    if len(raw := json.dumps(out, default=str)) <= _RAW_CAP:
        return raw
    out.update(earning=_trim(earning) if isinstance(earning, dict) else None, reversal=_trim(reversal), truncated=True)
    return json.dumps(out, default=str)


def _reversal(row: dict, source: str) -> Rev | str:
    order_id, parent, occurred_at = row.get("transactionOrderId"), row.get("reversedTransactionOrderId"), \
        _when(row.get("date"))
    gross = _cents(row.get("gross"))
    if (not all(isinstance(x, str) and 0 < len(x) <= _ORDER_ID_MAX for x in (order_id, parent))
            or order_id == parent or occurred_at is None or gross is None or gross >= 0):
        return "malformed"
    return Rev(order_id, parent, decide.REVERSED[source], gross, occurred_at, row)


def parse_earning(row: Any) -> Sale | Rev | str:
    source = row.get("source") if isinstance(row, dict) else None
    if not isinstance(source, str) or not _SOURCE.fullmatch(source):
        return "malformed"
    if source in decide.REVERSED:
        return _reversal(row, source)
    kind = decide.kind_of(source, row.get("tipContext"), row.get("experienceUuid"),
                          join_value(row, RENEWAL_JOIN) is not None)
    if source not in decide.FAN_PAID:
        return kind
    order_id, gross, net, occurred_at = (row.get("transactionOrderId"), _cents(row.get("gross")),
                                         _cents(row.get("net")), _when(row.get("date")))
    status = _STATUS.get(row["transactionOrderStatus"]) if isinstance(row.get("transactionOrderStatus"), str) else None
    buyer = row["user"].get("uuid") if isinstance(row.get("user"), dict) else None
    pending_net_unknown = status == "pending" and row.get("net") is None
    if (not isinstance(order_id, str) or not 0 < len(order_id) <= _ORDER_ID_MAX or gross is None or gross < 0
            or (not pending_net_unknown and (net is None or not 0 <= net <= gross))
            or _cents(row.get("total")) is None or occurred_at is None or status is None
            or not isinstance(buyer, str) or not UUID_SHAPE.fullmatch(buyer)
            or row.get("reversedTransactionOrderId") is not None):
        return "malformed"
    if ":" in kind:
        return kind
    if gross == 0:
        return f"{kind}:free"
    message = row.get("messageUuid")
    return Sale(order_id, kind, buyer, gross, net, status, occurred_at, _raw(row),
                message if isinstance(message, str) and UUID_SHAPE.fullmatch(message) else None,
                from_queue(row.get("messageType")) is True)


def banked(rows: list) -> list[tuple[Sale, dict]]:
    return [(sale, row) for row in rows if isinstance(sale := parse_earning(row), Sale) and sale.kind in BANKING_SOURCES]


def join_value(row: Any, field: str | None) -> str | None:
    v = row if field else None
    for part in (field or "").split("."):
        v = v.get(part) if isinstance(v, dict) else None
    return v if isinstance(v, str) and v else None


def _loggable(row: dict) -> str:
    out = {k: v for k in _LOG_KEYS if len(json.dumps(v := row.get(k), default=str)) <= _FIELD_MAX}
    if RENEWAL_JOIN and len(json.dumps(v := join_value(row, RENEWAL_JOIN))) <= _FIELD_MAX:
        out[RENEWAL_JOIN] = v
    return json.dumps(out)


def _paths(node: Any, prefix: str, depth: int) -> list[str]:
    if isinstance(node, list):
        node, prefix = next((x for x in node if isinstance(x, dict)), None), prefix + "[]"
    if not isinstance(node, dict) or depth > 3:
        return []
    out = []
    for k, v in node.items():
        if isinstance(k, str) and _KEY_NAME.fullmatch(k):
            out += [path := f"{prefix}.{k}" if prefix else k, *_paths(v, path, depth + 1)]
    return out


def _key_names(row: dict) -> str:
    return json.dumps(sorted(_paths({k: v for k, v in row.items() if k not in _LOG_KEYS and k != "user"}, "", 0)))


class Page(NamedTuple):
    sales: list[Sale]
    reversals: list[Rev]
    counts: dict[str, int]
    unproven: list[tuple[str, str, str, str]]
    unbanked: set[str]


def _classify(rows: list) -> Page:
    page = Page([], [], {}, [], set())
    for row in rows:
        got = parse_earning(row)
        if isinstance(got, Sale) and got.kind in BANKING_SOURCES:
            page.sales.append(got)
            continue
        if isinstance(got, Rev):
            page.reversals.append(got)
            continue
        if isinstance(got, Sale):
            page.unproven.append((got.kind, got.order_id, got.buyer, _loggable(row)))
        elif got == "renewal:untied":
            page.unproven.append((got, row["transactionOrderId"], row["user"]["uuid"],
                                  f"{_loggable(row)} keys={_key_names(row)}"))
        if isinstance(row, dict) and isinstance(oid := row.get("transactionOrderId"), str):
            page.unbanked.add(oid)
        key = got if isinstance(got, str) else f"{got.kind}:unproven"
        page.counts[key] = page.counts.get(key, 0) + 1
    return page


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _pending_ids(account_id: str, before: datetime, after: str | None, limit: int,
                       skip: Collection[str] = ()) -> list[str]:
    q = select(Transaction.provider_transaction_id).where(
        Transaction.account_id == account_id, Transaction.status == "pending",
        Transaction.occurred_at < before, Transaction.provider_transaction_id.is_not(None),
        Transaction.provider_transaction_id.not_in(skip))
    if after is not None:
        q = q.where(Transaction.provider_transaction_id > after)
    async with get_session() as s:
        return list(await s.scalars(q.order_by(Transaction.provider_transaction_id).limit(limit)))


async def run_one_tick(account_id: str) -> TickResult:
    token = fanvue_backend.PRIORITY.set(fanvue_backend.P3)
    try:
        try:
            client = await asyncio.to_thread(fanvue_backend.get_client, account_id)
        except fanvue_backend.FanvueAuthDead as exc:
            if exc.code == "no_grant":
                return TickResult(rows_inserted=0, error="no_session")
            raise
        return await _walk(account_id, client)
    finally:
        fanvue_backend.PRIORITY.reset(token)


class _Crowded(Exception):
    pass


class _Tick:
    def __init__(self) -> None:
        self.budget, self.by_id_used = decide.CALL_REQUESTS, False
        self.seen_keys: set[str] = set()
        self.counts: dict[str, int] = {}
        self.inserted = self.patched = self.drift = 0


async def _walk(account_id: str, client: Any) -> TickResult:
    now = _utcnow()
    w = _windows.setdefault(account_id, decide.Windows.first(now))
    t = _Tick()
    if w.woken_lost:
        _count(t.counts, "wake:dropped", w.woken_lost)
        w.woken_lost = 0
    if (resume := await _slots(account_id, client, w, t, now, _yielded_at.pop(account_id, None))) is not None:
        _yielded_at[account_id] = resume
        log.info("fanvue_revenue_yield account=%s resume=%s left=%d", account_id, resume, t.budget)
        t.budget = 0
    counts = t.counts
    if orphans := decide.orphans(w):
        counts["reversal:orphan"] = orphans
    if _last_seen.get(account_id, {}) != counts:
        _last_seen[account_id] = counts
        log.log(logging.WARNING if "malformed" in counts else logging.INFO, "fanvue_revenue_seen account=%s counts=%s",
                account_id, json.dumps(counts, sort_keys=True))
    if t.drift:
        _last_seen[account_id] = {**counts, "amount_drift": t.drift}
        log.warning("fanvue_revenue_amount_drift account=%s n=%d", account_id, t.drift)
    from fanvue_revenue_sweep import sweep

    await sweep(account_id, client, now, t.budget)
    await mark_scanned(account_id, inserted=t.inserted)
    return TickResult(rows_inserted=t.inserted, rows_patched=t.patched)


async def _slots(account_id: str, client: Any, w: decide.Windows, t: _Tick, now: datetime,
                 first: str | None) -> str | None:
    at = next((i for i, (slot, _) in enumerate(decide.SLOTS) if slot == first), 0)
    order = decide.SLOTS[at:] + decide.SLOTS[:at]
    for i, (slot, cap) in enumerate(order):
        try:
            budget = t.budget
            await _slot(account_id, client, w, t, now, slot, cap)
        except _Crowded:
            return order[(i + 1) % len(order)][0] if t.budget < budget else slot
    return None


async def _slot(account_id: str, client: Any, w: decide.Windows, t: _Tick, now: datetime, slot: str, cap: int) -> None:
    used, opened = 0, False
    while t.budget and used < cap:
        if slot not in w.open and (opened and slot != "backfill"):
            break
        opened = opened or slot not in w.open
        got = await _request(account_id, client, w, t, slot, now)
        if got is None:
            break
        used += 1
        if got == "retry":
            continue
        if got == "stop":
            break
        if slot != "by_id" and not t.by_id_used and t.budget and decide.parent_ids(w, now) and "by_id" not in w.open:
            await _request(account_id, client, w, t, "by_id", now)
        if slot in w.open and w.open[slot].cursor is None:
            break


async def _request(account_id: str, client: Any, w: decide.Windows, t: _Tick, slot: str,
                   now: datetime) -> str | None:
    if not client.api.roomy(fanvue_backend.P3, "GET", EARNINGS_PATH, READ_RESERVE):
        raise _Crowded
    ids: list[str] = []
    if slot == "by_id" and "by_id" not in w.open and decide.pending_turn(w, now):
        ids = await _pending_ids(account_id, (now - decide.PENDING_AGE).replace(tzinfo=None), w.pending_after,
                                 decide.IDS_MAX, decide.abandoned(w, now))
    if (walk := decide.next_walk(w, slot, now, ids)) is None:
        return None
    t.budget -= 1
    t.by_id_used = t.by_id_used or slot == "by_id"
    start, end = walk.bounds
    try:
        feed = await asyncio.to_thread(client.earnings, start=start, end=end, cursor=walk.cursor, order_ids=walk.ids)
    except fanvue_backend.FanvueAuthDead:
        raise
    except fanvue_backend.APIError as exc:
        if (verdict := decide.rejected(w, slot, now, exc.status)) is not None:
            if verdict == "by_id_dropped" and walk.woken:
                _count(t.counts, "wake:dropped", len(walk.ids))
            log.log(logging.INFO if verdict == "cursor_rejected" else logging.WARNING,
                    "fanvue_revenue_%s account=%s slot=%s status=%s", verdict, account_id, slot, exc.status)
            return "retry" if verdict == "cursor_rejected" else "stop"
        if dropped := decide.failed(w, slot, exc.status):
            _count(t.counts, "wake:dropped", dropped)
            log.warning("fanvue_revenue_wake_dropped account=%s status=%s ids=%d", account_id, exc.status, dropped)
            return "stop"
        log.warning("fanvue_revenue_feed_failed account=%s error=%s status=%s", account_id,
                    type(exc).__name__, exc.status)
        raise fanvue_backend.APIError(exc.method, exc.path_template, exc.status,
                                      exc.code if exc.code in _SHAPE_REASONS else None) from None
    rows = []
    for row in feed["rows"]:
        if (key := json.dumps(row, sort_keys=True, default=str)) not in t.seen_keys:
            t.seen_keys.add(key)
            rows.append(row)
    written = await _land(account_id, rows, t.counts, w)
    got = {oid for r in feed["rows"] if isinstance(oid := r.get("transactionOrderId"), str)}
    cursor = feed["next_cursor"]
    cycle = cursor in walk.cursors
    if cycle:
        log.warning("fanvue_revenue_%s account=%s slot=%s", decide.cycled(w, slot, now), account_id, slot)
        _count(t.counts, "cursor:cycle")
    elif misses := decide.answered(w, slot, now, cursor, got):
        _count(t.counts, "wake:miss", misses)
    ins = sum(x.op.action == "insert" for x in written)
    t.inserted, t.patched, t.drift = t.inserted + ins, t.patched + len(written) - ins, t.drift + sum(
        x.op.drift for x in written)
    return "stop" if cycle else "ok"


def _count(counts: dict[str, int], key: str, n: int = 1) -> None:
    counts[key] = counts.get(key, 0) + n


async def _land(account_id: str, rows: list, counts: dict[str, int], w: decide.Windows) -> list[Written]:
    page = _classify(rows)
    for key, n in page.counts.items():
        _count(counts, key, n)
    named = {r.parent for r in page.reversals}
    for pid in page.unbanked.intersection(w.parents):
        _count(counts, "reversal:of_unbanked", pid not in named)
        decide.forget(w, pid)
        w.unbanked.add(pid)
    w.unbanked.update(page.unbanked & named)
    for kind, order_id, buyer, raw in page.unproven:
        if (account_id, order_id) not in _logged_unproven:
            _logged_unproven.add((account_id, order_id))
            fan = await asyncio.to_thread(fanvue_ids.lookup, account_id, "fan", buyer)
            log.info("fanvue_revenue_unproven account=%s kind=%s fan=%s row=%s", account_id, kind,
                     "-" if fan is None else fan, raw)
    written = await _bank(account_id, page.sales, page.reversals, w, counts) if page.sales or page.reversals else []
    if written:
        for namespace in _EARNING_READS:
            relay_cache.invalidate(namespace, account_id)
    if any(w.link is not None for w in written):
        relay_cache.invalidate_money_feeds(account_id)
    await _announce(account_id, written)
    return written


class Written(NamedTuple):
    op: decide.Op
    fan: int
    occurred_at: datetime
    kind: str
    link: int | None = None
    paid: bool = False
    status: str | None = None


def purchase_aliases(account_id: str, sales: list[Sale]) -> tuple[dict[str, int], dict[str, list[int]]]:
    fans = {s.buyer: fanvue_ids.to_alias(account_id, "fan", s.buyer) for s in sales}
    messages = {
        sale.order_id: [alias for kind in (("message", "mass") if sale.mass else ("message",))
                        if (alias := fanvue_ids.lookup(account_id, kind, sale.message)) is not None]
        for sale in sales if sale.message and sale.kind in MESSAGE_LINK_KINDS
    }
    return fans, messages


async def _mass_copy(s, account_id: str, fan: int, queue: int, purchased_at: datetime) -> Message | None:
    from attribution import _BLAST_COPY_SLACK

    run = (await s.scalars(select(MassRun).where(
        MassRun.account_id == account_id, MassRun.queue_id == queue, MassRun.sent_at <= purchased_at,
    ).order_by(MassRun.id.desc()).limit(1))).first()
    if run is None:
        return None
    candidates = (await s.scalars(select(Message).where(
        Message.account_id == account_id, Message.fan_id == fan, Message.direction == "out",
        Message.created_at.between(run.sent_at - _BLAST_COPY_SLACK, purchased_at),
    ))).all()
    rows = [(m.fan_id, m.message_id, m.body, m.created_at, m.raw_json,
             m.sent_by_employee_id, m.automation_kind, m.media_ids) for m in candidates]
    proof = await queue_proof(s, account_id, queue, run.sent_at, run.body)
    hits = {mid for _, mid in unsent_targets(queue, rows, body=run.body, sent_at=run.sent_at, proof=proof)}
    matched = [m for m in candidates if m.mass_run_id == run.id or m.message_id in hits]
    return matched[0] if len(matched) == 1 else None


async def linkable_purchase_message(s, account_id: str, fan: int, sale: Sale, aliases: list[int],
                    paid: bool) -> Message | str | None:
    if not sale.message or sale.kind not in MESSAGE_LINK_KINDS:
        return None
    if not aliases:
        return "link:no_message"
    chats = (await s.execute(select(Message).where(Message.account_id == account_id,
                                                   Message.message_id.in_(aliases)))).scalars().all()
    copies = {m.message_id: m for m in chats if m.fan_id == fan}
    msg = next((copies[alias] for alias in aliases if alias in copies), None)
    if msg is None and sale.mass:
        queue = fanvue_ids.lookup(account_id, "mass", sale.message)
        if queue is not None:
            msg = await _mass_copy(s, account_id, fan, queue, sale.occurred_at)
    if msg is None:
        return "link:fan_mismatch" if chats else "link:no_message"
    alias = msg.message_id
    held = (await s.execute(select(Transaction).where(
        Transaction.account_id == account_id, Transaction.fan_id == fan, Transaction.message_id == alias).limit(1))).scalar()
    if held is None:
        return msg
    # uq_tx_msg ignores kind, so an unlock takes the message back from a tip or a reversed sale that claimed it first.
    if paid and (held.status in decide.REVERSED.values() or not MESSAGE_LINK_KINDS.get(held.kind, True)):
        held.message_id = None
        await s.flush()
        return msg
    return "link:taken"


async def _bank(account_id: str, sales: list[Sale], reversals: list[Rev],
                w: decide.Windows, counts: dict[str, int]) -> list[Written]:
    fans, messages = await asyncio.to_thread(purchase_aliases, account_id, sales)
    written: list[Written] = []
    ids = {x.order_id for x in sales} | {r.parent for r in reversals}
    queued = {pid: tuple(w.parents[pid].values()) for pid in ids if pid in w.parents}
    async with ti.ledger_txn("ledger-fanvue") as s:
        held = {tx.provider_transaction_id: tx for tx in (await s.execute(select(Transaction).where(
            Transaction.account_id == account_id, Transaction.provider_transaction_id.in_(ids)))).scalars()}
        snap = {k: decide.Held(tx.status, tx.amount_cents, tx.net_cents, _reversal_id(tx.raw_json), _partials(tx.raw_json))
                for k, tx in held.items()}
        ops = decide.plan(sales, snap, reversals, queued, w.unbanked)
        reversed_now = {op.row.parent for op in ops if op.action == "reverse"}
        for op in ops:
            if op.action == "insert":
                sale = op.row
                fan = fans[sale.buyer]
                tx = held[sale.order_id] = Transaction(
                    account_id=account_id, fan_id=fan, kind=sale.kind, message_id=None, amount_cents=sale.gross,
                    net_cents=sale.net, currency="USD", occurred_at=sale.occurred_at, raw_json=sale.raw_json,
                    provider_transaction_id=sale.order_id, status=sale.status, source="ledger")
                link = None
                paid = MESSAGE_LINK_KINDS.get(sale.kind, False) and sale.order_id not in reversed_now
                got = await linkable_purchase_message(s, account_id, fan, sale, messages.get(sale.order_id, []), paid)
                if isinstance(got, str):
                    _count(counts, got)
                elif got is not None:
                    ti.apply_purchase_link(tx, got, sale.occurred_at, stamp_paid=paid)
                    link = got.message_id
                s.add(tx)
                await ti._bump_lifetime(s, account_id, fan, op.lifetime_delta)
                await s.flush()
                written.append(Written(op, fan, sale.occurred_at, sale.kind, link, paid))
            elif op.action == "patch_status":
                sale = op.row
                tx = held[sale.order_id]
                partials = _partials(tx.raw_json)
                tx.status = op.status
                tx.raw_json = _with_partials(sale.raw_json, partials) if partials else sale.raw_json
                tx.amount_cents, tx.net_cents = sale.gross, sale.net
                tx.cleared_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await ti.apply_lifetime_delta(s, account_id, tx.fan_id, op.lifetime_delta)
                written.append(Written(op, tx.fan_id, tx.occurred_at, tx.kind, status=tx.status))
            elif op.action in ("reverse", "partial_reverse"):
                rev = op.row
                tx = held[rev.parent]
                partials = _partials(tx.raw_json)
                if op.action == "reverse":
                    tx.status, tx.raw_json = op.status, _with_reversal(tx.raw_json, rev.row, partials)
                else:
                    tx.raw_json = _with_partials(tx.raw_json, (*partials, (rev.order_id, -op.lifetime_delta, rev.status)))
                await ti.apply_lifetime_delta(s, account_id, tx.fan_id, op.lifetime_delta)
                written.append(Written(op, tx.fan_id, rev.occurred_at, tx.kind, status=tx.status))
    for op in ops:
        if op.action in ("reverse", "partial_reverse"):
            decide.forget(w, op.row.parent)
            w.dropped.discard(op.row.parent)
        elif op.action == "fetch_parent" and op.row.parent not in w.dropped:
            w.parents.setdefault(op.row.parent, {}).setdefault(op.row.order_id, op.row)
        elif op.action == "count":
            _count(counts, op.key)
    return written


def _partials(raw_json: str | None) -> tuple[tuple[str, int, str], ...]:
    try:
        data = json.loads(raw_json or "")
        values, charged = data.get("partialRefunds"), data.get("partialChargebacks")
    except (TypeError, ValueError, AttributeError):
        return ()
    charged = charged if isinstance(charged, list) else []
    return tuple((oid, cents, decide.REVERSED["chargeback" if oid in charged else "refund"])
                 for oid, cents in values.items() if isinstance(cents, int) and cents > 0) if isinstance(values, dict) else ()


def _put_partials(data: dict, partials: tuple[tuple[str, int, str], ...]) -> None:
    data["partialRefunds"] = {oid: cents for oid, cents, _ in partials}
    if charged := [oid for oid, _, st in partials if st == decide.REVERSED["chargeback"]]:
        data["partialChargebacks"] = charged


def _with_partials(raw_json: str, partials: tuple[tuple[str, int, str], ...]) -> str:
    try:
        held = json.loads(raw_json)
    except (TypeError, ValueError):
        held = None
    data = held if isinstance(held, dict) else {}
    _put_partials(data, partials)
    if len(raw := json.dumps(data)) <= _RAW_CAP:
        return raw
    earning = data.get("earning")
    data.update(earning=_trim(earning) if isinstance(earning, dict) else None, truncated=True)
    return json.dumps(data)


def _reversal_id(raw_json: str | None) -> str | None:
    try:
        rev = json.loads(raw_json or "").get("reversal")
    except (TypeError, ValueError, AttributeError):
        return None
    return rev.get("transactionOrderId") if isinstance(rev, dict) else None


async def _announce(account_id: str, written: list[Written]) -> None:
    for w in written:
        await announce_transaction(account_id, w.fan, occurred_at=w.occurred_at, capped=True, kind=w.kind,
                                   status=w.status or w.op.row.status,
                                   reason="insert" if w.op.action == "insert" else "status_flip")
        if w.link is not None and w.paid:
            await announce_unlock(account_id, w)


async def announce_unlock(account_id: str, w: Written) -> None:
    sale = w.op.row
    if await ownership.try_stamp_message(account_id, w.fan, w.link, price_cents=sale.gross, context="fanvue_revenue"):
        await pn.announce_vault_history(account_id, w.fan)
    key = pn._NotifKey("sale", account_id, sale.order_id)
    sold_at = sale.occurred_at.isoformat() + "Z"
    if pn._should_announce(key, sold_at) and await pn._broadcast_purchase(account_id, {
            "notif_id": sale.order_id, "fan_id": w.fan, "message_id": w.link, "amount_cents": sale.gross,
            "created_at": sold_at, "name": None}):
        pn._remember(pn._ANNOUNCED_NOTIFS, key)
