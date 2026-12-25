#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from functools import partial  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="privacy_automation_gates_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import automations.mass_premade  # noqa: E402,F401
import automations.full_ai_live as full_ai_live  # noqa: E402
import automations.priority_mass as pm  # noqa: E402
import automations.send_mass_message  # noqa: E402,F401
import audiences  # noqa: E402
import mass_queue_api  # noqa: E402
import smart_list_rules  # noqa: E402
from automations import autoreply, nudge_online, send_followup  # noqa: E402
import platforms  # noqa: E402
import run_decide  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
import side_effect_gate as gate  # noqa: E402
import webhook_dispatch  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import List as ListModel  # noqa: E402
from db.models import (Account, AutomationRule, Fan, ListMember, Message, PriorityMassRun,  # noqa: E402
                       Transaction, User, UserAccount)
from privacy_shim import PrivacyShimClient, wide_id  # noqa: E402
from test_ws import FakeConnect, HANDSHAKE, PrivacyWebSocket, client as socket_client, echo_from_wire, room, rooms  # noqa: E402

http = _harness.make_client()

AID, FANSLY_AID, OF_AID, OTHER_PRIVACY_AID = "8846101", "8846102", "8846103", "8846104"
FAN = 9461
LIST = "900000000000000777"
_WATCHED = ("list_users_in", "get_list", "get_lists", "subscribers", "following", "send_message",
            "send_mass_message", "schedule_mass_message", "block_user", "restrict_user", "follow_user", "create_post",
            "unsend_message", "delete_post")


class _Spy(PrivacyShimClient):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def _request(self, method, path, *_a, **_k):
        self.calls.append(f"{method} {path}")
        raise AssertionError(f"privacy request {method} {path}")


def _watch(name: str):
    def call(self, *a, **k):
        self.calls.append(name)
        return getattr(PrivacyShimClient, name)(self, *a, **k)
    return call


for _name in _WATCHED:
    setattr(_Spy, _name, _watch(_name))


async def _owner() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        creators = (AID, FANSLY_AID, OF_AID, OTHER_PRIVACY_AID)
        s.add_all([boss, *(Account(id=a, nickname=a) for a in creators)])
        await s.flush()
        s.add_all([UserAccount(user_id=boss.id, account_id=a) for a in creators])

asyncio.run(_owner())
account_registry.save_meta(AID, {"id": AID, "nickname": AID, "platform": "privacy"})
account_registry.save_meta(OTHER_PRIVACY_AID, {"id": OTHER_PRIVACY_AID, "platform": "privacy"})
account_registry.save_meta(FANSLY_AID, {"id": FANSLY_AID, "nickname": FANSLY_AID, "platform": "fansly"})
assert http.post("/auth/login", json={"username": "boss", "password": "pw"}).status_code == 200


@contextlib.contextmanager
def _unset():
    saved = os.environ.pop(gate.LIVE_CHECK_ENV, None)
    try:
        yield
    finally:
        if saved is not None:
            os.environ[gate.LIVE_CHECK_ENV] = saved


def _row_counts() -> dict[str, int]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def _delta(before: dict[str, int]) -> dict[str, int]:
    after = _row_counts()
    return {t: after[t] - before.get(t, 0) for t in after if after[t] != before.get(t, 0)}


def _call(method: str, path: str, client, *, headers=None, **kw):
    with patch.object(server, "_get_client", return_value=client):
        return http.request(method, path, headers={"X-Account-Id": AID, **(headers or {})}, **kw)


async def _run(kind: str, payload: dict) -> tuple[dict, dict[str, int], list[str]]:
    spy = _Spy()
    real = ax._make_client
    ax._make_client = lambda _aid: spy  # type: ignore[assignment]
    try:
        with _unset():
            before = _row_counts()
            result = await ax.run_once(AID, kind, payload=payload)
            delta = _delta(before)
    finally:
        ax._make_client = real  # type: ignore[assignment]
    return result, delta, spy.calls


_CLEAN_MASS = {"text": "hey all", "user_lists": [LIST], "exclude_replied_hours": 0, "exclude_inbound_hours": 0}
_LACKS_MASS = "platform_lacks:send_mass_message"
_MASS_QUEUE = "/api/of/v2/messages/queue"
_MASS_BODY = {"text": "olá pessoal", "user_ids": [9465, 9464, 9464, 9463], "excluded_users": [9463]}


async def case_mass_runners_refuse_before_any_list_read_claim_or_run_row():
    for kind, payload, reason in (
        ("send_mass_message", _CLEAN_MASS, f"{_LACKS_MASS}:audience_lists"),
        ("mass_premade", {"messages": [{"text": "m1", "user_lists": [LIST],
                                       "exclude_replied_hours": 0, "exclude_inbound_hours": 0}]}, _LACKS_MASS),
    ):
        result, delta, calls = await _run(kind, payload)
        assert (result["status"], result.get("reason")) == ("skipped", reason), (kind, result)
        assert (delta, calls) == ({"automation_runs": 1}, []), (kind, delta, calls)


async def case_mass_premade_is_refused_at_dispatch_for_privacy():
    result, delta, calls = await _run("mass_premade", _CLEAN_MASS)
    assert (result["status"], result.get("reason")) == ("skipped", _LACKS_MASS), result
    assert (delta, calls) == ({"automation_runs": 1}, []), (delta, calls)


def case_mass_queue_route_refuses_before_any_list_read_or_claim():
    bodies = ({"text": "hey all", "user_lists": [LIST]},
              {"text": "hey all", "user_lists": [LIST], "scheduled_date": "2026-12-01T10:00:00.000Z"},
              {"text": "hey all", "user_lists": [LIST], "save_for_later": True})
    for body, method in zip(bodies, ("send_mass_message:audience_lists", "schedule_mass_message", "schedule_mass_message")):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", "/api/of/v2/messages/queue", spy, json=body)
            delta = _delta(before)
        assert (r.status_code, r.json()["detail"]) == (501, f"platform_lacks:{method}"), (body, r.text)
        assert (delta, spy.calls) == ({}, []), (body, delta, spy.calls)


def _mass_socket_client(aid):
    client = socket_client()
    client.session.account_id = aid
    return client


def _mass_echo(conn, *, message_id=None):
    return echo_from_wire(conn, message_id=message_id, room_id="6b0de058001122a000001234")


def _mass_frames(conn):
    return [json.loads(raw[2:])[1] for kind, raw in conn.log
            if kind == "out" and raw.startswith('42["message",')]


@contextlib.contextmanager
def _mass_fixture(conn, day):
    with (
        _unset(),
        patch.object(send_ops, "_path", None),
        patch.object(send_ops, "_PRIVACY_MASS_DAY", f"date('{day}')"),
        patch("privacy_ws.PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn)),
        patch("privacy_ws.SEND_ECHO_TIMEOUT_S", .05),
    ):
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        yield


async def case_privacy_mass_job_sends_one_net_audience_and_records_the_run():
    client = _mass_socket_client(AID)
    conn = FakeConnect([HANDSHAKE + [lambda: _mass_echo(conn, message_id="6b0de058ebab000000000001"),
                                     lambda: _mass_echo(conn)]])
    payload = {"text": "olá da automação", "included_users": _MASS_BODY["user_ids"],
               "excluded_users": _MASS_BODY["excluded_users"], "exclude_replied_hours": 0, "exclude_inbound_hours": 0}
    with (
        _mass_fixture(conn, "2026-12-10"),
        patch.object(ax, "_make_client", return_value=client),
        patch.object(ax, "of_write_paced", partial(ax.of_write_paced, min_gap_s=0)),
    ):
        job = await ax.enqueue_job(AID, "send_mass_message", payload=payload)
        reply = await ax.run_once(AID, "send_mass_message")
        assert reply["status"] == "ok" and reply["recipients"] == 2, reply
        assert reply["job_id"] == job
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db, db:
            receipt, = db.execute("SELECT result FROM send_ops WHERE job_id=?", (job,)).fetchone()
            db.execute("UPDATE scheduled_jobs SET status='pending' WHERE id=?", (job,))
        async with get_session() as s:
            excluded = ListModel(account_id=AID, kind="exclude", name=audiences.MASSDMEXCLUDE_LIST)
            s.add(excluded)
            await s.flush()
            s.add_all([ListMember(list_id=excluded.id, fan_id=fan) for fan in (9464, 9465)])
            exclude_list_id = excluded.id
        try:
            with patch.object(ax, "_make_client") as build_client:
                replay = await ax.run_once(AID, "send_mass_message")
            build_client.assert_not_called()
        finally:
            async with get_session() as s:
                await s.delete(await s.get(ListModel, exclude_list_id))
        assert replay["job_id"] == job and replay.get("replayed") and replay["result"] == json.loads(receipt), replay
    emitted, = _mass_frames(conn)
    assert emitted["roomId"] is None and emitted["usersId"] == [int(AID), 9464, 9465], emitted
    assert emitted["message"]["content"] == payload["text"]
    assert reply["queue_id"] == wide_id(emitted["message"]["_id"])
    assert client.http.calls == []
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        run = db.execute("SELECT id, status, recipient_count, queue_id, sent_at, completed_at FROM mass_runs"
                         " WHERE account_id=? AND queue_id=?", (AID, reply["queue_id"])).fetchone()
        assert run[1:4] == ("ok", 2, reply["queue_id"]) and all(run[4:]), run
        assert db.execute("SELECT state, attempts, mass_run_id FROM send_ops WHERE job_id=?",
                          (job,)).fetchall() == [("sent", 1, run[0])]
        audience, = db.execute("SELECT audience_filter FROM mass_runs WHERE id=?", (run[0],)).fetchone()
        assert set(json.loads(audience)["included_users"]) == {9464, 9465}
        assert db.execute("SELECT fan_id FROM messages WHERE mass_run_id=? ORDER BY fan_id",
                          (run[0],)).fetchall() == [(9464,), (9465,)]


def case_privacy_mass_boot_heals_an_interrupted_run_with_a_receipt():
    asyncio.run(_mirror_employee())
    client = _mass_socket_client(AID)
    conn = FakeConnect([HANDSHAKE + [lambda: _mass_echo(conn)]])
    body = {"text": "confirmada", "user_ids": [9470]}
    with _mass_fixture(conn, "2026-12-10"):
        sent = _call("POST", _MASS_QUEUE, client, json=body, headers={"X-Op-Id": "privacy-boot-heal"})
        assert sent.status_code == 200, sent.text
        queue_id = int(sent.json()["id"])
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db, db:
            run_id, = db.execute("SELECT id FROM mass_runs WHERE account_id=? AND queue_id=?",
                                 (AID, queue_id)).fetchone()
            db.execute("UPDATE mass_runs SET status='interrupted', queue_id=NULL, sent_at=NULL WHERE id=?", (run_id,))
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        asyncio.run(ax._reconcile_orphans())
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
            assert db.execute("SELECT status, queue_id, sent_at IS NOT NULL FROM mass_runs WHERE id=?",
                              (run_id,)).fetchone() == ("ok", queue_id, 1)
    assert len(conn.urls) == len(_mass_frames(conn)) == 1


def case_privacy_mass_quota_counts_only_emits_per_creator_and_utc_day():
    asyncio.run(_mirror_employee())
    main = _mass_socket_client(AID)
    other = _mass_socket_client(OTHER_PRIVACY_AID)
    conn = FakeConnect([HANDSHAKE[:2] + ["41"], *[HANDSHAKE + [lambda: _mass_echo(conn)] for _ in range(10)]])

    def send(client, anchor):
        return _call("POST", _MASS_QUEUE, client, json=_MASS_BODY,
                     headers={"X-Op-Id": anchor, "X-Account-Id": client.account_id})

    with _mass_fixture(conn, "2026-12-11"):
        for n in range(5):
            sent = send(main, f"privacy-cap-{n}")
            assert sent.status_code == 200 and sent.json()["recipients"] == [9464, 9465], sent.text
        replay = send(main, "privacy-cap-4")
        assert replay.status_code == 200 and replay.json() == sent.json(), replay.text
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        connections = len(conn.urls)
        blocked = send(main, "privacy-cap-5")
        assert blocked.status_code == 429 and blocked.json()["detail"]["error"] == "privacy_mass_daily_limit", blocked.text
        assert len(_mass_frames(conn)) == 5 and len(conn.urls) == connections
        with patch.object(send_ops, "check_privacy_mass_quota", return_value=None):
            raced = send(main, "privacy-cap-race")
        assert raced.status_code == 429 and len(_mass_frames(conn)) == 5, raced.text
        first_other = send(other, "privacy-cap-other")
        assert first_other.status_code == 200 and len(_mass_frames(conn)) == 6, first_other.text
        with patch.object(send_ops, "_PRIVACY_MASS_DAY", "date('2026-12-12')"):
            sent_next_day = send(main, "privacy-cap-5")
        assert sent_next_day.status_code == 200 and len(_mass_frames(conn)) == 7, sent_next_day.text
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        assert db.execute("SELECT account, utc_day, attempts FROM privacy_mass_daily ORDER BY account").fetchall() == [
            (AID, "2026-12-12", 1), (OTHER_PRIVACY_AID, "2026-12-11", 1),
        ]
        assert db.execute("SELECT status, COUNT(*) FROM mass_runs WHERE account_id=? AND body=? GROUP BY status",
                          (AID, _MASS_BODY["text"])).fetchall() == [("ok", 6), ("refused", 2)]


def case_privacy_mass_missing_echo_is_fenced_across_retry_and_restart():
    asyncio.run(_mirror_employee())
    client = _mass_socket_client(AID)
    conn = FakeConnect([HANDSHAKE + [lambda: _mass_echo(conn, message_id="6b0de058ebab000000000001")],
                        HANDSHAKE + [lambda: _mass_echo(conn)]])
    body = {**_MASS_BODY, "text": "sem confirmação"}
    headers = {"X-Op-Id": "privacy-mass-uncertain"}
    with _mass_fixture(conn, "2026-12-13"):
        missing_anchor = _call("POST", _MASS_QUEUE, client, json=body)
        assert missing_anchor.status_code == 409 and missing_anchor.json()["detail"]["error"] == "no_anchor"
        unknown = _call("POST", _MASS_QUEUE, client, headers=headers, json=body)
        assert unknown.status_code == 502 and unknown.json()["detail"]["op_state"] == "uncertain", unknown.text
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        with patch.object(mass_queue_api, "_send_keys", {}):
            retry = _call("POST", _MASS_QUEUE, client, headers=headers, json=body)
            new_anchor = _call("POST", _MASS_QUEUE, client, headers={"X-Op-Id": "different"}, json=body)
        assert retry.status_code == 409 and retry.json()["detail"]["error"] == "op_uncertain", retry.text
        assert new_anchor.status_code == 409 and new_anchor.json()["detail"]["error"] == "fan_held", new_anchor.text
        with patch.object(ax, "_make_client") as build_client:
            blocked = asyncio.run(ax.run_once(AID, "send_mass_message", payload={
                "text": "outra mensagem", "included_users": [9468], "send_anchor": "held-mass-job",
            }))
        assert (blocked["status"], blocked.get("reason")) == ("skipped", "fan_held"), blocked
        build_client.assert_not_called()
    assert len(conn.urls) == len(_mass_frames(conn)) == 1
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        assert db.execute("SELECT s.state, s.attempts, m.status, m.sent_at, m.completed_at IS NOT NULL"
                          " FROM send_ops s JOIN mass_runs m ON m.id=s.mass_run_id WHERE s.op_id=?",
                          (unknown.json()["detail"]["op_id"],)).fetchall() == [("uncertain", 1, "interrupted", None, 1)]
        assert db.execute("SELECT attempts FROM privacy_mass_daily WHERE account=?", (AID,)).fetchone() == (1,)
        assert not db.execute("SELECT 1 FROM messages WHERE account_id=? AND body=?", (AID, body["text"])).fetchall()


def case_privacy_mass_in_cells_sends_once_through_the_ledger_claim():
    asyncio.run(_mirror_employee())
    client = _mass_socket_client(OTHER_PRIVACY_AID)
    conn = FakeConnect([HANDSHAKE + [lambda: _mass_echo(conn)]])
    body = {**_MASS_BODY, "text": "olá da célula"}
    cell = {"OI_CELL_MAP": "/fixture/placement.json", "OI_CELL_ID": "model",
            "OI_ACCOUNTS": f"privacy:{OTHER_PRIVACY_AID}", "OI_EPOCH": "1"}
    headers = {"X-Op-Id": "cell-mass", "X-Account-Id": OTHER_PRIVACY_AID}
    with _mass_fixture(conn, "2026-12-15"), patch.dict(os.environ, cell):
        sent = _call("POST", _MASS_QUEUE, client, headers=headers, json=body)
        assert sent.status_code == 200 and sent.json()["recipients"] == [9464, 9465], sent.text
        replay = _call("POST", _MASS_QUEUE, client, headers=headers, json=body)
        assert replay.status_code == 200 and replay.json() == sent.json(), replay.text
    assert len(_mass_frames(conn)) == 1 and len(conn.urls) == 1
    op = send_ops.op_id("privacy", OTHER_PRIVACY_AID, "manual_mass_send", "mass", "cell-mass")
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        assert db.execute("SELECT state, epoch, attempts FROM send_ops WHERE op_id=?", (op,)).fetchall() == [
            ("sent", 1, 1)]


def case_privacy_mass_quota_holds_in_a_cell_and_a_refused_send_retries_the_next_utc_day():
    asyncio.run(_mirror_employee())
    client = _mass_socket_client(OTHER_PRIVACY_AID)
    conn = FakeConnect([HANDSHAKE + [lambda: _mass_echo(conn)] for _ in range(6)])
    body = {**_MASS_BODY, "text": "cota da célula"}
    cell = {"OI_CELL_MAP": "/fixture/placement.json", "OI_CELL_ID": "model",
            "OI_ACCOUNTS": f"privacy:{OTHER_PRIVACY_AID}", "OI_EPOCH": "1"}

    def send(anchor):
        return _call("POST", _MASS_QUEUE, client, json=body,
                     headers={"X-Op-Id": anchor, "X-Account-Id": OTHER_PRIVACY_AID})

    def quota():
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
            return db.execute("SELECT utc_day, attempts FROM privacy_mass_daily WHERE account=?",
                              (OTHER_PRIVACY_AID,)).fetchone()

    def op_state(anchor):
        op = send_ops.op_id("privacy", OTHER_PRIVACY_AID, "manual_mass_send", "mass", anchor)
        with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
            return db.execute("SELECT state FROM send_ops WHERE op_id=?", (op,)).fetchall()

    with _mass_fixture(conn, "2026-12-16"), patch.dict(os.environ, cell):
        start = quota()
        for anchor, env in (("cell-cap-elsewhere", {"OI_ACCOUNTS": f"fansly:{OTHER_PRIVACY_AID}"}),
                            ("cell-cap-stale", {"OI_EPOCH": "0"})):
            with patch.dict(os.environ, env):
                stranger = send(anchor)
            assert stranger.status_code == 409 and stranger.json()["detail"]["error"] == "not_owner", stranger.text
            assert quota() == start and op_state(anchor) == [] and conn.urls == [], anchor
        for n in range(5):
            sent = send(f"cell-cap-{n}")
            assert sent.status_code == 200 and sent.json()["recipients"] == [9464, 9465], sent.text
        replay = send("cell-cap-4")
        assert replay.status_code == 200 and replay.json() == sent.json(), replay.text
        assert quota() == ("2026-12-16", 5) and len(_mass_frames(conn)) == len(conn.urls) == 5
        blocked = send("cell-cap-5")
        assert blocked.status_code == 429 and blocked.json()["detail"]["error"] == "privacy_mass_daily_limit", blocked.text
        assert quota() == ("2026-12-16", 5) and len(_mass_frames(conn)) == len(conn.urls) == 5
        assert op_state("cell-cap-5") == [("refused",)], op_state("cell-cap-5")
        with patch.object(send_ops, "_PRIVACY_MASS_DAY", "date('2026-12-17')"):
            next_day = send("cell-cap-5")
        assert next_day.status_code == 200 and len(_mass_frames(conn)) == 6, next_day.text
    assert quota() == ("2026-12-17", 1) and op_state("cell-cap-5") == [("sent",)]


async def _pm_run(status: str = pm.RESOLVING, lists: tuple[str, ...] = ("fans",)) -> int:
    async with get_session() as s:
        row = PriorityMassRun(account_id=AID, status=status, text="priority hey", media_json="[]",
                              previews_json="[]", price_cents=0, locked_text=False,
                              audience_json=json.dumps({"user_lists": list(lists), "excluded_user_lists": []}),
                              created_at=datetime.utcnow())
        s.add(row)
        await s.flush()
        return int(row.id)


_PM_AUDIENCES = (("fans",), (LIST,))


async def case_priority_mass_runner_refuses_every_leg_before_client_load_or_claim():
    for lists in _PM_AUDIENCES:
        for status in (pm.RESOLVING, pm.RUNNING):
            rid = await _pm_run(status, lists)
            result, delta, calls = await _run(pm.KIND, {"run_id": rid})
            assert (result["status"], result.get("reason")) == ("skipped", "not_built:priority_mass"), result
            assert (delta, calls) == ({"automation_runs": 1}, []), (lists, status, delta, calls)


def case_priority_mass_create_and_resume_answer_501_before_any_row():
    for lists in _PM_AUDIENCES:
        rid = asyncio.run(_pm_run(pm.RUNNING, lists))
        spy = _Spy()
        with _unset(), patch.object(pm, "ensure_leg", side_effect=AssertionError("ensure_leg before refusal")):
            before = _row_counts()
            created = _call("POST", "/admin/priority-mass/runs", spy,
                            json={"account_id": AID, "text": "hey there", "user_lists": list(lists)})
            resumed = _call("POST", f"/admin/priority-mass/runs/{rid}/resume", spy)
            delta = _delta(before)
        for r in (created, resumed):
            assert (r.status_code, r.json()["detail"]) == (501, "priority mass: not on this platform"), (lists, r.text)
        assert (delta, spy.calls) == ({}, []), (lists, delta, spy.calls)


def case_both_one_to_one_schedule_routes_refuse_price_with_no_job_row():
    for path, body in ((f"/api/of/v2/chats/{FAN}/messages/scheduled",
                        {"text": "later", "scheduled_date": "2026-12-31T10:00:00+00:00"}),
                       ("/api/of/v2/scheduled-sends", {"fan_id": FAN, "run_at": "2026-12-31T10:00:00Z", "text": "soon"})):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", path, spy, json={**body, "price": 5})
            delta = _delta(before)
        assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:price"), (path, r.text)
        assert (delta, spy.calls) == ({}, []), (path, delta, spy.calls)


def case_both_one_to_one_schedule_routes_queue_text_for_the_relay():
    asyncio.run(_mirror_employee())
    run_at = (datetime.utcnow() + timedelta(hours=1)).isoformat() + "Z"
    for path, body in ((f"/api/of/v2/chats/{FAN}/messages/scheduled", {"scheduled_date": run_at}),
                       ("/api/of/v2/scheduled-sends", {"fan_id": FAN, "run_at": run_at})):
        spy = _Spy()
        r = _call("POST", path, spy, json={**body, "text": "olá depois"})
        assert r.status_code == 200 and spy.calls == [], r.text
        with sqlite3.connect(_harness.DB_PATH) as db:
            row = db.execute("SELECT kind, payload_json FROM scheduled_jobs WHERE id=?", (r.json()["job_id"],)).fetchone()
        assert row[0] == "scheduled_send" and json.loads(row[1])["text"] == "olá depois"


async def case_live_full_ai_queues_a_text_turn():
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=FAN, message_id=4401, direction="in", body="hi there",
                      created_at=datetime.utcnow()))
    with _unset():
        before = _row_counts()
        queued = await full_ai_live.enqueue(AID, FAN, 4401, 1)
        delta = _delta(before)
    assert (queued, delta) == (True, {"scheduled_jobs": 1}), (queued, delta)


def case_one_shot_enqueue_and_run_now_answer_501_with_no_job_row():
    async def rule() -> int:
        async with get_session() as s:
            r = AutomationRule(account_id=AID, name="r", kind="auto_posts", trigger_json="{}", steps_json="[]",
                               is_enabled=False)
            s.add(r)
            await s.flush()
            return int(r.id)

    rid = asyncio.run(rule())
    asyncio.run(_mirror_employee())
    with _unset():
        before = _row_counts()
        replies = [(kind, http.post("/admin/automation/enqueue", json={"account_id": AID, "kind": kind}))
                   for kind in ("auto_posts", "s4s_post", "mass_premade", "auto_follow",
                                "auto_stories")]
        replies.append(("run-now", http.post(f"/admin/automation-rules/{rid}/run-now")))
        delta = _delta(before)
    for kind, r in replies:
        assert r.status_code == 501 and r.json()["detail"]["reason"].startswith("platform_lacks:"), (kind, r.text)
    assert delta == {}, delta


async def case_reply_webhook_enqueues_for_privacy_and_onlyfans():
    async def classify(*_a, **_k):
        return "welcome_chatter_for_info", None

    async def cfg(*_a, **_k):
        return {"enabled": True}

    async def no(*_a, **_k):
        return None

    with _unset(), patch.object(webhook_dispatch, "_load_config", cfg), \
            patch.object(webhook_dispatch, "_classify", classify), \
            patch.object(webhook_dispatch, "_fan_paused_until", no), \
            patch.object(webhook_dispatch, "_scrape_after_blast", no), \
            patch.object(webhook_dispatch, "_schedule_wake", lambda _s: None), \
            patch.object(ax, "wake_supervisor", lambda: None):
        for aid in (AID, OF_AID):
            before = _row_counts()
            await webhook_dispatch._dispatch_inbound(aid, FAN, 4501)
            assert _delta(before) == {"scheduled_jobs": 1}, (aid, _delta(before))


async def case_unsend_refuses_explicit_post_deletes_and_the_chat_sweep_with_no_client_call_or_retry_job():
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=FAN, message_id=4601, direction="out", body="old", media_count=0,
                      created_at=datetime.utcnow() - timedelta(hours=2)))
    for payload, reason in (({"targets": [{"post_id": 77, "local_post_id": None}]}, "platform_lacks:delete_post"),
                            ({"policy": {"text_hours": 1}}, "platform_lacks:unsend_message")):
        result, delta, calls = await _run("unsend_messages", payload)
        assert (delta, calls) == ({"automation_runs": 1}, []), (payload, delta, calls)
        assert (result["status"], result["reason"], result.get("post_retry_job_id")) == ("skipped", reason, None), result


async def _mirror_employee() -> None:
    from sqlalchemy import select

    from employees import get_owner_employee_id
    async with get_session() as s:
        boss = (await s.execute(select(User).where(User.username == "boss"))).scalar_one()
    await get_owner_employee_id(boss)


def case_composer_extras_and_block_routes_answer_501_with_no_request_or_row():
    asyncio.run(_mirror_employee())
    for path, body, reason in ((f"/api/of/v2/chats/{FAN}/messages", {"text": "hi", "media_files": [3]},
                                "platform_lacks:media_files"),
                               (f"/api/of/v2/users/{FAN}/block", None, None)):
        spy = _Spy()
        with _unset():
            before = _row_counts()
            r = _call("POST", path, spy, json=body)
            delta = _delta(before)
        assert r.status_code == 501, (path, r.status_code, r.text)
        if reason:
            assert r.json()["detail"] == reason
        assert (delta, spy.calls) == ({}, []), (path, delta, spy.calls)


def case_composer_confirms_echo_and_fences_uncertain_retry():
    asyncio.run(_mirror_employee())
    c = socket_client([rooms(room(str(FAN), 1, sender=str(FAN)))])
    c.session.account_id = AID
    conn = FakeConnect([HANDSHAKE + [lambda: echo_from_wire(conn)], HANDSHAKE])
    route = f"/api/of/v2/chats/{FAN}/messages"
    text = {"text": "olá"}
    with (
        patch.object(send_ops, "_path", None),
        _unset(),
        patch("privacy_ws.PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn)),
        patch("privacy_ws.SEND_ECHO_TIMEOUT_S", .05),
    ):
        send_ops.install(f"sqlite:///{_harness.DB_PATH}")
        no_anchor = _call("POST", route, c, json=text)
        assert no_anchor.json()["detail"]["error"] == "no_anchor"
        headers = {"X-Op-Id": "privacy-composer-confirmed"}
        sent = _call("POST", route, c, headers=headers, json=text)
        replay = _call("POST", route, c, headers=headers, json=text)
        assert sent.status_code == replay.status_code == 200, (sent.text, replay.text)
        assert sent.json()["id"] == replay.json()["id"]
        headers = {"X-Op-Id": "privacy-composer-uncertain"}
        unknown = _call("POST", route, c, headers=headers, json=text)
        retry = _call("POST", route, c, headers=headers, json=text)
        assert unknown.status_code == 502 and unknown.json()["detail"]["op_state"] == "uncertain", unknown.text
        assert retry.status_code == 409 and retry.json()["detail"]["error"] == "op_uncertain", retry.text
        with sqlite3.connect(_harness.DB_PATH) as db:
            assert db.execute("SELECT state, attempts FROM send_ops WHERE kind='composer' AND account=? ORDER BY created_at",
                              (AID,)).fetchall() == [("sent", 1), ("uncertain", 1)]
            assert db.execute("SELECT message_id FROM messages WHERE account_id=? AND fan_id=? "
                              "AND direction='out' AND body=?", (AID, FAN, text["text"])).fetchall() == [
                (int(sent.json()["id"]),),
            ]
    assert sum(direction == "out" and raw.startswith('42["message",') for direction, raw in conn.log) == 2
    assert len(conn.urls) == 2


def case_send_ops_refuses_unsupported_capability_kinds_before_a_claim():
    before = _row_counts()
    with _unset():
        for kind, method in send_ops.CAPABILITY.items():
            if method in {"send_message", "send_mass_message"}:
                continue
            try:
                send_ops.begin("privacy", AID, f"op-{kind}", kind, str(FAN), "dig", ledger=True)
            except send_ops.SendRefused as e:
                assert (e.status_code, e.detail["error"]) == (501, "capability"), (kind, e.detail)
            else:
                raise AssertionError(f"{kind}: begin claimed")
    assert _delta(before) == {}


def case_burst_accepts_text_and_refuses_unproven_extras():
    with _unset():
        assert gate.burst_refusal(AID, FAN, [{"text": "hi"}]) is None
        assert gate.burst_refusal(AID, FAN, [{"price": 5}]) == "platform_lacks:price"


async def case_kind_write_method_kinds_skip_before_client_load_or_write():
    for kind, method in run_decide.KIND_WRITE_METHOD.items():
        method = platforms.KIND_NEEDS.get(kind, method)
        if method == "send_message" or kind == "send_mass_message":
            continue
        result, delta, calls = await _run(kind, {})
        assert (result["status"], result.get("reason")) == ("skipped", f"platform_lacks:{method}"), (kind, result)
        assert (delta, calls) == ({"automation_runs": 1}, []), (kind, delta, calls)


async def case_cadence_materializes_no_job_for_a_due_blocked_rule():
    async with get_session() as s:
        for kind, method in run_decide.KIND_WRITE_METHOD.items():
            if method != "send_message" and kind != "send_mass_message":
                s.add(AutomationRule(account_id=AID, name=f"cad-{kind}", kind=kind, steps_json="{}",
                                     trigger_json=json.dumps({"every_seconds": 60}), is_enabled=True))
    with _unset():
        before = _row_counts()
        await ax._materialize_due_rules()
        delta = _delta(before)
    assert "scheduled_jobs" not in delta, delta


async def case_an_on_rule_the_platform_refuses_is_logged_once_not_every_tick():
    import logging

    async with get_session() as s:
        rule = AutomationRule(account_id=AID, name="refused-customs", kind="customs_watch", steps_json="{}",
                              trigger_json=json.dumps({"every_seconds": 60}), is_enabled=True)
        s.add(rule)
        await s.flush()
        rid = rule.id
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: lines.append(r.getMessage())
    ax.log.addHandler(handler)
    try:
        with _unset():
            for _ in range(3):
                await ax._materialize_due_rules()
    finally:
        ax.log.removeHandler(handler)
    mine = [ln for ln in lines if ln.startswith(f"automation_rule_refused rule_id={rid} ")]
    assert len(mine) == 1 and "kind=customs_watch" in mine[0], lines


def case_write_refusal_leaves_onlyfans_and_fansly_alone():
    for method in {*run_decide.KIND_WRITE_METHOD.values(), "unsend_message"} - {"post_story_from_url"}:
        assert gate.write_refusal(OF_AID, method) is None, method
        assert gate.write_refusal(FANSLY_AID, method) is None, method
    assert gate.write_refusal(OF_AID, "post_story_from_url") is None
    assert gate.write_refusal(FANSLY_AID, "post_story_from_url"), gate.write_refusal(FANSLY_AID, "post_story_from_url")
    assert run_decide.write_method("scrape_chats") is None


def case_the_only_live_check_name_privacy_reaches_is_the_priority_mass_lane():
    shim = platforms.PRIVACY.backend.Shim
    names = {n for n in (*dir(shim), *gate.LIVE_CHECK_LANES) if gate.is_live_check_name(platforms.PRIVACY, n)}
    assert names == gate.LIVE_CHECK_LANES, names
    with _unset():
        assert gate.live_check_methods(AID) == frozenset()

SPENDERS = (9701, 9702)


async def _spenders() -> None:
    async with get_session() as s:
        for aid, currencies in ((AID, ("BRL", "EUR")), (OF_AID, ("USD", "USD"))):
            for fid, currency in zip(SPENDERS, currencies):
                s.add(Fan(account_id=aid, fan_id=fid, lifetime_spend_cents=5000))
                s.add(Transaction(account_id=aid, fan_id=fid, kind="tip", amount_cents=5000, currency=currency,
                                  status="cleared", occurred_at=datetime.utcnow() - timedelta(days=1)))

asyncio.run(_spenders())


async def case_audience_spend_thresholds_admit_no_fan_of_a_non_usd_creator():
    for kw in ({"min_spent_cents": 100}, {"min_tips_cents": 100}):
        assert await audiences.threshold_fan_ids(AID, set(SPENDERS), **kw) == set(), kw
        assert await audiences.threshold_fan_ids(OF_AID, set(SPENDERS), **kw) == set(SPENDERS), kw


async def case_mass_queue_dollar_filters_admit_no_fan_of_a_non_usd_creator():
    for kw in ({"min_total_spent": 1}, {"min_tipped": 1}):
        body = mass_queue_api._MassScheduleBody(text="hey", user_ids=list(SPENDERS), **kw)
        with patch.object(mass_queue_api, "_get_client", lambda: None):
            privacy = await mass_queue_api._resolve_audience(AID, body)
            onlyfans = await mass_queue_api._resolve_audience(OF_AID, body)
        assert privacy["included_users"] == [], (kw, privacy)
        assert sorted(onlyfans["included_users"]) == list(SPENDERS), (kw, onlyfans)


async def case_a_sub_cent_dollar_filter_still_admits_no_fan_of_a_non_usd_creator():
    body = mass_queue_api._MassScheduleBody(text="hey", user_ids=list(SPENDERS), min_tipped=0.001)
    with patch.object(mass_queue_api, "_get_client", lambda: None):
        privacy = await mass_queue_api._resolve_audience(AID, body)
        onlyfans = await mass_queue_api._resolve_audience(OF_AID, body)
    assert privacy["included_users"] == [], privacy
    assert sorted(onlyfans["included_users"]) == list(SPENDERS), onlyfans


async def case_nudge_spend_gates_refuse_every_fan_of_a_non_usd_creator():
    now = datetime.utcnow()
    for cfg in ({"min_recent_spend_cents": 100}, {"max_recent_spend_cents": 10**9},
                {"max_lifetime_spend_cents": 10**9}, {"min_lifetime_spend_cents": 1}):
        async with get_session() as s:
            for aid, want in ((AID, "platform_lacks:tip_ledger"), (OF_AID, None)):
                fan = await s.get(Fan, (aid, SPENDERS[0]))
                got = await nudge_online._spend_gate_reason(s, aid, SPENDERS[0], fan, cfg, now)
                assert got == want, (cfg, aid, got)


def case_spending_power_never_ranks_a_non_usd_creators_fan_and_ranks_usd_spend_only():
    privacy = http.get(f"/admin/fans/{AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert privacy == {"label": "Insufficient Data", "spend_30d_cents": 0, "population": 0}, privacy
    onlyfans = http.get(f"/admin/fans/{OF_AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert (onlyfans["spend_30d_cents"], onlyfans["population"]) == (5000, 2), onlyfans


def case_spending_power_ranks_a_privacy_creator_that_banks_only_usd():
    with patch.object(platforms, "usd_ledger", lambda aid: aid not in (AID, OF_AID)):
        usd_privacy = http.get(f"/admin/fans/{OF_AID}/{SPENDERS[0]}/insights").json()["spending_power"]
    assert (usd_privacy["spend_30d_cents"], usd_privacy["population"]) == (5000, 2), usd_privacy


def case_smart_list_spend_rules_refuse_a_non_usd_creator_even_with_a_tip_ledger():
    from dataclasses import replace
    ledger = replace(platforms.PRIVACY, lacks=frozenset())
    for field in ("lifetime_spend", "recent_spend", "total_spend", "ppv_spend", "tips_spend", "subscription_spend",
                  "highest_spend", "last_spend_amount"):
        rules = {"match": "all", "rules": [{"field": field, "op": ">=", "value": 1}]}
        assert smart_list_rules.rules_refusal(platforms.for_account(AID), rules) == "platform_lacks:tip_ledger", field
        assert smart_list_rules.rules_refusal(ledger, rules) == "platform_lacks:tip_ledger", field
        assert smart_list_rules.rules_refusal(platforms.for_account(OF_AID), rules) is None, field
    tag = {"match": "all", "rules": [{"field": "tag", "op": "has", "value": "vip"}]}
    assert smart_list_rules.rules_refusal(ledger, tag) is None


async def case_followup_eligibility_admits_no_fan_of_a_non_usd_creator():
    assert await send_followup._load_eligible_fans(AID, 50) == []
    assert sorted(f["fan_id"] for f in await send_followup._load_eligible_fans(OF_AID, 50)) == list(SPENDERS)



async def case_autoreply_new_fan_cap_names_the_missing_ledger_instead_of_a_silent_zero():
    now = datetime.utcnow()
    cfg = {"new_fans_enabled": True, "new_fan_hours": 24, "new_fan_max_spend_cents": 10000}

    async def first_seen(_aid, fans):
        return {int(f.fan_id): now for f in fans}

    with patch.object(autoreply, "_first_seen", first_seen):
        for aid, want_kept, want_reason in ((AID, 0, "platform_lacks:tip_ledger"), (OF_AID, len(SPENDERS), None)):
            cands = [(Fan(account_id=aid, fan_id=fid, lifetime_spend_cents=500), now) for fid in SPENDERS]
            kept, _, _, refused = await autoreply._audience(aid, cfg, cands, now)
            assert (len(kept), refused) == (want_kept, want_reason), (aid, kept, refused)
        cands = [(Fan(account_id=AID, fan_id=fid), now) for fid in SPENDERS]
        assert (await autoreply._audience(AID, {"folders_enabled": True}, cands, now))[3] is None


def case_legacy_front_refuses_privacy_mass_and_dm_enforces_outbound_word_guard():
    import cell_mode
    import send_ops
    import send_tripwire
    from automations._wordfilter import OutboundGuard, OutboundWordsBlocked
    from of_client import OUTBOUND_TEXT_GUARD
    from privacy_client import PrivacySession
    from privacy_shim import PrivacyShimClient

    assert send_ops.pre_wire(OutboundWordsBlocked(["forbidden"]))

    with patch.dict(os.environ, {"OI_LEGACY_CELL": "acme"}):
        os.environ.pop("OI_CELL_MAP", None)
        ftok = cell_mode._front.set(True)
        try:
            assert gate.broadcast_cell_refusal("send_mass_message") == "platform_lacks:send_mass_message:cell_mode"
            spy, before = _Spy(), _row_counts()
            with _unset(), patch.object(mass_queue_api, "_resolve_account_id", lambda _r: AID), \
                    patch.object(mass_queue_api, "_get_client", lambda: spy):
                try:
                    asyncio.run(mass_queue_api.of_send_or_schedule_mass(
                        SimpleNamespace(headers={"x-op-id": "front"}), mass_queue_api._MassScheduleBody(**_MASS_BODY)))
                    raise AssertionError("legacy front sent a Privacy mass")
                except HTTPException as e:
                    assert (e.status_code, e.detail) == (503, f"{_LACKS_MASS}:cell_mode"), (e.status_code, e.detail)
            assert _delta(before) == {} and spy.calls == [], spy.calls
        finally:
            cell_mode._front.reset(ftok)

    import base64
    payload = base64.urlsafe_b64encode(json.dumps({"uid": int(AID), "exp": 4_102_444_800}).encode()).rstrip(b"=").decode()
    shim = PrivacyShimClient(PrivacySession({"token": f"h.{payload}.s"}), http=None, check_send_route=lambda: None)
    guard = OutboundGuard(words=["forbidden"], mode="block")
    gtok = OUTBOUND_TEXT_GUARD.set(guard)
    btok = send_tripwire.claim.set(send_tripwire.Budget("op-word", lambda: None))
    try:
        try:
            shim.send_message(12345, "contains forbidden word")
            raise AssertionError("blocked word was not refused")
        except OutboundWordsBlocked:
            pass
    finally:
        send_tripwire.claim.reset(btok)
        OUTBOUND_TEXT_GUARD.reset(gtok)


if __name__ == "__main__":
    _harness.run()
