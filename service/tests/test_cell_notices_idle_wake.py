#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import delete, event  # noqa: E402
from sqlalchemy.dialects.sqlite import insert as sqlite_insert  # noqa: E402

import cell_mode  # noqa: E402
import cell_notices  # noqa: E402
import notifications_api  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, AgencyNotification, User, UserAccount  # noqa: E402

UID = "owner-idle-wake"
AID = "acct-idle-wake"


async def _seed() -> None:
    await init_db()
    async with get_session() as s:
        await s.execute(delete(AgencyNotification))
        if await s.get(User, UID) is None:
            s.add(User(id=UID, username=UID, password="x"))
        if await s.get(Account, AID) is None:
            s.add(Account(id=AID, nickname="Nova"))
        if await s.get(UserAccount, (UID, AID)) is None:
            s.add(UserAccount(user_id=UID, account_id=AID))


@contextlib.asynccontextmanager
async def _running_forwarder(handler, *, tick_s: float = 0.05, idle_s: float | None = None):
    orig_client = httpx.AsyncClient
    saved_plat = cell_mode._owned_platforms
    saved_tick = cell_notices.TICK_S
    saved_idle = getattr(cell_notices, "IDLE_TICK_S", None)
    saved_env = {k: os.environ.get(k) for k in ("OI_CELL_CONTROL_URL", "OI_CELL_COPY_KEY")}
    cell_mode._owned_platforms = lambda: {AID: "onlyfans"}
    cell_notices.TICK_S = tick_s
    if idle_s is not None and hasattr(cell_notices, "IDLE_TICK_S"):
        cell_notices.IDLE_TICK_S = idle_s
    os.environ["OI_CELL_CONTROL_URL"] = "http://control.invalid"
    os.environ["OI_CELL_COPY_KEY"] = "test-key"
    httpx.AsyncClient = lambda **kw: orig_client(transport=httpx.MockTransport(handler), **kw)
    task = asyncio.create_task(cell_notices.forward_forever())
    try:
        yield task
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        httpx.AsyncClient = orig_client
        cell_mode._owned_platforms = saved_plat
        cell_notices.TICK_S = saved_tick
        if saved_idle is not None:
            cell_notices.IDLE_TICK_S = saved_idle
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        await engine.dispose()


async def _wait_until(pred, timeout: float = 1.0) -> float:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < timeout, "timed out"
        await asyncio.sleep(0.005)
    return time.monotonic() - t0


async def case_idle_polling_stops_frequent_sqlite_reads() -> None:
    await _seed()
    posts: list[dict] = []

    def control(req: httpx.Request) -> httpx.Response:
        posts.append(json.loads(req.content))
        return httpx.Response(200, json={"filed": 0})

    sql_reads = 0

    def on_exec(_conn, _cursor, statement, _params, _ctx, _many):
        nonlocal sql_reads
        if statement.lstrip().upper().startswith("SELECT") and "agency_notifications" in statement:
            sql_reads += 1

    async with _running_forwarder(control, tick_s=0.05):
        await _wait_until(lambda: len(posts) >= 1)
        await asyncio.sleep(0.15)
        event.listen(engine.sync_engine, "before_cursor_execute", on_exec)
        try:
            await asyncio.sleep(0.4)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", on_exec)
    assert sql_reads == 0, f"expected 0 idle SQLite SELECTs during 0.4s window, got {sql_reads}"


async def case_notify_and_drop_pinned_wake_forwarder_immediately() -> None:
    await _seed()
    posts: list[dict] = []

    def control(req: httpx.Request) -> httpx.Response:
        posts.append(json.loads(req.content))
        return httpx.Response(200, json={"filed": 1})

    async with _running_forwarder(control, tick_s=0.05, idle_s=60.0):
        await _wait_until(lambda: len(posts) >= 1)
        await asyncio.sleep(0.15)

        t0 = time.monotonic()
        await notifications_api.notify(UID, [notifications_api.Notice("session_dead", "wake-now", account_id=AID)])
        await _wait_until(lambda: any(r["text"] == "wake-now" for p in posts for r in p["rows"]), timeout=0.5)
        assert time.monotonic() - t0 < 0.5

        await asyncio.sleep(0.15)
        pin_key = notifications_api.pinned_key(AID)
        await notifications_api.notify_creator_owners(
            AID, lambda _n: notifications_api.Notice(notifications_api.PINNED_KIND, "pin", account_id=AID, dedupe=pin_key)
        )
        await _wait_until(lambda: any([UID, "onlyfans", AID] in p["pinned"] for p in posts), timeout=0.5)

        await asyncio.sleep(0.15)
        posts.clear()
        await notifications_api.drop_pinned(AID)
        await _wait_until(lambda: any(p["pinned"] == [] for p in posts), timeout=0.5)


async def case_idle_fallback_still_sweeps_direct_db_writes() -> None:
    await _seed()
    posts: list[dict] = []

    def control(req: httpx.Request) -> httpx.Response:
        posts.append(json.loads(req.content))
        return httpx.Response(200, json={"filed": 1})

    async with _running_forwarder(control, tick_s=0.05, idle_s=0.25):
        await _wait_until(lambda: len(posts) >= 1)
        await asyncio.sleep(0.15)
        async with get_session() as s:
            await s.execute(sqlite_insert(AgencyNotification).values(
                agency_user_id=UID, kind="session_dead", text="external-write",
                account_id=AID, created_at=datetime.now(UTC).replace(tzinfo=None),
            ))
        await _wait_until(lambda: any(r["text"] == "external-write" for p in posts for r in p["rows"]), timeout=1.0)


async def case_control_error_still_retries_at_tick_interval() -> None:
    await _seed()
    attempts = 0
    delivered: list[str] = []

    def control(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        body = json.loads(req.content)
        if body["rows"]:
            attempts += 1
            if attempts < 3:
                return httpx.Response(503, json={"detail": "down"})
            delivered.extend(r["text"] for r in body["rows"])
        return httpx.Response(200, json={"filed": len(body["rows"])})

    async with _running_forwarder(control, tick_s=0.05, idle_s=60.0):
        await asyncio.sleep(0.15)
        await notifications_api.notify(UID, [notifications_api.Notice("session_dead", "retry-me", account_id=AID)])
        await _wait_until(lambda: "retry-me" in delivered, timeout=1.0)
    assert attempts == 3, attempts


if __name__ == "__main__":
    _harness.run()
