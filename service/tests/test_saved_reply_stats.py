#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import delete, select, update  # noqa: E402

CELL_CHILD = bool(os.environ.get("STATS_CELL_CHILD"))
if CELL_CHILD:
    _placement = Path(tempfile.mkdtemp()) / "placement.json"
    _placement.write_text(json.dumps({
        "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-26T10:00:00Z", "by": "fleet.py",
        "min_cell_proto": 1,
        "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
                  "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"}},
        "accounts": {"onlyfans:1000001": "s02"}}))
    os.environ.update({"OI_CELL_MAP": str(_placement), "OI_CELL_ID": "s02", "OI_CELL_ROLE": "data",
                       "OI_ACCOUNTS": "onlyfans:1000001", "OI_EPOCH": "1"})

import _agency_fixtures as fx  # noqa: E402
import accounts  # noqa: E402
import employees  # noqa: E402
import event_transcode_decide as td  # noqa: E402
import permissions  # noqa: E402
import purchase_notifications  # noqa: E402
import transaction_ingest  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Message, SavedReply, Transaction  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
B = IDS["creator_b"]
if CELL_CHILD:
    import actor_token  # noqa: E402

    _keys = Path(tempfile.mkdtemp())
    _pub = actor_token.new_key(_keys)
    os.environ.update({"OI_CELL_ROLE": "control", "OI_CELL_ACTOR_KEY_FILE": str(_keys / "actor_ed25519.pem")})
    actor_token.configure("acme")
    _actor = actor_token.mint("chatter", IDS["chatter_a"], ggen=1)
    asyncio.run(employees.get_or_create_mirror_employee(
        IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#bbbbbb"))
    os.environ.pop("OI_CELL_ACTOR_KEY_FILE")
    os.environ.update({"OI_CELL_ROLE": "data", "OI_CELL_ACTOR_PUBKEY": _pub})
    OWNER_A = CHATTER_A = _harness.make_client()
    CHATTER_A.cookies.set("oi_actor", _actor)
    import agency_copy  # noqa: E402

    agency_copy._held = (time.time() + 3600, 1)
else:
    OWNER_A = fx.login_owner("agency_a_owner")
    CHATTER_A = fx.login_chatter("chatter_a")
PLATFORM: dict[str, str] = {}
accounts.get_platform = lambda aid: PLATFORM.get(aid, "onlyfans")
SENT = datetime(2026, 11, 20, 12, 0, 0)
_ids = iter(range(880_001, 990_000))


def _run(coro):
    return asyncio.run(coro)


async def _wipe() -> None:
    async with get_session() as s:
        for model in (Transaction, Message, SavedReply):
            await s.execute(delete(model).where(model.account_id.in_((A, B))))
        await s.commit()


async def _script(sent: int = 0, acc: str = A) -> int:
    async with get_session() as s:
        r = SavedReply(account_id=acc, text="hi", sent_count=sent)
        s.add(r)
        await s.commit()
        return r.id


async def _send(rid: int | None, price: int = 1000, acc: str = A, fan: int = 7, **cols) -> int:
    mid = next(_ids)
    async with get_session() as s:
        s.add(Message(account_id=acc, fan_id=fan, message_id=mid, direction=cols.pop("direction", "out"),
                      price_cents=price, created_at=cols.pop("created_at", SENT), saved_reply_id=rid, **cols))
        await s.commit()
    return mid


async def _tx(mid: int | None, kind: str = "ppv", status: str = "cleared", amount: int = 1000, fan: int = 7,
              at: datetime | None = None) -> None:
    async with get_session() as s:
        s.add(Transaction(account_id=A, fan_id=fan, kind=kind, message_id=mid, amount_cents=amount,
                          occurred_at=at or SENT + timedelta(minutes=5), status=status))
        await s.commit()


def _stats(client=OWNER_A, acc: str = A) -> dict[int, dict]:
    r = client.get(f"/admin/saved-replies/stats?account_id={acc}")
    assert r.status_code == 200, r.text
    rows = r.json()["stats"]
    assert [x["id"] for x in rows] == sorted(x["id"] for x in rows)
    return {x["id"]: x for x in rows}


def _one(rid: int) -> tuple[int, int, int, int]:
    x = _stats()[rid]
    return x["sends"], x["paid_sends"], x["buys"], x["revenue_cents"]


def case_shape_and_only_non_zero_rows():
    _run(_wipe())
    sent, idle = _run(_script(sent=3)), _run(_script())
    priced_only = _run(_script())
    _run(_send(priced_only))
    got = _stats()
    assert set(got) == {sent, priced_only}, got
    assert got[sent] == {"id": sent, "sends": 3, "paid_sends": 0, "buys": 0, "revenue_cents": 0}
    assert idle not in got
    assert all(type(v) is int for row in got.values() for v in row.values())


def case_buy_via_is_paid_purchased_at_or_a_ws_ppv_transaction_alone():
    _run(_wipe())
    rid = _run(_script(sent=3))
    _run(_send(rid, 1000, is_paid=True))
    _run(_send(rid, 1500, purchased_at=SENT + timedelta(hours=1)))
    ws = _run(_send(rid, 2500))
    _run(_tx(ws, amount=2500))
    assert _one(rid) == (3, 3, 3, 5000)


def case_a_tip_on_the_message_is_not_a_buy():
    _run(_wipe())
    rid = _run(_script(sent=1))
    mid = _run(_send(rid, 1000))
    _run(_tx(mid, kind="tip", amount=1000))
    assert _one(rid) == (1, 1, 0, 0)


def case_refund_and_chargeback_drop_out_pending_stays():
    _run(_wipe())
    rid = _run(_script(sent=4))
    for status in ("refunded", "chargedback", "refund_pending", "pending"):
        mid = _run(_send(rid, 1000, is_paid=True))
        _run(_tx(mid, kind="ppv_message", status=status))
    assert _one(rid) == (4, 4, 1, 1000)


def case_revenue_is_the_send_time_price_after_a_price_change():
    _run(_wipe())
    rid = _run(_script(sent=2))
    _run(_send(rid, 1000, is_paid=True))

    async def reprice() -> None:
        async with get_session() as s:
            await s.execute(update(SavedReply).where(SavedReply.id == rid).values(price_cents=9900))
            await s.commit()
    _run(reprice())
    _run(_send(rid, 9900, is_paid=True))
    assert _one(rid) == (2, 2, 2, 10900)


def case_free_sends_unsent_and_inbound_rows_are_not_paid_sends():
    _run(_wipe())
    rid = _run(_script(sent=4))
    _run(_send(rid, 0, is_paid=True))
    _run(_send(rid, 1000, is_paid=True, is_unsent=True))
    _run(_send(rid, 1000, is_paid=True, direction="in"))
    assert _one(rid) == (4, 0, 0, 0)


def case_a_priced_send_never_bought_answers_zero_not_null():
    _run(_wipe())
    rid = _run(_script(sent=1))
    _run(_send(rid, 3000))
    assert _one(rid) == (1, 1, 0, 0)


def case_links_of_a_missing_script_are_dropped():
    _run(_wipe())
    rid = _run(_script(sent=1))
    _run(_send(rid + 10_000, 1000, is_paid=True))
    assert set(_stats()) == {rid}


def case_another_agencys_creator_is_refused():
    _run(_wipe())
    _run(_script(sent=1, acc=B))
    r = OWNER_A.get(f"/admin/saved-replies/stats?account_id={B}")
    assert r.status_code == 403, r.text


def case_a_non_onlyfans_creator_answers_sends_only():
    _run(_wipe())
    rid = _run(_script(sent=2))
    paid_only = _run(_script())
    _run(_send(rid, 1000, is_paid=True))
    _run(_send(paid_only, 1000, is_paid=True))
    PLATFORM[A] = "fansly"
    try:
        assert _stats() == {rid: {"id": rid, "sends": 2, "paid_sends": 0, "buys": 0, "revenue_cents": 0}}
    finally:
        PLATFORM.pop(A)
    assert _one(rid) == (2, 1, 1, 1000)


def case_a_ws_ppv_counts_only_at_the_send_price_whatever_its_clock():
    frame = td.ppv_fields({"id": 4242, "fromUser": {"id": 7}, "price": 12}, SENT)
    assert frame is not None and frame["kind"] == "ppv" and frame["message_id"] == 4242
    _run(_wipe())
    rid = _run(_script(sent=5))
    other_price = _run(_send(rid, 1000))
    _run(_tx(other_price, amount=1200))
    post_kind = _run(_send(rid, 1000))
    _run(_tx(post_kind, kind="ppv_post"))
    for at in (SENT - timedelta(milliseconds=1), SENT - timedelta(seconds=5), SENT):
        _run(_tx(_run(_send(rid, 1000)), at=at))
    assert _one(rid) == (5, 5, 3, 3000)


def _ledger_row(pid: str, status: str, fan: int = 11, dollars: float = 18.0) -> dict:
    return {"amount": dollars, "vatAmount": 0, "net": round(dollars * 0.8, 2), "fee": round(dollars * 0.2, 2),
            "createdAt": "2026-11-20T12:09:00+00:00", "currency": "USD",
            "description": f'Payment for message from <a href="https://onlyfans.com/u{fan}">RED</a>',
            "status": status, "user": {"view": "t", "id": fan, "name": "x"}, "id": pid}


async def _flags(mid: int) -> tuple:
    async with get_session() as s:
        return (await s.execute(select(Message.is_paid, Message.purchased_at)
                                .where(Message.message_id == mid))).one()


def case_a_linked_ledger_ppv_message_is_a_buy_with_both_flags_unset():
    _run(_wipe())
    rid = _run(_script(sent=1))
    mid = _run(_send(rid, 1800, fan=11))
    assert _one(rid) == (1, 1, 0, 0)

    async def ledger() -> None:
        async with get_session() as s:
            tx = Transaction(account_id=A, fan_id=11, kind="ppv_message", amount_cents=1800,
                             occurred_at=SENT + timedelta(minutes=9), provider_transaction_id="ptx-stats-1")
            s.add(tx)
            await s.flush()
            assert await transaction_ingest._link_ppv_message(
                s, account_id=A, fan_id=11, amount_cents=1800, occurred_at=tx.occurred_at, tx=tx, stamp_paid=False)
            await s.commit()
    _run(ledger())
    assert not any(_run(_flags(mid)))
    assert _one(rid) == (1, 1, 1, 1800)
    assert _run(purchase_notifications._flip_paid(A, 11, mid))
    assert _one(rid) == (1, 1, 1, 1800)


def case_real_ledger_ingest_moves_a_buy_in_and_its_chargeback_out():
    _run(_wipe())
    rid = _run(_script(sent=1))
    mid = _run(_send(rid, 1800, fan=11))
    assert _one(rid) == (1, 1, 0, 0)
    assert _run(transaction_ingest.write_page(A, [_ledger_row("ptx-stats-2", "done")])) == (1, 0)
    assert _one(rid) == (1, 1, 1, 1800)
    assert _run(transaction_ingest.write_page(A, [_ledger_row("ptx-stats-2", "undo")])) == (0, 1)

    async def linked() -> tuple:
        async with get_session() as s:
            return (await s.execute(select(Transaction.message_id, Transaction.status)
                                    .where(Transaction.provider_transaction_id == "ptx-stats-2"))).one()
    assert _run(linked()) == (mid, "chargedback")
    assert _one(rid) == (1, 1, 0, 0)


def case_ws_and_ledger_on_different_bubbles_count_once():
    _run(_wipe())
    rid = _run(_script(sent=2))
    ws = _run(_send(rid, 1800, fan=11, is_paid=True))
    _run(_send(rid, 1800, fan=11, created_at=SENT + timedelta(minutes=1)))
    _run(_tx(ws, amount=1800, fan=11))
    _run(transaction_ingest.write_page(A, [_ledger_row("ptx-duplicate", "pending")]))
    assert _one(rid) == (2, 2, 1, 1800), _one(rid)


def case_same_price_ws_buy_stays_and_the_other_bubble_waits_for_its_own_ledger_row():
    _run(_wipe())
    ws_script, ledger_script = _run(_script(sent=1)), _run(_script(sent=1))
    ws = _run(_send(ws_script, 1800, fan=11))
    _run(_send(ledger_script, 1800, fan=11, created_at=SENT + timedelta(minutes=1)))
    _run(_tx(ws, amount=1800, fan=11))
    assert _one(ws_script) == (1, 1, 1, 1800)
    assert _run(transaction_ingest.write_page(A, [_ledger_row("ptx-second-buy", "done")])) == (1, 0)
    assert _one(ws_script) == (1, 1, 1, 1800)
    assert _one(ledger_script) == (1, 1, 0, 0)
    first = {**_ledger_row("ptx-first-buy", "done"), "createdAt": "2026-11-20T12:05:00+00:00"}
    assert _run(transaction_ingest.write_page(A, [first])) == (1, 0)
    assert _one(ws_script) == (1, 1, 1, 1800)
    assert _one(ledger_script) == (1, 1, 1, 1800)


def case_unlinked_ledger_chargeback_cancels_ws_buy():
    _run(_wipe())
    rid = _run(_script(sent=1))
    ws = _run(_send(rid, 1800, fan=11, is_paid=True))
    _run(_tx(ws, amount=1800, fan=11))
    _run(transaction_ingest.write_page(A, [_ledger_row("ptx-reversal", "undo")]))
    assert _one(rid) == (1, 1, 0, 0), _one(rid)


def _ledger_at(pid: str, status: str, fan: int, seconds: int) -> dict:
    return {**_ledger_row(pid, status, fan=fan),
            "createdAt": (SENT + timedelta(seconds=seconds)).isoformat() + "+00:00"}


async def _ledger_links(pids: list[str]) -> list[int | None]:
    async with get_session() as s:
        got = dict((await s.execute(select(Transaction.provider_transaction_id, Transaction.message_id)
                                    .where(Transaction.provider_transaction_id.in_(pids)))).all())
    return [got[p] for p in pids]


def case_ws_buy_keeps_its_script_when_the_ledger_links_a_regular_bubble():
    _run(_wipe())
    rid = _run(_script(sent=1))
    ws = _run(_send(rid, 1800, fan=11, is_paid=True))
    regular = _run(_send(None, 1800, fan=11, created_at=SENT + timedelta(minutes=1)))
    _run(_tx(ws, amount=1800, fan=11, at=SENT + timedelta(seconds=300)))
    _run(transaction_ingest.write_page(A, [_ledger_at("ptx-regular", "pending", 11, 540)]))
    assert _run(_ledger_links(["ptx-regular"])) == [regular]
    assert _one(rid) == (1, 1, 1, 1800), _one(rid)


def case_two_ledger_chargebacks_cancel_both_ws_buys():
    _run(_wipe())
    first, second = _run(_script(sent=1)), _run(_script(sent=1))
    a = _run(_send(first, 1800, fan=22, is_paid=True))
    b = _run(_send(second, 1800, fan=22, is_paid=True))
    _run(_tx(a, amount=1800, fan=22, at=SENT + timedelta(seconds=300)))
    _run(_tx(b, amount=1800, fan=22, at=SENT + timedelta(seconds=420)))
    _run(transaction_ingest.write_page(A, [_ledger_at("ptx-undo-a", "undo", 22, 180),
                                           _ledger_at("ptx-undo-b", "undo", 22, 330)]))
    assert (_one(first), _one(second)) == ((1, 1, 0, 0), (1, 1, 0, 0)), (_one(first), _one(second))


def case_two_ws_buys_and_their_two_linked_ledger_rows_count_twice():
    _run(_wipe())
    rid = _run(_script(sent=4))
    a, b = _run(_send(rid, 1800, fan=33, is_paid=True)), _run(_send(rid, 1800, fan=33, is_paid=True))
    later = SENT + timedelta(minutes=1)
    c = _run(_send(rid, 1800, fan=33, is_paid=True, created_at=later))
    d = _run(_send(rid, 1800, fan=33, created_at=later))
    _run(_tx(a, amount=1800, fan=33, at=SENT + timedelta(seconds=300)))
    _run(_tx(b, amount=1800, fan=33, at=SENT + timedelta(seconds=360)))
    _run(transaction_ingest.write_page(A, [_ledger_at("ptx-dup-a", "pending", 33, 310),
                                           _ledger_at("ptx-dup-b", "pending", 33, 320)]))
    assert sorted(_run(_ledger_links(["ptx-dup-a", "ptx-dup-b"]))) == sorted([c, d])
    assert _one(rid) == (4, 4, 2, 3600), _one(rid)


async def _links(mids: list[int]) -> list:
    async with get_session() as s:
        return list((await s.execute(select(Message.saved_reply_id).where(
            Message.account_id == A, Message.message_id.in_(mids)))).scalars())


def _bought(rid: int, acc: str = A) -> list[int]:
    return [_run(_send(rid, 1000, acc=acc, is_paid=True)) for _ in range(2)]


def case_delete_one_unlinks_and_a_reused_id_reads_zero():
    _run(_wipe())
    keep = _run(_script(sent=1))
    kept = _bought(keep)
    rid = _run(_script(sent=1))
    mids = _bought(rid)
    other = _bought(rid, acc=B)
    assert OWNER_A.delete(f"/admin/saved-replies/{rid}").status_code == 200
    assert _run(_links(mids)) == [None, None]
    assert rid not in _stats()
    assert _run(_script()) == rid
    assert rid not in _stats()
    assert _run(_links(kept)) == [keep, keep] and _one(keep) == (1, 2, 2, 2000)

    async def b_links() -> list:
        async with get_session() as s:
            return list((await s.execute(select(Message.saved_reply_id).where(
                Message.account_id == B, Message.message_id.in_(other)))).scalars())
    assert _run(b_links()) == [rid, rid]


def case_batch_delete_unlinks_every_deleted_script():
    _run(_wipe())
    keep = _run(_script(sent=1))
    kept = _bought(keep)
    gone = [_run(_script(sent=1)) for _ in range(3)]
    fakes = list(range(10_000_000, 10_000_000 + 20_000 - len(gone)))
    mids = [m for rid in gone for m in _bought(rid)] + _bought(fakes[-1])
    r = OWNER_A.post(f"/admin/saved-replies/delete?account_id={A}", json={"ids": gone + fakes})
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": 3}, r.json()
    assert _run(_links(mids)) == [None] * len(mids), _run(_links(mids))
    assert not set(gone) & set(_stats()), (gone, _stats())
    fresh = _run(_script())
    assert fresh in gone, (fresh, gone)
    assert fresh not in _stats()
    assert _run(_links(kept)) == [keep, keep]


def case_bulk_import_sequence_replace_unlinks_the_replaced_scripts():
    _run(_wipe())

    def seq(text: str) -> dict:
        return {"sequences": [{"name": "Stats R", "order": 1, "steps": [
            {"step": "1", "name": "s1", "text": f"{text} 1"}, {"step": "2", "name": "s2", "text": f"{text} 2"}]}]}
    assert OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json=seq("old")).status_code == 200

    async def seq_ids() -> list[int]:
        async with get_session() as s:
            return list((await s.execute(select(SavedReply.id).where(
                SavedReply.account_id == A, SavedReply.script_id == "Stats R").order_by(SavedReply.id))).scalars())
    old = _run(seq_ids())
    mids = [m for rid in old for m in _bought(rid)]
    assert {rid for rid in old} <= set(_stats())
    r = OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json={**seq("new"), "mode": "replace"})
    assert r.status_code == 200, r.text
    assert r.json()["steps"]["deleted"] == 2 and r.json()["sequences"]["replaced"] == 1, r.json()
    assert _run(_links(mids)) == [None] * len(mids)
    new = _run(seq_ids())
    assert len(new) == 2 and set(new) & set(old), (old, new)
    assert not set(old) & set(_stats())


def _racing(module, before) -> None:
    real = module.unlink_script_links

    async def racing(s, account_id, ids):
        await before(s)
        await real(s, account_id, ids)
    module.unlink_script_links = racing
    return real


async def _row(rid: int) -> tuple | None:
    async with get_session() as s:
        return (await s.execute(select(SavedReply.account_id, SavedReply.script_id)
                                .where(SavedReply.id == rid))).first()


async def _b_links(mids: list[int]) -> list:
    async with get_session() as s:
        return list((await s.execute(select(Message.saved_reply_id).where(
            Message.account_id == B, Message.message_id.in_(mids)))).scalars())


def case_single_delete_never_deletes_the_id_once_another_creator_holds_it():
    import script_links
    _run(_wipe())
    rid = _run(_script(sent=1))
    b_mids = _bought(rid, acc=B)

    async def handed_to_b(s) -> None:
        await s.execute(update(SavedReply).where(SavedReply.id == rid).values(account_id=B))
    real = _racing(script_links, handed_to_b)
    try:
        r = OWNER_A.delete(f"/admin/saved-replies/{rid}")
    finally:
        script_links.unlink_script_links = real
    assert r.status_code == 404, r.text
    assert _run(_row(rid)) is not None
    assert _run(_b_links(b_mids)) == [rid, rid]


def case_bulk_replace_deletes_only_rows_still_in_the_sequence_and_creator():
    import script_links
    _run(_wipe())
    body = {"sequences": [{"name": "Stats M", "order": 1, "steps": [
        {"step": "1", "name": "s1", "text": "m 1"}, {"step": "2", "name": "s2", "text": "m 2"},
        {"step": "3", "name": "s3", "text": "m 3"}]}]}
    assert OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json=body).status_code == 200

    async def seq_ids() -> list[int]:
        async with get_session() as s:
            return list((await s.execute(select(SavedReply.id).where(
                SavedReply.account_id == A, SavedReply.script_id == "Stats M").order_by(SavedReply.id))).scalars())
    moved, reused, _ = _run(seq_ids())
    b_mids = _bought(reused, acc=B)

    async def raced(s) -> None:
        await s.execute(update(SavedReply).where(SavedReply.id == moved).values(script_id="Elsewhere"))
        await s.execute(update(SavedReply).where(SavedReply.id == reused).values(account_id=B))
    real = _racing(script_links, raced)
    try:
        r = OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json={**body, "mode": "replace"})
    finally:
        script_links.unlink_script_links = real
    assert r.status_code == 200, r.text
    assert r.json()["steps"]["deleted"] == 1, r.json()
    assert tuple(_run(_row(moved))) == (A, "Elsewhere")
    assert tuple(_run(_row(reused))) == (B, "Stats M")
    assert _run(_b_links(b_mids)) == [reused, reused]


def _bulk_trace(body: dict) -> list[str]:
    import scripts_import_api
    from db.engine import engine
    from sqlalchemy import event
    trace: list[str] = []
    parse, text = scripts_import_api._parse_sequence, scripts_import_api.of_text

    def sql(_conn, _cur, statement, *_a) -> None:
        if statement.strip().upper().startswith("BEGIN IMMEDIATE"):
            trace.append("lock")
    scripts_import_api._parse_sequence = lambda q: (trace.append("parse"), parse(q))[1]
    scripts_import_api.of_text = lambda raw: (trace.append("parse"), text(raw))[1]
    event.listen(engine.sync_engine, "before_cursor_execute", sql)
    try:
        r = OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json=body)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", sql)
        scripts_import_api._parse_sequence, scripts_import_api.of_text = parse, text
    assert r.status_code == 200, r.text
    return trace


def case_bulk_import_parses_outside_the_write_lock_and_skip_takes_none():
    _run(_wipe())
    body = {"sequences": [{"name": "Stats L", "order": 1, "steps": [{"step": "1", "name": "s1", "text": "l 1"}]}],
            "tags": [{"name": "lt", "scripts": [{"name": "t1", "text": "lt 1"}]}]}
    assert "lock" not in _bulk_trace(body)
    assert "lock" not in _bulk_trace(body)
    trace = _bulk_trace({**body, "mode": "replace"})
    assert trace.count("lock") == 1 and "parse" in trace[:trace.index("lock")], trace
    assert "parse" not in trace[trace.index("lock"):], trace


def _role_matrix() -> None:
    _run(_wipe())
    _run(_script(sent=1))
    emp = _run(employees.get_or_create_mirror_employee(
        IDS["chatter_a"], IDS["agency_a_owner"], display_name="chatter_a", color="#bbbbbb"))
    url = f"/admin/saved-replies/stats?account_id={A}"

    def put_roles(body: dict) -> None:
        if CELL_CHILD:
            fx.store_blob(IDS["agency_a_owner"], "roles", body)
            return
        r = OWNER_A.put("/admin/settings/roles", json=body)
        assert r.status_code == 200, r.text
    try:
        for pages, want in (({"/dashboard": True}, 403), ({"/messages-pro": True}, 200),
                            ({"/growth/scripts": True}, 200)):
            put_roles({"enforce": True, "assignments": {str(emp): "r"},
                       "roles": [{"id": "r", "name": "Fixture", "description": "", "permissions": pages,
                                  "scope": "all"}]})
            r = CHATTER_A.get(url)
            assert r.status_code == want, (CELL_CHILD, pages, r.status_code, r.text)
    finally:
        put_roles({"enforce": False})


def case_the_read_is_messages_pros_and_scripts_with_cells_off():
    assert permissions.route_pages("/admin/saved-replies/stats", "GET") == ("/messages-pro", "/growth/scripts")
    assert not permissions.cells()
    _role_matrix()


def case_the_same_roles_hold_through_the_cell_fence():
    r = subprocess.run(["nice", "-n", "10", sys.executable, __file__], env={**os.environ, "STATS_CELL_CHILD": "1"},
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "[ok] cell fence" in r.stdout, (r.stdout[-3000:], r.stderr[-3000:])


if CELL_CHILD:
    import cell_mode  # noqa: E402
    import server  # noqa: E402
    assert permissions.cells()
    assert any(d.dependency is cell_mode.route_guard for d in server.app.router.dependencies)
    _role_matrix()
    print("[ok] cell fence")
    sys.exit(0)

_harness.run()
