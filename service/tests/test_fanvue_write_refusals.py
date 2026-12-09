#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi.routing import APIRoute  # noqa: E402
from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_write_refusals_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import (  # noqa: E402
    AutomationRule, S4SProfile, S4SRequest, S4SSlot, ScheduledJob, User, UserAccount, Account,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue  # noqa: E402

GRANTED = "00000000-0000-4000-8000-0000000000a1"
UNGRANTED = "00000000-0000-4000-8000-0000000000a2"
_OF = "8803301"
FAN = 9101
REFUSAL = re.compile(r"^(platform_lacks|not_built):[a-z_:0-9]+$")

_FAKE = FakeFanvue()
fanvue_backend.transport = _FAKE.transport()
for _aid, _key in ((GRANTED, "fanvue"), (UNGRANTED, "fanvue"), (_OF, "onlyfans")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _key, "nickname": _aid})
fanvue_backend.session_path(GRANTED).write_text("{}")

_LATER = "2030-01-01T00:00:00Z"
_NAME = {"name": "x"}
_LINKS = {"link": "https://example.invalid/x"}
BODIES: dict[tuple[str, str], dict] = {
    ("DELETE", "/api/of/v2/campaigns/share-access"): {"campaignId": 1, "userId": 1},
    ("DELETE", "/api/of/v2/streams/obs/key"): {},
    ("PATCH", "/api/of/v2/lists/{list_id}"): _NAME,
    ("PATCH", "/api/of/v2/lists/{list_id}/pin-chat"): {"pinned": True},
    ("PATCH", "/api/of/v2/payouts/requests"): {"withdrawalPeriod": "manual"},
    ("PATCH", "/api/of/v2/release-forms/toggle-show"): {"entity_id": 1, "entity_type": "user"},
    ("PATCH", "/api/of/v2/users/me"): {"about": "x"},
    ("PATCH", "/api/of/v2/users/me/reply-on-subscribe"): {"enabled": True},
    ("PATCH", "/api/of/v2/users/me/settings/security"): {"isWantComments": True},
    ("PATCH", "/api/of/v2/users/settings/notifications"): {"isEmailNotificationsEnabled": True},
    ("PATCH", "/api/of/v2/users/settings/story"): {"allowReplyFrom": "nobody"},
    ("POST", "/api/of/v2/campaigns"): _NAME,
    ("POST", "/api/of/v2/campaigns/share-access"): {"campaignId": 1, "userId": 1},
    ("POST", "/api/of/v2/chats/{chat_id}/messages"): {"text": "hi", "price": 5, "media_files": [1]},
    ("POST", "/api/of/v2/chats/{chat_id}/messages/scheduled"): {"text": "hi", "scheduled_date": _LATER,
                                                                 "price": 5, "media_files": [1]},
    ("POST", "/api/of/v2/guests"): _NAME,
    ("POST", "/api/of/v2/labels"): _NAME,
    ("POST", "/api/of/v2/labels/sort"): {"sort": "name", "order": "asc"},
    ("POST", "/api/of/v2/lists"): _NAME,
    ("POST", "/api/of/v2/lists/users"): {"1": [FAN]},
    ("POST", "/api/of/v2/messages/queue"): {"text": "hi", "user_ids": [FAN]},
    ("POST", "/api/of/v2/messages/queue/later"): {"text": "hi", "user_lists": ["1"], "scheduled_date": _LATER},
    ("POST", "/api/of/v2/payouts/requests"): {"withdrawal_amount": 10},
    ("POST", "/api/of/v2/posts"): {"text": "hi"},
    ("POST", "/api/of/v2/posts/{post_id}/comments"): {"text": "hi"},
    ("POST", "/api/of/v2/promotions"): {"discount": 50, "subscribe_counts": 3},
    ("POST", "/api/of/v2/scheduled-sends"): {"fan_id": FAN, "run_at": _LATER, "text": "hi", "price": 5,
                                              "media_files": [1]},
    ("POST", "/api/of/v2/stories"): {"media_files": [1]},
    ("POST", "/api/of/v2/subscriptions/bundles"): {"discount": 10, "duration": 3},
    ("POST", "/api/of/v2/trials/share-access"): {"trial_id": 1, "user_id": 1},
    ("PUT", "/api/of/v2/messages/queue/{queue_id:int}"): {"text": "hi", "scheduled_date": _LATER},
    ("PUT", "/api/of/v2/messages/{message_id}/hide"): {"withUserId": FAN},
    ("PUT", "/api/of/v2/queue/posts/{post_id}"): {"text": "hi"},
    ("PUT", "/api/of/v2/subscriptions/bundles/{bundle_id}"): {"discount": 10, "duration": 3},
    ("PUT", "/api/of/v2/subscriptions/{user_id}/custom-name"): _NAME,
    ("PUT", "/api/of/v2/subscriptions/{user_id}/discount"): {"discount": 10, "period": 1},
    ("PUT", "/api/of/v2/subscriptions/{user_id}/note"): {"note": "x"},
    ("PUT", "/api/of/v2/users/links"): _LINKS,
    ("PUT", "/api/of/v2/users/me/settings/security"): {"hasWatermarkPhoto": True},
    ("PUT", "/api/of/v2/users/me/settings/security/blocked-countries"): {"blockedCountries": ["XX"], "blockedStates": []},
    ("PUT", "/api/of/v2/users/me/settings/security/blocked-ips"): {"blockedIps": ["192.0.2.1"]},
    ("PUT", "/api/of/v2/users/social/buttons"): {"socialMedia": "x", "label": "x", "link": "https://example.invalid/x", "username": ""},
}
QUERIES: dict[tuple[str, str], dict] = {("DELETE", "/api/of/v2/streams/obs/key"): {"type": "obs_agora"}}
_PNG = ("x.png", b"\x89PNG\r\n\x1a\n" + b"\0" * 64, "image/png")
MULTIPART: dict[tuple[str, str], tuple[dict, dict]] = {
    ("POST", "/api/of/v2/stories/upload"): ({"file": _PNG}, {}),
    ("POST", "/api/of/v2/users/me/profile-image"): ({"file": _PNG}, {"kind": "avatar"}),
    ("POST", "/api/of/v2/upload"): ({"file": _PNG}, {}),
    ("POST", "/api/of/v2/vault/upload/batch"): ({"files": _PNG}, {}),
    ("POST", "/api/of/v2/vault/upload/batch/append"): ({"files": _PNG}, {"run_id": "nope"}),
}


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="refusal_owner", password="pw")
        s.add_all([owner, *(Account(id=a, nickname=a) for a in (GRANTED, UNGRANTED, _OF))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=a) for a in (GRANTED, UNGRANTED, _OF)])

asyncio.run(_seed())
_http = _harness.make_client()
assert _http.post("/auth/login", json={"username": "refusal_owner", "password": "pw"}).status_code == 200


def write_routes() -> list[tuple[str, str]]:
    return sorted((m, r.path) for r in server.app.routes if isinstance(r, APIRoute)
                  and r.path.startswith("/api/of/v2") for m in r.methods - {"GET", "HEAD"})


async def _jobs() -> list[ScheduledJob]:
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob).where(
            ScheduledJob.account_id.in_((GRANTED, UNGRANTED))))).scalars())


def _call(method: str, path: str, aid: str):
    key = (method, path)
    _FAKE.calls.clear()
    fanvue_backend._pool.clear()
    loads: list[str] = []
    load, store = fanvue_backend.get_client, fanvue_backend.GrantStore

    def spy_load(account_id: str):
        loads.append("get_client")
        return load(account_id)

    def spy_store(*a, **k):
        loads.append("GrantStore")
        return store(*a, **k)
    files, form = MULTIPART.get(key, (None, None))
    body = {"files": files, "data": form} if files else {"json": BODIES.get(key, {})}
    with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ""}), \
            patch.object(fanvue_backend, "get_client", spy_load), patch.object(fanvue_backend, "GrantStore", spy_store):
        r = _http.request(method, re.sub(r"\{[^}]+\}", "1", path), headers={"X-Account-Id": aid},
                          params=QUERIES.get(key), **body)
    return r, list(_FAKE.calls) + loads


_ANSWERS: dict[tuple[str, str], dict] = {}


def _answers() -> dict[tuple[str, str], dict]:
    if not _ANSWERS:
        for key in write_routes():
            ungranted, ucalls = _call(*key, UNGRANTED)
            granted, gcalls = _call(*key, GRANTED)
            _ANSWERS[key] = {"granted": (granted.status_code, granted.text, gcalls),
                             "ungranted": (ungranted.status_code, ungranted.text, ucalls)}
    return _ANSWERS


def _refusal(answer: tuple[int, str, list]) -> str | None:
    status, text, _ = answer
    if status != 501:
        return None
    body = json.loads(text)
    return body.get("detail") if isinstance(body.get("detail"), str) else None


def case_every_write_route_reaches_its_handler():
    bad = {k: a["granted"][:2] for k, a in _answers().items() if a["granted"][0] == 422}
    assert not bad, "add a body to BODIES or MULTIPART: " + json.dumps(
        {f"{m} {p}": t for (m, p), t in bad.items()}, indent=1)


def case_every_fanvue_501_is_one_shape_with_a_canonical_reason():
    bad = {}
    for key, a in _answers().items():
        for who in ("granted", "ungranted"):
            status, text, _ = a[who]
            if status == 501 and not (set(json.loads(text)) == {"detail"} and REFUSAL.match(_refusal(a[who]) or "")):
                bad[f"{who} {key}"] = text
    assert not bad, bad


_BUILT = "built on Fanvue, so it loads the grant and calls Fanvue"
ANSWERS_WITHOUT_REFUSAL: dict[tuple[str, str], str] = {
    ("DELETE", "/api/of/v2/chats/{chat_id}/mark-as-read"): _BUILT,
    ("DELETE", "/api/of/v2/chats/{chat_id}/mute"): _BUILT,
    ("DELETE", "/api/of/v2/lists/{list_id}/users/{user_id}"): _BUILT,
    ("DELETE", "/api/of/v2/scheduled-sends/{job_id}"): "cancels our own queued job; no Fanvue call",
    ("PATCH", "/api/of/v2/lists/{list_id}"): _BUILT,
    ("POST", "/api/of/v2/chats/mark-as-read"): _BUILT,
    ("POST", "/api/of/v2/chats/{chat_id}/mark-as-read"): _BUILT,
    ("POST", "/api/of/v2/chats/{chat_id}/mute"): _BUILT,
    ("POST", "/api/of/v2/lists"): _BUILT,
    ("POST", "/api/of/v2/lists/users"): _BUILT,
    ("POST", "/api/of/v2/lists/{list_id}/users/{user_id}"): _BUILT,
    ("POST", "/api/of/v2/upload"): _BUILT,
    ("PUT", "/api/of/v2/subscriptions/{user_id}/custom-name"): _BUILT,
    ("PUT", "/api/of/v2/subscriptions/{user_id}/note"): _BUILT,
}


def case_every_fanvue_write_refuses_or_is_listed_with_why():
    unlisted = {f"{m} {p}": a["granted"][:2] for (m, p), a in _answers().items()
                if _refusal(a["granted"]) is None and (m, p) not in ANSWERS_WITHOUT_REFUSAL}
    stale = [k for k in ANSWERS_WITHOUT_REFUSAL if _refusal(_answers()[k]["granted"]) is not None]
    assert not unlisted and not stale, json.dumps({"unlisted": unlisted, "stale": stale}, indent=1, default=str)


def case_a_refused_write_refuses_before_any_grant_load_or_fanvue_call():
    bad = {}
    for key, a in _answers().items():
        if (reason := _refusal(a["granted"])) is None:
            continue
        if _refusal(a["ungranted"]) != reason or a["granted"][2] or a["ungranted"][2]:
            bad[f"{key}"] = {"granted": a["granted"], "ungranted": a["ungranted"]}
    assert not bad, json.dumps(bad, indent=1, default=str)


def case_no_write_route_echoes_an_ungranted_creator_uuid():
    bad = {k: a["ungranted"][:2] for k, a in _answers().items() if UNGRANTED in a["ungranted"][1]}
    assert not bad, bad


READ_SURFACE = Path(__file__).resolve().parents[2] / "docs" / "fanvue-read-surface.md"
_DOC_ROUTE = re.compile(r"`((?:GET|POST|PUT|PATCH|DELETE)(?:/(?:GET|POST|PUT|PATCH|DELETE))*) (/[^`?]+)`")


def _shape(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path).rstrip("/")


def documented_write_routes(text: str) -> dict[tuple[str, str], str]:
    section = text.split("\n## Write routes\n", 1)[1].split("\n## ", 1)[0]
    out: dict[tuple[str, str], str] = {}
    for row in (line for line in section.splitlines() if line.startswith("| ")):
        for ms, p in _DOC_ROUTE.findall(row.split("|")[1]):
            for m in ms.split("/"):
                out[(m, _shape(p))] = row
    return out


def doc_failures(answers: dict, doc: dict[tuple[str, str], str]) -> list[str]:
    out = []
    for (m, p), a in sorted(answers.items()):
        key = (m, _shape(p))
        if key not in doc:
            out.append(f"no row: {m} {p}")
        elif (reason := _refusal(a["ungranted"])) and f"`{reason}`" not in doc[key]:
            out.append(f"row for {m} {p} does not name its 501 `{reason}`")
    return out


def case_every_write_route_has_a_read_surface_row_naming_its_refusal():
    problems = doc_failures(_answers(), documented_write_routes(READ_SURFACE.read_text()))
    assert not problems, "fix ## Write routes in docs/fanvue-read-surface.md:\n  " + "\n  ".join(problems)


def _a(status: int, detail: str | None = None) -> tuple:
    return status, json.dumps({"detail": detail} if detail else {}), []


def case_doc_rows_parse_split_methods_and_any_param_name():
    doc = documented_write_routes(
        "x\n## Write routes\n| Route | a |\n|---|---|\n| `POST/DELETE /api/of/v2/a/{id}/b`, `PUT /api/of/v2/c` | x |"
        "\n### Refused\n| `POST /api/of/v2/e` | `platform_lacks:e` |\n\n## Webhook\n| `PATCH /api/of/v2/d` | x |\n")
    assert set(doc) == {("POST", "/api/of/v2/a/{}/b"), ("DELETE", "/api/of/v2/a/{}/b"), ("PUT", "/api/of/v2/c"),
                        ("POST", "/api/of/v2/e")}, doc
    assert _shape("/api/of/v2/messages/queue/{queue_id:int}") == "/api/of/v2/messages/queue/{}"


def case_a_refused_route_needs_its_reason_in_its_row_and_any_route_a_row():
    doc = {("POST", "/api/of/v2/x/{}"): "| `POST /api/of/v2/x/{id}` | built |",
           ("DELETE", "/api/of/v2/y"): "| `DELETE /api/of/v2/y` | 501 `platform_lacks:delete_list` |",
           ("POST", "/api/of/v2/z"): "| `POST /api/of/v2/z` | 501 `platform_lacks:create_postx` |"}
    answers = {("POST", "/api/of/v2/x/{a}"): {"ungranted": _a(200)},
               ("DELETE", "/api/of/v2/y"): {"ungranted": _a(501, "platform_lacks:delete_list")},
               ("POST", "/api/of/v2/z"): {"ungranted": _a(501, "platform_lacks:create_post")},
               ("PUT", "/api/of/v2/w"): {"ungranted": _a(501, "not_built:w")}}
    assert doc_failures(answers, doc) == ["row for POST /api/of/v2/z does not name its 501 `platform_lacks:create_post`",
                                          "no row: PUT /api/of/v2/w"]


PINNED = {
    ("POST", "/api/of/v2/messages/{message_id}/like"): "platform_lacks:like_message",
    ("DELETE", "/api/of/v2/lists/{list_id}"): "platform_lacks:delete_list",
    ("POST", "/api/of/v2/chats/{chat_id}/messages"): "platform_lacks:send_media_message",
    ("PUT", "/api/of/v2/schedules/{schedule_id}/publish"): "not_built:publish_schedule",
    ("POST", "/api/of/v2/messages/queue"): "platform_lacks:send_mass_message:audience_lists",
    ("POST", "/api/of/v2/messages/queue/later"): "platform_lacks:schedule_mass_message",
    ("POST", "/api/of/v2/posts"): "platform_lacks:create_post",
    ("PUT", "/api/of/v2/queue/posts/{post_id}"): "not_built:save_queued_post",
    ("POST", "/api/of/v2/users/me/profile-image"): "platform_lacks:update_profile",
    ("POST", "/api/of/v2/vault/upload/batch"): "platform_lacks:materialize_to_vault",
    ("POST", "/api/of/v2/vault/upload/batch/append"): "platform_lacks:materialize_to_vault",
}


def case_the_ticket_routes_answer_their_pinned_refusal_on_an_ungranted_creator():
    got = {k: _refusal(_answers()[k]["ungranted"]) for k in PINNED}
    assert got == PINNED, got


async def case_no_refused_write_route_wrote_a_job():
    _answers()
    assert await _jobs() == [], [(j.kind, j.account_id) for j in await _jobs()]


async def case_mass_send_to_one_numeric_list_refuses_before_the_grant_loads():
    for body in ({"text": "hi", "user_lists": ["123"]}, {"text": "hi", "user_lists": ["123"], "scheduled_date": _LATER}):
        _FAKE.calls.clear()
        with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ""}):
            r = _http.post("/api/of/v2/messages/queue", headers={"X-Account-Id": UNGRANTED}, json=body)
        assert r.status_code == 501 and r.json()["detail"].startswith("platform_lacks:"), r.text
        assert r.json()["detail"] in ("platform_lacks:send_mass_message", "platform_lacks:schedule_mass_message"), r.text
        assert _FAKE.calls == [], _FAKE.calls


def case_a_scheduled_or_saved_post_refuses_before_the_paid_page_read_once_posts_lift():
    import platforms
    import account_page

    lacks = platforms.lacks_reason
    for field, value in (("posted_at", _LATER), ("save_for_later", True)):
        _FAKE.calls.clear()
        with patch.object(platforms, "lacks_reason", lambda a, n: None if n == "create_post" else lacks(a, n)), \
                patch.object(account_page, "is_paid_page", side_effect=AssertionError("paid-page read")):
            r = _http.post("/api/of/v2/posts", headers={"X-Account-Id": GRANTED},
                           json={"text": "hi", "price": 5, field: value})
        assert r.status_code == 501 and r.json() == {"detail": f"not_built:{field}"}, r.text
        assert _FAKE.calls == [], _FAKE.calls


def case_a_priced_post_edit_refuses_before_the_paid_page_read():
    import account_page

    for path, reason in (("/api/of/v2/posts/1", "not_built:edit_post"),
                         ("/api/of/v2/queue/posts/1", "not_built:save_queued_post")):
        _FAKE.calls.clear()
        with patch.object(account_page, "is_paid_page", side_effect=AssertionError("paid-page read")):
            r = _http.put(path, headers={"X-Account-Id": GRANTED}, json={"text": "hi", "price": 5})
        assert r.status_code == 501 and r.json() == {"detail": reason}, r.text
        assert _FAKE.calls == [], _FAKE.calls


def case_the_shim_itself_refuses_a_scheduled_post_before_any_request():
    from fanvue_client import FanvueBlocked

    from fanvue_vault import VaultMixin

    for field, value in (("posted_at", _LATER), ("save_for_later", True)):
        _FAKE.calls.clear()
        try:
            fanvue_backend.Shim.create_post.__wrapped__(VaultMixin(), "hi", **{field: value})
        except FanvueBlocked as e:
            assert e.reason == f"not_built:{field}", e.reason
        else:
            raise AssertionError(f"{field} went through")
        assert _FAKE.calls == [], _FAKE.calls


_FANSLY = "8803302"


def case_a_fansly_creator_with_no_session_keeps_its_session_503():
    account_registry.save_meta(_FANSLY, {"id": _FANSLY, "platform": "fansly", "nickname": _FANSLY})
    asyncio.run(_own(_FANSLY))
    for method, path in (("DELETE", "/api/of/v2/messages/1/like"), ("PUT", "/api/of/v2/queue/posts/1"),
                         ("POST", "/api/of/v2/posts")):
        r = _http.request(method, path, headers={"X-Account-Id": _FANSLY}, json={"text": "hi"})
        assert r.status_code == 503 and r.json()["detail"]["error"] == "no_session", (path, r.text)


async def _own(aid: str) -> None:
    async with get_session() as s:
        owner = (await s.execute(select(User).where(User.username == "refusal_owner"))).scalar_one()
        s.add(Account(id=aid, nickname=aid))
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=aid))


async def _rule(aid: str, kind: str) -> int:
    async with get_session() as s:
        rule = AutomationRule(account_id=aid, name=kind, kind=kind, trigger_json='{"every_seconds": 3600}',
                              steps_json="{}", is_enabled=True)
        s.add(rule)
        await s.flush()
        return rule.id


async def case_rule_run_now_refuses_a_closed_fanvue_kind_and_writes_no_job():
    for aid in (GRANTED, UNGRANTED):
        r = _http.post(f"/admin/automation-rules/{await _rule(aid, 'mass_premade')}/run-now",
                       headers={"X-Account-Id": aid})
        assert r.status_code == 501 and r.json() == {"detail": "not_built:unproven_kind"}, r.text
    assert await _jobs() == []


async def case_rule_run_now_still_enqueues_an_open_fanvue_kind():
    r = _http.post(f"/admin/automation-rules/{await _rule(GRANTED, 'smart_list_sync')}/run-now",
                   headers={"X-Account-Id": GRANTED})
    assert r.status_code == 200, r.text
    jobs = await _jobs()
    assert [j.kind for j in jobs] == ["smart_list_sync"], jobs
    async with get_session() as s:
        await s.delete(await s.get(ScheduledJob, jobs[0].id))


async def case_one_shot_enqueue_refuses_a_closed_fanvue_kind_and_writes_no_job():
    for aid in (GRANTED, UNGRANTED):
        r = _http.post("/admin/automation/enqueue", headers={"X-Account-Id": aid},
                       json={"account_id": aid, "kind": "auto_posts"})
        assert r.status_code == 501 and r.json() == {"detail": "platform_lacks:create_post"}, r.text
    assert await _jobs() == []


async def _s4s_request(from_aid: str, to_aid: str) -> int:
    async with get_session() as s:
        for aid in (from_aid, to_aid):
            if (await s.execute(select(S4SProfile).where(S4SProfile.account_id == aid))).scalar() is None:
                s.add(S4SProfile(account_id=aid, opted_in=True, display_name=aid[:8], username=aid[:8]))
        proj = json.dumps({"username": "x"})
        req = S4SRequest(from_account_id=from_aid, to_account_id=to_aid, status="pending",
                         slot_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2), from_caption="a", to_caption="b",
                         from_projection_json=proj, to_projection_json=proj)
        s.add(req)
        await s.flush()
        return req.id


async def case_s4s_accept_with_a_fanvue_side_refuses_and_books_neither_leg():
    for from_aid, to_aid in ((_OF, GRANTED), (GRANTED, _OF)):
        rid = await _s4s_request(from_aid, to_aid)
        r = _http.post(f"/admin/s4s/requests/{rid}/accept", headers={"X-Account-Id": to_aid})
        assert r.status_code == 501 and r.json() == {"detail": "not_built:unproven_kind"}, r.text
        async with get_session() as s:
            assert (await s.get(S4SRequest, rid)).status == "pending"
            assert list((await s.execute(select(S4SSlot).where(S4SSlot.request_id == rid))).scalars()) == []
    async with get_session() as s:
        assert list((await s.execute(select(ScheduledJob).where(ScheduledJob.kind == "s4s_post"))).scalars()) == []


def case_one_kind_predicate_judges_a_legacy_kind_by_its_canonical_name():
    import dataclasses
    import platforms

    opened = dataclasses.replace(platforms.FANVUE, open_kinds=frozenset({"welcome_chatter_for_info"}))
    with patch.object(platforms, "for_account", return_value=opened):
        assert platforms.job_refusal(GRANTED, "of_ai_chat") is None
        assert platforms.job_refusal(GRANTED, "mass_premade") == "not_built:unproven_kind"


if __name__ == "__main__":
    _harness.run()
