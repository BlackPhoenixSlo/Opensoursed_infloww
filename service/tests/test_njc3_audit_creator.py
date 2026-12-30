#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import automation_executor as ax  # noqa: E402
import link_metrics  # noqa: E402
import promo_create_guard  # noqa: E402
import request_failures  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Action, PromoCampaign, PromoCreateReservation, UserAccount  # noqa: E402

os.environ[promo_create_guard.HOST_ENV] = "njc3-test-box"
link_metrics.maybe_refresh = lambda *_a, **_k: False

_IDS = fx.seed_two_agencies()
_OWNER = _IDS["agency_a_owner"]
_CREATOR_A = _IDS["creator_a"]
_CREATOR_B = "njc3_audit_creator_b"


async def _seed_creator_b() -> None:
    async with get_session() as s:
        if await s.get(Account, _CREATOR_B) is None:
            s.add(Account(id=_CREATOR_B))
        exists = (await s.execute(
            select(UserAccount.account_id).where(
                UserAccount.user_id == _OWNER, UserAccount.account_id == _CREATOR_B)
        )).first()
        if exists is None:
            s.add(UserAccount(user_id=_OWNER, account_id=_CREATOR_B))


asyncio.run(_seed_creator_b())
_client = fx.login_owner("agency_a_owner")


class _FakeOF:
    def __init__(self) -> None:
        self._id = 80_000_000
        self._code = 100

    def me(self):
        return {"id": 999, "username": "creatorb"}

    def create_trial_link(self, *, name, subscribe_days=7, subscribe_counts=1, expired_at=None, expire_days=None):
        self._id += 1
        return {"id": self._id, "name": name, "url": f"https://onlyfans.com/action/trial/{self._id}",
                "subscribeDays": subscribe_days, "subscribeCounts": subscribe_counts, "claimCounts": 0}

    def delete_trial_link(self, _tid):
        return {"success": True}

    def promotions(self, *, offset=0, limit=100):
        return {"hasMore": False, "items": []}

    def create_promo(self, *, discount, subscribe_counts, subscribe_days=30, message="", type="all", finish_days=None):
        self._id += 1
        item = {"id": self._id, "message": message, "price": 3, "type": type,
                "subscribeCounts": subscribe_counts, "subscribeDays": subscribe_days,
                "claimsCount": 0, "isFinished": False}
        return [_harness.of_promo_view(item)]

    def delete_promo(self, _pid):
        return {"success": True}

    def create_tracking_link(self, *, name, code=None):
        self._id += 1
        self._code += 1
        return {"id": self._id, "campaignCode": self._code, "campaignName": name,
                "countTransitions": 0, "countSubscribers": 0,
                "createdAt": None, "endDate": None, "isDeleted": False}

    def delete_tracking_link(self, _cid):
        return {"success": True}


async def _wipe_actions() -> None:
    async with get_session() as s:
        await s.execute(delete(Action))


async def _last_action() -> tuple[str, str | None]:
    async with get_session() as s:
        row = (await s.execute(select(Action.action, Action.account_id).order_by(Action.id.desc()).limit(1))).first()
    assert row is not None, "expected an audit row"
    return row[0], row[1]


def _call(method: str, path: str, *, headers: dict | None = None, json_body: dict | None = None):
    asyncio.run(_wipe_actions())
    fn = getattr(_client, method.lower())
    kw = {"headers": headers or {}}
    if json_body is not None:
        kw["json"] = json_body
    r = fn(path, **kw)
    assert r.status_code == 200, (method, path, r.status_code, r.text)
    action, acct = asyncio.run(_last_action())
    return r.json(), action, acct


def case_all_19_per_creator_writes_audit_under_owned_creator():
    fake = _FakeOF()
    orig_client = ax._make_client
    ax._make_client = lambda _aid: fake  # type: ignore[attr-defined]
    wrong = {"X-Account-Id": _CREATOR_A}
    results: list[tuple[str, str | None]] = []
    try:
        sl, act, acct = _call("POST", "/admin/smart-lists", headers=wrong,
                              json_body={"account_id": _CREATOR_B, "name": "NJC3 List"})
        results.append((act, acct))
        lid = sl["id"]

        _, act, acct = _call("POST", "/admin/smart-lists/preview",
                             json_body={"account_id": _CREATOR_B, "rules": {"rules": []}})
        results.append((act, acct))

        _, act, acct = _call("PATCH", f"/admin/smart-lists/{lid}", headers=wrong,
                             json_body={"name": "NJC3 List 2"})
        results.append((act, acct))

        _, act, acct = _call("POST", f"/admin/smart-lists/{lid}/activate")
        results.append((act, acct))

        _, act, acct = _call("POST", f"/admin/smart-lists/{lid}/deactivate", headers=wrong)
        results.append((act, acct))

        _, act, acct = _call("DELETE", f"/admin/smart-lists/{lid}", headers=wrong)
        results.append((act, acct))

        tl, act, acct = _call("POST", "/admin/tracking-links", headers=wrong,
                              json_body={"account_id": _CREATOR_B, "name": "NJC3 Link",
                                         "target_url": "https://onlyfans.com/creatorb"})
        results.append((act, acct))
        tid = tl["id"]

        _, act, acct = _call("PATCH", f"/admin/tracking-links/{tid}", json_body={"bot_check": True})
        results.append((act, acct))

        _, act, acct = _call("DELETE", f"/admin/tracking-links/{tid}", headers=wrong)
        results.append((act, acct))

        trl, act, acct = _call("POST", "/admin/trial-links",
                               json_body={"account_id": _CREATOR_B, "name": "NJC3 Trial",
                                          "subscribe_days": 7, "subscribe_counts": 5})
        results.append((act, acct))
        trid = trl["id"]

        _, act, acct = _call("DELETE", f"/admin/trial-links/{trid}", headers=wrong)
        results.append((act, acct))

        pr, act, acct = _call("POST", "/admin/promotions", headers=wrong,
                              json_body={"account_id": _CREATOR_B, "name": "NJC3 Promo",
                                         "discount": 50, "subscribe_counts": 5, "subscribe_days": 30})
        results.append((act, acct))
        pid = pr["id"]

        _, act, acct = _call("PATCH", f"/admin/promotions/{pid}", json_body={"auto_reactivate": True})
        results.append((act, acct))

        _, act, acct = _call("DELETE", f"/admin/promotions/{pid}", headers=wrong)
        results.append((act, acct))

        oft, act, acct = _call("POST", "/admin/of-tracking-links",
                               json_body={"account_id": _CREATOR_B, "name": "NJC3 OF Track"})
        results.append((act, acct))
        cid = oft["id"]

        _, act, acct = _call("DELETE", f"/admin/of-tracking-links/{cid}?account_id={_CREATOR_B}", headers=wrong)
        results.append((act, acct))

        pm, act, acct = _call("POST", "/admin/priority-mass/runs", headers=wrong,
                              json_body={"account_id": _CREATOR_B, "text": "hi b", "user_lists": ["fans"]})
        results.append((act, acct))
        rid = pm["id"]

        _, act, acct = _call("POST", f"/admin/priority-mass/runs/{rid}/resume")
        results.append((act, acct))

        _, act, acct = _call("POST", f"/admin/priority-mass/runs/{rid}/cancel")
        results.append((act, acct))
    finally:
        ax._make_client = orig_client  # type: ignore[attr-defined]

    bad = [(act, acct) for act, acct in results if acct != _CREATOR_B]
    assert not bad, f"{len(bad)}/{len(results)} routes logged wrong Creator (want {_CREATOR_B}): {bad}"


async def case_refused_promo_delete_is_noted_under_its_own_creator():
    async with get_session() as s:
        promo = PromoCampaign(account_id=_CREATOR_B, name="kept", discount_percent=50, auto_reactivate=True)
        s.add(promo)
        s.add(PromoCreateReservation(account_id=_CREATOR_B, source="test", state="sending", terms_json="{}"))
        await s.flush()
        pid = promo.id
    noted: list[tuple] = []
    with patch.object(request_failures, "record", lambda *a: noted.append(a)):
        r = await asyncio.to_thread(_client.delete, f"/admin/promotions/{pid}", headers={"X-Account-Id": _CREATOR_A})
    assert r.status_code == 409, r.text
    assert [(a[1], a[4]) for a in noted] == [(_CREATOR_B, 409)], noted


_harness.run(case_all_19_per_creator_writes_audit_under_owned_creator,
             case_refused_promo_delete_is_noted_under_its_own_creator)
