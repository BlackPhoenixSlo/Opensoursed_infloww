#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import Mock, patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fansly"))

from requests import Response  # noqa: E402
from sqlalchemy import select  # noqa: E402
from websockets.datastructures import Headers  # noqa: E402
from websockets.exceptions import ConnectionClosedError, InvalidStatus  # noqa: E402
from websockets.http11 import Response as UpgradeResponse  # noqa: E402

import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import event_transcoder as et  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message, Transaction  # noqa: E402
from fansly_client import FanslyAPIError  # noqa: E402
from fansly_ws import FanslyWebSocket  # noqa: E402
from of_ws import SessionDead  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fansly_ws_pump_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

_AID = "700237824869654528"
_FAN = "500251712226222080"
_MID = "900544249226047488"



_dispatched: list[tuple] = []


async def _fake_on_inbound_message(account_id, fan_id, message_id):
    _dispatched.append((account_id, fan_id, message_id))


webhook_dispatch.on_inbound_message = _fake_on_inbound_message  # type: ignore[assignment]



_INBOUND = {"type": 1, "message": {
    "type": 1, "senderId": _FAN,
    "groupId": "900544249083420672", "id": _MID,
    "correlationId": "900544249037303808",
    "attachments": [],
    "interactions": [{"groupId": "900544249083420672", "userId": _AID,
                      "readAt": 0, "deliveredAt": 0, "messageId": _MID}],
    "createdAt": 1788288661.818, "embeds": [], "content": "hey there"}}

_ECHO = {"type": 1, "message": {
    "type": 1, "attachments": [], "content": "our reply",
    "groupId": "900544249083420672", "senderId": _AID, "inReplyTo": "",
    "interactions": [], "id": "900528581705445378",
    "createdAt": 1788284926.39, "embeds": []}}


class _FakeSession:
    token = "SECRET-TOKEN"
    user_agent = "Mozilla/5.0 (captured)"
    account_id = _AID


class _FakeClient:
    session = _FakeSession()
    account_id = _AID
    user_agent = _FakeSession.user_agent
    proxy_url = None


def _wire(service_id: int, event: dict) -> dict:
    return {"t": 10000,
            "d": json.dumps({"serviceId": service_id,
                             "event": json.dumps(event)})}


async def _seed_account(aid: str = _AID, platform: str | None = "fansly") -> None:
    meta = {"id": aid, "nickname": aid}
    if platform:
        meta["platform"] = platform
    account_registry.save_meta(aid, meta)
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _money(aid: str, fan: int) -> tuple[int, int]:
    async with get_session() as s:
        txs = (await s.execute(select(Transaction.id).where(
            Transaction.account_id == aid, Transaction.fan_id == fan))).scalars().all()
        row = await s.get(Fan, (aid, fan))
    return len(txs), (row.lifetime_spend_cents or 0) if row else 0


async def _drain_tasks() -> None:
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _rows() -> list:
    async with get_session() as s:
        return (await s.execute(
            select(Message).where(Message.account_id == _AID)
        )).scalars().all()



async def case_inbound_frame_persists_and_triggers():
    await _seed_account()
    _dispatched.clear()
    ws = FanslyWebSocket(_FakeClient())

    event = ws._translate(_wire(5, _INBOUND))
    assert event is not None, "the captured inbound frame must translate"
    assert list(event) == ["api2_chat_message"], (
        "must yield the exact key transcode routes on", list(event))

    await et.transcode({"__account_id": _AID, "__account_name": "test", **event})
    await _drain_tasks()

    rows = await _rows()
    assert len(rows) == 1, ("one frame → exactly one row", len(rows))
    r = rows[0]
    assert r.direction == "in", ("senderId != us ⇒ inbound", r.direction)
    assert r.message_id == int(_MID), r.message_id
    assert r.fan_id == int(_FAN), r.fan_id
    assert r.body == "hey there", r.body

    assert len(_dispatched) == 1, ("the trigger lane fires exactly once", _dispatched)
    assert _dispatched[0] == (_AID, int(_FAN), int(_MID)), _dispatched[0]


async def case_duplicate_frame_persists_once():
    await _seed_account()
    ws = FanslyWebSocket(_FakeClient())
    first = ws._translate(_wire(5, _INBOUND))
    second = ws._translate(_wire(5, _INBOUND))
    assert first is not None
    assert second is None, "a duplicate is dropped before the transcoder sees it"

    await et.transcode({"__account_id": _AID, **first})
    await _drain_tasks()
    assert len(await _rows()) == 1, "a duplicate must not double-persist"


async def case_outbound_echo_does_not_persist():
    await _seed_account()
    ws = FanslyWebSocket(_FakeClient())
    event = ws._translate(_wire(5, _ECHO))
    assert event is not None, (
        "the echo reaches the transcoder — direction is ITS call, not the pump's")
    assert event["api2_chat_message"]["fromUser"]["id"] == _AID

    before = len(await _rows())
    await et.transcode({"__account_id": _AID, **event})
    await _drain_tasks()
    after = len(await _rows())
    assert after == before, ("an outbound echo must not persist here", before, after)


async def case_fansly_tip_frame_persists_but_never_banks():
    await _seed_account()
    mid = "900544249226047999"
    frame = {"type": 1, "message": {**_INBOUND["message"], "id": mid,
                                    "content": "a tip", "totalTipAmount": 3000}}
    before = await _money(_AID, int(_FAN))
    ws = FanslyWebSocket(_FakeClient())
    event = ws._translate(_wire(5, frame))
    assert event is not None
    m = event["api2_chat_message"]
    assert m["isTip"] is True and "tipAmount" not in m, m

    await et.transcode({"__account_id": _AID, **event})
    await _drain_tasks()

    rows = [r for r in await _rows() if r.message_id == int(mid)]
    assert len(rows) == 1 and rows[0].direction == "in", rows
    assert await _money(_AID, int(_FAN)) == before, (
        "a Live connection tip wrote money", before, await _money(_AID, int(_FAN)))


async def case_onlyfans_tip_frame_still_banks():
    aid, fan, mid = "9999002", 354841559, 10001090338390
    await _seed_account(aid, platform=None)
    txs, spend = await _money(aid, fan)
    await et.transcode({"__account_id": aid, "api2_chat_message": {
        "id": mid, "text": "I sent you a $10.00 tip ", "price": 0, "isTip": True,
        "tipAmount": 10, "fromUser": {"id": fan},
        "createdAt": "2026-06-13T03:30:28+00:00", "responseType": "message"}})
    await _drain_tasks()
    async with get_session() as s:
        tx = (await s.execute(select(Transaction).where(
            Transaction.account_id == aid, Transaction.message_id == mid))).scalars().all()
    assert [(t.kind, t.amount_cents) for t in tx] == [("tip", 1000)], tx
    assert await _money(aid, fan) == (txs + 1, spend + 1000)


@contextmanager
def _captured_info(logger_name: str):
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append          # type: ignore[method-assign]
    log = logging.getLogger(logger_name)
    prior = log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        yield records
    finally:
        log.removeHandler(handler)
        log.setLevel(prior)


async def case_inbound_frame_logs_once():
    ws = FanslyWebSocket(_FakeClient())

    with _captured_info("fansly-ws") as records:
        assert ws._translate(_wire(5, _INBOUND)) is not None
        assert ws._translate(_wire(5, _INBOUND)) is None, "second is a duplicate"

    pump = [r for r in records
            if r.getMessage().startswith("ws-pump inbound message frame")]
    assert len(pump) == 1, (
        "a fresh frame logs once and a duplicate stays silent",
        [r.getMessage() for r in pump])
    assert pump[0].levelno == logging.INFO, (
        "debug is invisible in the running relay", pump[0].levelname)

    # Equality, not a blocklist: a DM is a real person's words and the relay log is not gitignored.
    assert pump[0].getMessage() == f"ws-pump inbound message frame id={_MID}", (
        "the id and nothing else", pump[0].getMessage())


async def case_auth_refusal_parks_the_pump():
    import server

    class Socket:
        def __init__(self, *frames):
            self.frames = iter(frames)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send(self, raw):
            assert json.loads(raw)["t"] == 1

        async def recv(self):
            if (frame := next(self.frames, None)) is not None:
                return frame
            raise ConnectionClosedError(None, None)

    def api_error(status, body=b'{"success":false,"error":{}}'):
        response = Response()
        response.status_code = status
        response._content = body
        return FanslyAPIError("GET /account/me failed", response)

    await _seed_account()
    for errors, sockets in (
        ([api_error(401)], [Socket('{"t":0,"d":"{}"}')]),
        ([api_error(503), api_error(403)], [Socket(), Socket()]),
        ([api_error(403, b"<html>Forbidden</html>"), api_error(401)], [
            InvalidStatus(UpgradeResponse(403, "Forbidden", Headers())),
            Socket(),
        ]),
        ([api_error(401)], [Socket('{"t":1,"d":"{}"}'), Socket()]),
    ):
        await account_health.clear_session_dead(_AID)
        client = _FakeClient()
        client.me = Mock(side_effect=errors)
        with (
            patch.object(server, "_load_client", return_value=client),
            patch("fansly_ws.websockets.connect", side_effect=sockets) as connect,
            patch("fansly_ws.RECONNECT_MIN_S", 0.01),
        ):
            assert await asyncio.wait_for(server._ws_pump_for_account(_AID), timeout=2)
        assert connect.call_count == len(sockets)
        assert client.me.call_count == len(errors)
        assert (await account_health.dead_session_map())[_AID].reason == "session_expired"


async def case_dead_token_stops_reconnecting_while_transient_drop_recovers():
    class Socket:
        def __init__(self, *frames):
            self.frames = iter(frames)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send(self, raw):
            assert json.loads(raw)["t"] == 1

        async def recv(self):
            if (frame := next(self.frames, None)) is not None:
                return frame
            raise ConnectionClosedError(None, None)

    def api_error(status):
        response = Response()
        response.status_code = status
        response._content = b'{"success":false,"error":{}}'
        return FanslyAPIError("GET /account/me failed", response)

    async def run_until_dead(ws):
        try:
            async for _ in ws.events():
                pass
        except SessionDead as exc:
            return exc.reason
        return None

    for make_attempt in (
        lambda: InvalidStatus(UpgradeResponse(401, "Unauthorized", Headers())),
        lambda: Socket(),
    ):
        client = _FakeClient()
        client.me = Mock(side_effect=api_error(401))
        ws = FanslyWebSocket(client)
        attempts = 0

        def fake_connect(*_a, **_kw):
            nonlocal attempts
            attempts += 1
            if attempts >= 5:
                ws.stop()
            result = make_attempt()
            if isinstance(result, BaseException):
                raise result
            return result

        with (
            patch("fansly_ws.websockets.connect", side_effect=fake_connect),
            patch("fansly_ws.RECONNECT_MIN_S", 0.001),
            patch("fansly_ws.RECONNECT_MAX_S", 0.001),
        ):
            reason = await asyncio.wait_for(run_until_dead(ws), timeout=2)
        assert reason == "session_expired", (reason, attempts)
        assert attempts == 1, f"expected 1 connect attempt on dead token, got {attempts}"

    client = _FakeClient()
    client.me = Mock(return_value={"id": _AID})
    ws = FanslyWebSocket(client)

    async def first_event():
        async for ev in ws.events():
            ws.stop()
            return ev

    inbound_wire = json.dumps(_wire(5, _INBOUND))
    scripted = [
        OSError("transient network drop"),
        Socket(),
        Socket('{"t":1,"d":"{}"}', inbound_wire),
    ]
    with (
        patch("fansly_ws.websockets.connect", side_effect=scripted) as connect,
        patch("fansly_ws.RECONNECT_MIN_S", 0.001),
        patch("fansly_ws.RECONNECT_MAX_S", 0.001),
    ):
        got = await asyncio.wait_for(first_event(), timeout=2)
    assert connect.call_count == 3, connect.call_count
    assert got is not None and got["api2_chat_message"]["id"] == _MID, got


if __name__ == "__main__":
    _harness.run(
        case_inbound_frame_persists_and_triggers,
        case_duplicate_frame_persists_once,
        case_outbound_echo_does_not_persist,
        case_fansly_tip_frame_persists_but_never_banks,
        case_onlyfans_tip_frame_still_banks,
        case_inbound_frame_logs_once,
        case_auth_refusal_parks_the_pump,
        case_dead_token_stops_reconnecting_while_transient_drop_recovers,
    )
