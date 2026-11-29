#!/usr/bin/env python3
from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import copy  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import requests  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select  # noqa: E402

import fansly_backend  # noqa: E402
import mass_queue_api  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MASS_RUN_RUNNING, MassBroadcastCache, MassMessageFunnel, MassRun, Message  # noqa: E402
from fansly_shim import FanslyShimClient, FanslyUnsupported, platform_live_check  # noqa: E402
from side_effect_gate import classify  # noqa: E402
from test_fansly_mass_writes import (  # noqa: E402
    _BROADCAST, _GROUP, _MEMBERSHIP, _ROUTE, FAN, LIST, OTHER_FAN, _bodies, _creator, _fake, _ledger,
    _mass_runs, _messaged, _on, _post, _posts, _rows, _then, _wire,
)

_SCHED = "platform_lacks:schedule_mass_message"
_AT, _AT_MS = "2030-01-01T00:00:00.000Z", 1893456000000
_SCHEDULED = ("GET", "/message/broadcast/scheduled")
_SCHEDULED_WIRE = [*_MEMBERSHIP, *_MEMBERSHIP, _SCHEDULED, _GROUP, *_MEMBERSHIP, _BROADCAST, _SCHEDULED]
_ROUTE_AT = {**_ROUTE, "scheduled_date": _AT}


_UNGRANTED = {"PLATFORM_LIVE_CHECK": ""}


def _content(row: dict) -> str | None:
    try:
        return json.loads(row["messageTemplate"]).get("content")
    except json.JSONDecodeError:
        return None


def _new_rows(fake, text: str) -> list[dict]:
    return [r for r in fake.scheduled_broadcasts["scheduledBroadcastMessages"] if _content(r) == text]


def _upstream(aid: str) -> list[str | None]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return [u for (u,) in c.execute("SELECT upstream_id FROM send_ops WHERE account=? ORDER BY rowid", (aid,))]


async def case_ungranted_schedule_sends_ms_scheduled_for_and_returns_the_new_rows_id_with_the_run_open():
    assert classify(fansly_backend.Shim, "schedule_mass_message")[0] == "built"
    aid, fake = await _creator(), _fake(FAN)
    status, out, _builds = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED, {"x-op-id": "op-89-1"})
    assert status == 200, (status, out)
    assert _wire(fake) == _SCHEDULED_WIRE, fake.calls
    gid = _bodies(fake, scheduled_for=_AT_MS)
    (row,) = _new_rows(fake, "hey all")
    assert (row["status"], row["groupId"], row["scheduledFor"]) == (1, gid, _AT_MS), row
    assert {k: out[k] for k in ("success", "groupId", "id")} == {"success": True, "groupId": gid,
                                                                 "id": row["id"]}, out
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, int(row["id"]))] and _ledger(aid) == ["sent"]
    assert _upstream(aid) == [row["id"]], _upstream(aid)
    assert mass_queue_api._send_keys == {}


async def case_a_pre_existing_lookalike_row_is_never_matched():
    aid, fake = await _creator(), _fake(FAN)
    first = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED, {"x-op-id": "op-89-look-a"})
    second = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED, {"x-op-id": "op-89-look-b"})
    assert (first[0], second[0]) == (200, 200), (first, second)
    rows = _new_rows(fake, "hey all")
    assert len({(r["groupId"], r["scheduledFor"]) for r in rows}) == 1 and len(rows) == 2, rows
    assert [first[1]["id"], second[1]["id"]] == [r["id"] for r in rows], (first[1], second[1], rows)
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, int(r["id"])) for r in rows], rows
    assert _ledger(aid) == ["sent", "sent"]


def _also_add_a_twin(fake):
    def add():
        twin = copy.deepcopy(fake.scheduled_broadcasts["scheduledBroadcastMessages"][-1])
        twin["id"] = fake.mint()
        fake.scheduled_broadcasts["scheduledBroadcastMessages"].append(twin)
    return _then(fake, add)


def _drop_the_new_row(fake):
    return _then(fake, lambda: fake.scheduled_broadcasts["scheduledBroadcastMessages"].pop())


async def case_two_or_zero_new_matching_rows_leave_the_ledger_uncertain_and_never_send_again():
    for n, effect in enumerate((_also_add_a_twin, _drop_the_new_row)):
        aid, fake = await _creator(), _fake(FAN)
        _on(fake, "POST", "/message/broadcast", effect(fake))
        status, detail, _builds = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED,
                                              {"x-op-id": f"op-89-ambiguous-{n}"})
        assert detail["op_state"] == "uncertain", (n, status, detail)
        assert _wire(fake) == _SCHEDULED_WIRE, (n, fake.calls)
        assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, None)] and _ledger(aid) == ["uncertain"], n
        assert _upstream(aid) == [None], (n, _upstream(aid))
        status, detail, _builds = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED,
                                              {"x-op-id": f"op-89-ambiguous-{n}"})
        assert (status, detail["error"]) == (409, "op_uncertain"), (n, status, detail)
        assert [p for p, _b in _posts(fake)] == ["/group", "/message/broadcast"], (n, fake.calls)
        assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, None)] and _ledger(aid) == ["uncertain"], n
        mass_queue_api._send_keys.clear()


async def case_a_failed_re_read_after_the_broadcast_post_is_uncertain_with_no_retry():
    aid, fake = await _creator(), _fake(FAN)
    reads = []

    def effect(call):
        reads.append(1)
        if len(reads) == 2:
            raise requests.exceptions.ConnectionError("connection reset")
        return call()
    _on(fake, "GET", "/message/broadcast/scheduled", effect)
    status, detail, _builds = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED, {"x-op-id": "op-89-re"})
    assert detail["op_state"] == "uncertain", (status, detail)
    assert _wire(fake) == _SCHEDULED_WIRE[:-1], fake.calls
    assert len(_new_rows(fake, "hey all")) == 1, fake.scheduled_broadcasts
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, None)] and _ledger(aid) == ["uncertain"]
    assert _upstream(aid) == [None], _upstream(aid)
    mass_queue_api._send_keys.clear()


async def case_bad_dates_and_save_for_later_refuse_before_any_request_key_or_row():
    for extra, reason in (({"scheduled_date": "tomorrow"}, f"{_SCHED}:scheduled_date"),
                          ({"scheduled_date": "2000-01-01T00:00:00.000Z"}, f"{_SCHED}:scheduled_date"),
                          ({"save_for_later": True}, f"{_SCHED}:save_for_later"),
                          ({"save_for_later": True, "scheduled_date": _AT}, f"{_SCHED}:save_for_later")):
        aid, fake = await _creator(), _fake(FAN)
        got = await _post(aid, {**_ROUTE, **extra}, fake.client, _UNGRANTED, {"x-op-id": "op-89-bad"})
        assert got == (501, reason, []), (extra, got)
        assert fake.calls == [] and mass_queue_api._send_keys == {}, (extra, fake.calls)
        assert await _rows(aid) == (0, 0, 0, []), extra


async def case_an_ungranted_two_member_list_schedules_once():
    aid, fake = await _creator(), _fake(FAN, "900000000000000003")
    status, out, _builds = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED, {"x-op-id": "op-89-two"})
    assert status == 200 and _wire(fake) == _SCHEDULED_WIRE, (status, out, fake.calls)
    (row,) = _new_rows(fake, "hey all")
    assert out["id"] == row["id"] and await _mass_runs(aid) == [(MASS_RUN_RUNNING, int(row["id"]))], (out, row)


async def case_schedule_caller_refusals_answer_under_the_schedule_method_with_no_write_or_row():
    padding = (str(900_000_000_000_001_000 + i) for i in range(49))
    for name, members, extra, env, messaged, wire in (
            ("cell_mode", (FAN,), {}, {"OI_CELL_MAP": "/nonexistent/placement.json"}, False, []),
            ("list_incomplete", (FAN, *padding), {}, {}, False, _MEMBERSHIP),
            ("contact_guard:1", (FAN,), {"exclude_replied_hours": 6}, {}, True, _MEMBERSHIP)):
        aid, fake = await _creator(), _fake(*members)
        if messaged:
            await _messaged(aid, FAN)
        got = await _post(aid, {**_ROUTE_AT, **extra}, fake.client, {**_UNGRANTED, **env},
                          {"x-op-id": f"op-89-{name}"})
        assert got[:2] == (501, f"{_SCHED}:{name}"), (name, got)
        assert _wire(fake) == wire and _posts(fake) == [], (name, fake.calls)
        assert await _rows(aid) == (0, 0, 0, []) and mass_queue_api._send_keys == {}, name


class _OFSchedule:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def schedule_mass_message(self, **kw):
        self.calls.append(("schedule_mass_message", kw["text"], kw["scheduled_date"], kw["save_for_later"],
                           tuple(kw["user_lists"])))
        return {"id": 77301}


async def case_onlyfans_schedule_runs_as_before_with_no_ledger_row():
    aid, of = await _creator("onlyfans"), _OFSchedule()
    status, out, _builds = await _post(aid, {**_ROUTE_AT, "user_lists": ["fans"]}, lambda: of,
                                       _UNGRANTED)
    assert status == 200 and out["id"] == 77301, (status, out)
    assert of.calls == [("schedule_mass_message", "hey all", _AT, False, ("fans",))], of.calls
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, None)] and _ledger(aid) == []


def case_the_shim_schedule_takes_only_named_keywords_and_refuses_a_missing_date_before_any_request():
    params = inspect.signature(fansly_backend.Shim.schedule_mass_message).parameters
    assert not [p for p in params.values() if p.kind is inspect.Parameter.VAR_KEYWORD], params
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for n, p in params.items() if n not in ("self", "text"))
    assert params["_before_broadcast"].default is inspect.Parameter.empty
    send = set(inspect.signature(fansly_backend.Shim.send_mass_message).parameters)
    assert set(params) == send | {"scheduled_date", "save_for_later"}, set(params) ^ send
    fake = _fake(FAN)
    client = fake.client()
    for value, reason in (({}, f"{_SCHED}:scheduled_date"), ({"scheduled_date": "2000-01-01T00:00:00Z"},
                                                             f"{_SCHED}:scheduled_date"),
                          ({"save_for_later": True}, f"{_SCHED}:save_for_later"),
                          ({"price": 5}, f"{_SCHED}:media"),
                          ({"scheduled_date": _AT, "price": 5}, f"{_SCHED}:media")):
        try:
            client.schedule_mass_message(text="x", user_lists=[LIST], _before_broadcast=lambda _g: None, **value)
        except FanslyUnsupported as e:
            assert e.reason == reason, (value, e.reason)
        else:
            raise AssertionError(f"{value} scheduled")
    assert fake.calls == [], fake.calls


_CANCEL = "platform_lacks:cancel_scheduled_mass_message"
_UNSETTLED, _SETTLED = ([False], [(False, False)], [False]), ([True], [(True, True)], [True])
_ERROR = SimpleNamespace(status_code=500, text="{}", json=lambda: {"success": False, "error": {"code": 0}})


def _cancel_grant(aid: str) -> dict:
    return {"PLATFORM_LIVE_CHECK": f"{aid}:cancel_scheduled_mass_message:fan={FAN}"}


class _MarkedCancelShim(FanslyShimClient):
    @platform_live_check("a platform whose cancel still waits on its Live check")
    def cancel_scheduled_mass_message(self, queue_id):
        return FanslyShimClient.cancel_scheduled_mass_message(self, queue_id)


def _cancel_path(qid: str) -> tuple[str, str]:
    return "POST", f"/message/broadcast/scheduled/{qid}/cancel"


def _pending(fake, recipients=None) -> str:
    gid, qid = fake.mint(), fake.mint()
    fake.scheduled_broadcasts["groups"].append({
        "id": gid, "type": 3, "groupFlags": 32, "groupFlagsMetadata": "",
        "users": [{"userId": fake.account_id, "permissionFlags": 65535}],
        "recipients": [{"recipientId": LIST, "type": 30000}] if recipients is None else recipients})
    fake.scheduled_broadcasts["scheduledBroadcastMessages"].append({
        "id": qid, "groupId": gid, "accountId": fake.account_id, "status": 1,
        "messageTemplate": json.dumps({"content": "later"}), "version": 1, "scheduledFor": _AT_MS})
    return qid


async def _booked(aid: str, qid: str) -> None:
    sent = datetime.utcnow() - timedelta(hours=1)
    async with get_session() as s:
        funnel = MassMessageFunnel(name=f"funnel {aid} {qid}", opening_message="hey",
                                   steps_json=json.dumps([{"step": 1, "messages": ["m1"]}]))
        s.add(funnel)
        await s.flush()
        run = MassRun(account_id=aid, funnel_id=funnel.id, queue_id=int(qid), status="ok", body="later", sent_at=sent)
        s.add(run)
        await s.flush()
        s.add(Message(account_id=aid, fan_id=int(FAN), message_id=int(qid) + 7, direction="out", body="later",
                      created_at=sent, mass_run_id=run.id))
        s.add(MassBroadcastCache(account_id=aid, queue_id=int(qid), sent_at=sent, body_text="later",
                                 is_canceled=False, can_unsend=True, fetched_at=datetime.utcnow()))


async def _books(aid: str, qid: str) -> tuple:
    async with get_session() as s:
        cache = (await s.execute(select(MassBroadcastCache.is_canceled).where(
            MassBroadcastCache.account_id == aid, MassBroadcastCache.queue_id == int(qid)))).scalars().all()
        runs = [tuple(r) for r in (await s.execute(
            select(MassRun.discovery_closed_at.is_not(None), MassRun.unsent_at.is_not(None))
            .where(MassRun.account_id == aid, MassRun.queue_id == int(qid)))).all()]
        mirror = (await s.execute(select(Message.is_unsent).where(
            Message.account_id == aid, Message.message_id == int(qid) + 7))).scalars().all()
    return cache, runs, mirror


async def _cancel(aid: str, qid: str, fake, env: dict, *, marked: bool = False) -> tuple:
    builds: list[str] = []

    def load():
        builds.append(aid)
        return fake.client()
    with patch.object(server, "_resolve_account_id", lambda _r: aid), patch.object(server, "_get_client", load), \
            patch.object(mass_queue_api, "_cancel_listed_post", side_effect=AssertionError("post cancel")), \
            patch.dict(os.environ, env), \
            (patch.object(fansly_backend, "Shim", _MarkedCancelShim) if marked else contextlib.nullcontext()):
        try:
            out = await mass_queue_api.of_cancel_scheduled(SimpleNamespace(headers={}), int(qid), type_="chat")
        except HTTPException as e:
            return e.status_code, e.detail, builds
        except fansly_backend.APIError as e:
            answer = await server.app.exception_handlers[fansly_backend.APIError](None, e)
            return answer.status_code, json.loads(answer.body)["detail"], builds
    return 200, out, builds


def _queued(fake, qid: str) -> list[dict]:
    return [r for r in fake.scheduled_broadcasts["scheduledBroadcastMessages"] if r["id"] == qid]


async def case_an_ungranted_cancel_posts_once_with_no_audience_read_confirms_raw_and_settles_the_run():
    assert classify(fansly_backend.Shim, "cancel_scheduled_mass_message")[0] == "built"
    aid, fake = await _creator(), _fake(FAN)
    env = _UNGRANTED
    status, scheduled, _builds = await _post(aid, _ROUTE_AT, fake.client, env, {"x-op-id": "op-91-1"})
    assert status == 200, (status, scheduled)
    qid = scheduled["id"]
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, int(qid))], await _mass_runs(aid)
    assert await _books(aid, qid) == ([], [(False, False)], [])
    fake.calls.clear()
    assert await _cancel(aid, qid, fake, env) == (200, {"success": True}, [aid])
    assert _wire(fake) == [_cancel_path(qid), _SCHEDULED], fake.calls
    assert [b for _p, b in _posts(fake)] == [None], fake.calls
    assert _queued(fake, qid) == [] and _new_rows(fake, "hey all") == [], fake.scheduled_broadcasts
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, int(qid))], await _mass_runs(aid)
    assert await _books(aid, qid) == ([], [(False, True)], [])
    assert _ledger(aid) == ["sent"], _ledger(aid)


async def case_a_re_read_keeping_the_row_at_status_3_is_done():
    aid, fake = await _creator(), _fake(FAN)
    qid = _pending(fake)
    await _booked(aid, qid)
    row = copy.deepcopy(_queued(fake, qid)[0])
    _on(fake, *_cancel_path(qid), _then(fake, lambda: fake.scheduled_broadcasts["scheduledBroadcastMessages"]
                                        .append({**row, "status": 3})))
    assert await _cancel(aid, qid, fake, _UNGRANTED) == (200, {"success": True}, [aid])
    assert _wire(fake) == [_cancel_path(qid), _SCHEDULED], fake.calls
    assert await _books(aid, qid) == _SETTLED and _ledger(aid) == []
    aid, fake = await _creator(), _fake(FAN)
    qid = _pending(fake)
    await _booked(aid, qid)
    marked_row = copy.deepcopy(_queued(fake, qid)[0])
    _on(fake, *_cancel_path(qid), _then(fake, lambda: fake.scheduled_broadcasts["scheduledBroadcastMessages"]
                                        .append({**marked_row, "status": 3})))
    assert await _cancel(aid, qid, fake, _cancel_grant(aid), marked=True) == (200, {"success": True}, [aid])
    assert _wire(fake) == [_SCHEDULED, *_MEMBERSHIP, _cancel_path(qid), _SCHEDULED], fake.calls


async def case_a_marked_cancel_without_its_grant_refuses_before_any_client_or_request():
    aid, fake = await _creator(), _fake(FAN)
    qid = _pending(fake)
    await _booked(aid, qid)
    for env in ({"PLATFORM_LIVE_CHECK": ""},
                {"PLATFORM_LIVE_CHECK": f"{aid}:send_mass_message:fan={FAN},{aid}:schedule_mass_message:fan={FAN}"}):
        assert await _cancel(aid, qid, fake, env, marked=True) == (501, _CANCEL, []), env
    assert fake.calls == [] and len(_queued(fake, qid)) == 1, fake.calls
    assert await _books(aid, qid) == _UNSETTLED and _ledger(aid) == []


def _set(**kw):
    return lambda fake, qid: _queued(fake, qid)[0].update(kw)


def _twice(fake, qid):
    fake.scheduled_broadcasts["scheduledBroadcastMessages"].append(copy.deepcopy(_queued(fake, qid)[0]))


async def case_a_marked_cancel_of_an_unknown_foreign_non_pending_malformed_or_ambiguous_row_fails_closed():
    other = "900000000000000999"
    lists = {"two lists": [{"recipientId": LIST, "type": 30000}, {"recipientId": other, "type": 30000}],
             "list and exclude": [{"recipientId": LIST, "type": 30000}, {"recipientId": other, "type": 30001}],
             "exclude only": [{"recipientId": LIST, "type": 30001}], "no recipient": []}
    rows = {"unknown": None, "foreign": _set(accountId=other), "cancelled": _set(status=3),
            "status 2": _set(status=2), "string status": _set(status="1"), "number id": None,
            "unlisted group": _set(groupId=other), "twice": _twice}
    for name in (*rows, *lists):
        aid, fake = await _creator(), _fake(FAN)
        qid = _pending(fake, lists.get(name))
        if rows.get(name):
            rows[name](fake, qid)
        if name == "unknown":
            qid = fake.mint()
        if name == "number id":
            _queued(fake, qid)[0]["id"] = int(qid)
        await _booked(aid, qid)
        got = await _cancel(aid, qid, fake, _cancel_grant(aid), marked=True)
        assert got == (501, f"{_CANCEL}:audience_unknown", [aid]), (name, got)
        assert _wire(fake) == [_SCHEDULED], (name, fake.calls)
        assert await _books(aid, qid) == _UNSETTLED and _ledger(aid) == [], name


async def case_a_marked_cancel_on_a_list_holding_anyone_but_the_granted_fan_refuses_with_no_write():
    padding = tuple(str(900_000_000_000_001_000 + i) for i in range(49))
    for members, reason, gone in (((FAN, OTHER_FAN), _CANCEL, False), ((OTHER_FAN,), _CANCEL, False),
                                  ((), _CANCEL, False), ((FAN, *padding), f"{_CANCEL}:list_incomplete", False),
                                  ((FAN,), _CANCEL, True)):
        aid, fake = await _creator(), _fake(*members)
        qid = _pending(fake)
        if gone:
            del fake.lists[LIST]
        await _booked(aid, qid)
        got = await _cancel(aid, qid, fake, _cancel_grant(aid), marked=True)
        assert got == (501, reason, [aid]), (members, got)
        assert _wire(fake) == [_SCHEDULED, *_MEMBERSHIP[:1 if gone else 2]] and _posts(fake) == [], fake.calls
        assert len(_queued(fake, qid)) == 1 and await _books(aid, qid) == _UNSETTLED and _ledger(aid) == [], members


def _answer(**kw):
    def effect(call):
        out = call()
        out.json()["response"].update(kw)
        return out
    return effect


async def case_a_cancel_its_answer_or_raw_re_read_does_not_confirm_answers_502_and_runs_no_bookkeeping():
    def still(status, **overrides):
        def effect_of(fake, qid):
            row = copy.deepcopy(_queued(fake, qid)[0])
            return _then(fake, lambda: fake.scheduled_broadcasts["scheduledBroadcastMessages"]
                         .append({**row, "status": status, **overrides}))
        return effect_of
    for name, effect_of, reread in (
            ("answer status 1", lambda _f, _q: _answer(status=1), False),
            ("answer status 2", lambda _f, _q: _answer(status=2), False),
            ("answer another id", lambda _f, _q: _answer(id="900000000000000998"), False),
            ("answer not a row", lambda _f, _q: _answer(id=None, status=None), False),
            ("error answer", lambda _f, _q: lambda call: (call(), _ERROR)[1], False),
            ("re-read still pending", still(1), True),
            ("re-read status 2", still(2), True),
            ("re-read missing id", still(1, id=None), True),
            ("re-read invalid status on another row", still("pending", id="65"), True)):
        aid, fake = await _creator(), _fake(FAN)
        qid = _pending(fake)
        await _booked(aid, qid)
        _on(fake, *_cancel_path(qid), effect_of(fake, qid))
        status, detail, _builds = await _cancel(aid, qid, fake, _UNGRANTED)
        assert status == 502 and qid in detail, (name, status, detail)
        assert _wire(fake) == [_cancel_path(qid), *[_SCHEDULED][:reread]], (name, fake.calls)
        assert await _books(aid, qid) == _UNSETTLED and _ledger(aid) == [], name


async def case_empty_date_cannot_send_immediately():
    aid, fake = await _creator(), _fake(FAN)
    got = await _post(aid, {**_ROUTE, "scheduled_date": ""}, fake.client, _UNGRANTED)
    assert got == (501, f"{_SCHED}:scheduled_date", []), got
    assert not fake.calls and not _ledger(aid)


async def case_cancel_refuses_in_cells_before_loading_the_client():
    aid, fake = await _creator(), _fake(FAN)
    qid = _pending(fake)
    got = await _cancel(aid, qid, fake, {**_cancel_grant(aid), "OI_CELL_MAP": "/nonexistent/placement.json"})
    assert got == (501, "platform_lacks:cancel_scheduled_mass_message:cell_mode", []), got
    assert not fake.calls


async def case_cancel_a_relay_schedule_even_after_the_list_grows():
    aid, fake = await _creator(), _fake(FAN)
    status, out, _ = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED)
    assert status == 200, out
    fake.members[LIST].append(OTHER_FAN)
    got = await _cancel(aid, out["id"], fake, _cancel_grant(aid), marked=True)
    assert got[:2] == (200, {"success": True}), got
    assert _wire(fake)[-3:] == [_SCHEDULED, _cancel_path(out["id"]), _SCHEDULED]


async def case_schedule_expiring_during_group_creation_is_refused_before_delivery():
    import side_effect_gate

    aid, fake = await _creator(), _fake(FAN)
    clock = SimpleNamespace(time=lambda: (_AT_MS - 10_000) / 1000)

    def expire():
        clock.time = lambda: (_AT_MS + 1) / 1000

    _on(fake, "POST", "/group", _then(fake, expire))
    with patch.object(side_effect_gate, "time", clock):
        got = await _post(aid, _ROUTE_AT, fake.client, _UNGRANTED)
    assert got[:2] == (501, f"{_SCHED}:scheduled_date"), got
    assert not fake.broadcasts and _ledger(aid) == ["refused"]
    assert await _mass_runs(aid) == [("failed", None)]


if __name__ == "__main__":
    _harness.run()
