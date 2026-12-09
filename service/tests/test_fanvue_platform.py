#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_platform_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import account_health  # noqa: E402
import automation_executor as ax  # noqa: E402
import dataclasses  # noqa: E402
import fanvue_backend  # noqa: E402
import platforms  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, AccountHealth, AutomationRule, PriorityMassRun, PromoCreateReservation, ScheduledJob, User, UserAccount,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue  # noqa: E402

_FANVUE = "00000000-0000-4000-8000-0000000000f1"
_FANVUE_THEIRS = "00000000-0000-4000-8000-0000000000f2"
_FANVUE_UNGRANTED = "00000000-0000-4000-8000-0000000000f3"
_FANSLY = "8802201"
_OF = "8802202"
FAN = 9101

_FAKE = FakeFanvue()
fanvue_backend.transport = _FAKE.transport()

for _aid, _key in ((_FANVUE, "fanvue"), (_FANVUE_THEIRS, "fanvue"), (_FANVUE_UNGRANTED, "fanvue"),
                   (_FANSLY, "fansly"), (_OF, "onlyfans")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _key, "nickname": _aid})
fanvue_backend.session_path(_FANVUE).write_text("{}")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_owner", password="pw")
        other = User(id=uuid.uuid4().hex, username="fanvue_other", password="pw")
        s.add_all([owner, other, *(Account(id=a, nickname=a) for a in (_FANVUE, _FANVUE_THEIRS, _FANVUE_UNGRANTED, _FANSLY, _OF))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in (_FANVUE, _FANVUE_UNGRANTED, _FANSLY, _OF)]
                  + [UserAccount(user_id=other.id, account_id=_FANVUE_THEIRS)])

asyncio.run(_seed())
_http = _harness.make_client()
assert _http.post("/auth/login", json={"username": "fanvue_owner", "password": "pw"}).status_code == 200


def _post(path: str, aid: str, body: dict | None = None):
    return _http.post(path, headers={"X-Account-Id": aid}, json=body)


def _pin(aid: str):
    return _post(f"/api/of/v2/messages/77/pin/user/{FAN}", aid)


async def _rows(model, aid: str) -> list:
    async with get_session() as s:
        return list((await s.execute(select(model).where(model.account_id == aid))).scalars())


def _refused(r, reason: str) -> None:
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json() == {"detail": reason}, r.json()


def case_fanvue_pin_route_answers_the_manager_contract_body():
    _refused(_pin(_FANVUE), "platform_lacks:pin_message")


def case_fansly_pin_route_keeps_its_prose():
    r = _pin(_FANSLY)
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json() == {"detail": "pin message: not on this platform"}, r.json()


def case_foreign_fanvue_creator_on_a_501_route_answers_403():
    r = _pin(_FANVUE_THEIRS)
    assert r.status_code == 403, (r.status_code, r.text)


def case_a_shim_routed_write_answers_its_method_reason_for_fanvue():
    r = _post("/api/of/v2/messages/77/like", _FANVUE)
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json()["detail"] == "platform_lacks:like_message", r.json()
    assert _FAKE.calls == [], _FAKE.calls


def _lacks_detail(r, reason: str) -> None:
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json()["detail"] == reason, r.json()
    assert _FAKE.calls == [], _FAKE.calls


_PAID = {"text": "hi", "price": 5, "media_files": [1]}


def case_composer_paid_send_refuses_with_the_media_send_method():
    _lacks_detail(_post(f"/api/of/v2/chats/{FAN}/messages", _FANVUE, _PAID), "platform_lacks:send_media_message")


def case_anchored_composer_paid_send_refuses_with_the_media_send_method():
    cell = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_ACCOUNTS": f"fanvue:{_FANVUE}", "OI_EPOCH": "1"}
    with patch.dict(os.environ, cell):
        r = _http.post(f"/api/of/v2/chats/{FAN}/messages", headers={"X-Account-Id": _FANVUE, "X-Op-Id": "op-1"},
                       json=_PAID)
    _refused(r, "platform_lacks:send_media_message")
    assert _FAKE.calls == [], _FAKE.calls


def case_publish_now_refuses_with_the_publish_method():
    _lacks_detail(_http.put("/api/of/v2/schedules/55/publish", headers={"X-Account-Id": _FANVUE}), "not_built:publish_schedule")


def case_cell_publish_now_refuses_in_dispatch_with_the_publish_method():
    cell = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_ACCOUNTS": f"fanvue:{_FANVUE},fanvue:{_FANVUE_UNGRANTED}",
            "OI_EPOCH": "1"}
    for aid in (_FANVUE, _FANVUE_UNGRANTED):
        with patch.dict(os.environ, cell), patch.object(server, "_CELLS", True), \
                patch.object(server, "_get_client", side_effect=AssertionError("dispatch let the send run")):
            r = _http.put("/api/of/v2/schedules/55/publish", headers={"X-Account-Id": aid, "X-Op-Id": "op-2"})
        _refused(r, "not_built:publish_schedule")
    assert _FAKE.calls == [], _FAKE.calls


def case_an_ungranted_fanvue_creator_still_gets_the_method_refusal():
    _refused(_http.delete(f"/api/of/v2/users/{FAN}/block", headers={"X-Account-Id": _FANVUE_UNGRANTED}), "not_built:unblock_user")
    _refused(_pin(_FANVUE_UNGRANTED), "platform_lacks:pin_message")


async def case_near_term_paid_scheduled_send_refuses_before_any_job():
    r = _post("/api/of/v2/scheduled-sends", _FANVUE,
              {"fan_id": FAN, "run_at": "2030-01-01T00:00:00Z", **_PAID})
    _refused(r, "platform_lacks:send_media_message")
    assert await _rows(ScheduledJob, _FANVUE) == []


async def case_per_chat_paid_scheduled_message_refuses_before_any_job():
    r = _post(f"/api/of/v2/chats/{FAN}/messages/scheduled", _FANVUE,
              {"scheduled_date": "2030-01-01T00:00:00+00:00", **_PAID})
    _refused(r, "platform_lacks:send_media_message")
    assert await _rows(ScheduledJob, _FANVUE) == []


def _closed(kind: str):
    shut = dataclasses.replace(platforms.FANVUE, open_kinds=platforms.FANVUE.open_kinds - {kind})
    return patch.dict(platforms._BY_KEY, {"fanvue": shut})


async def _drop_priority_runs() -> None:
    async with get_session() as s:
        for row in [*await _rows(PriorityMassRun, _FANVUE), *await _rows(ScheduledJob, _FANVUE)]:
            await s.delete(await s.get(type(row), row.id))


async def case_priority_mass_to_a_numeric_list_refuses_before_any_run_only_while_its_kind_is_closed():
    body = {"account_id": _FANVUE, "text": "hi", "user_lists": ["123"]}
    with _closed("priority_mass"):
        _refused(_post("/admin/priority-mass/runs", _FANVUE, body), "not_built:unproven_kind")
    assert await _rows(PriorityMassRun, _FANVUE) == []
    assert await _rows(ScheduledJob, _FANVUE) == []
    r = _post("/admin/priority-mass/runs", _FANVUE, body)
    assert r.status_code == 200 and r.json()["status"] == "resolving", r.text
    assert [j.kind for j in await _rows(ScheduledJob, _FANVUE)] == ["priority_mass"]
    assert _FAKE.calls == [], _FAKE.calls
    await _drop_priority_runs()


async def case_a_near_term_text_schedule_enqueues_for_any_fan_with_no_grant():
    fans = [fanvue_ids.to_alias(_FANVUE, "fan", f"00000000-0000-4000-8000-00000000910{i}") for i in (1, 2)]
    with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ""}):
        near = [_post("/api/of/v2/scheduled-sends", _FANVUE, {"fan_id": fan, "run_at": "2030-01-01T00:00:00Z",
                                                               "text": "hi"}) for fan in fans]
    assert [r.status_code for r in near] == [200, 200], [r.text for r in near]
    jobs = await _rows(ScheduledJob, _FANVUE)
    assert [(j.id, j.kind) for j in jobs] == [(r.json()["job_id"], "scheduled_send") for r in near], jobs
    assert _FAKE.calls == [], _FAKE.calls
    async with get_session() as s:
        for job in jobs:
            await s.delete(await s.get(ScheduledJob, job.id))


async def case_resuming_a_persisted_priority_mass_run_refuses_only_while_its_kind_is_closed():
    async with get_session() as s:
        run = PriorityMassRun(account_id=_FANVUE, status="running", text="hi",
                              audience_json='{"user_lists": ["123"]}')
        s.add(run)
        await s.flush()
        run_id = run.id
    with _closed("priority_mass"):
        _refused(_post(f"/admin/priority-mass/runs/{run_id}/resume", _FANVUE), "not_built:unproven_kind")
    assert await _rows(ScheduledJob, _FANVUE) == []
    r = _post(f"/admin/priority-mass/runs/{run_id}/resume", _FANVUE)
    assert r.status_code == 200 and r.json()["status"] == "running", r.text
    assert _FAKE.calls == [], _FAKE.calls
    await _drop_priority_runs()


async def case_both_promotion_creates_refuse_on_the_promotion_type_lack():
    for path, body in (("/api/of/v2/promotions", {"discount": 50, "subscribe_counts": 3}),
                       ("/admin/promotions", {"account_id": _FANVUE, "name": "Half off"})):
        _refused(_post(path, _FANVUE, body), "platform_lacks:promotion_type")
    assert await _rows(PromoCreateReservation, _FANVUE) == []


async def _health(aid: str) -> AccountHealth | None:
    async with get_session() as s:
        return await s.get(AccountHealth, aid)


async def case_dead_session_probe_never_probes_a_fanvue_creator():
    for aid in (_FANVUE, _OF):
        await account_health.mark_session_dead(aid, "test")
    supervisor = asyncio.create_task(ax.automation_supervisor())
    try:
        for _ in range(100):
            if (h := await _health(_OF)) is not None and h.last_probe_at is not None:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)
    finally:
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)
    assert (await _health(_OF)).last_probe_at is not None, "the OnlyFans Creator was not probed"
    assert _FAKE.calls == [], _FAKE.calls
    fanvue = await _health(_FANVUE)
    assert fanvue.last_probe_at is None and fanvue.session_dead_at is not None, (
        fanvue.last_probe_at, fanvue.session_dead_at)


async def case_rule_materializer_never_queues_a_refused_kind():
    async with get_session() as s:
        s.add_all([AutomationRule(account_id=a, name="premade", kind="mass_premade",
                                  trigger_json='{"every_seconds": 1}', steps_json="{}", is_enabled=True)
                   for a in (_FANVUE, _OF)])
    assert await ax._materialize_due_rules() == 1
    assert await _rows(ScheduledJob, _FANVUE) == []
    assert [j.kind for j in await _rows(ScheduledJob, _OF)] == ["mass_premade"]


if __name__ == "__main__":
    _harness.run()
