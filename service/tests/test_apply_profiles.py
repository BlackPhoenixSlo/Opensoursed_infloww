#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select  # noqa: E402

import automation_executor as ax  # noqa: E402,F401 — registers scrape_chats + plugin loader
from automation_executor import run_once  # noqa: E402
import fans as fans_api  # noqa: E402 — serializer under test for UI visibility
from db.engine import get_session  # noqa: E402
from fanvue_client import FanvueAuthDead, FanvueUnavailable, FanvueUnsupported  # noqa: E402
from of_client import OFAPIError, OFDeactivatedError, OFDeniedError  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    AutomationRule,
    AutomationRun,
    Blacklist,
    Fan,
    FanProfile,
    ScheduledJob,
    User,
    UserAccount,
    UserSetting,
)


async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _seed_fan(aid: str, fan_id: int, *, name: str = "Bob", **facts) -> None:
    async with get_session() as s:
        if await s.get(Fan, (aid, fan_id)) is None:
            s.add(Fan(account_id=aid, fan_id=fan_id, of_display_name=name,
                      of_username=name.lower(), **facts))


async def _seed_profile(aid: str, fan_id: int, *, nickname: str | None,
                        q1: str | None = None, tease1: str | None = None,
                        applied_notes: str | None = None,
                        short_bio: str | None = None) -> None:
    async with get_session() as s:
        s.add(FanProfile(
            account_id=aid, fan_id=fan_id, nickname=nickname,
            q1=q1, tease1=tease1, applied_notes=applied_notes, short_bio=short_bio,
        ))


async def case_apply_acceptance():
    aid, fan = "acc_ap_accept", 5001
    await _seed_account(aid)
    await _seed_fan(aid, fan, his_age="31", occupation="Dev", home_city="Toronto",
                    hobbies="gaming", recent_events='["new job"]')
    await _seed_profile(
        aid, fan, nickname="Bob//Toronto//31//Dev",
        q1="What game are you hooked on?", tease1="Bet your setup is insane...",
    )

    res = await run_once(aid, "apply_profiles", payload={})
    assert res["status"] == "ok", res
    assert res["applied"] == 1, res
    assert res["profiles_seen"] == 1, res
    assert res["pushed_to_of"] is False, res

    note = "Recent: new job\nIntr: gaming\nJob: Dev"
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.applied_notes is None and f.applied_notes_at is None, "local-only run never claims the OF note"
        assert f.generated_nickname is None, f.generated_nickname

        prof = await s.get(FanProfile, (aid, fan))
        assert prof.applied_notes == note, prof.applied_notes
        assert prof.notes_applied_successfully is True, prof.notes_applied_successfully
        assert prof.last_applied_at is not None
        assert prof.last_applied_nickname == "Bob/Toronto/31/Dev", prof.last_applied_nickname
        assert prof.last_applied_notes == note, prof.last_applied_notes

        runs = (await s.execute(
            select(AutomationRun).where(AutomationRun.account_id == aid,
                                        AutomationRun.kind == "apply_profiles")
        )).scalars().all()
        assert len(runs) == 1 and runs[0].status == "ok", runs
        stats = json.loads(runs[0].stats_json)
        assert stats["applied"] == 1, stats

        d = fans_api._row_to_dict(f)
        assert d["applied_notes"] is None, d.get("applied_notes")



async def case_cooldown_and_force():
    aid, fan = "acc_ap_cooldown", 6001
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _seed_profile(aid, fan, nickname="Al", q1="Q", tease1="T")

    r1 = await run_once(aid, "apply_profiles", payload={})
    assert r1["applied"] == 1, r1

    r2 = await run_once(aid, "apply_profiles", payload={})
    assert r2["applied"] == 0 and r2["profiles_seen"] == 0, r2

    r3 = await run_once(aid, "apply_profiles", payload={"force_ids": [fan]})
    assert r3["applied"] == 1 and r3["skipped_cooldown"] == 0, r3

    async with get_session() as s:
        prof = await s.get(FanProfile, (aid, fan))
        prof.last_applied_at = datetime.utcnow() - timedelta(hours=25)
        await s.commit()
    r4 = await run_once(aid, "apply_profiles", payload={})
    assert r4["applied"] == 1 and r4["skipped_cooldown"] == 0, r4



async def case_notes_are_facts_not_qtease():
    aid, fan = "acc_ap_facts", 7001
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _seed_profile(aid, fan, nickname="Al", q1="ignored Q", tease1="ignored T")

    await run_once(aid, "apply_profiles", payload={})
    async with get_session() as s:
        f = await s.get(FanProfile, (aid, fan))
        assert (f.applied_notes or "") == "", f"Q/Tease must NOT be used: {f.applied_notes!r}"

    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        f.his_age, f.occupation, f.hobbies = "29", "Nurse", "yoga"
        await s.commit()
    await run_once(aid, "apply_profiles", payload={"force_ids": [fan]})
    async with get_session() as s:
        f = await s.get(FanProfile, (aid, fan))
        note = f.applied_notes or ""
        assert "Intr: yoga" in note and "Job: Nurse" in note, note
        assert "29" not in note, f"age belongs in the nickname, not the note: {note!r}"



async def case_note_order_and_drops():
    aid, fan = "acc_ap_order", 11001
    await _seed_account(aid)
    await _seed_fan(
        aid, fan, name="Garrett", his_age="30", home_city="Delta",
        home_country="Canada", occupation="Dev", hobbies="gaming, hiking",
        relationship_status="single", fetishes="feet",
        recent_events='["new job", "got a puppy"]',
    )
    await _seed_profile(aid, fan, nickname="Garrett/Delta,Canada/30/Dev")

    await run_once(aid, "apply_profiles", payload={})
    async with get_session() as s:
        f = await s.get(FanProfile, (aid, fan))
    note = f.applied_notes or ""
    assert note == (
        "Recent: new job; got a puppy\nIntr: gaming, hiking\nJob: Dev\n"
        "Rel: single\nKinks: feet"
    ), note
    for banned in ("Garrett", "30", "Delta", "Canada", "age", "loc", "spend", "$"):
        assert banned not in note, f"{banned!r} must not be in the note: {note!r}"



async def case_short_bio_and_skip_empties():
    aid, fan = "acc_ap_bio", 12001
    await _seed_account(aid)
    await _seed_fan(aid, fan, hobbies="gaming")
    await _seed_profile(aid, fan, nickname="Al", short_bio="A devoted Toronto fan")

    await run_once(aid, "apply_profiles", payload={})
    async with get_session() as s:
        f = await s.get(FanProfile, (aid, fan))
    note = f.applied_notes or ""
    assert note == "Intr: gaming\nA devoted Toronto fan", note
    for banned in ("Job:", "Rel:", "Kinks:", "Recent:"):
        assert banned not in note, f"empty field {banned!r} must be skipped: {note!r}"



async def case_does_not_overwrite_gen_info_nickname():
    aid, fan = "acc_ap_nick_owner", 10001
    await _seed_account(aid)
    await _seed_fan(aid, fan, his_age="40", occupation="Pilot")
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        f.generated_nickname = "GenInfo/Owned/Nick"
        await s.commit()
    await _seed_profile(aid, fan, nickname="Stale//Different", q1="Q", tease1="T")

    res = await run_once(aid, "apply_profiles", payload={})
    assert res["applied"] == 1, res
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.generated_nickname == "GenInfo/Owned/Nick", f.generated_nickname
        prof = await s.get(FanProfile, (aid, fan))
        assert "Job: Pilot" in (prof.applied_notes or ""), prof.applied_notes
        assert prof.last_applied_nickname == "Stale/Different", prof.last_applied_nickname



async def case_blacklist_skip():
    aid, fan = "acc_ap_black", 8001
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _seed_profile(aid, fan, nickname="Al", q1="Q", tease1="T")
    async with get_session() as s:
        s.add(Blacklist(fan_id=fan, reason="test"))

    res = await run_once(aid, "apply_profiles", payload={})
    assert res["applied"] == 0 and res["profiles_seen"] == 0, res
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.applied_notes is None, "blacklisted fan untouched"



async def case_rule_schedules_apply_profiles():
    aid, fan = "acc_ap_rule", 9001
    await _seed_account(aid)
    await _seed_fan(aid, fan, his_age="22", hobbies="chess")
    await _seed_profile(aid, fan, nickname="Al", q1="Q", tease1="T")
    async with get_session() as s:
        s.add(AutomationRule(
            account_id=aid, name="periodic apply_profiles", kind="apply_profiles",
            trigger_json=json.dumps({"every_seconds": 1}),
            steps_json=json.dumps({}),
            is_enabled=True,
        ))

    n = await ax._materialize_due_rules()
    assert n >= 1, f"rule materialized a job, got {n}"

    await ax._drain_due_jobs_once()
    await ax._join_inflight_runs()
    async with get_session() as s:
        f = await s.get(FanProfile, (aid, fan))
        assert f.applied_notes is not None, "scheduled apply_profiles wrote the note"
        job = (await s.execute(
            select(ScheduledJob).where(ScheduledJob.account_id == aid,
                                       ScheduledJob.kind == "apply_profiles")
        )).scalar_one()
        assert job.status == "done", job.status



class _FakeOF:
    calls: list = []
    down: dict = {}

    @classmethod
    def from_account(cls, account_id):
        return cls()

    def _push(self, what, fan_id, value):
        self.calls.append((what, fan_id, value))
        if isinstance(err := self.down.get((what, fan_id), self.down.get(what)), Exception):
            raise err
        if err:
            raise OFAPIError(f"{err} for push", response=SimpleNamespace(status_code=err))

    def set_fan_custom_name(self, fan_id, name):
        self._push("nick", fan_id, name)

    def set_fan_note(self, fan_id, note):
        self._push("note", fan_id, note)


async def _run_on_fake_of(aid: str, down: dict, **payload) -> dict:
    from automations import apply_profiles as _ap
    _FakeOF.calls, _FakeOF.down = [], down
    orig, _ap.OFClient = _ap.OFClient, _FakeOF
    try:
        return await run_once(aid, "apply_profiles", payload={"push_to_of": True, **payload})
    finally:
        _ap.OFClient = orig


async def case_push_to_of():
    import relay_cache
    aid, fan, other = "acc_ap_push", 11001, 11002
    await _seed_account(aid)
    await _seed_fan(aid, fan, his_age="33", occupation="Pilot")
    await _seed_profile(aid, fan, nickname="Max//NYC")
    relay_cache.invalidate_account(aid)
    relay_cache.put("get_user", aid, (str(fan),), {"id": fan}, ttl_seconds=120.0)
    relay_cache.put("get_user", aid, (str(other),), {"id": other}, ttl_seconds=120.0)

    res = await _run_on_fake_of(aid, {"note": 404})
    assert res["pushed_to_of"] is True, res
    assert res["pushed_nick"] == 1, res
    assert res["pushed_note"] == 0, res
    assert res["errors"] == 0, res
    assert ("nick", fan, "Max/NYC") in _FakeOF.calls, _FakeOF.calls
    assert any(c[0] == "note" for c in _FakeOF.calls), "note push was attempted separately"
    assert relay_cache.peek_fresh("get_user", aid, (str(fan),)) is None
    assert relay_cache.peek_fresh("get_user", aid, (str(other),)) == {"id": other}

    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.custom_nickname == "Max/NYC", f.custom_nickname
        assert (f.notes or "") == "", f"note 404'd → must not mirror locally: {f.notes!r}"
        prof = await s.get(FanProfile, (aid, fan))
        assert prof.notes_applied_successfully is False
        assert prof.last_applied_at is not None and prof.last_applied_notes == "Job: Pilot", prof.last_applied_notes

    res = await _run_on_fake_of(aid, {"note": 404})
    assert res["profiles_seen"] == 0 and _FakeOF.calls == [], (res, _FakeOF.calls)

    async with get_session() as s:
        prof = await s.get(FanProfile, (aid, fan))
        prof.nickname, prof.last_generated_at = "Max/LA", datetime.utcnow()
    res = await _run_on_fake_of(aid, {})
    assert _FakeOF.calls == [("nick", fan, "Max/LA")] and res["pushed_note"] == 0, (res, _FakeOF.calls)
    async with get_session() as s:
        assert (await s.get(FanProfile, (aid, fan))).notes_applied_successfully is False


async def _stamps(aid: str, fan: int) -> tuple:
    async with get_session() as s:
        p = await s.get(FanProfile, (aid, fan))
        return p.last_applied_at is not None, p.last_applied_nickname, p.last_applied_notes, p.notes_applied_successfully


def _pushes(res: dict) -> tuple:
    return res["applied"], res["skipped_cooldown"], res["failed"], res["pushed_nick"], res["pushed_note"]


async def case_a_failed_forced_push_retries_only_the_failed_part():
    aid, fan = "acc_ap_forced_fail", 11002
    await _seed_account(aid)
    await _seed_fan(aid, fan, occupation="Pilot")
    await _seed_profile(aid, fan, nickname="Max")

    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (1, 0, 0, 1, 1), res
    res = await _run_on_fake_of(aid, {"note": 503}, force_ids=[fan])
    assert _pushes(res) == (0, 0, 1, 1, 0) and res["not_reached"] == 0, res
    assert await _stamps(aid, fan) == (True, "Max", None, False)

    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (1, 0, 0, 0, 1) and _FakeOF.calls == [("note", fan, "Job: Pilot")], (res, _FakeOF.calls)
    assert await _stamps(aid, fan) == (True, "Max", "Job: Pilot", True)
    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (0, 0, 0, 0, 0) and res["profiles_seen"] == 0 and _FakeOF.calls == [], res


_REFUSED_ERRORS = [OFAPIError("404", response=SimpleNamespace(status_code=404)),
                   OFAPIError("400", response=SimpleNamespace(status_code=400)),
                   FanvueUnsupported("nickname_length")]
_FAILED_ERRORS = [OFAPIError("429", response=SimpleNamespace(status_code=429)),
                  OFAPIError("401", response=SimpleNamespace(status_code=401)),
                  OFAPIError("503", response=SimpleNamespace(status_code=503)),
                  OFDeniedError("403", response=SimpleNamespace(status_code=403)),
                  TimeoutError("read timed out"), RuntimeError("no status")]


async def case_a_refused_nickname_keeps_the_cooldown_and_any_other_error_stays_due():
    for n, err in enumerate(_REFUSED_ERRORS + _FAILED_ERRORS):
        refused = err in _REFUSED_ERRORS
        aid, fan = f"acc_ap_err_{n}", 11100 + n
        await _seed_account(aid)
        await _seed_fan(aid, fan, occupation="Pilot")
        await _seed_profile(aid, fan, nickname="Max")
        res = await _run_on_fake_of(aid, {"nick": err})
        first = [c[0] for c in _FakeOF.calls]
        if refused:
            assert _pushes(res) == (1, 0, 0, 0, 1) and first == ["nick", "note"] and res["refused"] == 1, (err, res, first)
            assert await _stamps(aid, fan) == (True, "Max", "Job: Pilot", True), err
        else:
            assert _pushes(res) == (0, 0, 1, 0, 0) and first == ["nick"] and res["refused"] == 0, (err, res, first)
            assert await _stamps(aid, fan) == (True, None, None, False), err
        res = await _run_on_fake_of(aid, {})
        want = (0, 0, 0, 0, 0) if refused else (1, 0, 0, 1, 1)
        assert _pushes(res) == want, (err, res)


class _Body:
    def __init__(self, status: int, body: str):
        self.status_code, self.text = status, body

    def json(self):
        return json.loads(self.text)


def case_write_refused_table():
    import fansly_backend
    import fanvue_backend
    import platforms
    fv, fs = fanvue_backend, fansly_backend
    table = [
        (fv.FanvueNotFound("GET", "/v1/chats/{user_uuid}/notes", 404), True),
        (fv.UnknownAlias("7"), True),
        (fv.APIError("PUT", "/v1/chats/{user_uuid}/notes", 422), True),
        (fv.APIError("PUT", "/v1/chats/{user_uuid}/notes", 403), False),
        (fv.FanvueRateLimited("PUT", "/v1/chats/{user_uuid}/notes", 429), False),
        (fv.FanvueUnavailable("PUT", "/v1/chats/{user_uuid}/notes", 503), False),
        (fs.APIError("POST /notes -> 200", _Body(200, '{"success": false}')), True),
        (fs.APIError("POST /notes -> 200", _Body(200, "<html>challenge</html>")), False),
        (fs.APIError("POST /notes -> 404", _Body(404, "{}")), True),
        (fs.APIError("POST /notes -> 401", _Body(401, "{}")), False),
        (OFDeniedError("404", response=SimpleNamespace(status_code=404)), False),
        (OFAPIError("410", response=SimpleNamespace(status_code=410)), True),
    ]
    for exc, want in table:
        assert platforms.write_refused(exc) is want, (exc, want)


async def _run_status(aid: str) -> str:
    async with get_session() as s:
        return (await s.execute(select(AutomationRun.status).where(AutomationRun.account_id == aid)
                                .order_by(AutomationRun.id.desc()).limit(1))).scalar_one()


async def _seed_fans(aid: str, fans) -> None:
    await _seed_account(aid)
    for fan in fans:
        await _seed_fan(aid, fan, occupation="Pilot")
        await _seed_profile(aid, fan, nickname="Max")


def _http(status: int) -> OFAPIError:
    return OFAPIError(str(status), response=SimpleNamespace(status_code=status))


async def case_a_sustained_outage_stops_after_three_failed_fans_and_the_next_run_starts_with_the_rest():
    for n, (down, calls_per_fan) in enumerate((({"nick": _http(503)}, 1), ({"note": _http(503)}, 2),
                                                ({"nick": _http(403)}, 1), ({"nick": TimeoutError("x")}, 1))):
        aid, fans = f"acc_ap_storm_{n}", tuple(11200 + 10 * n + k for k in range(5))
        await _seed_fans(aid, fans)
        await _seed_profile(aid, 11299 - n, nickname=None)
        res = await _run_on_fake_of(aid, down)
        assert len(_FakeOF.calls) == 3 * calls_per_fan, (down, _FakeOF.calls)
        assert (res["failed"], res["not_reached"], res["errors"]) == (3, 2, 0) and res["profiles_seen"] == 3, (down, res)
        assert await _run_status(aid) == "partial"
        assert await _stamps(aid, fans[3]) == await _stamps(aid, fans[4]) == (False, None, None, False)

        res = await _run_on_fake_of(aid, {})
        assert list(dict.fromkeys(c[1] for c in _FakeOF.calls)) == [fans[3], fans[4], *fans[:3]], (down, _FakeOF.calls)
        assert _pushes(res) == (5, 0, 0, 5 - (calls_per_fan - 1) * 3, 5) and res["not_reached"] == 0, (down, res)
        assert await _run_status(aid) == "ok"


async def case_failed_fans_between_successes_never_stop_the_run():
    fans = tuple(range(11401, 11410))
    down = {("nick", 11401): _http(503), ("nick", 11402): TimeoutError("x"), ("nick", 11403): _http(404),
            ("nick", 11404): _http(401), ("note", 11405): OFDeactivatedError("x"), ("nick", 11407): _http(503),
            ("note", 11408): _http(429)}
    aid = "acc_ap_sandwich"
    await _seed_fans(aid, fans)
    res = await _run_on_fake_of(aid, down)
    assert sorted({c[1] for c in _FakeOF.calls}) == list(fans), _FakeOF.calls
    assert (res["failed"], res["refused"], res["not_reached"], res["applied"]) == (6, 1, 0, 3), res
    assert await _run_status(aid) == "partial"


async def case_a_fan_that_always_fails_alone_never_blocks_the_fans_after_it():
    errs = [_http(503), OFDeniedError("403", response=SimpleNamespace(status_code=403)),
            FanvueUnavailable("PUT", "/v1/chats/{user_uuid}/notes", None, "note_moving"),
            FanvueAuthDead("GET", "/v1/chats", 401), RuntimeError("client bug")]
    for n, err in enumerate(errs):
        aid, bad, good = f"acc_ap_fan_only_{n}", 11500 + 2 * n, 11501 + 2 * n
        await _seed_fans(aid, (bad, good))
        res = await _run_on_fake_of(aid, {("note", bad): err})
        assert _pushes(res) == (1, 0, 1, 2, 1) and res["not_reached"] == 0, (err, res)
        assert await _stamps(aid, good) == (True, "Max", "Job: Pilot", True), err
        assert await _run_status(aid) == "partial", err
        res = await _run_on_fake_of(aid, {("note", bad): err})
        assert _pushes(res) == (0, 0, 1, 0, 0) and _FakeOF.calls == [("note", bad, "Job: Pilot")], (err, res)


async def case_empty_and_blacklisted_rows_never_take_a_batch_slot():
    aid, good = "acc_ap_slots", 12999
    await _seed_account(aid)
    async with get_session() as s:
        s.add_all(FanProfile(account_id=aid, fan_id=12000 + k, nickname=None) for k in range(500))
        s.add_all(FanProfile(account_id=aid, fan_id=12500 + k, nickname="Max") for k in range(20))
        s.add_all(Blacklist(fan_id=12500 + k, reason="test") for k in range(20))
        s.add_all(FanProfile(account_id=aid, fan_id=12600 + k, nickname="//") for k in range(50))
    await _seed_fan(aid, good, occupation="Pilot")
    await _seed_profile(aid, good, nickname="Max")
    for limit in (None, 1):
        res = await _run_on_fake_of(aid, {}, **({"limit": limit} if limit else {}))
        assert (res["profiles_seen"], res["skipped_empty"]) == (51, 50), (limit, res)
        assert _FakeOF.calls == [("nick", good, "Max"), ("note", good, "Job: Pilot")], (limit, _FakeOF.calls)
        async with get_session() as s:
            (await s.get(FanProfile, (aid, good))).last_applied_at = None


async def case_a_fan_with_one_empty_part_is_not_reloaded_next_run():
    aid, note_only, nick_only = "acc_ap_one_part", 17001, 17002
    await _seed_account(aid)
    await _seed_fan(aid, note_only, occupation="Pilot")
    await _seed_profile(aid, note_only, nickname=None)
    await _seed_fan(aid, nick_only)
    await _seed_profile(aid, nick_only, nickname="Max")
    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (2, 0, 0, 1, 1), res
    res = await _run_on_fake_of(aid, {})
    assert res["profiles_seen"] == 0 and _FakeOF.calls == [], res


async def case_an_early_stop_hydrates_only_the_fans_it_could_push():
    from automations import apply_profiles as _ap
    aid, due = "acc_ap_cost", tuple(15900 + k for k in range(10))
    await _seed_account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        s.add_all(FanProfile(account_id=aid, fan_id=13000 + k, nickname="Max", last_applied_nickname="Max",
                             last_applied_notes="", last_generated_at=now - timedelta(hours=30),
                             last_applied_at=now - timedelta(hours=23)) for k in range(1500))
        s.add_all(FanProfile(account_id=aid, fan_id=16000 + k, nickname=None) for k in range(400))
        s.add_all(FanProfile(account_id=aid, fan_id=16500 + k, nickname="Max") for k in range(100))
        s.add_all(Blacklist(fan_id=16500 + k, reason="test") for k in range(100))
        s.add_all(FanProfile(account_id=aid, fan_id=f, nickname="Max", last_applied_nickname=None,
                             last_applied_notes="", last_generated_at=now - timedelta(hours=30),
                             last_applied_at=now - timedelta(hours=1)) for f in due)

    hydrated = []

    class _Counted(_ap._Prof):
        def __init__(self, row, fan):
            hydrated.append(int(row.fan_id))
            super().__init__(row, fan)

    orig, _ap._Prof = _ap._Prof, _Counted
    try:
        for limit in (5, None):
            hydrated.clear()
            res = await _run_on_fake_of(aid, {"nick": _http(503)}, **({"limit": limit} if limit else {}))
            assert len(_FakeOF.calls) == 3 and res["failed"] == 3, res
            assert res["not_reached"] == (2 if limit else 7), (limit, res)
            assert len(hydrated) <= (limit or len(due)) + 3 and set(hydrated) <= set(due), (limit, hydrated)
            async with get_session() as s:
                for f in due:
                    (await s.get(FanProfile, (aid, f))).last_applied_at = now - timedelta(hours=1)
    finally:
        _ap._Prof = orig


async def case_an_aborted_forced_run_keeps_the_note_it_never_pushed():
    aid, fan = "acc_ap_abort_keep", 11601
    await _seed_fans(aid, (fan,))
    await _run_on_fake_of(aid, {})
    res = await _run_on_fake_of(aid, {"nick": TimeoutError("read timed out")}, force_ids=[fan])
    assert _FakeOF.calls == [("nick", fan, "Max")] and _pushes(res) == (0, 0, 1, 0, 0), (res, _FakeOF.calls)
    assert await _stamps(aid, fan) == (True, None, "Job: Pilot", True)
    res = await _run_on_fake_of(aid, {})
    assert _FakeOF.calls == [("nick", fan, "Max")] and _pushes(res) == (1, 0, 0, 1, 0), (res, _FakeOF.calls)


async def _with_busy_db(aid: str, down: dict) -> dict:
    from automations import apply_profiles as _ap

    async def _busy(*a, **k):
        raise RuntimeError("database is locked")

    orig, _ap._apply = _ap._apply, _busy
    try:
        return await _run_on_fake_of(aid, down)
    finally:
        _ap._apply = orig


async def case_a_db_error_marks_the_run_partial_and_never_hides_a_failed_push():
    aid = "acc_ap_db_ok"
    await _seed_fans(aid, (11701, 11702))
    res = await _with_busy_db(aid, {})
    assert (res["errors"], res["failed"], res["not_reached"]) == (2, 0, 0) and len(_FakeOF.calls) == 4, res
    assert await _run_status(aid) == "partial"

    aid = "acc_ap_db_busy"
    await _seed_fans(aid, (11711, 11712, 11713, 11714))
    res = await _with_busy_db(aid, {"nick": _http(503)})
    assert (res["errors"], res["failed"], res["not_reached"]) == (3, 3, 1) and len(_FakeOF.calls) == 3, res


async def case_no_client_is_not_an_alarm_and_still_stamps_nothing_due():
    from automations import apply_profiles as _ap
    aid, fans = "acc_ap_no_client", (11301, 11302, 11303, 11304)
    await _seed_fans(aid, fans)

    class _NoSession:
        @classmethod
        def from_account(cls, account_id):
            raise RuntimeError("no session")

    orig, _ap.OFClient = _ap.OFClient, _NoSession
    try:
        res = await run_once(aid, "apply_profiles", payload={"push_to_of": True})
    finally:
        _ap.OFClient = orig
    assert res["pushed_to_of"] is False and res["reason"] == "no_client", res
    assert _pushes(res) == (0, 0, 0, 0, 0) and (res["not_reached"], res["errors"]) == (0, 0), res
    assert await _run_status(aid) == "ok"
    for fan in fans:
        assert await _stamps(aid, fan) == (True, None, None, False), fan
    async with get_session() as s:
        assert (await s.get(Fan, (aid, 11304))).applied_notes is None, "failed push never claims the OF note"
    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (4, 0, 0, 4, 4) and "reason" not in res, res
    async with get_session() as s:
        assert (await s.get(Fan, (aid, 11304))).applied_notes == "Job: Pilot"


async def _age_last_apply(aid: str, fan: int, by: timedelta) -> None:
    async with get_session() as s:
        prof = await s.get(FanProfile, (aid, fan))
        prof.last_applied_at -= by
        prof.last_generated_at -= by


async def case_a_hand_edited_fact_is_pushed_on_the_next_run():
    import auth
    from fans import FanUpdateBody, update_fan
    aid, fan = "acc_ap_hand_edit", 17101

    async def patch(**fields):
        tok = auth._request_user.set(auth.AuthedUser("u-ap", "ap_owner", frozenset({aid})))
        try:
            await update_fan(aid, fan, FanUpdateBody(**fields))
        finally:
            auth._request_user.reset(tok)

    await _seed_account(aid)
    await _seed_fan(aid, fan, occupation="Pilot")
    await _seed_profile(aid, fan, nickname="Max//NYC")
    res = await _run_on_fake_of(aid, {})
    assert _pushes(res) == (1, 0, 0, 1, 1), res
    await _age_last_apply(aid, fan, timedelta(hours=1))

    await patch(home_city="Denver", occupation="Pilot")
    res = await _run_on_fake_of(aid, {})
    assert res["profiles_seen"] == 0 and _FakeOF.calls == [], (res, _FakeOF.calls)

    await patch(occupation="Chef")
    res = await _run_on_fake_of(aid, {})
    assert _FakeOF.calls == [("note", fan, "Job: Chef")] and _pushes(res) == (1, 0, 0, 0, 1), (res, _FakeOF.calls)
    assert await _stamps(aid, fan) == (True, "Max/NYC", "Job: Chef", True)


async def case_every_non_gen_info_fact_writer_makes_the_note_due():
    from automations.full_ai_live import _write_facts
    from automations.welcome_chatter_for_info import _save_extracted_facts
    aid, fan = "acc_ap_fact_writers", 17201
    await _seed_account(aid)
    await _seed_fan(aid, fan, occupation="Pilot")
    await _seed_profile(aid, fan, nickname="Max")

    async def full_ai(updates):
        async with get_session() as s:
            await _write_facts(s, aid, fan, updates)

    for write, fact in ((lambda u: _save_extracted_facts(aid, fan, u), "hobbies"), (full_ai, "fetishes")):
        await _run_on_fake_of(aid, {})
        await _age_last_apply(aid, fan, timedelta(hours=1))
        await write({"real_name": "Sam"})
        assert (await _stamps(aid, fan))[2] is not None, "a fact outside the note keeps the stamp"
        await write({fact: "golf"})
        assert (await _stamps(aid, fan))[2] is None, fact
        res = await _run_on_fake_of(aid, {})
        assert [c[0] for c in _FakeOF.calls] == ["note"] and res["pushed_note"] == 1, (fact, res, _FakeOF.calls)


async def _seed_layout(aid: str, uid: str, layout: str) -> None:
    async with get_session() as s:
        s.add(User(id=uid, username=uid, password="x"))
        await s.flush()
        s.add(UserAccount(user_id=uid, account_id=aid))
        s.add(UserSetting(user_id=uid, tab="messaging", config_json=json.dumps({"default_fan_note": layout})))


async def case_agency_layout_drives_the_pushed_note_and_applied_notes_follows_of():
    aid, fan = "acc_ap_layout", 17301
    await _seed_account(aid)
    await _seed_layout(aid, "u_ap_layout", "Age:\nOthers:\nWork:\nINTR:")
    await _seed_fan(aid, fan, his_age="33", occupation="Pilot", hobbies="golf")
    await _seed_profile(aid, fan, nickname="Max")
    res = await _run_on_fake_of(aid, {})
    assert ("note", fan, "Age: 33\nWork: Pilot\nINTR: golf") in _FakeOF.calls, (res, _FakeOF.calls)
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert f.applied_notes == f.notes == "Age: 33\nWork: Pilot\nINTR: golf", (f.notes, f.applied_notes)


async def case_a_hand_edited_note_is_never_overwritten_even_when_forced():
    import auth
    from fans import FanUpdateBody, update_fan
    aid = "acc_ap_manual"
    await _seed_account(aid)
    rows = ((17401, "my own words", "Job: Pilot", False), (17402, "Recent:\nJob:", None, True),
            (17403, "Job: Pilot", "Job: Pilot", True))
    for fan, notes, applied, _ in rows:
        await _seed_fan(aid, fan, occupation="Chef", notes=notes, applied_notes=applied)
        await _seed_profile(aid, fan, nickname="Max")
    await _run_on_fake_of(aid, {}, force_ids=[f for f, *_ in rows])
    noted = {c[1] for c in _FakeOF.calls if c[0] == "note"}
    assert noted == {f for f, *_, pushed in rows if pushed}, _FakeOF.calls

    tok = auth._request_user.set(auth.AuthedUser("u-ap-m", "ap_owner", frozenset({aid})))
    try:
        await update_fan(aid, 17403, FanUpdateBody(notes="Job: Chef\ntall"))
    finally:
        auth._request_user.reset(tok)
    async with get_session() as s:
        assert (await s.get(Fan, (aid, 17403))).applied_notes is None
    async with get_session() as s:
        f = await s.get(Fan, (aid, 17403))
        f.occupation = "Baker"
    await _run_on_fake_of(aid, {}, force_ids=[17403])
    assert not [c for c in _FakeOF.calls if c[0] == "note"], _FakeOF.calls


async def case_a_crash_after_the_of_push_never_leaves_the_note_looking_hand_edited():
    from automations import apply_profiles as _ap
    aid, fan = "acc_ap_atomic", 17501
    await _seed_account(aid)
    await _seed_fan(aid, fan, occupation="Pilot", notes="Job: Old", applied_notes="Job: Old")
    await _seed_profile(aid, fan, nickname="Max")
    real, opened = _ap.get_session, []

    def _dies_after_one_write():
        opened.append(1)
        if len(opened) > 2:
            raise RuntimeError("process killed")
        return real()

    _ap.get_session = _dies_after_one_write
    try:
        await _run_on_fake_of(aid, {})
    finally:
        _ap.get_session = real
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan))
        assert (f.notes, f.applied_notes) == ("Job: Pilot", "Job: Pilot"), (f.notes, f.applied_notes)
        f.occupation = "Chef"
    await _run_on_fake_of(aid, {}, force_ids=[fan])
    assert ("note", fan, "Job: Chef") in _FakeOF.calls, _FakeOF.calls


_harness.run(
    case_apply_acceptance,
    case_cooldown_and_force,
    case_notes_are_facts_not_qtease,
    case_note_order_and_drops,
    case_short_bio_and_skip_empties,
    case_does_not_overwrite_gen_info_nickname,
    case_blacklist_skip,
    case_rule_schedules_apply_profiles,
    case_push_to_of,
    case_a_failed_forced_push_retries_only_the_failed_part,
    case_a_refused_nickname_keeps_the_cooldown_and_any_other_error_stays_due,
    case_write_refused_table,
    case_a_sustained_outage_stops_after_three_failed_fans_and_the_next_run_starts_with_the_rest,
    case_failed_fans_between_successes_never_stop_the_run,
    case_a_fan_that_always_fails_alone_never_blocks_the_fans_after_it,
    case_empty_and_blacklisted_rows_never_take_a_batch_slot,
    case_a_fan_with_one_empty_part_is_not_reloaded_next_run,
    case_an_early_stop_hydrates_only_the_fans_it_could_push,
    case_an_aborted_forced_run_keeps_the_note_it_never_pushed,
    case_a_db_error_marks_the_run_partial_and_never_hides_a_failed_push,
    case_no_client_is_not_an_alarm_and_still_stamps_nothing_due,
    case_a_hand_edited_fact_is_pushed_on_the_next_run,
    case_every_non_gen_info_fact_writer_makes_the_note_due,
    case_agency_layout_drives_the_pushed_note_and_applied_notes_follows_of,
    case_a_hand_edited_note_is_never_overwritten_even_when_forced,
    case_a_crash_after_the_of_push_never_leaves_the_note_looking_hand_edited,
)
