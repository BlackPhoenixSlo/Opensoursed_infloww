#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_single_dm_fence_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import ast  # noqa: E402
import importlib  # noqa: E402
import asyncio  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import automation_executor as ax  # noqa: E402
import automation_registry  # noqa: E402
import fanvue_backend  # noqa: E402
import platforms  # noqa: E402
import send_ops  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
import webhook_dispatch  # noqa: E402
from automations import full_ai_live  # noqa: E402
from db.models import Account, AutomationRule, AutomationRun, Fan, Message, ScheduledJob, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_client  # noqa: E402
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

_http = _harness.make_client()

SERVICE = Path(__file__).resolve().parents[1]
FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
FAN1, FAN2 = _uuid(0xF, 1), _uuid(0xF, 2)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_CELL = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_ACCOUNTS": f"fanvue:{A}", "OI_EPOCH": "1"}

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


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_fence", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_fence", "password": "pw"}).status_code == 200

_REAL_PACED = ax.of_write_paced


async def _unpaced(account_id, fn, **kw):
    return await _REAL_PACED(account_id, fn, **{**kw, "min_gap_s": 0.0, "pause_s": 0.0})


ax.of_write_paced = _unpaced


def _fan(fan_uuid: str) -> int:
    return fanvue_ids.to_alias(A, "fan", fan_uuid)


def _writes(start: int) -> list[tuple]:
    return [c for c in FAKE.calls[start:] if FAKE.effect(c) == "write"]


def _sent_to(start: int) -> list[str]:
    return [c[1].split("/")[3] for c in _writes(start) if c[1].endswith("/message")]


def _send_ops_rows() -> int:
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as db:
        return db.execute("SELECT COUNT(*) FROM send_ops WHERE account=?", (A,)).fetchone()[0]


async def _jobs() -> list[ScheduledJob]:
    async with get_session() as s:
        return list((await s.execute(select(ScheduledJob).where(ScheduledJob.account_id == A))).scalars())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _schedule(route: str, fan_uuid: str, text: str, *, op: str | None = None, paid: bool = False):
    headers = {"X-Account-Id": A, **({"X-Op-Id": op} if op else {})}
    priced = {"price": 5, "media_files": [1]} if paid else {}
    if route == "native":
        path, body = (f"/api/of/v2/chats/{_fan(fan_uuid)}/messages/scheduled",
                      {"text": text, "scheduled_date": _now(), **priced})
    else:
        path, body = "/api/of/v2/scheduled-sends", {"fan_id": _fan(fan_uuid), "run_at": _now(), "text": text, **priced}
    with patch.dict(os.environ, _CELL) if op else contextlib.nullcontext():
        return _http.post(path, headers=headers, json=body)


async def _schedule_effects(route: str, fan_uuid: str, **extra) -> tuple:
    start, jobs, claims = len(FAKE.calls), len(await _jobs()), _send_ops_rows()
    r = _schedule(route, fan_uuid, "later hello", **extra)
    return r, len(await _jobs()) - jobs, _send_ops_rows() - claims, FAKE.calls[start:]


async def case_with_no_grant_both_routes_enqueue_text_while_a_paid_schedule_refuses_on_either():
    queued = []
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
        for route in ("near", "native"):
            r, jobs, _claims, calls = await _schedule_effects(route, FAN1)
            assert (r.status_code, jobs, calls) == (200, 1, []), (route, r.text)
            queued.append(r.json()["job_id"])
            for op in (None, f"op-{uuid.uuid4().hex}"):
                paid, jobs, claims, calls = await _schedule_effects(route, FAN1, op=op, paid=True)
                assert (paid.status_code, paid.json(), jobs, claims, calls) == (
                    501, {"detail": "platform_lacks:send_media_message"}, 0, 0, []), (route, op, paid.text)
    async with get_session() as s:
        await s.execute(delete(ScheduledJob).where(ScheduledJob.id.in_(queued)))


async def _fire(job_id: int) -> tuple[dict, AutomationRun]:
    out = await ax.run_once(A, "scheduled_send")
    assert out.get("job_id") == job_id, out
    async with get_session() as s:
        return out, await s.get(AutomationRun, out["run_id"])


async def case_a_scheduled_job_fires_one_send_to_its_own_fan_with_no_grant():
    start = len(FAKE.calls)
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
        sent, run = await _fire(_schedule("near", FAN2, "for you").json()["job_id"])
    assert (sent["status"], run.status) == ("ok", "ok"), (sent, run.status)
    assert _sent_to(start) == [FAN2], _writes(start)


_EXECUTOR_MAX_MINUTES = int(re.search(r"export const EXECUTOR_MAX_MINUTES = (\d+);",
                                      (SERVICE.parent / "app/hooks/useSendMessage.ts").read_text()).group(1))


def _composer_schedule(fan_uuid: str, minutes: int, text: str, media: list[int], price: float, previews: list[int],
                       giphy_id: str | None = None):
    at = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()
    body = {"text": text, "locked_text": False, "price": price, "media_files": media}
    previews = previews if price > 0 else []
    if 0 < minutes <= _EXECUTOR_MAX_MINUTES:
        path, body = "/api/of/v2/scheduled-sends", {**body, "fan_id": _fan(fan_uuid), "run_at": at,
                                                      "previews": previews, "tagged_users": [], "giphy_id": giphy_id}
    else:
        path, body = (f"/api/of/v2/chats/{_fan(fan_uuid)}/messages/scheduled",
                      {**body, "scheduled_date": at, **({"previews": previews} if previews else {}),
                       **({"giphy_id": giphy_id} if giphy_id else {})})
    return path, _http.post(path, headers={"X-Account-Id": A, "X-Op-Id": f"op-{uuid.uuid4().hex}"}, json=body)


async def _due_now(job_id: int) -> None:
    async with get_session() as s:
        job = await s.get(ScheduledJob, job_id)
        job.run_at = datetime.utcnow() - timedelta(seconds=1)


async def case_a_composer_ppv_scheduled_near_or_far_fires_in_cents_once_granted_and_skips_at_fire_once_revoked():
    photo, photo2 = (fanvue_ids.to_alias(A, "media", _uuid(0x3, n)) for n in (1, 2))
    grant = {gate.LIVE_CHECK_ENV: f"{A}:send_media_message:fan={_fan(FAN2)}"}
    routes = {}
    for minutes in (2, 60):
        with patch.dict(os.environ, grant):
            path, job = _composer_schedule(FAN2, minutes, "later ppv", [photo, photo2], 4, [photo])
            assert job.status_code == 200, (minutes, job.text)
            routes[minutes] = path
            await _due_now(job.json()["job_id"])
            start = len(FAKE.calls)
            sent, run = await _fire(job.json()["job_id"])
        assert (sent["status"], run.status) == ("ok", "ok"), (minutes, sent, run.status)
        assert [c[2] for c in _writes(start)] == [{"text": "later ppv", "mediaUuids": [_uuid(0x3, 1), _uuid(0x3, 2)],
                                                   "price": 400, "mediaPreviewUuid": _uuid(0x3, 1)}], (
            minutes, _writes(start))
        with patch.dict(os.environ, grant):
            _path, job = _composer_schedule(FAN2, minutes, "later ppv", [photo, photo2], 4, [photo])
        await _due_now(job.json()["job_id"])
        start = len(FAKE.calls)
        with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
            skipped, _run = await _fire(job.json()["job_id"])
        assert (skipped["status"], skipped["reason"], _writes(start)) == (
            "skipped", "platform_lacks:send_media_message", []), (minutes, skipped)
    assert routes == {2: "/api/of/v2/scheduled-sends", 60: f"/api/of/v2/chats/{_fan(FAN2)}/messages/scheduled"}, routes


async def case_a_composer_gif_bad_price_or_bare_value_scheduled_near_or_far_refuses_before_any_job():
    photo, photo2 = (fanvue_ids.to_alias(A, "media", _uuid(0x3, n)) for n in (1, 2))
    jobs = len(await _jobs())
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:send_media_message:fan={_fan(FAN2)}"}):
        for minutes in (2, 60):
            _path, r = _composer_schedule(FAN2, minutes, "gif later", [], 0, [], giphy_id="never-read")
            assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:gif_lookup"}), (minutes, r.text)
            near = minutes <= _EXECUTOR_MAX_MINUTES
            path = "/api/of/v2/scheduled-sends" if near else f"/api/of/v2/chats/{_fan(FAN2)}/messages/scheduled"
            base = {"fan_id": _fan(FAN2), "run_at": _now()} if near else {"scheduled_date": _now()}
            for price in (3.001, 1e-8, 1e308, 2.99):
                r = _http.post(path, headers={"X-Account-Id": A}, json={**base, "text": "x", "price": price,
                                                                        "media_files": [photo, photo2], "previews": [photo]})
                assert (r.status_code, r.json()) == (501, {"detail": "platform_lacks:message_price"}), (path, price, r.text)
            for bare in ({"media_files": [True]}, {"media_files": [2.0]}, {"media_files": [photo, photo2], "previews": [True]},
                         {"media_files": [photo, photo2], "previews": [2.0]}, {"media_files": ["2.9"]},
                         {"media_files": [str(photo)]}):
                r = _http.post(path, headers={"X-Account-Id": A}, json={**base, "text": "x", "price": 5, **bare})
                assert r.status_code == 422, (path, bare, r.status_code, r.text)
    assert len(await _jobs()) == jobs


async def case_a_scheduled_send_of_processing_media_retries_and_posts_once_when_ready():
    processing = fanvue_ids.to_alias(A, "media", _uuid(0x3, 4))
    vault = next(v for v in FAKE.creators[A].vault if v["uuid"] == _uuid(0x3, 4))
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: f"{A}:send_media_message:fan={_fan(FAN2)}"}):
        _path, job = _composer_schedule(FAN2, 2, "when ready", [processing], 0, [])
        job_id = job.json()["job_id"]
        await _due_now(job_id)
        start = len(FAKE.calls)
        first, _run = await _fire(job_id)
        assert _writes(start) == [], (first, _writes(start))
        async with get_session() as s:
            row = await s.get(ScheduledJob, job_id)
            assert row.status == "pending", (first, row.status, row.last_error)
        vault["status"] = "ready"
        try:
            await _due_now(job_id)
            sent, run = await _fire(job_id)
        finally:
            vault["status"] = "processing"
    assert (sent["status"], run.status) == ("ok", "ok"), (sent, run.status)
    assert [c[2]["text"] for c in _writes(start)] == ["when ready"], _writes(start)


async def case_an_executor_run_of_an_opened_kind_is_admitted_at_p1_and_never_debits_the_p0_share():
    debits: list[tuple[bool, int, list[int]]] = []
    real = fanvue_client._Bucket.debit

    def debit(bucket, prio, cost, now):
        took = real(bucket, prio, cost, now)
        debits.append((bucket.shared, prio, took))
        return took

    job = _schedule("near", FAN1, "lane check").json()["job_id"]
    with patch.object(fanvue_client._Bucket, "debit", debit):
        sent, _run = await _fire(job)
    shared = [(prio, took) for is_shared, prio, took in debits if is_shared]
    assert sent["status"] == "ok" and shared, (sent, debits)
    assert all(prio == fanvue_client.P1 and took[fanvue_client.P0] == 0 and sum(took) for prio, took in shared), shared


async def case_with_no_grant_a_fans_dm_and_a_sweep_each_queue_a_live_full_ai_turn():
    swept_fan, hooked_fan = _uuid(0xF, 3), _uuid(0xF, 4)
    async with get_session() as s:
        rule = AutomationRule(account_id=A, name="Full AI Chat", kind="full_ai_chat", is_enabled=True,
                              steps_json="{}", trigger_json=json.dumps({"mode": "live"}))
        s.add(rule)
        for mid, fan_uuid, ago in ((9_501, swept_fan, 3), (9_502, hooked_fan, 4)):
            at = datetime.utcnow() - timedelta(minutes=ago)
            s.add(Fan(account_id=A, fan_id=_fan(fan_uuid), last_message_received_at=at))
            s.add(Message(account_id=A, fan_id=_fan(fan_uuid), message_id=mid, direction="in", body="hey you",
                          created_at=at))
    start = len(FAKE.calls)
    try:
        with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
            await webhook_dispatch._full_ai_hook(A, _fan(hooked_fan), 9_502)
            swept = await full_ai_live.sweep(A)
        queued = [json.loads(j.payload_json)["only_fan_ids"] for j in await _jobs() if j.kind == "full_ai_chat"]
        assert swept["queued"] == 1 and queued == [[_fan(hooked_fan)], [_fan(swept_fan)]], (swept, queued)
        assert _writes(start) == [], _writes(start)
    finally:
        async with get_session() as s:
            await s.execute(delete(ScheduledJob).where(ScheduledJob.account_id == A,
                                                       ScheduledJob.kind == "full_ai_chat"))
            await s.execute(delete(AutomationRule).where(AutomationRule.id == rule.id))


def _begin(fan_uuid: str, kind: str = "scheduled_send"):
    op = f"op-{uuid.uuid4().hex}"
    with patch.dict(os.environ, _CELL):
        return send_ops.begin("fanvue", A, send_ops.op_id("fanvue", A, kind, str(_fan(fan_uuid)), op), kind,
                              str(_fan(fan_uuid)), send_ops.digest({"op": op}))


async def case_with_no_grant_claim_admission_lets_each_opened_send_kind_claim_for_any_fan():
    opened = ("composer", "scheduled_send", "full_ai_live")
    assert all(send_ops.CAPABILITY[k] == "send_message" for k in opened), send_ops.CAPABILITY
    with patch.dict(os.environ, {gate.LIVE_CHECK_ENV: ""}):
        for kind in opened:
            for fan_uuid in (FAN1, FAN2):
                claim = _begin(fan_uuid, kind)
                assert isinstance(claim, send_ops.Claim), (kind, claim)
                claim.abort()


_WIRE = frozenset({"send_message", "post_message", "schedule_message"})
_HELPERS = frozenset({"send_dropping_bad_media", "send_dropping_bad_media_sync", "send_priced",
                      "materialize_via_message", "_enqueue_scheduled"})
_SEND_CHECKS = frozenset({"live_check_fan", "fan_refusal", "refuse_if_fan_lacks", "burst_refusal"})
_KIND_CHECKS: frozenset[str] = frozenset()
_OWN_SEND = {"of_sends.py:SendsMixin.send_message": "the OnlyFans client's own send; its callers are listed"}

SENDERS = {
    "server.py:send_message": ("check", "server.py:send_message", "live_check_fan"),
    "server.py:of_schedule_message": ("check", "server.py:of_schedule_message", "fan_refusal"),
    "server.py:create_scheduled_send": ("check", "server.py:create_scheduled_send", "fan_refusal"),
    "automations/scheduled_send.py:run": ("check", "automations/scheduled_send.py:run", "fan_refusal"),
    "automations/full_ai_live.py:_dm": ("check", "automations/full_ai_live.py:_run", "burst_refusal"),
    "automations/full_ai_live.py:send_ppv": ("check", "automations/full_ai_live.py:_io", "burst_refusal"),
    "automations/autoreply.py:run": ("check", "automations/autoreply.py:run", "burst_refusal"),
    "automations/reply_mass_funnel.py:_send_step": ("check", "automations/reply_mass_funnel.py:_walk_fan",
                                                    "burst_refusal"),
    "automations/send_welcome.py:_send_bubble": ("check", "automations/send_welcome.py:_welcome_one", "burst_refusal"),
    "automations/welcome_chatter_for_info.py:_send_closing_ppv": (
        "check", "automations/welcome_chatter_for_info.py:_turn_finish_lane", "burst_refusal"),
    "automations/welcome_chatter_for_info.py:_turn_send_bubbles": (
        "check", "automations/welcome_chatter_for_info.py:_turn", "burst_refusal"),
    "automations/welcome_chatter_for_info.py:_turn_send_sticker": (
        "check", "automations/welcome_chatter_for_info.py:_turn", "burst_refusal"),
    "automations/lifecycle_messages.py:sweep": ("check", "automations/lifecycle_messages.py:sweep", "burst_refusal"),
    "automations/lifecycle_messages.py:run_follow_up": ("check", "automations/lifecycle_messages.py:run_follow_up",
                                                        "burst_refusal"),
    "automations/nudge_online_fire.py:run": ("check", "automations/nudge_online_fire.py:run", "burst_refusal"),
    "automations/priority_mass.py:_leg": ("check", "automations/priority_mass.py:_leg", "burst_refusal"),
    "automations/purchase_followup.py:run": ("check", "automations/purchase_followup.py:run", "burst_refusal"),
    "automations/send_followup.py:run": ("check", "automations/send_followup.py:run", "burst_refusal"),
    "vault_upload.py:_send": ("shim", "materialize_via_message"),
}


_BASE_MODULES: dict[str, ast.Module] | None = None
_BASE_SUMMARY: dict[str, list[tuple[str, bool, frozenset[str]]]] = {}


def _module_summary(tree: ast.Module) -> list[tuple[str, bool, frozenset[str]]]:
    out = []
    for name, fn in _units(tree):
        direct = False
        helpers: set[str] = set()
        for n in ast.walk(fn):
            if isinstance(n, ast.Attribute):
                if n.attr in _WIRE:
                    direct = True
                elif n.attr in _HELPERS:
                    helpers.add(n.attr)
            elif isinstance(n, ast.Name):
                if n.id in _HELPERS:
                    helpers.add(n.id)
            elif isinstance(n, ast.Call) and (
                (_named(n.func) == "getattr" and len(n.args) > 1 and _const(n.args[1]) in _WIRE)
                or _queues_scheduled_send(n)
            ):
                direct = True
        if direct or helpers:
            out.append((name, direct, frozenset(helpers)))
    return out


def _modules() -> dict[str, ast.Module]:
    global _BASE_MODULES
    if _BASE_MODULES is None:
        base = {p.relative_to(SERVICE).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
                for p in sorted(SERVICE.rglob("*.py")) if "tests" not in p.relative_to(SERVICE).parts}
        for path, tree in base.items():
            _dealias(tree)
            _BASE_SUMMARY[path] = _module_summary(tree)
        _BASE_MODULES = base
    return dict(_BASE_MODULES)


_RAISES = frozenset({"refuse_if_fan_lacks"})
_SEND_STEPS = frozenset({"automated_sync", "automated"})


def _units(tree: ast.Module):
    loose = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            body = []
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{sub.name}", sub
                else:
                    body.append(sub)
            yield f"{node.name}.<body>", ast.Module(body=body, type_ignores=[])
        else:
            loose.append(node)
    yield "<module>", ast.Module(body=loose, type_ignores=[])


def _named(node: ast.AST) -> str | None:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None


def _const(node: ast.AST) -> object:
    return node.value if isinstance(node, ast.Constant) else None


def _queues_scheduled_send(node: ast.Call) -> bool:
    return _named(node.func) == "enqueue_job" and "scheduled_send" in (
        *map(_const, node.args), *(_const(k.value) for k in node.keywords if k.arg == "kind"))


def _sink(n: ast.AST, reach: set[str]) -> bool:
    if isinstance(n, ast.Attribute):
        return n.attr in reach
    if isinstance(n, ast.Name):
        return n.id in reach - _WIRE
    return isinstance(n, ast.Call) and (
        (_named(n.func) == "getattr" and len(n.args) > 1 and _const(n.args[1]) in _WIRE)
        or _queues_scheduled_send(n))


def _fn(sender: str) -> str:
    return sender.rpartition(":")[2].rpartition(".")[2]


class _Dealias(ast.NodeTransformer):
    def __init__(self, local: dict[str, str]):
        self.local = local

    def visit_Name(self, n: ast.Name) -> ast.AST:
        if n.id not in self.local:
            return n
        return ast.copy_location(ast.Attribute(ast.Name("<import>", ast.Load()), self.local[n.id], n.ctx), n)


def _dealias(tree: ast.Module) -> None:
    sinks = _WIRE | _HELPERS | {"enqueue_job"}
    local = {a.asname or a.name: a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
             for a in n.names if a.name in sinks and (a.asname or a.name in _WIRE)}
    if local:
        _Dealias(local).visit(tree)


def senders(modules: dict[str, ast.Module]) -> set[str]:
    summaries: list[tuple[str, list[tuple[str, bool, frozenset[str]]]]] = []
    for path, tree in modules.items():
        if _BASE_MODULES is not None and tree is _BASE_MODULES.get(path):
            summaries.append((path, _BASE_SUMMARY[path]))
        else:
            _dealias(tree)
            summaries.append((path, _module_summary(tree)))
    reach = set(_WIRE)
    while True:
        hits = {f"{path}:{name}" for path, units in summaries for name, direct, helpers in units
                if direct or (helpers & reach)}
        if (grown := reach | ({_fn(h) for h in hits} & _HELPERS)) == reach:
            return {h for h in hits if _fn(h) not in _HELPERS}
        reach = grown


def _unit(modules: dict[str, ast.Module], at: str) -> ast.AST:
    path, _, name = at.partition(":")
    return dict(_units(modules[path]))[name]


def _unread(fn: ast.AST) -> set[int]:
    loads = [(n.id, n.lineno) for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]
    unread = set()
    for st in ast.walk(fn):
        value = getattr(st, "value", None)
        if isinstance(st, ast.Expr) and isinstance(value, ast.Await):
            value = value.value
        if isinstance(st, ast.Expr) and isinstance(value, ast.Call):
            unread.add(id(value))
            continue
        if isinstance(st, ast.Expr) and isinstance(value, ast.NamedExpr):
            names, value = [value.target], value.value
        elif isinstance(st, (ast.Assign, ast.AnnAssign)) and value is not None:
            names = [t for target in getattr(st, "targets", None) or [st.target] for t in ast.walk(target)]
        else:
            continue
        read = {n.id for n in names if isinstance(n, ast.Name)} & {name for name, line in loads if line > st.end_lineno}
        if not read:
            unread.update(id(n) for n in ast.walk(value))
    return unread


def _used_check(fn: ast.AST, check: str) -> int | None:
    unread = _unread(fn)
    lines = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Call) and _named(n.func) == check
             and (check in _RAISES or id(n) not in unread)]
    return min(lines, default=None)


def _first_send(fn: ast.AST) -> int | None:
    reach = _WIRE | _HELPERS
    return min((n.lineno for n in ast.walk(fn) if _sink(n, reach)
                or (isinstance(n, ast.Call) and _named(n.func) in _SEND_STEPS)), default=None)


def _reaches(tree: ast.Module, start: str, goal: str) -> bool:
    refs: dict[str, set[str]] = {}
    for name, fn in _units(tree):
        refs.setdefault(name.rpartition(".")[2], set()).update(filter(None, map(_named, ast.walk(fn))))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for t in getattr(node, "targets", None) or [node.target]:
                base = t.value if isinstance(t, ast.Subscript) else t
                refs.setdefault(_named(base) or "", set()).update(filter(None, map(_named, ast.walk(node.value))))
    seen, todo = set(), [start]
    while todo:
        if (cur := todo.pop()) == goal:
            return True
        if cur not in seen:
            seen.add(cur)
            todo += refs.get(cur, ())
    return False


def _sender_kinds(sender: str) -> set[str]:
    path = sender.partition(":")[0]
    if not path.startswith("automations/"):
        return set()
    mod = importlib.import_module(path.removesuffix(".py").replace("/", "."))
    kinds = {k for k in automation_registry.registered_kinds()
             if automation_registry.get_automation(k).__module__ == mod.__name__}
    return kinds or ({mod.KIND} if hasattr(mod, "KIND") else set())


def _check_gap(modules: dict[str, ast.Module], sender: str, where: str, check: str,
               checks: frozenset[str] = _SEND_CHECKS) -> str | None:
    if (kinds := _sender_kinds(sender)) and not kinds & (platforms.FANVUE.open_kinds or frozenset()):
        return f"{sender}: {', '.join(sorted(kinds))} is closed on Fanvue; hold it"
    if check not in checks or (line := _used_check(_unit(modules, where), check)) is None:
        return f"{sender}: {where} does not act on the send check {check}"
    if where == sender:
        sent = _first_send(_unit(modules, sender))
        return None if sent is None or line < sent else f"{sender}: sends before its send check {check}"
    if where.partition(":")[0] != sender.partition(":")[0] or not _reaches(
            modules[where.partition(":")[0]], _fn(where), _fn(sender)):
        return f"{sender}: {where} does not lead to it"
    return None


def fence_gaps(modules: dict[str, ast.Module], registry: dict[str, tuple]) -> list[str]:
    found = senders(modules) - set(_OWN_SEND)
    gaps = [f"{s}: sends a DM with no gate named in SENDERS" for s in sorted(found - set(registry))]
    gaps += [f"{s}: in SENDERS but no longer sends" for s in sorted(set(registry) - found)]
    kinds = set(automation_registry.registered_kinds())
    shim = platforms.FANVUE.backend.Shim
    for sender, (how, *what) in sorted(registry.items()):
        if how == "check":
            if sender in found and (gap := _check_gap(modules, sender, *what)):
                gaps.append(gap)
        elif how == "held":
            for kind in what:
                if kind not in kinds or kind in (platforms.FANVUE.open_kinds or ()):
                    gaps.append(f"{sender}: {kind} is not held by Fanvue's open_kinds; name its send check")
        elif how == "refused":
            where, check, method = what
            if gate.classify(shim, method)[0] == "built":
                gaps.append(f"{sender}: Fanvue's Shim built {method}, so {check} lets it send; name its send check")
            elif sender in found and (gap := _check_gap(modules, sender, where, check, _KIND_CHECKS)):
                gaps.append(gap)
        elif how != "shim" or gate.classify(shim, what[0])[0] not in ("missing", "unsupported", "blocked"):
            gaps.append(f"{sender}: Fanvue's Shim does not refuse {what[0]}; name its send check")
    return gaps


def case_every_single_dm_sender_names_its_gate_on_fanvue():
    automation_registry.load_automation_plugins()
    assert fence_gaps(_modules(), SENDERS) == [], fence_gaps(_modules(), SENDERS)


def case_the_fence_names_a_new_sender_a_dropped_check_a_closed_kind_checked_an_opened_kind_and_a_lifted_shim_method():
    automation_registry.load_automation_plugins()
    modules = _modules()
    modules["automations/new_sender.py"] = ast.parse("def go(client):\n    client.send_message(1, 'hi')\n")
    modules["automations/scheduled_send.py"] = ast.parse(
        "async def run(account_id, payload, *, run_id):\n    client.send_message(1, 'hi')\n")
    assert fence_gaps(modules, SENDERS) == [
        "automations/new_sender.py:go: sends a DM with no gate named in SENDERS",
        "automations/scheduled_send.py:run: automations/scheduled_send.py:run does not act on the send check "
        "fan_refusal"], fence_gaps(modules, SENDERS)
    closed = platforms.FANVUE.open_kinds - {"purchase_followup"}
    with patch.object(platforms, "FANVUE", dataclasses.replace(platforms.FANVUE, open_kinds=closed)):
        assert fence_gaps(_modules(), SENDERS) == [
            "automations/purchase_followup.py:run: purchase_followup is closed on Fanvue; hold it"
        ], fence_gaps(_modules(), SENDERS)
    held = {**SENDERS, "automations/purchase_followup.py:run": ("held", "purchase_followup")}
    assert fence_gaps(_modules(), held) == [
        "automations/purchase_followup.py:run: purchase_followup is not held by Fanvue's open_kinds; name its "
        "send check"], fence_gaps(_modules(), held)
    with patch.object(platforms.FANVUE.backend.Shim, "materialize_via_message", lambda *_a, **_k: None):
        assert fence_gaps(_modules(), SENDERS) == [
            "vault_upload.py:_send: Fanvue's Shim does not refuse materialize_via_message; name its send check"]



_RUN = "async def run(account_id, payload, *, run_id):\n"
_DM = "async def _dm(client, look, text):\n    client.send_message(1, text)\n"


def case_the_fence_catches_a_late_or_ignored_check_and_every_hidden_send_shape():
    automation_registry.load_automation_plugins()

    def gaps(**swap: str) -> list[str]:
        modules = _modules()
        modules.update({f"automations/{k}.py": ast.parse(v) for k, v in swap.items()})
        return fence_gaps(modules, SENDERS)

    send, check = "    client.send_message(1, 'hi')\n", "fan_refusal(account_id, 'send_message', 1)\n"
    act = "    if refused:\n        return {}\n"
    assert gaps(scheduled_send=_RUN + send + "    refused = " + check + act) == [
        "automations/scheduled_send.py:run: sends before its send check fan_refusal"]
    assert gaps(scheduled_send=_RUN + "    " + check + send) == [
        "automations/scheduled_send.py:run: automations/scheduled_send.py:run does not act on the send check "
        "fan_refusal"]
    assert gaps(shape="def go(c):\n    getattr(c, 'send_message')(1, 'hi')\n"
                ) == ["automations/shape.py:go: sends a DM with no gate named in SENDERS"]
    assert gaps(shape="async def go(a):\n    await enqueue_job(a, kind='scheduled_send', payload={})\n"
                ) == ["automations/shape.py:go: sends a DM with no gate named in SENDERS"]
    assert gaps(shape="say = client.send_message\n"
                ) == ["automations/shape.py:<module>: sends a DM with no gate named in SENDERS"]
    assert gaps(shape="from job_queue import enqueue_job as put\nasync def go(a):\n    await put(a, 'scheduled_send')\n"
                ) == ["automations/shape.py:go: sends a DM with no gate named in SENDERS"]
    assert gaps(shape="from fanvue_client import send_message as say\ndef go(c):\n    say(c, 1, 'hi')\n"
                ) == ["automations/shape.py:go: sends a DM with no gate named in SENDERS"]
    assert gaps(scheduled_send=_RUN + "    refused = " + check + "    if payload:\n        return {}\n" + send) == [
        "automations/scheduled_send.py:run: automations/scheduled_send.py:run does not act on the send check "
        "fan_refusal"]
    assert gaps(scheduled_send=_RUN + "    refused = " + check + act + send) == []
    table = "async def _io(a, f):\n    if burst_refusal(a, f):\n        return\n    await SEND['ppv'](1)\n" \
            "async def send_ppv(client, look):\n    client.send_message(1, 'x')\nSEND = {}\nSEND['ppv'] = send_ppv\n"
    assert gaps(full_ai_live=table + "async def _run(a, f):\n    burst_refusal(a, f)\n" + _DM) == [
        "automations/full_ai_live.py:_dm: automations/full_ai_live.py:_run does not act on the send check "
        "burst_refusal"]
    assert gaps(full_ai_live=table + "async def _run(a, f):\n    return burst_refusal(a, f)\n" + _DM) == [
        "automations/full_ai_live.py:_dm: automations/full_ai_live.py:_run does not lead to it"]
    assert gaps(full_ai_live=table + "async def _run(a, f):\n    if burst_refusal(a, f):\n        return\n"
                "    await _dm(1, 2, 'hi')\n" + _DM) == []


if __name__ == "__main__":
    _harness.run()
