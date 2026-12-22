#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

import pytest

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import fcntl  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from unittest.mock import patch  # noqa: E402

import httpx  # noqa: E402

import boot_defer  # noqa: E402
import relay_leader  # noqa: E402
import server  # noqa: E402
from slop.lib.browserbase import signing  # noqa: E402


def _probe(env: dict[str, str], leader: bool) -> tuple[int, int, dict]:
    async def run():
        transport = httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50123))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            ready = await c.get("/readyz")
            live = await c.get("/livez")
            return ready.status_code, live.status_code, live.json()

    clean = {k: v for k, v in os.environ.items() if k != "RELAY_IDLE_FOLLOWER"}
    with patch.dict(os.environ, {**clean, **env}, clear=True), patch.object(relay_leader, "_leader", leader):
        return asyncio.run(run())


@pytest.mark.parametrize("value,want", [(None, False), ("0", False), ("", False), ("1", True)])
def test_idle_follower_flag_reads_env_default_off(value, want):
    env = {} if value is None else {"RELAY_IDLE_FOLLOWER": value}
    clean = {k: v for k, v in os.environ.items() if k != "RELAY_IDLE_FOLLOWER"}
    with patch.dict(os.environ, {**clean, **env}, clear=True):
        assert relay_leader.idle_follower() is want


def test_readyz_red_on_idle_follower_while_livez_stays_green():
    assert _probe({"RELAY_IDLE_FOLLOWER": "1"}, leader=False) == (503, 200, {"ok": True, "leader": False})


def test_readyz_green_on_leader_with_idle_follower_flag():
    assert _probe({"RELAY_IDLE_FOLLOWER": "1"}, leader=True) == (200, 200, {"ok": True, "leader": True})


@pytest.mark.parametrize("env", [{}, {"RELAY_IDLE_FOLLOWER": "0"}])
@pytest.mark.parametrize("leader", [False, True])
def test_readyz_unchanged_when_flag_unset(env, leader):
    assert _probe(env, leader=leader) == (200, 200, {"ok": True, "leader": leader})


DB_BOOT = ["db_init", "ledger", "load_pending", "restore_windows", "switches", "write_gate", "seed_funnels",
           "migrate_role_enforcement_once", "migrate_bookmarks_page_once", "migrate_fanvue_pages_once",
           "migrate_fansly_privacy_pages_once", "persist_worker", "live-rev-refresh"]


def _reset_leader() -> None:
    if relay_leader._fd is not None:
        os.close(relay_leader._fd)
    relay_leader._leader, relay_leader._fd, relay_leader._task, relay_leader._stopping = False, None, None, False


@pytest.fixture
def fresh_leader():
    _reset_leader()
    yield
    _reset_leader()


def _hold(path) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


@contextlib.contextmanager
def _stubbed_boot(tmp_path, env: dict[str, str], calls: list[str], fail: str | None = None, cells: bool = False):
    import boot_defer
    import error_groups
    import of_learned_words
    import runtime_switches
    import send_ops
    import settings_api
    from automations import _common
    from db import account_purge
    from seeds import funnels

    def rec(name, ret=None):
        async def f(*_a, **_k):
            calls.append(name)
            if fail == name:
                raise RuntimeError(f"probe: {name} down")
            return ret
        return f

    def ledger(_url):
        calls.append("ledger")
        if fail == "ledger":
            raise RuntimeError("probe: ledger down")

    clean = {k: v for k, v in os.environ.items() if k != "RELAY_IDLE_FOLLOWER"}
    with contextlib.ExitStack() as st:
        st.enter_context(patch.dict(os.environ, {**clean, **env}, clear=True))
        for obj, attr, value in (
            (_common, "test_mode", lambda: False),
            (relay_leader, "lock_path", lambda _url: str(tmp_path / relay_leader.FILE)),
            (server, "sync_database_url", lambda: f"sqlite:///{tmp_path / 'chatterly.db'}"),
            (server, "db_init", rec("db_init")),
            (send_ops, "install", ledger),
            (send_ops, "_db_failed", False),
            (account_purge, "load_pending", rec("load_pending", [])),
            (account_purge, "reload_pending", rec("reload_pending", [])),
            (server, "_restore_chat_list_windows", rec("restore_windows")),
            (runtime_switches, "load", rec("switches")),
            (server.account_health, "load_write_gate", rec("write_gate")),
            (funnels, "seed_defaults_once", rec("seed_funnels", [])),
            *((settings_api, m, rec(m, 0)) for m in DB_BOOT if m.startswith("migrate_")),
            (server, "_start_persist_worker", lambda: calls.append("persist_worker")),
            (boot_defer, "arm", lambda: None),
            (boot_defer, "on_ready", lambda name, _fn: calls.append(name)),
            (error_groups, "install", lambda: False),
            (of_learned_words, "enabled", lambda: False),
            (server.proxy_registry, "seed_external", lambda: None),
            (server, "_invalidate_client", lambda *_a: None),
            (server, "_boot_recover", rec("recover")),
            (server, "_boot_leader", rec("leader")),
            (server, "_start_side_loops", rec("side-loops")),
            (server, "_boot_failed", False),
            (server, "_main_loop", server._main_loop),
        ):
            st.enter_context(patch.object(obj, attr, value))
        if cells:
            _stub_cells(st, calls)
        yield


CELLS_CONTROL = ["install_meta", "restore_reconcile", "cell_hold", "creator_links", "creator_reservations",
                 "cell_creator_names", "proxy_binding_control", "public_links", "agency_copy", "read_control_gen",
                 "watch_control_gen", "backfill_agency_rows"]
DB_BOOT_CELLS = (DB_BOOT[:2] + CELLS_CONTROL + DB_BOOT[2:DB_BOOT.index("persist_worker")] + ["cell_stats"]
                 + DB_BOOT[DB_BOOT.index("persist_worker"):])


def _stub_cells(st: contextlib.ExitStack, calls: list[str]) -> None:
    import agency_copy
    import cell_creator_names
    import cell_hold
    import cell_mode
    import cell_stats
    import creator_links
    import creator_reservations
    import employees
    import public_links
    import restore_reconcile

    def rec(name, ret=None):
        def f(*_a, **_k):
            calls.append(name)
            return ret
        return f

    async def backfill():
        calls.append("backfill_agency_rows")
        return 0

    async def watch(_path):
        pass

    def watch_control_gen(path):
        calls.append("watch_control_gen")
        return watch(path)

    st.enter_context(patch.dict(os.environ, OI_CELL_ID="c1"))
    for obj, attr, value in (
        (server, "_CELLS", True),
        (cell_mode, "role", lambda: "control"),
        (cell_mode, "install_meta", rec("install_meta", 1)),
        (restore_reconcile, "install", rec("restore_reconcile")),
        (cell_hold, "open_store", rec("cell_hold")),
        (creator_links, "install", rec("creator_links")),
        (creator_reservations, "install", rec("creator_reservations")),
        (cell_creator_names, "install", rec("cell_creator_names")),
        (public_links, "install", rec("public_links")),
        (agency_copy, "db_path", lambda _url: "agency.db"),
        (agency_copy, "install", rec("agency_copy", {})),
        (agency_copy, "read_control_gen", rec("read_control_gen")),
        (agency_copy, "watch_control_gen", watch_control_gen),
        (employees, "backfill_agency_rows", backfill),
        (cell_stats, "instrument", rec("cell_stats")),
    ):
        st.enter_context(patch.object(obj, attr, value))
    pbc = type("proxy_binding_control", (), {"install": staticmethod(rec("proxy_binding_control"))})
    st.enter_context(patch.object(server, "proxy_binding_control", pbc, create=True))
    st.enter_context(patch.object(server, "cell_mode", cell_mode, create=True))


def _boot_run(tmp_path, env, fail=None, hold=False, cells=False):
    calls: list[str] = []
    exits: list[int] = []
    seen: dict = {}

    async def run():
        held = _hold(tmp_path / relay_leader.FILE) if hold else None
        try:
            await server._start_event_pumps()
            await asyncio.sleep(0.3)
            seen["before"] = list(calls)
            if held is not None:
                os.close(held)
                held = None
            await asyncio.wait_for(relay_leader._task, 10)
            transport = httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50123))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                seen["ready"] = (await c.get("/readyz")).status_code
            seen["boot_failed"] = server._boot_failed
        finally:
            if held is not None:
                os.close(held)

    with _stubbed_boot(tmp_path, env, calls, fail, cells), patch.object(os, "_exit", exits.append):
        asyncio.run(run())
    return calls, seen, exits


def test_boot_db_waits_for_the_lock_on_idle_follower(tmp_path, fresh_leader):
    calls, seen, exits = _boot_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, hold=True)
    assert seen["before"] == []
    assert calls == DB_BOOT + ["recover", "leader", "side-loops"]
    assert exits == [] and relay_leader.is_leader() and seen["ready"] == 200


@pytest.mark.parametrize("fail", ["db_init", "ledger"])
def test_boot_db_failure_after_takeover_keeps_lock_and_reads_red(tmp_path, fresh_leader, fail):
    calls, seen, exits = _boot_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, fail=fail, hold=True)
    assert seen["before"] == [] and calls == DB_BOOT
    assert exits == [] and relay_leader.is_leader() and relay_leader._fd is not None
    assert seen["boot_failed"] is True and seen["ready"] == 503


def test_boot_db_other_failure_after_takeover_exits_without_leader_jobs(tmp_path, fresh_leader):
    calls, seen, exits = _boot_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, fail="restore_windows", hold=True)
    assert seen["before"] == [] and calls == DB_BOOT[:DB_BOOT.index("restore_windows") + 1]
    assert exits == [relay_leader.STARTUP_FAILURE]


@pytest.mark.parametrize("env", [{}, {"RELAY_IDLE_FOLLOWER": "1"}])
def test_boot_db_cells_installs_wait_for_the_lock_in_main_order(tmp_path, fresh_leader, env):
    calls, seen, exits = _boot_run(tmp_path, env, hold=bool(env), cells=True)
    if env:
        assert seen["before"] == []
        assert calls == DB_BOOT_CELLS + ["recover", "leader", "side-loops"]
    else:
        assert seen["before"][:len(DB_BOOT_CELLS)] == DB_BOOT_CELLS
        assert calls == DB_BOOT_CELLS + ["side-loops", "reload_pending", "switches", "write_gate", "recover", "leader"]
    assert exits == [] and seen["ready"] == 200


@pytest.mark.parametrize("env", [{}, {"RELAY_IDLE_FOLLOWER": "0"}])
def test_boot_db_unchanged_order_when_flag_unset(tmp_path, fresh_leader, env):
    calls, seen, exits = _boot_run(tmp_path, env)
    assert seen["before"][:len(DB_BOOT)] == DB_BOOT
    assert calls == DB_BOOT + ["side-loops", "reload_pending", "switches", "write_gate", "recover", "leader"]
    assert exits == [] and seen["ready"] == 200


def test_boot_db_later_step_failure_still_fails_startup_when_flag_unset(tmp_path, fresh_leader):
    with pytest.raises(RuntimeError, match="restore_windows"):
        _boot_run(tmp_path, {}, fail="restore_windows")


_REAL_ARM, _REAL_ON_READY, _REAL_SIDE_LOOPS = boot_defer.arm, boot_defer.on_ready, server._start_side_loops
LOOP_HOOKS = ["push-start", "lazy-router-preload", "relay-events-boot", "throughput"]
START_HOOKS = ("_start_event_pumps", "_start_boot_clock")
STOP_HOOKS = ("_stop_leader_wait", "_record_relay_stop", "_stop_push", "_drain_request_failures", "_stop_event_pumps")
WRITERS = ["relay-events-stop", "rf-prune", "stats-file", "chat-windows", "throughput-drain", "error-groups-drain"]


class _Registry:
    stop_event = None

    def stop_admission(self):
        pass

    def snapshot(self):
        return []

    def drain(self, _timeout=None):
        return True


@contextlib.contextmanager
def _loops(tmp_path, env, calls, real_defer, recover=None):
    import automation_executor
    import chat_window
    import error_groups
    import of_call_counter
    import push_send
    import relay_events
    import request_failures
    import shared_refresher
    import stats_file
    import throughput
    from of_session_registry import Registry

    def arec(name=None):
        async def f(*_a, **_k):
            if name:
                calls.append(name)
        return f

    def on_ready(name, fn):
        if name == "live-rev-refresh":
            calls.append(name)
        else:
            _REAL_ON_READY(name, fn)

    async def run_or_defer(name, _fn):
        calls.append(name)

    with _stubbed_boot(tmp_path, env, calls), contextlib.ExitStack() as st:
        defer = (((boot_defer, "arm", _REAL_ARM), (boot_defer, "on_ready", on_ready), (boot_defer, "MAX_WAIT_S", 0.05))
                 if real_defer else ((boot_defer, "run_or_defer", run_or_defer),))
        for obj, attr, value in (
            *defer,
            *(((server, "_boot_recover", recover),) if recover else ()),
            (server, "_start_side_loops", _REAL_SIDE_LOOPS),
            (push_send, "start", arec("push-start")),
            (server.app, "preload_remaining", lambda: calls.append("lazy-router-preload")),
            (relay_events, "start", lambda kind, *_a, **_k: calls.append(f"relay-events-{kind}")),
            (relay_events, "record_stop", arec("relay-events-stop")),
            (throughput, "start", lambda: calls.append("throughput")),
            (throughput, "_add", lambda kind, *_a: calls.append(f"throughput-{kind}")),
            (throughput, "drain", arec("throughput-drain")),
            (error_groups, "drain", arec("error-groups-drain")),
            (request_failures, "_buckets", {}),
            (request_failures, "_last_prune", -1e9),
            (request_failures, "_last_flush", float("inf")),
            (request_failures, "get_session", lambda: calls.append("rf-session")),
            (request_failures, "prune", arec("rf-prune")),
            (chat_window, "save_windows", lambda *_a, **_k: calls.append("chat-windows")),
            (server, "_stop_persist_worker", arec()),
            (server, "_bg_tasks", set()),
            (server, "_stats_files_on", not relay_leader.idle_follower()),
            (server, "_LANE_STATS_PATH", tmp_path / "lane.json"),
            (server, "_lane_stats_load", lambda: None),
            (of_call_counter, "_path", None),
            (of_call_counter, "start", lambda _p: calls.append("of-calls-start")),
            (stats_file, "write", lambda *_a, **_k: calls.append("stats-file")),
            (shared_refresher, "stop", arec()),
            (automation_executor, "drain", arec()),
            (Registry, "instance", classmethod(lambda cls: _Registry())),
        ):
            st.enter_context(patch.object(obj, attr, value))
        yield request_failures, throughput


def _loops_run(tmp_path, env, *, hold=False, lead=True, real_defer=True, mid_takeover_stop=False):
    calls: list[str] = []
    seen: dict = {}
    box: dict = {}

    async def recover(_b):
        calls.append("recover")
        box["entered"].set()
        await box["go"].wait()

    async def run(request_failures, throughput):
        box["entered"], box["go"] = asyncio.Event(), asyncio.Event()
        if not mid_takeover_stop:
            box["go"].set()
        held = _hold(tmp_path / relay_leader.FILE) if hold else None
        stops = iter(STOP_HOOKS)
        try:
            for name in START_HOOKS:
                await getattr(server, name)()
            await asyncio.sleep(0.3)
            seen["released"] = not boot_defer.is_pending()
            seen["before"] = list(calls)
            if held is not None and lead:
                os.close(held)
                held = None
            if lead:
                if mid_takeover_stop:
                    await asyncio.wait_for(box["entered"].wait(), 10)
                    for name in STOP_HOOKS[:2]:
                        await getattr(server, next(stops))()
                    box["go"].set()
                await asyncio.wait_for(relay_leader._task, 10)
                await asyncio.sleep(0.1)
            seen["ready"] = await _readyz()
            throughput.inbound("/readyz", 503, 1.0)
            seen["buckets"] = len(request_failures._buckets)
            seen["mark"] = len(calls)
            with patch.object(server, "_CELL_BOOT", True):
                for name in stops:
                    await getattr(server, name)()
            seen["buckets_after"] = len(request_failures._buckets)
        finally:
            if held is not None:
                os.close(held)
            await boot_defer.stop()

    with _loops(tmp_path, env, calls, real_defer, recover if mid_takeover_stop else None) as mods:
        asyncio.run(run(*mods))
    return calls, seen


async def _readyz() -> int:
    transport = httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50123))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return (await c.get("/readyz")).status_code


def test_boot_loops_never_run_on_idle_follower_and_shutdown_writes_nothing(tmp_path, fresh_leader):
    calls, seen = _loops_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, hold=True, lead=False)
    assert seen["released"] and seen["ready"] == 503
    assert seen["buckets"] >= 1 and seen["buckets_after"] == 0
    assert calls == []


def test_boot_loops_run_once_after_takeover_then_shutdown_writes(tmp_path, fresh_leader):
    calls, seen = _loops_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, hold=True)
    head = ["of-calls-start", "stats-file"] + DB_BOOT + ["recover", "leader"]
    assert seen["released"] and seen["before"] == [] and seen["ready"] == 200
    assert calls[:len(head)] == head
    assert sorted(c for c in calls[len(head):seen["mark"]] if c != "throughput-in") == sorted(LOOP_HOOKS)
    assert calls[seen["mark"]:] == WRITERS


def test_boot_loops_skipped_when_shutdown_lands_mid_takeover(tmp_path, fresh_leader):
    calls, seen = _loops_run(tmp_path, {"RELAY_IDLE_FOLLOWER": "1"}, hold=True, mid_takeover_stop=True)
    assert seen["before"] == []
    assert not set(LOOP_HOOKS) & set(calls) and "relay-events-stop" not in calls
    assert [c for c in calls[:seen["mark"]] if c != "throughput-in"] == (
        ["of-calls-start", "stats-file"] + DB_BOOT + ["recover", "leader"])


@pytest.mark.parametrize("env", [{}, {"RELAY_IDLE_FOLLOWER": "0"}])
def test_boot_loops_unchanged_when_flag_unset(tmp_path, fresh_leader, env):
    calls, seen = _loops_run(tmp_path, env, real_defer=False)
    head = DB_BOOT + LOOP_HOOKS + ["reload_pending", "switches", "write_gate", "recover", "leader"]
    assert seen["before"][:len(DB_BOOT) + len(LOOP_HOOKS)] == DB_BOOT + LOOP_HOOKS
    assert [c for c in calls[:seen["mark"]] if c != "throughput-in"] == head
    assert "throughput-in" in calls[:seen["mark"]]
    assert calls[seen["mark"]:] == WRITERS


@pytest.mark.parametrize("env,leader,saved", [({"RELAY_IDLE_FOLLOWER": "1"}, False, False),
                                               ({"RELAY_IDLE_FOLLOWER": "1"}, True, True),
                                               ({}, False, True), ({"RELAY_IDLE_FOLLOWER": "0"}, False, True)])
def test_chat_window_shutdown_hook_never_overwrites_the_snapshot_on_idle_follower(env, leader, saved):
    import chat_window
    calls = []
    clean = {k: v for k, v in os.environ.items() if k != "RELAY_IDLE_FOLLOWER"}
    with patch.dict(os.environ, {**clean, **env}, clear=True), patch.object(relay_leader, "_leader", leader), \
            patch.object(server, "_CELL_BOOT", True), patch.object(chat_window, "save_windows", lambda *a: calls.append(a)):
        assert server._save_chat_list_windows in server.app.router.on_shutdown
        asyncio.run(server._save_chat_list_windows())
    assert bool(calls) is saved


SERVICE = Path(__file__).resolve().parents[1]
ROOT = SERVICE.parent
PROOF_DB_MB = int(os.environ.get("IDLE_PROOF_DB_MB") or 4)
PROOF_CELLS = os.environ.get("IDLE_PROOF_CELLS") == "1"
IDLE_S = 3.0
CREATOR = "900000001"
BUILD = "import asyncio\nfrom db.engine import init_db\nasyncio.run(init_db())\n"
LAUNCH = """
import os, runpy, socket
from pathlib import Path
tmp, shared = Path(os.environ["DEMO_SHOTS_TMP"]), Path(os.environ["IDLE_PROOF_SESSIONS"])
runpy.run_path(os.environ["IDLE_PROOF_NET_GUARD"])
os.environ["BIO_FILES_DIR"] = str(tmp / "bio_files")
import secrets_store
secrets_store._DIR = tmp / "secrets"
secrets_store._PATH = secrets_store._DIR / "secrets.json"
secrets_store._CACHE = None
import accounts, of_client, proxies, session_bootstrap
import db.import_legacy as legacy
accounts.SESSIONS_DIR = of_client.SESSIONS_DIR = session_bootstrap.SESSIONS_DIR = legacy.SESSIONS_DIR = shared
accounts.ACCOUNTS_DIR = legacy.ACCOUNTS_DIR = shared / "accounts"
accounts.ACTIVE_FILE = legacy.ACTIVE_FILE = shared / "active.json"
accounts.MIGRATED_MARKER = shared / ".migrated"
legacy.PROXIES_FILE = proxies.REGISTRY_PATH = tmp / "proxies.json"
import server, uvicorn
sock = socket.socket(fileno=int(os.environ["IDLE_PROOF_FD"]))
uvicorn.Server(uvicorn.Config(server.app, loop="asyncio", log_level="warning")).run(sockets=[sock])
"""
needs_proc = pytest.mark.skipif(not Path("/proc/self/fd").is_dir(),
                                reason="the follower's open-file watch reads /proc: run on the Linux test box")


def _report(config, line: str) -> None:
    with config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
        print(f"\n{line}", flush=True)


class _OFCounter:
    def __init__(self):
        self.calls: list[str] = []
        box = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _any(self):
                box.calls.append(f"{self.command} {self.path}")
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_CONNECT = _any

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _proof_db(root: Path) -> Path:
    db = (root / "chatterly.db").resolve()
    assert db != (SERVICE / "chatterly.db").resolve() and SERVICE not in db.parents, f"refusing proof DB {db}"
    return db


def _seed_creator(shared: Path) -> None:
    rev, ts = "idle-proof-rev", "20261220T100000Z"
    s = signing(CREATOR, rev, int(time.time() * 1000))
    adir = shared / "accounts" / CREATOR
    adir.mkdir(parents=True)
    (shared / ".migrated").write_text("idle-proof")
    (adir / f"chunk_2313_{ts}.js").write_text(s["chunk"])
    (adir / f"session_{ts}.json").write_text(json.dumps({
        "captured_at": ts, "profile_id": None, "page_url": "https://onlyfans.com/my/chats",
        "headers": {"user_id": CREATOR, "x_bc": s["x_bc"], "x_of_rev": rev,
                    "user_agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/141.0.0.0 Safari/537.36"},
        "signing": {"rules": s["rules"], "samples": [], "last_sign_seen": s["sign"], "last_time_seen": s["time"],
                    "chunk_2313_url": "", "chunk_2313_file": f"chunk_2313_{ts}.js", "static_param_source": None},
        "cookies": [{"name": "auth_id", "value": CREATOR, "domain": ".onlyfans.com", "path": "/"},
                    {"name": "sess", "value": f"idle-proof-{CREATOR}", "domain": ".onlyfans.com", "path": "/"}],
        "local_storage": {}}))


def _relay_env(root: Path, db: Path, work: Path, of_origin: str) -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work / "home"), "TMPDIR": str(work),
           "PYTHONDONTWRITEBYTECODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "0",
           "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
           "SESSION_SECRET": "idle-proof-session", "CHATTER_SESSION_SECRET": "idle-proof-chatter",
           "ADMIN_PASSWORD": "idle-proof-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"),
           "FANVUE_TOKEN_KEY_FILE": str(work / "fanvue.key"), "APNS_CONFIG_FILE": str(work / "apns.json"),
           "ANTHROPIC_API_KEY": "", "HELP_ASSISTANT_ANTHROPIC_KEY": "", "TYPESAFE_API_KEY": "",
           "DEEPSEEK_API_KEY": "", "OF_API_ORIGIN": of_origin, "RELAY_IDLE_FOLLOWER": "1",
           "DEMO_SHOTS_TMP": str(work), "IDLE_PROOF_SESSIONS": str(root / "sessions"),
           "IDLE_PROOF_NET_GUARD": str(ROOT / "scripts" / "demo-shots" / "net_guard.py")}
    if PROOF_CELLS:
        placement = root / "placement.json"
        placement.write_text(json.dumps({
            "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-20T10:00:00Z", "by": "fleet.py",
            "min_cell_proto": 1,
            "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"}},
            "accounts": {f"onlyfans:{CREATOR}": "s01"}}))
        env |= {"OI_CELL_MAP": str(placement), "OI_CELL_ID": "s01", "OI_CELL_ROLE": "control", "OI_EPOCH": "1",
                "OI_ACCOUNTS": f"onlyfans:{CREATOR}"}
    return env


def _fill(db: Path, mb: int) -> None:
    payload = "m" * 900
    with contextlib.closing(sqlite3.connect(db)) as c:
        for table, big in (("messages", "body"), ("transactions", "raw_json")):
            cols = [col for col in c.execute(f"PRAGMA table_info({table})")
                    if col[1] == big or col[5] or (col[3] and col[4] is None)]

            def value(col, i):
                _cid, name, typ, _notnull, _dflt, pk = col
                if name == big:
                    return payload
                t = (typ or "").upper()
                if "INT" in t or "BOOL" in t or "NUM" in t:
                    return i if pk else 0
                if "DATE" in t or "TIME" in t:
                    return "2026-01-01 00:00:00"
                return f"a{i % 50}" if name == "account_id" else f"v{i}" if pk else "x"

            rows = max(1, mb * 1024 * 1024 // 2 // (len(payload) + 100))
            sql = f"INSERT INTO {table} ({', '.join(col[1] for col in cols)}) VALUES ({', '.join('?' * len(cols))})"
            with c:
                for start in range(0, rows, 20000):
                    c.executemany(sql, ([value(col, i) for col in cols] for i in range(start, min(rows, start + 20000))))
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


@pytest.fixture(scope="module")
def proof_db(tmp_path_factory, pytestconfig):
    root = tmp_path_factory.mktemp("idle-proof")
    db = _proof_db(root)
    _seed_creator(root / "sessions")
    build = root / "build"
    (build / "home").mkdir(parents=True)
    t0 = time.monotonic()
    subprocess.run([sys.executable, "-c", BUILD], cwd=SERVICE, env=_relay_env(root, db, build, "http://127.0.0.1:9"),
                   check=True, timeout=300, stdout=subprocess.DEVNULL)
    _fill(db, PROOF_DB_MB)
    size = db.stat().st_size
    _report(pytestconfig, f"idle-proof DB {size / 2**20:.0f} MiB built in {time.monotonic() - t0:.1f}s "
                          f"cells={PROOF_CELLS}")
    assert size >= PROOF_DB_MB * 2**20, f"proof DB {size} bytes < requested {PROOF_DB_MB} MiB"
    return root, db


class _Relay:
    def __init__(self, root: Path, db: Path, name: str):
        self.of = _OFCounter()
        self.work = root / name
        (self.work / "home").mkdir(parents=True)
        (self.work / "proxies.json").write_text(json.dumps({"proxies": [{
            "label": f"idle-proof-{name}", "scheme": "http", "host": "127.0.0.1", "port": self.of.port,
            "assigned_account_ids": [CREATOR]}]}))
        self.log_path = self.work / "relay.log"
        self.log = open(self.log_path, "ab")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(64)
        self.port = sock.getsockname()[1]
        env = _relay_env(root, db, self.work, self.of.origin) | {"IDLE_PROOF_FD": str(sock.fileno()),
                                                                  "DEMO_SHOTS_PROCESS": name}
        with sock:
            self.p = subprocess.Popen([sys.executable, "-c", LAUNCH], cwd=SERVICE, env=env, pass_fds=[sock.fileno()],
                                      stdout=self.log, stderr=subprocess.STDOUT)

    def calls(self) -> list[str]:
        offhost = self.work / "server-offhost.jsonl"
        return list(self.of.calls) + (offhost.read_text().splitlines() if offhost.exists() else [])

    def text(self) -> str:
        self.log.flush()
        return self.log_path.read_text(errors="replace")

    def get(self, path: str, timeout: float = 5.0) -> tuple[int, dict | None]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None

    def wait(self, path: str, status: int, limit: float, poll: float = 0.05) -> float:
        t0 = time.monotonic()
        while True:
            assert self.p.poll() is None, self.text()[-3000:]
            with contextlib.suppress(OSError):
                if self.get(path, timeout=2.0)[0] == status:
                    return time.monotonic() - t0
            assert time.monotonic() - t0 < limit, f"{path} never {status}: {self.text()[-3000:]}"
            time.sleep(poll)

    def wait_calls(self, limit: float) -> float:
        t0 = time.monotonic()
        while not self.calls():
            assert self.p.poll() is None, self.text()[-3000:]
            assert time.monotonic() - t0 < limit, f"no OF call within {limit}s: {self.text()[-3000:]}"
            time.sleep(0.2)
        return time.monotonic() - t0

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(30)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.log.close()
        self.of.close()


def _db_fds(pid: int, db: Path) -> set[str]:
    out = set()
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        with contextlib.suppress(OSError):
            target = os.readlink(fd)
            if target.startswith(str(db)):
                out.add(target)
    return out


def _db_marks(db: Path, mon: sqlite3.Connection) -> tuple:
    with open(db, "rb") as f:
        f.seek(24)
        counter = f.read(4)
    wal = Path(f"{db}-wal")
    return mon.execute("PRAGMA data_version").fetchone()[0], counter, wal.stat().st_size if wal.exists() else -1


def _watch_idle(r: _Relay, db: Path, seconds: float, mon: sqlite3.Connection | None = None) -> dict:
    first = _db_marks(db, mon) if mon else None
    fds: set[str] = set()
    changed: list[tuple] = []
    polls = 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        assert r.p.poll() is None, r.text()[-3000:]
        fds |= _db_fds(r.p.pid, db)
        if mon and (now := _db_marks(db, mon)) != first:
            changed.append(now)
        polls += 1
        time.sleep(0.1)
    return {"fds": sorted(fds), "changed": changed, "polls": polls}


def _idle_note() -> str:
    return (f"idle window {IDLE_S}s polled every 0.1s; the 60 s flushers are covered by "
            "test_boot_loops_never_run_on_idle_follower_and_shutdown_writes_nothing, not by this window")


@needs_proc
def test_zero_io_idle_follower_holds_no_db_lock_and_calls_no_of(proof_db, pytestconfig):
    root, db = proof_db
    held = _hold(root / relay_leader.FILE)
    b = _Relay(root, db, "zero-io")
    try:
        b.wait("/livez", 200, 180)
        assert b.get("/livez") == (200, {"ok": True, "leader": False})
        assert b.get("/readyz")[0] == 503
        with contextlib.closing(sqlite3.connect(db, timeout=0, isolation_level=None)) as mon:
            idle = _watch_idle(b, db, IDLE_S, mon)
            assert mon.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
            mon.execute("BEGIN IMMEDIATE")
            mon.execute("ROLLBACK")
        _report(pytestconfig, f"idle-proof zero-io: {idle['polls']} polls, DB handles {idle['fds'] or 'none'}, "
                              f"DB changes {idle['changed'] or 'none'}, OF calls {len(b.calls())}; {_idle_note()}")
        assert idle["polls"] >= IDLE_S * 5
        assert idle["fds"] == [] and idle["changed"] == []
        assert b.calls() == []
        assert b.get("/readyz")[0] == 503 and b.p.poll() is None
    finally:
        b.stop()
        os.close(held)


@needs_proc
@pytest.mark.skipif(not os.path.isdir(_harness.FLEET), reason="LB bound reads deploy/fleet")
def test_sigkill_takeover_on_real_size_db(proof_db, pytestconfig):
    root, db = proof_db
    a = _Relay(root, db, "leader")
    b = None
    try:
        a.wait("/readyz", 200, 300)
        assert a.get("/livez") == (200, {"ok": True, "leader": True})
        lead_first = a.wait_calls(60)
        b = _Relay(root, db, "follower")
        b.wait("/livez", 200, 180)
        assert b.get("/livez") == (200, {"ok": True, "leader": False}) and b.get("/readyz")[0] == 503
        idle = _watch_idle(b, db, IDLE_S)
        assert idle["fds"] == [], f"idle follower opened the DB: {idle['fds']}"
        assert b.calls() == [], f"idle follower called OF: {b.calls()}"
        assert a.calls(), "leader made no OF call: the counter proves nothing"
        before = len(b.text())
        t0 = time.monotonic()
        os.kill(a.p.pid, signal.SIGKILL)
        a.p.wait(10)
        b.wait("/readyz", 200, 60, poll=0.01)
        took = time.monotonic() - t0
        assert b.get("/livez") == (200, {"ok": True, "leader": True})
        if PROOF_CELLS:
            log = b.text()
            assert "Cells: agency copy control triggers" not in log[:before]
            assert "Cells: agency copy control triggers" in log[before:]
        follow_first = b.wait_calls(60)
        from deploy.fleet.fleet import CADDY_HEALTH_S

        lb = took + CADDY_HEALTH_S
        _report(pytestconfig, f"idle-proof takeover (SIGKILL -> /readyz 200) {took:.2f}s; LB-visible "
                              f"(+CADDY_HEALTH_S={CADDY_HEALTH_S}s) {lb:.2f}s; DB {db.stat().st_size / 2**20:.0f} MiB; "
                              f"cells={PROOF_CELLS}; idle follower {idle['polls']} polls, 0 DB handles, 0 OF calls; "
                              f"leader first OF call {lead_first:.1f}s after ready, follower {follow_first:.1f}s "
                              f"after lead; {_idle_note()}")
        assert took < 2.5, f"takeover took {took:.2f}s"
        assert lb < 5.0
    finally:
        for r in (a, b):
            if r is not None:
                r.stop()
