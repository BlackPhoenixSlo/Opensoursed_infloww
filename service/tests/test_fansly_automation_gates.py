#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import dataclasses  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402
import audiences  # noqa: E402
import automations.lifecycle_messages as lm  # noqa: E402
import automations.mass_premade  # noqa: E402,F401
import automations.send_mass_message  # noqa: E402,F401
import automations.smart_list_sync as sls  # noqa: E402
import automations.unsend_messages  # noqa: E402,F401
import platforms  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import send_welcome  # noqa: E402
from automations.auto_follow import gated_follow  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account, Action, AutomationRun, AutomationRule, Fan, LifecycleMessageClaim, MassBroadcastCache, MassRun, Message,
    ScheduledJob, SmartList, SubscriberCrawl, SubscriberSnapshot, WelcomeSent,
)
from _kind_verdict_seeds import FAN as _OWN_FAN, OWN_MESSAGE as _OWN_MID  # noqa: E402
from fansly_shim import FanslyShimClient, marker_calls  # noqa: E402
from side_effect_gate import branch_refusal  # noqa: E402
from stateful_fake import StatefulFansly  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fansly_automation_gates_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

_REAL_MAKE_CLIENT = ax._make_client
_REAL_PACED = ax.of_write_paced
_REAL_MARK_WELCOMED = send_welcome._mark_welcomed
_REAL_EXCLUDE_LIST = audiences.ensure_exclude_list


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def _request(self, method, path, *_a, **_k):
        raise AssertionError(f"unrecorded Fansly request {method} {path}")

    def send_message(self, chat_id, text, **_kw):
        self.calls.append(("send", int(chat_id), text))
        return {"id": 8_800_000 + len(self.calls), "text": text,
                "createdAt": datetime.utcnow().isoformat() + "+00:00"}

    def unsend_message(self, message_id, with_user_id=None):
        self.calls.append(("unsend", int(message_id), int(with_user_id)))
        return {"success": True}

    def cancel_scheduled(self, queue_id):
        self.calls.append(("cancel", int(queue_id)))
        return {"success": True}

    def follow_user(self, user_id):
        self.calls.append(("follow", int(user_id)))
        return {"success": True}

    def get_user(self, user_id):
        return {"id": int(user_id), "subscribePrice": 0, "subscribedByExpireDate": "2026-01-01"}

    def notifications(self, *, limit=10, offset=0, **_kw):
        return {"list": [{"user": {"id": 46901, "name": "Ida", "username": "ida"}}], "hasMore": False}


class _Fansly(_Recorder, FanslyShimClient):
    pass


class _OF(_Recorder):
    def mass_message_history(self, **_kw):
        self.calls.append(("history",))
        return {"items": [], "hasMore": False}

    def unsend_mass_message(self, queue_id):
        return self.cancel_scheduled(queue_id)

    def set_subscription_discount(self, user_id, discount, period):
        self.calls.append(("discount", int(user_id)))
        return {"id": int(user_id)}

    def resubscribe_user(self, user_id):
        self.calls.append(("resubscribe", int(user_id)))
        return {"success": True}

    def list_users_in(self, list_id, *, limit=20, offset=0):
        return []

    def add_users_to_lists(self, body):
        self.calls.append(("list_add", json.dumps(body, sort_keys=True)))
        return {k: list(v) for k, v in body.items()}

    def create_list(self, name):
        self.calls.append(("create_list", name))
        return {"id": 701}

    def delete_list(self, list_id):
        self.calls.append(("delete_list", int(list_id)))
        return {}

    def my_settings(self):
        return {"replyOnSubscribe": False}

    def message_templates(self, **_kw):
        return []

    def vault_media(self, *, list_id=None, **_kw):
        self.calls.append(("vault", int(list_id)))
        return {"list": [{"id": 901, "files": {"full": {"url": "https://x/901.jpg"}}}]}

    def send_mass_message(self, text, **kw):
        self.calls.append(("mass", text, tuple(kw["excluded_user_lists"])))
        return {"id": 66101, "createdAt": datetime.utcnow().isoformat() + "+00:00"}


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


def _use(client):
    ax._make_client = lambda _aid: client  # type: ignore[assignment]
    ax.of_write_paced = _unpaced  # type: ignore[assignment]
    return client


def _restore() -> None:
    ax._make_client = _REAL_MAKE_CLIENT  # type: ignore[assignment]
    ax.of_write_paced = _REAL_PACED  # type: ignore[assignment]
    send_welcome._mark_welcomed = _REAL_MARK_WELCOMED  # type: ignore[assignment]
    audiences.ensure_exclude_list = _REAL_EXCLUDE_LIST  # type: ignore[assignment]


async def _account(aid: str, *fans: int) -> None:
    async with get_session() as s:
        s.add(Account(id=aid))
    async with get_session() as s:
        for f in fans:
            s.add(Fan(account_id=aid, fan_id=f, lifetime_spend_cents=20000))


_CAST, _OLD_CAST, _CHAT_FAN, _CHAT_MID, _COPY_MID = 7101, 7102, 5101, 51010001, 51010002


async def _seed_unsend(aid: str, chat: tuple[int, int] = (_CHAT_FAN, _CHAT_MID)) -> None:
    await _account(aid)
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(MassBroadcastCache(
            account_id=aid, queue_id=_CAST, sent_at=now - timedelta(hours=10), body_text="hey babe",
            is_free=True, is_tip=False, media_count=0, is_canceled=False, can_unsend=True, fetched_at=now))
        s.add(MassRun(account_id=aid, queue_id=_OLD_CAST, automation_kind="mass_premade", audience_filter="{}",
                      recipient_count=1, status="ok", body="old blast", sent_at=now - timedelta(hours=30),
                      completed_at=now - timedelta(hours=30), unsent_at=now - timedelta(hours=1)))
        s.add(Message(account_id=aid, fan_id=chat[0], message_id=chat[1], direction="out", body="hi there",
                      media_count=0, created_at=now - timedelta(hours=2)))
        s.add(Message(account_id=aid, fan_id=_CHAT_FAN, message_id=_COPY_MID, direction="out", body="old blast",
                      media_count=0, raw_json=json.dumps({"queueId": _OLD_CAST}),
                      created_at=now - timedelta(hours=30)))


async def _unsend_state(aid: str) -> tuple[bool, bool, bool]:
    async with get_session() as s:
        cast = await s.get(MassBroadcastCache, (aid, _CAST))
        chat = await s.get(Message, (aid, _CHAT_FAN, _CHAT_MID))
        copy = await s.get(Message, (aid, _CHAT_FAN, _COPY_MID))
        return bool(cast.is_canceled), bool(chat.is_unsent), bool(copy.is_unsent)


_UNSEND_POLICY = {"policy": {"text_hours": 1, "mass_text_hours": 8}}


async def case_fansly_unsend_drops_the_mass_lane_and_runs_per_chat():
    aid = "8803101"
    account_registry.save_meta(aid, {"platform": "fansly"})
    await _seed_unsend(aid)
    fake = _use(_Fansly())
    try:
        r = await run_once(aid, "unsend_messages", payload=_UNSEND_POLICY)
    finally:
        _restore()
    assert fake.calls == [("unsend", _CHAT_MID, _CHAT_FAN)], fake.calls
    assert r.get("target_skips") == {"mass": "platform_lacks:unsend_mass_message"}, r
    assert r["status"] == "ok" and "reason" not in r, r
    assert not r.get("mass_refresh_failed"), r
    assert await _unsend_state(aid) == (False, True, False), await _unsend_state(aid)


async def case_of_unsend_still_sweeps_mass_and_per_chat():
    aid = "8803102"
    await _seed_unsend(aid)
    fake = _use(_OF())
    try:
        r = await run_once(aid, "unsend_messages", payload=_UNSEND_POLICY)
    finally:
        _restore()
    assert ("history",) in fake.calls and ("cancel", _CAST) in fake.calls, fake.calls
    assert ("unsend", _CHAT_MID, _CHAT_FAN) in fake.calls, fake.calls
    assert "target_skips" not in r, r
    assert await _unsend_state(aid) == (True, True, True), await _unsend_state(aid)


_EXPLICIT = {"targets": [{"queue_id": _OLD_CAST}, {"message_id": _CHAT_MID, "fan_id": _CHAT_FAN}]}


async def case_fansly_unsend_drops_explicit_mass_targets():
    aid = "8803103"
    await _seed_unsend(aid)
    account_registry.save_meta(aid, {"id": aid, "nickname": aid, "platform": "fansly"})
    fake = _use(_Fansly())
    try:
        r = await run_once(aid, "unsend_messages", payload=_EXPLICIT)
    finally:
        _restore()
    assert fake.calls == [("unsend", _CHAT_MID, _CHAT_FAN)], fake.calls
    assert r.get("target_skips") == {"mass": "platform_lacks:unsend_mass_message"}, r
    assert await _unsend_state(aid) == (False, True, False), await _unsend_state(aid)


async def case_of_unsend_still_cancels_explicit_mass_targets():
    aid = "8803104"
    await _seed_unsend(aid)
    fake = _use(_OF())
    try:
        r = await run_once(aid, "unsend_messages", payload=_EXPLICIT)
    finally:
        _restore()
    assert fake.calls == [("cancel", _OLD_CAST), ("unsend", _CHAT_MID, _CHAT_FAN)], fake.calls
    assert "target_skips" not in r, r
    assert await _unsend_state(aid) == (False, True, True), await _unsend_state(aid)


_LACKS_UNSEND = "platform_lacks:unsend_mass_message"
_OWN = (int(_OWN_FAN), int(_OWN_MID))


async def _mass_rows(aid: str) -> list:
    out = []
    async with get_session() as s:
        for model in (MassBroadcastCache, MassRun, Message):
            rows = (await s.execute(select(model).where(model.account_id == aid))).scalars().all()
            out.append(sorted(repr({c.name: getattr(r, c.name) for c in model.__table__.columns})
                              for r in rows if getattr(r, "message_id", None) != _OWN[1]))
    return out


async def _stateful_unsend(aid: str, payload: dict):
    await _seed_unsend(aid, chat=_OWN)
    account_registry.save_meta(aid, {"id": aid, "nickname": aid, "platform": "fansly"})
    before = await _mass_rows(aid)
    fake, markers, history = StatefulFansly(), [], []
    _use(fake.client())
    token = marker_calls.set(markers)
    job_id = await ax.enqueue_job(aid, "unsend_messages", payload=payload)
    try:
        with patch.object(FanslyShimClient, "mass_message_history", lambda *a, **k: history.append(k)), \
                patch.object(audiences, "close_funnel_discovery_for_queue") as funnel:
            result = await run_once(aid, "unsend_messages")
    finally:
        marker_calls.reset(token)
        _restore()
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
        jobs = (await s.execute(select(ScheduledJob.id, ScheduledJob.status, ScheduledJob.attempts)
                                .where(ScheduledJob.account_id == aid))).all()
        chat = await s.get(Message, (aid, *_OWN))
        actions = (await s.execute(select(Action.action, Action.target_id)
                                   .where(Action.account_id == aid))).all()
    assert (markers, history, funnel.call_count) == ([], [], 0), (markers, history, funnel.call_args_list)
    assert [tuple(j) for j in jobs] == [(job_id, "done", 1)], jobs
    assert await _mass_rows(aid) == before
    stats = json.loads(run.stats_json)
    assert (run.status, stats.get("reason"), stats.get("target_skips")) == (
        result["status"], result.get("reason"), {"mass": _LACKS_UNSEND}), (run.status, stats)
    return result, fake.calls, bool(chat.is_unsent), [tuple(a) for a in actions]


async def case_fansly_mass_unsend_with_history_built_refuses_before_any_request_or_write():
    mass_only = {"policy": {"mass_text_hours": 8}}
    for i, payload in enumerate((mass_only, {**mass_only, "dry_run": True})):
        result, calls, unsent, actions = await _stateful_unsend(f"880311{i}", payload)
        assert (result["status"], result["reason"]) == ("skipped", _LACKS_UNSEND), result
        assert (calls, unsent, actions) == ([], False, []), (calls, actions)
        assert result.get("would_unsend", []) == [], result


async def case_fansly_mixed_unsend_dry_run_lists_only_the_chat_target():
    result, calls, unsent, actions = await _stateful_unsend("8803112", {**_UNSEND_POLICY, "dry_run": True})
    assert (result["status"], result.get("reason")) == ("ok", None), result
    assert result["would_unsend"] == [{"kind": "chat", "fan_id": _OWN[0], "message_id": _OWN[1]}], result
    assert (calls, unsent, actions) == ([], False, []), (calls, actions)


async def case_fansly_mixed_unsend_makes_only_the_chat_request_and_flips():
    result, calls, unsent, actions = await _stateful_unsend("8803113", _UNSEND_POLICY)
    assert (result["status"], result.get("reason"), result["unsent"]) == ("ok", None, 1), result
    assert calls == [("POST", "/message/delete", {"messageId": _OWN_MID}, {})], calls
    assert (unsent, actions) == (True, [("unsend_message", _OWN_MID)]), (unsent, actions)


_LM_MESSAGES = [{"variants": ["renew for 20% off"], "discount": {"percent": 20, "months": 2}},
                {"variants": ["see you soon"]}]


def _fan_per_message(aid: str) -> tuple[int, int]:
    key = f"{lm._FORCED}{datetime.utcnow().date().isoformat()}"
    by_idx: dict[int, int] = {}
    for fid in range(6101, 6200):
        by_idx.setdefault(lm.pick(range(2), lm.EXPIRY, aid, fid, key, "message"), fid)
        if len(by_idx) == 2:
            return by_idx[0], by_idx[1]
    raise AssertionError("no fan picks each message")


async def _seed_expiry(aid: str) -> tuple[int, int]:
    discounted, plain = _fan_per_message(aid)
    await _account(aid, discounted, plain)
    steps = {"enabled": True, "enabled_at": (datetime.utcnow() - timedelta(days=1)).isoformat(),
             "messages": _LM_MESSAGES}
    async with get_session() as s:
        s.add(AutomationRule(account_id=aid, name="expiry", kind=lm.EXPIRY, trigger_json="{}",
                             steps_json=json.dumps(steps), is_enabled=True))
    return discounted, plain


def _renewal_state_lifted():
    return patch.dict(platforms._BY_KEY, {"fansly": dataclasses.replace(
        platforms.FANSLY, lacks=platforms.FANSLY.lacks - {platforms.Lack.RENEWAL_STATE})})


async def _claimed_fans(aid: str) -> set[int]:
    async with get_session() as s:
        return set((await s.execute(select(LifecycleMessageClaim.fan_id).where(
            LifecycleMessageClaim.account_id == aid))).scalars())


@_renewal_state_lifted()
async def case_fansly_expiry_drops_only_the_discounted_plan():
    aid = "8803201"
    discounted, plain = await _seed_expiry(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    fake = _use(_Fansly())
    try:
        r = await lm.sweep(lm.EXPIRY, aid, {"force_ids": [discounted, plain]})
    finally:
        _restore()
    assert fake.calls == [("send", plain, "see you soon")], fake.calls
    assert await _claimed_fans(aid) == {plain}, await _claimed_fans(aid)
    assert r["sent"] == 1 and r["errors"] == 0 and r["discounted"] == 0, r
    assert r["discount_skipped"] == "platform_lacks:set_subscription_discount", r


async def case_of_expiry_discounts_then_sends_both():
    aid = "8803202"
    discounted, plain = await _seed_expiry(aid)
    fake = _use(_OF())
    try:
        r = await lm.sweep(lm.EXPIRY, aid, {"force_ids": [discounted, plain]})
    finally:
        _restore()
    assert ("discount", discounted) in fake.calls, fake.calls
    assert {c[1] for c in fake.calls if c[0] == "send"} == {discounted, plain}, fake.calls
    assert await _claimed_fans(aid) == {discounted, plain}
    assert r["sent"] == 2 and r["discounted"] == 1, r


_WHALES = json.dumps({"rules": [{"field": "lifetime_spend", "op": ">=", "value": 10000}]})


async def _seed_lists(aid: str) -> tuple[int, int]:
    await _account(aid, 1, 2)
    async with get_session() as s:
        active = SmartList(account_id=aid, name="Whales", rules_json=_WHALES, is_active=True)
        tomb = SmartList(account_id=aid, name="Gone", rules_json="{}", is_active=False,
                         of_list_id=702, sync_state="deleting")
        s.add_all([active, tomb])
        await s.flush()
        return int(active.id), int(tomb.id)


async def _list_rows(aid: str) -> list[tuple]:
    async with get_session() as s:
        return [(r.id, r.of_list_id, r.sync_state, r.sync_error, r.synced_at) for r in (await s.execute(
            select(SmartList).where(SmartList.account_id == aid).order_by(SmartList.id))).scalars()]


class _FanslyListRemove(_Fansly):
    def _request(self, method, path, *_a, json_body=None, **_k):
        self.calls.append((method, path, json_body))
        if (method, path) == ("GET", "/lists/account"):
            return [{"id": "702"}]
        if (method, path) == ("POST", "/lists/remove"):
            return None
        return super()._request(method, path)


async def case_fansly_smart_list_sync_deletes_the_tombstone_and_leaves_the_refused_row():
    aid = "8803301"
    account_registry.save_meta(aid, {"platform": "fansly"})
    active, _tomb = await _seed_lists(aid)
    before = await _list_rows(aid)
    fake = _use(_FanslyListRemove())
    try:
        r = await sls.run(aid, {}, run_id=0)
    finally:
        _restore()
    assert (r["deleted"], r["ok"], r["refused_rows"]) == (1, 0, [active]), r
    assert fake.calls == [("GET", "/lists/account", None), ("POST", "/lists/remove", {"listId": "702"})], fake.calls
    assert await _list_rows(aid) == [row for row in before if row[0] == active], (before, await _list_rows(aid))


async def case_of_smart_list_sync_deletes_and_syncs():
    aid = "8803302"
    active, _tomb = await _seed_lists(aid)
    fake = _use(_OF())
    try:
        r = await sls.run(aid, {}, run_id=0)
    finally:
        _restore()
    assert ("delete_list", 702) in fake.calls and ("create_list", "Whales") in fake.calls, fake.calls
    assert r["deleted"] == 1 and r["ok"] == 1, r
    rows = await _list_rows(aid)
    assert [(i, of, st) for i, of, st, *_ in rows] == [(active, 701, "ok")], rows


async def case_fansly_refollowed_falls_back_to_follow():
    fake = _Fansly()
    assert await gated_follow(fake, 4401, account_id="8803401") == "refollowed"
    assert fake.calls == [("follow", 4401)], fake.calls


async def case_of_refollowed_resubscribes():
    fake = _OF()
    assert await gated_follow(fake, 4402, account_id="8803402") == "refollowed"
    assert fake.calls == [("resubscribe", 4402)], fake.calls


async def _welcome(aid: str, fake) -> tuple[dict, list[tuple]]:
    await _account(aid)
    order: list[tuple] = []

    async def mark(account_id, fan_id, username):
        order.append(("mark", int(fan_id), list(fake.calls)))
        await _REAL_MARK_WELCOMED(account_id, fan_id, username)

    _use(fake)
    send_welcome._mark_welcomed = mark  # type: ignore[assignment]
    try:
        r = await run_once(aid, "send_welcome", payload={
            "with_image": False, "after_of_welcome": True, "message": "hey {name}", "follow_back": False})
    finally:
        _restore()
    return r, order


async def case_fansly_welcome_with_the_of_toggle_on_skips_before_any_call():
    aid = "8803501"
    account_registry.save_meta(aid, {"platform": "fansly"})
    fake = _Fansly()
    r, order = await _welcome(aid, fake)
    assert r["status"] == "skipped" and r["reason"] == "platform_lacks:my_settings", r
    assert (fake.calls, order) == ([], []), (fake.calls, order)
    async with get_session() as s:
        assert await s.get(WelcomeSent, (aid, 46901)) is None


async def case_of_welcome_off_sends_its_own_greeting_then_marks():
    aid, fake = "8803502", _OF()
    r, order = await _welcome(aid, fake)
    assert fake.calls == [("send", 46901, "hey Ida")], fake.calls
    assert order == [("mark", 46901, [("send", 46901, "hey Ida")])], order
    assert (r["of_welcome_on"], r["welcomes_sent"]) == (False, 1), r
    async with get_session() as s:
        assert await s.get(WelcomeSent, (aid, 46901)) is not None


def _spy_exclude_list(fake) -> None:
    async def record(account_id, ids, *, client=None, claim=None):
        fake.calls.append(("exclude_list", tuple(sorted(ids))))
        return 4343

    audiences.ensure_exclude_list = record  # type: ignore[assignment]


async def _mass_state(aid: str) -> tuple[int, list[str]]:
    async with get_session() as s:
        runs = len((await s.execute(select(MassRun.id).where(MassRun.account_id == aid))).all())
        jobs = list((await s.execute(select(ScheduledJob.kind).where(ScheduledJob.account_id == aid))).scalars())
    return runs, jobs


_BROADCAST = {"text": "hey all", "user_lists": ["fans"], "excluded_users": [5],
              "exclude_replied_hours": 0, "exclude_inbound_hours": 0}
_LACKS_LISTS = {"status": "skipped", "reason": "platform_lacks:send_mass_message:audience_lists"}


async def _broadcast(aid: str, fake) -> dict:
    await _account(aid)
    _use(fake)
    _spy_exclude_list(fake)
    try:
        return await run_once(aid, "send_mass_message", payload=_BROADCAST)
    finally:
        _restore()


async def case_fansly_mass_message_skips_before_list_write_or_run():
    aid = "8803601"
    account_registry.save_meta(aid, {"platform": "fansly"})
    fake = _Fansly()
    r = await _broadcast(aid, fake)
    assert {k: r.get(k) for k in _LACKS_LISTS} == _LACKS_LISTS, r
    assert fake.calls == [], fake.calls
    assert await _mass_state(aid) == (0, []), await _mass_state(aid)


async def case_of_mass_message_syncs_the_list_mints_and_sends():
    aid = "8803602"
    fake = _OF()
    r = await _broadcast(aid, fake)
    assert r["status"] == "ok" and r["queue_id"] == 66101, r
    assert fake.calls == [("exclude_list", (5,)), ("mass", "hey all", (4343,))], fake.calls
    assert (await _mass_state(aid))[0] == 1


_PREMADE = {"messages": [{"text": "m1", "online_only": True, "media_folder_id": 5, "price": 10},
                         {"text": "m2", "online_only": True, "delay_minutes": 15}]}


async def _premade(aid: str, fake) -> dict:
    await _account(aid)
    _use(fake)
    ax._make_client = lambda _aid: fake.calls.append(("client",)) or fake  # type: ignore[assignment]
    try:
        return await run_once(aid, "mass_premade", payload=_PREMADE)
    finally:
        _restore()


async def case_fansly_premade_skips_before_client_vault_or_follow_up():
    aid = "8803701"
    account_registry.save_meta(aid, {"id": aid, "nickname": aid, "platform": "fansly"})
    fake = _Fansly()
    r = await _premade(aid, fake)
    assert {k: r.get(k) for k in _LACKS_LISTS} == _LACKS_LISTS and "remaining" not in r, r
    assert fake.calls == [], fake.calls
    assert await _mass_state(aid) == (0, []), await _mass_state(aid)


async def case_of_premade_reads_the_folder_sends_and_drips_the_rest():
    aid = "8803702"
    fake = _OF()
    r = await _premade(aid, fake)
    assert r["status"] == "ok" and r["remaining"] == 1, r
    assert fake.calls[:2] == [("client",), ("vault", 5)], fake.calls
    assert [c[:2] for c in fake.calls if c[0] == "mass"] == [("mass", "m1")], fake.calls
    assert await _mass_state(aid) == (1, ["mass_premade"]), await _mass_state(aid)

async def case_fansly_unread_limited_mass_refuses_before_audience():
    from automations import send_mass_message

    aid = "8803603"
    account_registry.save_meta(aid, {"platform": "fansly"})

    def unexpected(*args, **kwargs):
        raise AssertionError("attempted audience resolution or client load")

    with patch.object(audiences, "resolve_mass_audience", unexpected), patch.object(ax, "_make_client", unexpected):
        unread = {**_BROADCAST, "user_lists": ["4343"], "excluded_users": [], "unread_limit": 1}
        assert await send_mass_message.run(aid, unread, run_id=0) == {
            "status": "skipped", "reason": "platform_lacks:send_mass_message:recipients"}


async def case_fansly_premade_records_skipped_run_and_terminal_job():
    aid = "8803703"
    await _account(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    job_id = await ax.enqueue_job(aid, "mass_premade", payload=_PREMADE)
    result = await run_once(aid, "mass_premade")
    assert result["status"] == "skipped" and result["reason"] == _LACKS_LISTS["reason"], result
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
        job = await s.get(ScheduledJob, job_id)
        assert run.status == "skipped", run.status
        assert json.loads(run.stats_json)["reason"] == _LACKS_LISTS["reason"]
        assert job.status == "done" and job.attempts == 1, (job.status, job.attempts)
    assert (await run_once(aid, "mass_premade"))["reason"] == "no_job"


async def case_fansly_story_and_upload_unsend_refuse_before_dispatch():
    aid = "8803105"
    await _account(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        for target, capability in (
            ({"story_id": 123}, "delete_story"),
            ({"hide_upload": {"md5": "abc", "size": 1}}, "vault_media_lookup_hash"),
        ):
            result = await run_once(aid, "unsend_messages", payload={"targets": [target]})
            assert result["unsent"] == 0, result
            assert result["reason"] == f"platform_lacks:{capability}", result
        load.assert_not_called()
    async with get_session() as s:
        assert (await s.execute(select(Action).where(Action.account_id == aid))).scalars().all() == []


async def case_of_unsend_keeps_story_and_upload_accounting():
    aid = "8803107"
    await _account(aid)

    class Client(_OF):
        def delete_story(self, story_id):
            return {"success": False}

        def vault_media_lookup_hash(self, md5, size):
            return None if md5 == "miss" else {"id": 44}

        def hide_vault_media(self, ids):
            self.calls.append(("hide", ids))
            return {"success": False}

    targets = [
        {"story_id": 123},
        {"hide_upload": {"md5": "miss", "size": 1}},
        {"hide_upload": {"md5": "collision", "size": 1, "exclude_ids": [44]}},
        {"hide_upload": {"md5": "hide", "size": 1}},
    ]
    client = Client()
    with patch.object(ax, "_make_client", return_value=client):
        result = await run_once(aid, "unsend_messages", payload={"targets": targets})
    assert client.calls == [("hide", [44])], client.calls
    assert (result["unsent"], result["failed"], result["rows_flipped"]) == (4, 0, 1), result
    async with get_session() as s:
        actions = (await s.execute(select(Action).where(Action.account_id == aid))).scalars().all()
        assert {a.target_id for a in actions} == {"123", "miss", "collision", "44"}


async def case_fansly_unsend_only_skips_if_all_lanes_refused():
    aid = "8803108"
    await _account(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    reason = "platform_lacks:unsend_mass_message"
    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        for policy, want in (
            ({"mass_text_hours": 8}, "skipped"),
            ({"mass_text_hours": 8, "text_hours": 1}, "ok"),
        ):
            result = await run_once(aid, "unsend_messages", payload={"policy": policy})
            assert result["status"] == want and result["targets"] == 0, result
            assert result.get("reason") == (reason if want == "skipped" else None), result
            assert result["target_skips"] == {"mass": reason}, result
            async with get_session() as s:
                run = await s.get(AutomationRun, result["run_id"])
                assert run.status == want, run.status
        load.assert_not_called()


async def case_fansly_unsend_dry_run_excludes_mass_targets():
    aid = "8803106"
    await _seed_unsend(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    for payload in (_EXPLICIT, _UNSEND_POLICY):
        result = await run_once(aid, "unsend_messages", payload={**payload, "dry_run": True})
        assert result["target_skips"] == {"mass": "platform_lacks:unsend_mass_message"}, result
        assert [t["kind"] for t in result["would_unsend"]] == ["chat"], result


@_renewal_state_lifted()
async def case_fansly_discount_only_expiry_refuses_before_roster_refresh():
    aid = "8803203"
    await _seed_expiry(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    async with get_session() as s:
        rule = (await s.execute(select(AutomationRule).where(AutomationRule.account_id == aid))).scalar_one()
        cfg = json.loads(rule.steps_json)
        rule.steps_json = json.dumps({**cfg, "messages": _LM_MESSAGES[:1]})

    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        result = await lm.sweep(lm.EXPIRY, aid, {})
        load.assert_not_called()
    assert result == {"status": "skipped", "reason": "platform_lacks:set_subscription_discount", "sent": 0}, result
    assert await _claimed_fans(aid) == set()


class _FanslyRoster(_Fansly):
    def __init__(self, *fans: int) -> None:
        super().__init__()
        ends = int((datetime.utcnow() + timedelta(days=20)).timestamp() * 1000)
        self.roster = {"stats": {"totalActive": len(fans)}, "subscriptions": [
            {"subscriberId": str(f), "status": 3, "createdAt": ends - 864_000_000, "endsAt": ends} for f in fans]}

    def _request(self, method, path, *_a, **_k):
        if (method, path) == ("GET", "/subscribers"):
            return self.roster
        if (method, path) == ("GET", "/account"):
            return []
        return super()._request(method, path)


async def _snapshot(aid: str) -> dict[int, datetime]:
    async with get_session() as s:
        return {r.fan_id: r.seen_at for r in (await s.execute(select(SubscriberSnapshot).where(
            SubscriberSnapshot.account_id == aid))).scalars()}


@_renewal_state_lifted()
async def case_fansly_short_roster_keeps_the_old_snapshot():
    aid = "8803210"
    await _seed_expiry(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    fake = _use(_FanslyRoster(6301, 6302))
    try:
        first = await lm.sweep(lm.EXPIRY, aid, {})
        async with get_session() as s:
            crawl = await s.get(SubscriberCrawl, aid)
            if crawl is not None:
                crawl.crawled_at -= timedelta(minutes=30)
            for r in (await s.execute(select(SubscriberSnapshot).where(SubscriberSnapshot.account_id == aid))).scalars():
                r.seen_at -= timedelta(minutes=30)
        before = await _snapshot(aid)
        fake.roster["stats"]["totalActive"] += 1
        second = await lm.sweep(lm.EXPIRY, aid, {})
    finally:
        _restore()
    assert first.get("roster") == "crawled" and sorted(before) == [6301, 6302], (first, before)
    assert second.get("roster") == "truncated" and second.get("sent", 0) == 0, second
    assert await _snapshot(aid) == before
    assert not [c for c in fake.calls if c[0] == "send"], fake.calls


async def _assert_terminal_refusal(aid, kind, payload, reason):
    job_id = await ax.enqueue_job(aid, kind, payload=payload)
    result = await run_once(aid, kind)
    assert (result["status"], result.get("reason")) == ("skipped", reason), result
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
        job = await s.get(ScheduledJob, job_id)
        assert run.status == "skipped"
        assert (job.status, job.attempts) == ("done", 1), (job.status, job.attempts)
        return json.loads(run.stats_json)


async def case_fansly_story_job_skips_before_media_lookup():
    assert getattr(FanslyShimClient.post_story_from_url, "platform_unsupported", None)
    aid = "8803802"
    await _account(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        stats = await _assert_terminal_refusal(aid, "auto_stories", {"media_files": [901]},
                                               "platform_lacks:post_story_from_url")
        load.assert_not_called()
    assert stats["reason"] == "platform_lacks:post_story_from_url", stats


async def case_of_word_guard_skip_keeps_plugin_return_precedence():
    from automations import _wordfilter

    aid = "8803803"
    await _account(aid)
    stats = {"status": "plugin_status", "reason": "plugin_reason"}

    async def plugin(_aid, _payload, *, run_id):
        try:
            ax.OUTBOUND_TEXT_GUARD.get()("telegram")
        except _wordfilter.OutboundWordsBlocked:
            return {**stats, "run_id": "plugin_run", "job_id": "plugin_job"}
        raise AssertionError("word guard allowed blocked text")

    with (patch.object(ax, "get_automation", return_value=plugin),
          patch.object(_wordfilter, "load_banned_words", return_value=(["telegram"], "block"))):
        result = await run_once(aid, "mass_premade", payload={})
    assert {key: result[key] for key in stats} == stats, result
    assert result["run_id"] != "plugin_run" and result["job_id"] is None, result
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
        assert run.status == "skipped"


@_renewal_state_lifted()
async def case_fansly_expiry_preview_excludes_discounted_plan():
    aid = "8803204"
    discounted, plain = await _seed_expiry(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        result = await lm.sweep(lm.EXPIRY, aid, {"dry_run": True, "force_ids": [discounted]})
        assert result["would_send"] == 0 and result["skipped"] == 1, result
        assert result["discount_skipped"] == "platform_lacks:set_subscription_discount", result
        result = await lm.sweep(lm.EXPIRY, aid, {"dry_run": True, "force_ids": [discounted, plain]})
        assert result["would_send"] == 1 and result["sent"] == 0, result
        load.assert_not_called()
    assert await _claimed_fans(aid) == set()


@_renewal_state_lifted()
async def case_fansly_expiry_with_only_discounted_candidates_skips_client_load():
    aid = "8803205"
    discounted, _ = await _seed_expiry(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    with patch.object(ax, "_make_client", side_effect=AssertionError("client loaded")) as load:
        result = await lm.sweep(lm.EXPIRY, aid, {"force_ids": [discounted]})
        load.assert_not_called()
    assert result["status"] == "ok" and result["sent"] == 0 and result["skipped"] == 1, result
    assert result["discount_skipped"] == "platform_lacks:set_subscription_discount", result
    assert await _claimed_fans(aid) == set()



def case_branch_refusal_names_only_a_branch_the_accounts_platform_lists():
    account_registry.save_meta("8804201", {"platform": "fansly"})
    account_registry.save_meta("8804202", {"platform": "onlyfans"})
    table = [
        ("8804201", "create_post", "media", "platform_lacks:create_post:media"),
        ("8804201", "create_post", "text", None),
        ("8804201", "send_message", "media", None),
        ("8804202", "create_post", "media", None),
        ("8804203", "create_post", "media", None),
    ]
    for aid, method, branch, want in table:
        assert branch_refusal(aid, method, branch) == want, (aid, method, branch)


async def case_unknown_platform_refuses_before_direct_plugin_work():
    from automations import apply_profiles, promo_reactivate, s4s_post

    aid = "8804204"
    with patch.object(account_registry, "get_platform", return_value="fansly-extra"):
        for run, payload in ((apply_profiles.run, {"push_to_of": True}),
                             (promo_reactivate.run, {}),
                             (s4s_post.run, {"slot_id": 1}),
                             (send_welcome.run, {"after_of_welcome": True})):
            got = await run(aid, payload, run_id=0)
            assert got["reason"] == "platform_unknown:fansly-extra", got
        assert branch_refusal(aid, "create_post", "media") == "platform_unknown:fansly-extra"


async def case_recent_subscription_survives_old_follow():
    aid, fan = "8804203", 46901
    await _account(aid)
    account_registry.save_meta(aid, {"platform": "fansly"})
    now = datetime.utcnow()

    class Notifications(_Fansly):
        def notifications(self, *, type, **_kw):
            at = now - timedelta(hours=2 if type == "followed" else 0)
            return {"list": [{"type": type, "createdAt": at.isoformat(),
                              "user": {"id": fan, "name": "Ida"}}], "hasMore": False}

    fake = _use(Notifications())
    try:
        result = await run_once(aid, "send_welcome", payload={
            "starts_at": (now - timedelta(hours=1)).isoformat(),
            "with_image": False, "message": "hey {name}", "follow_back": False,
        })
    finally:
        _restore()
    assert result["welcomes_sent"] == 1, result
    assert [call[1] for call in fake.calls if call[0] == "send"] == [fan]


_harness.run()
