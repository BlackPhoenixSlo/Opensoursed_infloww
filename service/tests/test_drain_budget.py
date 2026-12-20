#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import ast  # noqa: E402
import asyncio  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402

import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402
import events  # noqa: E402
import events_persist  # noqa: E402
import of_session_registry  # noqa: E402
import send_ops  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, User, UserAccount  # noqa: E402

_harness.make_client()
import relay_drain  # noqa: E402
import server  # noqa: E402

A = "530001"
SERVICE = Path(__file__).resolve().parents[1]
ROOT = SERVICE.parent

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
send_ops.install(f"sqlite:///{_harness.DB_PATH}")


def _reset() -> None:
    ax._draining = ax._final = ax._predrain_idle = False
    ax._drain_t0 = None
    ax._sends_open.clear()
    ax._inflight_tasks.clear()
    ax._run_locks.clear()
    send_ops._terminating = False
    events._closing = False
    server._term_mono = None
    if relay_drain._release is not None:
        relay_drain._release.cancel()
    relay_drain._state, relay_drain._drained, relay_drain._waited_s = "idle", False, 0.0
    relay_drain._wait = relay_drain._release = None


async def _sigterm() -> list:
    seen: list = []
    saved = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, lambda s, f: seen.append(s))
    try:
        await server._close_streams_on_term()
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    finally:
        signal.signal(signal.SIGTERM, saved)
    assert seen == [signal.SIGTERM], "uvicorn's own handler was not chained"
    return seen


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50124)),
                             base_url="http://test")


async def _login(c: httpx.AsyncClient) -> None:
    assert (await c.post("/auth/login", json={"username": "boss", "password": "pw"})).status_code == 200


class _FakeOF:
    sends: list = []
    entered = threading.Event()
    release = threading.Event()
    hold = False

    def __init__(self, aid: str) -> None:
        self.aid = aid

    def send_message(self, chat_id, **kw):
        if _FakeOF.hold:
            _FakeOF.entered.set()
            assert _FakeOF.release.wait(5), "test never released the held send"
        _FakeOF.sends.append((self.aid, int(chat_id)))
        return {"id": 960000 + len(_FakeOF.sends), "text": kw.get("text") or "", "createdAt": "2026-12-10T00:00:00Z"}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *_a, **_kw: {}


def _fake_of(hold: bool = False):
    _FakeOF.sends.clear()
    _FakeOF.entered.clear()
    _FakeOF.release.clear()
    _FakeOF.hold = hold
    saved = server._load_client
    server._load_client = _FakeOF
    return saved


def _compose(c: httpx.AsyncClient, chat: int):
    return c.post(f"/api/of/v2/chats/{chat}/messages", json={"text": "hi"}, headers={"X-Account-Id": A})


def _err(r: httpx.Response):
    body = r.json()
    return (body.get("detail") or {}).get("error") if isinstance(body.get("detail"), dict) else body.get("error")


async def case_new_composer_send_after_sigterm_is_writes_paused() -> None:
    _reset()
    saved = _fake_of()
    try:
        async with _client() as c:
            await _login(c)
            before = await _compose(c, 4401)
            await _sigterm()
            after = await _compose(c, 4402)
    finally:
        server._load_client = saved
    assert before.status_code == 200, before.text[:200]
    assert after.status_code == 503 and _err(after) == "writes_paused", (after.status_code, after.text[:200])
    assert _FakeOF.sends == [(A, 4401)], _FakeOF.sends


async def case_send_admitted_before_sigterm_finishes() -> None:
    _reset()
    saved = _fake_of(hold=True)
    try:
        async with _client() as c:
            await _login(c)
            sending = asyncio.create_task(_compose(c, 4403))
            assert await asyncio.to_thread(_FakeOF.entered.wait, 5), "send never reached the wire"
            await _sigterm()
            _FakeOF.release.set()
            sent = await sending
    finally:
        _FakeOF.release.set()
        server._load_client = saved
    assert sent.status_code == 200, f"admitted send cut by SIGTERM: {sent.status_code} {sent.text[:200]}"
    assert _FakeOF.sends == [(A, 4403)], _FakeOF.sends
    budget = send_ops.Claim(A, "op-after-term").budget
    assert budget.leave(lambda: httpx.Response(200), None).status_code == 200, \
        "the per-wire permit re-check refused an admitted send after SIGTERM"
    try:
        send_ops.check_admission()
    except send_ops.SendRefused as e:
        assert e.detail["error"] == "writes_paused", e.detail
    else:
        raise AssertionError("admission still open after SIGTERM")


async def case_automation_send_admitted_before_sigterm_still_sends_and_composer_begin_is_refused() -> None:
    _reset()
    sends: list = []

    async def run():
        assert ax.begin_send()
        await _sigterm()
        out = await asyncio.to_thread(send_ops.automated_sync, A, "scheduled_send", 4420, "zd05-run",
                                      lambda: sends.append(4420) or {"id": 4420}, ledger=True)
        ax.end_send()
        return out

    out = await run()
    assert out == {"id": 4420} and sends == [4420], (out, sends)
    assert not ax.begin_send(), "a new automation run started after SIGTERM"
    try:
        send_ops.begin("onlyfans", A, "zd05-composer", "composer", "4421", "d", ledger=True)
    except send_ops.SendRefused as e:
        assert e.detail["error"] == "writes_paused", e.detail
    else:
        raise AssertionError("ledger composer begin admitted after SIGTERM")


def _ledger_row(op: str):
    with send_ops.contextlib.closing(send_ops._connect()) as db:
        return db.execute("SELECT state FROM send_ops WHERE account=? AND op_id=?", (A, op)).fetchone()


async def case_predrain_refuses_new_automated_claim_before_the_wire() -> None:
    _reset()
    sends: list = []
    ax.stop_claiming(final=False)
    try:
        await asyncio.to_thread(send_ops.automated_sync, A, "priority_mass", 4430, "zd-pm-1",
                                lambda: sends.append(4430) or {"id": 4430}, ledger=True)
    except send_ops.SendRefused as e:
        refused = e
    else:
        raise AssertionError("automated claim admitted while draining")
    assert refused.status_code == 503 and refused.detail["error"] == "draining", refused.detail
    assert send_ops.outcome(refused) == ("draining", False), send_ops.outcome(refused)
    assert sends == [] and send_ops.claims_open() == 0, sends
    assert _ledger_row(send_ops.automated_op_id(A, "priority_mass", 4430, "zd-pm-1")) is None, \
        "a refused-while-draining claim left a ledger row"
    assert ax.resume_claiming()
    out = await asyncio.to_thread(send_ops.automated_sync, A, "priority_mass", 4430, "zd-pm-1",
                                  lambda: sends.append(4430) or {"id": 4430}, ledger=True)
    assert out == {"id": 4430} and sends == [4430], (out, sends)


async def case_drain_waits_for_automated_claim_on_the_wire() -> None:
    _reset()
    entered, release = threading.Event(), threading.Event()

    def send():
        entered.set()
        assert release.wait(5), "test never released the held send"
        return {"id": 4431}

    saved = ax.DRAIN_S
    ax.DRAIN_S = 3.0
    sending = asyncio.create_task(asyncio.to_thread(
        send_ops.automated_sync, A, "send_welcome", 4431, "zd-welcome-1", send, ledger=True))
    try:
        assert await asyncio.to_thread(entered.wait, 5), "send never reached the wire"
        assert ax.sends_open() == 1 and ax._open_sends() == set(), "claim not counted as an open send"
        draining = asyncio.create_task(ax.drain())
        await asyncio.sleep(0.3)
        assert not draining.done(), "drain returned while an automated claim was on the wire"
        release.set()
        out = await asyncio.wait_for(draining, 3)
        assert await sending == {"id": 4431}
    finally:
        release.set()
        ax.DRAIN_S = saved
    assert out["claims"] == 1 and out["left"] == 0 and out["s"] < 2.5, out
    assert send_ops.claims_open() == 0
    assert _ledger_row(send_ops.automated_op_id(A, "send_welcome", 4431, "zd-welcome-1")) == ("sent",)


async def case_drain_cap_bounds_a_stuck_automated_claim() -> None:
    _reset()
    saved = ax.DRAIN_S, ax.DRAIN_FLOOR_S
    ax.DRAIN_S, ax.DRAIN_FLOOR_S = 0.3, 0.05
    stuck = send_ops.Claim(A, "zd-stuck")
    send_ops._open_claims.add(stuck)
    try:
        t0 = time.monotonic()
        out = await ax.drain()
        took = time.monotonic() - t0
    finally:
        send_ops._open_claims.discard(stuck)
        ax.DRAIN_S, ax.DRAIN_FLOOR_S = saved
    assert out["left"] == 1 and 0.25 <= took < 1.0, (out, took)


def _relay_compose() -> str:
    return (ROOT / "docker-compose.yml").read_text().split("\n  openinflowwww-app:")[0]


def case_budget_fits_the_grace_window() -> None:
    import lane_config_api
    graceful = float(re.search(r"UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=(\d+)", (ROOT / "Dockerfile").read_text()).group(1))
    relay = _relay_compose()
    grace = float(re.search(r"\n    stop_grace_period: (\d+)s", relay).group(1))
    heal = float(re.search(r'\n      autoheal\.stop\.timeout: "(\d+)"', relay).group(1))
    import of_client
    assert graceful == 35 and graceful >= of_client.DEFAULT_TIMEOUT_S + 5, (graceful, of_client.DEFAULT_TIMEOUT_S)
    assert float(os.environ.get("RELAY_DRAIN_S", "45")) == 45 and ax.PREDRAINED_DRAIN_S == 30, \
        (ax.DRAIN_S, ax.PREDRAINED_DRAIN_S)
    assert server._REGISTRY_DRAIN_S == 10 and events_persist._STOP_DRAIN_S == 5, \
        (server._REGISTRY_DRAIN_S, events_persist._STOP_DRAIN_S)
    assert grace == 120 and heal == grace, (grace, heal)
    import error_groups
    import relay_events
    import throughput
    from db import of_writer
    worst = (graceful + 45 + server._REQUEST_FAILURES_DRAIN_S + server._REGISTRY_DRAIN_S + 1
             + events_persist._STOP_DRAIN_S + of_writer.STOP_DRAIN_S + relay_events.STOP_WAIT_S
             + max(throughput.DRAIN_S, error_groups.DRAIN_S))
    assert grace >= worst + 10, (grace, worst)
    assert worst + 5 <= lane_config_api._RESTART_GRACE_S < grace, (lane_config_api._RESTART_GRACE_S, worst, grace)


def case_malloc_arena_capped() -> None:
    m = re.search(r"^ENV MALLOC_ARENA_MAX=(\d+)$", (ROOT / "Dockerfile").read_text(), re.M)
    assert m and int(m.group(1)) == 2, f"expected ENV MALLOC_ARENA_MAX=2 in Dockerfile, got {m}"


def _open_send(hold_s: float) -> asyncio.Task:
    async def run():
        assert ax.begin_send()
        await asyncio.sleep(hold_s)
    t = asyncio.create_task(run())
    ax._inflight_tasks.add(t)
    t.add_done_callback(ax._inflight_tasks.discard)
    return t


async def case_automation_drain_is_30_only_once_predrain_reached_idle() -> None:
    saved = ax.DRAIN_S, ax.PREDRAINED_DRAIN_S, ax.DRAIN_FLOOR_S
    ax.DRAIN_S, ax.PREDRAINED_DRAIN_S, ax.DRAIN_FLOOR_S = 0.8, 0.4, 0.05
    took = {}
    try:
        for mode in ("plain", "predrain_waiting", "predrain_idle"):
            _reset()
            run = None
            if mode == "predrain_idle":
                ax.stop_claiming(final=False)
                assert await ax.wait_idle(1)
                ax._sends_open[object()] = asyncio.get_running_loop().create_future()
            else:
                run = _open_send(30)
                await asyncio.sleep(0)
                if mode == "predrain_waiting":
                    ax.stop_claiming(final=False)
                    assert not await ax.wait_idle(0.05)
            t0 = time.monotonic()
            out = await ax.drain()
            took[mode] = time.monotonic() - t0
            if run is not None:
                run.cancel()
            assert out["left"] == 1, out
    finally:
        ax.DRAIN_S, ax.PREDRAINED_DRAIN_S, ax.DRAIN_FLOOR_S = saved
        ax._sends_open.clear()
    assert 0.75 <= took["plain"] < 1.2, f"plain SIGTERM drain lost its full cap: {took}"
    assert 0.65 <= took["predrain_waiting"] < 1.2, f"pre-drain still waiting lost the full cap: {took}"
    assert 0.35 <= took["predrain_idle"] < 0.7, f"idle pre-drained SIGTERM drain did not use the shorter budget: {took}"


class _Logs(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def _capture(*names: str) -> _Logs:
    h = _Logs()
    for n in names:
        logging.getLogger(n).addHandler(h)
    return h


def _release(h: _Logs, *names: str) -> None:
    for n in names:
        logging.getLogger(n).removeHandler(h)


def _one(lines: list[str], stage: str) -> str:
    hits = [ln for ln in lines if stage in ln]
    assert len(hits) == 1, f"{stage}: want one overrun line, got {hits}"
    assert re.search(r"\d+(\.\d+)?s\b|'s': \d", hits[0]), f"{stage} overrun line has no seconds: {hits[0]}"
    return hits[0]


async def case_http_overrun_logs_stage_and_seconds() -> None:
    _reset()
    h = _capture("of-relay")
    saved = os.environ.get("UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN")
    os.environ["UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN"] = "20"
    try:
        server._term_mono = time.monotonic() - 3
        await server._record_relay_stop()
        assert not [ln for ln in h.lines if "stage=http" in ln], h.lines
        server._term_mono = time.monotonic() - 21
        await server._record_relay_stop()
    finally:
        _release(h, "of-relay")
        server._term_mono = None
        if saved is None:
            os.environ.pop("UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN", None)
        else:
            os.environ["UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN"] = saved
    _one(h.lines, "stage=http")


async def case_automation_overrun_logs_stage_and_seconds() -> None:
    _reset()
    h = _capture("of-relay.automation")
    saved = ax.DRAIN_S
    ax.DRAIN_S = 0.2
    run = _open_send(30)
    await asyncio.sleep(0)
    try:
        await ax.drain()
    finally:
        run.cancel()
        ax.DRAIN_S = saved
        _release(h, "of-relay.automation")
    _one(h.lines, "relay_drain")


class _Registry:
    def __init__(self) -> None:
        self.stop_event = threading.Event()

    def stop_admission(self):
        pass

    def snapshot(self):
        return []

    def drain(self, timeout=None):
        return False


def case_registry_and_persist_overruns_log_stage_and_seconds() -> None:
    _reset()
    reg = _Registry()

    async def slow_persist():
        await asyncio.sleep(0.25)

    saved = (of_session_registry.Registry.instance, server._REGISTRY_DRAIN_S, server._stop_persist_worker,
             events_persist._STOP_DRAIN_S)
    of_session_registry.Registry.instance = classmethod(lambda cls: reg)
    server._REGISTRY_DRAIN_S = 0.1
    server._stop_persist_worker = slow_persist
    events_persist._STOP_DRAIN_S = 0.1
    h = _capture("of-relay")
    try:
        asyncio.run(asyncio.wait_for(server._stop_event_pumps(), 8))
    finally:
        _release(h, "of-relay")
        (of_session_registry.Registry.instance, server._REGISTRY_DRAIN_S, server._stop_persist_worker,
         events_persist._STOP_DRAIN_S) = saved
    _one(h.lines, "registry_drain_timeout")
    _one(h.lines, "stage=persist")


def _composer_sites() -> list[str]:
    tree = ast.parse((SERVICE / "tests" / "test_relay_drain.py").read_text())
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "COMPOSER" for t in n.targets):
            return list(ast.literal_eval(n.value))
    raise AssertionError("test_relay_drain.py has no COMPOSER list")


def case_every_composer_class_sender_checks_admission() -> None:
    sites = _composer_sites()
    assert len(sites) >= 5, sites
    missing = []
    for site in sites:
        rel, fn = site.split(":")
        src = (SERVICE / rel).read_text()
        node = next(n for n in ast.walk(ast.parse(src))
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn)
        if "check_admission(" not in ast.get_source_segment(src, node):
            missing.append(site)
    assert not missing, f"composer-class senders skip the SIGTERM admission check: {missing}"
    import inspect
    assert re.search(r"if (?:kind in MANUAL|is_manual):\s+check_admission\(\)\s+else:\s+check_permit\(\)",
                     inspect.getsource(send_ops.begin)), "begin must refuse manual kinds only after SIGTERM"
    assert "check_admission" not in inspect.getsource(send_ops.Claim), "admission leaked into the per-wire re-check"


async def case_idle_predrained_shutdown_closes_sse_first_and_ends_fast() -> None:
    _reset()
    async with _client() as c:
        await _login(c)
        assert (await c.post(relay_drain.PATH)).json()["drained"] is True
        stream = asyncio.create_task(c.get("/events?scope=all"))
        await asyncio.sleep(0.3)
        assert not stream.done(), f"SSE ended before SIGTERM: {stream.result().status_code}"
        t0 = time.monotonic()
        await _sigterm()
        sse = await asyncio.wait_for(stream, 2.0)
        sse_s = time.monotonic() - t0
    assert sse.status_code == 200, sse.status_code
    assert sse_s < 1.5, f"SSE stayed open {sse_s:.2f}s after SIGTERM"
    for hook in server.app.router.on_shutdown:
        out = hook()
        if asyncio.iscoroutine(out):
            await out
    total = time.monotonic() - t0
    assert total <= 3.0, f"idle pre-drained shutdown took {total:.2f}s"


_harness.run()
