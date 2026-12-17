#!/usr/bin/env python3
import _harness  # MUST be first: binds a throwaway temp DB (PROD-fallback footgun)

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
from _clock_fixtures import (  # noqa: E402
    employee as _employee, event as _event, shift as _shift, time_tracking as _time_tracking, utc_now as _utc_now,
)
import account_health  # noqa: E402
import audit_labels  # noqa: E402
import events  # noqa: E402
import notifications_api  # noqa: E402
import server  # noqa: E402
import accounts_admin_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Action, AgencyNotification, Shift  # noqa: E402
from notifications_api import Notice  # noqa: E402

IDS = fx.seed_two_agencies()
A, B = IDS["agency_a_owner"], IDS["agency_b_owner"]
OWNER_A = fx.login_owner("agency_a_owner")
OWNER_B = fx.login_owner("agency_b_owner")
CHATTER_A = fx.login_chatter("chatter_a")


def _rows(agency: str, kind: str | None = None) -> list[AgencyNotification]:
    async def _run():
        async with get_session() as s:
            q = select(AgencyNotification).where(AgencyNotification.agency_user_id == agency)
            if kind is not None:
                q = q.where(AgencyNotification.kind == kind)
            return list((await s.execute(q.order_by(AgencyNotification.id))).scalars().all())
    return asyncio.run(_run())


def _clear() -> None:
    async def _run():
        async with get_session() as s:
            await s.execute(delete(AgencyNotification))
    asyncio.run(_run())


def _put_roles(blob: dict) -> None:
    r = OWNER_A.put("/admin/settings/roles", json=blob)
    assert r.status_code == 200, r.text



def case_a_roles_save_files_one_row_per_changed_assignment_and_none_when_nothing_changed():
    _clear()
    x = _employee("Xena")
    _put_roles({"assignments": {str(x): "chatter"}})
    rows = _rows(A, "role_changed")
    assert [r.text for r in rows] == ["Xena's role changed from no role to Chatter"], [r.text for r in rows]
    assert rows[0].employee_id == x
    _put_roles({"assignments": {str(x): "chatter"}})
    assert len(_rows(A, "role_changed")) == 1, "a save that changed nothing filed a row"
    _put_roles({"assignments": {str(x): "admin"}, "enforce": False})
    texts = [r.text for r in _rows(A, "role_changed")][1:]
    assert texts == ["Xena's role changed from Chatter to Admin", "Role settings changed: role permissions off"], texts
    assert _rows(B) == [], "another Agency got A's notification"


def case_an_assignment_naming_another_agencys_employee_files_nothing():
    _clear()
    fx.store_blob(A, "roles", {})
    mine, theirs = _employee("Mina"), _employee("Theo", owner="agency_b_owner")
    _put_roles({"assignments": {str(theirs): "chatter", "not-an-id": "chatter"}})
    _put_roles({"assignments": {str(theirs): "admin", str(mine): "chatter"}})
    texts = [r.text for r in _rows(A)]
    assert texts == ["Mina's role changed from no role to Chatter"], f"B's Employee leaked into A's feed: {texts}"
    assert _rows(B) == []


def case_an_employee_setup_files_a_row_only_when_its_role_changes():
    _clear()
    y = _employee("Yuri")
    for role in ("admin", "admin", "team-leader"):
        r = OWNER_A.put(f"/admin/employees/{y}/setup", json={"role_id": role})
        assert r.status_code == 200, r.text
    texts = [r.text for r in _rows(A, "role_changed")]
    assert texts == ["Yuri's role changed from no role to Admin", "Yuri's role changed from Admin to Team Leader"], \
        texts


def case_deactivating_files_once_by_patch_or_delete():
    _clear()
    p, d = _employee("Pat"), _employee("Dee")
    assert OWNER_A.patch(f"/admin/employees/{p}", json={"display_name": "Pat"}).status_code == 200
    assert _rows(A) == [], "a rename filed a deactivation"
    for _ in range(2):
        assert OWNER_A.patch(f"/admin/employees/{p}", json={"is_active": False}).status_code == 200
        assert OWNER_A.delete(f"/admin/employees/{d}").status_code == 200
    rows = _rows(A, "employee_deactivated")
    assert [(r.text, r.employee_id) for r in rows] == [("Pat was deactivated", p), ("Dee was deactivated", d)], \
        [(r.text, r.employee_id) for r in rows]
    q = _employee("Quin")
    assert OWNER_B.delete(f"/admin/employees/{q}").status_code == 404
    assert len(_rows(A)) == 2 and _rows(B) == []


def case_a_chatters_unsend_files_message_unsent_and_the_owners_own_does_not():
    _clear()
    fx.store_blob(A, "roles", {"enforce": False})
    original = server._get_client

    class _Fake:
        def unsend_message(self, *_a, **_k):
            return {"ok": True}
    server._get_client = lambda *_a, **_k: _Fake()
    try:
        head = {"X-Account-Id": IDS["creator_a"]}
        r = CHATTER_A.request("DELETE", "/api/of/v2/messages/555", headers=head, json={"withUserId": 42})
        assert r.status_code == 200, r.text
        r = OWNER_A.request("DELETE", "/api/of/v2/messages/556", headers=head, json={"withUserId": 42})
        assert r.status_code == 200, r.text
    finally:
        server._get_client = original
        fx.store_blob(A, "roles", {})
    rows = _rows(A, "message_unsent")
    assert [r.text for r in rows] == ["chatter_a unsent a message to fan 42 on creator_a"], [r.text for r in rows]
    assert rows[0].account_id == IDS["creator_a"]
    assert notifications_api._row(rows[0])["data"] == {"fan_id": 42, "message_id": 555}


def case_a_kind_switched_off_in_preferences_files_nothing():
    _clear()
    r = OWNER_A.put("/admin/settings/preferences", json={"notifications": {"employee_deactivated": False}})
    assert r.status_code == 200, r.text
    bad = OWNER_A.put("/admin/settings/preferences", json={"notifications": {"session_dead": "no"}})
    assert bad.status_code == 400, bad.text
    try:
        assert OWNER_A.delete(f"/admin/employees/{_employee('Off')}").status_code == 200
        assert _rows(A) == []
    finally:
        assert OWNER_A.put("/admin/settings/preferences", json={}).status_code == 200
    assert OWNER_A.delete(f"/admin/employees/{_employee('On')}").status_code == 200
    assert len(_rows(A, "employee_deactivated")) == 1



def case_the_list_read_and_read_all_are_the_owners_own_and_chatters_are_refused():
    _clear()
    for n in range(3):
        asyncio.run(notifications_api.notify(A, [Notice("role_changed", f"a{n}")]))
    asyncio.run(notifications_api.notify(B, [Notice("role_changed", "b0")]))
    body = OWNER_A.get("/admin/agency-notifications").json()
    assert [n["text"] for n in body["notifications"]] == ["a2", "a1", "a0"] and body["unread"] == 3, body
    assert [n["text"] for n in OWNER_B.get("/admin/agency-notifications").json()["notifications"]] == ["b0"]
    first = body["notifications"][0]["id"]
    assert OWNER_B.post(f"/admin/agency-notifications/{first}/read").status_code == 404
    assert OWNER_A.post(f"/admin/agency-notifications/{first}/read").json() == {"unread": 2}
    assert OWNER_A.get("/admin/agency-notifications").json()["unread"] == 2
    assert OWNER_A.post("/admin/agency-notifications/read-all").json() == {"unread": 0}
    assert OWNER_B.get("/admin/agency-notifications").json()["unread"] == 1
    assert CHATTER_A.get("/admin/agency-notifications").status_code == 403
    assert _harness.make_client().get("/admin/agency-notifications").status_code == 401
    async def _audited():
        async with get_session() as s:
            return (await s.execute(select(Action.id).where(Action.action.like("%agency-notifications%")))).first()
    assert asyncio.run(_audited()) is None


def case_dismiss_takes_rows_off_the_list_reads_them_and_keeps_the_dedupe():
    _clear()
    asyncio.run(notifications_api.notify(A, [Notice("session_dead", "a0", dedupe="dead:x"),
                                             Notice("role_changed", "a1"), Notice("role_changed", "a2")]))
    asyncio.run(notifications_api.notify(B, [Notice("role_changed", "b0")]))
    ids = {n["text"]: n["id"] for n in OWNER_A.get("/admin/agency-notifications").json()["notifications"]}
    assert OWNER_B.post(f"/admin/agency-notifications/{ids['a0']}/dismiss").status_code == 404
    assert OWNER_A.post(f"/admin/agency-notifications/{ids['a0']}/dismiss").json() == {"unread": 2}
    body = OWNER_A.get("/admin/agency-notifications").json()
    assert [n["text"] for n in body["notifications"]] == ["a2", "a1"] and body["unread"] == 2, body
    assert asyncio.run(notifications_api.notify(A, [Notice("session_dead", "a0", dedupe="dead:x")])) == 0
    assert OWNER_A.post(f"/admin/agency-notifications/{ids['a1']}/read").json() == {"unread": 1}
    assert OWNER_A.post("/admin/agency-notifications/dismiss-all").json() == {"unread": 0}
    assert OWNER_A.get("/admin/agency-notifications").json()["notifications"] == []
    assert all(r.read_at is not None and r.dismissed_at is not None for r in _rows(A))
    assert [n["text"] for n in OWNER_B.get("/admin/agency-notifications").json()["notifications"]] == ["b0"]
    assert CHATTER_A.post("/admin/agency-notifications/dismiss-all").status_code == 403


def case_dismiss_all_up_to_id_spares_rows_filed_after_the_clients_fetch():
    _clear()
    asyncio.run(notifications_api.notify(A, [Notice("role_changed", "a0"), Notice("role_changed", "a1")]))
    asyncio.run(notifications_api.notify(B, [Notice("role_changed", "b0")]))
    shown = max(n["id"] for n in OWNER_A.get("/admin/agency-notifications").json()["notifications"])
    asyncio.run(notifications_api.notify(A, [Notice("session_dead", "late", dedupe="dead:late")]))
    b_id = _rows(B)[0].id
    assert OWNER_A.post("/admin/agency-notifications/dismiss-all", json={"up_to_id": max(shown, b_id)}).json() \
        == {"unread": 1}
    body = OWNER_A.get("/admin/agency-notifications").json()
    assert [n["text"] for n in body["notifications"]] == ["late"] and body["unread"] == 1, body
    assert [n["text"] for n in OWNER_B.get("/admin/agency-notifications").json()["notifications"]] == ["b0"]


def _stream_agencies(client) -> frozenset:
    seen: list[frozenset] = []
    original = server.sse_stream

    async def _capture(_request, _scope, *, agencies, **_kw):
        seen.append(agencies)
        yield ": captured\n\n"
    server.sse_stream = _capture
    try:
        r = client.get("/events")
    finally:
        server.sse_stream = original
    assert r.status_code == 200 and len(seen) == 1, (r.status_code, r.text, seen)
    return seen[0]


def case_the_unread_push_reaches_the_owners_stream_once_per_batch_and_not_its_chatters():
    owner_agencies, chatter_agencies = _stream_agencies(OWNER_A), _stream_agencies(CHATTER_A)
    assert A in chatter_agencies, "the chatter's stream lost its Agency's own events"

    async def _check():
        owner_q = await events.subscribe("all", accounts=frozenset(), agencies=owner_agencies)
        chatter_q = await events.subscribe("all", accounts=frozenset(), agencies=chatter_agencies)
        try:
            async with get_session() as s:
                unread = await notifications_api._unread(s, A)
            two = [Notice("role_changed", "one"), Notice("role_changed", "two")]
            assert await notifications_api.notify(A, two) == 2
            frame = owner_q.get_nowait()
            assert frame["agency_notifications"] == {"unread": unread + 2}, frame
            assert owner_q.empty(), "a batch pushed more than once"
            assert chatter_q.empty(), "a chatter session got the owner's unread count"
        finally:
            await events.unsubscribe("all", owner_q)
            await events.unsubscribe("all", chatter_q)
    asyncio.run(_check())


def case_a_master_impersonating_an_owner_reads_that_owners_feed_and_cannot_mark_it():
    _clear()
    asyncio.run(notifications_api.notify(A, [Notice("role_changed", "for A")]))
    master = fx.login_owner("agency_master")
    r = master.post("/admin/impersonate", json={"user_id": A, "admin_password": os.environ["ADMIN_PASSWORD"]})
    assert r.status_code == 200, r.text
    body = master.get("/admin/agency-notifications").json()
    assert [n["text"] for n in body["notifications"]] == ["for A"] and body["unread"] == 1, body
    assert master.post("/admin/agency-notifications/read-all").status_code == 403, "impersonation is read-only"
    assert OWNER_A.get("/admin/agency-notifications").json()["unread"] == 1



def case_a_dead_session_files_once_per_episode_for_its_owner_only():
    _clear()
    acc = IDS["creator_a"]
    assert asyncio.run(account_health.mark_session_dead(acc, "wrong_user"))
    assert not asyncio.run(account_health.mark_session_dead(acc, "wrong_user"))
    rows = _rows(A, "session_dead")
    assert [r.text for r in rows] == ["creator_a was logged out of OnlyFans: relink the creator to resume"], \
        [r.text for r in rows]
    assert _rows(B) == []
    assert asyncio.run(account_health.clear_session_dead(acc))
    assert asyncio.run(account_health.mark_session_dead(acc, "no_session"))
    assert len(_rows(A, "session_dead")) == 2, "a new dead episode filed nothing"
    asyncio.run(account_health.clear_session_dead(acc))
    at = datetime(2026, 1, 1)
    for _ in range(2):
        asyncio.run(notifications_api.notify_session_dead(acc, "wrong_user", at))
    assert len(_rows(A, "session_dead")) == 3


def case_an_otp_episode_points_the_owner_at_browserbase_login():
    _clear()
    acc = IDS["creator_a"]
    assert asyncio.run(account_health.mark_session_dead(acc, "otp_required"))
    assert not asyncio.run(account_health.mark_session_dead(acc, "otp_required"))
    rows = _rows(A, "session_dead")
    assert [r.text for r in rows] == [
        "creator_a needs a 2FA code on OnlyFans: sign in to creator_a's OnlyFans account again "
        "with Browserbase login to resume"], \
        [r.text for r in rows]
    body = OWNER_A.get("/admin/agency-notifications").json()
    got = [n for n in body["notifications"] if n["kind"] == "session_dead"]
    assert [n["data"] for n in got] == [{"reason": "otp_required", "href": "/creators?relink=onlyfans"}], got
    assert _rows(B) == []
    asyncio.run(account_health.clear_session_dead(acc))


def case_the_dead_session_notice_names_the_creators_platform():
    from unittest.mock import patch

    import accounts
    at = datetime(2026, 1, 1)
    for key, label in (("onlyfans", "OnlyFans"), ("fansly", "Fansly"), ("privacy", "privacy.com.br")):
        with patch.object(accounts, "get_platform", lambda _aid, k=key: k):
            dead = notifications_api._session_dead_notice("acc_1", "creator_x", "wrong_user", at).text
            otp = notifications_api._session_dead_notice("acc_1", "creator_x", "otp_required", at)
        assert dead == f"creator_x was logged out of {label}: relink the creator to resume", dead
        assert otp.text == (f"creator_x needs a 2FA code on {label}: sign in to creator_x's {label} account again "
                            "with Browserbase login to resume"), otp.text
        assert otp.data["href"] == f"/creators?relink={key}", otp.data


def case_a_ui_read_that_hits_otp_state_flags_the_creator_and_notifies():
    import json
    import threading
    from of_client import OFAPIError

    _clear()
    acc = IDS["creator_a"]
    asyncio.run(account_health.clear_session_dead(acc))
    body = ('{"error":{"code":101,"message":"Confirm it is you","payload":{"otpState":'
            '{"appOtp":true},"strong":false}}}')

    class _Resp:
        status_code, text = 400, body

        def json(self):
            return json.loads(body)

    class _Client:
        def me(self):
            raise OFAPIError(f"400 for https://onlyfans.com/api2/v2/users/me\n{body}", response=_Resp())

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    saved = server._load_client, server._main_loop, server.account_registry.get_account
    real_get = server.account_registry.get_account
    server._load_client, server._main_loop = (lambda aid: _Client()), loop
    server.account_registry.get_account = lambda aid: {"id": aid} if aid == acc else real_get(aid)
    try:
        r = OWNER_A.get("/api/of/v2/users/me", headers={"X-Account-Id": acc})
        assert r.status_code == 502, r.text
        stamp = None
        for _ in range(50):
            stamp = asyncio.run_coroutine_threadsafe(account_health.dead_session_map(), loop).result(5).get(acc)
            if stamp is not None:
                break
            asyncio.run(asyncio.sleep(0.05))
        assert stamp is not None and stamp.reason == "otp_required", stamp
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.2), loop).result(5)
        rows = _rows(A, "session_dead")
        assert [r.account_id for r in rows] == [acc], [(r.account_id, r.text) for r in rows]
        assert rows[0].text.startswith("creator_a needs a 2FA code"), rows[0].text
    finally:
        server._load_client, server._main_loop, server.account_registry.get_account = saved
        loop.call_soon_threadsafe(loop.stop)
        asyncio.run(account_health.clear_session_dead(acc))


def case_the_roster_strip_that_hits_otp_state_flags_the_creator_and_notifies():
    import json
    from of_client import OFAPIError

    _clear()
    acc = IDS["creator_a"]
    asyncio.run(account_health.clear_session_dead(acc))
    body = ('{"error":{"code":101,"message":"Confirm it is you","payload":{"otpState":'
            '{"appOtp":true},"strong":false}}}')

    class _Resp:
        status_code, text = 400, body

        def json(self):
            return json.loads(body)

    async def _counts(aid, *, bypass=False):
        if aid == acc:
            raise OFAPIError(f"400 for https://onlyfans.com/api2/v2/chats\n{body}", response=_Resp())
        return {"unread": 0, "owe_reply": 0}

    saved = accounts_admin_api._compute_roster_count_of
    accounts_admin_api._compute_roster_count_of = _counts
    try:
        r = OWNER_A.get(f"/admin/accounts/roster-counts?bust={acc}")
        assert r.status_code == 200, r.text
        stamp = asyncio.run(account_health.dead_session_map()).get(acc)
        assert stamp is not None and stamp.reason == "otp_required", stamp
        rows = _rows(A, "session_dead")
        assert [r.account_id for r in rows] == [acc], [(r.account_id, r.text) for r in rows]
    finally:
        accounts_admin_api._compute_roster_count_of = saved
        asyncio.run(account_health.clear_session_dead(acc))


def case_simultaneous_failures_after_a_recovery_file_one_notification():
    _clear()
    acc = IDS["creator_a"]
    assert asyncio.run(account_health.mark_session_dead(acc, "wrong_user"))
    assert asyncio.run(account_health.clear_session_dead(acc))
    before = len(_rows(A, "session_dead"))
    real = account_health.get_session

    @asynccontextmanager
    async def _slow_session():
        async with real() as s:
            execute = s.execute

            async def _slow(*a, **k):
                out = await execute(*a, **k)
                await asyncio.sleep(0.05)
                return out
            s.execute = _slow
            yield s

    async def _all():
        return await asyncio.gather(*(account_health.mark_session_dead(acc, "otp_required") for _ in range(24)))
    account_health.get_session = _slow_session
    try:
        won = asyncio.run(_all())
    finally:
        account_health.get_session = real
    assert sum(won) == 1, f"{sum(won)} callers each claimed the healthy -> dead transition"
    rows = _rows(A, "session_dead")[before:]
    assert len(rows) == 1, [r.text for r in rows]
    stamp = asyncio.run(account_health.dead_session_map())[acc]
    assert stamp.reason == "otp_required", stamp
    asyncio.run(account_health.clear_session_dead(acc))


def case_a_caller_cancelled_after_its_claim_still_notifies_the_owner():
    _clear()
    acc = IDS["creator_a"]
    real = notifications_api.notify_session_dead
    entered = asyncio.Event

    async def _run():
        started = entered()

        async def _slow_notify(*a, **k):
            started.set()
            await asyncio.sleep(0.1)
            return await real(*a, **k)
        notifications_api.notify_session_dead = _slow_notify
        task = asyncio.create_task(account_health.mark_session_dead(acc, "otp_required"))
        await started.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0.4)
    try:
        asyncio.run(_run())
    finally:
        notifications_api.notify_session_dead = real
    try:
        assert asyncio.run(account_health.dead_session_map()).get(acc) is not None
        rows = _rows(A, "session_dead")
        assert [r.account_id for r in rows] == [acc], "the claim was made but the owner was never told"
    finally:
        asyncio.run(account_health.clear_session_dead(acc))



def case_the_sweep_files_a_missed_clock_in_once_and_skips_who_clocked_or_may_not():
    _clear()
    now = _utc_now().replace(hour=12, minute=0, second=0, microsecond=0)
    late, clocked, early, unroled = (_employee(n) for n in ("Late", "Clocked", "Early", "Unroled"))
    fx.store_blob(A, "roles", {"assignments": {str(e): "chatter" for e in (late, clocked, early)}})
    _time_tracking(OWNER_A, {"enabled": True, "role_ids": ["chatter"], "auto_clock_out_minutes": 60})
    acc = IDS["creator_a"]
    running = _shift(now - timedelta(minutes=30), now + timedelta(hours=1),
                     [(late, acc), (clocked, acc), (unroled, acc)])
    _shift(now - timedelta(minutes=5), now + timedelta(hours=1), [(early, acc)])
    _shift(now - timedelta(hours=3), now - timedelta(hours=2), [(late, acc)])
    _event(clocked, now - timedelta(minutes=40))
    try:
        assert asyncio.run(notifications_api.tick(now)) == 1
        assert asyncio.run(notifications_api.tick(now + timedelta(minutes=5))) == 0, "the sweep filed twice"
        rows = _rows(A, "clock_in_missed")
        assert [(r.employee_id, notifications_api._row(r)["data"]["shift_id"]) for r in rows] == [(late, running)]
        assert rows[0].text.startswith("Late has not clocked in for the "), rows[0].text
        daily, cancelled, broken = (_employee(n) for n in ("Daily", "Cancelled", "Broken"))
        everyone = (late, clocked, early, daily, cancelled, broken)
        fx.store_blob(A, "roles", {"assignments": {str(e): "chatter" for e in everyone}})
        yday = now - timedelta(days=1, minutes=30)
        every_day = "[1, 2, 3, 4, 5, 6, 7]"
        _edit_shift(_shift(yday, yday + timedelta(hours=2), [(daily, acc)]), repeat_days=every_day)
        _edit_shift(_shift(yday, yday + timedelta(hours=2), [(cancelled, acc)]), repeat_days=every_day,
                    cancelled_dates=f'["{now.date().isoformat()}"]')
        _edit_shift(_shift(now - timedelta(minutes=30), now + timedelta(hours=1), [(broken, acc)]), tz="Not/AZone")
        assert asyncio.run(notifications_api.tick(now)) == 1
        assert [r.employee_id for r in _rows(A, "clock_in_missed")] == [late, daily]
        _time_tracking(OWNER_A, {"enabled": False})
        _clear()
        assert asyncio.run(notifications_api.tick(now)) == 0
    finally:
        fx.store_blob(A, "roles", {})
        _time_tracking(OWNER_A, {"enabled": False})


def _edit_shift(shift_id: int, **values) -> None:
    async def _run():
        async with get_session() as s:
            sh = await s.get(Shift, shift_id)
            for k, v in values.items():
                setattr(sh, k, v)
    asyncio.run(_run())


def case_the_sweep_drops_rows_past_retention():
    _clear()
    now = datetime(2026, 6, 1)

    async def _seed():
        async with get_session() as s:
            for days, text in ((91, "old"), (89, "recent")):
                s.add(AgencyNotification(agency_user_id=A, kind="role_changed", text=text,
                                         created_at=now - timedelta(days=days)))
    asyncio.run(_seed())
    asyncio.run(notifications_api.tick(now))
    assert [r.text for r in _rows(A)] == ["recent"]


def case_the_sweep_pushes_unread_once_to_each_agency_it_pruned_unread_rows_of():
    _clear()
    now = datetime(2026, 6, 1)
    table = ((A, 91, False), (A, 92, True), (A, 1, False), (B, 91, True), (B, 1, False))

    async def _seed():
        async with get_session() as s:
            for agency, days, read in table:
                at = now - timedelta(days=days)
                s.add(AgencyNotification(agency_user_id=agency, kind="role_changed", text=f"{days}d",
                                         created_at=at, read_at=at if read else None))
    asyncio.run(_seed())
    pushed: list[tuple] = []
    original = events.publish_state
    events.publish_state = lambda kind, **kw: pushed.append((kind, kw))
    try:
        assert asyncio.run(notifications_api.tick(now)) == 0
        assert pushed == [("agency_notifications", {"agency": events.owner_audience(A), "unread": 1})], pushed
        pushed.clear()
        assert asyncio.run(notifications_api.tick(now)) == 0
        assert pushed == [], f"a sweep that pruned nothing pushed: {pushed}"
    finally:
        events.publish_state = original
    assert [r.text for r in _rows(A)] == ["1d"] and [r.text for r in _rows(B)] == ["1d"]



def case_action_label_names_known_actions_and_leaves_the_rest():
    label = audit_labels.action_label
    assert label("PUT /admin/settings/roles") == "Changed role settings"
    assert label("PUT /admin/settings/sales") == "Saved settings"
    assert label("DELETE /admin/employees/12") == "Deactivated an employee"
    assert label("POST /admin/employees/12/2fa/reset") == "Reset an employee's 2FA"
    assert label("DELETE /api/of/v2/messages/99") == "Unsent a message"
    assert label("DELETE /api/of/v2/messages/queue/99") == "Unsent a mass message"
    assert label("clock.auto_out") == "Clocked out for inactivity"
    assert label("POST /admin/something-new") is None
    assert label("DELETE /admin/employees/12/extra") is None


def case_the_audit_log_filters_by_from_and_to_and_labels_rows():
    emp = _employee("Auditee")

    async def _seed():
        async with get_session() as s:
            for day, action in ((1, "DELETE /admin/employees/1"), (2, "clock.in"), (3, "POST /admin/zzz")):
                s.add(Action(employee_id=emp, action=action, at=datetime(2026, 3, day, 12)))
    asyncio.run(_seed())

    def got(**params):
        r = OWNER_A.get("/admin/audit", params={"employee_id": emp, **params})
        assert r.status_code == 200, r.text
        return [(a["action"], a["label"]) for a in r.json()["actions"]]
    assert got() == [("POST /admin/zzz", None), ("clock.in", "Clocked in"),
                     ("DELETE /admin/employees/1", "Deactivated an employee")]
    assert [a for a, _ in got(**{"from": "2026-03-02"})] == ["POST /admin/zzz", "clock.in"]
    assert [a for a, _ in got(to="2026-03-02")] == ["clock.in", "DELETE /admin/employees/1"], "a date-only `to` includes its day"
    assert [a for a, _ in got(**{"from": "2026-03-02T00:00:00Z", "to": "2026-03-02T12:00:00Z"})] == []
    assert [a for a, _ in got(**{"from": "2026-03-02T13:00:00+02:00", "to": "2026-03-03T00:00:00Z"})] == ["clock.in"]
    assert [a for a, _ in got(**{"from": "2026-03-02T11:00:00.000Z", "to": "2026-03-03T00:00:00.000Z"})] == ["clock.in"]
    assert OWNER_A.get("/admin/audit", params={"from": "yesterday"}).status_code == 422
    assert OWNER_B.get("/admin/audit", params={"employee_id": emp, "from": "2026-01-01"}).json()["actions"] == []


def case_the_audit_log_hides_the_apps_background_writes_unless_asked():
    emp = _employee("Backgrounder")

    async def _seed():
        async with get_session() as s:
            for minute, action in ((1, "POST /admin/perflog/ingest"), (2, "PUT /admin/settings/sales"),
                                   (3, "POST /admin/errors"), (4, "POST /admin/perflog/ingest"),
                                   (5, "DELETE /admin/employees/1"), (6, "POST /admin/perflog/ingest")):
                s.add(Action(employee_id=emp, action=action, at=datetime(2026, 4, 1, 12, minute)))
    asyncio.run(_seed())

    def got(**params):
        r = OWNER_A.get("/admin/audit", params={"employee_id": emp, **params})
        assert r.status_code == 200, r.text
        return [a["action"] for a in r.json()["actions"]]
    assert got() == ["DELETE /admin/employees/1", "PUT /admin/settings/sales"]
    assert got(limit=1, offset=1) == ["PUT /admin/settings/sales"], "paginated after the filter"
    assert got(include_background="true") == [
        "POST /admin/perflog/ingest", "DELETE /admin/employees/1", "POST /admin/perflog/ingest",
        "POST /admin/errors", "PUT /admin/settings/sales", "POST /admin/perflog/ingest",
    ]


def _like(pattern: str, value: str) -> bool:
    rx = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c.lstrip("\\"))
                 for c in re.findall(r"\\.|.", pattern))
    return re.fullmatch(rx, value, re.S) is not None


def case_every_audit_kind_matches_exactly_the_labelled_actions_of_that_kind():
    samples = [(f"{m} " if m else "") + re.sub(r"\{[a-z_]+\}", "7", p) for m, p, _, _ in audit_labels._ACTION_LABELS]
    samples += ["POST /admin/zzz", "DELETE /admin/employees/7/extra", "POST /api/of/v2/chats/7/messages/x",
                "POST /api/of/v2/chats/7/mark-as-read", "POST /admin/perflog/ingest"]
    first_kind = {a: next((k for m, p, _, k in audit_labels._ACTION_LABELS
                           if audit_labels._pattern(m, p).match(a)), None) for a in samples}
    for kind in audit_labels.AUDIT_KINDS:
        likes, pattern = audit_labels.kind_match(kind)
        like_hit = {a for a in samples if any(_like(p, a) for p in likes)}
        regex_hit = {a for a in samples if re.match(pattern, a)}
        assert regex_hit <= like_hit, (kind, regex_hit - like_hit)
        got = like_hit & regex_hit
        want = {a for a, k in first_kind.items() if k is not None and kind in ("named", k)}
        assert got == want, (kind, got ^ want)
    assert all(first_kind[a] is None for a in samples[-5:])


def case_the_audit_log_filters_by_kind_in_sql():
    emp = _employee("Kinded")
    seeded = ("POST /api/of/v2/chats/5/mark-as-read", "POST /api/of/v2/chats/5/messages", "POST /api/of/v2/posts",
              "POST /api/of/v2/vault/sync", "POST /api/of/v2/messages/queue", "clock.in", "PUT /admin/settings/sales",
              "POST /api/of/v2/chats/5/mark-as-read", "DELETE /api/of/v2/messages/9", "s4s.request_send",
              "PUT /api/of/v2/subscriptions/3/note", "POST /admin/perflog/ingest", "PUT /api/of/v2/posts/4", "PUT /api/of/v2/queue/posts/6",
              "POST /api/of/v2/scheduled-sends")

    async def _seed():
        async with get_session() as s:
            for minute, action in enumerate(seeded):
                s.add(Action(employee_id=emp, account_id="kind-acc", action=action,
                             at=datetime(2026, 5, 1, 12, minute)))
    asyncio.run(_seed())

    def got(client=OWNER_A, **params):
        r = client.get("/admin/audit", params={"employee_id": emp, **params})
        assert r.status_code == 200, r.text
        return [a["action"] for a in r.json()["actions"]]
    sends = ["POST /api/of/v2/messages/queue", "POST /api/of/v2/chats/5/messages"]
    assert got(kind="sends") == sends
    assert got(kind="posts") == ["PUT /api/of/v2/queue/posts/6", "PUT /api/of/v2/posts/4", "POST /api/of/v2/posts"]
    assert got(kind="team") == ["clock.in"]
    assert got(kind="setup") == ["PUT /admin/settings/sales"]
    assert got(kind="fans") == ["PUT /api/of/v2/subscriptions/3/note"]
    assert got(kind="s4s") == ["s4s.request_send"]
    assert got(kind="named") == [a for a in reversed(seeded) if audit_labels.action_label(a)]
    assert got(kind="sends", include_background="true") == sends
    assert got(kind="sends", limit=1, offset=1) == sends[1:2], "paged after the kind filter"
    assert got(kind="sends", limit=2, offset=2) == sends[2:]
    assert len(got()) == len(seeded) - 1, "no kind = every row, as before"
    assert OWNER_A.get("/admin/audit", params={"kind": "vault"}).status_code == 422
    assert got(OWNER_B, kind="sends") == [], "kind never widens a non-admin's scope"
    assert OWNER_B.get("/admin/audit", params={"kind": "sends", "account_id": "kind-acc"}).json()["actions"] == []


def case_agency_notifications_etag_304_and_invalidation():
    _clear()
    asyncio.run(notifications_api.notify(A, [Notice(kind="role_changed", text="Initial notice")]))

    r1 = OWNER_A.get("/admin/agency-notifications?limit=30", headers={"Accept-Encoding": "gzip"})
    assert r1.status_code == 200, r1.text
    etag1 = r1.headers.get("etag")
    assert etag1 and etag1.startswith('W/"'), dict(r1.headers)
    assert "cookie" in (r1.headers.get("vary") or "").lower(), dict(r1.headers)

    r2 = OWNER_A.get(
        "/admin/agency-notifications?limit=30",
        headers={"Accept-Encoding": "gzip", "If-None-Match": etag1},
    )
    assert r2.status_code == 304, (r2.status_code, dict(r2.headers))
    assert r2.content == b"", r2.content
    assert r2.headers.get("etag") == etag1

    nid = r1.json()["notifications"][0]["id"]
    assert OWNER_A.post(f"/admin/agency-notifications/{nid}/read").status_code == 200
    r3 = OWNER_A.get(
        "/admin/agency-notifications?limit=30",
        headers={"Accept-Encoding": "gzip", "If-None-Match": etag1},
    )
    assert r3.status_code == 200, r3.status_code
    assert r3.headers.get("etag") != etag1
    assert r3.json()["unread"] == 0


_harness.run()
