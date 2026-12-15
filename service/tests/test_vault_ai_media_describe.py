#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image
from sqlalchemy import select

import accounts
import llm_client
import server
import vault_ai_media as media
import vault_ai_vision as vision
import vault_describe_jev
import vault_frames
import vault_stills
from _jev_fixtures import photo_jev, video_jev
from _pre_enforcement import seed_pre_enforcement_install
from db.engine import get_session
from db.models import Account, AccountAiConfig, GrokCall, User, UserAccount, VaultItem


AID, OTHER = "scoped-vault", "other-vault"
PLAN = "/admin/vault-ai/ai-media/describe-all/plan"
START = "/admin/vault-ai/ai-media/describe-all"
LEGACY = "/admin/vault-ai/describe-all"
BUDGET = {"key_missing": False, "capped": False, "blocked_reason": None}
LIMITS = {"photo": 3, "video": 1}
MODEL = vision.REFRESH_MODEL


def _item(account, mid, kind="photo", *, description=None, fields=None, custom=False):
    raw = {"listStates": [{"id": 9, "name": "Customs", "hasMedia": True}]} if custom else {}
    return VaultItem(account_id=account, media_id=mid, kind=kind,
                     created_at=datetime(2026, 1, 1) + timedelta(minutes=mid), raw_json=json.dumps(raw),
                     description=description, describe_status="described" if description else None,
                     describe_model=MODEL if description else None, ai_fields_json=json.dumps(fields or {}))


def _reusable():
    jev = photo_jev()
    path, _ = vault_describe_jev.route(kind="photo", fields={"_jev": jev})
    fields = {"_jev": jev, "_describe": vault_describe_jev.meta(path, jev, MODEL)}
    assert vault_describe_jev.reusable(fields, "photo")
    return fields


async def case_seed():
    async with get_session() as s:
        s.add_all([Account(id=AID), Account(id=OTHER), User(id="scope-owner", username="scope-owner", password="testpw")])
    async with get_session() as s:
        s.add_all([UserAccount(user_id="scope-owner", account_id=AID), AccountAiConfig(account_id=AID)])
        s.add_all([_item(AID, 1, description="outside source", fields=_reusable()),
                   _item(AID, 2, fields={"_copied_from": 31}), _item(AID, 3),
                   _item(AID, 30), _item(AID, 31),
                   _item(AID, 32, description="already catalogued", fields={"_copied_from": 31}),
                   _item(AID, 40, "video"), _item(AID, 50, custom=True),
                   _item(OTHER, 30), _item(OTHER, 31), _item(OTHER, 40, "video")])
    await seed_pre_enforcement_install()


@asynccontextmanager
async def _client(keyless=False):
    meta = {a: {"id": a, "nickname": a, "platform": "onlyfans"} for a in (AID, OTHER)}
    with (patch.object(accounts, "get_account", side_effect=meta.get),
          patch.object(vision, "_keyless", AsyncMock(return_value=keyless)),
          patch.dict(media.LIMITS, LIMITS, clear=True),
          patch.object(vision, "_vision_budget", AsyncMock(return_value=BUDGET))):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://testserver") as c:
            r = await c.post("/auth/login", json={"username": "scope-owner", "password": "testpw"})
            assert r.status_code == 200, r.text
            yield c


async def case_plan_and_guards():
    async with _client() as c:
        r = await c.get(PLAN, params={"account_id": AID})
        assert r.status_code == 200, r.text
        p = r.json()
        assert (p["scope"], p["total"], p["undescribed"], p["undescribed_photos"], p["undescribed_videos"]) == (
            "ai_media", 4, 3, 2, 1), p
        assert (await c.get(LEGACY + "/plan", params={"account_id": AID})).json()["total"] == 8
        budget = AsyncMock(return_value=BUDGET)
        with patch.object(vision, "_vision_budget", budget):
            await c.get(PLAN, params={"account_id": AID})
            await c.get(LEGACY + "/plan", params={"account_id": AID})
        assert [a.args[1] for a in budget.await_args_list] == [MODEL, vision.DEFAULT_DESCRIBE_MODEL], budget.await_args_list
        assert vision._vision_providers(MODEL) == ("openrouter",)
        assert (await c.get(PLAN, params={"account_id": OTHER})).status_code == 403
        assert (await c.post(START, json={"account_id": OTHER})).status_code == 403
        for unsupported in [{"target": 100}, {"force": True}, {"restage": True}]:
            assert (await c.post(START, json={"account_id": AID, **unsupported})).status_code == 400
        with patch.object(vision, "_vision_budget", AsyncMock(return_value={**BUDGET, "capped": True})):
            assert (await c.post(START, json={"account_id": AID})).status_code == 429
        with patch.object(accounts, "get_platform", return_value="fansly"):
            get = await c.get(PLAN, params={"account_id": AID})
            post = await c.post(START, json={"account_id": AID})
            for response in (get, post):
                assert response.status_code == 400 and response.json()["detail"]["error"] == "ai_media_requires_onlyfans"


async def _snapshot():
    async with get_session() as s:
        rows = (await s.scalars(select(VaultItem))).all()
        return {(r.account_id, r.media_id): {c.name: getattr(r, c.name) for c in VaultItem.__table__.columns}
                for r in rows}


async def case_run_freezes_membership_and_bounds_reuse():
    before = await _snapshot()
    calls = []
    entered, release = asyncio.Event(), asyncio.Event()

    async def fake_describe(account_id, mid, **_):
        calls.append((account_id, mid))
        entered.set()
        await release.wait()
        async with get_session() as s:
            row = await s.get(VaultItem, (account_id, mid))
            row.description, row.describe_status, row.describe_model = "new description", "described", MODEL
            if row.kind == "photo":
                row.ai_fields_json = json.dumps(_reusable())
        return {"media_id": mid, "ok": True, "status": "described"}

    with tempfile.TemporaryDirectory() as tmp, patch.object(vault_stills, "THUMB_DIR", Path(tmp)):
        for account_id, mid in before:
            thumb = vault_stills.thumb_path(account_id, mid)
            thumb.parent.mkdir(exist_ok=True)
            Image.new("RGB", (32, 32), "blue").save(thumb)
        async with _client() as c:
            with (patch.object(vision, "_describe_and_flag", side_effect=fake_describe),
                  patch.object(media, "ids", wraps=media.ids) as ids):
                r = await c.post(START, json={"account_id": AID, "limit": "all"})
                assert r.status_code == 200, r.text
                try:
                    await asyncio.wait_for(entered.wait(), timeout=8)
                    assert (await c.post(LEGACY, json={"account_id": AID})).status_code == 409
                    async with get_session() as s:
                        s.add(_item(AID, 60))
                finally:
                    release.set()
                async with asyncio.timeout(12):
                    while AID in vision._describe_running:
                        await asyncio.sleep(.02)
                ids.assert_awaited_once_with(AID)
            next_plan = (await c.get(PLAN, params={"account_id": AID})).json()
            assert (next_plan["undescribed_photos"], next_plan["undescribed_videos"]) == (1, 0), next_plan
    after = await _snapshot()
    assert len(calls) == 2 and {account for account, _ in calls} == {AID}, calls
    paid_ids = {mid for _, mid in calls}
    assert 40 in paid_ids and len(paid_ids & {30, 31}) == 1, calls
    for mid in (30, 31, 40):
        assert after[AID, mid]["describe_status"] == "described"
    duplicate = ({30, 31} - paid_ids).pop()
    assert json.loads(after[AID, duplicate]["ai_fields_json"])["_copied_from"] in paid_ids
    assert after[AID, 32]["description"] == "already catalogued"
    assert after[AID, 60]["describe_status"] is None
    for key in before:
        if key[0] == OTHER or key[1] in (1, 2, 3, 50):
            assert before[key] == after[key], f"outside row changed: {key}"


async def case_refresh_includes_old_captions_and_resumes():
    async with get_session() as s:
        for mid in (31, 32):
            row = await s.get(VaultItem, (AID, mid))
            row.describe_model = "glm-5.3-flashx-openrouter"
            row.description = "previous caption"
            row.ai_fields_json = json.dumps(_reusable())
    async with _client() as c:
        plan = (await c.get(PLAN, params={"account_id": AID})).json()
        assert (plan["model"], plan["refresh_photos"], plan["refresh_videos"]) == (MODEL, 3, 0), plan
        calls = []
        async def describe(account_id, mid, **kw):
            assert kw["model"] == "grok-4.7-vision-openrouter"
            calls.append(mid)
            async with get_session() as s:
                row = await s.get(VaultItem, (account_id, mid))
                fields = _reusable()
                fields["_describe"]["requested_model"] = MODEL
                row.describe_model = fields["_describe"]["model"] = "glm-5.3-flashx-openrouter"
                row.describe_status, row.description = "described", "fallback caption"
                row.ai_fields_json = json.dumps(fields)
            return {"ok": True, "media_id": mid}
        with (patch.object(vision.vault_dupes, "reuse_groups", AsyncMock(return_value=[[31, 32]])),
              patch.object(vision, "_describe_and_flag", side_effect=describe)):
            start = await c.post(START, json={"account_id": AID, "refresh_model": True})
            assert start.status_code == 200 and start.json()["model"] == MODEL, start.text
            async with asyncio.timeout(12):
                while AID in vision._describe_running:
                    await asyncio.sleep(.02)
        again = (await c.get(PLAN, params={"account_id": AID})).json()
        assert again["refresh_photos"] == again["refresh_videos"] == 0, again
        assert len(calls) == 2 and 60 in calls, calls
        async with get_session() as s:
            assert all(r == "fallback caption" for r in (await s.scalars(select(VaultItem.description).where(
                VaultItem.account_id == AID, VaultItem.media_id.in_([31, 32])))).all())
        await vision._write_item(AID, 31, describe_status="refused", describe_model="another-model")
        async with get_session() as s:
            row = await s.get(VaultItem, (AID, 31))
            assert (row.describe_status, row.describe_model, row.description) == ("described", "glm-5.3-flashx-openrouter", "fallback caption")


async def case_refresh_price_is_grok_not_the_vault_rate():
    async with _client() as c:
        plan = (await c.get(PLAN, params={"account_id": AID})).json()
        assert plan["cost_measured"] is False and plan["cost_per_item_cents"] == vision._estimate_cents(MODEL, 1), plan
        assert plan["cost_per_item_cents"] > 5 * vision._estimate_cents(vision.DEFAULT_DESCRIBE_MODEL, 1), plan
        assert "cost_measured" not in (await c.get(LEGACY + "/plan", params={"account_id": AID})).json()
        async with get_session() as s:
            s.add_all([GrokCall(purpose="describe_media", account_id=AID, model=m, endpoint="x", prompt_json="{}",
                                cost_cents=cost, called_at=datetime.utcnow())
                       for m, cost, n in ((MODEL, 900, vision.RATE_MIN_ITEMS), (vision.DEFAULT_DESCRIBE_MODEL, 5, 40))
                       for _ in range(n)])
        plan = (await c.get(PLAN, params={"account_id": AID})).json()
        assert plan["cost_measured"] is True and plan["cost_per_item_cents"] == 9.0, plan


async def case_refresh_price_is_the_pressed_slice():
    account = "slice-mix"
    async with get_session() as s:
        s.add(Account(id=account))
    newest_video = _item(account, 1, "video")
    newest_video.created_at = datetime(2026, 6, 1)
    async with get_session() as s:
        s.add_all([newest_video, *(_item(account, mid) for mid in (2, 3, 4))])
    photo, video = vision._estimate_cents(MODEL, 1), vision._estimate_cents(MODEL, vision._frames_for_duration(None))
    with (patch.object(vision, "_assert_describe_access", AsyncMock()), patch.object(vision, "_keyless", AsyncMock(return_value=False)),
          patch.object(vision, "_vision_budget", AsyncMock(return_value=BUDGET)),
          patch.object(media, "ids", AsyncMock(return_value={1, 2, 3, 4}))):
        whole = await vision._describe_all_plan(account, "v2", None, ai_media_only=True)
        with patch.object(vision, "DESCRIBE_MAX_DEFAULT", 1):
            capped = await vision._describe_all_plan(account, "v2", None, ai_media_only=True)
    assert (whole["refresh_photos"], whole["refresh_videos"]) == (3, 1), whole
    assert whole["cost_per_item_cents"] == round((3 * photo + video) / 4, 3), whole
    assert capped["limit"] == 1 and capped["cost_per_item_cents"] == round(video, 3), capped


async def case_copy_rechecks_destination_before_writing():
    account = "copy-race"
    async with get_session() as s:
        s.add(Account(id=account))
    async with get_session() as s:
        removed = _item(account, 3)
        removed.removed_at = datetime(2026, 1, 2)
        s.add_all([_item(account, 1, description="source", fields=_reusable()),
                   _item(account, 2, description="completed by a second operation"), removed, _item(account, 4)])
    before = await _snapshot()
    for mid in [2, 3, 4]:
        await vision._copy_describe(account, 1, mid, scoped_mode="undescribed")
    after = await _snapshot()
    assert after[account, 2] == before[account, 2]
    assert after[account, 3] == before[account, 3]
    assert after[account, 4]["describe_status"] == "described"
    assert after[account, 4]["description"] == "source"


async def case_legacy_tags_only_answer_writes_like_main():
    account = "legacy-write"
    async with get_session() as s:
        s.add(Account(id=account))
    async with get_session() as s:
        s.add(VaultItem(account_id=account, media_id=1, kind="video", raw_json="{}", video_description="old caption",
                        search_text="old caption", created_at=datetime(2026, 1, 1),
                        ai_fields_json=json.dumps({"_jev": video_jev(), "description": "old caption"})))
    answer = {"tags": ["Bed"]}
    with (patch.object(vault_frames, "collect",
                       AsyncMock(return_value=vault_frames.Collected(["data:image/jpeg;base64,AAAA"], "ok"))),
          patch.object(llm_client, "chat", AsyncMock(return_value=SimpleNamespace(
              content=json.dumps(answer), cost_cents=1, call_id=None)))):
        out = await vision._describe_one(account, 1, model="qwen3-vl-235b", legacy=True)
    assert out["ok"], out
    async with get_session() as s:
        row = await s.get(VaultItem, (account, 1))
    assert row.describe_status == "described" and row.video_description == "", row.video_description
    assert "old caption" not in row.search_text and "bed" in row.search_text, row.search_text
    assert "old caption" not in json.loads(row.ai_fields_json).get("description", ""), row.ai_fields_json


async def _press(c, body):
    seen = []

    async def run(account_id, mode, **kw):
        seen.append((mode, kw["model"], kw["limit"]))

    with patch.object(vision, "_run_describe_all", side_effect=run):
        r = await c.post(START, json={"account_id": AID, **body})
        assert r.status_code == 200, r.text
        async with asyncio.timeout(5):
            while not seen:
                await asyncio.sleep(.01)
    vision._describe_running.discard(AID)
    return r.json(), seen[0]


async def case_keyless_press_describes_missing_only():
    async with _client(keyless=True) as c:
        budget = AsyncMock(return_value=BUDGET)
        with patch.object(vision, "_vision_budget", budget):
            plan = (await c.get(PLAN, params={"account_id": AID})).json()
            assert budget.await_args.args[1] == vision.KEYLESS_FIRST, budget.await_args
            assert plan["model"] == vision.KEYLESS_FIRST and "OpenRouter key" in plan["refresh_note"], plan
            assert (plan["refresh_photos"], plan["refresh_videos"]) == (plan["undescribed_photos"], plan["undescribed_videos"])
            for body in ({"refresh_model": True}, {"refresh_model": True, "model": MODEL}, {}):
                budget.reset_mock()
                out, seen = await _press(c, body)
                assert seen == ("undescribed", vision.KEYLESS_FIRST, vision.DESCRIBE_MAX_DEFAULT), (body, seen)
                assert out["model"] == vision.KEYLESS_FIRST, out
                assert [a.args[1] for a in budget.await_args_list] == [vision.KEYLESS_FIRST], budget.await_args_list
        assert vision.chain_from(vision.KEYLESS_FIRST, True) == (vision.KEYLESS_FIRST, "qwen3-vl-235b")


async def case_press_limit_is_the_plans():
    async with _client() as c:
        plan = (await c.get(PLAN, params={"account_id": AID})).json()
        assert plan["limit"] == vision.DESCRIBE_MAX_DEFAULT, plan
        assert "limit" not in (await c.get(LEGACY + "/plan", params={"account_id": AID})).json()
        for raw, want in ((None, plan["limit"]), ("all", plan["limit"]), (50_000, plan["limit"]), (7, 7)):
            out, seen = await _press(c, {"refresh_model": True, **({} if raw is None else {"limit": raw})})
            assert seen == ("model_refresh", MODEL, want) and out["limit"] == want, (raw, seen, out)


async def case_quoted_ids_and_expected_model_guard_and_single_item_lock():
    aid = "accAiQuotedLock"
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add(UserAccount(user_id="scope-owner", account_id=aid))
        s.add_all([_item(aid, 10), _item(aid, 11)])
        await s.commit()
    async with _client() as c:
        plan = (await c.get(PLAN, params={"account_id": aid})).json()
        assert isinstance(plan.get("media_ids"), list) and len(plan["media_ids"]) == 2, plan
        r_mismatch = await c.post(START, json={
            "account_id": aid, "refresh_model": True, "expected_model": "qwen3-vl-30b", "quoted_ids": plan["media_ids"]})
        assert r_mismatch.status_code == 409 and r_mismatch.json()["detail"]["error"] == "describe_plan_changed", r_mismatch.text
        seen = []

        async def run(account_id, mode, **kw):
            seen.append(kw.get("quoted_ids"))

        with patch.object(vision, "_run_describe_all", side_effect=run):
            r = await c.post(START, json={
                "account_id": aid, "refresh_model": True, "expected_model": MODEL, "quoted_ids": [plan["media_ids"][0]]})
            assert r.status_code == 200, r.text
            async with asyncio.timeout(5):
                while not seen:
                    await asyncio.sleep(.01)
        assert seen == [frozenset({plan["media_ids"][0]})], seen
        vision._describe_running.add(aid)
        try:
            r_item = await c.post("/admin/vault-ai/describe", json={"account_id": aid, "media_id": plan["media_ids"][0]})
            assert r_item.status_code == 409 and r_item.json()["detail"]["error"] == "describe_already_running", r_item.text
        finally:
            vision._describe_running.discard(aid)
        vision._item_describing.add((aid, plan["media_ids"][0]))
        try:
            r_batch = await c.post(START, json={"account_id": aid, "refresh_model": True})
            assert r_batch.status_code == 409 and r_batch.json()["detail"]["error"] == "describe_already_running", r_batch.text
        finally:
            vision._item_describing.discard((aid, plan["media_ids"][0]))


async def case_cold_grok_quote_uses_video_durations_and_grok_miss_checkpoints_before_glm():
    aid = "accAiDurCheckpoint"
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add(UserAccount(user_id="scope-owner", account_id=aid))
        s.add(VaultItem(account_id=aid, media_id=1, kind="video", duration_seconds=10,
                        ai_fields_json=json.dumps({"_jev": video_jev()}),
                        created_at=datetime(2026, 1, 1)))
        s.add(VaultItem(account_id=aid, media_id=2, kind="video", duration_seconds=240,
                        ai_fields_json=json.dumps({"_jev": video_jev()}),
                        created_at=datetime(2026, 1, 2)))
        await s.commit()
    short_rate, _ = await vision._model_rate_cents(aid, MODEL, 0, 1, video_frames=[vision._frames_for_duration(10)])
    long_rate, _ = await vision._model_rate_cents(aid, MODEL, 0, 1, video_frames=[vision._frames_for_duration(240)])
    assert long_rate > short_rate, (short_rate, long_rate)
    async with _client() as c:
        plan = (await c.get(PLAN, params={"account_id": aid})).json()
    assert plan["cost_per_item_cents"] == long_rate, (plan["cost_per_item_cents"], long_rate)

    class _InterruptGLM(BaseException):
        pass

    async def fake_chat(*, model, **kw):
        if model == MODEL:
            return SimpleNamespace(content="I can't assist with that.", cost_cents=2, call_id=None)
        raise _InterruptGLM("process killed mid-GLM")

    with (patch.object(vault_frames, "collect", AsyncMock(return_value=vault_frames.Collected(["data:image/jpeg;base64,AAAA"], "ok"))),
          patch.object(llm_client, "chat", side_effect=fake_chat)):
        try:
            await vision._describe_one(aid, 1, model=MODEL)
        except _InterruptGLM:
            pass
    async with get_session() as s:
        row = await s.get(VaultItem, (aid, 1))
    assert json.loads(row.ai_fields_json)["_describe"]["refresh_refused"] == vision.DEFAULT_DESCRIBE_MODEL, row.ai_fields_json


_harness.run(case_seed, case_plan_and_guards, case_run_freezes_membership_and_bounds_reuse,
             case_refresh_includes_old_captions_and_resumes, case_refresh_price_is_grok_not_the_vault_rate,
             case_keyless_press_describes_missing_only, case_press_limit_is_the_plans,
             case_copy_rechecks_destination_before_writing, case_legacy_tags_only_answer_writes_like_main,
             case_refresh_price_is_the_pressed_slice,
             case_quoted_ids_and_expected_model_guard_and_single_item_lock,
             case_cold_grok_quote_uses_video_durations_and_grok_miss_checkpoints_before_glm)
