#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_mute_chat_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"u" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import relay_hooks  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
import side_effect_gate  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

HTTP = _harness.make_client().__enter__()

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": A})
_verifier = "verifier-mute-" + "x" * 20
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_muter", password="pw")
        s.add_all([owner, Account(id=A, nickname="mute")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_muter", "password": "pw"}).status_code == 200


def _row(fan: int) -> dict:
    r = HTTP.get("/api/of/v2/chats", headers={"X-Account-Id": A}, params={"limit": 10, "refresh": True})
    assert r.status_code == 200, r.text
    return next(c for c in r.json()["list"] if c["withUser"]["id"] == fan)


def _writes(since: int) -> list[tuple[str, str, dict]]:
    return [(m, p, b) for m, p, b, _q in FAKE.calls[since:] if m != "GET"]


def case_mute_and_unmute_patch_is_muted_and_the_inbox_row_follows():
    fan_uuid = _uuid(0xF, 1)
    fan = fanvue_ids.to_alias(A, "fan", fan_uuid)
    assert _row(fan)["isMutedNotifications"] is False
    fired: list[tuple] = []
    relay_hooks.mute.append(lambda *a: fired.append(a))
    try:
        n = len(FAKE.calls)
        r = HTTP.post(f"/api/of/v2/chats/{fan}/mute", headers={"X-Account-Id": A})
        assert r.status_code == 200, r.text
        assert r.json() == {"success": True}, r.json()
        assert _writes(n) == [("PATCH", f"/v1/chats/{fan_uuid}", {"isMuted": True})], _writes(n)
        assert fan_uuid in FAKE.creators[A].muted
        assert _row(fan)["isMutedNotifications"] is True

        n = len(FAKE.calls)
        r = HTTP.delete(f"/api/of/v2/chats/{fan}/mute", headers={"X-Account-Id": A})
        assert r.status_code == 200, r.text
        assert _writes(n) == [("PATCH", f"/v1/chats/{fan_uuid}", {"isMuted": False})], _writes(n)
        assert fan_uuid not in FAKE.creators[A].muted
        assert _row(fan)["isMutedNotifications"] is False
    finally:
        relay_hooks.mute.pop()
    assert fired == [(A, fan, True), (A, fan, False)], fired


def case_mute_and_unmute_are_built_on_the_fanvue_shim_not_refused():
    shim = fanvue_backend.Shim
    for name in ("mute_chat", "unmute_chat"):
        assert side_effect_gate.classify(shim, name) == ("built", None), (name, side_effect_gate.classify(shim, name))


def case_an_unknown_fan_alias_answers_404_and_sends_no_patch():
    n = len(FAKE.calls)
    r = HTTP.post("/api/of/v2/chats/987654321/mute", headers={"X-Account-Id": A})
    assert r.status_code == 404, (r.status_code, r.text)
    assert _writes(n) == [], _writes(n)


def case_fake_rejects_a_non_boolean_is_muted():
    t = FAKE.transport()
    headers = {"Authorization": f"Bearer {_tokens['access_token']}", "X-Fanvue-API-Version": fanvue_client.API_VERSION}
    r = t.request("PATCH", f"https://api.fanvue.com/v1/chats/{_uuid(0xF, 1)}", headers=headers,
                  json={"isMuted": "yes"})
    assert (r.status_code, r.json()) == (400, {"error": "validation_failed"}), (r.status_code, r.text)
    assert _uuid(0xF, 1) not in FAKE.creators[A].muted


if __name__ == "__main__":
    _harness.run()
