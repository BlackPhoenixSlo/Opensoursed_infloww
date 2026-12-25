#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from test_fanvue_mass_message import (  # noqa: E402
    _http, A, FAKE, FAN, FAN2, MASS_PATH, _GONE, _INCOMPLETE, _SEND, _SEND_BRANCH, _UNSEND, _alias, _digest, _grant, _harness, _ledger,
    _list, _listed, _media, _member_pages, _no_side_effects, _post, _posts, _route, _run, _unpaced, _wire, _writes,
)

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_ids  # noqa: E402
import mass_queue_api  # noqa: E402
import mass_queue_decide  # noqa: E402
import messages  # noqa: E402
import send_ops  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AutomationRun, MassRun, Message, ScheduledJob  # noqa: E402
from fanvue_client import FanvueUnsupported  # noqa: E402
from relay_shim import LiveCheckRefused  # noqa: E402
from side_effect_gate import classify  # noqa: E402
from sqlalchemy import select, update  # noqa: E402

_SCHEDULE = "platform_lacks:schedule_mass_message"


def _unsend_grant(key: str, fan: str = FAN) -> str:
    return f"{A}:unsend_mass_message:list={_alias('list', key)},{A}:unsend_mass_message:fan={_alias('fan', fan)}"


def _env(*parts: str) -> dict:
    return {"PLATFORM_LIVE_CHECK": ",".join(parts)}


async def _run_kind(kind: str, payload: dict, env: dict) -> tuple[str, dict]:
    await ax.enqueue_job(A, kind, payload=payload)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, env):
        result = await ax.run_once(A, kind)
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
    return run.status, json.loads(run.stats_json or "{}")


async def _sent(key: str, text: str, env: dict) -> tuple[int, int, str]:
    status, out = _post(_route(key, text=text), env, f"op-{key}-{text}")
    assert status == 200 and out["success"] is True, out
    async with get_session() as s:
        run = (await s.execute(select(MassRun).where(MassRun.account_id == A).order_by(MassRun.id.desc()))).scalars().first()
    return int(run.queue_id), run.id, FAKE.creators[A].masses[-1]["uuid"]


async def case_ungranted_media_exclude_and_unsend_branches_refuse_with_the_method_reason_and_zero_writes():
    key, dropped = _list(FAN), _list(FAN2)
    start, ledger = len(FAKE.requests), len(_ledger())
    for extra, reason in (({"price": 5, "media_files": [_alias("media", _media())]}, _SEND),
                          ({"excluded_user_lists": [_alias("list", dropped)]}, _SEND),
                          ({"unsend_after_hours": 4}, _UNSEND)):
        assert await _run(_listed(key, **extra)) == ("skipped", reason), extra
        assert _post(_route(key, **extra), None, f"op-ungranted-{reason}-{len(extra)}") == (501, reason), extra
        if "unsend_after_hours" in extra:
            assert await _run(_listed(key, **extra), _grant(key, FAN)) == ("skipped", reason)
            assert _post(_route(key, **extra), _grant(key, FAN), "op-unsend-no-grant") == (501, reason)
    _no_side_effects(start, ledger)


async def case_a_granted_exclude_list_reaches_the_fake_and_drops_its_members_from_the_recipients():
    key, dropped = _list(FAN), _list(FAN2, FAN)
    env = _grant(key, FAN)
    start, ledger = len(FAKE.requests), len(_ledger())
    extra = {"text": "hey drop runner", "excluded_user_lists": [_alias("list", dropped)]}
    assert await _run(_listed(key, **extra), env) == ("skipped", f"{_SEND_BRANCH}:audience_empty")
    assert _writes(start) == [] and [st for _op, st in _ledger()[ledger:]] == ["refused"], _ledger()[ledger:]
    ledger += 1
    nobody = mass_queue_decide.nobody_left_refusal(0, 0)
    extra = {"text": "hey drop route", "excluded_user_lists": [_alias("list", dropped)]}
    assert _post(_route(key, require_recipients=True, **extra), env, "op-drop-all") == (422, nobody)
    assert _post(_route(_list(), require_recipients=True), _grant(_list(), FAN), "op-empty") == (422, nobody)
    _no_side_effects(start, ledger)
    FAKE.creators[A].custom_lists[dropped]["members"] = [FAN2]
    for via in ("runner", "route"):
        start, ledger = len(FAKE.requests), len(_ledger())
        extra = {"text": f"hey drop {via}", "excluded_user_lists": [_alias("list", dropped)]}
        if via == "runner":
            assert (got := await _run(_listed(key, **extra), env)) == ("ok", None), got
        else:
            status, out = _post(_route(key, **extra), env, "op-drop")
            assert status == 200 and out["success"] is True, out
        posts = _posts(start)
        assert len(posts) == 1 and len(_writes(start)) == 1, _writes(start)
        assert json.loads(posts[0]["body"]) == {**_wire(key, f"hey drop {via}"),
                                                "excludedLists": {"customListUuids": [dropped]}}, posts[0]["body"]
        assert len(_ledger()) == ledger + 1 and _ledger()[-1][1] == "sent", _ledger()[ledger:]
        assert _digest(_ledger()[-1][0]) == hashlib.sha256(posts[0]["body"]).hexdigest()
        assert FAKE.mass_recipients[FAKE.creators[A].masses[-1]["uuid"]] == [FAN]


def case_an_excluded_list_changed_after_its_read_refuses_audience_changed_before_the_post():
    key, dropped = _list(FAN), _list(FAN2)
    env, start, real, calls = _grant(key, FAN), len(FAKE.requests), mass_queue_api._resolve_audience, []

    async def resolve(aid, body):
        calls.append(aid)
        if len(calls) > 1 and FAN not in (members := FAKE.creators[A].custom_lists[dropped]["members"]):
            members.append(FAN)
        return await real(aid, body)
    with patch.object(mass_queue_api, "_resolve_audience", resolve):
        got = _post(_route(key, text="dropped moved", excluded_user_lists=[_alias("list", dropped)]), env,
                    "op-dropped-moved")
    assert got == (501, f"{_SEND_BRANCH}:audience_changed"), got
    assert len(calls) == 2 and _posts(start) == [] and _ledger()[-1][1] == "refused", (calls, _ledger()[-1])


async def case_an_excluded_list_gone_or_incomplete_refuses_before_any_write():
    key = _list(FAN)
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    gone = _list(FAN2)
    alias = _alias("list", gone)
    del FAKE.creators[A].custom_lists[gone]
    assert await _run(_listed(key, excluded_user_lists=[alias]), env) == ("skipped", _GONE)
    assert _post(_route(key, excluded_user_lists=[alias]), env, "op-drop-gone") == (501, _GONE)
    partial = _list(FAN2)
    with _member_pages(lambda page: page.pop("nextCursor"), partial):
        assert await _run(_listed(key, excluded_user_lists=[_alias("list", partial)]), env) == (
            "skipped", _INCOMPLETE)
        assert _post(_route(key, excluded_user_lists=[_alias("list", partial)]), env, "op-drop-partial") == (
            501, _INCOMPLETE)
    assert _writes(start) == [] and mass_queue_api._send_keys == {}
    assert _ledger()[ledger:] == [], _ledger()[ledger:]


async def case_granted_paid_media_reaches_the_fake_and_media_not_ready_refuses_before_the_post():
    key, ready, raw = _list(FAN), _media(), _media(status="processing")
    env = _grant(key, FAN)
    start = len(FAKE.requests)
    status, out = _post(_route(key, text="hey media", price=5, media_files=[_alias("media", ready)]), env, "op-media")
    assert status == 200 and out["success"] is True, out
    posts = _posts(start)
    assert len(posts) == 1 and json.loads(posts[0]["body"]) == {
        "text": "hey media", "mediaUuids": [ready], "price": 500, "includedLists": {"customListUuids": [key]}}
    assert FAKE.creators[A].masses[-1]["mediaUuids"] == [ready]
    start = len(FAKE.requests)
    got = await _run(_listed(key, text="hey raw", price=5, media_files=[_alias("media", raw)]), env)
    status, _out = _post(_route(key, text="hey raw", price=5, media_files=[_alias("media", raw)]), env, "op-raw")
    assert (got, status, _out) == (("error", None), 502, {"upstream_status": None,
                                                          "upstream_body": "preparation_failed",
                                                          "message": "Couldn't prepare this message. Nothing was sent."}), \
        (got, status, _out)
    assert _posts(start) == [] and [st for _op, st in _ledger()[-2:]] == ["refused", "refused"]


async def case_a_media_folder_or_a_preview_outside_the_media_refuses_by_name_with_zero_writes():
    key, shown, locked = _list(FAN), _media(), _media()
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    assert await _run(_listed(key, price=5, media_folder_id=7), env) == ("skipped", f"{_SEND_BRANCH}:media")
    assert FAKE.requests[start:] == []
    outside = FanvueUnsupported("preview_not_in_media").reason
    paid = {"price": 5, "media_files": [_alias("media", locked)], "previews": [_alias("media", shown)]}
    assert await _run(_listed(key, **paid), env) == ("skipped", outside)
    assert _post(_route(key, **paid), env, "op-preview-outside") == (501, outside)
    _no_side_effects(start, ledger)


async def case_a_scheduled_or_saved_mass_refuses_unsupported_with_zero_requests_even_when_granted():
    key = _list(FAN)
    env, start, ledger, runs = _grant(key, FAN), len(FAKE.requests), len(_ledger()), len(await _mass_runs())
    for later in ({"scheduled_date": "2026-12-31T10:00:00Z"}, {"save_for_later": True}):
        assert _post(_route(key, **later), env, f"op-later-{len(_ledger())}") == (501, _SCHEDULE), later
        assert await _run(_listed(key, **later), env) == ("skipped", _SCHEDULE), later
    assert FAKE.requests[start:] == [] and len(await _mass_runs()) == runs
    _no_side_effects(start, ledger)
    assert classify(fanvue_backend.Shim, "schedule_mass_message")[0] == "unsupported"
    assert classify(fanvue_backend.Shim, "cancel_scheduled_mass_message")[0] == "blocked"


async def _mass_runs() -> list[int]:
    async with get_session() as s:
        return list((await s.execute(select(MassRun.id).where(MassRun.account_id == A))).scalars())


async def case_unsend_after_hours_binds_the_job_to_its_send_and_the_unsend_runs_only_with_that_lists_grant():
    key = _list(FAN)
    env = _env(_grant(key, FAN)["PLATFORM_LIVE_CHECK"], _unsend_grant(key))
    status, out = _post(_route(key, text="hey unsend", unsend_after_hours=4), env, "op-unsend")
    assert status == 200 and out["_auto_unsend_job_id"], out
    mass = FAKE.creators[A].masses[-1]["uuid"]
    async with get_session() as s:
        job = await s.get(ScheduledJob, out["_auto_unsend_job_id"])
        queue_id, run_id = (await s.execute(select(MassRun.queue_id, MassRun.id).where(MassRun.account_id == A)
                                            .order_by(MassRun.id.desc()))).first()
        assert json.loads(job.payload_json)["targets"] == [{"queue_id": int(queue_id), "mass_run_id": run_id}]
        job.run_at = datetime.utcnow()
    start = len(FAKE.requests)
    with patch.dict(os.environ, _grant(key, FAN)):
        refused = await ax.run_once(A, "unsend_messages")
    async with get_session() as s:
        run = await s.get(AutomationRun, refused["run_id"])
    stats = json.loads(run.stats_json or "{}")
    assert (run.status, stats.get("reason")) == ("skipped", _UNSEND), (run.status, stats)
    assert _writes(start) == [] and mass in FAKE.mass_recipients
    async with get_session() as s:
        await s.execute(update(ScheduledJob).where(ScheduledJob.id == job.id).values(status="pending"))
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        await ax.run_once(A, "unsend_messages")
    assert [(r["method"], r["path"]) for r in _writes(start)] == [("DELETE", f"{MASS_PATH}/{mass}")], _writes(start)
    assert mass not in FAKE.mass_recipients


async def case_unsend_reads_the_list_from_our_send_record_never_from_the_caller():
    mine, other = _list(FAN), _list(FAN2)
    sends = _env(_grant(mine, FAN)["PLATFORM_LIVE_CHECK"], _grant(other, FAN2)["PLATFORM_LIVE_CHECK"])
    q_mine, run_mine, m_mine = await _sent(mine, "hey mine", sends)
    q_other, _run_other, m_other = await _sent(other, "hey other", sends)
    granted = _env(_unsend_grant(mine))
    start = len(FAKE.requests)
    for target in ({"queue_id": q_other, "mass_run_id": run_mine}, {"queue_id": q_other},
                   {"queue_id": q_other, "list_id": _alias("list", mine)}):
        status, stats = await _run_kind("unsend_messages", {"targets": [target]}, granted)
        assert (status, stats.get("reason"), stats.get("target_skips")) == ("skipped", _UNSEND, {"mass": _UNSEND}), (
            target, status, stats)
    assert _writes(start) == [] and m_other in FAKE.mass_recipients
    mixed = await _run_kind("unsend_messages", {"targets": [{"queue_id": q_other}, {"queue_id": q_mine}]}, granted)
    assert mixed[0] == "ok" and mixed[1].get("target_skips") == {"mass": _UNSEND}, mixed
    assert [(r["method"], r["path"]) for r in _writes(start)] == [("DELETE", f"{MASS_PATH}/{m_mine}")]
    assert m_mine not in FAKE.mass_recipients and m_other in FAKE.mass_recipients


async def _copies(*runs: int) -> dict[int, set[bool]]:
    async with get_session() as s:
        for run in runs:
            s.add(Message(account_id=A, fan_id=1, message_id=9_000_000 + run, direction="out", body="copy",
                          created_at=datetime.utcnow(), mass_run_id=run))
        await s.commit()
    return await _unsent(*runs)


async def _unsent(*runs: int) -> dict[int, set[bool]]:
    out: dict[int, set[bool]] = {r: set() for r in runs}
    async with get_session() as s:
        for run, gone in (await s.execute(select(Message.mass_run_id, Message.is_unsent)
                                          .where(Message.mass_run_id.in_(runs)))).all():
            out[run].add(bool(gone))
    return out


async def case_a_granted_unsend_flips_the_run_its_queue_names_never_the_callers_run():
    mine, other = _list(FAN), _list(FAN2)
    sends = _env(_grant(mine, FAN)["PLATFORM_LIVE_CHECK"], _grant(other, FAN2)["PLATFORM_LIVE_CHECK"])
    q_mine, run_mine, m_mine = await _sent(mine, "hey run mine", sends)
    _q_other, run_other, m_other = await _sent(other, "hey run other", sends)
    assert await _copies(run_mine, run_other) == {run_mine: {False}, run_other: {False}}
    start = len(FAKE.requests)
    status, stats = await _run_kind("unsend_messages", {"targets": [{"queue_id": q_mine, "mass_run_id": run_other}]},
                                    _env(_unsend_grant(mine)))
    assert (status, stats.get("unsent"), stats.get("rows_flipped")) == ("ok", 1, 1), stats
    assert [(r["method"], r["path"]) for r in _writes(start)] == [("DELETE", f"{MASS_PATH}/{m_mine}")]
    assert await _unsent(run_mine, run_other) == {run_mine: {True}, run_other: {False}}
    assert m_mine not in FAKE.mass_recipients and m_other in FAKE.mass_recipients


async def case_the_queue_delete_route_unsends_a_delivered_mass_only_through_the_guarded_shim():
    key = _list(FAN)
    q, run, mass = await _sent(key, "hey route", _grant(key, FAN))
    await _copies(run)
    FAKE.creators[A].custom_lists[key]["members"][:] = [FAN2]

    def delete(env: dict, **query) -> tuple[int, object]:
        with patch.dict(os.environ, env):
            r = _http.delete(f"/api/of/v2/messages/queue/{q}", headers={"X-Account-Id": A}, params=query)
        return r.status_code, r.json().get("detail", r.json())
    start = len(FAKE.requests)
    assert [delete(_env()), delete(_env(_unsend_grant(key, FAN2))), delete(_env(_unsend_grant(key)), type="chat")] == [
        (501, _UNSEND), (501, _UNSEND), (501, "not_built:cancel_scheduled_mass_message")]
    assert FAKE.requests[start:] == [] and mass in FAKE.mass_recipients
    assert await _unsent(run) == {run: {False}}
    assert delete(_env(_unsend_grant(key))) == (200, {"success": True})
    assert [(r["method"], r["path"]) for r in _writes(start)] == [("DELETE", f"{MASS_PATH}/{mass}")]
    assert mass not in FAKE.mass_recipients
    assert await _unsent(run) == {run: {True}}


async def _thread_row(fan: str, n: int, kind: str | None, text: str, at: datetime, queue_id: int | None = None, **kw) -> tuple[int, int]:
    alias = 9_800_000 + n
    raw = None
    if kind is not None:
        wire = {"uuid": f"00000000-0000-4000-8000-{n:012d}", "text": text, "sentAt": at.isoformat() + "Z",
                "type": kind, "sender": {"uuid": A}, "recipient": {"uuid": fan}}
        raw = json.dumps(fanvue_backend.get_client(A)._message_row(alias, wire))
    fan_id = int(_alias("fan", fan))
    if queue_id is not None:
        raw = json.dumps({**json.loads(raw), "queueId": queue_id})
    async with get_session() as s:
        s.add(Message(account_id=A, fan_id=fan_id, message_id=alias, direction="out", body=text, created_at=at,
                      raw_json=raw, **kw))
    return fan_id, alias


async def _gone(*rows: tuple[int, int]) -> list[bool]:
    async with get_session() as s:
        return [bool((await s.get(Message, (A, f, m))).is_unsent) for f, m in rows]


def _crash_after_post():
    from automations import send_mass_message as automation

    def crash(*_a, **_k):
        raise RuntimeError("relay died before the run update")
    return patch.object(automation, "_record_receipt", crash)


async def _run_rows(text: str) -> list[tuple]:
    async with get_session() as s:
        return [tuple(r) for r in (await s.execute(select(MassRun.id, MassRun.status, MassRun.queue_id,
                                                          MassRun.sent_at.is_not(None)).where(
            MassRun.account_id == A, MassRun.body == text).order_by(MassRun.id))).all()]


async def case_a_wire_receipt_without_its_run_update_is_healed_at_boot_and_never_reposted():
    from automations import send_mass_message as automation

    key = _list(FAN)
    text = "healed at boot"
    payload = {**_listed(key, text=text), "send_anchor": "heal-at-boot-r3"}
    start = len(FAKE.requests)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        with _crash_after_post():
            try:
                await automation._run(A, payload, run_id=0)
            except RuntimeError:
                pass
        [(run_id, status, queue_id, stamped)] = await _run_rows(text)
        assert (status, queue_id, stamped) == ("running", None, False)
        _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
        await ax._reconcile_orphans()
        [(healed, status, queue_id, stamped)] = await _run_rows(text)
        assert (healed, status, stamped) == (run_id, "ok", True) and queue_id > 0
        assert (await automation._run(A, payload, run_id=0))["replayed"]
    assert await _run_rows(text) == [(run_id, "ok", queue_id, True)]
    assert len(_posts(start)) == 1


async def _running_job(payload: dict, kind: str = "send_mass_message", status: str = "running") -> int:
    async with get_session() as s:
        job = ScheduledJob(account_id=A, kind=kind, payload_json=json.dumps(payload),
                           run_at=datetime.utcnow(), status=status)
        s.add(job)
        await s.flush()
        return job.id


async def _job_rows(*ids: int) -> list[tuple]:
    async with get_session() as s:
        return [((j := await s.get(ScheduledJob, i)).status, j.last_error) for i in ids]


async def _crashed_send(job: int, payload: dict, kind: str = "send_mass_message") -> int:
    from automations import mass_premade
    from automations import send_mass_message as automation
    from job_queue import _current_job_id, _open_run

    run_id = await _open_run(A, kind)
    send = automation._run if kind == "send_mass_message" else mass_premade.run
    token = _current_job_id.set(job)
    try:
        with _crash_after_post():
            await send(A, payload, run_id=run_id)
    except RuntimeError:
        pass
    finally:
        _current_job_id.reset(token)
    return run_id


async def _automation_run(run_id: int) -> tuple:
    async with get_session() as s:
        run = await s.get(AutomationRun, run_id)
        return run.status, run.error_text


async def case_boot_completes_only_the_job_that_bound_the_ok_run_and_closes_its_run_ok():
    from automations import send_mass_message as automation

    key = _list(FAN)
    text = "healed job not parked"
    payload = {**_listed(key, text=text), "send_anchor": "healed-job-r6"}
    mine, other = await _running_job(payload), await _running_job({**payload, "text": "same anchor, other words"})
    start = len(FAKE.requests)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        run_id = await _crashed_send(mine, payload)
        _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
        await ax._reconcile_orphans()
        assert [st for _i, st, _q, _s in await _run_rows(text)] == ["ok"]
        assert await _job_rows(mine, other) == [("done", None), ("error", ax.run_decide.ORPHAN_REASON)]
        assert await _automation_run(run_id) == ("ok", None)
        assert (await automation._run(A, payload, run_id=0))["replayed"]
    assert len(_posts(start)) == 1


async def case_a_ready_made_mass_completes_on_the_send_paths_kind_whatever_its_outer_payload_says():
    key = _list(FAN)
    text = "premade landed"
    payload = {"messages": [_listed(key, text=text)], "automation_kind": "send_mass_message",
               "send_anchor": "premade-kind-r6"}
    job = await _running_job(payload, "mass_premade")
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        await _crashed_send(job, payload, "mass_premade")
        _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
        await ax._reconcile_orphans()
    assert [st for _i, st, _q, _s in await _run_rows(text)] == ["ok"]
    assert await _job_rows(job) == [("done", None)]


async def case_a_ready_made_mass_with_drip_steps_left_parks_as_on_main():
    key = _list(FAN)
    text = "premade with a drip"
    payload = {"messages": [_listed(key, text=text), _listed(key, text="the next drip step")],
               "send_anchor": "premade-drip-r6"}
    job = await _running_job(payload, "mass_premade")
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        await _crashed_send(job, payload, "mass_premade")
        _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
        await ax._reconcile_orphans()
    assert [st for _i, st, _q, _s in await _run_rows(text)] == ["ok"]
    assert await _job_rows(job) == [("error", ax.run_decide.ORPHAN_REASON)]


async def case_a_pending_job_whose_bound_run_is_ok_is_claimed_then_completed_by_the_next_restart():
    from job_queue import _claim_due_job

    key = _list(FAN)
    text = "healed then restarted again"
    payload = {**_listed(key, text=text), "send_anchor": "second-restart-r6"}
    job = await _running_job(payload)
    start = len(FAKE.requests)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        await _crashed_send(job, payload)
        async with get_session() as s:
            await s.execute(update(ScheduledJob).where(ScheduledJob.id == job).values(status="pending"))
        _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
        await ax._reconcile_orphans()
        assert [st for _i, st, _q, _s in await _run_rows(text)] == ["ok"]
        assert (await _claim_due_job(A, "send_mass_message")).id == job
        await ax._reconcile_orphans()
        assert await _job_rows(job) == [("done", None)]
    assert len(_posts(start)) == 1


async def _unlinked_stranded(text: str, anchor: str) -> dict:
    from automations import send_mass_message as automation

    key = _list(FAN)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        first = await automation._run(A, {**_listed(key, text=text), "send_anchor": anchor}, run_id=0)
    async with get_session() as s:
        await s.execute(update(MassRun).where(MassRun.id == first["mass_run_id"]).values(
            status="interrupted", queue_id=None, sent_at=None))
    with sqlite3.connect(_harness.DB_PATH) as db:
        db.execute("UPDATE send_ops SET mass_run_id=NULL WHERE account=? AND upstream_id=?",
                   (A, str(first["queue_id"])))
    _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
    return {**first, "key": key}


async def case_a_sent_receipt_with_no_run_id_never_heals_a_stranded_run_at_boot():
    text = "unlinked receipt at boot"
    first = await _unlinked_stranded(text, "unlinked-boot-r5")
    await ax._reconcile_orphans()
    assert await _run_rows(text) == [(first["mass_run_id"], "interrupted", None, False)]
    with sqlite3.connect(_harness.DB_PATH) as db:
        assert db.execute("SELECT mass_run_id FROM send_ops WHERE account=? AND upstream_id=?",
                          (A, str(first["queue_id"]))).fetchall() == [(None,)]


async def case_a_lost_wire_receipt_stays_uncertain_and_is_never_reposted():
    from automations import send_mass_message as automation

    key = _list(FAN)
    text = "lost receipt"
    payload = {**_listed(key, text=text), "send_anchor": "lost-receipt-r3"}
    start = len(FAKE.requests)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)), \
            patch.object(send_ops.Claim, "done", lambda *_a: None):
        with _crash_after_post():
            try:
                await automation._run(A, payload, run_id=0)
            except RuntimeError:
                pass
    _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
    await ax._reconcile_orphans()
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(key, FAN)):
        assert (await automation._run(A, payload, run_id=0)) == {"status": "skipped", "reason": "fan_held"}
    assert [(st, q) for _i, st, q, _s in await _run_rows(text)] == [("interrupted", None)]
    assert len(_posts(start)) == 1
    [held] = send_ops.uncertain(A, mass_only=True)
    assert send_ops.resolve(A, held["op_id"], True, "test")


async def case_a_replayed_receipt_with_no_run_id_leaves_the_stranded_run_alone_and_never_posts():
    from automations import send_mass_message as automation

    text = "unlinked receipt replay"
    first = await _unlinked_stranded(text, "unlinked-replay-r5")
    start = len(FAKE.requests)
    payload = {**_listed(first["key"], text=text), "send_anchor": "unlinked-replay-r5"}
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, _grant(first["key"], FAN)):
        assert (await automation._run(A, payload, run_id=0))["replayed"]
    assert _posts(start) == []
    assert await _run_rows(text) == [(first["mass_run_id"], "interrupted", None, False)]


async def case_a_mass_unsend_flips_only_copies_with_a_matching_queue_id():
    first, second = _list(FAN), _list(FAN)
    sends = _env(_grant(first, FAN)["PLATFORM_LIVE_CHECK"], _grant(second, FAN)["PLATFORM_LIVE_CHECK"])
    q1, run1, m1 = await _sent(first, "same words", sends)
    q2, _run2, m2 = await _sent(second, "same words", sends)
    async with get_session() as s:
        at = (await s.get(MassRun, run1)).sent_at
    copy = await _thread_row(FAN, 1, "BROADCAST", "same words", at + timedelta(seconds=1), queue_id=q1)
    ambiguous = await _thread_row(FAN2, 9, "BROADCAST", "same words", at + timedelta(seconds=2))
    dm = await _thread_row(FAN2, 2, "SINGLE_RECIPIENT", "same words", at + timedelta(minutes=2))
    ours = await _thread_row(FAN2, 3, None, "same words", at + timedelta(minutes=3), automation_kind="autoreply")
    with patch.dict(os.environ, _env(_unsend_grant(first))):
        r = _http.delete(f"/api/of/v2/messages/queue/{q1}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert await _gone(copy, dm, ours, ambiguous) == [True, False, False, False]

    late = await _thread_row(FAN, 4, "BROADCAST", "same words", at + timedelta(minutes=4), queue_id=q1)
    late_dm = await _thread_row(FAN2, 5, "SINGLE_RECIPIENT", "same words", at + timedelta(minutes=5))
    later = await _thread_row(FAN, 6, "BROADCAST", "same words", datetime.utcnow(), queue_id=q2)
    start = len(FAKE.requests)
    status, stats = await _run_kind("unsend_messages", {"targets": [{"queue_id": q2}]}, _env(_unsend_grant(second)))
    assert (status, stats.get("unsent"), stats.get("copies_flipped")) == ("ok", 1, 2), stats
    assert [(w["method"], w["path"]) for w in _writes(start)] == [("DELETE", f"{MASS_PATH}/{m2}")]
    assert await _gone(copy, dm, ours, late, late_dm, later) == [True, False, False, True, False, True]
    assert not {m1, m2} & set(FAKE.mass_recipients)


_KINDS = (("BROADCAST", True), ("GHOST_PROMOTION", True), ("SINGLE_RECIPIENT", False), ("CHAT_TEXT_REPLY", False),
          ("TIP", False), ("VOICE_CALL", False), ("AUTOMATED_NEW_SUBSCRIBER", False), ("MYSTERY", None), (None, None))


async def case_a_malformed_fanvue_type_carries_no_marker():
    from fanvue_chats import from_queue
    assert [from_queue(k) for k in ([], {}, ["BROADCAST"], {"BROADCAST": 1}, 7, 1.5, True)] == [None] * 7


async def case_only_listed_dm_types_carry_the_dm_marker_and_ambiguous_types_stay_visible():
    from fanvue_chats import from_queue
    assert [from_queue(k) for k, _ in _KINDS] == [want for _, want in _KINDS]
    key = _list(FAN)
    q, run, _m = await _sent(key, "ghost words", _grant(key, FAN))
    async with get_session() as s:
        at = (await s.get(MassRun, run)).sent_at
    rows, flips = [], []
    for n, (kind, want) in enumerate(_KINDS[1:-1], start=10):
        head_id = await _thread_row(FAN, n, kind, "ghost words", at + timedelta(seconds=n))
        raw = json.loads(await _row_raw(head_id))
        assert raw.get("isFromQueue", "absent") == ("absent" if want is None else want), (kind, raw)
        rows.append(head_id)
        flips.append(want is True)
    outsider = await _thread_row(FAN2, 30, "BROADCAST", "ghost words", at + timedelta(seconds=30))
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        r = _http.delete(f"/api/of/v2/messages/queue/{q}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert await _gone(*rows) == flips, list(zip(_KINDS[1:-1], await _gone(*rows)))
    assert await _gone(outsider) == [False]


async def case_a_media_only_copy_matches_by_its_recorded_media_and_only_for_a_recipient():
    key, media, other = _list(FAN), _media(), _media()
    status, out = _post(_route(key, text="", media_files=[_alias("media", media)]), _grant(key, FAN), "op-media-only")
    assert status == 200 and out["success"] is True, out
    q = int(out["id"])
    async with get_session() as s:
        at = (await s.execute(select(MassRun.sent_at).where(MassRun.account_id == A, MassRun.queue_id == q))).scalar()
    ids = lambda m: json.dumps([int(_alias("media", m))])
    copy = await _thread_row(FAN, 40, "BROADCAST", "", at + timedelta(seconds=1), media_ids=ids(media))
    outsider = await _thread_row(FAN2, 41, "BROADCAST", "", at + timedelta(seconds=2), media_ids=ids(media))
    stranger = await _thread_row(FAN, 42, "BROADCAST", "", at + timedelta(seconds=3), media_ids=ids(other))
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        r = _http.delete(f"/api/of/v2/messages/queue/{q}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert await _gone(copy, outsider, stranger) == [True, False, False]


async def case_two_nearby_media_only_blasts_with_the_same_media_leave_a_copy_visible_and_unlinked():
    import fanvue_revenue

    key, media = _list(FAN), _media()
    queues = []
    for n in range(2):
        status, out = _post(_route(key, text="", media_files=[_alias("media", media)]), _grant(key, FAN),
                            f"op-media-twin-{n}")
        assert status == 200 and out["success"] is True, out
        queues.append(int(out["id"]))
    async with get_session() as s:
        at = (await s.execute(select(MassRun.sent_at).where(MassRun.account_id == A,
                                                            MassRun.queue_id == queues[0]))).scalar()
    copy = await _thread_row(FAN, 43, "BROADCAST", "", at + timedelta(seconds=1),
                             media_ids=json.dumps([int(_alias("media", media))]))
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        r = _http.delete(f"/api/of/v2/messages/queue/{queues[0]}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert await _gone(copy) == [False]
    async with get_session() as s:
        assert await fanvue_revenue._mass_copy(s, A, copy[0], queues[1], datetime.utcnow()) is None


async def case_a_same_words_blast_whose_run_is_not_stamped_yet_still_leaves_the_copy_visible():
    import fanvue_revenue

    key, text = _list(FAN), "unstamped twin words"
    queues = []
    for n in range(2):
        status, out = _post(_route(key, text=text), _grant(key, FAN), f"op-unstamped-twin-{n}")
        assert status == 200 and out["success"] is True, out
        queues.append(int(out["id"]))
    unstamped = (MassRun.account_id == A, MassRun.queue_id == queues[1])
    async with get_session() as s:
        at = (await s.execute(select(MassRun.sent_at).where(MassRun.account_id == A,
                                                            MassRun.queue_id == queues[0]))).scalar()
        second = (await s.execute(select(MassRun.id).where(*unstamped))).scalar()
        await s.execute(update(MassRun).where(*unstamped).values(status="running", queue_id=None, sent_at=None,
                                                                 body=None))
    copy = await _thread_row(FAN, 44, "BROADCAST", text, at + timedelta(seconds=1))
    try:
        async with get_session() as s:
            assert await fanvue_revenue._mass_copy(s, A, copy[0], queues[0], at + timedelta(minutes=1)) is None
        with patch.dict(os.environ, _env(_unsend_grant(key))):
            r = _http.delete(f"/api/of/v2/messages/queue/{queues[0]}", headers={"X-Account-Id": A})
        assert (r.status_code, r.json()) == (200, {"success": True}), r.text
        assert await _gone(copy) == [False]
    finally:
        async with get_session() as s:
            await s.execute(update(MassRun).where(MassRun.id == second).values(status="failed"))


async def case_a_claimless_interrupted_run_nearby_never_vetoes_the_unique_copy():
    import fanvue_revenue

    key, text = _list(FAN), "claimless twin words"
    queues = []
    for n in range(2):
        status, out = _post(_route(key, text=text), _grant(key, FAN), f"op-claimless-twin-{n}")
        assert status == 200 and out["success"] is True, out
        queues.append(int(out["id"]))
    dead = (MassRun.account_id == A, MassRun.queue_id == queues[1])
    async with get_session() as s:
        at = (await s.execute(select(MassRun.sent_at).where(MassRun.account_id == A,
                                                            MassRun.queue_id == queues[0]))).scalar()
        second = (await s.execute(select(MassRun.id).where(*dead))).scalar()
        await s.execute(update(MassRun).where(*dead).values(status="interrupted", queue_id=None, sent_at=None,
                                                            body=None, started_at=at))
    copy = await _thread_row(FAN, 45, "BROADCAST", text, at + timedelta(seconds=1))
    try:
        async with get_session() as s:
            found = await fanvue_revenue._mass_copy(s, A, copy[0], queues[0], at + timedelta(minutes=1))
        assert found is not None and found.message_id == copy[1], found
        with patch.dict(os.environ, _env(_unsend_grant(key))):
            r = _http.delete(f"/api/of/v2/messages/queue/{queues[0]}", headers={"X-Account-Id": A})
        assert (r.status_code, r.json()) == (200, {"success": True}), r.text
        assert await _gone(copy) == [True]
    finally:
        async with get_session() as s:
            await s.execute(update(MassRun).where(MassRun.id == second).values(status="failed"))


async def _row_raw(row: tuple[int, int]) -> str:
    async with get_session() as s:
        return (await s.get(Message, (A, *row))).raw_json


async def case_a_unique_broadcast_poll_copy_is_hidden_but_a_matching_dm_stays_visible():
    key = _list(FAN)
    q, run, _m = await _sent(key, "poll words", _grant(key, FAN))
    async with get_session() as s:
        at = (await s.get(MassRun, run)).sent_at
    for n, fan, kind in ((1, FAN, "BROADCAST"), (2, FAN2, "SINGLE_RECIPIENT")):
        FAKE.add_message(A, fan, f"00000000-0000-4000-8000-0098{n:08x}",
                         at.replace(tzinfo=timezone.utc) + timedelta(minutes=n),
                         from_creator=True, text="poll words", type=kind)
    fans = [int(_alias("fan", f)) for f in (FAN, FAN2)]
    heads = {c["withUser"]["id"]: c for c in fanvue_backend.get_client(A).list_chats(limit=50)["list"]}
    heads = [heads[f] for f in fans]
    assert await messages.reconcile_chats_from_of(A, heads, None) >= 0
    rows = [(c["withUser"]["id"], c["lastMessage"]["id"]) for c in heads]
    async with get_session() as s:
        frames = [json.loads((await s.get(Message, (A, f, m))).raw_json) for f, m in rows]
    assert frames == [{"isFromQueue": True}, {"isFromQueue": False}], frames
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        r = _http.delete(f"/api/of/v2/messages/queue/{q}", headers={"X-Account-Id": A})
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert await _gone(*rows) == [True, False]


async def case_a_lifted_unsend_still_goes_through_the_shim_and_flips_only_the_queues_run():
    mine, other, routed = _list(FAN), _list(FAN2), _list(FAN)
    sends = _env(*(_grant(k, f)["PLATFORM_LIVE_CHECK"] for k, f in ((mine, FAN), (other, FAN2), (routed, FAN))))
    q_mine, run_mine, m_mine = await _sent(mine, "hey lifted mine", sends)
    _q_other, run_other, m_other = await _sent(other, "hey lifted other", sends)
    q_route, run_route, m_route = await _sent(routed, "hey lifted route", sends)
    await _copies(run_mine, run_other, run_route)
    start = len(FAKE.requests)
    with patch.object(fanvue_backend.Shim, "unsend_mass_message", fanvue_backend.Shim.unsend_mass_message.__wrapped__):
        assert classify(fanvue_backend.Shim, "unsend_mass_message") == ("built", None)
        status, stats = await _run_kind("unsend_messages", {"targets": [{"queue_id": q_mine,
                                                                        "mass_run_id": run_other}]}, _env())
        with patch.dict(os.environ, _env()):
            r = _http.delete(f"/api/of/v2/messages/queue/{q_route}", headers={"X-Account-Id": A})
    assert (status, stats.get("unsent"), stats.get("rows_flipped")) == ("ok", 1, 1), stats
    assert (r.status_code, r.json()) == (200, {"success": True}), r.text
    assert [(w["method"], w["path"]) for w in _writes(start)] == [("DELETE", f"{MASS_PATH}/{m_mine}"),
                                                                  ("DELETE", f"{MASS_PATH}/{m_route}")]
    assert await _unsent(run_mine, run_other, run_route) == {run_mine: {True}, run_other: {False},
                                                             run_route: {True}}
    assert m_other in FAKE.mass_recipients and not {m_mine, m_route} & set(FAKE.mass_recipients)


async def case_a_send_record_of_the_wrong_shape_or_with_an_unsettled_twin_refuses_without_a_delete():
    import send_ops

    key = _list(FAN)
    q, run, mass = await _sent(key, "hey shapes", _grant(key, FAN))
    where = "account = ? AND upstream_id = ?"
    with contextlib.closing(send_ops._connect()) as db:
        result, filt = db.execute(f"SELECT result, (SELECT audience_filter FROM mass_runs WHERE id = ?) FROM send_ops"
                                  f" WHERE {where}", (run, A, str(q))).fetchone()
        cols = [c[1] for c in db.execute("PRAGMA table_info(send_ops)")]
    sent, lists = json.loads(result), json.loads(filt)
    start = len(FAKE.requests)
    for field, bad in [("recipients", {_alias("fan", FAN): False}), ("recipients", [int(_alias("fan", FAN))]),
                       ("recipients", [True]), ("recipients", [_alias("fan", FAN), 7]), ("recipients", "1"),
                       ("user_lists", {"0": _alias("list", key)}), ("user_lists", _alias("list", key)),
                       ("user_lists", [True]), ("user_lists", [f"x{_alias('list', key)}"])]:
        with contextlib.closing(send_ops._connect()) as db:
            if field == "recipients":
                db.execute(f"UPDATE send_ops SET result = ? WHERE {where}", (json.dumps({**sent, field: bad}), A, str(q)))
            else:
                db.execute("UPDATE mass_runs SET audience_filter = ? WHERE id = ?",
                           (json.dumps({**lists, field: bad}), run))
        assert send_ops.sent_mass_audience(A, q) is None, (field, bad)
        assert _refused(q, _env(_unsend_grant(key))) == _UNSEND, (field, bad)
        with contextlib.closing(send_ops._connect()) as db:
            db.execute(f"UPDATE send_ops SET result = ? WHERE {where}", (result, A, str(q)))
            db.execute("UPDATE mass_runs SET audience_filter = ? WHERE id = ?", (filt, run))
    copy = ", ".join(cols)
    twin = ", ".join({"op_id": "op_id || '-twin'", "state": "?", "result": "?"}.get(c, c) for c in cols)
    for state, twin_result in (("uncertain", result), ("resolved_sent", json.dumps({**sent, "recipients": []}))):
        with contextlib.closing(send_ops._connect()) as db:
            db.execute(f"INSERT INTO send_ops ({copy}) SELECT {twin} FROM send_ops WHERE {where}",
                       (state, twin_result, A, str(q)))
        assert send_ops.sent_mass_audience(A, q) is None, state
        assert _refused(q, _env(_unsend_grant(key))) == _UNSEND, state
        with contextlib.closing(send_ops._connect()) as db:
            db.execute(f"DELETE FROM send_ops WHERE op_id LIKE '%-twin' AND {where}", (A, str(q)))
    assert FAKE.requests[start:] == [] and mass in FAKE.mass_recipients
    assert send_ops.sent_mass_audience(A, q) == (_alias("list", key), frozenset({_alias("fan", FAN)}))
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        assert fanvue_backend.get_client(A).unsend_mass_message(q) == {"success": True}
    assert mass not in FAKE.mass_recipients


async def case_a_lost_response_reclaimed_after_the_list_changed_leaves_no_unsend_proof():
    import requests
    import send_ops

    changed, same, unpinned = _list(FAN), _list(FAN), _list(FAN)
    env = _env(*(_grant(k, f)["PLATFORM_LIVE_CHECK"] for k in (changed, same, unpinned) for f in (FAN, FAN2)))
    sent: dict[str, tuple[int, str]] = {}
    for key in (changed, same, unpinned):
        text = f"hey lost {key}"
        FAKE.fail(requests.exceptions.ReadTimeout("read timed out"), path=MASS_PATH, after=True)
        assert _post(_route(key, text=text), env, f"op-lost-{key}")[1]["op_state"] == "uncertain"
        op = _ledger()[-1][0]
        mass = FAKE.creators[A].masses[-1]["uuid"]
        send_ops.resolve(A, op, False, "test")
        mass_queue_api._send_keys.clear()
        if key == changed:
            FAKE.creators[A].custom_lists[key]["members"][:] = [FAN2]
        if key == unpinned:
            with contextlib.closing(send_ops._connect()) as db:
                db.execute("DELETE FROM mass_send_proofs WHERE account = ? AND op_id = ?", (A, op))
        status, out = _post(_route(key, text=text), env, f"op-lost-{key}")
        assert status == 200 and out["success"] is True and dict(_ledger())[op] == "sent", (key, status, out)
        assert FAKE.creators[A].masses[-1]["uuid"] == mass and FAKE.mass_recipients[mass] == [FAN]
        sent[key] = int(out["id"]), mass
    start = len(FAKE.requests)
    for key, fan in ((changed, FAN2), (changed, FAN), (unpinned, FAN)):
        q, mass = sent[key]
        assert send_ops.sent_mass_audience(A, q) is None, key
        assert _refused(q, _env(_unsend_grant(key, fan))) == _UNSEND, (key, fan)
        assert mass in FAKE.mass_recipients
    assert FAKE.requests[start:] == [], FAKE.requests[start:]
    q, mass = sent[same]
    with patch.dict(os.environ, _env(_unsend_grant(same))):
        assert fanvue_backend.get_client(A).unsend_mass_message(q) == {"success": True}
    assert [(w["method"], w["path"]) for w in _writes(start)] == [("DELETE", f"{MASS_PATH}/{mass}")]


async def case_a_pin_write_that_fails_refuses_the_mass_before_any_post():
    import sqlite3

    import send_ops

    key = _list(FAN)
    start, ledger = len(FAKE.requests), len(_ledger())

    def broken(*_a: object, **_k: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    with patch.object(send_ops, "pin_mass_proof", broken):
        status, out = _post(_route(key, text="hey pin fails"), _grant(key, FAN), "op-pin-fails")
    assert status != 200 or out.get("success") is not True, (status, out)
    assert [w for w in _writes(start) if w["path"] == MASS_PATH] == [], _writes(start)
    assert [st for _op, st in _ledger()[ledger:]] in ([], ["refused"]), _ledger()[ledger:]


async def case_a_mass_without_our_send_record_refuses_before_any_read():
    key = _list(FAN)
    env = _env(_grant(key, FAN)["PLATFORM_LIVE_CHECK"], _unsend_grant(key))
    for queue_id in (fanvue_ids.to_alias(A, "mass", _uuid_mass()), 987654321):
        start = len(FAKE.requests)
        with patch.dict(os.environ, env):
            try:
                fanvue_backend.get_client(A).unsend_mass_message(queue_id)
            except LiveCheckRefused as e:
                assert e.reason == _UNSEND, e
            else:
                raise AssertionError(f"unsend ran without a send record for {queue_id}")
        assert FAKE.requests[start:] == [], FAKE.requests[start:]
        status, stats = await _run_kind("unsend_messages", {"targets": [{"queue_id": queue_id}]}, env)
        assert (status, stats.get("reason")) == ("skipped", _UNSEND), stats
        assert FAKE.requests[start:] == [], FAKE.requests[start:]


def _refused(queue_id: int, env: dict) -> str:
    with patch.dict(os.environ, env):
        try:
            fanvue_backend.get_client(A).unsend_mass_message(queue_id)
        except LiveCheckRefused as e:
            return e.reason
    raise AssertionError(f"unsend ran for {queue_id}")


async def case_an_unsettled_split_malformed_or_fanless_send_record_refuses_without_a_delete():
    import send_ops

    keys = [_list(FAN) for _ in range(4)]
    sends = _env(*(_grant(k, FAN)["PLATFORM_LIVE_CHECK"] for k in keys))
    (q_state, _, m_state), (q_split, run_split, m_split), (q_bad, run_bad, m_bad), (q_fanless, _, m_fanless) = [
        await _sent(k, f"hey record {i}", sends) for i, k in enumerate(keys)]
    with contextlib.closing(send_ops._connect()) as db:
        db.execute("UPDATE send_ops SET state = 'uncertain' WHERE account = ? AND upstream_id = ?", (A, str(q_state)))
        db.execute("UPDATE mass_runs SET audience_filter = '{' WHERE id = ?", (run_bad,))
        db.execute("UPDATE send_ops SET result = json_remove(result, '$.recipients') WHERE account = ?"
                   " AND upstream_id = ?", (A, str(q_fanless)))
    async with get_session() as s:
        split = await s.get(MassRun, run_split)
        s.add(MassRun(account_id=A, queue_id=split.queue_id, audience_filter=json.dumps(
            {"user_lists": [_alias("list", keys[0])]})))
        await s.commit()
    start = len(FAKE.requests)
    for q, k in zip((q_state, q_split, q_bad, q_fanless), keys):
        assert _refused(q, _env(_unsend_grant(k))) == _UNSEND, q
        assert FAKE.requests[start:] == [], FAKE.requests[start:]
    assert {m_state, m_split, m_bad, m_fanless} <= set(FAKE.mass_recipients)
    with contextlib.closing(send_ops._connect()) as db:
        db.execute("UPDATE send_ops SET state = 'sent' WHERE account = ? AND upstream_id = ?", (A, str(q_state)))


async def case_unsend_checks_the_fans_our_send_reached_never_the_lists_members_now():
    key = _list(FAN)
    q, _run_id, mass = await _sent(key, "hey bound", _grant(key, FAN))
    FAKE.creators[A].custom_lists[key]["members"][:] = [FAN2]
    start = len(FAKE.requests)
    assert _refused(q, _env(_unsend_grant(key, FAN2))) == _UNSEND
    assert FAKE.requests[start:] == [] and mass in FAKE.mass_recipients
    FAKE.fail(429, {"message": "slow down"}, path=f"{MASS_PATH}/{mass}", headers={"Retry-After": "1"})
    real = FAKE.handle

    def handle(method, url, **kw):
        answer = real(method, url, **kw)
        if method == "DELETE":
            os.environ["PLATFORM_LIVE_CHECK"] = ""
        return answer
    with patch.object(FAKE, "handle", handle):
        assert _refused(q, _env(_unsend_grant(key))) == _UNSEND
    assert [(r["method"], r["path"]) for r in _writes(start)] == [("DELETE", f"{MASS_PATH}/{mass}")]
    assert mass in FAKE.mass_recipients
    with patch.dict(os.environ, _env(_unsend_grant(key))):
        assert fanvue_backend.get_client(A).unsend_mass_message(q) == {"success": True}
    assert mass not in FAKE.mass_recipients


def _uuid_mass() -> str:
    from fake_fanvue import _uuid

    return _uuid(0xE, 0x4545)


async def case_mass_premade_stays_refused_on_fanvue_even_with_every_send_and_unsend_grant():
    key, media = _list(FAN), _media()
    spec = {"text": "hey premade", "user_lists": [_alias("list", key)], "price": 5,
            "media_files": [_alias("media", media)], "unsend_after_hours": 4}
    start, ledger = len(FAKE.requests), len(_ledger())
    for env in (_env(_grant(key, FAN)["PLATFORM_LIVE_CHECK"], _unsend_grant(key)),
                _env(_unsend_grant(_list(FAN2), FAN2)), _env()):
        status, stats = await _run_kind("mass_premade", {"messages": [spec]}, env)
        assert (status, stats.get("reason")) == ("skipped", "not_built:unproven_kind"), (status, stats)
    assert FAKE.requests[start:] == [] and len(_ledger()) == ledger


if __name__ == "__main__":
    _harness.run()
