#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_chat_id_writes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"c" * 32).decode().rstrip("=")
os.environ["OI_THROUGHPUT_STATS"] = "0"

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import event  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
import platforms  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

HTTP = _harness.make_client().__enter__()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": A})
_verifier = "verifier-chatid-" + "x" * 20
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_chat_ids", password="pw")
        s.add_all([owner, Account(id=A, nickname="chatids")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert HTTP.post("/auth/login", json={"username": "fanvue_chat_ids", "password": "pw"}).status_code == 200

FAN_UUID = _uuid(0xF, 1)
FAN = fanvue_ids.to_alias(A, "fan", FAN_UUID)
MESSAGE = fanvue_ids.to_alias(A, "message", _uuid(0xE, 1), sent_at_ms=1_764_000_000_000)

UNKNOWN = (404, {"detail": {"upstream_status": 404, "upstream_body": "unknown_alias",
                            "message": "This isn't on this creator's Fanvue anymore. Refresh the page."}})


def _lacks(what: str) -> tuple[int, dict]:
    return 501, {"detail": f"platform_lacks:{what}"}


ROUTES = [
    ("POST", "/api/of/v2/chats/{}/messages", lambda _c: {"text": "hi"}, UNKNOWN),
    ("POST", "/api/of/v2/chats/{}/messages/scheduled",
     lambda _c: {"text": "later", "scheduled_date": "2099-01-01T18:00:00+00:00"}, UNKNOWN),
    ("DELETE", "/api/of/v2/chats/{}/messages/pin", None, _lacks("unpin_all_messages")),
    ("POST", "/api/of/v2/chats/{}/mark-as-read", None, UNKNOWN),
    ("DELETE", "/api/of/v2/chats/{}/mark-as-read", None, UNKNOWN),
    ("POST", "/api/of/v2/chats/{}/mute", None, UNKNOWN),
    ("DELETE", "/api/of/v2/chats/{}/mute", None, UNKNOWN),
    ("POST", "/api/of/v2/chats/{}/hide", None, _lacks("hide_chat")),
    ("DELETE", "/api/of/v2/chats/{}/hide", None, _lacks("unhide_chat")),
    ("DELETE", "/api/of/v2/chats/{}", None, _lacks("delete_chat")),
]
SCHEDULED_SEND = ("POST", "/api/of/v2/scheduled-sends",
                  lambda c: {"fan_id": c, "run_at": "2099-01-01T18:00:00Z", "text": "soon"}, UNKNOWN)
BAD_IDS = {"raw_uuid": FAN_UUID, "unknown_alias": "987654321", "message_alias": str(MESSAGE),
           "beyond_int64": str(2 ** 63)}
_DML = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.I)
WRITES: list[str] = []


@event.listens_for(Engine, "before_cursor_execute")
def _record_dml(_conn, _cursor, statement, _params, _context, _many):
    if _DML.match(statement):
        WRITES.append(statement.split("(")[0][:80])


def case_every_chat_id_write_route_is_in_the_table():
    writes = {(m, re.sub(r"^(/api/of/v2/chats/)\{\w+\}", r"\1{}", r.path)) for r in server.app.routes
              if re.match(r"/api/of/v2/chats/\{\w+\}", getattr(r, "path", ""))
              for m in getattr(r, "methods", ()) if m in {"POST", "PUT", "PATCH", "DELETE"}}
    table = {(m, p) for m, p, _b, _w in ROUTES}
    assert writes == table, writes ^ table


def case_a_non_alias_chat_id_is_refused_before_any_fake_call_or_db_write():
    bad = []
    for kind, chat in BAD_IDS.items():
        for method, path, body, want in [*ROUTES, SCHEDULED_SEND]:
            n, w = len(FAKE.calls), len(WRITES)
            r = HTTP.request(method, path.format(chat), headers={"X-Account-Id": A},
                             json=body(chat) if body else None)
            calls, dml = FAKE.calls[n:], WRITES[w:]
            got = (r.status_code, None if kind == "raw_uuid" else r.json())
            if got != ((422, None) if kind == "raw_uuid" else want) or calls or dml:
                bad.append((kind, method, path, r.status_code, r.text[:160], [c[:2] for c in calls], dml))
    assert not bad, "\n".join(map(repr, bad))


def case_onlyfans_and_fansly_chat_ids_pass_the_alias_gate_with_no_platform_lookup():
    with patch.object(platforms, "for_account", side_effect=AssertionError("platform lookup")):
        for platform in (platforms.ONLYFANS, platforms.FANSLY):
            server._refuse_unknown_chat(platform, "other-acct", 987654321)


async def case_the_dml_recorder_sees_an_update_of_an_existing_row_on_the_app_engine():
    w = len(WRITES)
    async with get_session() as s:
        (await s.get(Account, A)).nickname = "chatids2"
    assert [x.split()[0].upper() for x in WRITES[w:]] == ["UPDATE"], WRITES[w:]


def case_a_known_alias_still_marks_read_and_mutes():
    n = len(FAKE.calls)
    for method, path in (("POST", "mark-as-read"), ("POST", "mute"), ("DELETE", "mute")):
        r = HTTP.request(method, f"/api/of/v2/chats/{FAN}/{path}", headers={"X-Account-Id": A})
        assert r.status_code == 200, (path, r.status_code, r.text)
    patched = [(m, p) for m, p, _b, _q in FAKE.calls[n:] if m != "GET"]
    assert patched == [("PATCH", f"/v1/chats/{FAN_UUID}")] * 3, patched


if __name__ == "__main__":
    _harness.run()
