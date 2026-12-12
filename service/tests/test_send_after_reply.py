#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
_harness.make_client()

import asyncio  # noqa: E402
import json  # noqa: E402
import uuid  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

import accounts as account_registry  # noqa: E402
import attribution  # noqa: E402
import audit_log  # noqa: E402
import img_api  # noqa: E402
import of_write  # noqa: E402
import request_log  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402
from of_client import READ_TIMING  # noqa: E402

_harness.unpace_of_writes(of_write.of_write_paced)
import _send_kill_cell as cell  # noqa: E402
import server  # noqa: E402

A = "520001"
_ACCOUNTS = (A, cell.AID)

account_registry.get_account = lambda aid: {"id": aid, "nickname": aid} if aid in _ACCOUNTS else None
account_registry.list_accounts = lambda: [{"id": a, "has_session": True} for a in _ACCOUNTS]
account_registry.is_account = lambda aid: aid in _ACCOUNTS
account_registry.account_ids = lambda: frozenset(_ACCOUNTS)
account_registry.get_active_account_id = lambda: A
account_registry.get_platform = lambda aid: "onlyfans"


async def _setup() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        s.add(boss)
        s.add_all([Account(id=a, nickname=a) for a in _ACCOUNTS])
        await s.flush()
        s.add_all([UserAccount(user_id=boss.id, account_id=a) for a in _ACCOUNTS])


asyncio.run(_setup())


class _FakeOF:
    def __init__(self, aid: str) -> None:
        self.aid = aid

    def send_message(self, chat_id, **kw):
        return {"id": 930001, "text": kw.get("text") or "", "createdAt": "2026-12-12T00:00:00Z"}


async def _cookie() -> str:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as c:
        r = await c.post("/auth/login", json={"username": "boss", "password": "pw"})
        assert r.status_code == 200, f"login: {r.status_code} {r.text}"
        return "; ".join(f"{k}={v}" for k, v in c.cookies.items())


async def _drive(cookie: str, account: str, fan: int, extra: dict[str, str] | None = None):
    body = json.dumps({"text": "hi"}).encode()
    headers = {"cookie": cookie, "content-type": "application/json", "x-account-id": account,
               "content-length": str(len(body)), **(extra or {})}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": f"/api/of/v2/chats/{fan}/messages", "raw_path": f"/api/of/v2/chats/{fan}/messages".encode(),
             "query_string": b"", "root_path": "", "server": ("test", 80), "client": ("127.0.0.1", 1),
             "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    loop = asyncio.get_running_loop()
    start, done = loop.create_future(), loop.create_future()
    chunks: list[bytes] = []
    sent = False
    never = asyncio.Event()

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await never.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.start" and not start.done():
            start.set_result(msg)
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))
            if not msg.get("more_body") and not done.done():
                done.set_result(b"".join(chunks))

    return start, done, asyncio.create_task(server.app(scope, receive, send))


def _timing(start_msg) -> str:
    return dict(start_msg["headers"]).get(b"server-timing", b"").decode()


async def case_reply_does_not_wait_for_bookkeeping() -> None:
    gate, order, rows, cookie = asyncio.Event(), [], [], await _cookie()
    real_actor = audit_log._actor_employee_id

    async def actor(*a, **kw):
        order.append("audit")
        await gate.wait()
        return await real_actor(*a, **kw)

    async def audit(**kw):
        rows.append(kw)

    async def attr(**_kw):
        order.append("attribution")
        await gate.wait()

    async def publish(**_kw):
        order.append("publish")

    with patch.object(server, "_load_client", _FakeOF), patch.object(audit_log, "_actor_employee_id", actor), \
            patch.object(audit_log, "_write_action", audit), \
            patch.object(attribution, "write_outbound_attribution", attr), \
            patch.object(server, "publish_chat_responded", publish), \
            patch.object(img_api, "_pin_sent_media", lambda *_a: order.append("pin")):
        start, done, run = await _drive(cookie, A, 4242)
        try:
            got = await asyncio.wait_for(done, 3)
        finally:
            gate.set()
        await asyncio.wait_for(run, 5)
    assert start.result()["status"] == 200, start.result()
    assert json.loads(got)["id"] == 930001, got
    assert "audit" in order and [o for o in order if o != "audit"] == ["attribution", "publish", "pin"], order
    assert len(rows) == 1 and rows[0]["employee_id"] is not None, rows
    t = _timing(start.result())
    assert t.startswith("up;dur=") and "upn;dur=" in t and ", db;dur=" in t, t


async def case_ledger_send_reports_db_time() -> None:
    cell.restart()
    fan, cookie = next(cell._fans), await _cookie()

    async def nop(**_kw):
        pass

    with cell.cells(), patch.object(server, "_load_client", lambda _aid: cell.client(cell.FakeHttp())), \
            patch.object(audit_log, "_write_action", nop), patch.object(server, "publish_chat_responded", nop):
        start, done, run = await _drive(cookie, cell.AID, fan, {"x-op-id": "after-reply-db"})
        await asyncio.wait_for(done, 5)
        await asyncio.wait_for(run, 5)
    assert start.result()["status"] == 200, start.result()
    assert cell.row(fan, "after-reply-db")["state"] == "sent"
    t = _timing(start.result())
    assert t.startswith("up;dur=") and ", db;dur=" in t, t


def case_db_part_only_when_timed() -> None:
    assert b"db;" not in request_log._server_timing({"call_s": 0.5, "of_calls": 1}, 510)
    assert request_log._server_timing({"call_s": 0.5, "of_calls": 1, "db_s": 0.012}, 530) \
        == b"up;dur=500, upn;dur=1, lane;dur=0, sign;dur=0, db;dur=12, total;dur=530"


async def case_db_time_lands_in_the_request() -> None:
    cell.restart()
    fan = next(cell._fans)
    tok = READ_TIMING.set({})
    try:
        with cell.cells():
            st, _ = await cell.post(cell.FakeHttp(), fan, "db-timed")
        t = READ_TIMING.get()
    finally:
        READ_TIMING.reset(tok)
    assert st == 200, st
    assert t.get("db_s", 0) > 0, t


if __name__ == "__main__":
    _harness.run()
