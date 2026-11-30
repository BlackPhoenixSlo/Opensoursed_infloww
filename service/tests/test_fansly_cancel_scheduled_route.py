#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fansly"))

from fansly_client import FanslySession  # noqa: E402
from fansly_shim import FanslyShimClient  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import server  # noqa: E402
import mass_queue_api  # noqa: E402
import mass_broadcast_cache  # noqa: E402
import accounts  # noqa: E402
import audiences  # noqa: E402
import messages  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MassBroadcastCache, MassMessageFunnel, MassRun, Message  # noqa: E402
from of_client import OFClient  # noqa: E402

# A snowflake above 2^53: the id must reach Fansly digit for digit.
POST = "900546198725955584"
FAN = 900539700124344321

IDS = fx.seed_two_agencies()
OF_AID, FANSLY_AID = IDS["creator_a"], IDS["creator_b"]
FANSLY_META = {"id": FANSLY_AID, "nickname": "creator_b", "platform": "fansly"}
accounts.save_meta(FANSLY_AID, FANSLY_META)
accounts.save_meta(OF_AID, {"id": OF_AID, "nickname": "creator_a"})
OF_OWNER = fx.login_owner("agency_a_owner")
FANSLY_OWNER = fx.login_owner("agency_b_owner")


def _shim():
    c = FanslyShimClient(FanslySession({
        "accountId": "700237824869654528", "token": "t", "check_key": "k", "device_id": "d",
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    }))
    c.calls = []

    def fake(method, path, *, params=None, json_body=None, **_kw):
        c.calls.append((method, path, json_body))
        if path == "/post/scheduled":
            return {"scheduledPosts": [{"postId": POST, "status": 1, "postTemplate": {},
                                        "scheduledFor": 1788894787000}]}
        return {"success": True}

    c._request = fake
    return c


def _with(client, fn):
    orig = server._get_client
    server._get_client = lambda: client
    try:
        return fn()
    finally:
        server._get_client = orig


def case_cancel_route_reaches_the_fansly_post_lane_cancel():
    routes = {(m, r.path) for r in server.app.routes for m in getattr(r, "methods", ())}
    assert ("DELETE", "/api/of/v2/messages/queue/{queue_id}") in routes
    c = _shim()
    aid = "700237824869654528"
    with (patch.object(mass_queue_api, "_resolve_account_id", return_value=aid),
          patch.object(accounts, "get_platform", return_value="fansly"),
          patch.object(mass_broadcast_cache, "mark_canceled", new_callable=AsyncMock) as mark):
        resp = _with(c, lambda: asyncio.run(mass_queue_api.of_cancel_scheduled(None, int(POST))))
        mark.assert_not_awaited()
    assert resp == {"success": True}, resp
    assert c.calls == [("GET", "/post/scheduled", None), ("POST", f"/post/scheduled/{POST}/cancel", None)], c.calls


async def _seed_bookkeeping(aid: str, queue_id: int) -> None:
    sent = datetime.utcnow() - timedelta(hours=1)
    async with get_session() as s:
        funnel = MassMessageFunnel(name=f"funnel {aid} {queue_id}", opening_message="hey",
                                   steps_json=json.dumps([{"step": 1, "messages": ["m1"]}]))
        s.add(funnel)
        await s.flush()
        run = MassRun(account_id=aid, funnel_id=funnel.id, queue_id=queue_id, status="ok", body="blast", sent_at=sent)
        s.add(run)
        await s.flush()
        s.add(Message(account_id=aid, fan_id=FAN, message_id=queue_id + 7, direction="out", body="blast",
                      created_at=sent, mass_run_id=run.id))
        s.add(MassBroadcastCache(account_id=aid, queue_id=queue_id, sent_at=sent, body_text="blast",
                                 is_canceled=False, can_unsend=True, fetched_at=datetime.utcnow()))


async def _rows(aid: str, queue_id: int) -> dict:
    async with get_session() as s:
        cache = (await s.execute(select(MassBroadcastCache.is_canceled, MassBroadcastCache.can_unsend)
                                 .where(MassBroadcastCache.account_id == aid,
                                        MassBroadcastCache.queue_id == queue_id))).all()
        runs = (await s.execute(select(MassRun.discovery_closed_at, MassRun.unsent_at)
                                .where(MassRun.account_id == aid, MassRun.queue_id == queue_id))).all()
        mirror = (await s.execute(select(Message.is_unsent)
                                  .where(Message.account_id == aid, Message.message_id == queue_id + 7))).all()
    return {"cache": [tuple(r) for r in cache], "runs": [tuple(r) for r in runs], "mirror": [tuple(r) for r in mirror]}


class _OF(OFClient):
    def __init__(self):
        self.entered: list[str] = []
        self.sent: list[tuple[str, str]] = []

    def request_json(self, method, url, **_kw):
        self.sent.append((method, url))
        return {"success": True}

    def cancel_scheduled(self, queue_id):
        self.entered.append("cancel_scheduled")
        return super().cancel_scheduled(queue_id)

    def cancel_scheduled_mass_message(self, queue_id):
        self.entered.append("cancel_scheduled_mass_message")
        return super().cancel_scheduled_mass_message(queue_id)


def _delete(client, aid: str, queue_id: int, query: str = ""):
    http = OF_OWNER if aid == OF_AID else FANSLY_OWNER
    with (patch.object(mass_broadcast_cache, "mark_canceled", wraps=mass_broadcast_cache.mark_canceled) as mark,
          patch.object(audiences, "close_funnel_discovery_for_queue",
                       wraps=audiences.close_funnel_discovery_for_queue) as funnel,
          patch.object(messages, "mark_queue_unsent", wraps=messages.mark_queue_unsent) as mirror,
          patch.object(mass_queue_api, "_cancel_listed_post", new_callable=AsyncMock,
                       side_effect=AssertionError("post cancel")) as post_cancel):
        before = asyncio.run(_rows(aid, queue_id))
        r = _with(client, lambda: http.delete(f"/api/of/v2/messages/queue/{queue_id}{query}",
                                              headers={"x-account-id": aid}))
        after = asyncio.run(_rows(aid, queue_id))
    return r, before, after, (mark.call_count, funnel.call_count, mirror.call_count, post_cancel.await_count)


def _assert_cancelled_with_bookkeeping(before: dict, after: dict) -> None:
    assert before["cache"] == [(False, True)] and after["cache"] == [(True, False)], (before, after)
    (closed, unsent), = after["runs"]
    assert closed is not None and unsent is not None, after["runs"]
    assert after["mirror"] == [(True,)], after["mirror"]


def case_onlyfans_type_chat_makes_todays_queue_delete_through_the_mass_cancel():
    queue_id = 90001
    asyncio.run(_seed_bookkeeping(OF_AID, queue_id))
    of = _OF()
    r, before, after, spies = _delete(of, OF_AID, queue_id, "?type=chat")
    assert r.status_code == 200 and r.json() == {"success": True}, (r.status_code, r.text)
    assert of.entered == ["cancel_scheduled_mass_message", "cancel_scheduled"], of.entered
    assert of.sent == [("DELETE", f"https://onlyfans.com/api2/v2/messages/queue/{queue_id}")], of.sent
    assert spies == (1, 1, 1, 0), spies
    _assert_cancelled_with_bookkeeping(before, after)


def case_onlyfans_no_type_keeps_todays_cancel_and_bookkeeping():
    queue_id = 90002
    asyncio.run(_seed_bookkeeping(OF_AID, queue_id))
    of = _OF()
    r, before, after, spies = _delete(of, OF_AID, queue_id)
    assert r.status_code == 200 and r.json() == {"success": True}, (r.status_code, r.text)
    assert of.entered == ["cancel_scheduled"], of.entered
    assert of.sent == [("DELETE", f"https://onlyfans.com/api2/v2/messages/queue/{queue_id}")], of.sent
    assert spies == (1, 1, 1, 0), spies
    _assert_cancelled_with_bookkeeping(before, after)


def _broadcast_shim(queue_id: int, *, confirmed: bool):
    c = _shim()
    rows = [{"id": str(queue_id), "accountId": c.user_id, "status": 1, "groupId": "42"}]
    groups = [{"id": "42", "recipients": [{"type": 30000, "recipientId": "43"}]}]

    def fake(method, path, *, params=None, json_body=None, **_kw):
        c.calls.append((method, path, json_body))
        if method == "POST" and path == f"/message/broadcast/scheduled/{queue_id}/cancel":
            if confirmed:
                rows.clear()
                groups.clear()
            return {"id": str(queue_id), "status": 3 if confirmed else 1}
        assert (method, path) == ("GET", "/message/broadcast/scheduled"), (method, path)
        return {"scheduledBroadcastMessages": rows.copy(), "groups": groups.copy()}

    c._request = fake
    return c


def case_fansly_type_chat_without_a_grant_posts_the_broadcast_cancel_then_the_bookkeeping():
    queue_id = 90003
    asyncio.run(_seed_bookkeeping(FANSLY_AID, queue_id))
    c = _broadcast_shim(queue_id, confirmed=True)
    r, before, after, spies = _delete(c, FANSLY_AID, queue_id, "?type=chat")
    assert r.status_code == 200, (r.status_code, r.text)
    assert c.calls == [("GET", "/message/broadcast/scheduled", None),
                       ("POST", f"/message/broadcast/scheduled/{queue_id}/cancel", None),
                       ("GET", "/message/broadcast/scheduled", None)], c.calls
    assert spies == (1, 1, 1, 0), spies
    _assert_cancelled_with_bookkeeping(before, after)


def case_fansly_type_chat_whose_cancel_is_not_confirmed_answers_502_with_no_bookkeeping_or_post_cancel():
    queue_id = 90006
    asyncio.run(_seed_bookkeeping(FANSLY_AID, queue_id))
    c = _broadcast_shim(queue_id, confirmed=False)
    r, before, after, spies = _delete(c, FANSLY_AID, queue_id, "?type=chat")
    assert r.status_code == 502, (r.status_code, r.text)
    assert c.calls == [("GET", "/message/broadcast/scheduled", None),
                       ("POST", f"/message/broadcast/scheduled/{queue_id}/cancel", None)], c.calls
    assert spies == (0, 0, 0, 0), spies
    assert after == before and before["cache"] == [(False, True)], (before, after)


def case_any_other_type_is_422_with_no_client_call_or_bookkeeping():
    queue_id = 90004
    asyncio.run(_seed_bookkeeping(OF_AID, queue_id))
    of = _OF()
    r, before, after, spies = _delete(of, OF_AID, queue_id, "?type=post")
    assert r.status_code == 422, (r.status_code, r.text)
    assert (of.entered, of.sent) == ([], []), (of.entered, of.sent)
    assert spies == (0, 0, 0, 0), spies
    assert after == before and before["cache"] == [(False, True)], (before, after)


def case_type_chat_on_an_unknown_platform_answers_its_unknown_reason():
    queue_id = 90005
    asyncio.run(_seed_bookkeeping(FANSLY_AID, queue_id))
    c = _shim()
    accounts.save_meta(FANSLY_AID, {**FANSLY_META, "platform": "myspace"})
    try:
        r, before, after, spies = _delete(c, FANSLY_AID, queue_id, "?type=chat")
    finally:
        accounts.save_meta(FANSLY_AID, FANSLY_META)
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json()["detail"] == "platform_unknown:myspace", r.json()
    assert c.calls == [], c.calls
    assert spies == (0, 0, 0, 0), spies
    assert after == before, (before, after)


def case_schedules_route_answers_the_shim_queue_items():
    c = _shim()
    resp = _with(c, lambda: server.of_schedules(publish_date=None, publish_date_end=None,
                                                time_zone="UTC", limit=50))
    assert [i["id"] for i in resp["list"]] == [POST], resp
    assert c.calls == [("GET", "/post/scheduled", None)], c.calls


if __name__ == "__main__":
    _harness.run()
