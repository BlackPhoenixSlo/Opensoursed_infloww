#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_unsend_message_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import fanvue_backend  # noqa: E402
import send_ops  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from automations import unsend_messages  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Action, FanvueId, Message, ScheduledJob, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
import fanvue_shim  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_client import FanvueUnsupported  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402,F401

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN_A, FAN_B = _uuid(0xF, 0x51), _uuid(0xF, 0x52)
UPSTREAM_REFUSED, UPSTREAM_GONE = 502, 404
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
FAKE.add_fan(A, FAN_A, "fan_a", "Fan A")
FAKE.add_fan(A, FAN_B, "fan_b", "Fan B")


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_unsender", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_unsender", "password": "pw"}).status_code == 200


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _grant(*fans: str):
    return patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ",".join(f"{A}:unsend_message:fan={_fan(f)}" for f in fans)})


async def _own(fan_uuid: str, *, extra: dict | None = None, bought: bool = False) -> tuple[int, str]:
    at = datetime.now(timezone.utc) - timedelta(hours=2)
    m_uuid = str(uuid.uuid4())
    FAKE.add_message(A, fan_uuid, m_uuid, at, from_creator=True, text="mine", extra=extra)
    if bought:
        FAKE.add_chat_media(A, fan_uuid, str(uuid.uuid4()), m_uuid, A, at, price_cents=1500, purchased=True)
    alias = fanvue_ids.to_alias(A, "message", m_uuid, sent_at_ms=int(at.timestamp() * 1000))
    async with get_session() as s:
        s.add(Message(account_id=A, fan_id=_fan(fan_uuid), message_id=alias, direction="out", body="mine",
                      media_count=0, created_at=at.replace(tzinfo=None)))
    return alias, m_uuid


def _unsend(alias: int, fan_uuid: str | None):
    return _http.request("DELETE", f"/api/of/v2/messages/{alias}", headers={"X-Account-Id": A},
                         json={} if fan_uuid is None else {"withUserId": _fan(fan_uuid)})


def _deletes(start: int) -> list[tuple]:
    return [c for c in FAKE.calls[start:] if c[0] == "DELETE"]


def _on_fake(fan_uuid: str, m_uuid: str) -> bool:
    return any(m["uuid"] == m_uuid for m in FAKE.creators[A].messages[fan_uuid])


async def _row(alias: int) -> Message:
    async with get_session() as s:
        return (await s.execute(select(Message).where(Message.account_id == A, Message.message_id == alias))
                ).scalar_one()


async def _tombstoned(m_uuid: str) -> bool:
    async with get_session() as s:
        at = (await s.execute(sa.select(FanvueId.tombstoned_at).where(
            FanvueId.account_id == A, FanvueId.kind == "message", FanvueId.uuid == m_uuid))).scalar_one()
    return at is not None


async def _untouched(alias: int, fan_uuid: str, m_uuid: str) -> None:
    assert _on_fake(fan_uuid, m_uuid)
    assert (await _row(alias)).is_unsent is False
    assert not await _tombstoned(m_uuid)


async def case_ungranted_the_route_refuses_before_any_request_and_leaves_the_row_live():
    alias, m_uuid = await _own(FAN_A)
    for env in ("", f"{A}:send_message:fan={_fan(FAN_A)}"):
        with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: env}):
            start = len(FAKE.calls)
            r = _unsend(alias, FAN_A)
            assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:unsend_message"}), (env, r.text)
            assert FAKE.calls[start:] == [], FAKE.calls[start:]
    await _untouched(alias, FAN_A, m_uuid)


async def case_a_fan_a_grant_unsends_once_tombstones_and_flips_the_row_and_never_reaches_fan_b():
    alias_a, uuid_a = await _own(FAN_A)
    alias_b, uuid_b = await _own(FAN_B)
    with _grant(FAN_A):
        start = len(FAKE.calls)
        r = _unsend(alias_a, FAN_A)
        assert (r.status_code, r.json()) == (200, {"success": True}), r.text
        assert [(m, p) for m, p, _b, _q in _deletes(start)] == [
            ("DELETE", f"/v1/chats/{FAN_A}/messages/{uuid_a}")], FAKE.calls[start:]
        row = await _row(alias_a)
        assert (row.is_unsent, row.unsent_reason) == (True, "manual:chat"), (row.is_unsent, row.unsent_reason)
        assert not _on_fake(FAN_A, uuid_a) and await _tombstoned(uuid_a)
        assert fanvue_ids.to_uuid(A, "message", alias_a) == uuid_a

        start = len(FAKE.calls)
        r = _unsend(alias_b, FAN_B)
        assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:unsend_message"}), r.text
        assert FAKE.calls[start:] == []
        r = _unsend(alias_b, None)
        assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:unsend_message"}), r.text
        assert FAKE.calls[start:] == []
    await _untouched(alias_b, FAN_B, uuid_b)


async def case_a_fanvue_refusal_leaves_the_row_live_and_the_alias_untombstoned():
    for kw in ({"extra": {"purchasedAt": "2026-12-01T00:00:00.000Z"}}, {"bought": True}):
        alias, m_uuid = await _own(FAN_A, **kw)
        with _grant(FAN_A):
            start = len(FAKE.calls)
            r = _unsend(alias, FAN_A)
            assert r.status_code == UPSTREAM_REFUSED, (kw, r.status_code, r.text)
            assert len(_deletes(start)) == 1, FAKE.calls[start:]
        await _untouched(alias, FAN_A, m_uuid)


async def case_a_message_gone_on_fanvue_answers_404_and_leaves_the_row_live():
    alias, m_uuid = await _own(FAN_A)
    FAKE.creators[A].messages[FAN_A][:] = [m for m in FAKE.creators[A].messages[FAN_A] if m["uuid"] != m_uuid]
    with _grant(FAN_A):
        start = len(FAKE.calls)
        r = _unsend(alias, FAN_A)
        assert r.status_code == UPSTREAM_GONE, (r.status_code, r.text)
        assert len(_deletes(start)) == 1
    assert (await _row(alias)).is_unsent is False
    assert not await _tombstoned(m_uuid)


def case_the_shim_refuses_an_unsend_with_no_fan_before_any_request():
    start = len(FAKE.calls)
    try:
        FAKE.client(A).unsend_message(1)
    except FanvueUnsupported as e:
        assert e.reason == "platform_lacks:unsend_message"
    else:
        raise AssertionError("no refusal")
    assert FAKE.calls[start:] == []


async def _run(targets: list[dict]) -> dict:
    with patch.object(ax, "_make_client", FAKE.client):
        return await unsend_messages.run(A, {"targets": targets}, run_id=0)


async def _actions() -> int:
    async with get_session() as s:
        return (await s.execute(sa.select(sa.func.count()).select_from(Action).where(Action.account_id == A))
                ).scalar_one()


async def case_the_automation_checks_each_chat_targets_fan_grant_and_unsends_only_the_granted_one():
    alias_a, uuid_a = await _own(FAN_A)
    alias_b, uuid_b = await _own(FAN_B)
    targets = [{"message_id": alias_a, "fan_id": _fan(FAN_A)}, {"message_id": alias_b, "fan_id": _fan(FAN_B)}]
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
        start, actions = len(FAKE.calls), await _actions()
        got = await _run(targets)
        assert (got["status"], got["reason"]) == ("skipped", "platform_lacks:unsend_message"), got
        assert FAKE.calls[start:] == [] and await _actions() == actions
    await _untouched(alias_a, FAN_A, uuid_a)
    with _grant(FAN_A):
        start, actions = len(FAKE.calls), await _actions()
        got = await _run(targets)
        assert (got["unsent"], got["failed"], got["target_skips"]) == (
            1, 0, {"chat": "platform_lacks:unsend_message"}), got
        assert "status" not in got, got
        assert [p for _m, p, _b, _q in _deletes(start)] == [f"/v1/chats/{FAN_A}/messages/{uuid_a}"]
        assert await _actions() == actions + 1
    row = await _row(alias_a)
    assert (row.is_unsent, row.unsent_reason) == (True, unsend_messages.UNSENT_REASON)
    assert await _tombstoned(uuid_a)
    await _untouched(alias_b, FAN_B, uuid_b)


async def case_a_blocked_unsend_hard_refuses_the_automation_and_the_route_even_with_a_grant():
    alias, m_uuid = await _own(FAN_A)
    blocked = fanvue_shim._marked("unsend_message", fanvue_shim.platform_blocked, "test: blocked")
    with _grant(FAN_A), patch.object(fanvue_shim.FanvueShimClient, "unsend_message", blocked):
        assert gate.classify(fanvue_backend.Shim, "unsend_message")[0] == "blocked"
        start = len(FAKE.calls)
        got = await _run([{"message_id": alias, "fan_id": _fan(FAN_A)}])
        assert (got["status"], got["reason"]) == ("skipped", "not_built:unsend_message"), got
        r = _unsend(alias, FAN_A)
        assert (r.status_code, r.json()) == (501, {"detail": "not_built:unsend_message"}), r.text
        assert FAKE.calls[start:] == []
    await _untouched(alias, FAN_A, m_uuid)


def case_the_unsend_marker_is_a_live_check():
    assert gate.classify(fanvue_backend.Shim, "unsend_message")[0] == "live_check"


async def case_a_grant_never_matches_a_missing_fan_on_the_route_or_the_gate():
    alias, m_uuid = await _own(FAN_A)
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:unsend_message:fan=None"}):
        assert gate.fan_refusal(A, "unsend_message", None) == "platform_lacks:unsend_message"
        start = len(FAKE.calls)
        r = _unsend(alias, None)
        assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:unsend_message"}), r.text
        assert FAKE.calls[start:] == []
    await _untouched(alias, FAN_A, m_uuid)


async def case_a_fan_a_grant_paired_with_fan_bs_message_sends_no_delete_from_the_route_or_the_automation():
    alias_b, uuid_b = await _own(FAN_B)
    with _grant(FAN_A):
        start = len(FAKE.calls)
        r = _unsend(alias_b, FAN_A)
        assert r.status_code == UPSTREAM_GONE, (r.status_code, r.text)
        got = await _run([{"message_id": alias_b, "fan_id": _fan(FAN_A)}])
        assert (got["unsent"], got["failed"]) == (0, 1), got
        assert _deletes(start) == [], FAKE.calls[start:]
    await _untouched(alias_b, FAN_B, uuid_b)


async def case_the_sweep_takes_granted_fans_rows_before_its_limit_so_older_ungranted_rows_never_starve_them():
    old = datetime.utcnow() - timedelta(hours=3)
    async with get_session() as s:
        s.add_all(Message(account_id=A, fan_id=_fan(FAN_B), message_id=4_000_000_000_000_000 + i, direction="out",
                          body="old", media_count=0, created_at=old) for i in range(unsend_messages._MAX_SWEEP))
    alias, m_uuid = await _own(FAN_A)
    with _grant(FAN_A), patch.object(ax, "_make_client", FAKE.client):
        start = len(FAKE.calls)
        await unsend_messages.run(A, {"policy": {"text_hours": 1}}, run_id=0)
        paths = [p for _m, p, _b, _q in _deletes(start)]
    assert f"/v1/chats/{FAN_A}/messages/{m_uuid}" in paths, paths
    assert not any(p.startswith(f"/v1/chats/{FAN_B}/") for p in paths), paths
    assert (await _row(alias)).is_unsent is True



async def case_a_noncanonical_fan_grant_matches_no_target_and_no_swept_row():
    alias, m_uuid = await _own(FAN_A)
    for fan in (f"0{_fan(FAN_A)}", "\u00b2"):
        with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:unsend_message:fan={fan}"}), \
                patch.object(ax, "_make_client", FAKE.client):
            start = len(FAKE.calls)
            got = await _run([{"message_id": alias, "fan_id": _fan(FAN_A)}])
            assert (got["status"], got["reason"]) == ("skipped", "platform_lacks:unsend_message"), (fan, got)
            await unsend_messages.run(A, {"policy": {"text_hours": 1}}, run_id=0)
            assert _unsend(alias, FAN_A).status_code == 501
            assert _deletes(start) == [], (fan, FAKE.calls[start:])
    await _untouched(alias, FAN_A, m_uuid)


async def _retry_jobs() -> int:
    async with get_session() as s:
        return (await s.execute(sa.select(sa.func.count()).select_from(ScheduledJob).where(
            ScheduledJob.account_id == A))).scalar_one()


async def case_a_post_target_refuses_before_any_request_and_queues_no_retry():
    with _grant(FAN_A):
        start, jobs = len(FAKE.calls), await _retry_jobs()
        got = await _run([{"post_id": 77}])
        assert (got["status"], got["reason"]) == ("skipped", "platform_lacks:delete_post"), got
        assert FAKE.calls[start:] == [] and await _retry_jobs() == jobs


async def case_a_message_sent_from_the_composer_unsends_right_after():
    sent = _http.post(f"/api/of/v2/chats/{_fan(FAN_A)}/messages", headers={"X-Account-Id": A}, json={"text": "oops"})
    assert sent.status_code == 200, sent.text
    alias = int(sent.json()["id"])
    m_uuid = fanvue_ids.to_uuid(A, "message", alias)
    with _grant(FAN_A):
        start = len(FAKE.calls)
        r = _unsend(alias, FAN_A)
        assert r.status_code == 200 and r.json().get("success") is True, r.text
        assert [p for _m, p, _b, _q in _deletes(start)] == [f"/v1/chats/{FAN_A}/messages/{m_uuid}"]
    assert not _on_fake(FAN_A, m_uuid) and (await _row(alias)).is_unsent is True

if __name__ == "__main__":
    _harness.run()
