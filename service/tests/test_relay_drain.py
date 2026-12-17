#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import ast  # noqa: E402
import asyncio  # noqa: E402
import inspect  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from collections import Counter  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import delete  # noqa: E402

import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, ScheduledJob, User, UserAccount  # noqa: E402

_harness.make_client()
import relay_drain  # noqa: E402
import server  # noqa: E402

A = "520001"
PATH = "/_local/drain"
SERVICE = Path(__file__).resolve().parents[1]

account_registry.get_account = lambda aid: {"id": aid} if aid == A else None
account_registry.list_accounts = lambda: [{"id": A, "has_session": True}]
account_registry.is_account = lambda aid: aid == A
account_registry.account_ids = lambda: frozenset({A})
account_registry.get_active_account_id = lambda: A


async def _setup() -> None:
    async with get_session() as s:
        boss = User(id=uuid.uuid4().hex, username="boss", password="pw")
        s.add(boss)
        s.add(Account(id=A, nickname=A))
        await s.flush()
        s.add(UserAccount(user_id=boss.id, account_id=A))


asyncio.run(_setup())


def _reset(cap_s: float = 0.4, release_s: float = 120.0, floor_s: float = 0.1) -> None:
    ax._draining = False
    ax._final = False
    ax._drain_t0 = None
    ax._predrain_idle = False
    ax._sends_open.clear()
    ax._inflight_tasks.clear()
    ax._run_locks.clear()
    ax.DRAIN_S = cap_s
    ax.DRAIN_FLOOR_S = floor_s
    relay_drain.RELEASE_S = release_s
    if relay_drain._release is not None:
        relay_drain._release.cancel()
    relay_drain._state, relay_drain._drained, relay_drain._waited_s = "idle", False, 0.0
    relay_drain._wait = relay_drain._release = None
    if relay_drain._cut is not None:
        relay_drain._cut.cancel()
    relay_drain._cut, relay_drain._out_at, relay_drain._routed_at = None, None, 0.0


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, client=(host, 50123)),
                             base_url="http://test")


def _fake_run(hold_s: float, *, send: bool = False, key=("acc", "kind")) -> asyncio.Task:
    async def run():
        async with ax._run_locks[key]:
            if send:
                assert ax.begin_send()
            await asyncio.sleep(hold_s)
    t = asyncio.create_task(run())
    ax._inflight_tasks.add(t)
    t.add_done_callback(ax._inflight_tasks.discard)
    return t


async def case_guard_refuses_remote_and_forwarded() -> None:
    _reset()
    async with _client("10.0.0.7") as c:
        assert (await c.post(PATH)).status_code == 403
        assert (await c.get(PATH)).status_code == 403
    async with _client() as c:
        for hop in ({"X-Forwarded-For": "203.0.113.9"}, {"x-forwarded-host": "app.example"},
                    {"Forwarded": "for=1.2.3.4"}, {"Via": "1.1 caddy"}):
            assert (await c.post(PATH, headers=hop)).status_code == 403, hop
            assert (await c.get(PATH, headers=hop)).status_code == 403, hop
    assert not ax.draining(), "a refused call stopped claims"


async def case_drain_stops_claims_and_waits_inflight_run() -> None:
    _reset(cap_s=3.0)
    run = _fake_run(0.3, send=True)
    await asyncio.sleep(0)
    async with _client() as c:
        idle = (await c.get(PATH)).json()
        assert idle["state"] == "idle" and idle["drained"] is False, idle
        t0 = time.monotonic()
        r = await c.post(PATH)
        took = time.monotonic() - t0
    assert r.status_code == 200, r.text
    body = r.json()
    assert run.done(), "drain returned before the in-flight run finished"
    assert body["drained"] is True and body["state"] == "drained", body
    assert body["runs_inflight"] == 0 and body["claimed_sends"] == 0, body
    assert 0.25 <= body["waited_s"] <= 2.0 and took < 2.5, (body, took)
    assert set(body) >= {"drained", "waited_s", "runs_inflight", "claimed_sends"}, body
    assert ax.draining() and not ax.begin_send(), "executor still claims while drained"


async def case_get_reports_ledger_claims_or_none_when_unreadable() -> None:
    import send_ops
    _reset()
    real = send_ops.in_flight
    try:
        send_ops.in_flight = lambda: {"claimed": 2, "uncertain": 5}
        async with _client() as c:
            assert (await c.get(PATH)).json()["ledger_claims"] == 2
        send_ops.in_flight = lambda: (_ for _ in ()).throw(send_ops.sqlite3.OperationalError("locked"))
        async with _client() as c:
            assert (await c.get(PATH)).json()["ledger_claims"] is None
    finally:
        send_ops.in_flight = real


async def case_drain_caps_at_drain_s() -> None:
    _reset(cap_s=0.3)
    run = _fake_run(30, send=True)
    await asyncio.sleep(0)
    try:
        async with _client() as c:
            t0 = time.monotonic()
            body = (await c.post(PATH)).json()
            took = time.monotonic() - t0
        assert took < 1.5, f"drain ignored its cap: {took:.2f}s"
        assert body["drained"] is False and body["state"] == "drained", body
        assert body["runs_inflight"] == 1 and body["claimed_sends"] == 1, body
        assert not run.done(), "drain cancelled an in-flight run"
    finally:
        run.cancel()


async def case_repeat_post_is_idempotent() -> None:
    _reset(cap_s=3.0)
    run = _fake_run(0.4)
    await asyncio.sleep(0)
    waits = []
    real = ax.wait_idle

    async def counted(timeout_s):
        waits.append(timeout_s)
        return await real(timeout_s)

    ax.wait_idle = counted
    try:
        async with _client() as c:
            first = asyncio.create_task(c.post(PATH))
            await asyncio.sleep(0.1)
            mid = (await c.get(PATH)).json()
            second = await c.post(PATH)
            first = await first
            t0 = time.monotonic()
            third = await c.post(PATH)
            again = time.monotonic() - t0
            status = (await c.get(PATH)).json()
    finally:
        ax.wait_idle = real
    assert run.done()
    assert mid["state"] == "draining" and mid["drained"] is False, mid
    assert len(waits) == 1, f"repeat POST started another wait loop: {waits}"
    assert first.json()["drained"] and second.json()["drained"] and third.json()["drained"]
    assert first.json()["waited_s"] == second.json()["waited_s"] == third.json()["waited_s"]
    assert again < 0.3, f"POST after drained waited again: {again:.2f}s"
    assert status["state"] == "drained" and status["drained"] is True, status


def _sub() -> types.SimpleNamespace:
    import events
    sub = types.SimpleNamespace(cut=False)
    events._subs[object()] = sub
    return sub


async def case_sse_cut_only_after_caddy_marks_out_and_routed_traffic_stops() -> None:
    import events
    _reset(cap_s=0.1)
    relay_drain.CUT_QUIET_S, relay_drain.CUT_OUT_S = 0.5, 0.3
    events._subs.clear()
    try:
        sub = _sub()
        async with _client() as c:
            assert (await c.get("/readyz?oi_cell=s002")).status_code == 200
            await c.post(PATH)
            assert (await c.get("/readyz")).status_code == 503
            await asyncio.sleep(1.0)
            assert not sub.cut, "cut without a Caddy mark-out"
            assert (await c.get("/readyz?oi_cell=s002")).status_code == 503
            for _ in range(5):
                await c.get("/admin/chats/recent")
                await asyncio.sleep(0.2)
            assert not sub.cut, "cut while Caddy still routes here"
            await asyncio.sleep(1.0)
            assert sub.cut, "not cut after mark-out + quiet"
            late = _sub()
            await asyncio.sleep(0.6)
            assert late.cut, "a stream opened after the cut stays on the drained relay"
    finally:
        events._subs.clear()
        relay_drain.CUT_QUIET_S, relay_drain.CUT_OUT_S = 1.0, 2.0
        _reset()


async def case_sse_cut_never_fires_after_release_or_when_not_draining() -> None:
    import events
    _reset(cap_s=0.1, release_s=0.2)
    relay_drain.CUT_QUIET_S, relay_drain.CUT_OUT_S = 0.2, 0.2
    events._subs.clear()
    try:
        sub = _sub()
        async with _client() as c:
            assert (await c.get("/readyz?oi_cell=s002")).status_code == 200
            await asyncio.sleep(0.5)
            assert not sub.cut and relay_drain._out_at is None
            await c.post(PATH)
            await asyncio.sleep(0.5)
            assert relay_drain._state == "released", relay_drain.status()
            assert (await c.get("/readyz?oi_cell=s002")).status_code == 200
            await asyncio.sleep(0.5)
        assert not sub.cut and relay_drain._cut.done()
    finally:
        events._subs.clear()
        relay_drain.CUT_QUIET_S, relay_drain.CUT_OUT_S = 1.0, 2.0
        _reset()


class _FakeOF:
    sends: list[tuple[str, int]] = []

    def __init__(self, aid: str) -> None:
        self.aid = aid

    def send_message(self, chat_id, **kw):
        _FakeOF.sends.append((self.aid, int(chat_id)))
        return {"id": 930000 + len(_FakeOF.sends), "text": kw.get("text") or "", "createdAt": "2026-12-10T00:00:00Z"}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *_a, **_kw: {}


async def case_composer_send_and_read_serve_during_drain() -> None:
    _reset(cap_s=30.0)
    hold = asyncio.Event()

    async def held():
        async with ax._run_locks[("acc", "kind")]:
            await hold.wait()
    run = asyncio.create_task(held())
    ax._inflight_tasks.add(run)
    run.add_done_callback(ax._inflight_tasks.discard)
    await asyncio.sleep(0)
    saved = server._load_client
    server._load_client = _FakeOF
    _FakeOF.sends.clear()
    try:
        async with _client() as c:
            assert (await c.post("/auth/login", json={"username": "boss", "password": "pw"})).status_code == 200
            draining = asyncio.create_task(c.post(PATH))
            await asyncio.sleep(0.1)
            assert ax.draining() and not draining.done(), "drain not in progress"
            sent = await c.post("/api/of/v2/chats/4242/messages", json={"text": "hi"}, headers={"X-Account-Id": A})
            read = await c.get("/api/of/v2/chats?limit=4&offset=0", headers={"X-Account-Id": A})
            assert not draining.done(), "composer calls ran after the drain, not during it"
            hold.set()
            body = (await draining).json()
    finally:
        hold.set()
        server._load_client = saved
    assert run.done() and body["drained"], body
    assert sent.status_code == 200, f"composer send during drain: {sent.status_code} {sent.text[:200]}"
    assert read.status_code == 200, f"read during drain: {read.status_code} {read.text[:200]}"
    assert _FakeOF.sends == [(A, 4242)], _FakeOF.sends


async def case_no_sigterm_releases_claims() -> None:
    _reset(cap_s=1.0, release_s=0.3)
    woke = []
    real_wake = ax.wake_supervisor
    ax.wake_supervisor = lambda: woke.append(1)
    try:
        async with _client() as c:
            assert (await c.post(PATH)).json()["drained"]
            assert ax.draining()
            await asyncio.sleep(0.5)
            status = (await c.get(PATH)).json()
    finally:
        ax.wake_supervisor = real_wake
    assert not ax.draining() and ax.begin_send(), "claims never resumed after an aborted deploy"
    assert status["state"] == "released" and status["drained"] is False, status
    assert woke, "release did not wake the supervisor"


async def case_repeated_drain_renews_the_release_window() -> None:
    _reset(cap_s=1.0, release_s=0.4)
    async with _client() as c:
        assert (await c.post(PATH)).json()["drained"]
        await asyncio.sleep(0.3)
        again = (await c.post(PATH)).json()
        await asyncio.sleep(0.25)
        held = (await c.get(PATH)).json()
        await asyncio.sleep(0.3)
        later = (await c.get(PATH)).json()
    assert again["release_in_s"] >= 0.3, again
    assert held["state"] == "drained" and later["state"] == "released", (held, later)


async def case_sigterm_after_drain_keeps_shutdown_path() -> None:
    _reset(cap_s=0.3, release_s=0.3)
    run = _fake_run(30, send=True)
    await asyncio.sleep(0)
    try:
        async with _client() as c:
            assert (await c.post(PATH)).json()["drained"] is False
            ax.stop_claiming()
            t0 = time.monotonic()
            out = await ax.drain()
            took = time.monotonic() - t0
            await asyncio.sleep(0.5)
            status = (await c.get(PATH)).json()
        assert 0.08 <= took < 0.25, f"shutdown re-waited the cap instead of its floor: {took:.2f}s"
        assert out["left"] == 1, out
        assert ax.draining() and not ax.begin_send(), "release resumed claims after SIGTERM"
        assert status["state"] != "released", status
    finally:
        run.cancel()


async def case_sigterm_floor_lets_open_send_settle() -> None:
    _reset(cap_s=0.6, floor_s=0.5)
    run = _fake_run(0.9, send=True)
    await asyncio.sleep(0)
    try:
        async with _client() as c:
            assert (await c.post(PATH)).json()["drained"] is False
        out = await ax.drain()
    finally:
        run.cancel()
    assert out["left"] == 0 and run.done(), f"SIGTERM after a spent pre-drain cut an open send: {out}"


async def case_sigterm_after_idle_predrain_is_instant() -> None:
    _reset(cap_s=0.3, floor_s=5.0)
    async with _client() as c:
        assert (await c.post(PATH)).json()["drained"] is True
    t0 = time.monotonic()
    out = await ax.drain()
    assert time.monotonic() - t0 < 0.05 and out["waited"] == 0, out


class _FakeDM:
    def __init__(self) -> None:
        self.sent: list = []

    def send_message(self, fan_id, text, **kw):
        self.sent.append((int(fan_id), text))
        return {"id": 940000 + len(self.sent), "text": text, "createdAt": "2026-12-10T00:00:00Z"}


async def _due_scheduled_send(fan: int) -> int:
    from automations import scheduled_send  # noqa: F401
    return await ax.enqueue_job(A, "scheduled_send", payload={"fan_id": fan, "text": "later", "send_purpose": "manual"},
                                run_at=datetime.utcnow() - timedelta(seconds=60))


async def _job_status(job_id: int) -> str:
    async with get_session() as s:
        return (await s.get(ScheduledJob, job_id)).status


async def _run_scheduled_with(patch_mod, name: str, fan: int) -> tuple[dict, str, list]:
    job_id = await _due_scheduled_send(fan)
    fake, real_client, real = _FakeDM(), ax._make_client, getattr(patch_mod, name)

    async def drain_lands(*a, **kw):
        assert (await relay_drain.drain())["state"] == "drained"
        return await real(*a, **kw)

    ax._make_client = lambda _aid: fake
    setattr(patch_mod, name, drain_lands)
    try:
        res = await ax.run_once(A, "scheduled_send")
    finally:
        setattr(patch_mod, name, real)
        ax._make_client = real_client
    return res, await _job_status(job_id), fake.sent


async def case_run_refuses_claim_when_drain_lands_in_health_checks() -> None:
    import account_health
    _reset()
    res, status, sent = await _run_scheduled_with(account_health, "is_session_dead", 4301)
    assert res.get("reason") == "draining", res
    assert status == "pending" and sent == [], (status, sent)


async def case_scheduled_send_refuses_write_when_drain_lands_after_claim() -> None:
    import audience_include
    _reset(release_s=0.2)
    async with get_session() as s:
        await s.execute(delete(ScheduledJob).where(ScheduledJob.status == "pending"))
    res, status, sent = await _run_scheduled_with(audience_include, "check_at_fire", 4302)
    assert res.get("reason") == "draining", res
    assert status == "pending" and sent == [], (status, sent)
    await asyncio.sleep(0.4)
    assert relay_drain._state == "released" and not ax.draining(), "release never fired"
    fake, real_client = _FakeDM(), ax._make_client
    ax._make_client = lambda _aid: fake
    try:
        await ax._drain_due_jobs_once()
        while ax._inflight_tasks:
            await asyncio.gather(*list(ax._inflight_tasks), return_exceptions=True)
    finally:
        ax._make_client = real_client
        if ax._session_probe_task is not None:
            ax._session_probe_task.cancel()
    assert fake.sent == [(4302, "later")], f"a job a drain left pending did not fire on resume: {fake.sent}"


class _FakeStories:
    def __init__(self, drain_after: int | None) -> None:
        self.posted: list = []
        self.drain_after = drain_after

    def vault_media_by_id(self, mid):
        return {"id": int(mid), "files": {"full": {"url": f"https://cdn/{mid}.jpg"}}}

    def post_story_from_url(self, url, **kw):
        self.posted.append(url)
        if len(self.posted) == self.drain_after:
            ax._draining = True
        return {"id": 950000 + len(self.posted)}


async def _stories(drain_after: int | None) -> tuple[dict | Exception, list]:
    from automations import auto_stories
    fake, real_client = _FakeStories(drain_after), ax._make_client
    ax._make_client = lambda _aid: fake
    try:
        res = await auto_stories.run(A, {"media_files": [601, 602, 603], "per_run": 3,
                                         "remove_vault_dupe": False}, run_id=0)
    except Exception as e:  # noqa: BLE001
        res = e
    finally:
        ax._make_client = real_client
    return res, fake.posted


async def case_story_batch_stops_at_drain() -> None:
    import send_ops
    _reset()
    res, posted = await _stories(drain_after=1)
    assert len(posted) == 1 and res["posted"] == 1, (res, posted)
    _reset()
    ax._draining = True
    res, posted = await _stories(drain_after=None)
    assert posted == [] and send_ops.refusal_reason(res) == "draining", (res, posted)
    _reset()
    res, posted = await _stories(drain_after=None)
    assert len(posted) == 3 and res["posted"] == 3 and ax.sends_open() == 0, (res, posted)


async def case_plain_shutdown_drain_keeps_full_cap() -> None:
    _reset(cap_s=0.3)
    run = _fake_run(30, send=True)
    await asyncio.sleep(0)
    try:
        t0 = time.monotonic()
        await ax.drain()
        took = time.monotonic() - t0
    finally:
        run.cancel()
    assert 0.25 <= took < 1.0, f"shutdown drain without pre-drain lost its cap: {took:.2f}s"
    assert not ax.resume_claiming() and ax.draining(), "shutdown drain is not one-way"


_SEND_ENTRY = re.compile(r"\bsend_ops\.(begin|dispatch|adispatch|automated|automated_begin|automated_sync)\b"
                         r"|\bax\.begin_send\(")

NO_NEW_RUN_AFTER_PREDRAIN = {
    "automations/auto_posts.py:run": (1, "auto-post kind"),
    "automations/autoreply.py:run": (1, "autoreply"),
    "automations/full_ai_live.py:_dm": (1, "full AI live dm"),
    "automations/full_ai_live.py:_io": (1, "full AI live (ax.begin_send)"),
    "automations/full_ai_ppv.py:send_priced": (2, "full AI ppv"),
    "automations/lifecycle_messages.py:run_follow_up": (1, "lifecycle follow-up"),
    "automations/lifecycle_messages.py:sweep": (1, "lifecycle sweep"),
    "automations/nudge_online_fire.py:run": (1, "online nudge"),
    "automations/priority_mass.py:_leg": (1, "priority mass"),
    "automations/purchase_followup.py:run": (1, "purchase follow-up"),
    "automations/reply_mass_funnel.py:_send_step": (1, "mass funnel reply"),
    "automations/auto_stories.py:run": (2, "story batch (ax.begin_send + send_ops.automated_sync per story)"),
    "automations/scheduled_send.py:run": (2, "scheduled send job (ax.begin_send before the write)"),
    "automations/send_followup.py:run": (1, "follow-up"),
    "automations/send_mass_message.py:_run": (2, "mass job"),
    "automations/send_welcome.py:_send_bubble": (2, "welcome"),
    "automations/welcome_chatter_for_info.py:_dispatch_closing_ppv": (1, "wcfi closing ppv"),
    "automations/welcome_chatter_for_info.py:_turn_send_bubbles": (1, "wcfi bubbles"),
    "automations/welcome_chatter_for_info.py:_turn_send_sticker": (1, "wcfi sticker"),
}

COMPOSER = {
    "mass_queue_api.py:of_send_or_schedule_mass": (1, "POST /api/of/v2/messages/queue: chatter mass send"),
    "server.py:_dispatch_manual_story": (1, "POST /api/of/v2/stories[/upload]: chatter manual story"),
    "server.py:of_create_post": (1, "POST /api/of/v2/posts: chatter manual post"),
    "server.py:send_message": (1, "POST /api/of/v2/chats/{id}/messages: chatter composer"),
    "server.py:of_publish_schedule": (1, "PUT /api/of/v2/schedules/{id}/publish: chatter Post now"),
    "server.py:of_schedule_message": (1, "POST /api/of/v2/chats/{id}/messages/scheduled: chatter schedule, OF queue delivers"),
    "vault_import_api.py:of_vault_upload_batch": (1, "POST vault import: chatter-started vault send to a fan"),
    "vault_upload.py:_carry": (1, "POST vault import: carrier post for temp-post vault upload"),
}


_OF_WRITES = {"post_story_from_url", "create_story", "create_post", "send_message", "send_mass_message",
              "schedule_message", "schedule_mass_message", "publish_schedule", "post_message"}

WRITE_HELPERS = {
    "automations/_send_failure.py:send_dropping_bad_media": "only called inside a caller's send_ops claim",
    "automations/_send_failure.py:send_dropping_bad_media_sync": "only called inside a caller's send_ops claim",
    "automations/welcome_chatter_for_info.py:_send_closing_ppv": "writes through _dispatch_closing_ppv's claim",
}


def _of_write_sites() -> set[str]:
    sites = set()
    for path in (SERVICE / "automations").glob("*.py"):
        for n in ast.parse(path.read_text(errors="ignore")).body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and any(
                    isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in _OF_WRITES
                    for c in ast.walk(n)):
                sites.add(f"automations/{path.name}:{n.name}")
    return sites


def _send_call_sites() -> Counter:
    sites: Counter = Counter()
    for path in SERVICE.rglob("*.py"):
        rel = path.relative_to(SERVICE).as_posix()
        if rel.startswith(("tests/", "venv/")) or rel == "send_ops.py" or "/node_modules/" in rel:
            continue
        src = path.read_text(errors="ignore")
        if not _SEND_ENTRY.search(src):
            continue
        spans = [(n.lineno, n.end_lineno, n.name) for n in ast.parse(src).body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        for i, line in enumerate(src.splitlines(), 1):
            for _ in _SEND_ENTRY.finditer(line):
                name = next((nm for a, b, nm in spans if a <= i <= b), "<module>")
                sites[f"{rel}:{name}"] += 1
    return sites


def case_every_background_sender_is_stopped_or_composer() -> None:
    found = _send_call_sites()
    assert not set(NO_NEW_RUN_AFTER_PREDRAIN) & set(COMPOSER)
    listed = Counter({k: n for k, (n, _why) in {**NO_NEW_RUN_AFTER_PREDRAIN, **COMPOSER}.items()})
    assert found == listed, f"unlisted/changed send call sites: {sorted((found - listed).items())}; " \
                            f"stale: {sorted((listed - found).items())}"
    assert all(k.startswith("automations/") for k in NO_NEW_RUN_AFTER_PREDRAIN)
    bare = _of_write_sites() - set(NO_NEW_RUN_AFTER_PREDRAIN) - set(WRITE_HELPERS)
    assert not bare, f"automations call OF writes with no send_ops claim or ax.begin_send: {sorted(bare)}"
    callers = [p.relative_to(SERVICE).as_posix() for p in SERVICE.rglob("*.py")
               if not p.relative_to(SERVICE).as_posix().startswith("tests/")
               and re.search(r"\brun_once\(", p.read_text(errors="ignore"))]
    assert callers == ["automation_executor.py"], f"automations run outside the supervisor: {callers}"
    src = inspect.getsource(ax._drain_due_jobs_once)
    assert src.count("run_once(") == 1 and src.index("if _draining:") < src.index("run_once("), \
        "supervisor starts runs without checking the drain"


_harness.run()
