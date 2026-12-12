#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
_harness.make_client()

import asyncio  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import audit_log  # noqa: E402
import dm_rate  # noqa: E402
import img_api  # noqa: E402
import of_write  # noqa: E402
import relay_hooks  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402
from of_client import OFDeniedError  # noqa: E402

_harness.unpace_of_writes(of_write.of_write_paced)
import _send_kill_cell as cell  # noqa: E402
import server  # noqa: E402

A = "520025"

account_registry.get_account = lambda aid: {"id": aid, "nickname": aid} if aid == A else None
account_registry.list_accounts = lambda: [{"id": A, "has_session": True}]
account_registry.is_account = lambda aid: aid == A
account_registry.account_ids = lambda: frozenset((A,))
account_registry.get_active_account_id = lambda: A
account_registry.get_platform = lambda aid: "onlyfans"
_fans = iter(range(25001, 26000))


async def _setup() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        s.add(boss)
        s.add(Account(id=A, nickname=A))
        await s.flush()
        s.add(UserAccount(user_id=boss.id, account_id=A))


asyncio.run(_setup())


async def _nop(*_a, **_kw):
    return None


class _SendOnly:
    def __init__(self) -> None:
        self.sent: list[tuple] = []

    def send_message(self, chat_id, **kw):
        self.sent.append((chat_id, kw.get("text")))
        return {"id": 925001, "text": kw.get("text") or "", "createdAt": "2026-12-12T00:00:00Z"}


class _Lanes:
    def __init__(self) -> None:
        self.entered: list[str] = []
        self._real = server._lane_entered

    def __call__(self, account_id, priority, waited, bg_held):
        self.entered.append(priority)
        return self._real(account_id, priority, waited, bg_held)


async def _send(of, body: dict, fan: int | None = None, headers: dict | None = None):
    fan = next(_fans) if fan is None else fan
    lanes, failed = _Lanes(), []
    with patch.object(server, "_load_client", lambda _aid: of), patch.object(server, "_lane_entered", lanes), \
            patch.object(audit_log, "_write_action", _nop), patch.object(server, "publish_chat_responded", _nop), \
            patch.object(attribution, "write_outbound_attribution", _nop), \
            patch.object(img_api, "_pin_sent_media", lambda *_a: None), \
            patch.object(relay_hooks, "fire_send_failed", lambda *a: failed.append(a)):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as c:
            r = await c.post("/auth/login", json={"username": "boss", "password": "pw"})
            assert r.status_code == 200, r.text
            r = await c.post(f"/api/of/v2/chats/{fan}/messages", json=body,
                             headers={"x-account-id": A, **(headers or {})})
    return r, lanes.entered, failed


def _upn(r: httpx.Response) -> int:
    parts = dict(p.strip().split(";dur=") for p in r.headers.get("server-timing", "").split(",") if ";dur=" in p)
    return int(parts["upn"])


def _posts(http: cell.FakeHttp) -> list[tuple]:
    return [c for c in http.calls if c[0] == "POST"]


async def case_text_send_makes_one_of_call_before_the_ack() -> None:
    http, fan = cell.FakeHttp(), next(_fans)
    r, lanes, _ = await _send(cell.client(http), {"text": "hi there"}, fan)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == http.accepts[0]["id"], r.json()
    assert [(m, u) for m, u, _ in http.calls] == [("POST", f"/chats/{fan}/messages")], http.calls
    assert _upn(r) == 1, r.headers.get("server-timing")
    assert lanes == ["user"], lanes


async def case_prepare_still_shapes_the_body_and_counts_the_dm() -> None:
    http, fan, recorded = cell.FakeHttp(), next(_fans), []
    real = dm_rate.record
    with patch.object(dm_rate, "record", lambda aid: (recorded.append(aid), real(aid))):
        r, _, _ = await _send(cell.client(http), {"text": "hey you", "reply_to_message_id": 77}, fan)
    assert r.status_code == 200, r.text
    assert _posts(http)[0][2] == {
        "text": "<p>hey you</p>", "lockedText": False, "mediaFiles": [], "price": 0, "previews": [], "rfTag": [],
        "rfGuest": [], "rfPartner": [], "isForward": False, "replyToMessageId": 77,
    }, _posts(http)
    assert recorded == [cell.AID], recorded


async def case_media_send_makes_one_of_call() -> None:
    http = cell.FakeHttp()
    r, lanes, _ = await _send(cell.client(http), {"text": "look", "media_files": [41, 42]})
    assert r.status_code == 200, r.text
    assert len(http.calls) == 1 and http.calls[0][2]["mediaFiles"] == [41, 42], http.calls
    assert _upn(r) == 1 and lanes == ["user"], (r.headers.get("server-timing"), lanes)


async def case_ppv_send_makes_one_of_call() -> None:
    http = cell.FakeHttp()
    r, lanes, _ = await _send(cell.client(http), {"text": "unlock", "media_files": [43], "previews": [43],
                                                  "price": 9}, headers={"x-op-id": "ppv-25"})
    assert r.status_code == 200, r.text
    assert len(http.calls) == 1, http.calls
    assert (http.calls[0][2]["price"], http.calls[0][2]["previews"]) == (9, [43]), http.calls
    assert _upn(r) == 1 and lanes == ["user"], (r.headers.get("server-timing"), lanes)


async def case_send_only_client_makes_one_call() -> None:
    of = _SendOnly()
    r, lanes, _ = await _send(of, {"text": "plain"})
    assert r.status_code == 200, r.text
    assert len(of.sent) == 1 and of.sent[0][1] == "plain", of.sent
    assert _upn(r) == 1 and lanes == ["user"], (r.headers.get("server-timing"), lanes)


async def case_of_error_reaches_the_chatter_as_today() -> None:
    http = cell.FakeHttp(cell.status(400))
    r, _, failed = await _send(cell.client(http), {"text": "nope"})
    assert r.status_code == 502, r.text
    assert r.json()["detail"] == {"upstream_status": 400,
                                  "upstream_body": '{"error": {"code": 400, "message": "no"}}'}, r.json()
    assert len(http.calls) == 1 and len(failed) == 1, (http.calls, failed)
    assert _upn(r) == 1, r.headers.get("server-timing")


async def case_prepare_refusal_still_maps() -> None:
    http = cell.FakeHttp()
    of = cell.client(http)

    def refuse(*_a, **_kw):
        raise OFDeniedError("relay said no")
    of.prepare_message = refuse
    r, _, failed = await _send(of, {"text": "blocked"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == {"upstream_status": "refused_by_relay", "upstream_body": "relay said no"}, r.json()
    assert http.calls == [] and len(failed) == 1, (http.calls, failed)


if __name__ == "__main__":
    _harness.run()
