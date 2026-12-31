#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_send_message_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import requests  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import ownership  # noqa: E402
import platforms  # noqa: E402
import relay_shim  # noqa: E402
import send_ops  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Message, Transaction, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_dm  # noqa: E402
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _Response, _uuid, iso  # noqa: E402
from fanvue_client import P0  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN1, FAN2 = _uuid(0xF, 1), _uuid(0xF, 2)
FAN_400, FAN_429, FAN_LOST, FAN_OK, FAN_REPLAY, FAN_TIE, FAN_ORDER = (_uuid(0xF, n) for n in range(0x40, 0x47))
FAN_PPV, FAN_EDGE, FAN_PROC, FAN_BLANK, FAN_5XX = (_uuid(0xF, n) for n in range(0x47, 0x4C))
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_CELL = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_ACCOUNTS": f"fanvue:{A}", "OI_EPOCH": "1"}

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
for _n, _f in enumerate((FAN_400, FAN_429, FAN_LOST, FAN_OK, FAN_REPLAY, FAN_TIE, FAN_ORDER, FAN_PPV, FAN_EDGE, FAN_PROC,
                         FAN_BLANK, FAN_5XX)):
    FAKE.add_fan(A, _f, f"fan_{_n}", f"Fan {_n}")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_sender", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_sender", "password": "pw"}).status_code == 200

_frames: list[dict] = []
_real_broadcast = server._broadcast_event


async def _recording_broadcast(event):
    _frames.append(event)
    await _real_broadcast(event)


server._broadcast_event = _recording_broadcast


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


PHOTO, PHOTO2, PROCESSING = (fanvue_ids.to_alias(A, "media", _uuid(0x3, n)) for n in (1, 2, 4))


def _granted(*fans: str):
    return patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ",".join(f"{A}:send_media_message:fan={_fan(f)}" for f in fans)})


def _send(fan_uuid: str, text: str, *, op: str | None = None, extra: dict | None = None,
          headers: dict | None = None):
    headers = {"X-Account-Id": A, **({"X-Op-Id": op} if op else {}), **(headers or {})}
    with patch.dict(os.environ, _CELL) if op else contextlib.nullcontext():
        return _http.post(f"/api/of/v2/chats/{_fan(fan_uuid)}/messages", headers=headers,
                          json={"text": text, **(extra or {})})


def _send_ops_rows() -> int:
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        return db.execute("SELECT COUNT(*) FROM send_ops WHERE account=?", (A,)).fetchone()[0]


def _op_state(fan_uuid: str, op: str) -> str | None:
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        row = db.execute("SELECT state FROM send_ops WHERE account=? AND op_id=?",
                         (A, send_ops.op_id("fanvue", A, "composer", str(_fan(fan_uuid)), op))).fetchone()
    return row[0] if row else None


def _stored(fan_uuid: str) -> list[str]:
    return [m["text"] for m in FAKE.creators[A].messages[fan_uuid] if m["sender"] == A]


async def _out_rows() -> list[Message]:
    async with get_session() as s:
        return (await s.execute(select(Message).where(Message.account_id == A, Message.direction == "out"))
                ).scalars().all()


def _sends(start: int) -> list[tuple]:
    return [c for c in FAKE.calls[start:] if c[0] == "POST" and c[1].endswith("/message")]


async def _refused_with_no_effect(fan_uuid: str, text: str, reason: str, extra: dict | None = None) -> None:
    for op in (None, f"op-{uuid.uuid4().hex}"):
        start, rows, claims = len(FAKE.calls), len(await _out_rows()), _send_ops_rows()
        r = _send(fan_uuid, text, op=op, extra=extra)
        assert (r.status_code, r.json()) == (501, {"detail": reason}), (op, extra, r.status_code, r.text)
        assert FAKE.calls[start:] == [], (op, FAKE.calls[start:])
        assert _send_ops_rows() == claims, op
        assert len(await _out_rows()) == rows, op
        assert not any(f.get("api2_chat_message", {}).get("text") == text for f in _frames), op


_REFUSED_BODIES = (
    ("platform_lacks:message_price", "hi", {"media_files": [PHOTO], "price": 2.99}),
    ("platform_lacks:message_price", "hi", {"media_files": [PHOTO], "price": 2.999}),
    ("platform_lacks:message_price", "hi", {"media_files": [PHOTO], "price": 0.004}),
    ("platform_lacks:message_price", "hi", {"media_files": [PHOTO], "price": 3.001}),
    ("platform_lacks:message_price", "hi", {"price": 5}),
    ("platform_lacks:multiple_previews", "hi", {"media_files": [PHOTO, PHOTO2], "price": 5, "previews": [PHOTO, PHOTO2]}),
    ("platform_lacks:preview_without_price", "hi", {"media_files": [PHOTO], "previews": [PHOTO]}),
    ("platform_lacks:preview_without_price", "hi", {"previews": [PHOTO]}),
    ("platform_lacks:preview_not_in_media", "hi", {"media_files": [PHOTO], "price": 5, "previews": [PHOTO2]}),
    ("platform_lacks:no_locked_media", "hi", {"media_files": [PHOTO], "price": 5, "previews": [PHOTO]}),
    ("platform_lacks:no_locked_media", "hi", {"media_files": [PHOTO, {"id": PHOTO}], "price": 5, "previews": [PHOTO]}),
    ("platform_lacks:media_id", "hi", {"media_files": [{"processId": "p1", "host": "h"}]}),
    ("platform_lacks:media_id", "hi", {"media_files": [{"id": True}]}),
    ("platform_lacks:media_id", "hi", {"media_files": [{"id": 2.9}]}),
    ("platform_lacks:media_id", "hi", {"media_files": [{"id": PHOTO + 0.5}]}),
    ("platform_lacks:text_length", "x" * 5001, {"media_files": [PHOTO]}),
    ("platform_lacks:gif_lookup", "hi", {"giphy_id": "never-read"}),
    ("platform_lacks:gif_lookup", "hi", {"giphy_id": "never-read", "media_files": [PHOTO]}),
    ("platform_lacks:reply_to_message_id", "hi", {"reply_to_message_id": 77}),
    ("platform_lacks:forward_message", "hi", {"is_forward": True}),
    ("platform_lacks:tagged_users", "hi", {"tagged_users": [46901]}),
    ("platform_lacks:locked_text", "hi", {"locked_text": True}),
    ("platform_lacks:text_length", "", {}),
    ("platform_lacks:text_length", "<p></p>", {}),
    ("platform_lacks:text_length", "x" * 5001, {}),
)
_GRANTED_ONLY_BODIES = (
    ("platform_lacks:media_alias", "hi", {"media_files": [PHOTO, 987_654_321], "price": 5, "previews": [PHOTO]}),
)
_UNGRANTED_BODIES = tuple(("not_built:send_media_message", "hi", extra) for extra in (
    {"media_files": [PHOTO]}, {"media_files": [PHOTO, PHOTO2], "price": 5, "previews": [PHOTO]},
    _GRANTED_ONLY_BODIES[0][2]))


async def case_with_no_grant_a_text_send_goes_out_on_both_branches_and_each_unbuilt_field_refuses_before_any_claim():
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
        for op in (None, f"op-{uuid.uuid4().hex}"):
            start = len(FAKE.calls)
            r = _send(FAN2, f"no grant needed {op}", op=op)
            assert r.status_code == 200, (op, r.status_code, r.text)
            assert [c[1] for c in _sends(start)] == [f"/v1/chats/{FAN2}/message"], (op, FAKE.calls[start:])
        assert _stored(FAN2)[-2:] == ["no grant needed None", f"no grant needed {op}"], _stored(FAN2)
        for reason, text, extra in _REFUSED_BODIES + _UNGRANTED_BODIES:
            await _refused_with_no_effect(FAN1, text, reason, extra)


def case_full_ai_drops_only_the_bubble_for_every_paid_refusal():
    platform = platforms.for_account(A)
    paid = {r for r, _t, extra in _REFUSED_BODIES + _GRANTED_ONLY_BODIES + _UNGRANTED_BODIES
            if fanvue_backend.Shim.dm_method(extra) != "send_message" and r != "platform_lacks:text_length"}
    assert len(paid) >= 8, paid
    assert all(gate.part_droppable(platform, r) for r in paid), sorted(r for r in paid if not gate.part_droppable(platform, r))


async def case_the_shim_refuses_before_any_request_and_names_every_composer_field():
    client = fanvue_backend.get_client(A)
    start = len(FAKE.calls)
    for reason, text, extra in _REFUSED_BODIES:
        try:
            client.send_message(_fan(FAN1), text, **extra)
        except fanvue_backend.FanvueRefused as e:
            assert e.reason == reason, (extra, e.reason)
        else:
            raise AssertionError(f"{extra} was sent")
    try:
        client.send_message(_fan(FAN1), "hi", a_new_composer_field=1)
    except TypeError:
        pass
    else:
        raise AssertionError("an unknown send field was dropped silently")
    assert FAKE.calls[start:] == [], FAKE.calls[start:]


async def case_both_shims_share_the_outbound_guard_and_fanvue_fails_closed_without_it():
    import fansly_shim
    from of_client import OUTBOUND_TEXT_GUARD

    client = fanvue_backend.get_client(A)
    token = OUTBOUND_TEXT_GUARD.set(lambda t: t.replace("badword", "***"))
    try:
        sent = client.send_message(_fan(FAN_OK), "say badword")
        assert fansly_shim._guard_outbound("say badword") == "say ***"
        assert relay_shim.outbound_text("say badword") == "say ***"
        assert relay_shim.outbound_text("<p>a&nbsp;b</p>") == fansly_shim._guard_outbound("<p>a&nbsp;b</p>") == "a b"
    finally:
        OUTBOUND_TEXT_GUARD.reset(token)
    assert sent["text"] == "say ***" and _stored(FAN_OK)[-1] == "say ***", (sent, _stored(FAN_OK))
    start = len(FAKE.calls)

    def broken(_text):
        raise ImportError("the guard's own lazy import broke")

    token = OUTBOUND_TEXT_GUARD.set(broken)
    try:
        for send in (lambda: fansly_shim._guard_outbound("leak?"), lambda: client.send_message(_fan(FAN_OK), "leak?")):
            try:
                send()
            except ImportError:
                pass
            else:
                raise AssertionError("text passed a guard that raised")
    finally:
        OUTBOUND_TEXT_GUARD.reset(token)
    with patch.dict(sys.modules, {"of_client": None}):
        assert fansly_shim._guard_outbound("plain") == "plain"
        try:
            client.send_message(_fan(FAN_OK), "unguarded")
        except ImportError:
            pass
        else:
            raise AssertionError("the Fanvue send went out without the outbound guard")
    assert FAKE.calls[start:] == [], FAKE.calls[start:]
    assert relay_shim.plain_text("<p>a&nbsp;b</p>") == "a b" and relay_shim.plain_text("x") == "x"


async def case_exactly_5000_characters_sends():
    r = _send(FAN_OK, "y" * 5000)
    assert r.status_code == 200, (r.status_code, r.text)
    assert _stored(FAN_OK)[-1] == "y" * 5000


async def case_a_composer_send_reaches_its_fan_once_at_p0():
    client = fanvue_backend.get_client(A)
    seen: list[int] = []
    real_priority = client.api.priority
    client.api.priority = lambda: seen.append(real_priority()) or seen[-1]
    start = len(FAKE.calls)
    try:
        r = _send(FAN1, "granted hello", headers={"X-Priority": "background", "X-Op-Id": "granted-ppv"})
        assert r.status_code == 200, (r.status_code, r.text)
    finally:
        client.api.priority = real_priority
    sends = _sends(start)
    assert [(c[1], c[2]) for c in sends] == [(f"/v1/chats/{FAN1}/message", {"text": "granted hello"})], sends
    assert seen and set(seen) == {P0}, ("the composer send did not enter Admission at P0", seen)
    body = r.json()
    assert (body["text"], body["fromUser"], body["price"]) == ("granted hello", {"id": A}, 0), body
    sent = FAKE.creators[A].messages[FAN1][-1]
    assert fanvue_ids.to_uuid(A, "message", body["id"]) == sent["uuid"], (body["id"], sent)


class _Lost:
    def __init__(self, real) -> None:
        self.real = real

    def request(self, method: str, url: str, **kw):
        r = self.real.request(method, url, **kw)
        if method == "POST" and url.endswith("/message"):
            raise requests.ReadTimeout("read timed out")
        return r


async def case_an_anchored_send_replays_its_op_without_a_second_post():
    op = f"op-{uuid.uuid4().hex}"
    start = len(FAKE.calls)
    first = _send(FAN_REPLAY, "once", op=op)
    again = _send(FAN_REPLAY, "once", op=op)
    assert first.status_code == 200 and again.status_code == 200, (first.text, again.text)
    assert again.json()["id"] == first.json()["id"], (first.json(), again.json())
    assert len(_sends(start)) == 1 and _stored(FAN_REPLAY) == ["once"], _sends(start)
    assert _op_state(FAN_REPLAY, op) == "sent"


async def case_a_400_and_a_429_on_the_dm_post_are_refusals_and_a_same_op_retry_sends_once():
    path = f"/v1/chats/{FAN_400}/message"
    FAKE.fail(400, {"error": "contactability"}, path=path)
    r = _send(FAN_400, "plain 400")
    assert r.status_code == 502 and r.json()["detail"]["upstream_status"] == 400, r.text
    op = f"op-{uuid.uuid4().hex}"
    FAKE.fail(400, {"error": "contactability"}, path=path)
    r = _send(FAN_400, "anchored 400", op=op)
    assert r.status_code == 502 and _op_state(FAN_400, op) == "refused", (r.text, _op_state(FAN_400, op))
    assert _stored(FAN_400) == []
    r = _send(FAN_400, "anchored 400", op=op)
    assert r.status_code == 200 and _op_state(FAN_400, op) == "sent", r.text
    assert _stored(FAN_400) == ["anchored 400"], _stored(FAN_400)
    path = f"/v1/chats/{FAN_429}/message"
    for n, op in enumerate((None, f"op-{uuid.uuid4().hex}")):
        FAKE.fail(429, {"error": "rate_limited"}, path=path, headers={"Retry-After": "1"})
        start = len(FAKE.calls)
        r = _send(FAN_429, f"after 429 {n}", op=op)
        assert r.status_code == 200, (op, r.text)
        assert len(_sends(start)) == 2, _sends(start)
        assert op is None or _op_state(FAN_429, op) == "sent"
    assert _stored(FAN_429) == ["after 429 0", "after 429 1"], _stored(FAN_429)


async def case_a_lost_response_never_sends_twice_and_holds_the_anchored_op_uncertain():
    client = fanvue_backend.get_client(A)
    op = f"op-{uuid.uuid4().hex}"
    with patch.object(client.api, "transport", _Lost(client.api.transport)):
        r = _send(FAN_LOST, "lost plain")
        assert r.status_code == 502, r.text
        r = _send(FAN_LOST, "lost anchored", op=op)
        assert r.status_code == 502 and _op_state(FAN_LOST, op) == "uncertain", (r.text, _op_state(FAN_LOST, op))
    start = len(FAKE.calls)
    r = _send(FAN_LOST, "lost anchored", op=op)
    assert r.status_code == 409 and _sends(start) == [], (r.status_code, r.text)
    assert _stored(FAN_LOST) == ["lost plain", "lost anchored"], _stored(FAN_LOST)
    send_ops.resolve(A, send_ops.op_id("fanvue", A, "composer", str(_fan(FAN_LOST)), op), True, "test")


class _Blank(_Lost):
    def request(self, method: str, url: str, **kw):
        r = self.real.request(method, url, **kw)
        return _Response(201, {}) if method == "POST" and url.endswith("/message") else r


async def case_an_accepted_send_with_no_message_id_reads_may_have_sent_not_try_again():
    client = fanvue_backend.get_client(A)
    with patch.object(client.api, "transport", _Blank(client.api.transport)):
        r = _send(FAN_BLANK, "accepted blank")
    assert r.status_code == 502 and "retry-after" not in r.headers, (r.status_code, r.headers, r.text)
    detail = r.json()["detail"]
    assert (detail["upstream_status"], detail["upstream_body"], detail["op_state"]) == \
        (201, "no_message_uuid", "uncertain"), detail
    assert "try again" not in detail["message"].lower(), detail
    assert _stored(FAN_BLANK) == ["accepted blank"], _stored(FAN_BLANK)


class _StoredThenFailed(_Lost):
    def __init__(self, real, status: int) -> None:
        super().__init__(real)
        self.status = status

    def request(self, method: str, url: str, **kw):
        r = self.real.request(method, url, **kw)
        return _Response(self.status, {"error": "boom"}) if method == "POST" and url.endswith("/message") else r


def case_an_unclaimed_dm_with_an_unknown_outcome_reads_uncertain_and_one_that_never_left_does_not():
    client = fanvue_backend.get_client(A)
    real = client.api.transport
    for n, (wire, upstream) in enumerate(((_StoredThenFailed(real, 500), 500), (_StoredThenFailed(real, 503), 503),
                                          (_Lost(real), None))):
        start, before = len(FAKE.calls), _stored(FAN_5XX)
        with patch.object(client.api, "transport", wire):
            r = _send(FAN_5XX, f"stored then failed {n}")
        detail = r.json()["detail"]
        assert (r.status_code, detail["upstream_status"], detail.get("op_state")) == (502, upstream, "uncertain"), r.text
        assert "retry-after" not in r.headers and "may have sent" in detail["message"], (r.headers, detail)
        assert len(_sends(start)) == 1 and _stored(FAN_5XX) == [*before, f"stored then failed {n}"], _sends(start)
    stored = _stored(FAN_5XX)
    FAKE.fail(requests.ConnectTimeout("connect timed out"), path=f"/v1/chats/{FAN_5XX}/message")
    r = _send(FAN_5XX, "never left")
    assert (r.status_code, r.json()) == (502, {"detail": {
        "error": "fanvue_unreachable", "message": "Can't reach Fanvue right now",
        "upstream_status": "proxy_unreachable"}}), r.text

    def spent(*_a, **_k):
        raise fanvue_backend.FanvueRateLimited("POST", "/v1/chats/{user_uuid}/message", None, "admission")
    start = len(FAKE.calls)
    with patch.object(client.api.admission(), "admit", spent):
        r = _send(FAN_5XX, "never admitted")
    assert (r.status_code, r.json()["detail"]["upstream_status"]) == (503, 429), r.text
    assert "op_state" not in r.json()["detail"] and _sends(start) == [] and _stored(FAN_5XX) == stored
    FAKE.fail(500, {"error": "boom"}, path=f"/v1/chats/{FAN_5XX}/messages")
    r = _http.get(f"/api/of/v2/chats/{_fan(FAN_5XX)}/messages", headers={"X-Account-Id": A}, params={"limit": 10})
    assert (r.status_code, r.json()) == (502, {"detail": {
        "upstream_status": 500, "upstream_body": "upstream_error", "message": "Fanvue returned an error"}}), r.text


def case_cell_broadcast_passes_the_cell_guard_and_still_refuses_a_fan_set_before_upstream():
    start = len(FAKE.calls)
    with patch.dict(os.environ, _CELL):
        assert gate.broadcast_cell_refusal("send_mass_message") is None
        response = _http.post("/api/of/v2/messages/queue", headers={"X-Account-Id": A, "X-Op-Id": "cell-fan-set"},
                              json={"text": "fixture broadcast", "user_ids": [_fan(FAN1)]})
    assert response.status_code == 501, response.text
    assert response.json()["detail"] == "platform_lacks:send_mass_message:audience_lists"
    assert FAKE.calls[start:] == []


async def case_two_sends_in_one_millisecond_get_ordered_aliases_and_a_poll_first_alias_is_kept():
    client = fanvue_backend.get_client(A)
    now_ns = (time.time_ns() // 1_000_000 + 10_000) * 1_000_000
    with patch.object(time, "time_ns", lambda: now_ns):
        first = client.send_message(_fan(FAN_TIE), "tie one")["id"]
        second = client.send_message(_fan(FAN_TIE), "tie two")["id"]
    assert fanvue_ids.sent_ms(first) == fanvue_ids.sent_ms(second) == now_ns // 1_000_000, (first, second)
    assert first < second, (first, second)
    uuids = [m["uuid"] for m in FAKE.creators[A].messages[FAN_TIE]]
    assert [fanvue_ids.to_uuid(A, "message", a) for a in (first, second)] == uuids[-2:]

    class _PollFirst:
        def __init__(self, real) -> None:
            self.real = real

        def request(self, method: str, url: str, **kw):
            r = self.real.request(method, url, **kw)
            if method == "POST" and url.endswith("/message"):
                polled.append(fanvue_ids.to_alias(A, "message", r.json()["messageUuid"],
                                                  sent_at_ms=now_ns // 1_000_000 - 5))
            return r

    polled: list[int] = []
    with patch.object(client.api, "transport", _PollFirst(client.api.transport)):
        third = client.send_message(_fan(FAN_TIE), "polled first")["id"]
    assert [third] == polled and fanvue_ids.sent_ms(third) == now_ns // 1_000_000 - 5, (third, polled)
    thread = client.get_messages(_fan(FAN_TIE), limit=10)["list"]
    assert {m["text"]: m["id"] for m in thread} == {"tie one": first, "tie two": second, "polled first": third}


async def case_dm_receipt_uses_fanvues_sent_at_for_the_response_and_alias():
    client = fanvue_backend.get_client(A)
    transport = client.api.transport
    at = "2026-11-25T09:12:34.567Z"

    class WithProviderTime:
        def request(self, method, url, **kw):
            response = transport.request(method, url, **kw)
            if method == "POST" and url.endswith("/message") and response.status_code == 201:
                return _Response(201, {**response.json(), "sentAt": at})
            return response

    with patch.object(client.api, "transport", WithProviderTime()):
        receipt = _send(FAN_OK, "server timestamp", op="provider-time")
    assert receipt.status_code == 200 and receipt.json()["createdAt"] == at, receipt.text
    mid = receipt.json()["id"]
    assert fanvue_ids.sent_ms(mid) == fanvue_ids.iso_ms(at)


async def case_the_thread_orders_by_provider_time_when_a_send_alias_was_minted_late():
    client = fanvue_backend.get_client(A)
    sent = client.send_message(_fan(FAN_ORDER), "creator first")["id"]
    at = fanvue_ids.sent_ms(sent)
    FAKE.creators[A].messages[FAN_ORDER][-1]["sentAt"] = iso(datetime.fromtimestamp((at - 10_000) / 1000, timezone.utc))
    FAKE.add_message(A, FAN_ORDER, str(uuid.uuid4()), datetime.fromtimestamp((at - 5_000) / 1000, timezone.utc),
                     from_creator=False, text="fan second")
    thread = client.get_messages(_fan(FAN_ORDER), limit=10)["list"]
    assert [m["text"] for m in thread] == ["fan second", "creator first"], thread
    assert thread[1]["id"] == sent and thread[0]["id"] < sent, thread
    assert client.get_messages(_fan(FAN_ORDER), limit=10)["list"] == thread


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


_IDLE = {"Event.wait", "_Ticker.sleep", "_ws_pump_for_account"}


async def _drain() -> None:
    for _ in range(20):
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()
                and getattr(t.get_coro(), "__qualname__", "") not in _IDLE]
        if not busy:
            return
        await asyncio.wait(busy, timeout=10)


async def _pump_one_tick() -> None:
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        await ticker.tick()
        await _drain()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def case_the_send_id_is_the_alias_the_next_poll_echo_resolves_to_and_the_thread_shows_one():
    ticker = _Ticker()
    fanvue_backend.poll_sleep = ticker.sleep
    task = asyncio.create_task(server._ws_pump_for_account(A))
    try:
        await ticker.parked()
        _frames.clear()
        r = await asyncio.to_thread(_send, FAN1, "one outbound only")
        assert r.status_code == 200, (r.status_code, r.text)
        sent_id = r.json()["id"]
        await ticker.tick()
        await _drain()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    echoes = [f["api2_chat_message"] for f in _frames if f.get("api2_chat_message", {}).get("text") == "one outbound only"]
    assert [e["id"] for e in echoes] == [sent_id], (sent_id, echoes)
    assert echoes[0]["chatUserId"] == _fan(FAN1) and "fromUser" not in echoes[0], echoes[0]
    ours = [m for m in await _out_rows() if m.body == "one outbound only"]
    assert [(m.message_id, m.fan_id) for m in ours] == [(sent_id, _fan(FAN1))], [(m.message_id, m.fan_id) for m in ours]
    thread = _http.get(f"/api/of/v2/chats/{_fan(FAN1)}/messages", headers={"X-Account-Id": A},
                       params={"limit": 20}).json()["list"]
    shown = [m["id"] for m in thread if m["text"] == "one outbound only"]
    assert shown == [sent_id], (sent_id, shown)


async def case_every_paid_refusal_beats_the_grant_and_the_grant_alone_never_opens_them():
    with _granted(FAN1):
        for reason, text, extra in _REFUSED_BODIES + _GRANTED_ONLY_BODIES:
            await _refused_with_no_effect(FAN1, text, reason, extra)
        client = fanvue_backend.get_client(A)
        start = len(FAKE.calls)
        for reason, text, extra in _GRANTED_ONLY_BODIES:
            try:
                client.send_message(_fan(FAN1), text, **extra)
            except fanvue_backend.FanvueRefused as e:
                assert e.reason == reason, (extra, e.reason)
            else:
                raise AssertionError(f"{extra} was sent")
        assert FAKE.calls[start:] == [], FAKE.calls[start:]


def _priorities(client):
    seen: list[int] = []
    real = client.api.priority
    client.api.priority = lambda: seen.append(real()) or seen[-1]
    return seen, lambda: setattr(client.api, "priority", real)


async def case_ppv_without_operation_id_is_refused_before_any_upstream_call():
    start, claims = len(FAKE.calls), _send_ops_rows()
    with _granted(FAN_EDGE):
        r = _send(FAN_EDGE, "missing operation id", extra={"media_files": [PHOTO], "price": 5})
    assert (r.status_code, r.json()) == (409, {"detail": {"error": "no_anchor"}}), r.text
    assert (FAKE.calls[start:], _send_ops_rows()) == ([], claims)


async def case_a_granted_ppv_reaches_the_fake_in_cents_with_its_preview_and_echoes_unpaid_with_no_sale():
    client = fanvue_backend.get_client(A)
    seen, restore = _priorities(client)
    start = len(FAKE.calls)
    try:
        with _granted(FAN_PPV):
            r = _send(FAN_PPV, "unlock me", extra={"media_files": [PHOTO, PHOTO2], "price": 7.5, "previews": [PHOTO2]},
                      headers={"X-Priority": "background", "X-Op-Id": "granted-ppv"})
    finally:
        restore()
    assert r.status_code == 200, (r.status_code, r.text)
    calls = [(c[0], c[1]) for c in FAKE.calls[start:]]
    assert calls == [("GET", f"/v1/media/{_uuid(0x3, 1)}"), ("GET", f"/v1/media/{_uuid(0x3, 2)}"),
                     ("POST", f"/v1/chats/{FAN_PPV}/message")], calls
    assert _sends(start)[0][2] == {"text": "unlock me", "mediaUuids": [_uuid(0x3, 1), _uuid(0x3, 2)], "price": 750,
                                   "mediaPreviewUuid": _uuid(0x3, 2)}, _sends(start)
    assert seen and set(seen) == {P0}, ("the media read left the composer's priority", seen)
    body = r.json()
    assert (body["price"], body["isFree"], [m["id"] for m in body["media"]]) == (7.5, False, [PHOTO, PHOTO2]), body
    assert (body["isOpened"], body["previews"]) == (False, [PHOTO2]), body
    history = next(m for m in client.get_messages(_fan(FAN_PPV), limit=5)["list"] if m["id"] == body["id"])
    assert (history["isOpened"], history["previews"]) == (False, [PHOTO2]), history
    await _pump_one_tick()
    async with get_session() as s:
        row = (await s.execute(select(Message).where(Message.account_id == A, Message.message_id == body["id"]))
               ).scalar_one()
        sales = (await s.execute(select(Transaction).where(Transaction.account_id == A))).scalars().all()
    assert (row.price_cents, bool(row.is_paid)) == (750, False), (row.price_cents, row.is_paid)
    assert sales == [], sales


async def case_media_still_processing_is_a_retryable_failure_and_the_same_op_sends_once_it_is_ready():
    op = f"op-{uuid.uuid4().hex}"
    with _granted(FAN_PROC):
        start = len(FAKE.calls)
        r = _send(FAN_PROC, "soon", op=op, extra={"media_files": [PROCESSING]})
        assert r.status_code >= 500 and "platform_lacks" not in r.text, (r.status_code, r.text)
        assert _sends(start) == [] and _op_state(FAN_PROC, op) == "refused", (_sends(start), _op_state(FAN_PROC, op))
        try:
            fanvue_backend.get_client(A).send_message(_fan(FAN_PROC), "soon", media_files=[PROCESSING])
        except fanvue_backend.FanvueUnavailable as e:
            assert not getattr(e, "reason", "").startswith("platform_lacks:"), e
        else:
            raise AssertionError("a processing upload was sent")
        vault = next(v for v in FAKE.creators[A].vault if v["uuid"] == _uuid(0x3, 4))
        vault["status"] = "ready"
        try:
            r = _send(FAN_PROC, "soon", op=op, extra={"media_files": [PROCESSING]})
        finally:
            vault["status"] = "processing"
    assert r.status_code == 200 and _op_state(FAN_PROC, op) == "sent", (r.status_code, r.text)
    assert len(_sends(start)) == 1, _sends(start)


async def case_a_media_send_refuses_a_fan_its_grant_does_not_name_at_the_shim_before_any_request():
    client = fanvue_backend.get_client(A)
    start = len(FAKE.calls)
    with _granted(FAN2):
        for call in (lambda: client.send_media_message(_fan(FAN1), "hi", media_files=[PHOTO]),
                     lambda: client.send_message(_fan(FAN1), "hi", media_files=[PHOTO, PHOTO2], price=5, previews=[PHOTO])):
            try:
                call()
            except relay_shim.LiveCheckRefused as e:
                assert e.reason == "not_built:send_media_message" and send_ops.pre_wire(e), e
            else:
                raise AssertionError("a Fan no grant names got media")
    assert FAKE.calls[start:] == [], FAKE.calls[start:]


async def case_the_shim_reads_previews_like_media_and_sends_the_matched_attachments_uuid():
    media, previews = [{"id": PHOTO}, PHOTO2], [{"id": PHOTO2}]
    assert (fanvue_dm._media_ids(media), fanvue_dm._media_ids(previews)) == ([PHOTO, PHOTO2], [PHOTO2])
    assert fanvue_backend.Shim.paid_refusal(media, 3, previews) is None
    assert fanvue_backend.Shim.alias_refusal(A, {"media_files": media}) is None
    for bad in ([True], [2.9], [{"id": False}], [{"id": "2.9"}], "12", [0], [-1]):
        assert fanvue_dm._media_ids(bad) is None, bad
    client = fanvue_backend.get_client(A)
    with _granted(FAN_PPV):
        start = len(FAKE.calls)
        client.send_media_message(_fan(FAN_PPV), "dict ids", price=3, media_files=media, previews=previews)
        assert _sends(start)[0][2] == {"text": "dict ids", "mediaUuids": [_uuid(0x3, 1), _uuid(0x3, 2)], "price": 300,
                                       "mediaPreviewUuid": _uuid(0x3, 2)}, _sends(start)
        start = len(FAKE.calls)
        for previews, reason in (([{"id": PHOTO2}], "platform_lacks:preview_not_in_media"),
                                 ([{"name": "x"}], "platform_lacks:media_id")):
            try:
                client.send_media_message(_fan(FAN_PPV), "hi", price=5, media_files=[{"id": PHOTO}], previews=previews)
            except Exception as e:
                assert getattr(e, "reason", None) == reason, (previews, type(e).__module__, repr(e))
            else:
                raise AssertionError(f"{previews} was sent")
    assert FAKE.calls[start:] == [], FAKE.calls[start:]


async def case_off_cells_a_paid_media_send_keeps_its_op_and_never_reposts_a_lost_response():
    client = fanvue_backend.get_client(A)
    op, media = f"op-{uuid.uuid4().hex}", {"media_files": [PHOTO], "price": 5}
    assert not send_ops.cells()
    with _granted(FAN_EDGE):
        start = len(FAKE.calls)
        missing = _send(FAN_EDGE, "lost media", extra=media)
        assert (missing.status_code, missing.json()) == (409, {"detail": {"error": "no_anchor"}}), missing.text
        assert _sends(start) == [], _sends(start)
        with patch.object(client.api, "transport", _Lost(client.api.transport)):
            r = _send(FAN_EDGE, "lost media", extra=media, headers={"X-Op-Id": op})
        assert r.status_code == 502 and _op_state(FAN_EDGE, op) == "uncertain", (r.text, _op_state(FAN_EDGE, op))
        start = len(FAKE.calls)
        r = _send(FAN_EDGE, "lost media", extra=media, headers={"X-Op-Id": op})
    assert r.status_code == 409 and _sends(start) == [], (r.status_code, r.text, _sends(start))
    assert _stored(FAN_EDGE) == ["lost media"], _stored(FAN_EDGE)
    send_ops.resolve(A, send_ops.op_id("fanvue", A, "composer", str(_fan(FAN_EDGE)), op), True, "test")


async def case_only_an_exact_zero_is_free_a_price_is_whole_cents_from_3_and_wire_and_receipt_carry_the_same_cents():
    media = [PHOTO, PHOTO2]
    for bad in (3.001, 3.0000001, 2.99, 0.5, 1e-8, 0.004, -1, 1e308, float("nan"), float("inf"), True, "abc", "3.001"):
        assert fanvue_backend.Shim.paid_refusal(media, bad, []) == "platform_lacks:message_price", bad
    assert [fanvue_dm._price_cents(p) for p in (0, None, 0.0, "0", 19.99, 3.10, 1000, "4.5")] == [0, 0, 0, 0, 1999, 310, 100000, 450]
    assert all(fanvue_dm._price_cents(c / 100) == c for c in range(0, 2_000_001, 7))
    with _granted(FAN1):
        for price in (3.001, 1e-8, 1e308):
            start, claims = len(FAKE.calls), _send_ops_rows()
            r = _send(FAN1, "price", extra={"media_files": media, "price": price})
            assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:message_price"}), (price, r.text)
            assert (FAKE.calls[start:], _send_ops_rows()) == ([], claims), price
        for bare in ({"media_files": [True]}, {"media_files": [2.0]}, {"media_files": media, "previews": [True]},
                     {"media_files": media, "previews": [2.0]}, {"media_files": ["2.9"]}, {"media_files": [str(PHOTO)]}):
            start, claims = len(FAKE.calls), _send_ops_rows()
            r = _send(FAN1, "bare", extra={"price": 5, **bare})
            assert r.status_code == 422 and (FAKE.calls[start:], _send_ops_rows()) == ([], claims), (bare, r.text)
    with _granted(FAN_PPV):
        for price, cents in ((19.99, 1999), (3.10, 310), (250, 25000)):
            start = len(FAKE.calls)
            r = _send(FAN_PPV, "exact", headers={"X-Op-Id": f"exact-{cents}"}, extra={"media_files": media, "price": price})
            assert r.status_code == 200 and _sends(start)[0][2]["price"] == cents, (price, r.text, _sends(start))
            assert round(r.json()["price"] * 100) == cents, (price, r.json())


async def case_the_resale_guard_sees_dict_attachments_by_their_strict_id():
    seen = []

    async def verdict(_account, _fan_id, vault_ids, previews, **_):
        seen.append((vault_ids, previews))
        return ownership.ResaleVerdict(ownership.RESALE_OWNED_VIDEO, [PHOTO2], [], 0)

    start = len(FAKE.calls)
    with _granted(FAN_EDGE), patch.object(ownership, "resale_verdict", verdict):
        r = _send(FAN_EDGE, "resale", headers={"X-Op-Id": "resale-ppv"}, extra={"media_files": [{"id": PHOTO}, PHOTO2], "price": 5, "previews": [PHOTO]})
    assert r.status_code == 409 and _sends(start) == [], (r.status_code, r.text)
    assert seen == [([PHOTO, PHOTO2], [PHOTO])], seen
    body = server.SendMessageBody(text="of", price=5, media_files=[{"id": 11}, 12], previews=[12])
    with patch.object(server.platforms, "for_account", return_value=platforms.ONLYFANS), \
            patch.object(ownership, "resale_verdict", verdict), contextlib.suppress(server.HTTPException):
        await server._reject_if_resale("of-account", 1, body)
    assert seen[1:] == [([12], [12])], seen


def case_every_shim_that_routes_a_dm_off_send_message_owns_its_alias_check():
    routed = [p.key for p in platforms.ALL if p.backend is not None and hasattr(p.backend.Shim, "dm_method")]
    assert routed == ["fanvue"], routed
    assert all(callable(getattr(platforms.get(k).backend.Shim, "alias_refusal", None)) for k in routed)
    for payload, method in (({"text": "t"}, "send_message"), ({"media_files": [PHOTO]}, "send_media_message"),
                            ({"price": 5}, "send_media_message")):
        assert gate.dm_method(platforms.for_account(A), payload) == method, payload
    assert gate.dm_method(platforms.ONLYFANS, {"media_files": [1], "price": 5}) == "send_message"


async def case_ready_media_of_a_type_a_dm_cannot_carry_is_a_named_refusal_not_a_retry():
    doc = _uuid(0x3, 0x30)
    FAKE.add_vault_media(A, doc, datetime.now(timezone.utc), media_type="document")
    op = f"op-{uuid.uuid4().hex}"
    with _granted(FAN_PROC):
        start = len(FAKE.calls)
        r = _send(FAN_PROC, "a doc", op=op, extra={"media_files": [fanvue_ids.to_alias(A, "media", doc)]})
    assert r.status_code == 501 and "platform_lacks:media_type" in r.text, (r.status_code, r.text)
    assert _sends(start) == [] and _op_state(FAN_PROC, op) == "refused", (_sends(start), _op_state(FAN_PROC, op))


async def case_cell_mode_unclaimed_fanvue_dm_refuses_before_wire_and_legacy_refresh_checks_placement():
    import json
    import cell_mode
    from fanvue_client import FanvueGrantBusy
    from pathlib import Path
    import tempfile

    with patch.dict(os.environ, _CELL):
        start = len(FAKE.calls)
        r = _send(FAN_EDGE, "unclaimed text")
        assert r.status_code == 409 and r.json()["detail"]["error"] == "unclaimed_send", (r.status_code, r.text)
        assert _sends(start) == [], _sends(start)

    with tempfile.TemporaryDirectory() as tmp:
        pl = Path(tmp) / "placement.json"
        doc = {"schema": 1, "agency": "acme", "accounts": {f"fanvue:{A}": "s00"},
               "cells": {"s00": {"role": "data", "legacy": True, "state": "live", "epoch": 1}}}
        pl.write_text(json.dumps(doc))
        env = {"OI_LEGACY_CELL": "acme", "OI_CELL_ID": "s00", "OI_EPOCH": "1", "OI_ACCOUNTS": f"fanvue:{A}"}
        with patch.dict(os.environ, env), patch.object(cell_mode, "LEGACY_PLACEMENT_PATH", pl):
            os.environ.pop("OI_CELL_MAP", None)
            with fanvue_backend._refresh_scope(A) as check_owner:
                assert check_owner is not None
                check_owner()
                doc["accounts"][f"fanvue:{A}"] = "s01"
                pl.write_text(json.dumps(doc))
                try:
                    check_owner()
                    raise AssertionError("stale legacy owner was allowed to refresh")
                except FanvueGrantBusy as e:
                    assert e.code == "not_owner"


if __name__ == "__main__":
    _harness.run()
