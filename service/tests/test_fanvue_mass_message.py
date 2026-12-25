#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

_CHILD = json.loads(os.environ.pop("T44_CRASH_CHILD", "null"))
_TMP = None if _CHILD else tempfile.TemporaryDirectory(prefix="fanvue_mass_message_")
_DIR = Path(_CHILD["dir"] if _CHILD else _TMP.name)
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

if _CHILD:
    _harness.DB_PATH = Path(_CHILD["db"])
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_harness.DB_PATH}"
    os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_harness.DB_PATH}"
_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from itertools import count  # noqa: E402
from unittest.mock import patch  # noqa: E402

import requests  # noqa: E402
from sqlalchemy import select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = _DIR
account_registry.ACCOUNTS_DIR = _DIR / "accounts"
account_registry.ACTIVE_FILE = _DIR / "active.json"
account_registry.MIGRATED_MARKER = _DIR / ".migrated"

import automation_executor as ax  # noqa: E402
import automations.send_mass_message  # noqa: E402,F401
import fanvue_backend  # noqa: E402
import mass_queue_api  # noqa: E402
import send_ops  # noqa: E402
import send_tripwire  # noqa: E402
from side_effect_gate import BroadcastCheck  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import MASS_RUN_OK, MASS_RUN_RUNNING, Account, AutomationRun, MassRun, SensitiveWord, User, UserAccount  # noqa: E402
from side_effect_gate import ListAudience, classify, live_check  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_client import FanvueAPIError, FanvueAuthDead, FanvueInProgress, FanvueRefused  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from fanvue_mass import FanvueBroadcastPreparationFailed  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN, FAN2 = _uuid(0xF, 0x51), _uuid(0xF, 0x52)
MASS_PATH = "/v1/chats/mass-messages"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_SEND = "not_built:send_mass_message"
_SEND_BRANCH = "platform_lacks:send_mass_message"
_LIST_KIND = "not_built:send_mass_message:list_kind"
_INCOMPLETE = "platform_lacks:send_mass_message:list_incomplete"
_GONE = "platform_lacks:send_mass_message:list_gone"
_MEMBERS = "/v1/chats/lists/custom/{list_uuid}"
_UNSEND = "not_built:unsend_mass_message"

if _CHILD:
    FAKE._access[_CHILD["access"]] = A
    FAKE._refresh[_CHILD["refresh"]] = (A, False)
else:
    account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
    _verifier = "verifier-" + "x" * 40
    _challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
    _tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
              "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
fanvue_backend.app_keys = lambda: (FAKE.client_id, FAKE.client_secret)
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
send_ops.install(f"sqlite:///{_harness.DB_PATH}")
os.environ.pop("OI_CELL_MAP", None)
FAKE.add_fan(A, FAN, "mass_fan_a", "Mass Fan A")
FAKE.add_fan(A, FAN2, "mass_fan_b", "Mass Fan B")
_LISTS = count(0x700)
_REAL_PACED = ax.of_write_paced


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_mass", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

if not _CHILD:
    asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_mass", "password": "pw"}).status_code == 200


def _alias(kind: str, value: str) -> str:
    return str(fanvue_ids.to_alias(A, kind, value))


def _list(*members: str, key: str | None = None) -> str:
    key = key or _uuid(0xC, next(_LISTS))
    FAKE.add_custom_list(A, key, f"proof {key[-4:]}", datetime(2026, 12, 1, tzinfo=timezone.utc), members)
    return key


def _media(status: str = "ready") -> str:
    key = _uuid(0xD, next(_LISTS))
    FAKE.add_vault_media(A, key, datetime(2026, 12, 1, tzinfo=timezone.utc), status=status)
    return key


def _grant(list_key: str, *fans: str, method: str = "send_mass_message") -> dict:
    return {"PLATFORM_LIVE_CHECK": ",".join([f"{A}:send_mass_message:list={_alias('list', list_key)}",
                                             *(f"{A}:{method}:fan={_alias('fan', f)}" for f in fans)])}


def _writes(start: int) -> list[dict]:
    return [r for r in FAKE.requests[start:] if r["method"] != "GET"]


def _posts(start: int) -> list[dict]:
    return [r for r in FAKE.requests[start:] if (r["method"], r["path"]) == ("POST", MASS_PATH)]


def _ledger() -> list[tuple[str, str]]:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return c.execute("SELECT op_id, state FROM send_ops WHERE account=? ORDER BY rowid", (A,)).fetchall()


def _digest(op: str) -> str:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c:
        return c.execute("SELECT digest FROM send_ops WHERE account=? AND op_id=?", (A, op)).fetchone()[0]


async def _runs() -> list[tuple]:
    async with get_session() as s:
        rows = (await s.execute(select(MassRun.status, MassRun.queue_id).where(MassRun.account_id == A)
                                .order_by(MassRun.id))).all()
    return [tuple(r) for r in rows]


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


async def _run(payload: dict, env: dict | None = None) -> tuple[str, str | None]:
    await ax.enqueue_job(A, "send_mass_message", payload=payload)
    with patch.object(ax, "of_write_paced", _unpaced), patch.dict(os.environ, env or {"PLATFORM_LIVE_CHECK": ""}):
        result = await ax.run_once(A, "send_mass_message")
    async with get_session() as s:
        run = await s.get(AutomationRun, result["run_id"])
    return run.status, json.loads(run.stats_json or "{}").get("reason")


def _post(body: dict, env: dict | None = None, op: str | None = None) -> tuple[int, object]:
    headers = {"X-Account-Id": A, **({"X-Op-Id": op} if op else {})}
    with patch.dict(os.environ, env or {"PLATFORM_LIVE_CHECK": ""}):
        r = _http.post("/api/of/v2/messages/queue", headers=headers, json=body)
    out = r.json()
    return r.status_code, out.get("detail", out) if isinstance(out, dict) and r.status_code >= 400 else out


def _listed(key: str, **extra) -> dict:
    return {"text": "hey all", "user_lists": [_alias("list", key)], "exclude_replied_hours": 0,
            "exclude_inbound_hours": 0, **extra}


def _route(key: str, **extra) -> dict:
    return {"text": "hey all", "user_lists": [_alias("list", key)], **extra}


def _wire(key: str, text: str = "hey all") -> dict:
    return {"text": text, "includedLists": {"customListUuids": [key]}}


def _wire_bytes(key: str, text: str = "hey all") -> bytes:
    return json.dumps(_wire(key, text), separators=(",", ":")).encode()


def _in_claim(fn):
    def patched(self, *a, **kw):
        if send_tripwire.claim.get() is None:
            return real(self, *a, **kw)
        return fn(self, *a, **kw)
    real = getattr(fanvue_backend.Shim, fn.__name__)
    return patch.object(fanvue_backend.Shim, fn.__name__, patched)


@contextlib.contextmanager
def _member_pages(edit, key: str):
    real = FAKE.handle

    def handle(method, url, **kw):
        answer = real(method, url, **kw)
        if method == "GET" and url.split("?")[0].endswith(f"/v1/chats/lists/custom/{key}") and answer.status_code == 200:
            page = answer.json()
            edit(page)
            answer.content = json.dumps(page).encode()
        return answer
    with patch.object(FAKE, "handle", handle):
        yield


@contextlib.contextmanager
def _after_mass_post(hook):
    real = FAKE.handle

    def handle(method, url, **kw):
        answer = real(method, url, **kw)
        if (method, url.split("?")[0].endswith(MASS_PATH)) == ("POST", True):
            hook(answer)
        return answer
    with patch.object(FAKE, "handle", handle):
        yield


async def _boot() -> None:
    before = set(server._bg_tasks)
    startup = next(h for h in server.app.router.on_startup if h.__name__ == "_start_event_pumps")
    try:
        await startup()
    finally:
        tasks = server._bg_tasks - before
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _resolve_all() -> None:
    for op, state in _ledger():
        if state in ("uncertain", "claimed"):
            send_ops.resolve(A, op, False, "test")
    mass_queue_api._send_keys.clear()


def _first_page(edit):
    calls = []

    def once(page):
        if not calls:
            calls.append(edit(page))
    return once


def _no_side_effects(start: int, ledger: int) -> None:
    assert _writes(start) == [] and len(_ledger()) == ledger, (_writes(start), _ledger()[ledger:])
    assert mass_queue_api._send_keys == {}


def case_the_gate_needs_the_exact_list_grant_and_exactly_one_member_holding_a_same_method_fan_grant():
    lid, other = "L1", "L2"

    def lit(*grants: str, members=frozenset({"1"}), list_id: str = lid, method: str = "send_mass_message"):
        with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": ",".join(grants)}):
            return live_check(A, method, ListAudience(list_id, frozenset(members), True))
    mass = f"{A}:send_mass_message"
    assert lit(f"{mass}:list={lid}", f"{mass}:fan=1") is None
    refused = {
        "two granted members": lit(f"{mass}:list={lid}", f"{mass}:fan=1", f"{mass}:fan=2", members={"1", "2"}),
        "fan grant alone": lit(f"{mass}:fan=1"),
        "borrowed method": lit(f"{mass}:list={lid}", f"{A}:send_message:fan=1"),
        "empty list": lit(f"{mass}:list={lid}", members=frozenset()),
        "one member ungranted": lit(f"{mass}:list={lid}", f"{mass}:fan=1", members={"1", "2"}),
        "other list": lit(f"{mass}:list={other}", f"{mass}:fan=1"),
        "malformed list grant": lit(f"{mass}:list={lid}:x", f"{mass}:fan=1"),
        "empty list id": lit(f"{mass}:list=", f"{mass}:fan=1"),
        "list kind misspelt": lit(f"{mass}:lists={lid}", f"{mass}:fan=1"),
    }
    assert all(v == _SEND for v in refused.values()), refused
    with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": f"{mass}:list={lid},{mass}:fan=1"}):
        assert live_check(A, "send_mass_message", ListAudience(lid, frozenset({"1"}), False)) == _SEND
    assert lit(f"{A}:delete_list:list={lid}", f"{A}:poke_fan:fan=1", method="delete_list") is None
    assert lit(f"{A}:delete_list:list={lid}", members=frozenset(), method="delete_list") is None


async def case_ungranted_every_mass_route_leaves_zero_writes_runs_and_ledger_rows():
    key = _list(FAN)
    start, ledger, runs = len(FAKE.requests), len(_ledger()), await _runs()
    one_fan = {"PLATFORM_LIVE_CHECK": f"{A}:send_mass_message:fan={_alias('fan', FAN)}"}
    borrowed = _grant(key, FAN, method="send_message")
    malformed = {"PLATFORM_LIVE_CHECK": f"{A}:send_mass_message:list={_alias('list', key)}:x,"
                                        f"{A}:send_mass_message:fan={_alias('fan', FAN)}"}
    for name, env in (("none", None), ("fan only", one_fan), ("borrowed", borrowed), ("malformed", malformed)):
        assert await _run(_listed(key), env) == ("skipped", _SEND), name
        assert _post(_route(key), env, f"op-ungranted-{name}") == (501, _SEND), name
        status, detail = _post(_route(key), env)
        assert (status, detail) == (501, _SEND) if env is None else (status, detail["error"]) == (409, "no_anchor")
    _no_side_effects(start, ledger)
    assert await _runs() == runs


async def case_an_empty_or_two_member_list_refuses_by_name_before_any_write_even_when_both_fans_are_granted():
    empty, pair = _list(), _list(FAN, FAN2)
    start, ledger, runs = len(FAKE.requests), len(_ledger()), await _runs()
    assert await _run(_listed(empty), _grant(empty)) == ("skipped", _SEND)
    assert _post(_route(empty), _grant(empty), "op-empty") == (501, _SEND)
    assert await _run(_listed(pair), _grant(pair, FAN)) == ("skipped", _SEND)
    assert _post(_route(pair), _grant(pair, FAN), "op-two-members") == (501, _SEND)
    assert await _run(_listed(pair), _grant(pair, FAN, FAN2)) == ("skipped", _SEND)
    assert _post(_route(pair), _grant(pair, FAN, FAN2), "op-two-granted") == (501, _SEND)
    _no_side_effects(start, ledger)
    assert await _runs() == runs


async def case_granted_other_audiences_refuse_by_name_before_any_write():
    key = _list(FAN)
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    branches = (({"user_lists": ["fans"]}, f"{_SEND_BRANCH}:audience_lists"),
                ({"online_only": True}, f"{_SEND_BRANCH}:filters"),
                ({"giphy_id": "g1"}, f"{_SEND_BRANCH}:extras"))
    for extra, reason in branches:
        assert await _run(_listed(key, **extra), env) == ("skipped", reason), extra
        assert _post(_route(key, **extra), env, f"op-branch-{reason}") == (501, reason), extra
        if "user_lists" not in extra:
            assert _shim_refusal(key, extra) == reason, extra
    _no_side_effects(start, ledger)


def _shim_call(key: str, extra: dict | None = None, *, digest: str | None = None, text: str = "hey all",
               before=lambda _k: None) -> dict:
    budget = send_tripwire.Budget("op-shim", lambda: None, send_ops.digest(_wire_bytes(key, text)) if digest is None
                                  else digest)
    token = send_tripwire.claim.set(budget)
    try:
        check = BroadcastCheck(lambda k: (before(k), None))
        return fanvue_backend.get_client(A).send_mass_message(text, user_lists=[_alias("list", key)],
                                                              **(extra or {}), _before_broadcast=check)
    finally:
        send_tripwire.claim.reset(token)


def _shim_refusal(key: str, extra: dict) -> str:
    try:
        _shim_call(key, extra)
    except FanvueRefused as e:
        return str(e.reason)
    raise AssertionError("the Shim sent a refused Branch")


def case_a_headerless_manual_fanvue_mass_send_is_refused_by_name_with_zero_side_effects():
    key = _list(FAN)
    start, ledger = len(FAKE.requests), len(_ledger())
    status, detail = _post(_route(key), _grant(key, FAN))
    assert (status, detail["error"]) == (409, "no_anchor"), (status, detail)
    _no_side_effects(start, ledger)


async def case_a_list_grant_narrows_sends_to_its_list_even_when_another_list_holds_only_a_granted_fan():
    granted, other = _list(FAN), _list(FAN)
    env, start, ledger, runs = _grant(granted, FAN), len(FAKE.requests), len(_ledger()), await _runs()
    assert await _run(_listed(other), env) == ("skipped", _SEND)
    assert _post(_route(other), env, "op-other-list") == (501, _SEND)
    _no_side_effects(start, ledger)
    assert await _runs() == runs


def case_a_second_granted_fan_or_a_custom_list_gone_after_the_pre_claim_read_refuses_before_the_post():
    real = fanvue_backend.Shim._custom_audience
    for n, extra in enumerate((FAN2, None)):
        key = _list(FAN)
        env, start = _grant(key, FAN, FAN2), len(FAKE.requests)

        @_in_claim
        def _custom_audience(self, *a, **kw):
            members = FAKE.creators[A].custom_lists[key]["members"]
            if extra and extra not in members:
                members.append(extra)
            if extra is None and FAKE.creators[A].custom_lists.pop(key, None):
                FAKE.add_dynamic_list(A, key, "now dynamic", (FAN,))
            return real(self, *a, **kw)
        with _custom_audience:
            assert _post(_route(key), env, f"op-grows-{n}") == (501, _SEND if extra else _GONE), n
        assert _posts(start) == [] and _writes(start) == []
        assert _ledger()[-1][1] == "refused" and mass_queue_api._send_keys == {}


async def case_granted_single_member_list_reaches_the_fake_once_with_exactly_its_members():
    key = _list(FAN)
    env = _grant(key, FAN)
    for via in ("runner", "route"):
        start, runs = len(FAKE.requests), len(await _runs())
        if via == "runner":
            got = await _run(_listed(key, text=f"hey {via}"), env)
            assert got == ("ok", None), got
        else:
            status, out = _post(_route(key, text=f"hey {via}"), env, "op-granted")
            assert status == 200 and out["success"] is True, out
        posts = _posts(start)
        assert len(posts) == 1 and len(_writes(start)) == 1, [(r["method"], r["path"]) for r in _writes(start)]
        assert posts[0]["body"] == _wire_bytes(key, f"hey {via}"), posts[0]["body"]
        op, state = _ledger()[-1]
        assert state == "sent" and posts[0]["headers"]["Idempotency-Key"] == op, (op, state)
        assert _digest(op) == hashlib.sha256(posts[0]["body"]).hexdigest(), via
        mass = FAKE.creators[A].masses[-1]
        assert FAKE.mass_recipients[mass["uuid"]] == [FAN] and mass["recipientCount"] == 1
        assert [r[0] for r in (await _runs())[runs:]] == [MASS_RUN_OK], (via, runs, await _runs())
    start = len(FAKE.requests)
    replay = _post(_route(key, text="hey route"), env, "op-granted")
    assert replay[0] == 200 and replay[1]["id"] == out["id"] and _writes(start) == [], (replay, out)


async def case_cell_mode_sends_once_through_the_ledger_claim_and_refuses_a_cell_that_does_not_own_the_creator():
    key = _list(FAN)
    cell = {**_grant(key, FAN), "OI_CELL_MAP": "/nonexistent/placement.json", "OI_ACCOUNTS": f"fanvue:{A}",
            "OI_EPOCH": "1"}
    for env, want in (({**cell, "OI_ACCOUNTS": "fanvue:someone_else"}, (403, "not your account")),
                      ({**cell, "OI_EPOCH": "0"}, (409, "not_owner")),
                      ({**cell, "OI_CELL_SEND_PERMIT": "/nonexistent/permit.json"}, (503, "writes_paused"))):
        start, ledger = len(FAKE.requests), _ledger()
        with patch.dict(os.environ, env):
            r = _http.post("/api/of/v2/messages/queue", headers={"X-Account-Id": A, "X-Op-Id": "op-cell-refused"},
                           json=_route(key, text="hey refused cell"))
        assert r.status_code == want[0] and want[1] in r.text, (r.status_code, r.text)
        assert _writes(start) == [] and _ledger() == ledger, want
    for via in ("route", "runner"):
        start, ledger = len(FAKE.requests), _ledger()
        if via == "route":
            status, out = _post(_route(key, text="hey cell"), cell, "op-cell")
            assert status == 200 and out["success"] is True, out
        else:
            assert await _run(_listed(key, text="hey cell runner"), cell) == ("ok", None)
        posts = _posts(start)
        assert len(posts) == 1 and len(_writes(start)) == 1, [(r["method"], r["path"]) for r in _writes(start)]
        op, state = _ledger()[-1]
        assert len(_ledger()) == len(ledger) + 1 and state == "sent", _ledger()
        assert posts[0]["headers"]["Idempotency-Key"] == op, op
    start = len(FAKE.requests)
    replay = _post(_route(key, text="hey cell"), cell, "op-cell")
    assert replay[0] == 200 and replay[1]["id"] == out["id"] and _writes(start) == [], (replay, out)


def case_membership_or_grant_drift_after_a_429_refuses_the_retry_before_a_second_post():
    pair, granted_pair, revoked = _list(FAN), _list(FAN), _list(FAN)
    for n, (key, drift, fans) in enumerate((
            (pair, lambda _env: FAKE.creators[A].custom_lists[pair]["members"].append(FAN2), (FAN,)),
            (granted_pair, lambda _env: FAKE.creators[A].custom_lists[granted_pair]["members"].append(FAN2),
             (FAN, FAN2)),
            (revoked, lambda env: env.update(PLATFORM_LIVE_CHECK=""), (FAN,)))):
        env, start = _grant(key, *fans), len(FAKE.requests)
        FAKE.fail(429, {"message": "slow down"}, path=MASS_PATH, headers={"Retry-After": "1"})
        with patch.dict(os.environ, env), _after_mass_post(lambda _a: drift(os.environ)):
            status, detail = _http_post_env(_route(key, text=f"drift {n}"), f"op-drift-{n}")
        assert (status, detail) == (501, _SEND), (n, status, detail)
        assert len(_posts(start)) == 1 and _ledger()[-1][1] == "refused", (n, _ledger()[-1])
        assert mass_queue_api._send_keys == {}


def case_grant_revoked_while_a_401_refreshes_refuses_the_retry_before_a_second_post():
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    FAKE.fail(401, {"message": "expired"}, path=MASS_PATH)
    with patch.dict(os.environ, env), _after_mass_post(lambda _a: os.environ.update(PLATFORM_LIVE_CHECK="")):
        status, detail = _http_post_env(_route(key, text="refresh"), "op-401")
    assert (status, detail) == (501, _SEND), (status, detail)
    assert len(_posts(start)) == 1 and _ledger()[-1][1] == "refused", _ledger()[-1]


def case_a_member_added_during_the_retry_after_sleep_refuses_with_no_post_after_the_sleep():
    key = _list(FAN)
    env, start, api = _grant(key, FAN), len(FAKE.requests), fanvue_backend.get_client(A).api
    real = api.sleep

    def sleep(s: float) -> None:
        members = FAKE.creators[A].custom_lists[key]["members"]
        if FAN2 not in members:
            members.append(FAN2)
        real(s)
    FAKE.fail(429, {"message": "slow down"}, path=MASS_PATH, headers={"Retry-After": "1", "X-RateLimit-Scope": "route"})
    with patch.object(api, "sleep", sleep):
        assert _post(_route(key, text="slept"), env, "op-slept") == (501, _SEND)
    assert len(_posts(start)) == 1 and _deliveries("slept") == 0 and _ledger()[-1][1] == "refused", _ledger()[-1]
    assert mass_queue_api._send_keys == {}


def case_a_member_added_while_exclusions_refresh_is_seen_by_the_final_member_read():
    key = _list(FAN)
    env, start, real, calls = _grant(key, FAN), len(FAKE.requests), mass_queue_api._resolve_audience, []

    async def resolve(aid, body):
        calls.append(aid)
        if len(calls) > 1 and FAN2 not in (members := FAKE.creators[A].custom_lists[key]["members"]):
            members.append(FAN2)
        return await real(aid, body)
    with patch.object(mass_queue_api, "_resolve_audience", resolve):
        assert _post(_route(key, text="refreshed"), env, "op-refreshed") == (501, f"{_SEND_BRANCH}:audience_changed")
    assert len(calls) == 2 and _posts(start) == [] and _deliveries("refreshed") == 0, calls
    assert _ledger()[-1][1] == "refused", _ledger()[-1]


def case_admission_giving_up_on_a_first_attempt_lands_the_op_not_sent_and_reclaimable():
    import fanvue_client

    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    with patch.object(fanvue_client, "RECHECK_FRESH_S", -1.0):
        assert _post(_route(key, text="gave up"), env, "op-gave-up") == (
            503, {"upstream_status": None, "upstream_body": "admission",
                  "message": "Fanvue is busy, try again in a minute"})
    assert _posts(start) == [] and _deliveries("gave up") == 0 and _ledger()[-1][1] == "refused", _ledger()[-1]
    assert _post(_route(key, text="gave up"), env, "op-gave-up")[0] == 200
    assert len(_posts(start)) == 1 and _deliveries("gave up") == 1


def case_the_final_member_read_holds_no_send_slot_so_one_free_slot_never_deadlocks():
    from fanvue_client import IN_FLIGHT

    key, client = _list(FAN), fanvue_backend.get_client(A)
    admission, seen, done = client.api.admission(), [], []

    def before(_k: str) -> None:
        seen.append(admission.in_flight)
        client.list_audience(_alias("list", key))

    with admission._lock:
        admission.in_flight += IN_FLIGHT - 2
    try:
        start = len(FAKE.requests)
        worker = threading.Thread(target=lambda: done.append(_shim_call(key, text="one slot", before=before)),
                                  daemon=True)
        worker.start()
        worker.join(15)
        assert not worker.is_alive() and done and done[0]["success"], (seen, done)
    finally:
        with admission._lock:
            admission.in_flight -= IN_FLIGHT - 2
    assert seen == [IN_FLIGHT - 2] and len(_posts(start)) == 1 and _deliveries("one slot") == 1, seen


def _http_post_env(body: dict, op: str) -> tuple[int, object]:
    r = _http.post("/api/of/v2/messages/queue", headers={"X-Account-Id": A, "X-Op-Id": op}, json=body)
    out = r.json()
    return r.status_code, out.get("detail", out) if r.status_code >= 400 else out


def case_a_429_retry_resends_the_same_key_and_bytes_and_a_409_second_answer_is_uncertain():
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    FAKE.fail(429, {"message": "slow down"}, path=MASS_PATH, headers={"Retry-After": "1"})
    FAKE.fail(409, {"message": "in progress"}, path=MASS_PATH)
    status, detail = _post(_route(key, text="key twice"), env, "op-409")
    posts = _posts(start)
    assert len(posts) == 2, posts
    assert posts[0]["headers"]["Idempotency-Key"] == posts[1]["headers"]["Idempotency-Key"] == _ledger()[-1][0]
    assert posts[0]["body"] == posts[1]["body"] and posts[0]["body"], posts
    assert detail["op_state"] == "uncertain" and _ledger()[-1][1] == "uncertain", (status, detail)
    again = len(FAKE.requests)
    assert _post(_route(key, text="key twice"), env, "op-409")[1]["error"] == "op_uncertain"
    assert _posts(again) == []
    _resolve_all()


def case_the_fake_replays_a_reused_key_and_answers_409_to_a_changed_body():
    key, client = _list(FAN), fanvue_backend.get_client(A)
    body = _wire(key, "direct")
    first = client.api.request("POST", MASS_PATH, json=body, idempotency_key="k-direct")
    assert client.api.request("POST", MASS_PATH, json=body, idempotency_key="k-direct") == first
    assert sum(m["uuid"] == first["uuid"] for m in FAKE.creators[A].masses) == 1
    try:
        client.api.request("POST", MASS_PATH, json={**body, "text": "changed"}, idempotency_key="k-direct")
    except FanvueInProgress as e:
        assert e.status == 409
    else:
        raise AssertionError("a reused key with a changed body was accepted")


async def case_an_ambiguous_answer_after_the_send_is_uncertain_and_never_posted_again():
    for n, fault in enumerate((requests.exceptions.ReadTimeout("read timed out"), 502)):
        key = _list(FAN)
        env, start, masses = _grant(key, FAN), len(FAKE.requests), len(FAKE.creators[A].masses)
        FAKE.fail(fault, {"message": "bad gateway"} if fault == 502 else None, path=MASS_PATH, after=True)
        status, detail = _post(_route(key), env, f"op-lost-{n}")
        assert detail["op_state"] == "uncertain" and _ledger()[-1][1] == "uncertain", (fault, status, detail)
        assert _post(_route(key), env, f"op-lost-{n}")[1]["error"] == "op_uncertain"
        assert len(_posts(start)) == 1 and len(FAKE.creators[A].masses) == masses + 1, fault
        assert (await _runs())[-1] == (MASS_RUN_RUNNING, None)
        _resolve_all()
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    FAKE.fail(requests.exceptions.ReadTimeout("read timed out"), path=MASS_PATH, after=True)
    assert (await _run(_listed(key), env))[0] == "error"
    assert _ledger()[-1][1] == "uncertain" and len(_posts(start)) == 1
    _resolve_all()


def _deliveries(text: str) -> int:
    return sum(FAN in FAKE.mass_recipients.get(m["uuid"], []) for m in FAKE.creators[A].masses if m.get("text") == text)


def case_an_accepted_send_whose_answer_is_lost_delivers_once_across_every_retry():
    key = _list(FAN)
    env, start, text = _grant(key, FAN), len(FAKE.requests), "lost once"
    FAKE.fail(requests.exceptions.ReadTimeout("read timed out"), path=MASS_PATH, after=True)
    assert _post(_route(key, text=text), env, "op-lost-retry")[1]["op_state"] == "uncertain"
    assert _deliveries(text) == 1 and len(_posts(start)) == 1
    for _ in range(2):
        assert _post(_route(key, text=text), env, "op-lost-retry")[1]["error"] == "op_uncertain"
    assert len(_posts(start)) == 1
    op = _ledger()[-1][0]
    send_ops.resolve(A, op, False, "test")
    mass_queue_api._send_keys.clear()
    status, out = _post(_route(key, text=text), env, "op-lost-retry")
    posts = _posts(start)
    assert status == 200 and len(posts) == 2 and posts[0]["body"] == posts[1]["body"], (status, out)
    assert posts[0]["headers"]["Idempotency-Key"] == posts[1]["headers"]["Idempotency-Key"] == op
    assert _deliveries(text) == 1 and dict(_ledger())[op] == "sent", _deliveries(text)


def case_a_refused_or_not_sent_op_never_reclaims_with_a_changed_body_or_list():
    key, other = _list(FAN), _list(FAN)
    env = {"PLATFORM_LIVE_CHECK": f"{_grant(key, FAN)['PLATFORM_LIVE_CHECK']},"
                                  f"{A}:send_mass_message:list={_alias('list', other)}"}
    real = fanvue_backend.Shim._custom_audience

    @_in_claim
    def _custom_audience(self, *a, **kw):
        if FAN2 not in FAKE.creators[A].custom_lists[key]["members"]:
            FAKE.creators[A].custom_lists[key]["members"].append(FAN2)
        return real(self, *a, **kw)
    with _custom_audience:
        assert _post(_route(key, text="first"), env, "op-reclaim") == (501, _SEND)
    FAKE.creators[A].custom_lists[key]["members"].remove(FAN2)
    op, state = _ledger()[-1]
    assert state == "refused" and _digest(op) == send_ops.digest(_wire_bytes(key, "first"))
    start = len(FAKE.requests)
    for changed in (_route(key, text="changed"), _route(other, text="first")):
        status, detail = _post(changed, env, "op-reclaim")
        assert (status, detail["error"]) == (409, "op_conflict"), (changed, status, detail)
    assert _posts(start) == [] and dict(_ledger())[op] == "refused" and _digest(op) == send_ops.digest(
        _wire_bytes(key, "first"))
    status, out = _post(_route(key, text="first"), env, "op-reclaim")
    assert status == 200 and len(_posts(start)) == 1 and dict(_ledger())[op] == "sent", (status, out)
    FAKE.fail(requests.exceptions.ReadTimeout("read timed out"), path=MASS_PATH, after=True)
    assert _post(_route(key, text="lost"), env, "op-not-sent")[1]["op_state"] == "uncertain"
    lost = _ledger()[-1][0]
    send_ops.resolve(A, lost, False, "test")
    mass_queue_api._send_keys.clear()
    start = len(FAKE.requests)
    assert _post(_route(other, text="lost"), env, "op-not-sent")[1]["error"] == "op_conflict"
    assert _posts(start) == [] and dict(_ledger())[lost] == "resolved_not_sent"


def case_the_shim_refuses_a_wire_body_that_is_not_the_one_the_op_was_claimed_for():
    key = _list(FAN)
    start = len(FAKE.requests)
    try:
        _shim_call(key, digest=send_ops.digest(_wire_bytes(key, "other text")))
    except FanvueBroadcastPreparationFailed as e:
        assert e.code == "op_body_mismatch", e.code
    else:
        raise AssertionError("a mismatched body reached the wire")
    assert _writes(start) == []


@contextlib.contextmanager
def _dead_member_read():
    real = fanvue_backend.Shim._get

    def _get(self, path, *a, **kw):
        if path == _MEMBERS:
            raise FanvueAuthDead("GET", path, 401, "revoked")
        return real(self, path, *a, **kw)
    with patch.object(fanvue_backend.Shim, "_get", _get):
        yield


async def case_auth_death_on_the_member_read_surfaces_as_reauth_through_the_route_and_the_shim():
    import account_health

    key = _list(FAN)
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    with _dead_member_read():
        status, detail = _post(_route(key), env, "op-dead-read")
    assert (status, detail) == (502, fanvue_backend.REAUTH_REQUIRED), (status, detail)
    assert await account_health.is_session_dead(A)
    await account_health.clear_session_dead(A)
    _no_side_effects(start, ledger)
    reader = fanvue_backend.get_client(A)
    with _dead_member_read():
        try:
            _shim_call(key, before=lambda _k: reader.list_audience(_alias("list", key)) and None)
        except FanvueAuthDead:
            pass
        else:
            raise AssertionError("auth death on the member read was swallowed")
    assert _writes(start) == []


def case_a_member_row_without_a_uuid_bad_paging_or_a_missing_custom_list_refuses_with_zero_posts():
    edits = {"row without uuid": (lambda page: page["data"].append({"handle": "ghost"}), _INCOMPLETE),
             "row uuid not a uuid": (lambda page: page["data"].append({"uuid": "nope"}), _INCOMPLETE),
             "no nextCursor": (lambda page: page.pop("nextCursor"), _INCOMPLETE),
             "nextCursor not a string": (_first_page(lambda page: page.update(nextCursor=7)), _INCOMPLETE),
             "nextCursor empty": (_first_page(lambda page: page.update(nextCursor="")), _INCOMPLETE),
             "data not a list": (lambda page: page.update(data={"uuid": FAN}), _INCOMPLETE)}
    for name, (edit, reason) in edits.items():
        key = _list(FAN)
        env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
        with _member_pages(edit, key):
            assert _post(_route(key), env, f"op-paging-{name}") == (501, reason), name
        _no_side_effects(start, ledger)
    key = _list(FAN)
    FAKE.creators[A].custom_lists.pop(key)
    FAKE.add_dynamic_list(A, key, "dynamic twin", (FAN,))
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    assert _post(_route(key), env, "op-dynamic") == (501, _GONE)
    _no_side_effects(start, ledger)
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    real = FAKE.handle

    def malformed_in_claim(method, url, **kw):
        answer = real(method, url, **kw)
        if send_tripwire.claim.get() is not None and url.split("?")[0].endswith(f"/custom/{key}"):
            page = answer.json()
            page["data"].append({"handle": "ghost"})
            answer.content = json.dumps(page).encode()
        return answer
    with patch.object(FAKE, "handle", malformed_in_claim):
        assert _post(_route(key), env, "op-paging-in-claim") == (501, _INCOMPLETE)
    assert _posts(start) == [] and _ledger()[-1][1] == "refused", _ledger()[-1]
    mass_queue_api._send_keys.clear()


async def case_an_unknown_list_alias_answers_404_on_the_route_and_fails_the_runner_with_zero_ledger_rows():
    key = _list(FAN)
    env, start, ledger = _grant(key, FAN), len(FAKE.requests), len(_ledger())
    status, detail = _post({"text": "hey all", "user_lists": ["999999"]}, env, "op-unknown-alias")
    assert (status, detail) == (404, {"upstream_status": 404, "upstream_body": "unknown_alias", "message":
                                      "This isn't on this creator's Fanvue anymore. Refresh the page."}), (status, detail)
    _no_side_effects(start, ledger)
    outcome = await _run({**_listed(key), "user_lists": ["999999"]}, env)
    assert outcome == ("error", None), outcome
    _no_side_effects(start, ledger)


def case_a_process_crash_between_the_post_and_the_ledger_write_never_posts_again_after_restart():
    key = _list(FAN)
    report = _DIR / "crash-child.json"
    child = {"dir": str(_DIR), "db": str(_harness.DB_PATH), "key": key, "report": str(report),
             "env": _grant(key, FAN)}
    live = GrantStore(fanvue_backend.session_path(A)).load().tokens
    child.update(access=live.access_token, refresh=live.refresh_token)
    done = subprocess.run([sys.executable, __file__], env={**os.environ, "T44_CRASH_CHILD": json.dumps(child)},
                          capture_output=True, text=True, timeout=180)
    assert done.returncode == 9, (done.returncode, done.stdout[-2000:], done.stderr[-4000:])
    seen = json.loads(report.read_text())
    assert seen["posts"] == 1 and seen["body"] == _wire_bytes(key, "crash").decode(), seen
    assert seen["status"] == 201 and seen["recipients"] == [FAN] and seen["answer"]["uuid"] == seen["mass"], seen
    op = send_ops.op_id("fanvue", A, "manual_mass_send", "mass", "op-crash")
    assert dict(_ledger())[op] == "claimed"
    _harness.send_restart(f"sqlite:///{_harness.DB_PATH}")
    asyncio.run(_boot())
    assert dict(_ledger())[op] == "uncertain"
    start = len(FAKE.requests)
    status, detail = _post(_route(key, text="crash"), child["env"], "op-crash")
    assert (status, detail["error"]) == (409, "op_uncertain"), (status, detail)
    assert _posts(start) == []
    _resolve_all()


def _crash_child() -> None:
    _list(FAN, key=_CHILD["key"])

    def die(answer):
        posts, mass = _posts(0), FAKE.creators[A].masses[-1]["uuid"]
        Path(_CHILD["report"]).write_text(json.dumps({
            "posts": len(posts), "body": posts[-1]["body"].decode(), "status": answer.status_code,
            "answer": answer.json(), "mass": mass, "recipients": FAKE.mass_recipients[mass]}))
        os._exit(9)
    with patch.dict(os.environ, _CHILD["env"]), _after_mass_post(die):
        _http_post_env(_route(_CHILD["key"], text="crash"), "op-crash")
    os._exit(3)


async def case_an_unknown_smart_slug_or_a_failed_list_lookup_refuses_before_the_post():
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    smart = str(fanvue_ids.to_alias(A, "list", "lapsed_vips"))
    smart_env = {"PLATFORM_LIVE_CHECK": f"{A}:send_mass_message:list={smart},"
                                        f"{A}:send_mass_message:fan={_alias('fan', FAN)}"}
    ledger = len(_ledger())
    assert _post({"text": "hey", "user_lists": [smart]}, smart_env, "op-smart") == (501, _LIST_KIND)
    assert _posts(start) == [] and len(_ledger()) == ledger and mass_queue_api._send_keys == {}
    runs = await _runs()
    assert await _run({"text": "hey", "user_lists": [smart], "exclude_replied_hours": 0,
                       "exclude_inbound_hours": 0}, smart_env) == ("skipped", _LIST_KIND)
    assert _posts(start) == [] and len(_ledger()) == ledger and await _runs() == runs
    token = send_tripwire.claim.set(send_tripwire.Budget("op-shim-smart", lambda: None, "x"))
    try:
        fanvue_backend.get_client(A).send_mass_message("hey", user_lists=[smart],
                                                       _before_broadcast=BroadcastCheck(lambda _k: (None, None)))
    except FanvueRefused as e:
        assert e.reason == _LIST_KIND, e.reason
    else:
        raise AssertionError("the Shim sent to an unknown smart list")
    finally:
        send_tripwire.claim.reset(token)

    @_in_claim
    def _custom_audience(self, *a, **kw):
        raise requests.exceptions.ConnectionError("reset")
    with _custom_audience:
        status, detail = _post(_route(key), env, "op-prep-fail")
    assert _posts(start) == [] and _ledger()[-1][1] == "refused", (status, detail, _ledger()[-1])
    reader = fanvue_backend.get_client(A)
    try:
        with _custom_audience:
            _shim_call(key, before=lambda _k: reader.list_audience(_alias("list", key)) and None)
    except FanvueBroadcastPreparationFailed as e:
        assert isinstance(e, FanvueAPIError) and e.code == "preparation_failed"
    else:
        raise AssertionError("a failed list lookup reached the wire")
    _resolve_all()


async def case_an_accepted_201_without_a_mass_uuid_is_uncertain_and_never_posted_again():
    key = _list(FAN)
    env, start = _grant(key, FAN), len(FAKE.requests)
    FAKE.fail(201, {"status": "sent"}, path=MASS_PATH, after=True)
    status, detail = _post(_route(key, text="no uuid"), env, "op-no-uuid")
    assert detail["op_state"] == "uncertain" and _ledger()[-1][1] == "uncertain", (status, detail)
    assert _post(_route(key, text="no uuid"), env, "op-no-uuid")[1]["error"] == "op_uncertain"
    assert len(_posts(start)) == 1 and _deliveries("no uuid") == 1
    _resolve_all()
    FAKE.fail(201, {"status": "sent"}, path=MASS_PATH, after=True)
    assert (await _run(_listed(key, text="no uuid runner"), env))[0] == "error"
    assert _ledger()[-1][1] == "uncertain" and len(_posts(start)) == 2
    _resolve_all()


def _age(op: str, hours: int) -> None:
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c, c:
        c.execute("UPDATE send_ops SET created_at=strftime('%Y-%m-%d %H:%M:%f','now',?) WHERE account=? AND op_id=?",
                  (f"-{hours} hours", A, op))


def case_a_not_sent_op_past_the_idempotency_key_retention_refuses_reclaim_by_name():
    key = _list(FAN)
    env, text, start = _grant(key, FAN), "key expired", len(FAKE.requests)
    FAKE.fail(requests.exceptions.ReadTimeout("read timed out"), path=MASS_PATH, after=True)
    assert _post(_route(key, text=text), env, "op-expired")[1]["op_state"] == "uncertain"
    op = _ledger()[-1][0]
    send_ops.resolve(A, op, False, "test")
    mass_queue_api._send_keys.clear()
    for hours in (24, 23):
        _age(op, hours)
        again = len(FAKE.requests)
        status, detail = _post(_route(key, text=text), env, "op-expired")
        assert (status, detail["error"]) == (409, "op_key_expired"), (hours, status, detail)
        assert _posts(again) == [] and dict(_ledger())[op] == "resolved_not_sent" and mass_queue_api._send_keys == {}
    _age(op, 22)
    status, out = _post(_route(key, text=text), env, "op-expired")
    assert status == 200 and len(_posts(start)) == 2 and dict(_ledger())[op] == "sent", (status, out)
    assert _deliveries(text) == 1


def case_a_bare_fan_set_audience_never_passes_a_list_method_gate():
    grants = f"{A}:send_mass_message:list=L1,{A}:send_mass_message:fan=1,{A}:send_message:fan=1"
    with patch.dict(os.environ, {"PLATFORM_LIVE_CHECK": grants}):
        assert live_check(A, "send_mass_message", frozenset({"1"})) == _SEND
        assert live_check(A, "send_message", frozenset({"1"})) is None


async def case_a_banned_word_blocks_the_runner_and_every_route_digests_the_bytes_it_posts():
    key = _list(FAN)
    env, text = _grant(key, FAN), "hey spicy"
    async with get_session() as s:
        uid = (await s.execute(select(UserAccount.user_id).where(UserAccount.account_id == A))).scalar_one()
        s.add(SensitiveWord(agency_user_id=uid, word="spicy", word_key="spicy"))
    try:
        start, ledger = len(FAKE.requests), len(_ledger())
        got = await _run(_listed(key, text=text), env)
        assert got == ("ok", "banned_words"), got
        _no_side_effects(start, ledger)
        status, out = _post(_route(key, text=text), env, "op-banned")
        posts = _posts(start)
        assert status == 200 and len(posts) == 1 and posts[0]["body"] == _wire_bytes(key, text), (status, out)
        assert _digest(_ledger()[-1][0]) == hashlib.sha256(posts[0]["body"]).hexdigest()
        masked = automations.send_mass_message.load_banned_words

        async def mask(account_id):
            return (await masked(account_id))[0], "mask"
        with patch.object(automations.send_mass_message, "load_banned_words", mask):
            assert (await _run(_listed(key, text=f"{text} masked"), env))[0] == "ok"
        posts = _posts(start)
        assert len(posts) == 2 and posts[1]["body"] == _wire_bytes(key, "hey s**** masked"), posts[1]["body"]
        assert _ledger()[-1][1] == "sent" and _digest(_ledger()[-1][0]) == hashlib.sha256(posts[1]["body"]).hexdigest()
    finally:
        async with get_session() as s:
            await s.execute(SensitiveWord.__table__.delete().where(SensitiveWord.word_key == "spicy"))


if __name__ == "__main__":
    if _CHILD:
        _crash_child()
    _harness.run()
