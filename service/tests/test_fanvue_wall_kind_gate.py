#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select  # noqa: E402

import automation_rules_api as rules_api  # noqa: E402
from automation_executor import _materialize_due_rules  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AutomationRule, ScheduledJob  # noqa: E402

BLOCKED = {("fanvue", "auto_posts"): "platform_lacks:create_post",
           ("fanvue", "auto_stories"): "not_built:post_story_from_url"}
OPEN = [("onlyfans", "auto_posts"), ("onlyfans", "auto_stories"), ("fansly", "auto_posts"), ("fansly", "auto_stories")]
_PLATFORM: dict[str, str] = {}


async def _account(platform: str) -> str:
    aid = f"acc_wall_{platform}_{len(_PLATFORM)}"
    async with get_session() as s:
        s.add(Account(id=aid))
    _PLATFORM[aid] = platform
    return aid


def _on_platforms():
    return patch("accounts.get_platform", lambda a: _PLATFORM.get(a))


async def _refused(call, reason: str) -> None:
    try:
        await call
    except HTTPException as e:
        assert (e.status_code, e.detail) == (501, reason), (reason, e.status_code, e.detail)
        return
    raise AssertionError(f"must refuse with {reason}")


async def _rows(aid: str) -> tuple[list, list]:
    async with get_session() as s:
        rules = (await s.execute(select(AutomationRule).where(AutomationRule.account_id == aid))).scalars().all()
        jobs = (await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == aid))).scalars().all()
    return [(r.kind, r.is_enabled) for r in rules], [j.kind for j in jobs]


async def case_switch_and_create_refuse_blocked_wall_kinds_before_any_write() -> None:
    with _on_platforms():
        for (platform, kind), reason in BLOCKED.items():
            aid = await _account(platform)
            await _refused(rules_api.switch_kind(rules_api.KindSwitch(account_id=aid, kind=kind, enable=True)), reason)
            await _refused(rules_api.create_rule(rules_api.RuleCreate(account_id=aid, kind=kind)), reason)
            await _refused(rules_api.create_rule(rules_api.RuleCreate(account_id=aid, kind=kind, is_enabled=False)), reason)
            assert await _rows(aid) == ([], []), (platform, kind, await _rows(aid))


async def case_patch_enable_run_now_and_one_shot_refuse_a_legacy_off_wall_rule() -> None:
    with _on_platforms():
        for (platform, kind), reason in BLOCKED.items():
            aid = await _account(platform)
            async with get_session() as s:
                off = AutomationRule(account_id=aid, kind=kind, name=kind, trigger_json='{"every_seconds": 3600}',
                                     steps_json="{}", is_enabled=False)
                s.add(off)
                await s.flush()
                rid = off.id
            await _refused(rules_api.update_rule(rid, rules_api.RulePatch(is_enabled=True)), reason)
            await _refused(rules_api.run_now(rid, None), reason)
            await _refused(rules_api.enqueue_one_shot(None, rules_api.EnqueueBody(account_id=aid, kind=kind)), reason)
            assert await _rows(aid) == ([(kind, False)], []), (platform, kind, await _rows(aid))


async def case_sweep_skips_enabled_blocked_wall_rules_before_enqueue() -> None:
    with _on_platforms():
        aids = {pk: await _account(pk[0]) for pk in [*BLOCKED, *OPEN]}
        async with get_session() as s:
            for (_p, kind), aid in aids.items():
                s.add(AutomationRule(account_id=aid, kind=kind, name=kind, trigger_json='{"every_seconds": 3600}',
                                     steps_json="{}", is_enabled=True))
        await _materialize_due_rules()
        for pk, aid in aids.items():
            skipped = pk in BLOCKED or pk == ("fansly", "auto_stories")
            assert (await _rows(aid))[1] == ([] if skipped else [pk[1]]), (pk, await _rows(aid))


async def case_open_wall_kinds_pass_and_unproven_fanvue_kinds_cannot_be_enabled() -> None:
    with _on_platforms():
        for platform, kind in OPEN:
            aid = await _account(platform)
            out = await rules_api.switch_kind(rules_api.KindSwitch(account_id=aid, kind=kind, enable=True))
            assert out["action"] == "created", (platform, kind, out)
            await rules_api.create_rule(rules_api.RuleCreate(account_id=aid, kind=kind, is_enabled=False))
            assert await _rows(aid) == ([(kind, True), (kind, False)], []), (platform, kind, await _rows(aid))
        aid = await _account("fanvue")
        await _refused(rules_api.switch_kind(rules_api.KindSwitch(account_id=aid, kind="gen_info", enable=True)),
                       "not_built:unproven_kind")
        assert await _rows(aid) == ([], [])
        aid = await _account("fansly")
        out = await rules_api.switch_kind(rules_api.KindSwitch(account_id=aid, kind="gen_info", enable=True))
        assert out["action"] == "created"


_harness.run()
