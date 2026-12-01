#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import delete, select, update  # noqa: E402

import _send_kill_cell as kc  # noqa: E402
import accounts  # noqa: E402
import platforms  # noqa: E402
import saved_replies_api  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
from attribution import write_outbound_attribution  # noqa: E402
from db import of_writer  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Employee, Message, SavedReply  # noqa: E402
from side_effect_gate import send_refusal  # noqa: E402

AID, OTHER, FAID = kc.AID, "900839700124344888", "fansly_script_link_1"
EMP = 41
PLATFORM_OF = {FAID: "fansly"}
accounts.get_account = lambda aid: {"id": aid, "nickname": aid}
accounts.get_platform = lambda aid: PLATFORM_OF.get(aid, "onlyfans")
_fans = iter(range(74001, 75000))


async def _seed() -> dict[str, int]:
    async with get_session() as s:
        for aid in (AID, OTHER, FAID):
            s.add(Account(id=aid, nickname=aid))
        s.add(Employee(id=EMP, display_name="Chatter", is_active=True))
        if not (await s.execute(select(Employee.id).where(Employee.display_name == "Automation"))).first():
            s.add(Employee(display_name="Automation", is_active=False))
        await s.flush()
        rows = {
            "standalone": SavedReply(account_id=AID, text="hi", script_id=None),
            "option": SavedReply(account_id=AID, text="step", script_id="Promo", script_step=1),
            "fm": SavedReply(account_id=AID, text="fm", script_id="FM12", script_step=0),
            "foreign": SavedReply(account_id=OTHER, text="theirs", script_id=None),
            "fansly": SavedReply(account_id=FAID, text="fansly", script_id="Promo", script_step=1),
        }
        s.add_all(rows.values())
        await s.commit()
        return {k: r.id for k, r in rows.items()}


IDS = asyncio.run(_seed())
send_ops.install(kc.SYNC_URL)


def _stored(aid: str, fan: int) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return c.execute("SELECT message_id, price_cents, saved_reply_id, sent_by_employee_id FROM messages "
                         "WHERE account_id=? AND fan_id=?", (aid, fan)).fetchall()


async def _post(of, fan: int, aid: str = AID, op: str | None = None, **fields):
    headers = {"x-account-id": aid, "x-employee-id": str(EMP), **({"x-op-id": op} if op else {})}
    req = kc.request(headers)
    with kc.route(req, of):
        try:
            return 200, await server.send_message(req, fan, server.SendMessageBody(text="hi", **fields))
        except HTTPException as e:
            return e.status_code, e.detail


def _wire_bodies(http: kc.FakeHttp) -> list[dict]:
    return [body for method, _path, body in http.calls if method == "POST"]


class _NoSendsMixin:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send_message(self, chat_id, **fields):
        self.sent.append(fields)
        return {"id": 8_800_000 + len(self.sent), "text": fields["text"], "createdAt": "2026-12-01T10:00:00+00:00"}


async def case_own_script_is_stored_and_never_reaches_onlyfans():
    for key, price in (("option", 5), ("standalone", 0)):
        fan, http = next(_fans), kc.FakeHttp()
        fields = {"price": price, "media_files": [11]} if price else {}
        with kc.cells(on=False):
            status, body = await _post(kc.client(http), fan, saved_reply_id=IDS[key], **fields)
        assert status == 200 and body["id"] == http.accepts[0]["id"], (key, status, body)
        [wire] = _wire_bodies(http)
        assert not any("saved" in k.lower() for k in wire), (key, wire)
        assert _stored(AID, fan) == [(body["id"], price * 100, IDS[key], EMP)], (key, _stored(AID, fan))


async def case_foreign_missing_and_fm_scripts_store_null():
    for name, rid in (("another Creator's", IDS["foreign"]), ("missing", 999_999), ("FM-reserved", IDS["fm"]),
                      ("none", None)):
        fan, http = next(_fans), kc.FakeHttp()
        with kc.cells(on=False):
            status, body = await _post(kc.client(http), fan, saved_reply_id=rid)
        assert status == 200, (name, status, body)
        assert _stored(AID, fan) == [(body["id"], 0, None, EMP)], (name, _stored(AID, fan))


class _NoReads:
    async def execute(self, *_a, **_k):
        raise AssertionError("read")


async def case_linkable_reply_id_reads_nothing_for_none_or_non_positive():
    for rid in (None, 0, -1):
        assert await saved_replies_api.linkable_reply_id(_NoReads(), AID, rid) is None, rid
    async with of_writer.immediate() as conn:
        assert await saved_replies_api.linkable_reply_id(conn, AID, IDS["standalone"]) == IDS["standalone"]
        assert await saved_replies_api.linkable_reply_id(conn, OTHER, IDS["standalone"]) is None


async def case_a_bad_link_id_never_rejects_the_send_and_stores_null():
    for bad in ("bad", 1.5, True, 0, -1, str(IDS["standalone"])):
        fan, http = next(_fans), kc.FakeHttp()
        with kc.cells(on=False):
            status, body = await _post(kc.client(http), fan, saved_reply_id=bad)
        assert status == 200 and len(http.accepts) == 1, (bad, status, body)
        assert _stored(AID, fan) == [(body["id"], 0, None, EMP)], (bad, _stored(AID, fan))
    for raw in ('"bad"', "1.5", "true", "-1"):
        body = server.SendMessageBody.model_validate_json(f'{{"text": "hi", "saved_reply_id": {raw}}}')
        assert body.saved_reply_id is None, (raw, body.saved_reply_id)


async def case_raising_link_check_costs_neither_the_send_nor_the_credit():
    fan, http = next(_fans), kc.FakeHttp()

    async def broken(*_a, **_k):
        raise RuntimeError("script check down")

    with kc.cells(on=False), patch.object(saved_replies_api, "linkable_reply_id", broken):
        status, body = await _post(kc.client(http), fan, saved_reply_id=IDS["option"])
    assert status == 200 and len(http.accepts) == 1, (status, body)
    assert _stored(AID, fan) == [(body["id"], 0, None, EMP)], _stored(AID, fan)

    fan = next(_fans)
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=fan, message_id=fan, direction="out", sender_name="", body="hi",
                      media_ids="[]", media_count=0, price_cents=0, is_tip=False, is_unsent=False,
                      created_at=datetime(2026, 12, 1, 10)))
    with patch.object(saved_replies_api, "linkable_reply_id", broken):
        await write_outbound_attribution(account_id=AID, fan_id=fan, message_id=fan, sent_by_employee_id=EMP,
                                         body="hi", price_cents=0, created_at=datetime(2026, 12, 1, 10),
                                         saved_reply_id=IDS["option"])
    assert _stored(AID, fan) == [(fan, 0, None, EMP)], _stored(AID, fan)


async def case_pre_phase_digest_replays_when_resubmitted_with_the_link():
    fan, http = next(_fans), kc.FakeHttp()
    pre_phase = {"text": "hi", "locked_text": False, "price": 0.0, "media_files": [], "previews": [],
                 "is_forward": False, "reply_to_message_id": None, "tagged_users": [], "giphy_id": None,
                 "rf_guest": [], "rf_partner": []}
    seeded = {"id": 8_700_001, "text": "hi", "createdAt": "2026-12-01T09:00:00+00:00"}
    with kc.cells():
        await asyncio.to_thread(send_ops.dispatch, "onlyfans", AID, kc.op_of(fan, "legacy"), "composer", str(fan),
                                send_ops.digest(pre_phase), lambda: seeded)
        status, body = await _post(kc.client(http), fan, op="legacy", price=0, saved_reply_id=IDS["option"])
    assert status == 200 and body == seeded, (status, body)
    assert http.calls == [], http.calls
    assert _stored(AID, fan) == [], _stored(AID, fan)


async def case_same_op_without_then_with_the_link_replays_and_stamps_once():
    fan, http = next(_fans), kc.FakeHttp()
    with kc.cells():
        s1, first = await _post(kc.client(http), fan, op="mixed")
        s2, again = await _post(kc.client(http), fan, op="mixed", saved_reply_id=IDS["option"])
        s3, third = await _post(kc.client(http), fan, op="mixed", saved_reply_id=IDS["standalone"])
    assert s1 == s2 == s3 == 200 and first == again == third, (s1, s2, s3, first, again, third)
    assert len(http.calls) == 1, http.calls
    assert _stored(AID, fan) == [(first["id"], 0, None, EMP)], _stored(AID, fan)

    fan, http = next(_fans), kc.FakeHttp()
    with kc.cells():
        s1, first = await _post(kc.client(http), fan, op="linked", saved_reply_id=IDS["option"])
        s2, again = await _post(kc.client(http), fan, op="linked", saved_reply_id=IDS["standalone"])
    assert s1 == s2 == 200 and first == again and len(http.calls) == 1, (s1, s2, http.calls)
    assert _stored(AID, fan) == [(first["id"], 0, IDS["option"], EMP)], _stored(AID, fan)


async def case_fansly_branch_stamps_the_same():
    fan, shim = next(_fans), _NoSendsMixin()
    with kc.cells(on=False):
        status, body = await _post(shim, fan, aid=FAID, saved_reply_id=IDS["fansly"])
    assert status == 200, (status, body)
    [fields] = shim.sent
    assert "saved_reply_id" not in fields, fields
    assert _stored(FAID, fan) == [(body["id"], 0, IDS["fansly"], EMP)], _stored(FAID, fan)


def case_send_refusal_tolerates_the_link():
    payload = server.SendMessageBody(text="hi", saved_reply_id=3).model_dump()
    assert payload["saved_reply_id"] == 3
    for platform in (platforms.ONLYFANS, platforms.FANSLY):
        assert send_refusal(platform, payload) is None, platform


def case_native_schedule_body_drops_the_link_before_its_digest():
    body = server._ScheduleMessageBody(text="later", scheduled_date="2026-12-02T10:00:00+00:00", saved_reply_id=3)
    assert "saved_reply_id" not in body.model_dump(), body.model_dump()


async def case_stamp_rechecks_the_script_inside_the_write():
    real = of_writer.immediate
    for change in (delete(SavedReply), update(SavedReply).values(account_id=OTHER)):
        for echo_first in (False, True):
            async with get_session() as s:
                row = SavedReply(account_id=AID, text="doomed", script_id=None)
                s.add(row)
                await s.flush()
                rid = row.id
            entered: list[bool] = []

            @contextlib.asynccontextmanager
            async def change_then_lock(*a, **k):
                async with get_session() as s:
                    await s.execute(change.where(SavedReply.id == rid))
                async with real(*a, **k) as conn:
                    entered.append(True)
                    yield conn

            fan = next(_fans)
            with patch.object(of_writer, "immediate", change_then_lock):
                if echo_first:
                    async with get_session() as s:
                        s.add(Message(account_id=AID, fan_id=fan, message_id=fan, direction="out", sender_name="",
                                      body="hi", media_ids="[]", media_count=0, price_cents=0, is_tip=False,
                                      is_unsent=False, created_at=datetime(2026, 12, 1, 10)))
                    await write_outbound_attribution(account_id=AID, fan_id=fan, message_id=fan,
                                                     sent_by_employee_id=EMP, body="hi", price_cents=0,
                                                     created_at=datetime(2026, 12, 1, 10), saved_reply_id=rid)
                    msg_id = fan
                else:
                    http = kc.FakeHttp()
                    with kc.cells(on=False):
                        status, body = await _post(kc.client(http), fan, saved_reply_id=rid)
                    assert status == 200, (status, body)
                    msg_id = body["id"]
            assert entered, (change, echo_first)
            assert _stored(AID, fan) == [(msg_id, 0, None, EMP)], (change, echo_first, _stored(AID, fan))


def _paused(aid: str, fan: int) -> bool:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        row = c.execute("SELECT automation_paused_until FROM fans WHERE account_id=? AND fan_id=?", (aid, fan)).fetchone()
    return bool(row and row[0])


class _FaultyStamp:
    def __init__(self, conn, write_first: bool) -> None:
        self._conn, self._write_first, self.hits = conn, write_first, 0

    def __getattr__(self, name):
        return getattr(self._conn, name)

    async def execute(self, stmt, *a, **k):
        if getattr(stmt, "is_update", False) and "saved_reply_id" in str(stmt):
            self.hits += 1
            if self._write_first:
                await self._conn.execute(stmt, *a, **k)
            raise sqlite3.OperationalError("disk I/O error")
        return await self._conn.execute(stmt, *a, **k)


async def case_fault_in_the_link_write_keeps_row_credit_and_cooldown():
    real = of_writer.immediate
    for write_first in (False, True):
        for echo_first in (False, True):
            wrapped: list[_FaultyStamp] = []

            @contextlib.asynccontextmanager
            async def faulty(*a, **k):
                async with real(*a, **k) as conn:
                    w = _FaultyStamp(conn, write_first)
                    wrapped.append(w)
                    yield w

            fan, label = next(_fans), (write_first, echo_first)
            with patch.object(of_writer, "immediate", faulty):
                if echo_first:
                    async with get_session() as s:
                        s.add(Message(account_id=AID, fan_id=fan, message_id=fan, direction="out", sender_name="",
                                      body="hi", media_ids="[]", media_count=0, price_cents=0, is_tip=False,
                                      is_unsent=False, created_at=datetime(2026, 12, 1, 10)))
                    await write_outbound_attribution(account_id=AID, fan_id=fan, message_id=fan,
                                                     sent_by_employee_id=EMP, body="hi", price_cents=0,
                                                     created_at=datetime(2026, 12, 1, 10),
                                                     saved_reply_id=IDS["standalone"])
                    msg_id = fan
                else:
                    http = kc.FakeHttp()
                    with kc.cells(on=False):
                        status, body = await _post(kc.client(http), fan, saved_reply_id=IDS["standalone"])
                    assert status == 200 and len(http.accepts) == 1, (label, status, body)
                    msg_id = body["id"]
            assert sum(w.hits for w in wrapped) == 1, label
            assert _stored(AID, fan) == [(msg_id, 0, None, EMP)], (label, _stored(AID, fan))
            assert _paused(AID, fan), label


if __name__ == "__main__":
    _harness.run()
