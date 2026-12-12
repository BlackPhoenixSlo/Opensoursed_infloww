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
import script_links  # noqa: E402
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


async def _step(name: str, step: int, title: str, price: int = 0, acc: str = A) -> int:
    async with get_session() as s:
        r = SavedReply(account_id=acc, text=title, title=title, script_id=name, script_step=step, price_cents=price)
        s.add(r)
        await s.commit()
        return r.id


def _fan_sent(fan: int = 7, client=OWNER_A, acc: str = A) -> list[dict]:
    r = client.get(f"/admin/saved-replies/fan-sent?account_id={acc}&fan_id={fan}")
    assert r.status_code == 200, r.text
    return r.json()["list"]


def case_fan_sent_collapses_per_script_newest_first_with_bought_state():
    _run(_wipe())
    opener = _run(_step("Seq F", 1, "opener"))
    ppv = _run(_step("Seq F", 2, "ppv", 1500))
    unsold = _run(_step("Seq F", 3, "unsold", 2000))
    loose = _run(_script())
    _run(_send(opener, 0, created_at=SENT))
    _run(_send(opener, 0, created_at=SENT + timedelta(hours=1)))
    _run(_send(ppv, 1500, created_at=SENT + timedelta(hours=2)))
    _run(_send(ppv, 1500, created_at=SENT + timedelta(hours=3), is_paid=True))
    _run(_send(unsold, 2000, created_at=SENT + timedelta(hours=4)))
    _run(_send(loose, 0, created_at=SENT + timedelta(hours=5)))
    got = _fan_sent()
    assert [x["id"] for x in got] == [unsold, ppv, opener], got
    by = {x["id"]: x for x in got}
    assert by[opener] == {"id": opener, "script_id": "Seq F", "script_step": 1, "title": "opener",
                          "last_sent_at": "2026-11-20T13:00:00Z", "sends": 2, "price_cents": 0, "bought": None, "bought_cents": None,
                          "match": "link"}
    assert (by[ppv]["sends"], by[ppv]["price_cents"], by[ppv]["bought"]) == (2, 1500, True)
    assert by[unsold]["bought"] is False


def case_fan_sent_is_scoped_to_the_fan_and_skips_unsent_inbound_and_foreign_links():
    _run(_wipe())
    rid = _run(_step("Seq G", 1, "g1", 1000))
    b_rid = _run(_step("Seq G", 1, "b1", 1000, acc=B))
    _run(_send(rid, 1000, fan=8, is_paid=True))
    _run(_send(rid, 1000, is_unsent=True))
    _run(_send(rid, 1000, direction="in"))
    _run(_send(b_rid, 1000))
    _run(_send(rid + 10_000, 1000))
    standalone = _run(_step_text(None, None, "a standalone saved reply"))
    _run(_send(standalone, 0))
    assert _fan_sent() == []
    assert [x["id"] for x in _fan_sent(fan=8)] == [rid]


def case_fan_sent_ws_buy_counts_and_a_ledger_chargeback_cancels_it():
    _run(_wipe())
    rid = _run(_step("Seq H", 2, "h2", 1800))
    ws = _run(_send(rid, 1800, fan=11, is_paid=True))
    _run(_tx(ws, amount=1800, fan=11))
    assert _fan_sent(fan=11)[0]["bought"] is True
    _run(transaction_ingest.write_page(A, [_ledger_row("ptx-fan-sent", "undo", fan=12)]))
    assert _fan_sent(fan=11)[0]["bought"] is True
    _run(transaction_ingest.write_page(A, [_ledger_row("ptx-fan-sent-11", "undo")]))
    assert _fan_sent(fan=11)[0]["bought"] is False


def case_fan_sent_on_a_platform_without_purchase_linkage_answers_null_bought():
    _run(_wipe())
    rid = _run(_step("Seq I", 1, "i1", 1000))
    _run(_send(rid, 1000, is_paid=True))
    PLATFORM[A] = "fansly"
    try:
        assert [(x["id"], x["bought"]) for x in _fan_sent()] == [(rid, None)]
    finally:
        PLATFORM.pop(A)


async def _step_text(name: str | None, step: int | None, text: str, price: int = 1500) -> int:
    async with get_session() as s:
        r = SavedReply(account_id=A, text=text, title=text[:10], script_id=name, script_step=step, price_cents=price)
        s.add(r)
        await s.commit()
        return r.id


def _plain_send(body: str, price: int = 1500, hours: int = 0, **cols) -> int:
    return _run(_send(None, price, body=body, created_at=SENT + timedelta(hours=hours), **cols))


def case_fan_sent_matches_unlinked_sends_by_normalized_text():
    _run(_wipe())
    rid = _run(_step_text("Seq T", 2, "<p>Hey babe, look what I made &amp; just for you</p>"))
    loose = _run(_step_text(None, None, "a loose script that is long enough"))
    _plain_send("<p>hey  babe, look what<br>i made & just for YOU </p>", is_paid=True)
    _plain_send("Hey babe, look what I made & just for you!!", hours=1)
    _plain_send("a loose script that is long enough", hours=2)
    got = _fan_sent()
    assert [(x["id"], x["match"], x["sends"], x["bought"], x["script_id"]) for x in got] == [
        (rid, "text", 1, True, "Seq T")], got
    assert loose not in {x["id"] for x in got}


def case_fan_sent_stamp_wins_and_short_text_is_ignored():
    _run(_wipe())
    rid = _run(_step_text("Seq S", 1, "this is the opener of seq s"))
    other = _run(_step_text("Seq S", 2, "this is the second of seq s"))
    short = _run(_step_text("Seq S", 3, "hi babe"))
    _run(_send(rid, 0, body="this is the second of seq s", created_at=SENT))
    _plain_send("hi babe", 0, hours=1)
    got = _fan_sent()
    assert [(x["id"], x["match"]) for x in got] == [(rid, "link")], got
    assert other not in {x["id"] for x in got} and short not in {x["id"] for x in got}
    _plain_send("this is the opener of seq s", hours=2)
    got = _fan_sent()
    assert [(x["id"], x["match"], x["sends"]) for x in got] == [(rid, "link", 2)], got


def case_fan_sent_ignores_shared_text_even_with_a_recent_sequence_send():
    _run(_wipe())
    shared = "same words in two scripts here"
    _run(_step_text("Seq A", 1, shared))
    _run(_step_text("Seq B", 1, shared))
    b2 = _run(_step_text("Seq B", 2, "only sequence b says this"))
    _plain_send(shared, is_paid=True)
    assert _fan_sent() == []
    _run(_send(b2, 0, created_at=SENT + timedelta(hours=1)))
    assert [x["id"] for x in _fan_sent()] == [b2]


def case_fan_sent_ignores_shared_text_within_a_sequence_and_plain_entity_spellings():
    _run(_wipe())
    shared = "same words in two steps here"
    _run(_step_text("Seq A", 1, shared))
    _run(_step_text("Seq A", 2, shared))
    copyright = _run(_step_text("Seq A", 3, "<p>Example copyright &copy; 2026</p>"))
    literal = _run(_step_text("Seq A", 4, "Example copyright &copy 2026"))
    _plain_send(shared)
    _plain_send("Example copyright &copy 2026")
    assert [x["id"] for x in _fan_sent()] == [literal]
    _plain_send("Example copyright © 2026", hours=1)
    assert [x["id"] for x in _fan_sent()] == [copyright, literal]


def case_replace_unlinks_sends_and_only_unchanged_text_is_rediscovered():
    _run(_wipe())
    unchanged = "the main variant stays the same"
    original = "the other variant will change"

    def body(second: str) -> dict:
        return {"sequences": [{"name": "Stats V", "order": 1, "steps": [
            {"step": "2", "name": "v", "text": unchanged, "price": 15}, {"step": "2.1", "name": "v1", "text": second}]}]}

    async def ids() -> dict[str, int]:
        async with get_session() as s:
            return dict((await s.execute(select(SavedReply.text, SavedReply.id).where(
                SavedReply.account_id == A, SavedReply.script_id == "Stats V"))).all())

    url = f"/admin/saved-replies/bulk?account_id={A}"
    assert OWNER_A.post(url, json=body(original)).status_code == 200
    old = _run(ids())
    _run(_step_text("Other sequence", 1, original, 4500))
    mids = [_run(_send(old[caption], 1500, body=caption, is_paid=True)) for caption in (unchanged, original)]
    r = OWNER_A.post(url, json={**body("the other variant has new text"), "mode": "replace"})
    assert r.status_code == 200 and r.json()["steps"]["deleted"] == 2, r.text
    assert _run(_links(mids)) == [None, None]
    assert _stats() == {}
    assert [(x["id"], x["match"], x["bought"]) for x in _fan_sent()] == [
        (_run(ids())[unchanged], "text", True)]


def case_fan_sent_uses_price_to_disambiguate_shared_text():
    _run(_wipe())
    caption = "same caption at two different prices"
    rid = _run(_step_text("Seq A", 1, caption))
    _run(_step_text("Seq B", 1, caption, 4500))
    _plain_send(caption, is_paid=True)
    assert [(x["id"], x["bought_cents"]) for x in _fan_sent()] == [(rid, 1500)]


def case_fan_sent_reads_one_snapshot_across_replace():
    import sqlite3
    from sqlalchemy import event as sa_event
    from db.engine import engine

    _run(_wipe())
    caption = "same caption before and after replace"
    rid = _run(_step_text("Seq A", 1, caption))
    mid = _run(_send(rid, 1500, body=caption))
    fired = False
    db_path = engine.url.database
    now_str = SENT.strftime("%Y-%m-%d %H:%M:%S")

    def replace_after_first_messages_read(_conn, _cursor, statement, *_a):
        nonlocal fired
        if fired or "FROM messages" not in statement or not statement.lstrip().upper().startswith("SELECT"):
            return
        fired = True
        raw = sqlite3.connect(db_path, timeout=5.0)
        try:
            raw.execute("UPDATE messages SET saved_reply_id = NULL WHERE account_id = ? AND saved_reply_id = ?", (A, rid))
            raw.execute("DELETE FROM saved_replies WHERE id = ?", (rid,))
            raw.execute(
                "INSERT INTO saved_replies (id, account_id, text, price_cents, locked_text, media_json, "
                "tagged_users_json, previews_json, script_id, script_step, sent_count, created_at, updated_at) "
                "VALUES (?, ?, ?, 1500, 0, '[]', '[]', '[]', 'Seq A', 1, 0, ?, ?)",
                (rid + 1, A, caption, now_str, now_str),
            )
            raw.execute(
                "INSERT INTO transactions (account_id, fan_id, kind, message_id, amount_cents, currency, "
                "occurred_at, ingested_at, status, source) VALUES (?, 7, 'ppv', ?, 1500, 'USD', ?, ?, 'cleared', 'ws')",
                (A, mid, now_str, now_str),
            )
            raw.commit()
        finally:
            raw.close()

    sa_event.listen(engine.sync_engine, "after_cursor_execute", replace_after_first_messages_read)
    try:
        got = _fan_sent()
    finally:
        sa_event.remove(engine.sync_engine, "after_cursor_execute", replace_after_first_messages_read)
    assert fired, "expected after_cursor_execute hook to run on fan_sent's first FROM messages SELECT"
    assert [(x["id"], x["match"], x["sends"], x["bought"]) for x in got] == [
        (rid, "link", 1, False)], got
    assert [(x["id"], x["match"], x["sends"], x["bought"]) for x in _fan_sent()] == [
        (rid + 1, "text", 1, True)]


def case_fan_sent_bought_shows_the_bought_sends_price_not_a_later_free_resend():
    _run(_wipe())
    rid = _run(_step("Seq P", 1, "p1", 1500))
    _run(_send(rid, 1500, is_paid=True, created_at=SENT))
    _run(_send(rid, 0, created_at=SENT + timedelta(hours=1)))
    [row] = _fan_sent()
    assert (row["bought"], row["bought_cents"], row["price_cents"], row["sends"]) == (True, 1500, 0, 2), row


def case_fan_sent_text_index_sees_every_edit_even_behind_a_future_dated_import():
    _run(_wipe())
    rid = _run(_step_text("Edited", 1, "original sentence long enough"))
    r = OWNER_A.post(f"/admin/saved-replies/bulk?account_id={A}", json={"sequences": [{
        "name": "Future", "order": 1, "modified_on": "2099-01-01",
        "steps": [{"step": "1", "name": "future", "text": "future sentence long enough"}]}]})
    assert r.status_code == 200, r.text
    _plain_send("original sentence long enough")
    assert [x["id"] for x in _fan_sent()] == [rid]
    r = OWNER_A.put(f"/admin/saved-replies/{rid}",
                    json={"text": "edited sentence long enough", "price": 15, "script_id": "Edited", "script_step": 1})
    assert r.status_code == 200, r.text
    assert _fan_sent() == []
    _plain_send("edited sentence long enough", hours=1)
    assert [x["id"] for x in _fan_sent()] == [rid]

    async def silent_edit() -> None:
        async with get_session() as s:
            await s.execute(update(SavedReply).where(SavedReply.id == rid).values(text="quiet sentence long enough"))
            await s.commit()
    _run(silent_edit())
    _plain_send("quiet sentence long enough", hours=2)
    assert [(x["id"], x["sends"]) for x in _fan_sent()] == [(rid, 1)], _fan_sent()


async def _bulk_sends(rows: list[dict]) -> None:
    async with get_session() as s:
        for r in rows:
            s.add(Message(account_id=A, fan_id=7, message_id=next(_ids), direction="out", **r))
        await s.commit()


def case_fan_sent_counts_every_stamped_send_and_a_long_unlinked_history():
    _run(_wipe())
    old = _run(_step("Seq O", 1, "old step", 1000))
    busy = _run(_step("Seq O", 2, "busy step"))
    texted = _run(_step_text("Seq O", 3, "an old text matched step", price=0))
    _run(_bulk_sends([{"saved_reply_id": old, "price_cents": 1000, "is_paid": True, "created_at": SENT}]))
    _run(_bulk_sends([{"body": "an old text matched step", "price_cents": 0, "created_at": SENT}]))
    _run(_bulk_sends([{"saved_reply_id": busy, "price_cents": 0, "created_at": SENT + timedelta(minutes=i + 1)}
                      for i in range(250)]))
    _run(_bulk_sends([{"body": f"chatter line {i}", "price_cents": 0, "created_at": SENT + timedelta(minutes=i + 1)}
                      for i in range(2100)]))
    got = {x["id"]: x for x in _fan_sent()}
    assert got[busy]["sends"] == 250 and got[old]["bought"] is True, got
    assert texted in got, got


def case_fan_sent_refuses_another_agencys_creator():
    r = OWNER_A.get(f"/admin/saved-replies/fan-sent?account_id={B}&fan_id=7")
    assert r.status_code == 403, r.text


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
    urls = (f"/admin/saved-replies/stats?account_id={A}", f"/admin/saved-replies/fan-sent?account_id={A}&fan_id=7")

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
            for url in urls:
                r = CHATTER_A.get(url)
                assert r.status_code == want, (CELL_CHILD, pages, url, r.status_code, r.text)
    finally:
        put_roles({"enforce": False})


def case_the_read_is_messages_pros_and_scripts_with_cells_off():
    assert permissions.route_pages("/admin/saved-replies/stats", "GET") == ("/messages-pro", "/growth/scripts")
    assert permissions.route_pages("/admin/saved-replies/fan-sent", "GET") == ("/messages-pro", "/growth/scripts")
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

if __name__ == "__main__":
    _harness.run()
