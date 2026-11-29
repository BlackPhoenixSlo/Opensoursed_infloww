#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import inspect  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from itertools import count  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import requests  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import accounts  # noqa: E402
import audience_include  # noqa: E402
import automation_executor as ax  # noqa: E402
import automations.mass_premade  # noqa: E402,F401
import automations.send_mass_message  # noqa: E402,F401
import fansly_backend  # noqa: E402
import mass_queue_api  # noqa: E402
import of_write  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
import stateful_fake  # noqa: E402
from audience_include import AudiencePolicy  # noqa: E402
from audiences import AudienceRefusal  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    MASS_RUN_FAILED, MASS_RUN_OK, MASS_RUN_RUNNING, Account, AutomationRun, List as ListModel, MassRun, Message, ScheduledJob,
)
from fansly_shim import FanslyBlocked, FanslyUnsupported, platform_live_check  # noqa: E402
from side_effect_gate import classify  # noqa: E402
from stateful_fake import StatefulFansly  # noqa: E402

SYNC_URL = f"sqlite:///{_harness.DB_PATH}"
FANSLY, FANSLY_OTHER, OF = "fmw_fansly", "fmw_fansly_other", "fmw_of"
_PLATFORM = {FANSLY: "fansly", FANSLY_OTHER: "fansly", OF: "onlyfans"}
accounts.get_platform = lambda aid: _PLATFORM.get(str(aid), "onlyfans")
os.environ.pop("OI_CELL_MAP", None)
send_ops.install(SYNC_URL)


def _row(aid: str, op: str):
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return c.execute("SELECT state, epoch FROM send_ops WHERE account=? AND op_id=?", (aid, op)).fetchone()


def _op(aid: str, kind: str, anchor: str) -> str:
    return send_ops.op_id(_PLATFORM[aid], aid, kind, "mass", anchor)


async def _boot() -> None:
    before = set(server._bg_tasks)
    startup = next(h for h in server.app.router.on_startup if h.__name__ == "_start_event_pumps")
    try:
        await startup()
    finally:
        tasks = server._bg_tasks - before
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


LIST, FAN, OTHER_FAN = "900000000000000777", "900000000000000002", "900000000000000003"
_LISTED = {"text": "hey all", "user_lists": [LIST], "exclude_replied_hours": 0, "exclude_inbound_hours": 0}
_ROUTE = {"text": "hey all", "user_lists": [LIST]}
_SEND = "platform_lacks:send_mass_message"
_MEMBERSHIP = [("GET", "/lists/account"), ("GET", "/lists/itemsnew")]
_CALLERS = count(8_806_001)
_REAL_PACED = ax.of_write_paced


async def _creator(platform: str = "fansly") -> str:
    aid = str(next(_CALLERS))
    _PLATFORM[aid] = platform
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
    return aid


def _fake(*members: str) -> StatefulFansly:
    fake = StatefulFansly()
    fake.lists[LIST] = {"accountId": fake.account_id, "type": 1, "label": "proof", "id": LIST}
    fake.members[LIST] = list(members)
    return fake


def _wire(fake) -> list[tuple[str, str]]:
    return [(m, p) for m, p, _b, _q in fake.calls]


def _grant(aid: str, fan: str = FAN) -> dict:
    return {"PLATFORM_LIVE_CHECK": f"{aid}:send_mass_message:fan={fan}"}


async def _rows(aid: str) -> tuple:
    async with get_session() as s:
        runs = (await s.execute(select(func.count()).select_from(MassRun).where(MassRun.account_id == aid))).scalar_one()
        lists = (await s.execute(select(func.count()).select_from(ListModel)
                                 .where(ListModel.account_id == aid))).scalar_one()
        jobs = [tuple(j) for j in (await s.execute(select(ScheduledJob.kind, ScheduledJob.status)
                                                   .where(ScheduledJob.account_id == aid))).all()]
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        ops = c.execute("SELECT count(*) FROM send_ops WHERE account=?", (aid,)).fetchone()[0]
    return runs, ops, lists, jobs


_UNTOUCHED = (0, 0, 0, [("send_mass_message", "done")])


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


async def _run(aid: str, payload: dict, client_of, env: dict | None = None,
               kind: str = "send_mass_message") -> tuple[str, str | None, list]:
    builds: list[str] = []

    def make(_aid):
        builds.append(_aid)
        return client_of()
    await ax.enqueue_job(aid, kind, payload=payload)
    with patch.object(ax, "_make_client", make), patch.object(ax, "of_write_paced", _unpaced), \
            patch.dict(os.environ, env or {"PLATFORM_LIVE_CHECK": ""}):
        result = await ax.run_once(aid, kind)
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
    return run.status, json.loads(run.stats_json or "{}").get("reason"), builds


async def _post(aid: str, body: dict, client_of, env: dict | None = None, headers: dict | None = None):
    builds: list[str] = []

    def load():
        builds.append(aid)
        return client_of()
    with patch.object(server, "_resolve_account_id", lambda _r: aid), patch.object(server, "_get_client", load), \
            patch.dict(os.environ, env or {"PLATFORM_LIVE_CHECK": ""}):
        try:
            out = await mass_queue_api.of_send_or_schedule_mass(
                SimpleNamespace(headers=headers or {}), mass_queue_api._MassScheduleBody(**body))
        except HTTPException as e:
            return e.status_code, e.detail, builds
    return 200, out, builds


async def _messaged(aid: str, fan: str) -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=int(fan), message_id=next(_CALLERS), direction="out", body="hi",
                      created_at=datetime.utcnow() - timedelta(hours=1)))


REQUESTS: list[str] = []
MASS = ("send_mass_message", "schedule_mass_message")


class _LiveShim(fansly_backend.Shim):
    @platform_live_check("send_mass_message: test-only live check")
    def send_mass_message(self, **kw):
        REQUESTS.append("send_mass_message")

    @platform_live_check("schedule_mass_message: test-only live check")
    def schedule_mass_message(self, **kw):
        REQUESTS.append("schedule_mass_message")

    @platform_live_check("poke_mass: test-only live check")
    def poke_mass(self):
        REQUESTS.append("poke_mass")


@contextlib.contextmanager
def _live(grants: tuple[str, ...] = tuple(f"{a}:{m}:fan=1" for a in (FANSLY, FANSLY_OTHER) for m in MASS)):
    with patch.object(fansly_backend, "Shim", _LiveShim), \
            patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ",".join(grants)}):
        yield



def _begin(aid: str, kind: str, anchor: str, body: dict | None = None):
    return send_ops.begin(_PLATFORM[aid], aid, _op(aid, kind, anchor), kind, "mass",
                          send_ops.digest(body or {"anchor": anchor}), ledger=True)


def _lose(aid: str, kind: str, anchor: str) -> None:
    claim = _begin(aid, kind, anchor)
    assert isinstance(claim, send_ops.Claim), claim
    try:
        claim.wire(lambda: (_ for _ in ()).throw(RuntimeError("response lost")))
    except HTTPException as e:
        assert send_ops.is_uncertain(e), e.detail
    assert _row(aid, _op(aid, kind, anchor))[0] == "uncertain"


def _refused(fn, status: int, error: str) -> dict:
    try:
        fn()
    except send_ops.SendRefused as e:
        assert (e.status_code, e.detail["error"]) == (status, error), (e.status_code, e.detail)
        return e.detail
    raise AssertionError(f"expected {status} {error}")


def case_forced_claim_outside_cells_stores_null_epoch_and_replays_sent():
    assert "OI_EPOCH" not in os.environ
    with _live():
        _refused(lambda: send_ops.begin("fansly", FANSLY, _op(FANSLY, "manual_mass_send", "plain"),
                                        "manual_mass_send", "mass", send_ops.digest({})), 409, "not_owner")
        claim = _begin(FANSLY, "manual_mass_send", "a1")
        assert isinstance(claim, send_ops.Claim), claim
        assert _row(FANSLY, _op(FANSLY, "manual_mass_send", "a1")) == ("claimed", None)
        claim.done({"success": True, "groupId": "g1", "id": None})
        again = _begin(FANSLY, "manual_mass_send", "a1")
    assert again == send_ops.Sent({"success": True, "groupId": "g1", "id": None}, True), again
    assert _row(FANSLY, _op(FANSLY, "manual_mass_send", "a1")) == ("sent", None)
    assert REQUESTS == []


def _claimed_at_boot(aid: str, anchor: str) -> str:
    op = _op(aid, "mass_job", anchor)
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        c.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, attempts, created_at,"
                  " updated_at) VALUES (?,?,'mass_job','mass',?,'claimed',0,'2026-11-28 10:00:00.000',"
                  "'2026-11-28 10:00:00.000')",
                  (aid, op, send_ops.digest({"kind": "mass_job", "anchor": anchor, "part": 0})))
        c.commit()
    return op



async def case_boot_turns_a_claimed_row_uncertain_with_cells_off_and_never_retries_it():
    op = _claimed_at_boot(FANSLY_OTHER, "boot")
    await _boot()
    assert _row(FANSLY_OTHER, op)[0] == "uncertain", _row(FANSLY_OTHER, op)
    sends: list[int] = []
    with _live():
        detail = _refused(lambda: send_ops.automated_sync(FANSLY_OTHER, "mass_job", "mass", "boot",
                                                          lambda: sends.append(1), ledger=True),
                          409, "op_uncertain")
    assert detail["op_id"] == op and sends == [], (detail, sends)
    send_ops.resolve(FANSLY_OTHER, op, False, "test")


def case_automated_sync_without_ledger_outside_cells_sends_without_a_row():
    op = _op(FANSLY_OTHER, "mass_job", "unforced")
    assert send_ops.automated_sync(FANSLY_OTHER, "mass_job", "mass", "unforced", lambda: {"id": 7}) == {"id": 7}
    assert _row(FANSLY_OTHER, op) is None
    with _live():
        assert send_ops.automated_sync(FANSLY_OTHER, "mass_job", "mass", "forced", lambda: {"id": 8},
                                       ledger=True) == {"id": 8}
        assert send_ops.automated_sync(FANSLY_OTHER, "mass_job", "mass", "forced", lambda: {"id": 9},
                                       ledger=True) == {"id": 8}
    assert _row(FANSLY_OTHER, _op(FANSLY_OTHER, "mass_job", "forced")) == ("sent", None)


def case_uncertain_fansly_mass_row_holds_the_creators_next_manual_mass_send():
    with _live():
        _lose(FANSLY, "manual_mass_send", "lost")
        for kind in ("manual_mass_send", "manual_mass_schedule"):
            detail = _refused(lambda: _begin(FANSLY, kind, "fresh-composer-key"), 409, "fan_held")
            assert detail["target"] == "mass", detail
            assert _row(FANSLY, _op(FANSLY, kind, "fresh-composer-key")) is None
        other = _begin(FANSLY_OTHER, "manual_mass_send", "fresh-composer-key")
        assert isinstance(other, send_ops.Claim), other
        other.abort()
        _lose(OF, "manual_mass_send", "lost")
        of_claim = _begin(OF, "manual_mass_send", "fresh-composer-key")
        assert isinstance(of_claim, send_ops.Claim), of_claim
        of_claim.abort()
    send_ops.resolve(FANSLY, _op(FANSLY, "manual_mass_send", "lost"), False, "test")
    send_ops.resolve(OF, _op(OF, "manual_mass_send", "lost"), False, "test")


def case_anchor_reads_x_op_id_when_forced_with_cells_off():
    with_header = SimpleNamespace(headers={"x-op-id": "op-123"})
    without = SimpleNamespace(headers={})
    assert send_ops.anchor(with_header, ledger=True) == "op-123"
    assert send_ops.anchor(with_header) is None
    assert send_ops.anchor(without, ledger=True) is None


class _RateLimited(Exception):
    response = SimpleNamespace(status_code=429)

    def __init__(self):
        super().__init__("Please allow 10 seconds before sending again")


async def case_boot_survives_a_failed_ledger_install_and_claims_fail_closed():
    try:
        with patch.object(send_ops, "DDL", "CREATE TABLE broken ("):
            await _boot()
        with _live():
            _refused(lambda: _begin(FANSLY_OTHER, "manual_mass_send", "install-failed"), 503, "claim_failed")
    finally:
        send_ops.install(SYNC_URL)
    assert _row(FANSLY_OTHER, _op(FANSLY_OTHER, "manual_mass_send", "install-failed")) is None


async def case_boot_skips_the_ledger_install_on_a_non_sqlite_database():
    import server
    op = _claimed_at_boot(FANSLY_OTHER, "postgres-boot")
    seen: list[tuple[int, str]] = []

    class _Catch(logging.Handler):
        def emit(self, record):
            seen.append((record.levelno, record.getMessage()))

    handler = _Catch(level=logging.WARNING)
    logging.getLogger("of-relay").addHandler(handler)
    try:
        with patch.object(server, "sync_database_url", lambda: "postgresql://relay/db"):
            await _boot()
    finally:
        logging.getLogger("of-relay").removeHandler(handler)
    ledger = [(level, m) for level, m in seen if "ledger" in m.lower()]
    assert ledger == [(logging.WARNING, "Send ledger not installed: the database is not SQLite, so every ledger"
                                        " claim refuses")], ledger
    assert _row(FANSLY_OTHER, op)[0] == "claimed", _row(FANSLY_OTHER, op)
    send_ops.install(SYNC_URL)
    send_ops.resolve(FANSLY_OTHER, op, False, "test")


async def _paced(aid: str, exc: Exception, **kw) -> int:
    calls: list[int] = []

    def write():
        calls.append(1)
        raise exc

    try:
        await of_write.of_write_paced(aid, write, min_gap_s=0, pause_s=0, send_purpose="fenced", **kw)
    except type(exc):
        pass
    else:
        raise AssertionError("the write's failure was swallowed")
    return len(calls)


async def case_paced_write_with_one_try_runs_the_write_exactly_once():
    assert await _paced("fmw_pace_1", _RateLimited(), tries=1) == 1
    assert await _paced("fmw_pace_2", TimeoutError("read timed out"), tries=1) == 1
    assert await _paced("fmw_pace_3", _RateLimited()) == 2


def case_typed_platform_refusal_before_the_wire_records_refused():
    refusals = (AudienceRefusal("platform_lacks:send_mass_message:recipients"),
                FanslyUnsupported("broadcast", reason="platform_lacks:send_mass_message:contact_guard:1"))
    with _live():
        for n, refusal in enumerate(refusals):
            claim = _begin(FANSLY_OTHER, "manual_mass_send", f"typed-{n}")
            try:
                claim.wire(lambda: (_ for _ in ()).throw(refusal))
            except type(refusal) as e:
                assert e is refusal
            else:
                raise AssertionError("refusal swallowed")
            assert _row(FANSLY_OTHER, _op(FANSLY_OTHER, "manual_mass_send", f"typed-{n}"))[0] == "refused"


def case_capable_admits_a_live_check_method_only_with_a_grant():
    with patch.dict(send_ops.CAPABILITY, {"poke_kind": "poke_mass"}):
        for grants in ((), (f"{FANSLY_OTHER}:poke_mass:fan=1",), (f"{FANSLY}:send_mass_message:fan=1",)):
            with _live(grants):
                detail = _refused(lambda: _begin(FANSLY, "poke_kind", "poke"), 501, "capability")
                assert detail["reason"] == "poke_mass: test-only live check", detail
        with _live((f"{FANSLY}:poke_mass:fan=1",)):
            claim = _begin(FANSLY, "poke_kind", "poke")
            assert isinstance(claim, send_ops.Claim), claim
            claim.abort()
    assert _row(FANSLY, _op(FANSLY, "poke_kind", "poke")) == ("refused", None)
    assert REQUESTS == []


def case_onlyfans_capability_is_unchanged_by_a_grant():
    with _live((f"{OF}:send_mass_message:fan=1",)):
        claim = _begin(OF, "manual_mass_send", "of-cap")
        assert isinstance(claim, send_ops.Claim), claim
        claim.abort()
    with patch.object(fansly_backend, "Shim", _LiveShim), patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ""}):
        _refused(lambda: _begin(FANSLY, "manual_mass_send", "no-grant"), 501, "capability")






def _cold(fake: StatefulFansly):
    client = fake.client()
    client.session.device_id_ts = 0
    return client


def _from_disk(fake: StatefulFansly, home: Path):
    headers = json.loads(stateful_fake.WRITES.read_text())["headers"]
    path = home / fansly_backend.SESSION_FILENAME
    path.write_text(json.dumps({"token": "stateful-fake", "accountId": fake.account_id,
                                "id": headers["fansly-session-id"], "user_agent": headers["user-agent"]}))

    class OnFake(fansly_backend.FanslyShimClient):
        def __init__(self, session):
            super().__init__(session)
            self.http = fake

    def load():
        with patch.object(fansly_backend, "session_path", lambda _aid: path), \
                patch.object(fansly_backend, "FanslyShimClient", OnFake), patch.dict(fansly_backend._pool, clear=True):
            return fansly_backend.get_client(fake.account_id)
    return load


def _rewrote_only_the_session(home: Path) -> bool:
    files = [p.name for p in home.iterdir()]
    stored = json.loads((home / fansly_backend.SESSION_FILENAME).read_text())
    return files == [fansly_backend.SESSION_FILENAME] and stored["device_id"] == stateful_fake.FRESH_DEVICE_ID



_RUNNER_BRANCHES = (
    ({"user_lists": ["fans"]}, f"{_SEND}:audience_lists"),
    ({"user_lists": [LIST, "900000000000000778"]}, f"{_SEND}:audience_lists"),
    ({"included_users": [int(FAN)], "excluded_users": [int(FAN)]}, f"{_SEND}:recipients"),
    ({"recent_chat_hours": 24}, f"{_SEND}:recipients"),
    ({"unread_limit": 5}, f"{_SEND}:recipients"),
    ({"list_ids": [4]}, f"{_SEND}:recipients"),
    ({"excluded_user_lists": ["9"]}, f"{_SEND}:exclude_lists"),
    ({"online_only": True}, f"{_SEND}:filters"),
    ({"min_total_spent": 5}, f"{_SEND}:filters"),
    ({"price": 5}, f"{_SEND}:media"),
    ({"media_files": [1]}, f"{_SEND}:media"),
    ({"funnel_id": 3}, f"{_SEND}:funnel"),
    ({"locked_text": True}, f"{_SEND}:extras"),
    ({"unsend_after_hours": 4}, "platform_lacks:unsend_mass_message"),
)


async def case_runner_refuses_each_branch_and_its_dry_run_with_a_grant_before_any_request_or_row():
    for extra, reason in _RUNNER_BRANCHES:
        for dry in (False, True):
            aid, fake = await _creator(), _fake(FAN)
            got = await _run(aid, {**_LISTED, **extra, **({"dry_run": True} if dry else {})}, fake.client,
                             _grant(aid))
            assert got == ("skipped", reason, []), (extra, dry, got)
            assert fake.calls == [] and await _rows(aid) == _UNTOUCHED, (extra, dry, fake.calls)


_ROUTE_BRANCHES = (
    ({"user_lists": ["fans"]}, f"{_SEND}:audience_lists"),
    ({"user_ids": [int(FAN)]}, f"{_SEND}:recipients"),
    ({"recent_chat_hours": 24}, f"{_SEND}:recipients"),
    ({"unread_limit": 5}, f"{_SEND}:recipients"),
    ({"excluded_users": [5]}, f"{_SEND}:exclude_lists"),
    ({"online_only": True}, f"{_SEND}:filters"),
    ({"min_tipped": 5}, f"{_SEND}:filters"),
    ({"price": 5}, f"{_SEND}:media"),
    ({"funnel_id": 3}, f"{_SEND}:funnel"),
    ({"giphy_id": "g1"}, f"{_SEND}:extras"),
    ({"unsend_after_hours": 4}, "platform_lacks:unsend_mass_message"),
)


async def case_route_answers_each_branch_501_with_a_grant_before_any_request_key_or_row():
    for extra, reason in _ROUTE_BRANCHES:
        aid, fake = await _creator(), _fake(FAN)
        got = await _post(aid, {**_ROUTE, **extra}, fake.client, _grant(aid))
        assert got == (501, reason, []), (extra, got)
        assert fake.calls == [] and mass_queue_api._send_keys == {}, (extra, fake.calls)
        assert await _rows(aid) == (0, 0, 0, []), extra


async def case_no_grant_refuses_on_a_cold_client_before_it_is_built_or_any_request():
    aid, fake = await _creator(), _fake(FAN)
    assert await _run(aid, _LISTED, lambda: _cold(fake)) == ("skipped", _SEND, [])
    assert await _post(aid, _ROUTE, lambda: _cold(fake)) == (501, _SEND, [])
    assert fake.calls == [] and await _rows(aid) == _UNTOUCHED, fake.calls
    assert mass_queue_api._send_keys == {}


async def case_granted_two_member_list_on_a_cold_client_reads_device_id_and_membership_only_and_refuses():
    aid = await _creator()
    ran, posted = _fake(FAN, OTHER_FAN), _fake(FAN, OTHER_FAN)
    with tempfile.TemporaryDirectory() as run_home, tempfile.TemporaryDirectory() as post_home:
        assert await _run(aid, _LISTED, _from_disk(ran, Path(run_home)), _grant(aid)) == ("skipped", _SEND, [aid])
        assert await _post(aid, _ROUTE, _from_disk(posted, Path(post_home)), _grant(aid)) == (501, _SEND, [aid])
        assert _rewrote_only_the_session(Path(run_home)) and _rewrote_only_the_session(Path(post_home))
    for fake in (ran, posted):
        assert _wire(fake) == [("GET", "/device/id"), *_MEMBERSHIP], fake.calls
    assert await _rows(aid) == _UNTOUCHED and mass_queue_api._send_keys == {}



async def case_contact_guard_overlap_refuses_with_its_count_after_the_membership_read():
    aid, fake = await _creator(), _fake(FAN)
    await _messaged(aid, FAN)
    guarded = {k: v for k, v in _LISTED.items() if not k.startswith("exclude_")}
    assert await _run(aid, guarded, fake.client, _grant(aid)) == ("skipped", f"{_SEND}:contact_guard:1", [aid])
    assert await _post(aid, {**_ROUTE, "exclude_replied_hours": 6}, fake.client, _grant(aid)) == (
        501, f"{_SEND}:contact_guard:1", [aid])
    assert _wire(fake) == _MEMBERSHIP * 2 and await _rows(aid) == _UNTOUCHED, fake.calls


async def case_incomplete_list_read_refuses_list_incomplete():
    aid = await _creator()
    fake = _fake(FAN, *(str(900_000_000_000_001_000 + i) for i in range(49)))
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("skipped", f"{_SEND}:list_incomplete", [aid])
    assert await _post(aid, _ROUTE, fake.client, _grant(aid)) == (501, f"{_SEND}:list_incomplete", [aid])
    assert _wire(fake) == _MEMBERSHIP * 2 and await _rows(aid) == _UNTOUCHED, fake.calls


def _policy(**kw) -> AudiencePolicy:
    return AudiencePolicy(**{"mode": "enforce", "configured_mode": "enforce", "list_id": 1, "of_list_id": 2,
                             "member_ids": frozenset(), "synced_at": None, "healthy": True, "paused": False,
                             "reason": None, **kw})


async def case_autofence_enforce_refuses_and_a_paused_fence_halts_before_any_list_sync():
    for pol, want in ((_policy(), ("skipped", f"{_SEND}:autofence", [])),
                      (_policy(paused=True), ("ok", "audience_halt:kill_switch", [])),
                      (_policy(healthy=False, reason="mirror_stale"), ("ok", "audience_halt:mirror_stale", []))):
        aid, fake = await _creator(), _fake(FAN)

        async def policy(_aid, pol=pol):
            return pol
        with patch.object(audience_include, "automation_audience", policy), \
                patch.object(audience_include, "ensure_autofence", side_effect=AssertionError("fence synced")):
            got = await _run(aid, _LISTED, fake.client, _grant(aid))
            assert got == want, (pol, got)
        assert fake.calls == [] and await _rows(aid) == _UNTOUCHED, fake.calls


async def case_a_paused_fence_answers_after_the_branch_and_cell_refusals():
    async def paused(_aid):
        return _policy(paused=True)
    for extra, env, want in (({"user_lists": ["fans"]}, {}, f"{_SEND}:audience_lists"),
                             ({}, {"OI_CELL_MAP": "/nonexistent/placement.json"}, f"{_SEND}:cell_mode")):
        aid, fake = await _creator(), _fake(FAN)
        with patch.object(audience_include, "automation_audience", paused):
            got = await _run(aid, {**_LISTED, **extra}, fake.client, {**_grant(aid), **env})
        assert got == ("skipped", want, []), (extra, got)
        assert fake.calls == [] and await _rows(aid) == _UNTOUCHED, fake.calls


async def case_cell_mode_refuses_before_any_request():
    aid, fake = await _creator(), _fake(FAN)
    cells = {**_grant(aid), "OI_CELL_MAP": "/nonexistent/placement.json"}
    assert await _post(aid, _ROUTE, fake.client, cells) == (501, f"{_SEND}:cell_mode", [])
    assert await _run(aid, _LISTED, fake.client, cells) == ("skipped", f"{_SEND}:cell_mode", [])
    assert fake.calls == [] and await _rows(aid) == _UNTOUCHED, fake.calls


async def case_granted_eligible_list_with_the_contact_guard_on_sends_past_a_messaged_non_member():
    aid, fake = await _creator(), _fake(FAN)
    await _messaged(aid, OTHER_FAN)
    guarded = {k: v for k, v in _LISTED.items() if not k.startswith("exclude_")}
    assert await _run(aid, guarded, fake.client, _grant(aid)) == ("ok", None, [aid])
    status, out, builds = await _post(aid, {**_ROUTE, "exclude_replied_hours": 6}, fake.client, _grant(aid),
                                      {"x-op-id": "op-86"})
    assert (status, out["success"], builds) == (200, True, [aid, aid]), (status, out, builds)
    assert _wire(fake) == _SENT_WIRE * 2, fake.calls
    assert mass_queue_api._send_keys == {}


async def case_an_anchorless_granted_run_refuses_no_anchor_with_membership_reads_only():
    aid, fake = await _creator(), _fake(FAN)
    with patch.object(ax, "_make_client", lambda _aid: fake.client()), patch.object(ax, "of_write_paced", _unpaced), \
            patch.dict(os.environ, _grant(aid)):
        result = await ax.run_once(aid, "send_mass_message", payload=_LISTED)
    assert result["status"] == "error" and "no_anchor" in result["error"], result
    assert _wire(fake) == _MEMBERSHIP and await _rows(aid) == (0, 0, 0, []), fake.calls


class _OFMass:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def send_mass_message(self, text=None, **kw):
        self.calls.append(("send_mass_message", text, tuple(kw["user_lists"]), tuple(kw["excluded_user_lists"])))
        return {"id": 66201, "createdAt": "2026-11-28T10:00:00+00:00"}


async def case_onlyfans_runner_and_route_send_as_before_with_no_ledger_row():
    aid, of = await _creator("onlyfans"), _OFMass()
    of_listed = {**_LISTED, "user_lists": ["fans"]}
    assert await _run(aid, of_listed, lambda: of, _grant(aid)) == ("ok", None, [aid])
    status, out, _builds = await _post(aid, {**_ROUTE, "user_lists": ["fans"]}, lambda: of, _grant(aid))
    assert status == 200 and out["id"] == 66201, out
    assert of.calls == [("send_mass_message", "hey all", ("fans",), ())] * 2, of.calls
    assert await _rows(aid) == (2, 0, 0, [("send_mass_message", "done")]), await _rows(aid)


_M2 = {"text": "m2", "delay_minutes": 15}


async def _premade(aid: str, first: dict, client_of, env: dict | None = None, dry: bool = False):
    payload = {"messages": [first, _M2], **({"dry_run": True} if dry else {})}
    return await _run(aid, payload, client_of, env, kind="mass_premade")


async def case_premade_refuses_its_folder_message_and_dry_run_before_any_vault_read_job_or_request():
    folder = {**_LISTED, "media_folder_id": 5, "media_count": 1}
    for first, env, reason in ((folder, "grant", f"{_SEND}:media"),
                               (_LISTED, None, _SEND),
                               ({**_LISTED, "online_only": True}, "grant", f"{_SEND}:filters"),
                               ({**_LISTED, "unsend_after_hours": 8}, "grant", "platform_lacks:unsend_mass_message")):
        for dry in (False, True):
            aid, fake = await _creator(), _fake(FAN)
            got = await _premade(aid, first, fake.client, _grant(aid) if env else None, dry)
            assert got == ("skipped", reason, []), (first, dry, got)
            assert fake.calls == [] and await _rows(aid) == (0, 0, 0, [("mass_premade", "done")]), (first, dry)


async def _guarded_premade(dry: bool):
    aid, fake = await _creator(), _fake(FAN)
    await _messaged(aid, FAN)
    first = {"text": "m1", "user_lists": [LIST], "resend_count": 2, "resend_after_hours": 4}
    got = await _premade(aid, first, fake.client, _grant(aid), dry)
    assert got == ("skipped", f"{_SEND}:contact_guard:1", [aid]), (dry, got)
    assert _wire(fake) == _MEMBERSHIP, (dry, fake.calls)
    assert await _rows(aid) == (0, 0, 0, [("mass_premade", "done")]), (dry, await _rows(aid))


async def case_premade_stops_at_a_refused_inner_send_with_no_later_message_or_follow_up():
    await _guarded_premade(dry=False)


async def case_premade_dry_run_reads_the_list_and_refuses_on_the_contact_guard_like_live():
    await _guarded_premade(dry=True)


class _OFPremade(_OFMass):
    def vault_media(self, *, list_id=None, **_kw):
        self.calls.append(("vault_media", list_id))
        return {"list": [{"id": 901, "files": {"full": {"url": "https://x/901.jpg"}}}]}

    def send_mass_message(self, text=None, **kw):
        self.calls.append(("send_mass_message", text, tuple(kw["user_lists"]), tuple(kw["media_files"])))
        return {"id": 66202, "createdAt": "2026-11-28T10:00:00+00:00"}


async def case_onlyfans_premade_reads_the_folder_sends_and_queues_unsend_resend_and_drip_as_before():
    aid, of = await _creator("onlyfans"), _OFPremade()
    first = {**_LISTED, "user_lists": ["fans"], "media_folder_id": 5, "unsend_after_hours": 8,
             "resend_count": 1, "resend_after_hours": 4}
    got = await _premade(aid, first, lambda: of, _grant(aid))
    assert got == ("ok", None, [aid, aid]), got
    assert of.calls == [("vault_media", 5), ("send_mass_message", "hey all", ("fans",), (901,))], of.calls
    runs, ops, lists, jobs = await _rows(aid)
    assert (runs, ops, lists) == (1, 0, 0), (runs, ops, lists)
    assert sorted(jobs) == [("mass_premade", "done"), ("mass_premade", "pending"), ("mass_premade", "pending"),
                            ("unsend_messages", "pending")], jobs
    dry_aid = await _creator("onlyfans")
    dry = await _premade(dry_aid, first, lambda: of, _grant(dry_aid), dry=True)
    assert dry == ("ok", None, []), dry
    assert len(of.calls) == 2 and await _rows(dry_aid) == (0, 0, 0, [("mass_premade", "done")]), of.calls


_GROUP, _BROADCAST = ("POST", "/group"), ("POST", "/message/broadcast")
_SENT_WIRE = [*_MEMBERSHIP, *_MEMBERSHIP, _GROUP, *_MEMBERSHIP, _BROADCAST]


def _posts(fake) -> list[tuple[str, dict]]:
    return [(p, b) for m, p, b, _q in fake.calls if m == "POST"]


def _bodies(fake, text: str = "hey all", scheduled_for: int = 0) -> str:
    (group_path, group), (broadcast_path, broadcast) = _posts(fake)
    assert (group_path, broadcast_path) == ("/group", "/message/broadcast"), _posts(fake)
    assert group == {"type": 3, "groupFlags": 32, "groupFlagsMetadata": "",
                     "users": [{"userId": fake.account_id, "permissionFlags": 65535}],
                     "recipients": [{"recipientId": LIST, "type": 30000}],
                     "lastMessage": None, "userSettings": None}, group
    assert isinstance(broadcast.pop("createdAt"), float), broadcast
    gid = broadcast["groupId"]
    assert broadcast == {"type": 1, "attachments": [], "likes": [], "content": text, "groupId": gid,
                         "scheduledFor": scheduled_for, "inReplyTo": None}, broadcast
    assert gid.isdigit(), gid
    return gid


async def _mass_runs(aid: str) -> list[tuple]:
    async with get_session() as s:
        return [tuple(r) for r in (await s.execute(select(MassRun.status, MassRun.queue_id)
                                                   .where(MassRun.account_id == aid)
                                                   .order_by(MassRun.id))).all()]


async def _last_stats(aid: str) -> dict:
    async with get_session() as s:
        run = (await s.execute(select(AutomationRun).where(AutomationRun.account_id == aid)
                               .order_by(AutomationRun.id.desc()))).scalars().first()
    return json.loads(run.stats_json or "{}")


def _ledger(aid: str) -> list[str]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return [s for (s,) in c.execute("SELECT state FROM send_ops WHERE account=? ORDER BY rowid", (aid,))]


def _on(fake, method: str, path: str, effect) -> None:
    real = fake.request

    def request(m, url, **kw):
        if (m, url.rsplit("/api/v1", 1)[-1].split("?")[0]) == (method, path):
            return effect(lambda: real(m, url, **kw))
        return real(m, url, **kw)
    fake.request = request


def _then(fake, add):
    def effect(call):
        out = call()
        add()
        return out
    return effect


def _grows_after_first_read(fake) -> None:
    reads = []

    def effect(call):
        out = call()
        reads.append(1)
        if len(reads) == 1:
            fake.members[LIST].append(OTHER_FAN)
        return out
    _on(fake, "GET", "/lists/itemsnew", effect)


def _lost(call):
    call()
    raise requests.exceptions.ReadTimeout("read timed out")


async def case_granted_send_posts_one_group_and_one_broadcast_and_records_ok_with_a_null_queue_id():
    assert classify(fansly_backend.Shim, "send_mass_message")[0] == "live_check"
    aid, fake = await _creator(), _fake(FAN)
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("ok", None, [aid])
    assert _wire(fake) == _SENT_WIRE, fake.calls
    _bodies(fake)
    stats = await _last_stats(aid)
    assert stats["queue_id"] is None and stats["mass_run_id"], stats
    assert await _mass_runs(aid) == [(MASS_RUN_OK, None)] and _ledger(aid) == ["sent"]

    aid, fake = await _creator(), _fake(FAN)
    status, out, _builds = await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-88-5"})
    assert status == 200, (status, out)
    assert _wire(fake) == _SENT_WIRE, fake.calls
    gid = _bodies(fake)
    assert {k: out[k] for k in ("success", "groupId", "id")} == {"success": True, "groupId": gid, "id": None}, out
    assert await _mass_runs(aid) == [(MASS_RUN_OK, None)] and _ledger(aid) == ["sent"]
    assert mass_queue_api._send_keys == {}


async def case_a_member_added_after_authorization_refuses_at_the_pre_mint_re_read_with_no_post_or_run():
    aid, fake = await _creator(), _fake(FAN)
    _grows_after_first_read(fake)
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("skipped", _SEND, [aid])
    assert _wire(fake) == _MEMBERSHIP * 2, fake.calls
    assert await _mass_runs(aid) == [] and _ledger(aid) == ["refused"]

    aid, fake = await _creator(), _fake(FAN)
    _grows_after_first_read(fake)
    assert (await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-88-4a"}))[:2] == (501, _SEND)
    assert _wire(fake) == _MEMBERSHIP * 2, fake.calls
    assert await _mass_runs(aid) == [] and _ledger(aid) == ["refused"]
    assert mass_queue_api._send_keys == {}


async def case_a_member_added_in_the_group_answer_refuses_at_before_broadcast_with_no_broadcast_post():
    want = [*_MEMBERSHIP, *_MEMBERSHIP, _GROUP, *_MEMBERSHIP]
    aid, fake = await _creator(), _fake(FAN)
    _on(fake, "POST", "/group", _then(fake, lambda: fake.members[LIST].append(OTHER_FAN)))
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("skipped", _SEND, [aid])
    assert _wire(fake) == want, fake.calls
    assert await _mass_runs(aid) == [(MASS_RUN_FAILED, None)] and _ledger(aid) == ["refused"]

    aid, fake = await _creator(), _fake(FAN)
    _on(fake, "POST", "/group", _then(fake, lambda: fake.members[LIST].append(OTHER_FAN)))
    assert (await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-88-4b"}))[:2] == (501, _SEND)
    assert _wire(fake) == want, fake.calls
    assert await _mass_runs(aid) == [(MASS_RUN_FAILED, None)] and _ledger(aid) == ["refused"]
    assert mass_queue_api._send_keys == {}


async def case_a_lost_broadcast_answer_is_uncertain_and_never_sent_again_even_after_a_restart():
    aid, fake = await _creator(), _fake(FAN)
    _on(fake, "POST", "/message/broadcast", _lost)
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("error", None, [aid])
    assert [p for p, _b in _posts(fake)] == ["/group", "/message/broadcast"], fake.calls
    assert await _mass_runs(aid) == [(MASS_RUN_RUNNING, None)] and _ledger(aid) == ["uncertain"]

    aid, fake = await _creator(), _fake(FAN)
    sent = {**_ROUTE, "text": "sent once"}
    assert (await _post(aid, sent, fake.client, _grant(aid), {"x-op-id": "op-sent"}))[0] == 200
    _on(fake, "POST", "/message/broadcast", _lost)
    status, detail, _builds = await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-lost"})
    assert detail["op_state"] == "uncertain", (status, detail)
    assert [p for p, _b in _posts(fake)] == ["/group", "/message/broadcast"] * 2, fake.calls
    assert _ledger(aid) == ["sent", "uncertain"]
    runs = await _mass_runs(aid)
    assert runs == [(MASS_RUN_OK, None), (MASS_RUN_RUNNING, None)], runs

    await _boot()
    before = len(_posts(fake))
    replay_status, replay, _builds = await _post(aid, sent, fake.client, _grant(aid), {"x-op-id": "op-sent"})
    assert replay_status == 200 and replay["id"] is None and replay["success"] is True, replay
    status, detail, _builds = await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-lost"})
    assert (status, detail["error"]) == (409, "op_uncertain"), (status, detail)
    status, detail, _builds = await _post(aid, {**_ROUTE, "text": "new"}, fake.client, _grant(aid),
                                          {"x-op-id": "op-fresh"})
    assert (status, detail["error"]) == (409, "fan_held"), (status, detail)
    assert len(_posts(fake)) == before and await _mass_runs(aid) == runs, fake.calls
    assert _ledger(aid) == ["sent", "uncertain"], _ledger(aid)
    assert [k[0] for k in mass_queue_api._send_keys] == [aid], mass_queue_api._send_keys
    mass_queue_api._send_keys.clear()


def _read_fails_after_group(fake) -> None:
    posted = []
    _on(fake, "POST", "/group", _then(fake, lambda: posted.append(1)))

    def effect(call):
        if posted:
            raise requests.exceptions.ConnectionError("connection reset")
        return call()
    _on(fake, "GET", "/lists/itemsnew", effect)


async def case_a_failed_list_read_in_before_broadcast_refuses_list_incomplete_with_no_broadcast_post():
    want = [*_MEMBERSHIP, *_MEMBERSHIP, _GROUP, ("GET", "/lists/account")]
    incomplete = f"{_SEND}:list_incomplete"
    aid, fake = await _creator(), _fake(FAN)
    _read_fails_after_group(fake)
    assert await _run(aid, _LISTED, fake.client, _grant(aid)) == ("skipped", incomplete, [aid])
    assert _wire(fake) == want, fake.calls
    assert await _mass_runs(aid) == [(MASS_RUN_FAILED, None)] and _ledger(aid) == ["refused"]

    aid, fake = await _creator(), _fake(FAN)
    _read_fails_after_group(fake)
    assert (await _post(aid, _ROUTE, fake.client, _grant(aid), {"x-op-id": "op-88-7"}))[:2] == (501, incomplete)
    assert _wire(fake) == want, fake.calls
    assert await _mass_runs(aid) == [(MASS_RUN_FAILED, None)] and _ledger(aid) == ["refused"]
    assert mass_queue_api._send_keys == {}


def case_the_shim_mass_send_takes_only_named_keywords_and_refuses_a_blocked_value_before_any_request():
    params = inspect.signature(fansly_backend.Shim.send_mass_message).parameters
    assert not [p for p in params.values() if p.kind is inspect.Parameter.VAR_KEYWORD], params
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for n, p in params.items() if n not in ("self", "text"))
    fake = _fake(FAN)
    client = fake.client()
    for bad in ({"bogus": 1}, {"scheduled_date": "2026-12-01T10:00:00+00:00"}, {"auto_tag": True}):
        try:
            client.send_mass_message(text="x", user_lists=[LIST], _before_broadcast=lambda _g: None, **bad)
        except TypeError:
            pass
        else:
            raise AssertionError(f"{bad} accepted")
    for value, branch in (({"price": 5}, "media"), ({"excluded_users": [int(FAN)]}, "exclude_lists"),
                          ({"user_lists": ["fans"]}, "audience_lists"), ({"online_only": True}, "filters")):
        try:
            client.send_mass_message(text="x", _before_broadcast=lambda _g: None, **{"user_lists": [LIST], **value})
        except FanslyUnsupported as e:
            assert e.reason == f"{_SEND}:{branch}", (value, e.reason)
        else:
            raise AssertionError(f"{value} sent")
    assert fake.calls == [], fake.calls


async def case_a_queued_broadcast_edit_answers_501_before_any_request():
    aid, fake = await _creator(), _fake(FAN)
    body = mass_queue_api._EditQueuedMessageBody(text="moved", scheduled_date="2099-01-01T12:00:00.000Z",
                                                 user_lists=[LIST])
    with patch.object(server, "_resolve_account_id", lambda _r: aid), patch.object(server, "_get_client", fake.client):
        try:
            mass_queue_api.of_edit_queued_message(4242, body)
        except FanslyBlocked as e:
            assert (e.status_code, str(e)) == (501, "edit_queued_message: Fansly scheduled-broadcast edit not captured")
        else:
            raise AssertionError("edit answered instead of refusing")
    assert fake.calls == [], fake.calls


if __name__ == "__main__":
    _harness.run()
