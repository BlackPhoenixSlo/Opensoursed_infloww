#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_webhook_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import event_transcoder  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import fanvue_backend  # noqa: E402
import relay_hooks  # noqa: E402
import secrets_store  # noqa: E402
import sends_inflight  # noqa: E402
import webhook_dispatch  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Action, FanvueWebhookEvent, Message  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
import fanvue_poll  # noqa: E402
import fanvue_webhook as fw  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_harness.make_client()
import fanvue_webhook_api as api  # noqa: E402
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN1, FAN2 = _uuid(0xF, 1), _uuid(0xF, 2)
STRANGER = _uuid(0xB, 9)
SECRET_A, SECRET_B = "whsec-synthetic-a", "whsec-synthetic-b"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret,
                        "FANVUE_WEBHOOK_SECRET": SECRET_A})
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

_hooked: list[tuple] = []
_images: list[tuple] = []
_relay: list[int] = []
_broadcast: list[int] = []


async def _on_inbound(account_id, fan_id, message_id):
    _hooked.append((account_id, fan_id, message_id))


async def _on_image(account_id, fan_id, message_id, has_media=True):
    _images.append((account_id, fan_id, message_id))


webhook_dispatch.on_inbound_message = _on_inbound  # type: ignore[assignment]
webhook_dispatch.on_inbound_image = _on_image  # type: ignore[assignment]
_real_fire = relay_hooks.fire_inbound_message
_real_broadcast = events.broadcast


def _fire(account_id, event_type, event):
    if event_type == "api2_chat_message":
        _relay.append(event["api2_chat_message"]["id"])
    return _real_fire(account_id, event_type, event)


async def _recording_broadcast(event):
    if "api2_chat_message" in event:
        _broadcast.append(event["api2_chat_message"]["id"])
    return await _real_broadcast(event)


relay_hooks.fire_inbound_message = _fire
events.broadcast = _recording_broadcast


def _reset() -> None:
    _hooked.clear()
    _images.clear()
    _relay.clear()
    _broadcast.clear()


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _sign(raw: bytes, *secrets: str, t: int | None = None) -> str:
    t = int(time.time()) if t is None else t
    macs = [hmac.new(s.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest() for s in secrets]
    return f"t={t},v0=" + ",".join(macs)


def _msg_data(uuid: str, at: datetime, *, fan: str = FAN2, text: str = "hi", sender: str = "fan", **extra) -> dict:
    return {"uuid": uuid, "sender": sender, "created_at": _iso(at), "text": text, "media_uuids": [], "gif": None,
            "price": 0, "fan": {"uuid": fan, "display_name": "Willow", "handle": "willow_fan", "avatar_url": None},
            **extra}


_seq = [0]


def _env(kind: str, data: dict, *, creator: str = A, event_id: str | None = None) -> dict:
    _seq[0] += 1
    return {"id": event_id or f"evt-{_seq[0]:06d}", "type": kind, "timestamp": _iso(datetime.utcnow()),
            "data": {"creator": {"uuid": creator}, **data}}


def _raw(body) -> bytes:
    return json.dumps(body).encode()


async def _post(raw: bytes, signature: str | None = None, topic: str = "ignored") -> httpx.Response:
    headers: dict = {"content-type": "application/json", "x-fanvue-topic": topic}
    if signature is not None:
        headers["x-fanvue-signature"] = signature.encode("latin-1")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1") as c:
        return await c.post(api.PATH, content=raw, headers=headers)


async def _deliver(body) -> httpx.Response:
    raw = _raw(body)
    return await _post(raw, _sign(raw, SECRET_A))


async def _stored(event_id: str) -> FanvueWebhookEvent | None:
    async with get_session() as s:
        return await s.get(FanvueWebhookEvent, event_id)


async def _stored_count() -> int:
    async with get_session() as s:
        return len((await s.execute(select(FanvueWebhookEvent.event_id))).scalars().all())


async def _message(uuid: str) -> Message | None:
    alias = fanvue_ids.lookup(A, "message", uuid)
    if alias is None:
        return None
    async with get_session() as s:
        return (await s.execute(select(Message).where(Message.account_id == A, Message.message_id == alias))
                ).scalars().first()


def _alias(uuid: str) -> int:
    return fanvue_ids.to_alias(A, "message", uuid)


def _fan(uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", uuid)


async def _ensure_account() -> None:
    async with get_session() as s:
        if await s.get(Account, A) is None:
            s.add(Account(id=A, nickname="Nova"))


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)
    busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
            and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
    if busy:
        await asyncio.wait(busy, timeout=10)


class _Ticker:
    def __init__(self) -> None:
        self._parked = asyncio.Event()
        self._go = asyncio.Event()

    async def sleep(self, _s: float) -> None:
        self._parked.set()
        await self._go.wait()
        self._go.clear()

    async def parked(self) -> None:
        await asyncio.wait_for(self._parked.wait(), 30)
        self._parked.clear()

    async def tick(self) -> None:
        self._go.set()
        await self.parked()
        await _settle()


_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


def _no_grace():
    return patch.object(api, "RETRY_GRACE_S", 0.0)


@contextlib.asynccontextmanager
async def _pumping():
    await _ensure_account()
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        _reset()
        yield ticker
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


_DAY0_AFTER_FAKE_SENDS = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)


def _day(n: int) -> datetime:
    return _DAY0_AFTER_FAKE_SENDS + timedelta(days=n)


async def case_the_unsigned_verification_probe_is_answered_even_without_a_secret():
    probe = _raw({"type": fw.PROBE, "timestamp": _iso(datetime.utcnow())})
    assert (await _post(probe)).status_code == 200
    secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": ""})
    try:
        assert (await _post(probe)).status_code == 200
        body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 1), _day(0)))
        raw = _raw(body)
        assert (await _post(raw, _sign(raw, SECRET_A))).status_code == 401
        assert await _stored(body["id"]) is None
    finally:
        secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": SECRET_A})


async def case_signatures_are_strict_and_either_rotation_secret_verifies():
    await _ensure_account()
    secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": f"{SECRET_A}, {SECRET_B}"})
    try:
        for n, secrets in enumerate([(SECRET_A,), (SECRET_B,), ("whsec-old", SECRET_B)]):
            body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x10 + n), _day(1)))
            raw = _raw(body)
            r = await _post(raw, _sign(raw, *secrets))
            assert r.status_code == 200 and await _stored(body["id"]) is not None, (secrets, r.status_code)
    finally:
        secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": SECRET_A})

    body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x20), _day(1)))
    raw = _raw(body)
    now = int(time.time())
    good = hmac.new(SECRET_A.encode(), f"{now}.".encode() + raw, hashlib.sha256).hexdigest()
    refused = {
        "skew": _sign(raw, SECRET_A, t=now - fw.TOLERANCE_S - 5),
        "future skew": _sign(raw, SECRET_A, t=now + fw.TOLERANCE_S + 5),
        "wrong secret": _sign(raw, "whsec-other"),
        "tampered body": _sign(raw + b" ", SECRET_A),
        "superscript t": f"t={now}²,v0={good}",
        "non-ascii mac": f"t={now},v0={'é' * 64}",
        "superscript mac": f"t={now},v0={good[:-1]}²",
        "long t": f"t={'9' * 13},v0={good}",
        "two t": f"t={now},t={now},v0={good}",
        "no mac": f"t={now}",
        "short mac": f"t={now},v0={good[:-2]}",
        "five macs": f"t={now},v0=" + ",".join([good] * 5),
        "empty": "",
        "garbage": "²²²",
    }
    for label, header in refused.items():
        r = await _post(raw, header)
        assert r.status_code == 401, (label, r.status_code)
    assert (await _post(raw)).status_code == 401
    assert await _stored(body["id"]) is None
    padded = hmac.new(SECRET_A.encode(), f"0{now}.".encode() + raw, hashlib.sha256).hexdigest()
    assert (await _post(raw, f"t=0{now},v0={good}")).status_code == 401
    r = await _post(raw, f"t=0{now},v0={padded}")
    assert r.status_code == 200 and await _stored(body["id"]) is not None, r.status_code
    again = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x21), _day(1)))
    raw = _raw(again)
    r = await _post(raw, f"t={now},v0={hmac.new(SECRET_A.encode(), f'{now}.'.encode() + raw, hashlib.sha256).hexdigest().upper()}")
    assert r.status_code == 200 and await _stored(again["id"]) is not None, r.status_code


async def case_every_secret_and_mac_pair_is_compared_without_an_early_exit():
    secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": f"{SECRET_A},{SECRET_B}"})
    calls: list[int] = []
    real = fw.compare_digest
    fw.compare_digest = lambda a, b: calls.append(1) or real(a, b)
    try:
        body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x30), _day(2)))
        raw = _raw(body)
        assert (await _post(raw, _sign(raw, SECRET_A, "whsec-x"))).status_code == 200
        assert len(calls) == 4, calls
        calls.clear()
        assert (await _post(raw, _sign(raw, "whsec-y"))).status_code == 401
        assert len(calls) == 2, calls
    finally:
        fw.compare_digest = real
        secrets_store.set_many({"FANVUE_WEBHOOK_SECRET": SECRET_A})


async def case_hostile_bodies_never_500():
    deep = b"[" * api.BODY_MAX
    assert (await _post(deep)).status_code == 401
    assert (await _post(deep, _sign(deep, SECRET_A))).status_code == 200
    assert (await _post(b"[" * (api.BODY_MAX + 1))).status_code == 413
    assert (await _post(b"[" * (api.BODY_MAX + 1), _sign(b"x", SECRET_A))).status_code == 413
    small = b"[" * fw.PROBE_SNIFF_MAX
    assert (await _post(small)).status_code == 401
    for raw in (b"[1]", b'"fanvue.webhook.verification"', b"null", b"\xff\xfe", b""):
        assert (await _post(raw)).status_code == 401, raw
        assert (await _post(raw, _sign(raw, SECRET_A))).status_code == 200, raw
    padded = _raw({"type": fw.PROBE, "pad": "x" * fw.PROBE_SNIFF_MAX})
    assert (await _post(padded)).status_code == 401


async def case_refusals_log_at_most_once_a_minute_with_a_count():
    seen: list[str] = []

    class _Grab(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    grab = _Grab()
    api.log.addHandler(grab)
    api._Refusals.count, api._Refusals.logged_at = 0, float("-inf")
    try:
        for _ in range(5):
            assert (await _post(b"{}", "t=1,v0=" + "0" * 64)).status_code == 401
        api._Refusals.logged_at -= api.REFUSAL_LOG_EVERY_S
        assert (await _post(b"{}")).status_code == 401
    finally:
        api.log.removeHandler(grab)
    refused = [m for m in seen if m.startswith("fanvue_webhook_refused")]
    assert refused == ["fanvue_webhook_refused reason=bad_signature count=1",
                       "fanvue_webhook_refused reason=bad_signature count=5"], refused


async def case_deliveries_we_cannot_place_are_acked_and_dropped():
    before = await _stored_count()
    msg = _msg_data(_uuid(0x7, 0x40), _day(3))
    long_id = _env(fw.RECEIVED, msg)
    long_id["id"] = "x" * (fw.EVENT_ID_MAX + 1)
    no_id = _env(fw.RECEIVED, msg)
    del no_id["id"]
    int_id = _env(fw.RECEIVED, msg)
    int_id["id"] = 5
    no_creator = _env(fw.RECEIVED, msg)
    del no_creator["data"]["creator"]
    for body in (_env(fw.RECEIVED, msg, creator=STRANGER), _env(fw.RECEIVED, msg, creator="not-a-uuid"),
                 _env("creator.nope", msg), _env("message.received", msg),
                 {"eventId": "legacy-1", "data": msg}, long_id, no_id, int_id, no_creator,
                 dict(_env(fw.RECEIVED, msg), type=[]), dict(_env(fw.RECEIVED, msg), type={"a": 1})):
        r = await _deliver(body)
        assert r.status_code == 200, (body, r.status_code)
    assert await _stored_count() == before
    assert await _message(_uuid(0x7, 0x40)) is None


async def _actions() -> int:
    async with get_session() as s:
        return len((await s.execute(select(Action.id))).scalars().all())


async def case_a_received_message_lands_inbound_once_with_hooks_once():
    await _ensure_account()
    _reset()
    seen_before = events.STATS["by_type"].get("api2_chat_message", 0)
    actions_before = await _actions()
    uuid = _uuid(0x7, 0x50)
    body = _env(fw.RECEIVED, _msg_data(uuid, _day(4), sender="creator", text="sender field lies"))
    applied: list[str] = []
    real_apply = api.apply

    async def counting(d, **kw):
        applied.append(d.event_id)
        return await real_apply(d, **kw)

    api.apply = counting
    try:
        assert (await _deliver(body)).status_code == 200
        first = await _stored(body["id"])
        assert (await _deliver(body)).status_code == 200
    finally:
        api.apply = real_apply
    assert applied == [body["id"]], applied
    again = await _stored(body["id"])
    assert (again.received_at, again.applied_at) == (first.received_at, first.applied_at), (first, again)
    resent = dict(body, id=body["id"] + "-again")
    assert (await _deliver(resent)).status_code == 200
    await _settle()
    row = await _message(uuid)
    assert row is not None and (row.direction, row.fan_id, row.body) == ("in", _fan(FAN2), "sender field lies"), row
    assert (await _stored(body["id"])).applied_at is not None
    assert _hooked == [(A, _fan(FAN2), _alias(uuid))], _hooked
    assert _relay == [_alias(uuid)] and _broadcast == [_alias(uuid)], (_relay, _broadcast)
    assert events.STATS["by_type"]["api2_chat_message"] == seen_before + 2, events.STATS["by_type"]
    assert await _actions() == actions_before


async def case_the_body_type_wins_over_a_disagreeing_topic_header():
    await _ensure_account()
    uuid = _uuid(0x7, 0x58)
    raw = _raw(_env(fw.RECEIVED, _msg_data(uuid, _day(4), text="topic lies")))
    assert (await _post(raw, _sign(raw, SECRET_A), topic=fw.SENT)).status_code == 200
    row = await _message(uuid)
    assert row is not None and row.direction == "in", row


async def case_a_client_disconnect_mid_body_is_not_a_500():
    messages = [{"type": "http.request", "body": b"{", "more_body": True}, {"type": "http.disconnect"}]

    async def receive():
        return messages.pop(0)

    scope = {"type": "http", "method": "POST", "path": api.PATH, "headers": [], "query_string": b""}
    from starlette.requests import Request
    r = await api.receive(Request(scope, receive))
    assert r.status_code == 400, r.status_code


async def case_strict_transcode_refuses_anything_but_a_chat_message():
    try:
        await event_transcoder.transcode_strict({"__account_id": A, "onlines": [1]}, lambda: True)
    except ValueError:
        pass
    else:
        raise AssertionError("transcode_strict accepted a non-chat frame")


def case_rest_rows_match_the_poll_shape():
    def msg(inbound: bool, cents: int) -> fw.Msg:
        return fw.Msg(uuid="u", fan="f", created_at="2026-01-02T03:04:05.006Z", inbound=inbound, text="t",
                      price_cents=cents, has_media=False, name=None, username="fan_h", avatar=None)

    fan, me = {"id": 7, "username": "fan_h"}, {"id": A}
    for inbound, cents, sender, free, price in [(True, 0, fan, True, 0), (False, 0, me, True, 0),
                                                (False, 1500, me, False, 15.0), (True, 250, fan, False, 2.5)]:
        row = fw.rest_row(A, 7, 99, msg(inbound, cents))
        assert (row["id"], row["fromUser"], row["isFree"], row["price"], row["isOpened"]) == (
            99, sender, free, price, free), row
        assert (row["text"], row["createdAt"], row["mediaCount"], row["media"]) == (
            "t", "2026-01-02T03:04:05.006Z", 0, []), row


@contextlib.contextmanager
def _outbound():
    fired: list[int] = []

    def hook(aid, fan, mid, at):
        fired.append(mid)

    relay_hooks.outbound_sent.append(hook)
    try:
        yield fired
    finally:
        relay_hooks.outbound_sent.remove(hook)


def _send(text: str) -> tuple[str, int]:
    sent = fanvue_backend.get_client(A).send_message(_fan(FAN1), text)
    row = FAKE.creators[A].messages[FAN1][-1]
    assert row["text"] == text and sent["id"] == _alias(row["uuid"]), (row, sent)
    return row["uuid"], sent["id"]


async def _attribute(alias: int, text: str) -> None:
    import attribution
    await attribution.write_outbound_attribution(
        account_id=A, fan_id=_fan(FAN1), message_id=alias, sent_by_employee_id=None, body=text, price_cents=0,
        created_at=datetime.utcnow(), automation_kind="attributed")


def _echo(uuid: str, text: str) -> dict:
    return _env(fw.SENT, _msg_data(uuid, datetime.utcnow(), fan=FAN1, text=text, sender="fan"))


@contextlib.contextmanager
def _long_echo_wait():
    real = sends_inflight.ECHO_WAIT_S
    sends_inflight.ECHO_WAIT_S = 600.0
    try:
        yield
    finally:
        sends_inflight.ECHO_WAIT_S = real


async def _deliver_now(body) -> httpx.Response:
    return await asyncio.wait_for(_deliver(body), 20)


async def case_an_echo_during_an_open_send_lands_at_once_and_hooks_once_after_attribution():
    await _ensure_account()
    _reset()
    with _outbound() as fired, _long_echo_wait():
        uuid, alias = _send("sent from the inbox")
        assert (await _deliver_now(_echo(uuid, "sent from the inbox"))).status_code == 200
        assert sends_inflight.pending(A, _fan(FAN1))
        row = await _message(uuid)
        assert row is not None and (row.direction, row.automation_kind) == ("out", None), row
        assert fired == [alias] and _relay == [alias] and _broadcast == [alias], (fired, _relay, _broadcast)
        await _attribute(alias, "sent from the inbox")
    row = await _message(uuid)
    assert row is not None and row.automation_kind == "attributed", row
    assert fired == [alias], fired
    assert not sends_inflight.pending(A, _fan(FAN1))


async def case_another_creator_message_during_an_open_send_gets_its_own_hook():
    await _ensure_account()
    _reset()
    with _outbound() as fired, _long_echo_wait():
        uuid, alias = _send("ours")
        phone = _uuid(0x7, 0x61)
        assert (await _deliver_now(_echo(phone, "from the phone"))).status_code == 200
        assert (await _deliver_now(_echo(uuid, "ours"))).status_code == 200
        await _attribute(alias, "ours")
        idle = _uuid(0x7, 0x62)
        assert (await _deliver_now(_echo(idle, "no send open"))).status_code == 200
    assert sorted(fired) == sorted([alias, _alias(phone), _alias(idle)]), fired
    row = await _message(phone)
    assert row is not None and row.direction == "out" and row.automation_kind is None, row
    assert _hooked == [] and _relay == [_alias(phone), alias, _alias(idle)] and _broadcast == _relay, (
        _hooked, _relay, _broadcast)


async def case_content_length_is_bounded_and_ascii_only():
    from capped_body import capped_body
    from starlette.requests import Request

    async def body(cl: bytes, data: bytes = b"{}", cap: int = 8) -> bytes | None:
        sent = [{"type": "http.request", "body": data, "more_body": False}]

        async def receive():
            return sent.pop(0)

        scope = {"type": "http", "method": "POST", "path": "/", "query_string": b"",
                 "headers": [(b"content-length", cl)]}
        return await capped_body(Request(scope, receive), cap)

    assert await body("\u00b2".encode("latin-1")) == b"{}"
    assert await body(b"9" * 5000) is None
    assert await body(b"9") is None
    assert await body(b"2") == b"{}"
    assert await body(b"2", b"x" * 9) is None


async def case_a_media_message_is_left_to_the_poll():
    async with _pumping() as ticker:
        uuid, media = _uuid(0x7, 0x70), _uuid(0x7, 0x71)
        at = _day(6)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="", media_uuids=[media]))
        assert (await _deliver(body)).status_code == 200
        assert (await _stored(body["id"])).applied_at is not None
        assert fanvue_ids.lookup(A, "message", uuid) is None
        assert await _message(uuid) is None
        FAKE.add_chat_media(A, FAN2, media, uuid, FAN2, at)
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="")
        await ticker.tick()
    row = await _message(uuid)
    assert row is not None and row.media_count == 1, row
    assert _images == [(A, _fan(FAN2), _alias(uuid))] and _hooked == [], (_images, _hooked)
    assert _relay == [_alias(uuid)], _relay


async def case_webhook_then_poll_fires_every_hook_exactly_once():
    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0x80), _day(7)
        assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="race")))).status_code == 200
        await _settle()
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="race")
        await ticker.tick()
        await ticker.tick()
        pump = fanvue_backend.poller(A)
        alias = _alias(uuid)
        assert alias not in pump._adopted, pump._adopted
        assert pump._cursors[_fan(FAN2)].edge_ms == fanvue_ids.iso_ms(_iso(at)), pump._cursors[_fan(FAN2)]
    assert _hooked == [(A, _fan(FAN2), alias)], _hooked
    assert _relay == [alias] and _broadcast == [alias], (_relay, _broadcast)


async def case_poll_then_webhook_fires_every_hook_exactly_once():
    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0x90), _day(8)
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="poll first")
        await ticker.tick()
        relay_hooks.inbound_fired.clear()
        assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="poll first")))).status_code == 200
        await _settle()
        await ticker.tick()
    alias = _alias(uuid)
    assert _hooked == [(A, _fan(FAN2), alias)], _hooked
    assert _relay == [alias] and _broadcast == [alias], (_relay, _broadcast)


async def case_a_webhook_for_a_later_message_does_not_hide_an_earlier_one_from_the_poll():
    async with _pumping() as ticker:
        m1, m2, at = _uuid(0x7, 0xA0), _uuid(0x7, 0xA1), _day(9)
        FAKE.add_message(A, FAN2, m1, at, from_creator=False, text="first")
        FAKE.add_message(A, FAN2, m2, at + timedelta(seconds=5), from_creator=False, text="second")
        body = _env(fw.RECEIVED, _msg_data(m2, at + timedelta(seconds=5), text="second"))
        assert (await _deliver(body)).status_code == 200
        await _settle()
        await ticker.tick()
        await ticker.tick()
    hooked = sorted(h[2] for h in _hooked)
    assert hooked == sorted([_alias(m1), _alias(m2)]), _hooked
    assert sorted(_relay) == hooked and sorted(_broadcast) == hooked, (_relay, _broadcast)


async def case_a_failed_apply_is_retried_on_redelivery_and_the_poll_never_duplicates_it():
    real = event_transcoder._write_dms

    async def broken(conn, items):
        raise RuntimeError("disk full")

    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xB0), _day(11)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="lost write"))
        event_transcoder._write_dms = broken
        try:
            assert (await _deliver(body)).status_code == 200
        finally:
            event_transcoder._write_dms = real
        stored = await _stored(body["id"])
        assert stored is not None and stored.applied_at is None, stored
        assert await _message(uuid) is None
        assert _hooked == [] and _relay == [], (_hooked, _relay)
        assert (await _deliver(body)).status_code == 200
        assert (await _deliver(body)).status_code == 200
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="lost write")
        await ticker.tick()
        alias = _alias(uuid)
        assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias], (_hooked, _relay)
        assert await api.replay_unapplied(datetime.utcnow() + timedelta(seconds=1)) == 0
        await _settle()
    assert (await _stored(body["id"])).applied_at is not None
    assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias] and _broadcast == [alias], (
        _hooked, _relay, _broadcast)


async def case_a_committed_message_with_a_failed_publish_is_retried_without_redelivery():
    real = events.broadcast

    async def broken(frame):
        raise RuntimeError("publish failed")

    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xB1), _day(11)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="lost publish"))
        events.broadcast = broken
        try:
            assert (await _deliver(body)).status_code == 200
        finally:
            events.broadcast = real
        assert await _message(uuid) is not None
        assert (await _stored(body["id"])).applied_at is None
        assert await api.retry_unapplied(A) == 0
        with _no_grace():
            assert await api.retry_unapplied(A) == 1
            assert await api.retry_unapplied(A) == 0
        assert _broadcast == [_alias(uuid)], _broadcast
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="lost publish")
        await ticker.tick()
        await _settle()
    alias = _alias(uuid)
    assert (await _stored(body["id"])).applied_at is not None
    assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias] and _broadcast == [alias]


async def case_a_tick_retries_at_most_a_batch_and_a_capped_row_never_takes_its_place():
    real = events.broadcast

    async def broken(frame):
        raise RuntimeError("publish failed")

    async with _pumping():
        bodies = [_env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x91 + i), _day(45) + timedelta(seconds=i), text=f"batch {i}"))
                  for i in range(3)]
        events.broadcast = broken
        try:
            for body in bodies:
                assert (await _deliver(body)).status_code == 200
        finally:
            events.broadcast = real
        capped = bodies[0]["id"]
        api._retries.setdefault(A, {})[capped] = (api.RETRY_CAP, float("inf"))
        try:
            with _no_grace(), patch.object(api, "RETRY_BATCH", 1, create=True):
                assert [await api.retry_unapplied(A) for _ in range(3)] == [1, 1, 0]
        finally:
            api._retries[A].pop(capped, None)
        assert [(await _stored(b["id"])).applied_at is not None for b in bodies] == [False, True, True]
        await api._mark_applied(capped)


async def case_a_publish_that_fails_after_the_poll_took_its_adoption_is_published_by_the_next_tick():
    reached, go = asyncio.Event(), asyncio.Event()

    async def held_then_broken(frame):
        reached.set()
        await go.wait()
        raise RuntimeError("publish failed")

    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xB2), _day(12)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="poll took it"))
        events.broadcast = held_then_broken
        try:
            receiver = asyncio.create_task(_deliver(body))
            await asyncio.wait_for(reached.wait(), 30)
            FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="poll took it")
            await ticker.tick()
            assert _alias(uuid) in fanvue_backend.poller(A)._yielded
            go.set()
            assert (await receiver).status_code == 200
        finally:
            events.broadcast = _recording_broadcast
        assert (await _stored(body["id"])).applied_at is None
        with _no_grace():
            await ticker.tick()
            await ticker.tick()
        await _settle()
    alias = _alias(uuid)
    assert (await _stored(body["id"])).applied_at is not None
    assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias] and _broadcast == [alias], (
        _hooked, _relay, _broadcast)


async def case_a_failed_event_inbox_write_keeps_the_delivery_for_the_next_tick():
    real = events_persist.insert_events

    async def broken(rows):
        raise RuntimeError("event_inbox locked")

    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xB3), _day(13)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="inbox write lost"))
        events_persist.insert_events = broken
        try:
            assert (await _deliver(body)).status_code == 200
        finally:
            events_persist.insert_events = real
        assert (await _stored(body["id"])).applied_at is None
        assert _broadcast == [], _broadcast
        with _no_grace():
            await ticker.tick()
        await _settle()
    alias = _alias(uuid)
    assert (await _stored(body["id"])).applied_at is not None
    assert _broadcast == [alias], _broadcast


async def case_a_permanently_failing_delivery_stops_after_the_attempt_cap():
    real = event_transcoder._write_dms
    tried = []

    async def broken(conn, items):
        tried.append(1)
        raise RuntimeError("disk full")

    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xB4), _day(14)
        body = _env(fw.RECEIVED, _msg_data(uuid, at, text="never lands"))
        event_transcoder._write_dms = broken
        clock = fanvue_backend.clock
        now = [clock()]
        fanvue_backend.clock = lambda: now[0]
        try:
            assert (await _deliver(body)).status_code == 200
            with _no_grace():
                await api.retry_unapplied(A)
                assert len(tried) == 2, tried
                now[0] += api.RETRY_BASE_S - 1
                await api.retry_unapplied(A)
                assert len(tried) == 2, tried
                now[0] += 1
                await api.retry_unapplied(A)
                assert len(tried) == 3, tried
                for _ in range(api.RETRY_CAP + 3):
                    now[0] += api.RETRY_BASE_S * 2 ** api.RETRY_CAP
                    await api.retry_unapplied(A)
        finally:
            event_transcoder._write_dms = real
            fanvue_backend.clock = clock
    assert len(tried) == 1 + api.RETRY_CAP, tried
    assert (await _stored(body["id"])).applied_at is None
    await api._mark_applied(body["id"])
    api._retries[A].pop(body["id"], None)


async def case_one_rows_failed_read_leaves_the_other_rows_and_the_account_for_the_next_tick():
    await _ensure_account()
    _reset()
    past = datetime.utcnow() - timedelta(minutes=5)
    first, second = _uuid(0x7, 0xB5), _uuid(0x7, 0xB6)
    bodies = [_env(fw.RECEIVED, _msg_data(u, past + timedelta(seconds=i), text=f"row {i}")) for i, u in
              enumerate((first, second))]
    async with get_session() as s:
        for i, body in enumerate(bodies):
            s.add(FanvueWebhookEvent(event_id=body["id"], account_id=A, type=body["type"], raw=_raw(body),
                                     received_at=past + timedelta(seconds=i)))
    real = api._unapplied
    failed = []

    async def flaky(event_id):
        if event_id == bodies[0]["id"] and not failed:
            failed.append(event_id)
            raise RuntimeError("database is locked")
        return await real(event_id)

    clock = fanvue_backend.clock
    now = [clock()]
    fanvue_backend.clock = lambda: now[0]
    try:
        with patch.object(api, "_unapplied", flaky):
            assert await api.retry_unapplied(A) == 1
            assert [(await _stored(b["id"])).applied_at is None for b in bodies] == [True, False]
            assert await api.retry_unapplied(A) == 0
            now[0] += api.RETRY_BASE_S
            assert await api.retry_unapplied(A) == 1
    finally:
        fanvue_backend.clock = clock
    await _settle()
    assert [(await _stored(b["id"])).applied_at is None for b in bodies] == [False, False]
    assert await _message(first) is not None and await _message(second) is not None


async def case_a_fresh_unapplied_row_waits_out_the_grace_before_a_tick_retries_it():
    await _ensure_account()
    _reset()
    body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0xB7), datetime.utcnow() - timedelta(minutes=1), text="fresh"))
    async with get_session() as s:
        s.add(FanvueWebhookEvent(event_id=body["id"], account_id=A, type=body["type"], raw=_raw(body),
                                 received_at=datetime.utcnow()))
    assert await api.retry_unapplied(A) == 0
    with patch.object(api, "RETRY_GRACE_S", 0.0):
        assert await api.retry_unapplied(A) == 1
    await _settle()
    assert (await _stored(body["id"])).applied_at is not None


async def case_boot_replay_writes_history_in_order_without_hooks_and_skips_newer_rows():
    await _ensure_account()
    _reset()
    boot = datetime.utcnow()
    past = boot - timedelta(hours=2)
    older, newer, later = _uuid(0x7, 0xC0), _uuid(0x7, 0xC1), _uuid(0x7, 0xC2)
    rows = [
        (_env(fw.RECEIVED, _msg_data(newer, past + timedelta(seconds=5), text="b")), boot - timedelta(seconds=5)),
        (_env(fw.RECEIVED, _msg_data(older, past, text="a")), boot - timedelta(seconds=9)),
        (_env("creator.nope", {}), boot - timedelta(seconds=8)),
        (_env(fw.RECEIVED, _msg_data(later, past + timedelta(seconds=9), text="c")), boot + timedelta(seconds=1)),
    ]
    async with get_session() as s:
        for body, received in rows:
            s.add(FanvueWebhookEvent(event_id=body["id"], account_id=A, type=body["type"], raw=_raw(body),
                                     received_at=received))
    written: list[int] = []
    real_save = fanvue_backend.save_history

    async def spy(aid, fan, rows_):
        written.extend(r["id"] for r in rows_)
        await real_save(aid, fan, rows_)

    fanvue_backend.save_history = spy
    try:
        assert await api.replay_unapplied(boot) == 2
    finally:
        fanvue_backend.save_history = real_save
    assert written == [_alias(older), _alias(newer)], written
    await _settle()
    a, b = await _message(older), await _message(newer)
    assert a is not None and b is not None and (a.direction, b.direction) == ("in", "in"), (a, b)
    assert await _message(later) is None
    for body, received in rows:
        applied = (await _stored(body["id"])).applied_at
        assert (applied is None) == (received > boot), (body["type"], applied)
    assert _hooked == [] and _relay == [] and _broadcast == [], (_hooked, _relay, _broadcast)
    assert await api.replay_unapplied(boot) == 0



async def case_replay_drops_rows_of_a_creator_no_longer_linked():
    _reset()
    boot = datetime.utcnow()
    body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0xD0), boot - timedelta(hours=1), text="gone"), creator=STRANGER)
    async with get_session() as s:
        s.add(FanvueWebhookEvent(event_id=body["id"], account_id=STRANGER, type=body["type"], raw=_raw(body),
                                 received_at=boot - timedelta(seconds=3)))
    written: list = []
    real_save = fanvue_backend.save_history

    async def spy(*a):
        written.append(a)

    fanvue_backend.save_history = spy
    try:
        assert await api.replay_unapplied(boot) == 0
    finally:
        fanvue_backend.save_history = real_save
    assert written == [] and (await _stored(body["id"])).applied_at is not None
    assert fanvue_ids.lookup(STRANGER, "message", _uuid(0x7, 0xD0)) is None



async def case_replay_keeps_a_row_unapplied_when_the_history_write_is_lost():
    await _ensure_account()
    boot = datetime.utcnow()
    uuid = _uuid(0x7, 0xD8)
    body = _env(fw.RECEIVED, _msg_data(uuid, boot - timedelta(hours=1), text="swallowed"))
    async with get_session() as s:
        s.add(FanvueWebhookEvent(event_id=body["id"], account_id=A, type=body["type"], raw=_raw(body),
                                 received_at=boot - timedelta(seconds=3)))
    real_save = fanvue_backend.save_history

    async def swallowed(*a):
        return None

    fanvue_backend.save_history = swallowed
    try:
        assert await api.replay_unapplied(boot) == 0
    finally:
        fanvue_backend.save_history = real_save
    assert (await _stored(body["id"])).applied_at is None and await _message(uuid) is None
    assert await api.replay_unapplied(boot) == 1
    assert (await _stored(body["id"])).applied_at is not None and await _message(uuid) is not None

async def case_past_the_cap_the_oldest_adoption_is_logged_and_forgotten():
    seen: list[str] = []
    grab = logging.Handler()
    grab.emit = lambda r: seen.append(r.getMessage())
    kept = fanvue_poll.ADOPTED_KEPT
    fanvue_poll.ADOPTED_KEPT = 2
    fanvue_poll.log.addHandler(grab)
    try:
        async with _pumping():
            at = _day(12)
            uuids = [_uuid(0x7, 0xE0 + n) for n in range(3)]
            for n, uuid in enumerate(uuids):
                assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at + timedelta(seconds=n), text=f"m{n}")))
                        ).status_code == 200
            await _settle()
            assert list(fanvue_backend.poller(A)._adopted) == [_alias(u) for u in uuids[1:]]
    finally:
        fanvue_poll.ADOPTED_KEPT = kept
        fanvue_poll.log.removeHandler(grab)
    assert [m for m in seen if m.startswith("fanvue_poll_adoption_dropped")] == [
        f"fanvue_poll_adoption_dropped account={A} msg={_alias(uuids[0])}"], seen


@contextlib.contextmanager
def _held_take(p):
    reached, release = asyncio.Event(), asyncio.Event()
    real = p._take

    async def held(*a):
        frames = await real(*a)
        if frames:
            reached.set()
            await release.wait()
        return frames

    p._take = held
    yield reached, release


async def case_a_webhook_between_poll_reserve_and_yield_publishes_once():
    async with _pumping() as ticker:
        uuid, at = _uuid(0x7, 0xF0), _day(13)
        with _held_take(fanvue_backend.poller(A)) as (reached, release):
            FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="held")
            ticker._go.set()
            await asyncio.wait_for(reached.wait(), 30)
            assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="held")))).status_code == 200
            await _settle()
            assert _hooked == [(A, _fan(FAN2), _alias(uuid))], _hooked
            release.set()
            await ticker.parked()
            await _settle()
            await ticker.tick()
    alias = _alias(uuid)
    assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias] and _broadcast == [alias], (
        _hooked, _relay, _broadcast)


async def case_a_pump_cancelled_between_reserve_and_yield_leaves_the_webhook_to_publish_once():
    uuid, at = _uuid(0x7, 0xF8), _day(14)
    async with _pumping() as ticker:
        with _held_take(fanvue_backend.poller(A)) as (reached, _release):
            FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="cancelled")
            ticker._go.set()
            await asyncio.wait_for(reached.wait(), 30)
    assert _hooked == [] and _relay == [], (_hooked, _relay)
    assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="cancelled")))).status_code == 200
    await _settle()
    alias = _alias(uuid)
    assert _hooked == [(A, _fan(FAN2), alias)] and _relay == [alias], (_hooked, _relay)
    async with _pumping() as ticker:
        await ticker.tick()
        await ticker.tick()
    assert _relay == [] and _hooked == [] and _broadcast == [], (_hooked, _relay, _broadcast)
    row = await _message(uuid)
    assert row is not None and row.direction == "in", row



async def case_a_webhook_after_the_poll_published_but_before_its_write_does_not_publish_again():
    uuid, at = _uuid(0x7, 0xFA), _day(15)
    held: list[tuple] = []
    real = events_persist.enqueue

    def hold(account_id, event_type, persistable, event, prior):
        if (event.get("api2_chat_message") or {}).get("text") == "poll published":
            held.append((account_id, event_type, persistable, event, prior))
        else:
            real(account_id, event_type, persistable, event, prior)

    events_persist.enqueue = hold
    try:
        async with _pumping() as ticker:
            FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="poll published")
            await ticker.tick()
            alias = _alias(uuid)
            assert len(held) == 1 and _relay == [alias] and await _message(uuid) is None, (held, _relay)
            assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="poll published")))).status_code == 200
            await _settle()
            real(*held[0])
            await ticker.tick()
    finally:
        events_persist.enqueue = real
    assert _relay == [alias] and _broadcast == [alias] and _hooked == [(A, _fan(FAN2), alias)], (
        _relay, _broadcast, _hooked)


async def case_an_adoption_below_the_fan_edge_is_pruned_and_never_published_again():
    early, late, at = _uuid(0x7, 0xFC), _uuid(0x7, 0xFD), _day(16)
    async with _pumping() as ticker:
        pump = fanvue_backend.poller(A)
        FAKE.add_message(A, FAN2, late, at + timedelta(seconds=10), from_creator=False, text="late")
        await ticker.tick()
        await ticker.tick()
        assert pump._cursors[_fan(FAN2)].edge_ms == fanvue_ids.iso_ms(_iso(at + timedelta(seconds=10)))
        FAKE.add_message(A, FAN2, early, at, from_creator=False, text="early")
        assert (await _deliver(_env(fw.RECEIVED, _msg_data(early, at, text="early")))).status_code == 200
        await _settle()
        assert _alias(early) in pump._adopted, pump._adopted
        await ticker.tick()
        assert _alias(early) not in pump._adopted, pump._adopted
        await ticker.tick()
    want = [_alias(late), _alias(early)]
    assert _relay == want and _broadcast == want, (_relay, _broadcast)
    assert sorted(h[2] for h in _hooked) == sorted(want), _hooked


async def case_an_adoption_above_the_fan_edge_survives_until_the_poll_reads_it():
    uuid, at = _uuid(0x7, 0xFE), _day(17)
    async with _pumping() as ticker:
        pump = fanvue_backend.poller(A)
        assert (await _deliver(_env(fw.RECEIVED, _msg_data(uuid, at, text="lagging list")))).status_code == 200
        await _settle()
        await ticker.tick()
        await ticker.tick()
        assert _alias(uuid) in pump._adopted, pump._adopted
        FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="lagging list")
        await ticker.tick()
        assert _alias(uuid) not in pump._adopted, pump._adopted
        await ticker.tick()
    alias = _alias(uuid)
    assert _relay == [alias] and _broadcast == [alias] and _hooked == [(A, _fan(FAN2), alias)], (
        _relay, _broadcast, _hooked)


async def case_a_webhook_time_just_below_the_edge_keeps_its_adoption_when_rest_sent_at_is_above():
    m, late, at = _uuid(0x7, 0xF5), _uuid(0x7, 0xF6), _day(19)
    async with _pumping() as ticker:
        pump = fanvue_backend.poller(A)
        FAKE.add_message(A, FAN2, late, at + timedelta(seconds=5), from_creator=False, text="late")
        await ticker.tick()
        await ticker.tick()
        body = _env(fw.RECEIVED, _msg_data(m, at + timedelta(seconds=3), text="straddle"))
        assert (await _deliver(body)).status_code == 200
        await _settle()
        await ticker.tick()
        assert _alias(m) in pump._adopted, pump._adopted
        FAKE.add_message(A, FAN2, m, at + timedelta(seconds=7), from_creator=False, text="straddle")
        await ticker.tick()
        await ticker.tick()
        assert _alias(m) not in pump._adopted, pump._adopted
    want = [_alias(late), _alias(m)]
    assert _relay == want and _broadcast == want, (_relay, _broadcast)


async def _history_then_webhook(uuid: str, at: datetime, body: dict) -> int:
    FAKE.add_message(A, FAN2, uuid, at, from_creator=False, text="opened first")
    m = fw.message(fw.envelope(_raw(body)))
    alias = await asyncio.to_thread(
        fanvue_ids.to_alias, A, "message", uuid, sent_at_ms=fanvue_ids.iso_ms(m.created_at),
    )
    fan = await asyncio.to_thread(_fan, FAN2)
    await fanvue_backend.save_history(A, fan, [fw.rest_row(A, fan, alias, m)])
    for resend in (body, dict(body, id=body["id"] + "-a")):
        assert (await _deliver(resend)).status_code == 200
    await _settle()
    assert await _message(uuid) is not None and _relay == [] and _hooked == [], (_relay, _hooked)
    return alias


async def case_a_history_written_row_above_the_cursor_is_published_once_by_the_poll_not_its_webhook():
    uuid, at = _uuid(0x7, 0xF7), _day(20)
    body = _env(fw.RECEIVED, _msg_data(uuid, at, text="opened first"))
    async with _pumping() as ticker:
        alias = await _history_then_webhook(uuid, at, body)
        await ticker.tick()
        await ticker.tick()
        assert (await _deliver(dict(body, id=body["id"] + "-b"))).status_code == 200
        await _settle()
    assert _relay == [alias] and _broadcast == [alias] and len(_hooked) <= 1, (_relay, _broadcast, _hooked)


async def case_a_history_written_row_below_the_cursor_is_never_published_live():
    uuid, later, at = _uuid(0x7, 0x3A), _uuid(0x7, 0x3B), _day(22)
    async with _pumping() as ticker:
        FAKE.add_message(A, FAN2, later, at + timedelta(seconds=30), from_creator=False, text="later")
        await ticker.tick()
        await ticker.tick()
        _reset()
        await _history_then_webhook(uuid, at, _env(fw.RECEIVED, _msg_data(uuid, at, text="opened first")))
        await ticker.tick()
        await ticker.tick()
    assert _relay == [] and _broadcast == [] and _hooked == [], (_relay, _broadcast, _hooked)


async def case_a_new_id_resend_after_a_restart_fires_no_hook_and_no_frame():
    seen, uuid, at = _uuid(0x7, 0x3C), _uuid(0x7, 0x3D), _day(23)
    body = _env(fw.RECEIVED, _msg_data(uuid, at + timedelta(seconds=30), text="before restart"))
    async with _pumping() as ticker:
        FAKE.add_message(A, FAN2, seen, at, from_creator=False, text="cursor")
        await ticker.tick()
        await ticker.tick()
        assert (await _deliver(body)).status_code == 200
        await _settle()
    assert len(set(_relay)) == 2 and len(set(_hooked)) == 2, (_relay, _hooked)
    relay_hooks.inbound_fired.clear()
    async with _pumping() as ticker:
        assert fanvue_backend.poller(A)._yielded == set() and fanvue_backend.poller(A)._adopted == {}
        assert (await _deliver(dict(body, id=body["id"] + "-r"))).status_code == 200
        await _settle()
    assert _relay == [] and _broadcast == [] and _hooked == [], (_relay, _broadcast, _hooked)


async def case_a_webhook_long_after_the_poll_published_its_message_is_dropped():
    m, later, at = _uuid(0x7, 0x3E), _uuid(0x7, 0x3F), _day(24)
    async with _pumping() as ticker:
        FAKE.add_message(A, FAN2, m, at, from_creator=False, text="polled")
        FAKE.add_message(A, FAN2, later, at + timedelta(seconds=30), from_creator=False, text="much later")
        for _ in range(3):
            await ticker.tick()
        before = (list(_relay), list(_hooked))
        assert len(set(_relay)) == 2, _relay
        assert (await _deliver(_env(fw.RECEIVED, _msg_data(m, at, text="polled")))).status_code == 200
        await _settle()
    assert (_relay, _hooked) == before, (before, _relay, _hooked)



async def _seed_events(*rows: tuple[str, str, datetime, datetime | None]) -> None:
    async with get_session() as s:
        for event_id, aid, received, applied in rows:
            s.add(FanvueWebhookEvent(event_id=event_id, account_id=aid, type=fw.RECEIVED, raw=b"{}",
                                     received_at=received, applied_at=applied))


async def case_the_daily_sweep_drops_applied_rows_past_the_window_and_keeps_unapplied_ones():
    import db_retention
    now = datetime.utcnow()
    window = timedelta(seconds=db_retention._FANVUE_WEBHOOK_RETAIN_S)
    await _seed_events(("ret-old-applied", A, now - window - timedelta(days=2), now - window - timedelta(hours=1)),
                       ("ret-old-unapplied", A, now - window * 4, None),
                       ("ret-late-applied", A, now - window - timedelta(days=2), now - window + timedelta(hours=1)),
                       ("ret-fresh-applied", A, now - timedelta(hours=1), now - timedelta(minutes=59)))
    res = await db_retention.evict_audit_logs_once()
    assert res["fanvue_webhook_events"] == 1, res
    assert await _stored("ret-old-applied") is None
    for kept in ("ret-old-unapplied", "ret-late-applied", "ret-fresh-applied"):
        assert await _stored(kept) is not None, kept


async def case_a_retry_inside_the_window_still_dedupes_after_a_sweep():
    import db_retention
    await _ensure_account()
    _reset()
    body = _env(fw.RECEIVED, _msg_data(_uuid(0x7, 0x60), _day(30), text="retried"))
    applied: list[str] = []
    real_apply = api.apply

    async def counting(d, **kw):
        applied.append(d.event_id)
        return await real_apply(d, **kw)

    api.apply = counting
    try:
        assert (await _deliver(body)).status_code == 200
        async with get_session() as s:
            row = await s.get(FanvueWebhookEvent, body["id"])
            row.received_at = row.applied_at = datetime.utcnow() - timedelta(days=3)
        await db_retention.evict_audit_logs_once()
        assert (await _deliver(body)).status_code == 200
    finally:
        api.apply = real_apply
    await _settle()
    assert applied == [body["id"]], applied
    assert len(_relay) == 1, _relay


async def case_deleting_a_fanvue_creator_drops_only_its_webhook_rows():
    import accounts_admin_api
    gone = _uuid(0xA, 7)
    account_registry.save_meta(gone, {"id": gone, "platform": "fanvue", "nickname": "Gone"})
    now = datetime.utcnow()
    await _seed_events(("del-gone-applied", gone, now, now), ("del-gone-unapplied", gone, now, None),
                       ("del-kept", A, now, now))
    import auth
    token = auth._request_user.set(auth.AuthedUser("owner", "owner", frozenset({gone})))
    try:
        assert await accounts_admin_api.admin_accounts_remove(gone) == {"ok": True}
    finally:
        auth._request_user.reset(token)
    assert account_registry.get_account(gone) is None
    assert await _stored("del-gone-applied") is None and await _stored("del-gone-unapplied") is None
    assert await _stored("del-kept") is not None


async def _unsend_flips(words: str, at: datetime, dm: str, copy: str) -> list[bool]:
    import messages_unsent
    queue_id = 9_800_000
    async with get_session() as s:
        row = await s.get(Message, (A, _fan(FAN2), _alias(copy)))
        row.raw_json = json.dumps({**json.loads(row.raw_json), "queueId": queue_id})
    await messages_unsent.mark_queue_copies_unsent(A, queue_id, body=words,
                                                   sent_at=at.astimezone(timezone.utc).replace(tzinfo=None))
    rows = [await _message(u) for u in (dm, copy)]
    assert all(r is not None and r.direction == "out" for r in rows), rows
    return [bool(r.is_unsent) for r in rows]


async def _broadcast_copy(ticker: _Ticker, uuid: str, at: datetime, words: str) -> None:
    import messages
    FAKE.add_message(A, FAN2, uuid, at, from_creator=True, text=words, type="BROADCAST")
    await ticker.tick()
    assert await _message(uuid) is not None, "a head the batch omits is walked and its broadcast stored"
    heads = [c for c in fanvue_backend.get_client(A).list_chats(limit=50)["list"]
             if c["lastMessage"]["id"] == _alias(uuid)]
    await messages.reconcile_chats_from_of(A, heads, None)
    row = await _message(uuid)
    assert row is not None and json.loads(row.raw_json)["isFromQueue"] is True, row
    thread = fanvue_backend.get_client(A).get_messages(_fan(FAN2), peek=True)["list"]
    live = fanvue_poll.frame_of(A, _fan(FAN2), {}, next(r for r in thread if r["id"] == _alias(uuid)))
    assert "isFromQueue" not in live["api2_chat_message"], live


async def case_a_live_polled_dm_survives_a_mass_unsend_of_its_words_and_the_broadcast_copy_flips():
    async with _pumping() as ticker:
        dm, copy, at = _uuid(0x9, 0x81), _uuid(0x9, 0x82), _day(40)
        FAKE.add_message(A, FAN1, dm, at, from_creator=True, text="poll words")
        await _broadcast_copy(ticker, copy, at + timedelta(minutes=1), "poll words")
    assert json.loads((await _message(dm)).raw_json)["isFromQueue"] is False
    assert await _unsend_flips("poll words", at, dm, copy) == [False, True]


async def case_a_webhook_dm_survives_a_mass_unsend_of_its_words_and_the_broadcast_copy_flips():
    async with _pumping() as ticker:
        dm, copy, at = _uuid(0x9, 0x83), _uuid(0x9, 0x84), _day(41)
        body = _env(fw.SENT, _msg_data(dm, at, fan=FAN1, text="hook words", sender="creator"))
        assert (await _deliver(body)).status_code == 200
        await _settle()
        await _broadcast_copy(ticker, copy, at + timedelta(minutes=1), "hook words")
    assert json.loads((await _message(dm)).raw_json)["isFromQueue"] is False
    assert await _unsend_flips("hook words", at, dm, copy) == [False, True]


async def case_an_oversize_live_dm_keeps_its_dm_marker_and_survives_the_unsend():
    words = "same huge words " * 5000
    async with _pumping() as ticker:
        dm, copy, at = _uuid(0x9, 0x85), _uuid(0x9, 0x86), _day(42)
        FAKE.add_message(A, FAN1, dm, at, from_creator=True, text=words)
        await _broadcast_copy(ticker, copy, at + timedelta(minutes=1), words)
    got = json.loads((await _message(dm)).raw_json)
    assert got == {"isFromQueue": False}, got
    assert await _unsend_flips(words, at, dm, copy) == [False, True]


async def case_a_dm_the_untyped_chat_list_wrote_first_gets_its_marker_from_the_echo_and_survives():
    import messages
    async with _pumping() as ticker:
        dm, copy, at = _uuid(0x9, 0x87), _uuid(0x9, 0x88), _day(43)
        FAKE.add_message(A, FAN1, dm, at, from_creator=True, text="head words")
        head = next(c for c in fanvue_backend.get_client(A).list_chats(limit=50)["list"]
                    if c["lastMessage"]["id"] == _alias(dm))
        head["lastMessage"].pop("isFromQueue")
        await messages.reconcile_chats_from_of(A, [head], None)
        assert (await _message(dm)).raw_json is None
        assert (await _deliver(_env(fw.SENT, _msg_data(dm, at, fan=FAN1, text="head words")))).status_code == 200
        await _settle()
        await _broadcast_copy(ticker, copy, at + timedelta(minutes=1), "head words")
    assert json.loads((await _message(dm)).raw_json)["isFromQueue"] is False
    assert await _unsend_flips("head words", at, dm, copy) == [False, True]



async def case_an_untyped_poll_echo_never_blocks_the_typed_webhook_dm_marker():
    import messages
    async with _pumping() as ticker:
        dm, copy, at = _uuid(0x9, 0x89), _uuid(0x9, 0x8A), _day(44)
        FAKE.add_message(A, FAN1, dm, at, from_creator=True, text="late words", type="MYSTERY")
        head = next(c for c in fanvue_backend.get_client(A).list_chats(limit=50)["list"]
                    if c["lastMessage"]["id"] == _alias(dm))
        await messages.reconcile_chats_from_of(A, [head], None)
        assert (await _message(dm)).raw_json is None
        await ticker.tick()
        assert (await _message(dm)).raw_json is None
        assert (await _deliver(_env(fw.SENT, _msg_data(dm, at, fan=FAN1, text="late words")))).status_code == 200
        await _settle()
        await _broadcast_copy(ticker, copy, at + timedelta(minutes=1), "late words")
    got = json.loads((await _message(dm)).raw_json)
    assert got == {"isFromQueue": False}, got
    assert await _unsend_flips("late words", at, dm, copy) == [False, True]

if __name__ == "__main__":
    _harness.run()
